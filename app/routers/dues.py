import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query, status
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.database import get_db, validate_ref_id
from app.schemas.schemas import DueCreate, DueOut, DueUpdate
from app.security import get_current_user
from app.services.audit import record_audit
from app.services.finance import compute_due_out, generate_receipt_no, to_decimal

router = APIRouter(prefix="/api/dues", tags=["Dues"])


@router.get("/all", response_model=list[DueOut])
async def list_all_dues(
    q: str = Query(default="", description="Search by client name, phone, code, or purpose"),
    status_filter: str = Query(default="all", alias="status"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    sort: str = Query(default="newest"),
    _: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    clients = await db.clients.find({"is_deleted": False}, {"_id": 0}).to_list(length=None)
    clients_map = {c["id"]: c for c in clients}
    if not clients_map:
        return []

    due_query: dict = {
        "is_deleted": False,
        "client_id": {"$in": list(clients_map.keys())},
    }
    if date_from or date_to:
        date_cond: dict = {}
        if date_from:
            date_cond["$gte"] = date_from.isoformat()
        if date_to:
            date_cond["$lte"] = date_to.isoformat()
        due_query["due_date"] = date_cond

    dues = await db.dues.find(due_query, {"_id": 0}).to_list(length=None)
    due_ids = [d["id"] for d in dues]
    payments = (
        await db.payments.find(
            {"due_id": {"$in": due_ids}, "is_deleted": False}, {"_id": 0}
        ).to_list(length=None)
        if due_ids
        else []
    )
    payments_by_due: dict[str, list[dict]] = {}
    for p in payments:
        payments_by_due.setdefault(p["due_id"], []).append(p)

    due_outs = [
        compute_due_out(d, payments_by_due.get(d["id"], []), clients_map.get(d["client_id"]))
        for d in dues
    ]

    if q.strip():
        term = q.strip().lower()
        due_outs = [
            d
            for d in due_outs
            if term in (d.client_name or "").lower()
            or term in (d.client_phone or "").lower()
            or term in (d.client_code or "").lower()
            or term in d.purpose.lower()
        ]

    if status_filter in {"pending", "partial", "paid", "overdue"}:
        due_outs = [d for d in due_outs if d.status == status_filter]

    if sort == "oldest":
        due_outs.sort(key=lambda d: (d.due_date, d.due_time))
    elif sort == "highest_outstanding":
        due_outs.sort(key=lambda d: d.balance, reverse=True)
    elif sort == "lowest_outstanding":
        due_outs.sort(key=lambda d: d.balance)
    else:
        due_outs.sort(key=lambda d: (d.due_date, d.due_time), reverse=True)

    return due_outs


@router.post("", response_model=DueOut, status_code=status.HTTP_201_CREATED)
async def create_due(
    payload: DueCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    ref = validate_ref_id(payload.client_id, allow_client_code=True)
    client = await db.clients.find_one(
        {
            "is_deleted": False,
            "$or": [{"id": ref}, {"client_code": ref}],
        },
        {"_id": 0},
    )
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")

    if payload.initial_received_amount and payload.initial_received_amount > payload.due_amount:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Received amount cannot exceed total bill amount",
        )

    now = datetime.now(timezone.utc)
    bill_dt = payload.bill_date or date.today()
    due_doc = {
        "id": str(uuid.uuid4()),
        "client_id": client["id"],
        "purpose": payload.purpose.strip(),
        "description": payload.description.strip() if payload.description else None,
        "due_amount": str(payload.due_amount.quantize(Decimal("0.01"))),
        "bill_date": bill_dt.isoformat(),
        "due_date": payload.due_date.isoformat(),
        "due_time": payload.due_time.isoformat(),
        "note": payload.note.strip() if payload.note else None,
        "created_by": current_user["id"],
        "created_at": now,
        "updated_at": now,
        "is_deleted": False,
    }
    await db.dues.insert_one(due_doc.copy())

    initial_payments: list[dict] = []
    if payload.initial_received_amount and payload.initial_received_amount > Decimal("0.00"):
        pay_dt = payload.initial_payment_date or bill_dt
        payment_doc = {
            "id": str(uuid.uuid4()),
            "due_id": due_doc["id"],
            "amount": str(payload.initial_received_amount.quantize(Decimal("0.01"))),
            "payment_date": pay_dt.isoformat(),
            "payment_time": now.time().replace(microsecond=0).isoformat(),
            "payment_method": (payload.initial_payment_method or "UPI").strip(),
            "reference_no": (payload.initial_reference_no or "").strip() or await generate_receipt_no(db),
            "note": "Initial payment at due creation",
            "created_by": current_user["id"],
            "created_at": now,
            "updated_at": now,
            "is_deleted": False,
        }
        await db.payments.insert_one(payment_doc.copy())
        initial_payments.append(payment_doc)

    await record_audit(
        db,
        user_id=current_user["id"],
        action="CREATE",
        entity_type="due",
        entity_id=due_doc["id"],
        new_data={
            "client_id": client["id"],
            "purpose": due_doc["purpose"],
            "due_amount": due_doc["due_amount"],
            "due_date": due_doc["due_date"],
        },
    )
    return compute_due_out(due_doc, initial_payments, client)


@router.put("/{due_id}", response_model=DueOut)
async def update_due(
    due_id: str,
    payload: DueUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    did = validate_ref_id(due_id)
    due = await db.dues.find_one({"id": did, "is_deleted": False}, {"_id": 0})
    if not due:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Due entry not found")

    payments = await db.payments.find(
        {"due_id": did, "is_deleted": False}, {"_id": 0}
    ).to_list(length=None)
    paid_so_far = sum((to_decimal(p["amount"]) for p in payments), Decimal("0.00"))
    if payload.due_amount is not None and payload.due_amount < paid_so_far:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Due amount cannot be less than already paid amount (₹{paid_so_far})",
        )

    old_data = {
        "purpose": due["purpose"],
        "description": due.get("description"),
        "due_amount": due["due_amount"],
        "bill_date": due.get("bill_date"),
        "due_date": due["due_date"],
        "due_time": due.get("due_time"),
        "note": due.get("note"),
    }
    updates: dict = {"updated_at": datetime.now(timezone.utc)}
    if payload.purpose is not None:
        updates["purpose"] = payload.purpose.strip()
    if payload.description is not None:
        updates["description"] = payload.description.strip() or None
    if payload.due_amount is not None:
        updates["due_amount"] = str(payload.due_amount.quantize(Decimal("0.01")))
    if payload.bill_date is not None:
        updates["bill_date"] = payload.bill_date.isoformat()
    if payload.due_date is not None:
        updates["due_date"] = payload.due_date.isoformat()
    if payload.due_time is not None:
        updates["due_time"] = payload.due_time.isoformat()
    if payload.note is not None:
        updates["note"] = payload.note.strip() or None

    await db.dues.update_one({"id": did}, {"$set": updates})
    due.update(updates)

    await record_audit(
        db,
        user_id=current_user["id"],
        action="UPDATE",
        entity_type="due",
        entity_id=due["id"],
        old_data=old_data,
        new_data={
            "purpose": due["purpose"],
            "due_amount": due["due_amount"],
            "due_date": due["due_date"],
        },
    )
    client = await db.clients.find_one({"id": due["client_id"]}, {"_id": 0})
    return compute_due_out(due, payments, client)


@router.delete("/{due_id}")
async def delete_due(
    due_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    did = validate_ref_id(due_id)
    due = await db.dues.find_one({"id": did, "is_deleted": False}, {"_id": 0})
    if not due:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Due entry not found")

    now = datetime.now(timezone.utc)
    await db.dues.update_one({"id": did}, {"$set": {"is_deleted": True, "updated_at": now}})
    await db.payments.update_many(
        {"due_id": did, "is_deleted": False},
        {"$set": {"is_deleted": True, "updated_at": now}},
    )

    await record_audit(
        db,
        user_id=current_user["id"],
        action="DELETE",
        entity_type="due",
        entity_id=due["id"],
        old_data={"purpose": due["purpose"], "due_amount": due["due_amount"]},
    )
    return {"message": "Due entry deleted"}
