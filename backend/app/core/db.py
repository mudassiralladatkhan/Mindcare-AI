"""Async SQLAlchemy engine & session lifecycle for MindCare AI 2.0."""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings


def build_engine(url: Optional[str] = None) -> AsyncEngine:
    target = url or get_settings().resolved_database_url()
    engine = create_async_engine(target, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine.sync_engine, "connect")
        def _sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA secure_delete=ON")
            cursor.close()
    return engine


def build_session_factory(engine: AsyncEngine) -> "async_sessionmaker[AsyncSession]":
    return async_sessionmaker(engine, expire_on_commit=False)
