import uuid
from datetime import datetime, timezone
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query, status
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.database import get_db, validate_ref_id
from app.schemas.schemas import PaymentCreate, PaymentOut, PaymentUpdate
from app.security import get_current_user
from app.services.audit import record_audit
from app.services.finance import build_payment_out, generate_receipt_no, to_decimal

router = APIRouter(prefix="/api/payments", tags=["Payments"])


@router.get("", response_model=list[PaymentOut])
async def list_payments(
    q: str = Query(default="", description="Search by client name, code, or due purpose"),
    _: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    client_docs = await db.clients.find({"is_deleted": False}, {"_id": 0}).to_list(length=None)
    clients = {c["id"]: c for c in client_docs}
    if not clients:
        return []

    due_docs = await db.dues.find(
        {"is_deleted": False, "client_id": {"$in": list(clients.keys())}}, {"_id": 0}
    ).to_list(length=None)
    dues = {d["id"]: d for d in due_docs}
    if not dues:
        return []

    payments = await db.payments.find(
        {"is_deleted": False, "due_id": {"$in": list(dues.keys())}}, {"_id": 0}
    ).to_list(length=None)
    payments.sort(
        key=lambda p: (str(p["payment_date"]), str(p.get("payment_time", ""))), reverse=True
    )

    result = []
    term = q.strip().lower()
    for p in payments:
        due = dues.get(p["due_id"])
        client = clients.get(due["client_id"]) if due else None
        if term:
            matches = (
                term in ((client.get("company") or client["name"]).lower() if client else "")
                or term in (client["client_code"].lower() if client else "")
                or term in (due["purpose"].lower() if due else "")
            )
            if not matches:
                continue
        result.append(build_payment_out(p, client, due))
    return result


@router.post("", response_model=PaymentOut, status_code=status.HTTP_201_CREATED)
async def create_payment(
    payload: PaymentCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    did = validate_ref_id(payload.due_id)
    due = await db.dues.find_one({"id": did, "is_deleted": False}, {"_id": 0})
    if not due:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Due entry not found")

    client = await db.clients.find_one(
        {"id": due["client_id"], "is_deleted": False}, {"_id": 0}
    )
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")

    existing_payments = await db.payments.find(
        {"due_id": due["id"], "is_deleted": False}, {"_id": 0}
    ).to_list(length=None)
    already_paid = sum(
        (to_decimal(p["amount"]) for p in existing_payments), Decimal("0.00")
    )
    remaining = to_decimal(due["due_amount"]) - already_paid
    if payload.amount > remaining:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Payment exceeds remaining due balance (₹{remaining})",
        )

    now = datetime.now(timezone.utc)
    payment_doc = {
        "id": str(uuid.uuid4()),
        "due_id": due["id"],
        "amount": str(payload.amount.quantize(Decimal("0.01"))),
        "payment_date": payload.payment_date.isoformat(),
        "payment_time": payload.payment_time.isoformat(),
        "payment_method": payload.payment_method.strip() or "UPI",
        "reference_no": (payload.reference_no or "").strip() or await generate_receipt_no(db),
        "note": payload.note.strip() if payload.note else None,
        "created_by": current_user["id"],
        "created_at": now,
        "updated_at": now,
        "is_deleted": False,
    }
    await db.payments.insert_one(payment_doc.copy())

    await record_audit(
        db,
        user_id=current_user["id"],
        action="CREATE",
        entity_type="payment",
        entity_id=payment_doc["id"],
        new_data={
            "due_id": due["id"],
            "amount": payment_doc["amount"],
            "payment_method": payment_doc["payment_method"],
            "reference_no": payment_doc["reference_no"],
        },
    )
    return build_payment_out(payment_doc, client, due)


@router.put("/{payment_id}", response_model=PaymentOut)
async def update_payment(
    payment_id: str,
    payload: PaymentUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    pid = validate_ref_id(payment_id)
    payment = await db.payments.find_one({"id": pid, "is_deleted": False}, {"_id": 0})
    if not payment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found")

    due = await db.dues.find_one({"id": payment["due_id"], "is_deleted": False}, {"_id": 0})
    if not due:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Due entry not found")

    other_payments = await db.payments.find(
        {"due_id": due["id"], "is_deleted": False, "id": {"$ne": pid}},
        {"_id": 0},
    ).to_list(length=None)
    other_paid = sum((to_decimal(p["amount"]) for p in other_payments), Decimal("0.00"))
    new_amount = (
        payload.amount.quantize(Decimal("0.01"))
        if payload.amount is not None
        else to_decimal(payment["amount"])
    )
    if other_paid + new_amount > to_decimal(due["due_amount"]):
        max_allowed = to_decimal(due["due_amount"]) - other_paid
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Updated payment exceeds remaining due balance (max ₹{max_allowed})",
        )

    old_data = {
        "amount": payment["amount"],
        "payment_date": payment["payment_date"],
        "payment_method": payment.get("payment_method"),
        "reference_no": payment.get("reference_no"),
        "note": payment.get("note"),
    }
    updates: dict = {"updated_at": datetime.now(timezone.utc)}
    if payload.amount is not None:
        updates["amount"] = str(new_amount)
    if payload.payment_date is not None:
        updates["payment_date"] = payload.payment_date.isoformat()
    if payload.payment_time is not None:
        updates["payment_time"] = payload.payment_time.isoformat()
    if payload.payment_method is not None:
        updates["payment_method"] = payload.payment_method.strip() or "UPI"
    if payload.reference_no is not None:
        updates["reference_no"] = payload.reference_no.strip() or None
    if payload.note is not None:
        updates["note"] = payload.note.strip() or None

    await db.payments.update_one({"id": pid}, {"$set": updates})
    payment.update(updates)

    await record_audit(
        db,
        user_id=current_user["id"],
        action="UPDATE",
        entity_type="payment",
        entity_id=payment["id"],
        old_data=old_data,
        new_data={
            "amount": payment["amount"],
            "payment_date": payment["payment_date"],
            "payment_method": payment.get("payment_method"),
        },
    )
    client = await db.clients.find_one({"id": due["client_id"]}, {"_id": 0})
    return build_payment_out(payment, client, due)


@router.delete("/{payment_id}")
async def delete_payment(
    payment_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    pid = validate_ref_id(payment_id)
    payment = await db.payments.find_one({"id": pid, "is_deleted": False}, {"_id": 0})
    if not payment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found")

    await db.payments.update_one(
        {"id": pid},
        {"$set": {"is_deleted": True, "updated_at": datetime.now(timezone.utc)}},
    )
    await record_audit(
        db,
        user_id=current_user["id"],
        action="DELETE",
        entity_type="payment",
        entity_id=payment["id"],
        old_data={
            "due_id": payment["due_id"],
            "amount": payment["amount"],
            "payment_date": payment["payment_date"],
        },
    )
    return {"message": "Payment deleted (audit record retained)"}
