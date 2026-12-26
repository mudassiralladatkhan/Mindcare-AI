"""MindCare AI 2.0 — Modular Monolith FastAPI Application."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select

from app.api import assessments, auth, clinician, conversations, crisis, mental_state, progress, support, system
from app.core.config import get_settings
from app.core.db import build_engine, build_session_factory
from app.core.encryption import validate_encryption_key_at_startup
from app.core.security import hash_password
from app.models.entities import Base, ClinicianProfile, User
from app.services.assessment_service import seed_assessments
from app.services.llm_providers import LLMGateway
from app.services.rag_service import seed_resources_and_interventions

logger = logging.getLogger("mindcare.app")


async def _bootstrap_clinician(sessions) -> None:
    settings = get_settings()
    if not (settings.clinician_bootstrap_email and settings.clinician_bootstrap_password):
        return
    async with sessions() as db:
        email = settings.clinician_bootstrap_email.lower()
        existing = await db.scalar(select(User).where(User.email == email))
        if existing is not None:
            return
        clin = User(
            email=email,
            password_hash=hash_password(settings.clinician_bootstrap_password),
            display_name="Lead Clinician",
            role="admin",
            is_anonymous=False,
        )
        db.add(clin)
        await db.flush()
        db.add(ClinicianProfile(user_id=clin.user_id, specialization="Supervising Clinician", verified=True))
        await db.commit()
        logger.info("Bootstrapped admin clinician account from environment variables.")


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        validate_encryption_key_at_startup()
        engine = build_engine(settings.resolved_database_url())
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = build_session_factory(engine)
        app.state.engine = engine
        app.state.sessions = sessions
        app.state.llm_gateway = LLMGateway(settings)
        async with sessions() as db:
            await seed_assessments(db)
            await seed_resources_and_interventions(db)
        await _bootstrap_clinician(sessions)
        yield
        await engine.dispose()

    app = FastAPI(
        title="MindCare AI 2.0 API",
        version="2.0.0",
        description=(
            "Modular mental-health companion combining natural LLM conversation, 3-level mental-state understanding, "
            "independent crisis safety checks, reviewed RAG education, structured assessments, and RBAC clinician tools."
        ),
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    for router in (
        system.router,
        auth.router,
        crisis.router,
        conversations.router,
        mental_state.router,
        support.router,
        assessments.router,
        progress.router,
        clinician.router,
    ):
        app.include_router(router)
    return app


app = create_app()
