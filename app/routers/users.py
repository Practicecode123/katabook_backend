import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import DESCENDING

from app.database import get_db, validate_ref_id
from app.schemas.schemas import AuditLogOut, UserCreate, UserOut, UserUpdate
from app.security import hash_password, require_admin
from app.services.audit import record_audit

router = APIRouter(prefix="/api", tags=["Users & Audit"])


@router.get("/users", response_model=list[UserOut])
async def list_users(
    _: dict = Depends(require_admin),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    return await db.users.find({}, {"_id": 0}).sort("created_at", DESCENDING).to_list(length=None)


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate,
    admin: dict = Depends(require_admin),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    email = payload.email.strip().lower()
    if await db.users.find_one({"email": email}):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        )
    user_doc = {
        "id": str(uuid.uuid4()),
        "email": email,
        "full_name": payload.full_name.strip(),
        "password_hash": hash_password(payload.password),
        "role": payload.role,
        "is_active": True,
        "created_at": datetime.now(timezone.utc),
    }
    await db.users.insert_one(user_doc.copy())

    await record_audit(
        db,
        user_id=admin["id"],
        action="CREATE",
        entity_type="user",
        entity_id=user_doc["id"],
        new_data={
            "email": user_doc["email"],
            "full_name": user_doc["full_name"],
            "role": user_doc["role"],
        },
    )
    return user_doc


@router.patch("/users/{user_id}", response_model=UserOut)
async def update_user(
    user_id: str,
    payload: UserUpdate,
    admin: dict = Depends(require_admin),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    uid = validate_ref_id(user_id)
    user = await db.users.find_one({"id": uid}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if user["id"] == admin["id"] and payload.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot deactivate your own account",
        )

    old_data = {
        "full_name": user["full_name"],
        "role": user["role"],
        "is_active": user["is_active"],
    }
    updates = {}
    if payload.full_name is not None:
        updates["full_name"] = payload.full_name.strip()
    if payload.role is not None:
        updates["role"] = payload.role
    if payload.is_active is not None:
        updates["is_active"] = payload.is_active

    if updates:
        await db.users.update_one({"id": uid}, {"$set": updates})
        user.update(updates)

    await record_audit(
        db,
        user_id=admin["id"],
        action="UPDATE",
        entity_type="user",
        entity_id=user["id"],
        old_data=old_data,
        new_data={
            "full_name": user["full_name"],
            "role": user["role"],
            "is_active": user["is_active"],
        },
    )
    return user


@router.get("/audit-logs", response_model=list[AuditLogOut])
async def get_audit_logs(
    limit: int = 100,
    _: dict = Depends(require_admin),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    logs = await (
        db.audit_logs.find({}, {"_id": 0})
        .sort("created_at", DESCENDING)
        .limit(min(limit, 500))
        .to_list(length=None)
    )
    user_ids = {l["user_id"] for l in logs if l.get("user_id")}
    user_docs = (
        await db.users.find(
            {"id": {"$in": list(user_ids)}}, {"_id": 0, "id": 1, "email": 1}
        ).to_list(length=None)
        if user_ids
        else []
    )
    users_map = {u["id"]: u["email"] for u in user_docs}
    return [
        AuditLogOut(
            id=l["id"],
            user_id=l.get("user_id"),
            user_email=users_map.get(l.get("user_id")),
            action=l["action"],
            entity_type=l["entity_type"],
            entity_id=l["entity_id"],
            old_data=l.get("old_data"),
            new_data=l.get("new_data"),
            created_at=l["created_at"],
        )
        for l in logs
    ]
