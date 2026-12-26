"""Sign-in tokens.

There are two kinds of visitor:
  patient    gets a private token when they agree to the data notice. It only opens their own data.
  therapist  signs in with THERAPIST_PASSWORD. The therapist screen stays closed until that is set.
"""
from __future__ import annotations

import hmac
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import jwt
from fastapi import HTTPException

from settings import data_dir

_ALGORITHM = "HS256"
_PLACEHOLDERS = {"", "CHANGE_THIS_TO_A_SECURE_RANDOM_SECRET_KEY_FOR_PRODUCTION"}
_secret_cache: Optional[str] = None


def _secret() -> str:
    """JWT_SECRET_KEY, or a random key kept in the data folder so that sign-ins survive a restart."""
    global _secret_cache
    configured = (os.getenv("JWT_SECRET_KEY") or "").strip()
    if configured not in _PLACEHOLDERS:
        return configured
    if _secret_cache is None:
        path = data_dir() / ".jwt_secret"
        try:
            with open(path, "x", encoding="ascii") as f:  # "x" fails if another service has just created it
                f.write(secrets.token_urlsafe(48))
            os.chmod(path, 0o600)
        except FileExistsError:
            pass
        for _ in range(20):
            _secret_cache = path.read_text(encoding="ascii").strip()
            if _secret_cache:
                break
            time.sleep(0.05)  # the other service is still writing it
    return _secret_cache


def _create_token(role: str, subject: str, lifetime: timedelta) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": subject, "role": role, "iat": now, "exp": now + lifetime}, _secret(), algorithm=_ALGORITHM)


def create_patient_token(patient_id: uuid.UUID) -> str:
    return _create_token("patient", str(patient_id), timedelta(days=int(os.getenv("PATIENT_TOKEN_DAYS") or 90)))


def create_therapist_token() -> str:
    return _create_token("therapist", "therapist", timedelta(minutes=int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES") or 480)))


def _read_token(authorization: Optional[str], role: str, expired_is_fine: bool = False) -> Dict[str, Any]:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Please sign in first.")
    try:
        claims = jwt.decode(token.strip(), _secret(), algorithms=[_ALGORITHM],
                            options={"require": ["exp", "sub"], "verify_exp": not expired_is_fine})
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Your sign-in has expired or is not valid.") from None
    if claims.get("role") != role:
        raise HTTPException(status_code=403, detail="You do not have access to this.")
    return claims


def patient_id_from(authorization: Optional[str], expired_is_fine: bool = False) -> uuid.UUID:
    """expired_is_fine is only for deleting: people must always be able to have their data erased."""
    claims = _read_token(authorization, "patient", expired_is_fine)
    try:
        return uuid.UUID(claims["sub"])
    except ValueError:
        raise HTTPException(status_code=401, detail="Your sign-in is not valid.") from None


def require_therapist(authorization: Optional[str]) -> None:
    _read_token(authorization, "therapist")


class TherapistLogin:
    """Checks the therapist password and slows down guessing: five wrong tries lock sign-in for five minutes."""

    MAX_TRIES, LOCK_SECONDS = 5, 300

    def __init__(self) -> None:
        self._wrong_tries: list[float] = []

    @staticmethod
    def enabled() -> bool:
        return bool((os.getenv("THERAPIST_PASSWORD") or "").strip())

    def sign_in(self, password: str) -> str:
        if not self.enabled():
            raise HTTPException(status_code=503, detail="Therapist sign-in is not set up. Set THERAPIST_PASSWORD in the .env file and restart.")
        now = time.monotonic()
        self._wrong_tries = [t for t in self._wrong_tries if now - t < self.LOCK_SECONDS]
        if len(self._wrong_tries) >= self.MAX_TRIES:
            raise HTTPException(status_code=429, detail="Too many wrong passwords. Try again in a few minutes.")
        if not hmac.compare_digest(password.encode("utf-8", "surrogatepass"), os.environ["THERAPIST_PASSWORD"].strip().encode()):
            self._wrong_tries.append(now)
            raise HTTPException(status_code=401, detail="Wrong password.")
        self._wrong_tries.clear()
        return create_therapist_token()
