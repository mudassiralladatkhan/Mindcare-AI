"""settings.py, auth.py and database.py, which every service relies on."""
import subprocess
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

import jwt
import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

import auth
import database as d
import settings
from helpers import ROOT


def refused(call, *args):
    with pytest.raises(HTTPException) as error:
        call(*args)
    return error.value.status_code


# settings.py

@pytest.mark.parametrize("given, expected", [
    ("postgresql://u:p@localhost:5432/mindcaredb", "postgresql+asyncpg://u:p@localhost:5432/mindcaredb"),
    ("postgres://u:p@db/x", "postgresql+asyncpg://u:p@db/x"),
    ("postgresql+asyncpg://u:p@localhost:5432/mindcaredb", "postgresql+asyncpg://u:p@localhost:5432/mindcaredb"),
    ("sqlite:///C:/data/x.db", "sqlite+aiosqlite:///C:/data/x.db"),
    ("sqlite+aiosqlite:////app/data/x.db", "sqlite+aiosqlite:////app/data/x.db"),
    ("  postgres://db/x  ", "postgresql+asyncpg://db/x"),
])
def test_database_url_uses_the_configured_address(monkeypatch, given, expected):
    monkeypatch.setenv("DATABASE_URL", given)
    assert settings.database_url() == expected


@pytest.mark.parametrize("empty", [None, "", "   "])
def test_without_an_address_all_services_share_one_file(monkeypatch, tmp_path, empty):
    if empty is not None:
        monkeypatch.setenv("DATABASE_URL", empty)
    assert settings.database_url() == f"sqlite+aiosqlite:///{(tmp_path / 'data' / 'mindcare.db').as_posix()}"
    assert (tmp_path / "data").is_dir()


# auth.py

def test_a_patient_token_opens_only_their_own_data():
    me = uuid.uuid4()
    token = auth.create_patient_token(me)
    assert auth.patient_id_from(f"Bearer {token}") == me
    assert auth.patient_id_from(f"bearer {token}") == me
    assert refused(auth.require_therapist, f"Bearer {token}") == 403


def test_a_therapist_token_is_not_a_patient():
    header = "Bearer " + auth.create_therapist_token()
    auth.require_therapist(header)
    assert refused(auth.patient_id_from, header) == 403


@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer ", "Bearer x.y.z", "Basic abc", "Bearer \u0939"])
def test_missing_or_nonsense_headers_are_refused(header):
    assert refused(auth.patient_id_from, header) == 401
    assert refused(auth.require_therapist, header) == 401


def make_token(key=None, algorithm="HS256", **changes):
    claims = {"sub": str(uuid.uuid4()), "role": "patient", "exp": d.utcnow() + timedelta(hours=1), **changes}
    return "Bearer " + jwt.encode({k: v for k, v in claims.items() if v is not None}, auth._secret() if key is None else key, algorithm=algorithm)


def test_only_unchanged_unexpired_tokens_signed_with_our_key_work():
    assert auth.patient_id_from(make_token())
    assert refused(auth.patient_id_from, make_token(exp=d.utcnow() - timedelta(seconds=1))) == 401
    assert refused(auth.patient_id_from, make_token(exp=None)) == 401
    assert refused(auth.patient_id_from, make_token(sub=None)) == 401
    assert refused(auth.patient_id_from, make_token(sub="not-an-id")) == 401
    assert refused(auth.patient_id_from, make_token(role=None)) == 403
    assert refused(auth.patient_id_from, make_token(key="another key that is long enough for HS256")) == 401
    assert refused(auth.patient_id_from, make_token(key="", algorithm="none")) == 401
    head, body, signature = make_token().split(".")
    other_body = make_token().split(".")[1]
    assert refused(auth.patient_id_from, f"{head}.{other_body}.{signature}") == 401


def test_the_key_file_is_reused_after_a_restart(monkeypatch, tmp_path):
    me = uuid.uuid4()
    header = "Bearer " + auth.create_patient_token(me)
    key = (tmp_path / "data" / ".jwt_secret").read_text()
    assert len(key) >= 32
    monkeypatch.setattr(auth, "_secret_cache", None)  # what a restart, or another service, starts with
    assert auth.patient_id_from(header) == me
    assert (tmp_path / "data" / ".jwt_secret").read_text() == key


def test_the_configured_key_is_used_but_the_example_text_is_not(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "CHANGE_THIS_TO_A_SECURE_RANDOM_SECRET_KEY_FOR_PRODUCTION")
    assert auth._secret() != "CHANGE_THIS_TO_A_SECURE_RANDOM_SECRET_KEY_FOR_PRODUCTION"
    monkeypatch.setenv("JWT_SECRET_KEY", "a private key that is long enough for HS256")
    assert auth._secret() == "a private key that is long enough for HS256"


