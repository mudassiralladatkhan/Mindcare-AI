"""Database tables and connection, shared by the gateway and the dashboard service.

SQLite is used by default (data/mindcare.db). Set DATABASE_URL to use PostgreSQL instead.
database/schema.sql is generated from this file: python services/shared/database.py > database/schema.sql

The contents are not encrypted. Anyone who can open the database file can read it, so protect the computer and
the data folder it lives in.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (JSON, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Integer, String, Text,
                        TypeDecorator, Uuid, delete, event, text)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from settings import database_url


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UtcDateTime(TypeDecorator):
    """Always stores UTC and always gives back a time that says it is UTC. SQLite drops time zones on its own."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: Optional[datetime], dialect: Any) -> Optional[datetime]:
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

    def process_result_value(self, value: Optional[datetime], dialect: Any) -> Optional[datetime]:
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {uuid.UUID: Uuid, datetime: UtcDateTime, List[str]: JSON, Dict[str, Any]: JSON}


def _patient_key() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("patients.patient_id", ondelete="CASCADE"), index=True)


class Patient(Base):
    """A person using the app. There is no name, email or password: they are known only by a random id."""
    __tablename__ = "patients"
    patient_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    consent_given: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_changed_at: Mapped[Optional[datetime]]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_active: Mapped[datetime] = mapped_column(default=utcnow)


class ChatSession(Base):
    __tablename__ = "sessions"
    session_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = _patient_key()
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    ended_at: Mapped[Optional[datetime]]
    # The latest analysis in this chat
    condition: Mapped[Optional[str]] = mapped_column(String(60))
    severity: Mapped[Optional[str]] = mapped_column(String(20))
    polyvagal_state: Mapped[Optional[str]] = mapped_column(String(30))
    # Averages and totals over the whole chat
    avg_sentiment: Mapped[Optional[float]] = mapped_column(Float)
    sentiment_count: Mapped[int] = mapped_column(Integer, default=0)
    message_count: Mapped[int] = mapped_column(Integer, default=0)
    # Set by the first alert and never cleared by later messages
    crisis_flag: Mapped[bool] = mapped_column(Boolean, default=False)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (CheckConstraint("sender IN ('patient', 'bot')", name="ck_messages_sender"),)
    message_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.session_id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)  # 1, 2, 3 ... within the chat, so the order never depends on the clock
    sender: Mapped[str] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)
    intent: Mapped[Optional[str]] = mapped_column(String(40))
    sentiment_score: Mapped[Optional[float]] = mapped_column(Float)
    condition_pred: Mapped[Optional[str]] = mapped_column(String(60))
    framework_used: Mapped[Optional[str]] = mapped_column(String(160))
    details: Mapped[Optional[Dict[str, Any]]]  # for bot replies: what the page needs to show the message again
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class CrisisEvent(Base):
    __tablename__ = "crisis_events"
    event_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = _patient_key()
    session_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("sessions.session_id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(20))        # chat, voice, mood_scale, daily_note, journal, feedback, phq9
    category: Mapped[str] = mapped_column(String(20))      # SELF, OVERDOSE, THIRD_PARTY, MEDICAL
    level: Mapped[str] = mapped_column(String(10))         # CRITICAL, HIGH
    trigger_type: Mapped[str] = mapped_column(String(30))  # EXPLICIT, IMPLICIT, AMBIVALENT, MODEL, QUESTIONNAIRE ...
    trigger_text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    acknowledged_at: Mapped[Optional[datetime]]


class PHQ9Response(Base):
    __tablename__ = "phq9_responses"
    response_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = _patient_key()
    answers: Mapped[List[int]] = mapped_column(JSON)  # nine numbers, 0 to 3; the last one is about self-harm
    total_score: Mapped[int] = mapped_column(Integer)
    severity_label: Mapped[str] = mapped_column(String(30))
    taken_at: Mapped[datetime] = mapped_column(default=utcnow)


class GAD7Response(Base):
    __tablename__ = "gad7_responses"
    response_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = _patient_key()
    answers: Mapped[List[int]] = mapped_column(JSON)  # seven numbers, 0 to 3
    total_score: Mapped[int] = mapped_column(Integer)
    severity_label: Mapped[str] = mapped_column(String(30))
    taken_at: Mapped[datetime] = mapped_column(default=utcnow)


class DailyMoodLog(Base):
    __tablename__ = "daily_mood_logs"
    log_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = _patient_key()
    log_date: Mapped[date] = mapped_column(Date)  # the person's own calendar day, sent by the page
    mood_score: Mapped[int] = mapped_column(Integer)  # 1 (worst) to 10 (best)
    sleep_hours: Mapped[Optional[float]] = mapped_column(Float)
    sleep_quality: Mapped[Optional[str]] = mapped_column(String(30))
    stress_level: Mapped[Optional[int]] = mapped_column(Integer)  # 1 (calm) to 5 (severe)
    activities: Mapped[List[str]] = mapped_column(default=list)
    reflection_note: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class JournalEntry(Base):
    """Notes people write in an exercise or about patterns they notice."""
    __tablename__ = "journal_entries"
    entry_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = _patient_key()
    kind: Mapped[str] = mapped_column(String(20))  # exercise or pattern
    title: Mapped[str] = mapped_column(String(160))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class WellnessFeedback(Base):
    __tablename__ = "wellness_feedback"
    feedback_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = _patient_key()
    exercise_id: Mapped[str] = mapped_column(String(60))
    exercise_title: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(30))
    helpfulness: Mapped[str] = mapped_column(String(30))  # VERY_HELPFUL, SOMEWHAT_HELPFUL, NEUTRAL, NOT_HELPFUL
    feedback_notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


