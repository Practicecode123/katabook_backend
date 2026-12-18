from datetime import date, datetime, time
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, Field, field_validator


# --- Auth & User Schemas ---
class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=6, max_length=128)


class UserCreate(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    full_name: str = Field(..., min_length=2, max_length=255)
    password: str = Field(..., min_length=6, max_length=128)
    role: Literal["admin", "creator"] = "creator"


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=255)
    role: Literal["admin", "creator"] | None = None
    is_active: bool | None = None


class UserOut(BaseModel):
    id: str
    email: str
    full_name: str
    role: str
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# --- Client Schemas ---
class ClientCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    company: str | None = Field(default=None, max_length=255)
    phone: str = Field(..., min_length=5, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    address: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=2000)
    allow_duplicate_phone: bool = False

    @field_validator("name", "phone")
    @classmethod
    def strip_required(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank")
        return cleaned


class ClientUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    company: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, min_length=5, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    address: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=2000)


class ClientSummaryOut(BaseModel):
    id: str
    client_code: str
    name: str
    company: str | None = None
    phone: str
    email: str | None = None
    address: str | None = None
    notes: str | None = None
    created_at: datetime
    total_due: Decimal
    total_paid: Decimal
    outstanding: Decimal
    status: Literal["paid", "partial", "pending", "overdue"]
    dues_count: int
    overdue_count: int = 0


# --- Payment Schemas ---
class PaymentCreate(BaseModel):
    due_id: str
    amount: Decimal = Field(..., gt=0, max_digits=12, decimal_places=2)
    payment_date: date
    payment_time: time = time(12, 0, 0)
    payment_method: str = Field(default="UPI", max_length=50)
    reference_no: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=1000)


class PaymentUpdate(BaseModel):
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    payment_date: date | None = None
    payment_time: time | None = None
    payment_method: str | None = Field(default=None, max_length=50)
    reference_no: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=1000)


class PaymentOut(BaseModel):
    id: str
    due_id: str
    amount: Decimal
    payment_date: date
    payment_time: time
    payment_method: str = "UPI"
    reference_no: str | None = None
    note: str | None = None
    created_at: datetime
    client_id: str | None = None
    client_name: str | None = None
    client_code: str | None = None
    due_purpose: str | None = None


# --- Due Schemas ---
class DueCreate(BaseModel):
    client_id: str
    purpose: str = Field(..., min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=1000)
    due_amount: Decimal = Field(..., gt=0, max_digits=12, decimal_places=2)
    bill_date: date | None = None
    due_date: date
    due_time: time = time(12, 0, 0)
    note: str | None = Field(default=None, max_length=1000)
    # Optional initial payment at due creation
    initial_received_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    initial_payment_date: date | None = None
    initial_payment_method: str | None = Field(default="UPI", max_length=50)
    initial_reference_no: str | None = Field(default=None, max_length=100)


class ClientDueCreate(BaseModel):
    purpose: str = Field(..., min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=1000)
    due_amount: Decimal = Field(..., gt=0, max_digits=12, decimal_places=2)
    bill_date: date | None = None
    due_date: date
    due_time: time = time(12, 0, 0)
    note: str | None = Field(default=None, max_length=1000)
    initial_received_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    initial_payment_date: date | None = None
    initial_payment_method: str | None = Field(default="UPI", max_length=50)
    initial_reference_no: str | None = Field(default=None, max_length=100)


class DueUpdate(BaseModel):
    purpose: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=1000)
    due_amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    bill_date: date | None = None
    due_date: date | None = None
    due_time: time | None = None
    note: str | None = Field(default=None, max_length=1000)


class DueOut(BaseModel):
    id: str
    client_id: str
    client_name: str | None = None
    client_code: str | None = None
    client_phone: str | None = None
    purpose: str
    description: str | None = None
    due_amount: Decimal
    paid_amount: Decimal
    balance: Decimal
    status: Literal["pending", "partial", "paid", "overdue"]
    is_overdue: bool = False
    bill_date: date | None = None
    due_date: date
    due_time: time
    note: str | None = None
    created_at: datetime
    payments: list[PaymentOut] = []


class ClientProfileOut(BaseModel):
    client: ClientSummaryOut
    dues: list[DueOut]
    payments: list[PaymentOut]


# --- Dashboard & Reports ---
class DashboardSummaryOut(BaseModel):
    total_clients: int
    total_bills: int
    total_billed: Decimal
    total_payments_received: Decimal
    total_outstanding: Decimal
    clients_with_pending_dues: int
    fully_paid_clients: int
    overdue_bills: int


class AuditLogOut(BaseModel):
    id: str
    user_id: str | None
    user_email: str | None = None
    action: str
    entity_type: str
    entity_id: str
    old_data: dict | None
    new_data: dict | None
    created_at: datetime
