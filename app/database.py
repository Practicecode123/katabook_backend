"""Async Motor MongoDB Atlas client, lifecycle management, and index setup."""

import logging
import re
import uuid
import certifi
from bson import ObjectId
from fastapi import HTTPException, status
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo import ASCENDING, DESCENDING

from app.config import get_settings

logger = logging.getLogger("khatabook")
settings = get_settings()

_client: AsyncIOMotorClient | None = None


async def connect_to_mongo() -> AsyncIOMotorClient:
    """Create the Motor client once at startup, ping Atlas, and log status."""
    global _client
    if _client is not None:
        return _client
    if not settings.mongodb_uri:
        raise RuntimeError("MONGODB_URI (or MONGO_URI) is not configured in environment variables")

    kwargs: dict = {
        "serverSelectionTimeoutMS": 30000,
        "connectTimeoutMS": 30000,
        "retryWrites": True,
    }
    if settings.mongodb_uri.startswith("mongodb+srv://") or "tls=true" in settings.mongodb_uri.lower():
        kwargs["tls"] = True
        kwargs["tlsCAFile"] = certifi.where()

    client = AsyncIOMotorClient(settings.mongodb_uri, **kwargs)
    await client.admin.command("ping")
    _client = client
    logger.info("MongoDB connected")
    return _client


async def close_mongo_connection() -> None:
    """Close the Motor client on application shutdown."""
    global _client
    if _client is not None:
        _client.close()
        _client = None


def get_mongo_client() -> AsyncIOMotorClient:
    """Return the active Motor client."""
    if _client is None:
        raise RuntimeError("MongoDB client is not initialized")
    return _client


def get_db() -> AsyncIOMotorDatabase:
    """Return the configured async MongoDB database instance."""
    return get_mongo_client()[settings.db_name]


def serialize_doc(doc: dict | None) -> dict | None:
    """Convert MongoDB ObjectId fields to strings if present."""
    if doc is None:
        return None
    out = dict(doc)
    if "_id" in out and isinstance(out["_id"], ObjectId):
        out["_id"] = str(out["_id"])
    return out


_CLIENT_CODE_RE = re.compile(r"^(CL|CLT)-\d+$")


def validate_ref_id(ref: str, *, allow_client_code: bool = False) -> str:
    """Validate incoming UUID, ObjectId, or optional client code; raise 400 if invalid."""
    cleaned = ref.strip()
    if allow_client_code and _CLIENT_CODE_RE.match(cleaned):
        return cleaned
    try:
        uuid.UUID(cleaned)
        return cleaned
    except ValueError:
        pass
    if ObjectId.is_valid(cleaned):
        return cleaned
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Invalid ID format",
    )


async def ensure_indexes(db: AsyncIOMotorDatabase) -> None:
    """Create production indexes for all collections."""
    await db.users.create_index([("email", ASCENDING)], unique=True)
    await db.users.create_index([("id", ASCENDING)], unique=True)

    await db.clients.create_index([("id", ASCENDING)], unique=True)
    await db.clients.create_index([("client_code", ASCENDING)], unique=True)
    await db.clients.create_index([("name", ASCENDING)])
    await db.clients.create_index([("phone", ASCENDING)])
    await db.clients.create_index([("is_deleted", ASCENDING)])

    await db.dues.create_index([("id", ASCENDING)], unique=True)
    await db.dues.create_index([("client_id", ASCENDING), ("due_date", DESCENDING)])
    await db.dues.create_index([("client_id", ASCENDING), ("is_deleted", ASCENDING)])

    await db.payments.create_index([("id", ASCENDING)], unique=True)
    await db.payments.create_index([("due_id", ASCENDING), ("is_deleted", ASCENDING)])
    await db.payments.create_index([("payment_date", DESCENDING)])

    await db.audit_logs.create_index([("entity_type", ASCENDING), ("entity_id", ASCENDING)])
    await db.audit_logs.create_index([("created_at", DESCENDING)])
