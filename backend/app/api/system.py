"""System Health, Capabilities & In-App Notification Status API."""
from __future__ import annotations

from fastapi import APIRouter, Request
from sqlalchemy import select

from app.api.deps import DB
from app.core.config import get_settings
from app.core.encryption import encryption_enabled
from app.models.entities import User

router = APIRouter(prefix="/api/v2", tags=["system"])


@router.get("/health")
async def health(db: DB):
    db_ok = True
    try:
        await db.execute(select(User.user_id).limit(1))
    except Exception:
        db_ok = False
    return {
        "status": "healthy" if db_ok else "degraded",
        "service": "mindcare-ai-v2",
        "database": "connected" if db_ok else "unavailable",
    }


@router.get("/info")
async def info(request: Request):
    settings = get_settings()
    providers = request.app.state.llm_gateway.available_providers()
    enc = encryption_enabled()
    return {
        "app_name": settings.app_name,
        "version": "2.0.0",
        "architecture": "modular-monolith",
        "llm_providers_available": providers,
        "default_llm_provider": settings.default_llm_provider,
        "encryption_at_rest": enc,
        "encryption_note": (
            "Sensitive text fields are encrypted with Fernet."
            if enc
            else "DATA_ENCRYPTION_KEY is not set; development database stores text unencrypted."
        ),
        "safety_note": (
            "Crisis detection runs deterministically and independently of LLM calls. "
            "It cannot guarantee catching every emergency."
        ),
        "notifications_channel": "in-app-only (no external SMS/email delivery configured)",
    }
