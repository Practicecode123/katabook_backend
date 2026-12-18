from datetime import date
from decimal import Decimal
from fastapi import APIRouter, Depends, Query
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.database import get_db
from app.schemas.schemas import DashboardSummaryOut
from app.security import get_current_user
from app.services.finance import compute_client_summary, compute_due_out

router = APIRouter(prefix="/api", tags=["Dashboard & Reports"])


async def _load_active_graph(db: AsyncIOMotorDatabase):
    clients = await db.clients.find({"is_deleted": False}, {"_id": 0}).to_list(length=None)
    client_ids = [c["id"] for c in clients]
    dues = (
        await db.dues.find(
            {"client_id": {"$in": client_ids}, "is_deleted": False}, {"_id": 0}
        ).to_list(length=None)
        if client_ids
        else []
    )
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
    return clients, dues, payments, dues_by_client, payments_by_due


@router.get("/dashboard", response_model=DashboardSummaryOut)
async def get_dashboard_summary(
    _: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    clients, dues, _, dues_by_client, payments_by_due = await _load_active_graph(db)
    total_clients = len(clients)
    total_bills = len(dues)
    total_billed = Decimal("0.00")
    total_outstanding = Decimal("0.00")
    total_payments_received = Decimal("0.00")
    clients_with_pending = 0
    fully_paid_clients = 0
    overdue_bills = 0

    for c in clients:
        summary = compute_client_summary(
            c, dues_by_client.get(c["id"], []), payments_by_due
        )
        total_billed += summary.total_due
        total_outstanding += summary.outstanding
        total_payments_received += summary.total_paid
        overdue_bills += summary.overdue_count
        if summary.outstanding > Decimal("0.00"):
            clients_with_pending += 1
        else:
            fully_paid_clients += 1

    return DashboardSummaryOut(
        total_clients=total_clients,
        total_bills=total_bills,
        total_billed=total_billed,
        total_payments_received=total_payments_received,
        total_outstanding=total_outstanding,
        clients_with_pending_dues=clients_with_pending,
        fully_paid_clients=fully_paid_clients,
        overdue_bills=overdue_bills,
    )


@router.get("/reports")
async def get_reports(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    _: dict = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    clients, _, _, dues_by_client, payments_by_due = await _load_active_graph(db)

    client_summaries = []
    monthly_map: dict[str, dict[str, Decimal]] = {}
    total_due_all = Decimal("0.00")
    total_paid_all = Decimal("0.00")
    total_outstanding_all = Decimal("0.00")
    paid_dues = 0
    partial_dues = 0
    pending_dues = 0
    overdue_dues = 0

    date_from_str = date_from.isoformat() if date_from else None
    date_to_str = date_to.isoformat() if date_to else None

    for c in clients:
        c_due = Decimal("0.00")
        c_paid = Decimal("0.00")
        c_overdue = 0
        for d in dues_by_client.get(c["id"], []):
            if date_from_str and str(d["due_date"]) < date_from_str:
                continue
            if date_to_str and str(d["due_date"]) > date_to_str:
                continue
            due_out = compute_due_out(d, payments_by_due.get(d["id"], []), c)
            c_due += due_out.due_amount
            c_paid += due_out.paid_amount

            month_key = str(due_out.bill_date or due_out.due_date)[:7]
            if month_key not in monthly_map:
                monthly_map[month_key] = {
                    "billed": Decimal("0.00"),
                    "received": Decimal("0.00"),
                    "outstanding": Decimal("0.00"),
                }
            monthly_map[month_key]["billed"] += due_out.due_amount
            monthly_map[month_key]["received"] += due_out.paid_amount
            monthly_map[month_key]["outstanding"] += due_out.balance

            if due_out.status == "paid":
                paid_dues += 1
            elif due_out.status == "overdue":
                overdue_dues += 1
                c_overdue += 1
            elif due_out.status == "partial":
                partial_dues += 1
            else:
                pending_dues += 1

        c_out = max(c_due - c_paid, Decimal("0.00"))
        total_due_all += c_due
        total_paid_all += c_paid
        total_outstanding_all += c_out

        client_summaries.append(
            {
                "id": c["id"],
                "client_code": c["client_code"],
                "name": c.get("company") or c["name"],
                "contact_person": c["name"],
                "phone": c["phone"],
                "total_due": str(c_due),
                "total_paid": str(c_paid),
                "outstanding": str(c_out),
                "overdue_count": c_overdue,
            }
        )

    client_summaries.sort(key=lambda x: Decimal(x["outstanding"]), reverse=True)
    most_overdue = [
        c for c in client_summaries if c["overdue_count"] > 0
    ]
    most_overdue.sort(key=lambda x: (x["overdue_count"], Decimal(x["outstanding"])), reverse=True)

    monthly_summary = [
        {
            "month": k,
            "billed": str(v["billed"]),
            "received": str(v["received"]),
            "outstanding": str(v["outstanding"]),
        }
        for k, v in sorted(monthly_map.items(), reverse=True)
    ]

    return {
        "total_clients": len(clients),
        "total_due": str(total_due_all),
        "total_payments_received": str(total_paid_all),
        "total_outstanding": str(total_outstanding_all),
        "due_counts": {
            "paid": paid_dues,
            "partial": partial_dues,
            "pending": pending_dues,
            "overdue": overdue_dues,
        },
        "monthly_summary": monthly_summary,
        "most_overdue_clients": most_overdue[:5],
        "client_summaries": client_summaries,
    }
