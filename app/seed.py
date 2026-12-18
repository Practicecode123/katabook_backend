import asyncio
import uuid
from datetime import datetime, timezone

from app.database import close_mongo_connection, connect_to_mongo, ensure_indexes, get_db
from app.security import hash_password


async def init_db_and_seed() -> None:
    """Ensure MongoDB indexes exist and seed initial admin/creator users."""
    await connect_to_mongo()
    db = get_db()
    await ensure_indexes(db)

    now = datetime.now(timezone.utc)

    if not await db.users.find_one({"role": "admin"}):
        await db.users.insert_one(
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

    if not await db.users.find_one({"email": "sunilthadaka@gmail.com"}):
        await db.users.insert_one(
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

    if not await db.users.find_one({"email": "creator@khatabook.local"}):
        await db.users.insert_one(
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
    async def _run():
        try:
            await init_db_and_seed()
            print("MongoDB initialized and seeded.")
        finally:
            await close_mongo_connection()

    asyncio.run(_run())
