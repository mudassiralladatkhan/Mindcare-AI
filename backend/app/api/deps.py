"""Shared FastAPI dependencies (DB session, authentication, RBAC, consent)."""
from __future__ import annotations

import uuid
from typing import Annotated, AsyncIterator, Callable, Optional

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token, extract_bearer
from app.models.entities import ConsentRecord, User


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessions() as session:
        yield session


DB = Annotated[AsyncSession, Depends(get_db)]


async def current_user(
    db: DB,
    authorization: Annotated[Optional[str], Header()] = None,
) -> User:
    token = extract_bearer(authorization)
    claims = decode_token(token, expected_type="access")
    try:
        uid = uuid.UUID(claims["sub"])
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid user identifier.") from None
    user = await db.get(User, uid)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Account not found or inactive.")
    if claims.get("tv", 0) != user.token_version:
        raise HTTPException(status_code=401, detail="Your sign-in has expired or is not valid.")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require_roles(*allowed_roles: str) -> Callable:
    async def _guard(user: CurrentUser) -> User:
        if user.role not in allowed_roles:
            raise HTTPException(status_code=403, detail="You do not have permission for this action.")
        return user

    return _guard


async def latest_consent(db: AsyncSession, user_id: uuid.UUID) -> Optional[ConsentRecord]:
    return await db.scalar(
        select(ConsentRecord)
        .where(ConsentRecord.user_id == user_id)
        .order_by(desc(ConsentRecord.recorded_at))
        .limit(1)
    )


async def require_storage_consent(db: DB, user: CurrentUser) -> User:
    consent = await latest_consent(db, user.user_id)
    if not consent or not consent.data_storage_consent:
        raise HTTPException(
            status_code=403,
            detail="Please review and accept data storage consent in Settings before saving personal records.",
        )
    return user


ConsentedUser = Annotated[User, Depends(require_storage_consent)]
