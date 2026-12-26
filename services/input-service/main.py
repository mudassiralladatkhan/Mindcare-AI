"""MindCare AI gateway, port 8001: the one service the page talks to.

It checks who is asking, whether they agreed to their data being stored, and whether what they wrote sounds like
someone in danger. The conversation itself is worked out by the pipeline in orchestrator.py.

One rule comes before all others: if someone may be in danger, they get the helplines, even when they are not
signed in, have not agreed to storage, or the database is down.
"""
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _folder in (_HERE, _HERE.parent / "shared"):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

import asyncio
import re
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Annotated, Any, Dict, List, Literal, Optional, Tuple

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, BeforeValidator, Field, StringConstraints
from sqlalchemy import select

from auth import create_patient_token, patient_id_from
from crisis_rules import CrisisResult, build_alert, check_text, possible_risk
from database import (ChatSession, DailyMoodLog, GAD7Response, JournalEntry, Message, Patient, PHQ9Response,
                      WellnessFeedback, erase_patient, utcnow)
from gateway_safety import alert_only_reply, check_raw_body, check_writing, not_saved_note, worse_of
from gateway_storage import Database, everything_about, messages_of, open_chat_of, save_turn, store_alert
from mood_patterns import chat_summary, find_patterns
from multimodal_fusion import MoodCheckin
from orchestrator import Pipeline, TurnInput
from questionnaires import SELF_HARM_ANSWERS, max_score, score
from settings import allowed_origins, run_service, service_url, setup_logging
from voice_analyzer import VoiceInput
from wellness_picks import EXERCISES, LIBRARY, recommend

logger = setup_logging("gateway")

MAX_TEXT = 5000
HISTORY_MESSAGES = 12          # how much of the chat the pipeline sees
ALERT_MEMORY = timedelta(hours=24)
INFO_CACHE_SECONDS = 5
INDIA_UTC_OFFSET_MINUTES = 330
REPLY_FIELDS_TO_KEEP = ("stage_number", "stage_label", "crisis_flag", "alert", "note", "analysis", "treatment_plan")
TOO_LONG = f"That is longer than we can read at once. Please keep it under {MAX_TEXT:,} characters."
OUR_FAULT = "Something went wrong on our side. Please try again in a moment."


# ---------- Start-up ----------

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.database = Database()
    app.state.pipeline = Pipeline()
    app.state.http = httpx.AsyncClient(timeout=2, trust_env=False)
    app.state.info, app.state.info_until, app.state.info_lock = None, 0.0, asyncio.Lock()
    if not await app.state.database.works():
        logger.error("The database is not available yet. Alerts still work; everything else will retry.")
    yield
    await app.state.pipeline.aclose()
    await app.state.http.aclose()
    await app.state.database.close()


app = FastAPI(title="MindCare AI gateway", version="3.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins(), allow_methods=["GET", "POST", "PUT", "DELETE"],
                   allow_headers=["Authorization", "Content-Type"])


# ---------- What the page sends ----------

def _clean(value: Any) -> Any:
    """Drop what a database cannot store: half an emoji (left by cutting text short) and zero characters."""
    return value.encode("utf-8", "ignore").decode("utf-8").replace("\x00", "") if isinstance(value, str) else value


def _text(longest: int, shortest: int = 0) -> Any:
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=shortest, max_length=longest), BeforeValidator(_clean)]


Answer = Annotated[int, Field(ge=0, le=3, strict=True)]
Authorization = Annotated[Optional[str], Header()]


class ConsentIn(BaseModel):
    consent_given: bool = False


class ChatRequest(BaseModel):
    message: Optional[_text(MAX_TEXT)] = None
    session_id: Optional[uuid.UUID] = None
    voice_input: Optional[VoiceInput] = None
    self_reported_mood: Optional[MoodCheckin] = None
    allow_external_ai: bool = False


class PHQ9Submission(BaseModel):
    answers: List[Answer] = Field(min_length=9, max_length=9)


class GAD7Submission(BaseModel):
    answers: List[Answer] = Field(min_length=7, max_length=7)


OLDEST_MOOD_LOG_DAYS = 31


