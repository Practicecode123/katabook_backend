import uuid
from datetime import datetime, timezone
from pymongo.database import Database


def record_audit(
    db: Database,
    *,
    user_id: str | None,
    action: str,
    entity_type: str,
    entity_id: str,
    old_data: dict | None = None,
    new_data: dict | None = None,
) -> None:
    """Append an immutable audit log document to MongoDB."""
    db.audit_logs.insert_one(
        {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "old_data": old_data,
            "new_data": new_data,
            "created_at": datetime.now(timezone.utc),
        }
    )
