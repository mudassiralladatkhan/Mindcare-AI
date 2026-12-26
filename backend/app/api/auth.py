"""Authentication, Guest Start, Token Refresh & Consent Management endpoints."""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentUser, DB, latest_consent
from app.core.audit import record_audit
from app.core.security import create_token, decode_token, hash_password, verify_password
from app.models.entities import ConsentRecord, User, utcnow

router = APIRouter(prefix="/api/v2/auth", tags=["auth"])

# A fixed, valid-format hash to verify against when no account exists, so a login attempt for an
# unregistered email costs the same scrypt time as a wrong password for a real one. Without this,
# the "user is None" branch below would return instantly while a real account pays the hashing
# cost, letting a timing difference reveal which emails are registered.
_DUMMY_PASSWORD_HASH = hash_password(uuid.uuid4().hex)


class RegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field("Member", min_length=1, max_length=120)
    data_storage_consent: bool = False
    external_llm_consent: bool = False
    clinician_share_consent: bool = False
    transcript_review_consent: bool = False
    longitudinal_memory_consent: bool = False


class GuestIn(BaseModel):
    display_name: str = Field("Guest", min_length=1, max_length=120)
    data_storage_consent: bool = True
    external_llm_consent: bool = False


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=10)


class ConsentIn(BaseModel):
    data_storage_consent: bool
    external_llm_consent: bool = False
    clinician_share_consent: bool = False
    transcript_review_consent: bool = False
    longitudinal_memory_consent: bool = False


def _user_payload(user: User, consent: Optional[ConsentRecord]) -> dict:
    return {
        "user_id": str(user.user_id),
        "email": user.email,
        "display_name": user.display_name,
        "role": user.role,
        "is_anonymous": user.is_anonymous,
        "preferred_language": user.preferred_language,
        "country_code": user.country_code,
        "consent": {
            "data_storage_consent": bool(consent and consent.data_storage_consent),
            "external_llm_consent": bool(consent and consent.external_llm_consent),
            "clinician_share_consent": bool(consent and consent.clinician_share_consent),
            "transcript_review_consent": bool(consent and consent.transcript_review_consent),
            "longitudinal_memory_consent": bool(consent and consent.longitudinal_memory_consent),
            "recorded_at": consent.recorded_at.isoformat() if consent else None,
        },
    }


def _tokens(user: User) -> dict:
    return {
        "access_token": create_token(user.user_id, user.role, "access", token_version=user.token_version),
        "refresh_token": create_token(user.user_id, user.role, "refresh", token_version=user.token_version),
        "token_type": "bearer",
    }


@router.post("/register", status_code=201)
async def register(body: RegisterIn, db: DB):
    email = body.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=422, detail="Please enter a valid email address.")
    existing = await db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise HTTPException(status_code=409, detail="An account with that email already exists.")
    user = User(
        email=email,
        password_hash=hash_password(body.password),
        display_name=body.display_name.strip(),
        role="patient",
        is_anonymous=False,
    )
    db.add(user)
    await db.flush()
    consent = ConsentRecord(
        user_id=user.user_id,
        data_storage_consent=body.data_storage_consent,
        external_llm_consent=body.external_llm_consent,
        clinician_share_consent=body.clinician_share_consent,
        transcript_review_consent=body.transcript_review_consent,
        longitudinal_memory_consent=body.longitudinal_memory_consent,
    )
    db.add(consent)
    await record_audit(db, "auth.register", actor_user_id=user.user_id, actor_role=user.role, target_type="user", target_id=str(user.user_id))
    await db.commit()
    return {**_tokens(user), "user": _user_payload(user, consent)}


@router.post("/guest", status_code=201)
async def start_guest(body: GuestIn, db: DB):
    user = User(display_name=body.display_name.strip(), role="patient", is_anonymous=True)
    db.add(user)
    await db.flush()
    consent = ConsentRecord(
        user_id=user.user_id,
        data_storage_consent=body.data_storage_consent,
        external_llm_consent=body.external_llm_consent,
        longitudinal_memory_consent=body.data_storage_consent,
    )
    db.add(consent)
    await record_audit(db, "auth.guest_start", actor_user_id=user.user_id, actor_role=user.role)
    await db.commit()
    return {**_tokens(user), "user": _user_payload(user, consent)}


@router.post("/login")
async def login(body: LoginIn, db: DB):
    email = body.email.strip().lower()
    user = await db.scalar(select(User).where(User.email == email))
    password_ok = verify_password(body.password, user.password_hash if user and user.password_hash else _DUMMY_PASSWORD_HASH)
    if user is None or not user.password_hash or not password_ok:
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="This account is inactive.")
    user.last_active = utcnow()
    consent = await latest_consent(db, user.user_id)
    await record_audit(db, "auth.login", actor_user_id=user.user_id, actor_role=user.role)
    await db.commit()
    return {**_tokens(user), "user": _user_payload(user, consent)}


@router.post("/refresh")
async def refresh(body: RefreshIn, db: DB):
    claims = decode_token(body.refresh_token, expected_type="refresh")
    user = await db.get(User, uuid.UUID(claims["sub"]))
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Account not found or inactive.")
    if claims.get("tv", 0) != user.token_version:
        raise HTTPException(status_code=401, detail="Your sign-in has expired or is not valid.")
    return _tokens(user)


@router.post("/logout")
async def logout(user: CurrentUser, db: DB):
    # Invalidate every access/refresh token issued before this moment, so a stolen or
    # shared-device session actually stops working instead of staying valid until it expires.
    user.token_version += 1
    await record_audit(db, "auth.logout", actor_user_id=user.user_id, actor_role=user.role)
    await db.commit()
    return {"logged_out": True}


@router.get("/me")
async def me(user: CurrentUser, db: DB):
    consent = await latest_consent(db, user.user_id)
    return _user_payload(user, consent)


@router.put("/consent")
async def update_consent(body: ConsentIn, user: CurrentUser, db: DB):
    consent = ConsentRecord(
        user_id=user.user_id,
        data_storage_consent=body.data_storage_consent,
        external_llm_consent=body.external_llm_consent,
        clinician_share_consent=body.clinician_share_consent,
        transcript_review_consent=body.transcript_review_consent,
        longitudinal_memory_consent=body.longitudinal_memory_consent,
    )
    db.add(consent)
    await record_audit(
        db,
        "consent.updated",
        actor_user_id=user.user_id,
        actor_role=user.role,
        metadata={
            "storage": body.data_storage_consent,
            "external_llm": body.external_llm_consent,
            "clinician_share": body.clinician_share_consent,
            "transcript_review": body.transcript_review_consent,
        },
    )
    await db.commit()
    return _user_payload(user, consent)
