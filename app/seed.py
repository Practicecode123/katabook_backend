import uuid
from datetime import datetime, timezone

from app.database import ensure_indexes, get_db
from app.security import hash_password


def init_db_and_seed() -> None:
    """Ensure MongoDB indexes exist and seed initial admin/creator users."""
    db = get_db()
    ensure_indexes(db)

    now = datetime.now(timezone.utc)

    if not db.users.find_one({"role": "admin"}):
        db.users.insert_one(
            {
                "id": str(uuid.uuid4()),
                "email": "admin@khatabook.local",
                "full_name": "System Admin",
                "password_hash": hash_password("Admin@123"),
                "role": "admin",
                "is_active": True,
                "created_at": now,
            }
        )

    if not db.users.find_one({"email": "sunilthadaka@gmail.com"}):
        db.users.insert_one(
            {
                "id": str(uuid.uuid4()),
                "email": "sunilthadaka@gmail.com",
                "full_name": "Sunil Thadaka",
                "password_hash": hash_password("Sunil@7777"),
                "role": "admin",
                "is_active": True,
                "created_at": now,
            }
        )

    if not db.users.find_one({"email": "creator@khatabook.local"}):
        db.users.insert_one(
            {
                "id": str(uuid.uuid4()),
                "email": "creator@khatabook.local",
                "full_name": "Staff Creator",
                "password_hash": hash_password("Creator@123"),
                "role": "creator",
                "is_active": True,
                "created_at": now,
            }
        )


if __name__ == "__main__":
    init_db_and_seed()
    print("MongoDB initialized and seeded.")