class MoodLogIn(BaseModel):
    log_date: date
    mood_score: int = Field(ge=1, le=10)
    sleep_hours: Optional[float] = Field(None, ge=0, le=24)
    sleep_quality: Optional[_text(30)] = None
    stress_level: Optional[int] = Field(None, ge=1, le=5)
    activities: List[_text(60)] = Field(default_factory=list, max_length=30)
    reflection_note: Optional[_text(MAX_TEXT)] = None


class JournalIn(BaseModel):
    kind: Literal["exercise", "pattern"]
    title: _text(160, shortest=1)
    text: _text(MAX_TEXT, shortest=1)


class RecommendIn(BaseModel):
    expressed_need: Literal["ACUTE_PANIC", "LOW_ENERGY", "WORK_STRESS", "RACING_THOUGHTS_SLEEP", "QUICK_RESET"]
    preferred_time_mins: int = Field(5, ge=1, le=240)
    category_preference: Optional[Literal["BREATHWORK", "SOMATIC", "JOURNALING"]] = None


class FeedbackIn(BaseModel):
    exercise_id: str
    helpfulness: Literal["VERY_HELPFUL", "SOMEWHAT_HELPFUL", "NEUTRAL", "NOT_HELPFUL"]
    feedback_notes: Optional[_text(MAX_TEXT)] = None


# ---------- When something goes wrong ----------

def _reason(problem: Exception) -> str:
    """What to tell the person. Unexpected errors are logged by type only, as their text can hold private words."""
    if isinstance(problem, HTTPException):
        return str(problem.detail)
    logger.error("Unexpected problem: %s", type(problem).__name__)
    return OUR_FAULT


def not_saved(problem: Exception, alert: Optional[Dict[str, Any]], **answer: Any) -> JSONResponse:
    """The save failed or was refused. With an alert, still answer normally so that the helplines are shown."""
    if alert is None:
        raise problem
    return JSONResponse(jsonable_encoder({**answer, "alert": alert, "saved": False, "note": not_saved_note(_reason(problem))}))


def _explain(error: Dict[str, Any]) -> str:
    field = next((str(p) for p in reversed(error["loc"]) if isinstance(p, str) and p != "body"), "")
    if error["type"] == "json_invalid" or not field:
        return "We could not read that request."
    if error["type"] == "string_too_long" and error["ctx"]["max_length"] == MAX_TEXT:
        return TOO_LONG
    name = field.replace("_", " ")
    if error["type"] in ("missing", "string_too_short"):
        return f"Please fill in \"{name}\"."
    problem = re.sub(r"^(Value error, |(Input|String|List|Value) should )", lambda m: "it should " if m[2] else "", error["msg"])
    return f"Please check \"{name}\": {problem}."


@app.exception_handler(RequestValidationError)
async def on_unreadable_request(request: Request, problem: RequestValidationError) -> JSONResponse:
    reason = _explain(problem.errors()[0])
    alert = build_alert(check_raw_body(problem.body))
    if alert is None:
        return JSONResponse({"detail": reason}, status_code=422)
    if request.url.path == "/api/chat":
        return JSONResponse(finish_reply(alert_only_reply(alert, reason), None, saved=False))
    return not_saved(HTTPException(422, reason), alert)


@app.exception_handler(Exception)
async def on_unexpected_problem(_request: Request, _problem: Exception) -> JSONResponse:
    return JSONResponse({"detail": OUR_FAULT}, status_code=500)


# ---------- Who is asking ----------

@asynccontextmanager
async def signed_in(authorization: Optional[str], expired_is_fine: bool = False):
    """Opens the database for the person the token belongs to. Gives (db, person)."""
    patient_id = patient_id_from(authorization, expired_is_fine)
    async with app.state.database.session() as db:
        person = await db.get(Patient, patient_id)
        if person is None:
            raise HTTPException(401, "We could not find your record. It may have been deleted. Please start again.")
        yield db, person


def require_consent(person: Patient) -> None:
    if not person.consent_given:
        raise HTTPException(403, "Please agree to the data notice first. Without it we do not store anything new.")


@asynccontextmanager
async def saving(authorization: Optional[str]):
    """Like signed_in, for storing something new: needs consent, and commits at the end."""
    async with signed_in(authorization) as (db, person):
        require_consent(person)
        person.last_active = utcnow()
        yield db, person
        await db.commit()


# ---------- Status ----------

