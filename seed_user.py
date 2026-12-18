"""Seed an owner/admin user in MongoDB Atlas from CLI args or environment variables."""

import argparse
import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.database import close_mongo_connection, connect_to_mongo, ensure_indexes, get_db
from app.security import hash_password


async def seed_owner(email: str, password: str, full_name: str) -> None:
    await connect_to_mongo()
    try:
        db = get_db()
        await ensure_indexes(db)
        normalized = email.strip().lower()
        existing = await db.users.find_one({"email": normalized})
        if existing:
            await db.users.update_one(
                {"email": normalized},
                {
                    "$set": {
                        "full_name": full_name.strip(),
                        "password_hash": hash_password(password),
                        "role": "admin",
                        "is_active": True,
                    }
                },
            )
            print(f"Updated existing admin user: {normalized}")
        else:
            await db.users.insert_one(
                {
                    "id": str(uuid.uuid4()),
                    "email": normalized,
                    "full_name": full_name.strip(),
                    "password_hash": hash_password(password),
                    "role": "admin",
                    "is_active": True,
                    "created_at": datetime.now(timezone.utc),
                }
            )
            print(f"Created admin user: {normalized}")
    finally:
        await close_mongo_connection()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed KataBook owner user")
    parser.add_argument("--email", default=os.getenv("SEED_OWNER_EMAIL", ""))
    parser.add_argument("--password", default=os.getenv("SEED_OWNER_PASSWORD", ""))
    parser.add_argument("--name", default=os.getenv("SEED_OWNER_NAME", "Owner"))
    args = parser.parse_args()

    if not args.email or not args.password:
        raise SystemExit("Provide --email and --password (or SEED_OWNER_EMAIL / SEED_OWNER_PASSWORD env vars)")

    asyncio.run(seed_owner(args.email, args.password, args.name))


if __name__ == "__main__":
    main()