def test_therapist_sign_in(monkeypatch):
    login = auth.TherapistLogin()
    assert refused(login.sign_in, "") == 503
    monkeypatch.setenv("THERAPIST_PASSWORD", "   ")
    assert refused(login.sign_in, "") == 503
    monkeypatch.setenv("THERAPIST_PASSWORD", "test-p\u00e4ssword")
    assert refused(login.sign_in, "") == 401
    auth.require_therapist("Bearer " + login.sign_in("test-p\u00e4ssword"))


def test_five_wrong_passwords_lock_sign_in_for_a_while(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock[0])
    monkeypatch.setenv("THERAPIST_PASSWORD", "test-password")
    login = auth.TherapistLogin()
    for _ in range(4):
        assert refused(login.sign_in, "wrong") == 401
    login.sign_in("test-password")  # a correct password starts the count again
    assert [refused(login.sign_in, "wrong") for _ in range(5)] == [401] * 5
    assert refused(login.sign_in, "test-password") == 429
    clock[0] += auth.TherapistLogin.LOCK_SECONDS - 1
    assert refused(login.sign_in, "test-password") == 429
    clock[0] += 1
    assert login.sign_in("test-password")


# database.py

@pytest.fixture
async def db():
    engine = d.create_engine_for()
    await d.create_tables(engine)
    async with d.session_factory(engine)() as session:
        yield session
    await engine.dispose()


async def add_person_with_everything(db):
    person = d.Patient(consent_given=True)
    db.add(person)
    await db.flush()
    chat = d.ChatSession(patient_id=person.patient_id)
    db.add(chat)
    await db.flush()
    who = {"patient_id": person.patient_id}
    db.add_all([
        d.Message(session_id=chat.session_id, position=1, sender="patient", content="x"),
        d.CrisisEvent(**who, session_id=chat.session_id, source="chat", category="SELF", level="HIGH", trigger_type="IMPLICIT", trigger_text="x"),
        d.CrisisEvent(**who, source="journal", category="SELF", level="HIGH", trigger_type="IMPLICIT", trigger_text="x"),
        d.PHQ9Response(**who, answers=[0] * 9, total_score=0, severity_label="x"),
        d.GAD7Response(**who, answers=[0] * 7, total_score=0, severity_label="x"),
        d.DailyMoodLog(**who, log_date=date(2026, 1, 1), mood_score=5),
        d.JournalEntry(**who, kind="pattern", title="x", text="x"),
        d.WellnessFeedback(**who, exercise_id="x", exercise_title="x", category="x", helpfulness="NEUTRAL"),
    ])
    await db.commit()
    return person.patient_id


async def rows_per_table(db):
    return {t.name: await db.scalar(select(func.count()).select_from(t)) for t in d.Base.metadata.sorted_tables}


async def test_erase_patient_removes_every_row_in_every_table(db):
    me = await add_person_with_everything(db)
    before = await rows_per_table(db)
    assert all(before.values()), "a new table must be added to add_person_with_everything"
    other = await add_person_with_everything(db)
    assert await d.erase_patient(db, me) is True
    assert await rows_per_table(db) == before  # the other person keeps everything
    assert await d.erase_patient(db, me) is False
    assert await d.erase_patient(db, other) is True
    assert not any((await rows_per_table(db)).values())


async def test_rows_must_belong_to_a_real_person(db):
    db.add(d.PHQ9Response(patient_id=uuid.uuid4(), answers=[0] * 9, total_score=0, severity_label="x"))
    with pytest.raises(IntegrityError):
        await db.commit()


async def test_times_always_come_back_in_utc(db):
    india = timezone(timedelta(hours=5, minutes=30))
    people = [d.Patient(created_at=datetime(2026, 1, 1, 2, 0, tzinfo=india)), d.Patient(created_at=datetime(2025, 12, 31, 20, 30)), d.Patient()]
    db.add_all(people)
    await db.commit()
    for person in people:
        await db.refresh(person)
        assert person.created_at.utcoffset() == timedelta(0)
    assert people[0].created_at == people[1].created_at == datetime(2025, 12, 31, 20, 30, tzinfo=timezone.utc)
    assert abs(d.utcnow() - people[2].created_at) < timedelta(minutes=1)


# database/schema.sql

def test_schema_file_is_the_one_generated_from_the_code():
    made = subprocess.run([sys.executable, str(ROOT / "services" / "shared" / "database.py")], capture_output=True, check=True).stdout
    # Git for Windows may change line endings when it checks the file out, so they are not compared.
    assert (ROOT / "database" / "schema.sql").read_bytes().replace(b"\r\n", b"\n") == made.replace(b"\r\n", b"\n")


def test_schema_has_all_tables_time_zones_and_nothing_personal():
    schema = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    for table in d.Base.metadata.sorted_tables:
        assert f"CREATE TABLE IF NOT EXISTS {table.name} (" in schema
    assert schema.count("TIMESTAMP") == schema.count("TIMESTAMP WITH TIME ZONE")
    assert "@" not in schema and "INSERT" not in schema.upper()
    assert "pgcrypto" not in schema  # nothing is encrypted, so the script must not suggest it
