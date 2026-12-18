from datetime import date, time
from decimal import Decimal
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.schemas.schemas import ClientSummaryOut, DueOut, PaymentOut


def to_decimal(val) -> Decimal:
    return Decimal(str(val or "0.00")).quantize(Decimal("0.01"))


def parse_date(val) -> date:
    if isinstance(val, date):
        return val
    return date.fromisoformat(str(val))


def parse_time(val) -> time:
    if isinstance(val, time):
        return val
    if not val:
        return time(12, 0, 0)
    return time.fromisoformat(str(val))


def build_payment_out(p: dict, client: dict | None = None, due: dict | None = None) -> PaymentOut:
    return PaymentOut(
        id=p["id"],
        due_id=p["due_id"],
        amount=to_decimal(p["amount"]),
        payment_date=parse_date(p["payment_date"]),
        payment_time=parse_time(p.get("payment_time")),
        payment_method=p.get("payment_method") or "UPI",
        reference_no=p.get("reference_no"),
        note=p.get("note"),
        created_at=p["created_at"],
        client_id=client["id"] if client else None,
        client_name=client.get("company") or client["name"] if client else None,
        client_code=client["client_code"] if client else None,
        due_purpose=due["purpose"] if due else None,
    )


def compute_due_out(due: dict, payments: list[dict], client: dict | None = None) -> DueOut:
    active_payments = [p for p in payments if not p.get("is_deleted", False)]
    active_payments.sort(
        key=lambda p: (str(p["payment_date"]), str(p.get("payment_time", "12:00:00"))),
        reverse=True,
    )

    paid_amount = sum((to_decimal(p["amount"]) for p in active_payments), Decimal("0.00"))
    due_amount = to_decimal(due["due_amount"])
    balance = max(due_amount - paid_amount, Decimal("0.00"))

    due_dt = parse_date(due["due_date"])
    bill_dt = parse_date(due["bill_date"]) if due.get("bill_date") else due_dt
    is_overdue = balance > Decimal("0.00") and due_dt < date.today()

    if balance == Decimal("0.00"):
        due_status = "paid"
    elif is_overdue:
        due_status = "overdue"
    elif paid_amount > Decimal("0.00"):
        due_status = "partial"
    else:
        due_status = "pending"

    return DueOut(
        id=due["id"],
        client_id=due["client_id"],
        client_name=(client.get("company") or client["name"]) if client else None,
        client_code=client["client_code"] if client else None,
        client_phone=client["phone"] if client else None,
        purpose=due["purpose"],
        description=due.get("description"),
        due_amount=due_amount,
        paid_amount=paid_amount,
        balance=balance,
        status=due_status,
        is_overdue=is_overdue,
        bill_date=bill_dt,
        due_date=due_dt,
        due_time=parse_time(due.get("due_time")),
        note=due.get("note"),
        created_at=due["created_at"],
        payments=[build_payment_out(p, client, due) for p in active_payments],
    )


def compute_client_summary(
    client: dict, dues: list[dict], payments_by_due: dict[str, list[dict]]
) -> ClientSummaryOut:
    active_dues = [d for d in dues if not d.get("is_deleted", False)]
    total_due = Decimal("0.00")
    total_paid = Decimal("0.00")
    overdue_count = 0
    today = date.today()

    for due in active_dues:
        due_amt = to_decimal(due["due_amount"])
        due_paid = Decimal("0.00")
        for p in payments_by_due.get(due["id"], []):
            if not p.get("is_deleted", False):
                due_paid += to_decimal(p["amount"])
        total_due += due_amt
        total_paid += due_paid
        if due_amt - due_paid > Decimal("0.00") and parse_date(due["due_date"]) < today:
            overdue_count += 1

    outstanding = max(total_due - total_paid, Decimal("0.00"))
    if outstanding == Decimal("0.00"):
        client_status = "paid"
    elif overdue_count > 0:
        client_status = "overdue"
    elif total_paid > Decimal("0.00"):
        client_status = "partial"
    else:
        client_status = "pending"

    return ClientSummaryOut(
        id=client["id"],
        client_code=client["client_code"],
        name=client["name"],
        company=client.get("company"),
        phone=client["phone"],
        email=client.get("email"),
        address=client.get("address"),
        notes=client.get("notes"),
        created_at=client["created_at"],
        total_due=total_due,
        total_paid=total_paid,
        outstanding=outstanding,
        status=client_status,
        dues_count=len(active_dues),
        overdue_count=overdue_count,
    )


async def generate_client_code(db: AsyncIOMotorDatabase) -> str:
    docs = await db.clients.find({}, {"_id": 0, "client_code": 1}).to_list(length=None)
    max_num = 0
    for doc in docs:
        code = doc.get("client_code", "")
        if code.startswith("CL-"):
            try:
                num = int(code.split("-", 1)[1])
                if num > max_num:
                    max_num = num
            except ValueError:
                continue
        elif code.startswith("CLT-"):
            try:
                num = int(code.split("-", 1)[1])
                if num > max_num:
                    max_num = num
            except ValueError:
                continue
    return f"CL-{max_num + 1:03d}"


async def generate_receipt_no(db: AsyncIOMotorDatabase) -> str:
    count = await db.payments.count_documents({})
    return f"RCP-{1001 + count}"
