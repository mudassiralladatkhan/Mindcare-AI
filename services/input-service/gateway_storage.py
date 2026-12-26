"""The gateway's connection to the database, and the few queries several endpoints share."""
from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import false, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from crisis_rules import CrisisResult
from database import (ChatSession, CrisisEvent, DailyMoodLog, GAD7Response, JournalEntry, Message, Patient, PHQ9Response,
                      WellnessFeedback, create_engine_for, create_tables, session_factory, utcnow)

logger = logging.getLogger("gateway")

DATABASE_SECONDS = 3  # the page gives up after 15 seconds and the pipeline needs some of that, so storage must be quick
UNAVAILABLE = "We cannot reach our storage right now. Please try again in a few minutes."


class Database:
    """Opens short database sessions. If the database is down at start-up, every later use tries again."""

    def __init__(self) -> None:
        self.engine: Optional[AsyncEngine] = None
        self._new_session = None
        self._lock = asyncio.Lock()

    async def _prepare(self) -> None:
        async with self._lock:
            if self._new_session is None:
                self.engine = self.engine or create_engine_for()
                await create_tables(self.engine)
                self._new_session = session_factory(self.engine)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """One short piece of database work. Any database problem becomes a 503 with a plain message."""
        try:
            async with asyncio.timeout(DATABASE_SECONDS):
                await self._prepare()
                async with self._new_session() as db:
                    yield db
        except (SQLAlchemyError, OSError, ImportError) as problem:  # a timeout is an OSError, a missing driver an ImportError
            # Only the kind of problem is logged: the full error text can contain what the person wrote.
            logger.error("Database problem: %s", type(problem).__name__)
            raise HTTPException(status_code=503, detail=UNAVAILABLE) from None

    async def works(self) -> bool:
        """True when the tables can be read and written."""
        try:
            async with self.session() as db:
                await db.execute(update(Patient).where(false()).values(consent_given=False))  # changes no rows
                await db.rollback()
            return True
        except HTTPException:
            return False

    async def close(self) -> None:
        if self.engine is not None:
            await self.engine.dispose()


async def open_chat_of(db: AsyncSession, patient_id: uuid.UUID) -> Optional[ChatSession]:
    return await db.scalar(
        select(ChatSession).where(ChatSession.patient_id == patient_id, ChatSession.ended_at.is_(None))
        .order_by(ChatSession.started_at.desc()).limit(1))


async def messages_of(db: AsyncSession, session_id: uuid.UUID) -> List[Message]:
    return list(await db.scalars(select(Message).where(Message.session_id == session_id).order_by(Message.position)))


async def store_alert(db: AsyncSession, patient_id: uuid.UUID, result: CrisisResult, source: str, text: str,
                      session_id: Optional[uuid.UUID] = None) -> None:
    """Record a CRITICAL or HIGH result and flag the chat. Nothing in the gateway ever takes the flag away again."""
    if not result.detected:
        return
    if session_id is None:
        chat = await open_chat_of(db, patient_id)
        session_id = chat.session_id if chat else None
    db.add(CrisisEvent(patient_id=patient_id, session_id=session_id, source=source, category=result.category,
                       level=result.level, trigger_type=result.kind, trigger_text=text))
    if session_id is not None:
        await db.execute(update(ChatSession).where(ChatSession.session_id == session_id).values(crisis_flag=True))


async def save_turn(db: AsyncSession, patient_id: uuid.UUID, session_id: uuid.UUID, text: str, reply: Dict[str, Any],
                    details: Dict[str, Any]) -> bool:
    """Save a message and its reply. False if the person left or took back their consent while we were answering."""
    now = utcnow()
    person = await db.execute(update(Patient).where(Patient.patient_id == patient_id, Patient.consent_given.is_(True))
                              .values(last_active=now))
    if person.rowcount == 0:
        return False
    # Raising the counter first locks the chat, so two messages sent together cannot get the same position.
    await db.execute(update(ChatSession).where(ChatSession.session_id == session_id)
                     .values(message_count=ChatSession.message_count + 2))
    chat = await db.get_one(ChatSession, session_id)

    analysis = reply.get("analysis") or {}
    condition = analysis.get("condition")
    score = analysis.get("sentiment_score")
    if analysis:
        chat.condition = condition
        chat.severity = analysis.get("severity")
        chat.polyvagal_state = analysis.get("polyvagal_state")
    if score is not None:
        chat.avg_sentiment = ((chat.avg_sentiment or 0.0) * chat.sentiment_count + score) / (chat.sentiment_count + 1)
        chat.sentiment_count += 1

    db.add(Message(session_id=session_id, position=chat.message_count - 1, sender="patient", content=text, created_at=now,
                   intent=analysis.get("intent"), sentiment_score=score, condition_pred=condition))
    framework = (reply.get("treatment_plan") or {}).get("framework")
    db.add(Message(session_id=session_id, position=chat.message_count, sender="bot", content=reply["bot_response"],
                   created_at=now, condition_pred=condition, framework_used=framework[:160] if framework else None,
                   details=details))
    return True


def _as_dict(row: Any) -> Dict[str, Any]:
    return {column.key: getattr(row, column.key) for column in row.__mapper__.column_attrs}


async def everything_about(db: AsyncSession, person: Patient) -> Dict[str, Any]:
    """All rows that belong to one person, with every column, oldest first."""
    async def rows(table: Any, time_column: Any) -> List[Dict[str, Any]]:
        found = await db.scalars(select(table).where(table.patient_id == person.patient_id).order_by(time_column))
        return [_as_dict(row) for row in found]

    chats = await rows(ChatSession, ChatSession.started_at)
    for chat in chats:
        chat["messages"] = [_as_dict(m) for m in await messages_of(db, chat["session_id"])]
    return {
        "exported_at": utcnow(),
        "profile": _as_dict(person),
        "chats": chats,
        "alerts": await rows(CrisisEvent, CrisisEvent.created_at),
        "phq9": await rows(PHQ9Response, PHQ9Response.taken_at),
        "gad7": await rows(GAD7Response, GAD7Response.taken_at),
        "mood_logs": await rows(DailyMoodLog, DailyMoodLog.created_at),
        "journal": await rows(JournalEntry, JournalEntry.created_at),
        "wellness_feedback": await rows(WellnessFeedback, WellnessFeedback.created_at),
    }
