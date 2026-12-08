import json
import re

from sqlalchemy import text
from sqlmodel import Session

SENSITIVE_KEY_RE = re.compile(r"(password|token|secret|authorization|cookie)", re.IGNORECASE)
MAX_METADATA_BYTES = 4096


def sanitize_metadata(metadata: dict | None) -> dict:
    sanitized: dict = {}
    for key, value in (metadata or {}).items():
        if SENSITIVE_KEY_RE.search(str(key)):
            continue
        try:
            encoded = json.dumps(value)
        except (TypeError, ValueError):
            continue
        if len(encoded.encode()) <= MAX_METADATA_BYTES:
            sanitized[str(key)] = value
    return sanitized


def write_audit(
    session: Session,
    *,
    organization_id: str,
    actor_id: str,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    """Append an audit row in the caller's transaction (append-only table)."""
    session.execute(
        text(
            "INSERT INTO audit_logs (organization_id, actor_id, action, entity_type, entity_id, metadata) "
            "VALUES (:org, :actor, :action, :entity_type, :entity_id, CAST(:metadata AS jsonb))"
        ),
        {
            "org": organization_id,
            "actor": actor_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "metadata": json.dumps(sanitize_metadata(metadata)),
        },
    )