@app.get("/health")
async def health():
    works = await app.state.database.works()
    return {"status": "healthy" if works else "degraded", "service": "gateway", "database": "connected" if works else "unavailable"}


async def _dashboard_status() -> Dict[str, Any]:
    try:
        answer = await app.state.http.get(service_url("DASHBOARD", 8006) + "/health")
        healthy = answer.status_code == 200 and answer.json().get("status") == "healthy"
        return {"online": answer.status_code == 200, "detail": "Running" if healthy else "Running, but reporting a problem"}
    except (httpx.HTTPError, ValueError):
        return {"online": False, "detail": "Not reachable"}


@app.get("/api/info")
async def info():
    state = app.state
    async with state.info_lock:  # many pages asking at once cause only one round of checks
        if state.info is None or time.monotonic() >= state.info_until:
            database_works, services, dashboard, external_ai = await asyncio.gather(
                state.database.works(), state.pipeline.service_status(), _dashboard_status(), state.pipeline.external_ai())
            state.info = {"external_ai": external_ai, "services": {
                "gateway": {"online": True, "detail": "Running"},
                "database": {"online": database_works, "detail": "Connected" if database_works else "Not reachable, so nothing can be saved"},
                **services,
                "dashboard": dashboard,
            }}
            state.info_until = time.monotonic() + INFO_CACHE_SECONDS
        return state.info


# ---------- Session and consent ----------

@app.post("/api/session", status_code=201)
async def start(body: ConsentIn):
    if not body.consent_given:
        raise HTTPException(403, "Please agree to the data notice first. Nothing has been stored.")
    async with app.state.database.session() as db:
        person = Patient(consent_given=True, consent_changed_at=utcnow())
        db.add(person)
        await db.flush()
        chat = ChatSession(patient_id=person.patient_id)
        db.add(chat)
        await db.commit()
    return {"patient_id": person.patient_id, "session_id": chat.session_id,
            "access_token": create_patient_token(person.patient_id), "consent_given": True}


@app.get("/api/session")
async def current_session(authorization: Authorization = None):
    async with signed_in(authorization) as (db, person):
        chat = await open_chat_of(db, person.patient_id)
        messages = await messages_of(db, chat.session_id) if chat else []
    return {
        "patient_id": person.patient_id,
        "access_token": create_patient_token(person.patient_id),  # a fresh one, so that people who keep coming back stay signed in
        "consent_given": person.consent_given,
        "session_id": chat.session_id if chat else None,
        "messages": [{"message_id": m.message_id, "sender": m.sender, "content": m.content, "created_at": m.created_at,
                      "details": m.details} for m in messages],
    }


@app.post("/api/session/new", status_code=201)
async def new_session(authorization: Authorization = None):
    async with saving(authorization) as (db, person):
        while chat := await open_chat_of(db, person.patient_id):
            chat.ended_at = utcnow()
        chat = ChatSession(patient_id=person.patient_id)
        db.add(chat)
    return {"session_id": chat.session_id}


@app.put("/api/consent")
async def change_consent(body: ConsentIn, authorization: Authorization = None):
    async with signed_in(authorization) as (db, person):
        if person.consent_given != body.consent_given:
            person.consent_given, person.consent_changed_at = body.consent_given, utcnow()
            await db.commit()
    return {"consent_given": body.consent_given}


# ---------- Chat ----------

def finish_reply(reply: Dict[str, Any], session_id: Optional[uuid.UUID], saved: bool) -> Dict[str, Any]:
    return jsonable_encoder({**reply, "session_id": session_id, "saved": saved, "processed_at": utcnow()})


def _describe_mood(mood: MoodCheckin) -> str:
    text = f"Mood check-in: {mood.mood_score} out of 10"
    if mood.energy_level:
        text += f", {mood.energy_level.lower()} energy"
    if mood.primary_concern:
        text += f". On my mind: {_clean(mood.primary_concern)}"
    return text


async def _chat_to_use(db, person: Patient, wanted: Optional[uuid.UUID]) -> ChatSession:
    if wanted is not None:
        chat = await db.get(ChatSession, wanted)
        if chat is None or chat.patient_id != person.patient_id:
            raise HTTPException(403, "This chat does not belong to you.")
        if chat.ended_at is None:
            return chat
    chat = await open_chat_of(db, person.patient_id)
    if chat is None:
        chat = ChatSession(patient_id=person.patient_id)
        db.add(chat)
        await db.commit()
    return chat


