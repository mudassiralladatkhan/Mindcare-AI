"""MindCare dashboard service (port 8006): what a signed-in therapist can see.

It reads the database that the gateway writes, and changes only one thing: marking an alert as seen.
"""
from __future__ import annotations

import sys
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any, AsyncIterator, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
for _folder in (_HERE, _HERE.parent / "shared"):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from auth import TherapistLogin, require_therapist
from database import (ChatSession, CrisisEvent, DailyMoodLog, GAD7Response, Patient, PHQ9Response, create_engine_for,
                      session_factory, utcnow)
from settings import allowed_origins, run_service, setup_logging

logger = setup_logging("dashboard-service")

DATABASE_PROBLEM = "The database cannot be read right now, so this information is missing. Please try again in a moment."
RISK_LEVELS = ["NONE", "MILD", "MODERATE", "SEVERE", "CRITICAL"]  # calmest first
MOOD_ENTRIES_SHOWN = 30


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # The gateway creates the tables. If it has not started yet, requests here answer 503 until it has.
    engine = create_engine_for()
    app.state.sessions = session_factory(engine)
    app.state.login = TherapistLogin()
    yield
    await engine.dispose()


app = FastAPI(title="MindCare dashboard service", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins(), allow_methods=["GET", "POST"],
                   allow_headers=["Authorization", "Content-Type"])


@app.exception_handler(SQLAlchemyError)
async def database_failed(_request: Request, error: SQLAlchemyError) -> JSONResponse:
    # An empty list here would look like "nobody is at risk", so a failure must be visible.
    logger.error("Database problem: %s", error)
    return JSONResponse(status_code=503, content={"detail": DATABASE_PROBLEM})


