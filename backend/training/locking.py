import hashlib
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session


def lock_client(db: Session, client_id: UUID) -> None:
    digest = hashlib.sha256(f"training-client:{client_id}".encode()).digest()
    key = int.from_bytes(digest[:8], signed=True)
    db.execute(text("select pg_advisory_xact_lock(:key)"), {"key": key})