def _last_alert(messages: List[Message]) -> Tuple[Optional[int], Optional[str]]:
    """(how many messages ago the last alert was, its type). 0 means the previous message raised it."""
    replies = [m for m in reversed(messages) if m.sender == "bot" and m.created_at > utcnow() - ALERT_MEMORY]
    for turns, reply in enumerate(replies):
        details = reply.details or {}
        if details.get("crisis_flag"):
            return turns, (details.get("alert") or {}).get("type")
    return None, None


@app.post("/api/chat")
async def chat(body: ChatRequest, authorization: Authorization = None):
    typed = body.message or ""
    spoken = (_clean(body.voice_input.transcript) or "").strip() if body.voice_input else ""
    mood = body.self_reported_mood
    if not (typed or spoken or mood):
        raise HTTPException(400, "Please write or say something, or share how your mood is.")

    found = check_writing(typed, spoken, mood.primary_concern if mood else None, mood_score=mood.mood_score if mood else None)
    try:
        return await _answer(body, authorization, typed, spoken, found)
    except Exception as problem:
        alert = build_alert(found)
        if alert is None:
            raise
        return finish_reply(alert_only_reply(alert, _reason(problem)), None, saved=False)


async def _answer(body: ChatRequest, authorization: Optional[str], typed: str, spoken: str, found: CrisisResult) -> Dict[str, Any]:
    async with signed_in(authorization) as (db, person):
        require_consent(person)
        session = await _chat_to_use(db, person, body.session_id)
        earlier = await messages_of(db, session.session_id)
    # The database is closed again here: the other services can be slow, and there are only a few connections.
    turns_since_alert, alert_type = _last_alert(earlier)
    turn = TurnInput(
        text=typed or spoken,  # typed words come first: people correct what the microphone misheard
        voice=body.voice_input,
        mood=body.self_reported_mood,
        history=[{"role": "user" if m.sender == "patient" else "assistant", "content": m.content} for m in earlier[-HISTORY_MESSAGES:]],
        previous_turns=sum(m.sender == "patient" for m in earlier),
        turns_since_alert=turns_since_alert,
        alert_type=alert_type,
        crisis=found,
        allow_external_ai=body.allow_external_ai,
    )
    reply = await app.state.pipeline.run(turn)
    final = worse_of(found, reply.pop("crisis"))
    saved = await _save(person.patient_id, session.session_id, typed, spoken, body.self_reported_mood, reply, final)
    return finish_reply(reply, session.session_id, saved)


async def _save(patient_id: uuid.UUID, session_id: uuid.UUID, typed: str, spoken: str, mood: Optional[MoodCheckin],
                reply: Dict[str, Any], final: CrisisResult) -> bool:
    """Store the turn. Whatever goes wrong here, the person still gets the reply."""
    text = typed or spoken or _describe_mood(mood)
    source = "mood_scale" if final.kind == "MOOD" else "voice" if check_text(spoken).detected else "chat"
    # A therapist should see everything the alert was based on, but nothing twice.
    evidence = "\n\n".join(dict.fromkeys(filter(None, [typed, spoken, mood and _describe_mood(mood)])))
    try:
        details = jsonable_encoder({k: reply.get(k) for k in REPLY_FIELDS_TO_KEEP})
        async with app.state.database.session() as db:
            saved = await save_turn(db, patient_id, session_id, text, reply, details)
            if saved:
                await store_alert(db, patient_id, final, source, evidence, session_id)
                await db.commit()
            return saved
    except Exception as problem:
        logger.error("A chat message was answered but not saved (%s)", type(problem).__name__)
        return False


@app.post("/api/demo")
async def demo(body: ChatRequest):
    """Answers an example message for the "How it works" screen. It needs no sign-in, and nothing is stored."""
    voice, mood = body.voice_input, body.self_reported_mood
    text = body.message or (_clean(voice.transcript) if voice else None) or ""
    if not (text or mood):
        raise HTTPException(400, "Please send an example message.")
    reply = await app.state.pipeline.run(TurnInput(
        text=text, voice=voice, mood=mood, history=[], previous_turns=2, turns_since_alert=None,
        crisis=check_writing(text, mood_score=mood.mood_score if mood else None)))
    reply.pop("crisis")
    return finish_reply(reply, None, saved=False)


