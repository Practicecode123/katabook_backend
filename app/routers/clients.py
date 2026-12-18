import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query, status
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.database import get_db, validate_ref_id
from app.routers import dues as dues_router
from app.routers import payments as payments_router
from app.schemas.schemas import (
    ClientCreate,
    ClientDueCreate,
    ClientProfileOut,
    ClientSummaryOut,
    ClientUpdate,
    DueCreate,
    DueOut,
    DueUpdate,
    PaymentCreate,
    PaymentOut,
    PaymentUpdate,
)
from app.security import get_current_user
from app.services.audit import record_audit
from app.services.finance import (
    compute_client_summary,
    compute_due_out,
    generate_client_code,
    generate_receipt_no,
    to_decimal,
)

router = APIRouter(prefix="/api/clients", tags=["Clients"])


async def _find_active_client(db: AsyncIOMotorDatabase, client_ref: str) -> dict | None:
    ref = validate_ref_id(client_ref, allow_client_code=True)
    return await db.clients.find_one(
        {
            "is_deleted": False,
            "$or": [{"id": ref}, {"client_code": ref}],
        },
        {"_id": 0},
    )


async def _group_dues_and_payments(db: AsyncIOMotorDatabase, client_ids: list[str]):
    if not client_ids:
        return {}, {}
    dues = await db.dues.find(
        {"client_id": {"$in": client_ids}, "is_deleted": False}, {"_id": 0}
    ).to_list(length=None)
    due_ids = [d["id"] for d in dues]
    payments = (
        await db.payments.find(
            {"due_id": {"$in": due_ids}, "is_deleted": False}, {"_id": 0}
        ).to_list(length=None)
        if due_ids
        else []
    )
    dues_by_client: dict[str, list[dict]] = {}
    for d in dues:
        dues_by_client.setdefault(d["client_id"], []).append(d)

    payments_by_due: dict[str, list[dict]] = {}
    for p in payments:
        payments_by_due.setdefault(p["due_id"], []).append(p)

    return dues_by_client, payments_by_due


