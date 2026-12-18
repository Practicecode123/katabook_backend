"""MongoDB Atlas client, database accessor, and index management."""

import certifi
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database

from app.config import get_settings

settings = get_settings()

_client: MongoClient | None = None


def get_mongo_client() -> MongoClient:
    """Return a singleton MongoClient configured for MongoDB Atlas."""
    global _client
    if _client is None:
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
        client = MongoClient(settings.mongodb_uri, **kwargs)
        client.admin.command("ping")
        _client = client
    return _client


def get_db() -> Database:
    """Return the configured MongoDB database instance."""
    client = get_mongo_client()
    return client[settings.mongodb_db_name]


def ensure_indexes(db: Database) -> None:
    """Create production indexes for all collections."""
    db.users.create_index([("email", ASCENDING)], unique=True)
    db.users.create_index([("id", ASCENDING)], unique=True)

    db.clients.create_index([("id", ASCENDING)], unique=True)
    db.clients.create_index([("client_code", ASCENDING)], unique=True)
    db.clients.create_index([("name", ASCENDING)])
    db.clients.create_index([("phone", ASCENDING)])
    db.clients.create_index([("is_deleted", ASCENDING)])

    db.dues.create_index([("id", ASCENDING)], unique=True)
    db.dues.create_index([("client_id", ASCENDING), ("is_deleted", ASCENDING)])
    db.dues.create_index([("due_date", DESCENDING)])

    db.payments.create_index([("id", ASCENDING)], unique=True)
    db.payments.create_index([("due_id", ASCENDING), ("is_deleted", ASCENDING)])
    db.payments.create_index([("payment_date", DESCENDING)])

    db.audit_logs.create_index([("entity_type", ASCENDING), ("entity_id", ASCENDING)])
    db.audit_logs.create_index([("created_at", DESCENDING)])