# ---------- Questionnaires ----------

async def _take_questionnaire(name: str, table: Any, answers: List[int], authorization: Optional[str],
                              found: CrisisResult = CrisisResult(), about: str = ""):
    result = {**score(name, answers), "taken_at": utcnow()}
    alert = build_alert(found)
    try:
        async with saving(authorization) as (db, person):
            db.add(table(patient_id=person.patient_id, answers=answers, total_score=result["total_score"],
                         severity_label=result["severity_label"], taken_at=result["taken_at"]))
            await store_alert(db, person.patient_id, found, "phq9", about)
    except Exception as problem:
        return not_saved(problem, alert, **result)
    return {**result, "alert": alert, "saved": True}


@app.post("/api/assessment/phq9")
async def take_phq9(body: PHQ9Submission, authorization: Authorization = None):
    self_harm = body.answers[8]
    found = possible_risk("QUESTIONNAIRE") if self_harm > 0 else CrisisResult()
    return await _take_questionnaire("PHQ-9", PHQ9Response, body.answers, authorization, found,
                                     f"PHQ-9 question 9 (thoughts of self-harm): {SELF_HARM_ANSWERS[self_harm]}")


@app.post("/api/assessment/gad7")
async def take_gad7(body: GAD7Submission, authorization: Authorization = None):
    return await _take_questionnaire("GAD-7", GAD7Response, body.answers, authorization)


@app.get("/api/assessment/latest")
async def latest_assessments(authorization: Authorization = None):
    async def latest(db, person: Patient, name: str, table: Any) -> Optional[Dict[str, Any]]:
        row = await db.scalar(select(table).where(table.patient_id == person.patient_id).order_by(table.taken_at.desc()).limit(1))
        return row and {"total_score": row.total_score, "max_score": max_score(name), "severity_label": row.severity_label,
                        "taken_at": row.taken_at}

    async with signed_in(authorization) as (db, person):
        return {"phq9": await latest(db, person, "PHQ-9", PHQ9Response), "gad7": await latest(db, person, "GAD-7", GAD7Response)}


# ---------- Daily mood ----------

def _mood_log(log: DailyMoodLog) -> Dict[str, Any]:
    return {"log_id": log.log_id, "log_date": log.log_date, "mood_score": log.mood_score, "sleep_hours": log.sleep_hours,
            "sleep_quality": log.sleep_quality, "stress_level": log.stress_level, "activities": log.activities,
            "reflection_note": log.reflection_note, "created_at": log.created_at}


async def _mood_logs_of(db, person: Patient, limit: int) -> List[DailyMoodLog]:
    return list(await db.scalars(
        select(DailyMoodLog).where(DailyMoodLog.patient_id == person.patient_id)
        .order_by(DailyMoodLog.log_date.desc(), DailyMoodLog.created_at.desc()).limit(limit)))


@app.post("/api/mood/daily", status_code=201)
async def add_mood_log(body: MoodLogIn, authorization: Authorization = None):
    found = check_writing(body.reflection_note, *body.activities, mood_score=body.mood_score)
    alert = build_alert(found)
    try:
        # The page sends the person's own calendar day, which can be a day ahead of UTC. Entries written while the
        # server was off arrive later, so older days are fine too.
        days_ago = (utcnow().date() - body.log_date).days
        if not -1 <= days_ago <= OLDEST_MOOD_LOG_DAYS:
            raise HTTPException(422, "This date is in the future or too long ago. Please check the date on your device.")
        async with saving(authorization) as (db, person):
            log = DailyMoodLog(patient_id=person.patient_id, **body.model_dump())
            db.add(log)
            words = "\n".join(filter(None, [body.reflection_note, *body.activities]))
            by_scale = found.kind == "MOOD"
            await store_alert(db, person.patient_id, found, "mood_scale" if by_scale else "daily_note",
                              f"Daily mood: {body.mood_score} out of 10. {words}".strip() if by_scale else words)
    except Exception as problem:
        return not_saved(problem, alert, log=None)
    return {"log": _mood_log(log), "alert": alert, "saved": True}


@app.get("/api/mood/daily")
async def list_mood_logs(authorization: Authorization = None, limit: Annotated[int, Query(ge=1, le=366)] = 30):
    async with signed_in(authorization) as (db, person):
        return {"logs": [_mood_log(log) for log in await _mood_logs_of(db, person, limit)]}