@router.get("", response_model=list[ClientSummaryOut])
async def list_clients(
    q: str = Query(default="", description="Search by name, company, phone, or client code"),
    status_filter: str = Query(default="all", alias="status"),
    sort: str = Query(default="newest"),
    _: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    query: dict = {"is_deleted": False}
    if q.strip():
        escaped = re.escape(q.strip())
        regex = {"$regex": escaped, "$options": "i"}
        query["$or"] = [
            {"name": regex},
            {"company": regex},
            {"phone": regex},
            {"email": regex},
            {"client_code": regex},
        ]

    clients = await db.clients.find(query, {"_id": 0}).to_list(length=None)
    dues_by_client, payments_by_due = await _group_dues_and_payments(
        db, [c["id"] for c in clients]
    )

    summaries = [
        compute_client_summary(c, dues_by_client.get(c["id"], []), payments_by_due)
        for c in clients
    ]

    if status_filter == "pending":
        summaries = [s for s in summaries if s.status in {"pending", "partial", "overdue"}]
    elif status_filter in {"paid", "overdue", "partial"}:
        summaries = [s for s in summaries if s.status == status_filter]

    if sort == "highest_outstanding":
        summaries.sort(key=lambda s: s.outstanding, reverse=True)
    elif sort == "most_overdue":
        summaries.sort(key=lambda s: (s.overdue_count, s.outstanding), reverse=True)
    elif sort == "oldest":
        summaries.sort(key=lambda s: s.created_at)
    elif sort == "name":
        summaries.sort(key=lambda s: (s.company or s.name).lower())
    else:
        summaries.sort(key=lambda s: s.created_at, reverse=True)

    return summaries


@router.post("", response_model=ClientSummaryOut, status_code=status.HTTP_201_CREATED)
async def create_client(
    payload: ClientCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    if not payload.allow_duplicate_phone:
        existing = await db.clients.find_one(
            {"phone": payload.phone, "is_deleted": False}, {"_id": 0}
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A client ({existing.get('company') or existing['name']}) already uses phone {payload.phone}. Confirm to register anyway.",
            )

    now = datetime.now(timezone.utc)
    client_doc = {
        "id": str(uuid.uuid4()),
        "client_code": await generate_client_code(db),
        "name": payload.name,
        "company": payload.company.strip() if payload.company else None,
        "phone": payload.phone,
        "email": payload.email.strip().lower() if payload.email else None,
        "address": payload.address.strip() if payload.address else None,
        "notes": payload.notes.strip() if payload.notes else None,
        "created_by": current_user["id"],
        "created_at": now,
        "updated_at": now,
        "is_deleted": False,
    }
    await db.clients.insert_one(client_doc.copy())

    await record_audit(
        db,
        user_id=current_user["id"],
        action="CREATE",
        entity_type="client",
        entity_id=client_doc["id"],
        new_data={
            "client_code": client_doc["client_code"],
            "name": client_doc["name"],
            "company": client_doc["company"],
            "phone": client_doc["phone"],
        },
    )
    return compute_client_summary(client_doc, [], {})


@router.get("/{client_ref}", response_model=ClientProfileOut)
async def get_client_profile(
    client_ref: str,
    _: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")

    dues_by_client, payments_by_due = await _group_dues_and_payments(db, [client["id"]])
    active_dues = dues_by_client.get(client["id"], [])
    active_dues.sort(key=lambda d: (str(d["due_date"]), str(d.get("due_time", ""))), reverse=True)

    due_outs = [
        compute_due_out(d, payments_by_due.get(d["id"], []), client) for d in active_dues
    ]
    all_payments = []
    for d in due_outs:
        all_payments.extend(d.payments)
    all_payments.sort(key=lambda p: (p.payment_date, p.payment_time), reverse=True)

    return ClientProfileOut(
        client=compute_client_summary(client, active_dues, payments_by_due),
        dues=due_outs,
        payments=all_payments,
    )


@router.put("/{client_ref}", response_model=ClientSummaryOut)
async def update_client(
    client_ref: str,
    payload: ClientUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")

    old_data = {
        "name": client["name"],
        "company": client.get("company"),
        "phone": client["phone"],
        "email": client.get("email"),
        "address": client.get("address"),
        "notes": client.get("notes"),
    }
    updates: dict = {"updated_at": datetime.now(timezone.utc)}
    if payload.name is not None:
        updates["name"] = payload.name.strip()
    if payload.company is not None:
        updates["company"] = payload.company.strip() or None
    if payload.phone is not None:
        updates["phone"] = payload.phone.strip()
    if payload.email is not None:
        updates["email"] = payload.email.strip().lower() or None
    if payload.address is not None:
        updates["address"] = payload.address.strip() or None
    if payload.notes is not None:
        updates["notes"] = payload.notes.strip() or None

    await db.clients.update_one({"id": client["id"]}, {"$set": updates})
    client.update(updates)

    await record_audit(
        db,
        user_id=current_user["id"],
        action="UPDATE",
        entity_type="client",
        entity_id=client["id"],
        old_data=old_data,
        new_data={
            "name": client["name"],
            "company": client.get("company"),
            "phone": client["phone"],
            "email": client.get("email"),
            "address": client.get("address"),
            "notes": client.get("notes"),
        },
    )
    dues_by_client, payments_by_due = await _group_dues_and_payments(db, [client["id"]])
    return compute_client_summary(client, dues_by_client.get(client["id"], []), payments_by_due)


@router.delete("/{client_ref}")
async def delete_client(
    client_ref: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")

    now = datetime.now(timezone.utc)
    await db.clients.update_one(
        {"id": client["id"]}, {"$set": {"is_deleted": True, "updated_at": now}}
    )

    due_docs = await db.dues.find(
        {"client_id": client["id"], "is_deleted": False}, {"_id": 0, "id": 1}
    ).to_list(length=None)
    due_ids = [d["id"] for d in due_docs]
    if due_ids:
        await db.dues.update_many(
            {"id": {"$in": due_ids}}, {"$set": {"is_deleted": True, "updated_at": now}}
        )
        await db.payments.update_many(
            {"due_id": {"$in": due_ids}}, {"$set": {"is_deleted": True, "updated_at": now}}
        )

    await record_audit(
        db,
        user_id=current_user["id"],
        action="DELETE",
        entity_type="client",
        entity_id=client["id"],
        old_data={
            "client_code": client["client_code"],
            "name": client["name"],
            "phone": client["phone"],
        },
    )
    return {"message": "Client deleted"}


@router.post("/{client_ref}/clear")
async def clear_all_client_dues(
    client_ref: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")

    dues_by_client, payments_by_due = await _group_dues_and_payments(db, [client["id"]])
    active_dues = dues_by_client.get(client["id"], [])

    now = datetime.now(timezone.utc)
    cleared_count = 0
    total_cleared = Decimal("0.00")
    new_payments = []

    for due in active_dues:
        paid = sum(
            (to_decimal(p["amount"]) for p in payments_by_due.get(due["id"], [])),
            Decimal("0.00"),
        )
        remaining = to_decimal(due["due_amount"]) - paid
        if remaining > Decimal("0.00"):
            new_payments.append(
                {
                    "id": str(uuid.uuid4()),
                    "due_id": due["id"],
                    "amount": str(remaining),
                    "payment_date": now.date().isoformat(),
                    "payment_time": now.time().replace(microsecond=0).isoformat(),
                    "payment_method": "Settlement",
                    "reference_no": await generate_receipt_no(db),
                    "note": "Cleared all outstanding dues",
                    "created_by": current_user["id"],
                    "created_at": now,
                    "updated_at": now,
                    "is_deleted": False,
                }
            )
            cleared_count += 1
            total_cleared += remaining

    if new_payments:
        await db.payments.insert_many(new_payments)

    await record_audit(
        db,
        user_id=current_user["id"],
        action="CLEAR",
        entity_type="client",
        entity_id=client["id"],
        new_data={"cleared_dues": cleared_count, "total_cleared": str(total_cleared)},
    )
    return {
        "message": f"Cleared {cleared_count} due(s)",
        "cleared_dues": cleared_count,
        "total_cleared": str(total_cleared),
    }


@router.get("/{client_ref}/dues", response_model=list[DueOut])
async def list_client_dues(
    client_ref: str,
    _: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")
    dues_by_client, payments_by_due = await _group_dues_and_payments(db, [client["id"]])
    active_dues = dues_by_client.get(client["id"], [])
    active_dues.sort(key=lambda d: (str(d["due_date"]), str(d.get("due_time", ""))), reverse=True)
    return [compute_due_out(d, payments_by_due.get(d["id"], []), client) for d in active_dues]


@router.post("/{client_ref}/dues", response_model=DueOut, status_code=status.HTTP_201_CREATED)
async def create_client_due(
    client_ref: str,
    payload: ClientDueCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")
    due_payload = DueCreate(client_id=client["id"], **payload.model_dump())
    return await dues_router.create_due(due_payload, current_user, db)


@router.put("/{client_ref}/dues/{due_id}", response_model=DueOut)
async def update_client_due(
    client_ref: str,
    due_id: str,
    payload: DueUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")
    return await dues_router.update_due(due_id, payload, current_user, db)


@router.delete("/{client_ref}/dues/{due_id}")
async def delete_client_due(
    client_ref: str,
    due_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")
    return await dues_router.delete_due(due_id, current_user, db)


@router.get("/{client_ref}/payments", response_model=list[PaymentOut])
async def list_client_payments(
    client_ref: str,
    _: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    profile = await get_client_profile(client_ref, _, db)
    return profile.payments


@router.post("/{client_ref}/payments", response_model=PaymentOut, status_code=status.HTTP_201_CREATED)
async def create_client_payment(
    client_ref: str,
    payload: PaymentCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")
    return await payments_router.create_payment(payload, current_user, db)


@router.put("/{client_ref}/payments/{payment_id}", response_model=PaymentOut)
async def update_client_payment(
    client_ref: str,
    payment_id: str,
    payload: PaymentUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")
    return await payments_router.update_payment(payment_id, payload, current_user, db)


@router.delete("/{client_ref}/payments/{payment_id}")
async def delete_client_payment(
    client_ref: str,
    payment_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client = await _find_active_client(db, client_ref)
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")
    return await payments_router.delete_payment(payment_id, current_user, db)