def create_engine_for(url: Optional[str] = None) -> AsyncEngine:
    engine = create_async_engine(url or database_url(), pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine.sync_engine, "connect")
        def _prepare(connection: Any, _record: Any) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")    # SQLite ignores foreign keys, and so deletes too little, without this
            cursor.execute("PRAGMA journal_mode=WAL")   # lets the dashboard read while the gateway writes
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA secure_delete=ON")   # overwrite deleted text instead of only marking its place as free
            cursor.close()
    return engine


def session_factory(engine: AsyncEngine) -> "async_sessionmaker[AsyncSession]":
    return async_sessionmaker(engine, expire_on_commit=False)


async def create_tables(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


async def erase_patient(db: AsyncSession, patient_id: uuid.UUID) -> bool:
    """Permanently delete a person and everything stored about them. Returns False if there was nothing to delete."""
    done = await db.execute(delete(Patient).where(Patient.patient_id == patient_id))  # every other table cascades
    await db.commit()
    if db.get_bind().dialect.name == "sqlite":
        # The write-ahead log still holds the old text. This empties it, unless somebody else is reading right now;
        # then it happens at a later checkpoint.
        try:
            await db.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
        except SQLAlchemyError:
            logging.getLogger(__name__).warning("The write-ahead log could not be emptied after a deletion")
    return done.rowcount > 0


def schema_sql() -> str:
    """The PostgreSQL version of the tables above."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex, CreateTable

    dialect = postgresql.dialect()
    parts = ["-- MindCare AI database for PostgreSQL.",
             "-- Generated from services/shared/database.py. Do not edit by hand; run:",
             "--   python services/shared/database.py > database/schema.sql",
             "-- The gateway creates these tables on its own at start-up, so running this file is optional.", ""]
    for table in Base.metadata.sorted_tables:
        sql = str(CreateTable(table, if_not_exists=True).compile(dialect=dialect)).strip()
        parts.append("\n".join(line.rstrip() for line in sql.splitlines()).replace("\t", "    ") + ";\n")
        parts += [str(CreateIndex(i, if_not_exists=True).compile(dialect=dialect)) + ";" for i in sorted(table.indexes, key=lambda i: i.name)]
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


if __name__ == "__main__":
    print(schema_sql(), end="")
