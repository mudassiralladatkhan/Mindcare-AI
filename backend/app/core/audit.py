"""Structured security & privacy audit logging (never records message plaintext)."""
from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import AuditLog


async def record_audit(
    db: AsyncSession,
    action: str,
    *,
    actor_user_id: Optional[uuid.UUID] = None,
    actor_role: Optional[str] = None,
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """Append an immutable audit log entry without storing private health text."""
    db.add(
        AuditLog(
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata_json=metadata or {},
        )
    )