async def open_database(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessions() as db:
        try:
            await db.connection()
        except Exception as error:  # a failed PostgreSQL connection is not always reported as a SQLAlchemyError
            logger.error("Cannot connect to the database: %s", error)
            raise HTTPException(status_code=503, detail=DATABASE_PROBLEM) from None
        yield db


Database = Annotated[AsyncSession, Depends(open_database)]


def therapist_only(authorization: Annotated[Optional[str], Header()] = None) -> None:
    require_therapist(authorization)


# Every route added to this router needs a therapist token.
therapist = APIRouter(prefix="/api/dashboard", dependencies=[Depends(therapist_only)])


def label_for(patient_id: uuid.UUID) -> str:
    """People have no names here. A short piece of their random id is enough to tell them apart."""
    return f"Patient {patient_id.hex[:6].upper()}"


def risk_from_score(score: int) -> str:
    """The usual cut-off points, which are the same for PHQ-9 and GAD-7."""
    return "SEVERE" if score >= 15 else "MODERATE" if score >= 10 else "MILD" if score >= 5 else "NONE"


def self_harm_answer(phq9: PHQ9Response) -> Optional[int]:
    return phq9.answers[8] if len(phq9.answers) == 9 else None


def risk_level(open_levels: List[str], last_alert: Optional[CrisisEvent], phq9: Optional[PHQ9Response],
               gad7: Optional[GAD7Response], chat: Optional[ChatSession]) -> str:
    """The most worrying sign we have about a person.

    This only decides who comes first in the list. It is not a clinical score and must not be shown as one.
    """
    signs = ["NONE"] + ["CRITICAL" if level == "CRITICAL" else "SEVERE" for level in open_levels]
    if phq9:
        signs.append(risk_from_score(phq9.total_score))
        if self_harm_answer(phq9):
            signs.append("SEVERE")
    if gad7:
        signs.append(risk_from_score(gad7.total_score))
    if chat and chat.severity in RISK_LEVELS:
        all_seen = last_alert is not None and not open_levels
        signs.append("SEVERE" if chat.severity == "CRITICAL" and all_seen else chat.severity)
    return max(signs, key=RISK_LEVELS.index)


def triage_row(patient: Patient, open_levels: List[str], last_alert: Optional[CrisisEvent], phq9: Optional[PHQ9Response],
               first_phq9: Optional[PHQ9Response], gad7: Optional[GAD7Response], chat: Optional[ChatSession]) -> Dict[str, Any]:
    return {
        "patient_id": str(patient.patient_id),
        "label": label_for(patient.patient_id),
        "risk_level": risk_level(open_levels, last_alert, phq9, gad7, chat),
        "open_alerts": len(open_levels),
        "last_alert": last_alert and {
            "event_id": str(last_alert.event_id), "level": last_alert.level, "category": last_alert.category,
            "trigger_type": last_alert.trigger_type, "created_at": last_alert.created_at,
        },
        "condition": chat.condition if chat else None,
        "severity": chat.severity if chat else None,
        "polyvagal_state": chat.polyvagal_state if chat else None,
        "phq9": phq9 and {
            "score": phq9.total_score, "severity": phq9.severity_label, "self_harm_answer": self_harm_answer(phq9),
            "taken_at": phq9.taken_at, "change_since_first": score_change(first_phq9, phq9),
        },
        "gad7": gad7 and {"score": gad7.total_score, "severity": gad7.severity_label, "taken_at": gad7.taken_at},
        "last_active": patient.last_active,
    }


def score_change(first: Optional[PHQ9Response], latest: Optional[PHQ9Response]) -> Optional[int]:
    """Below zero means fewer symptoms than the first time. None when there is nothing to compare."""
    if first is None or latest is None or first.response_id == latest.response_id:
        return None
    return latest.total_score - first.total_score


def most_urgent_first(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    long_ago = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(rows, reverse=True, key=lambda row: (
        RISK_LEVELS.index(row["risk_level"]), row["last_alert"]["created_at"] if row["last_alert"] else long_ago, row["last_active"]))


def event_row(event: CrisisEvent) -> Dict[str, Any]:
    return {
        "event_id": str(event.event_id), "patient_id": str(event.patient_id), "label": label_for(event.patient_id),
        "source": event.source, "category": event.category, "level": event.level, "trigger_type": event.trigger_type,
        "trigger_text": event.trigger_text, "created_at": event.created_at, "acknowledged_at": event.acknowledged_at,
    }


def checkin_streak(days: List[date], today: date) -> int:
    """How many days in a row have a check-in, up to today or yesterday. Several check-ins on one day count once.

    Days are the person's own calendar days and today is in UTC. India is ahead of UTC, so "tomorrow" can be right.
    """
    checked_in = {day for day in days if day <= today + timedelta(days=1)}
    if not checked_in or max(checked_in) < today - timedelta(days=1):
        return 0
    day, streak = max(checked_in), 0
    while day in checked_in:
        streak += 1
        day -= timedelta(days=1)
    return streak


async def first_per_person(db: AsyncSession, table: Any, order: Any, *conditions: Any) -> Dict[uuid.UUID, Any]:
    """The first row of each person in the given order, with one query for everybody."""
    place = func.row_number().over(partition_by=table.patient_id, order_by=order).label("place")
    numbered = select(table, place).where(*conditions).subquery()
    rows = await db.scalars(select(aliased(table, numbered)).where(numbered.c.place == 1))
    return {row.patient_id: row for row in rows}


class LoginRequest(BaseModel):
    password: str = Field(max_length=5000)


@app.get("/health")
async def health(request: Request) -> Dict[str, str]:
    try:
        async with request.app.state.sessions() as db:
            await db.execute(select(Patient.patient_id).limit(1))  # a real table: an empty database is not usable
        connected = True
    except Exception as error:
        logger.warning("Health check could not read the database: %s", error)
        connected = False
    return {"status": "healthy" if connected else "degraded", "service": "dashboard-service",
            "database": "connected" if connected else "unavailable"}


@app.get("/api/dashboard/status")
async def status() -> Dict[str, bool]:
    return {"sign_in_ready": TherapistLogin.enabled()}


@app.post("/api/dashboard/login")
async def login(body: LoginRequest, request: Request) -> Dict[str, str]:
    return {"access_token": request.app.state.login.sign_in(body.password)}


@therapist.get("/therapist/triage")
async def triage(db: Database) -> Dict[str, Any]:
    patients = (await db.scalars(select(Patient))).all()
    open_levels: Dict[uuid.UUID, List[str]] = {}
    for patient_id, level in await db.execute(
            select(CrisisEvent.patient_id, CrisisEvent.level).where(CrisisEvent.acknowledged_at.is_(None))):
        open_levels.setdefault(patient_id, []).append(level)
    last_alert = await first_per_person(db, CrisisEvent, CrisisEvent.created_at.desc())
    phq9 = await first_per_person(db, PHQ9Response, PHQ9Response.taken_at.desc())
    first_phq9 = await first_per_person(db, PHQ9Response, PHQ9Response.taken_at)
    gad7 = await first_per_person(db, GAD7Response, GAD7Response.taken_at.desc())
    # A chat that was only just opened has no analysis yet and must not hide what the one before it showed.
    chat = await first_per_person(db, ChatSession, ChatSession.started_at.desc(), ChatSession.severity.is_not(None))
    rows = [triage_row(p, open_levels.get(p.patient_id, []), last_alert.get(p.patient_id), phq9.get(p.patient_id),
                       first_phq9.get(p.patient_id), gad7.get(p.patient_id), chat.get(p.patient_id)) for p in patients]
    return {"patients": most_urgent_first(rows), "total": len(rows)}


@therapist.get("/patient/{patient_id}/mood-trend")
async def mood_trend(patient_id: uuid.UUID, db: Database) -> Dict[str, Any]:
    if await db.get(Patient, patient_id) is None:
        raise HTTPException(status_code=404, detail="This person was not found. They may have deleted their data.")
    logs = (await db.scalars(select(DailyMoodLog).where(DailyMoodLog.patient_id == patient_id)
                             .order_by(DailyMoodLog.log_date.desc(), DailyMoodLog.created_at.desc())
                             .limit(MOOD_ENTRIES_SHOWN))).all()
    log_dates = (await db.scalars(select(DailyMoodLog.log_date).where(DailyMoodLog.patient_id == patient_id).distinct())).all()
    phq9 = (await db.scalars(select(PHQ9Response).where(PHQ9Response.patient_id == patient_id).order_by(PHQ9Response.taken_at))).all()
    gad7 = (await db.scalars(select(GAD7Response).where(GAD7Response.patient_id == patient_id).order_by(GAD7Response.taken_at))).all()
    change = score_change(phq9[0], phq9[-1]) if phq9 else None
    return {
        "patient_id": str(patient_id),
        "label": label_for(patient_id),
        "days": [{"date": log.log_date, "mood_score": log.mood_score, "sleep_hours": log.sleep_hours,
                  "stress_level": log.stress_level} for log in reversed(logs)],
        "phq9": [{"taken_at": r.taken_at, "score": r.total_score} for r in phq9],
        "gad7": [{"taken_at": r.taken_at, "score": r.total_score} for r in gad7],
        "phq9_first": phq9[0].total_score if phq9 else None,
        "phq9_latest": phq9[-1].total_score if phq9 else None,
        "phq9_change": change,
        "improved_by_5_or_more": change is not None and change <= -5,
        "checkin_streak_days": checkin_streak(list(log_dates), utcnow().date()),
    }


@therapist.get("/therapist/crisis-log")
async def crisis_log(db: Database, open_only: bool = False) -> Dict[str, Any]:
    query = select(CrisisEvent).order_by(CrisisEvent.created_at.desc())
    if open_only:
        query = query.where(CrisisEvent.acknowledged_at.is_(None))
    return {"events": [event_row(event) for event in await db.scalars(query)]}


@therapist.post("/therapist/crisis-log/{event_id}/acknowledge")
async def acknowledge(event_id: uuid.UUID, db: Database) -> Dict[str, Any]:
    event = await db.get(CrisisEvent, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="This alert was not found. The person may have deleted their data.")
    if event.acknowledged_at is None:  # a second click keeps the time of the first
        event.acknowledged_at = utcnow()
        await db.commit()
    return {"event_id": str(event.event_id), "acknowledged_at": event.acknowledged_at}


@app.get("/api/dashboard/sample")
async def sample() -> Dict[str, Any]:
    """Invented people, built with the same code as the real list so that both always have the same shape."""
    now = utcnow()
    people = [Patient(patient_id=uuid.UUID(int=n), last_active=now - timedelta(hours=n)) for n in (1, 2, 3)]
    ids = [p.patient_id for p in people]
    urgent = CrisisEvent(event_id=uuid.UUID(int=1), patient_id=ids[0], source="chat", category="SELF", level="CRITICAL",
                         trigger_type="EXPLICIT", trigger_text="(invented example of a message that raised an alert)",
                         created_at=now - timedelta(hours=1))
    seen = CrisisEvent(event_id=uuid.UUID(int=2), patient_id=ids[1], source="chat", category="THIRD_PARTY", level="HIGH",
                       trigger_type="THIRD_PARTY_REPORT", trigger_text="(invented example of a message about a worried friend)",
                       created_at=now - timedelta(days=2), acknowledged_at=now - timedelta(days=1))
    first = PHQ9Response(response_id=uuid.UUID(int=1), answers=[2, 2, 2, 2, 2, 2, 2, 2, 0], total_score=16,
                         severity_label="Moderately severe", taken_at=now - timedelta(days=30))
    latest = PHQ9Response(response_id=uuid.UUID(int=2), answers=[2, 1, 1, 2, 1, 1, 1, 1, 0], total_score=10,
                          severity_label="Moderate", taken_at=now - timedelta(days=2))
    anxiety = GAD7Response(total_score=7, severity_label="Mild", taken_at=now - timedelta(days=3))
    rows = [
        triage_row(people[0], ["CRITICAL"], urgent, None, None, None,
                   ChatSession(condition="Depression", severity="CRITICAL", polyvagal_state="DORSAL_VAGAL")),
        triage_row(people[1], [], seen, latest, first, None,
                   ChatSession(condition="Stress", severity="MODERATE", polyvagal_state="SYMPATHETIC")),
        triage_row(people[2], [], None, None, None, anxiety,
                   ChatSession(condition="Anxiety", severity="MILD", polyvagal_state="SYMPATHETIC")),
    ]
    events = [event_row(urgent), event_row(seen)]
    for row in rows + events:
        number = uuid.UUID(row["patient_id"]).int
        row.update(patient_id=f"sample-{number}", label=f"Sample patient {number}")
    return {"sample": True, "notice": "These people are invented, to show how this page works. Nobody here is real.",
            "patients": rows, "events": events}


app.include_router(therapist)


if __name__ == "__main__":
    run_service(app, 8006)