@app.get("/api/mood/patterns")
async def mood_patterns(authorization: Authorization = None,
                        utc_offset_minutes: Annotated[int, Query(ge=-840, le=840)] = INDIA_UTC_OFFSET_MINUTES):
    async with signed_in(authorization) as (db, person):
        logs = await _mood_logs_of(db, person, limit=90)
        messages = await db.scalars(
            select(Message).join(ChatSession, ChatSession.session_id == Message.session_id)
            .where(ChatSession.patient_id == person.patient_id).order_by(Message.created_at.desc()).limit(2000))
        return {**find_patterns(logs), **chat_summary(messages, timedelta(minutes=utc_offset_minutes))}


# ---------- Journal ----------

def _journal_entry(entry: JournalEntry) -> Dict[str, Any]:
    return {"entry_id": entry.entry_id, "kind": entry.kind, "title": entry.title, "text": entry.text, "created_at": entry.created_at}


@app.post("/api/journal", status_code=201)
async def add_journal_entry(body: JournalIn, authorization: Authorization = None):
    found = check_writing(body.title, body.text)
    alert = build_alert(found)
    try:
        async with saving(authorization) as (db, person):
            entry = JournalEntry(patient_id=person.patient_id, **body.model_dump())
            db.add(entry)
            await store_alert(db, person.patient_id, found, "journal", f"{body.title}\n{body.text}")
    except Exception as problem:
        return not_saved(problem, alert, entry=None)
    return {"entry": _journal_entry(entry), "alert": alert, "saved": True}


@app.get("/api/journal")
async def list_journal(authorization: Authorization = None, limit: Annotated[int, Query(ge=1, le=500)] = 50):
    async with signed_in(authorization) as (db, person):
        entries = await db.scalars(select(JournalEntry).where(JournalEntry.patient_id == person.patient_id)
                                   .order_by(JournalEntry.created_at.desc()).limit(limit))
        return {"entries": [_journal_entry(e) for e in entries]}


# ---------- Wellness exercises ----------

@app.get("/api/wellness/library")
async def wellness_library():
    return LIBRARY


@app.post("/api/wellness/recommend")
async def recommend_exercise(body: RecommendIn, authorization: Authorization = None):
    ratings: Dict[str, str] = {}
    try:
        async with signed_in(authorization) as (db, person):
            given = await db.execute(select(WellnessFeedback.exercise_id, WellnessFeedback.helpfulness)
                                     .where(WellnessFeedback.patient_id == person.patient_id).order_by(WellnessFeedback.created_at))
            ratings = {exercise_id: rating for exercise_id, rating in given}  # a later rating replaces an earlier one
    except HTTPException:
        pass  # signing in is optional here, and a suggestion without past ratings is better than none
    return recommend(body.expressed_need, body.preferred_time_mins, body.category_preference, ratings)


@app.post("/api/wellness/feedback", status_code=201)
async def rate_exercise(body: FeedbackIn, authorization: Authorization = None):
    found = check_writing(body.feedback_notes)
    alert = build_alert(found)
    try:
        exercise = EXERCISES.get(body.exercise_id)
        if exercise is None:
            raise HTTPException(404, "We could not find that exercise.")
        async with saving(authorization) as (db, person):
            db.add(WellnessFeedback(patient_id=person.patient_id, exercise_id=exercise["id"], exercise_title=exercise["title"],
                                    category=exercise["category"], helpfulness=body.helpfulness, feedback_notes=body.feedback_notes))
            await store_alert(db, person.patient_id, found, "feedback", body.feedback_notes or "")
    except Exception as problem:
        return not_saved(problem, alert)
    return {"saved": True, "alert": alert}


# ---------- A person's own data ----------

@app.get("/api/me/export")
async def export_my_data(authorization: Authorization = None):
    async with signed_in(authorization) as (db, person):
        return await everything_about(db, person)


@app.delete("/api/me")
async def delete_my_data(authorization: Authorization = None):
    async with signed_in(authorization, expired_is_fine=True) as (db, person):
        await erase_patient(db, person.patient_id)
    return {"deleted": True}


if __name__ == "__main__":
    run_service(app, 8001)
