"""The therapist's service. The gateway writes the data in real use; here the rows are inserted directly."""
import asyncio
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.engine import Engine

import auth
import database as d
from helpers import load_service

dashboard = load_service("dashboard-service")
NOW = d.utcnow()
TODAY = NOW.date()
TRIAGE = "/api/dashboard/therapist/triage"
LOG = "/api/dashboard/therapist/crisis-log"


def in_database(work):
    """Run work(db) against the same database file that the service opens."""
    async def run():
        engine = d.create_engine_for()
        try:
            await d.create_tables(engine)
            async with d.session_factory(engine)() as db:
                result = await work(db)
                await db.commit()
                return result
        finally:
            await engine.dispose()
    return asyncio.run(run())


def save(*rows):
    async def add(db):
        for row in rows:  # one at a time, so that a person exists before the rows that belong to them
            db.add(row)
            await db.flush()
    in_database(add)


def person(**values):
    return d.Patient(patient_id=uuid.uuid4(), consent_given=True, **values)


def alert(who, level="CRITICAL", category="SELF", when=NOW, **values):
    return d.CrisisEvent(event_id=uuid.uuid4(), patient_id=who.patient_id, source="chat", category=category, level=level,
                         trigger_type="EXPLICIT", trigger_text="example words", created_at=when, **values)


def phq9(who, score, when=NOW, question9=0):
    return d.PHQ9Response(patient_id=who.patient_id, answers=[0] * 8 + [question9], total_score=score, severity_label="label", taken_at=when)


def gad7(who, score, when=NOW):
    return d.GAD7Response(patient_id=who.patient_id, answers=[0] * 7, total_score=score, severity_label="label", taken_at=when)


def chat(who, severity, when=NOW, **values):
    return d.ChatSession(patient_id=who.patient_id, severity=severity, started_at=when, **values)


def mood(who, day, score=5, **values):
    return d.DailyMoodLog(patient_id=who.patient_id, log_date=day, mood_score=score, **values)


@pytest.fixture
def client():
    with TestClient(dashboard.app) as c:
        yield c


@pytest.fixture
def therapist(client):
    client.headers["Authorization"] = "Bearer " + auth.create_therapist_token()
    return client


def triage(client):
    answer = client.get(TRIAGE)
    assert answer.status_code == 200, answer.text
    return answer.json()["patients"]


def trend(client, who):
    answer = client.get(f"/api/dashboard/patient/{who.patient_id}/mood-trend")
    assert answer.status_code == 200, answer.text
    return answer.json()


# Sign-in

def test_every_dashboard_route_is_closed_without_a_therapist_token(client):
    open_paths = {"/api/dashboard/login", "/api/dashboard/status", "/api/dashboard/sample"}
    private = [(method.upper(), path) for path, methods in client.get("/openapi.json").json()["paths"].items()
               for method in methods if path.startswith("/api/") and path not in open_paths]
    assert len(private) == 4
    patient = {"Authorization": "Bearer " + auth.create_patient_token(uuid.uuid4())}
    for method, path in private:
        path = path.replace("{patient_id}", str(uuid.uuid4())).replace("{event_id}", str(uuid.uuid4()))
        # There is no database yet either: 401 must come before any look at the data.
        assert client.request(method, path).status_code == 401, path
        assert client.request(method, path, headers={"Authorization": "Bearer nonsense"}).status_code == 401, path
        assert client.request(method, path, headers=patient).status_code == 403, path


def test_login_opens_the_list(client, monkeypatch):
    assert client.get("/api/dashboard/status").json() == {"sign_in_ready": False}
    assert client.post("/api/dashboard/login", json={"password": ""}).status_code == 503
    monkeypatch.setenv("THERAPIST_PASSWORD", "test-password")
    assert client.get("/api/dashboard/status").json() == {"sign_in_ready": True}
    assert client.post("/api/dashboard/login", json={"password": "wrong"}).status_code == 401
    token = client.post("/api/dashboard/login", json={"password": "test-password"}).json()["access_token"]
    save()
    assert client.get(TRIAGE, headers={"Authorization": f"Bearer {token}"}).json() == {"patients": [], "total": 0}


# Triage

def test_triage_row_has_everything_the_page_needs(therapist):
    who = person(last_active=NOW - timedelta(days=20))
    signal = alert(who, when=NOW - timedelta(days=21))
    save(who, signal, phq9(who, 20, NOW - timedelta(days=60)), phq9(who, 17, NOW - timedelta(days=40)),
         phq9(who, 12, NOW - timedelta(days=30), question9=1), gad7(who, 9),
         chat(who, "MODERATE", condition="Depression", polyvagal_state="DORSAL_VAGAL"))
    [row] = triage(therapist)
    assert row["patient_id"] == str(who.patient_id)
    assert row["label"] == "Patient " + str(who.patient_id)[:6].upper()
    assert (row["risk_level"], row["open_alerts"]) == ("CRITICAL", 1)
    assert row["last_alert"].pop("created_at").startswith((NOW - timedelta(days=21)).date().isoformat())
    assert row["last_alert"] == {"event_id": str(signal.event_id), "level": "CRITICAL", "category": "SELF", "trigger_type": "EXPLICIT"}
    assert (row["condition"], row["severity"], row["polyvagal_state"]) == ("Depression", "MODERATE", "DORSAL_VAGAL")
    assert row["phq9"].pop("taken_at") and row["gad7"].pop("taken_at")
    assert row["phq9"] == {"score": 12, "severity": "label", "self_harm_answer": 1, "change_since_first": -8}
    assert row["gad7"] == {"score": 9, "severity": "label"}
    assert datetime.fromisoformat(row["last_active"]) == NOW - timedelta(days=20)


def test_unknown_things_stay_unknown(therapist):
    who = person()
    save(who, phq9(who, 27, question9=3))
    [row] = triage(therapist)
    assert row["risk_level"] == "SEVERE"
    assert row["phq9"]["change_since_first"] is None
    assert row["condition"] is row["severity"] is row["polyvagal_state"] is row["last_alert"] is row["gad7"] is None


@pytest.mark.parametrize("rows, expected", [
    (lambda p: [], "NONE"),
    (lambda p: [alert(p, "CRITICAL")], "CRITICAL"),
    (lambda p: [alert(p, "HIGH")], "SEVERE"),
    (lambda p: [alert(p, "HIGH", "THIRD_PARTY")], "SEVERE"),
    (lambda p: [alert(p, "CRITICAL", "MEDICAL")], "CRITICAL"),
    (lambda p: [alert(p, "CRITICAL", acknowledged_at=NOW)], "NONE"),
    (lambda p: [alert(p, "CRITICAL", when=NOW - timedelta(days=9)), alert(p, "HIGH", acknowledged_at=NOW)], "CRITICAL"),
    (lambda p: [phq9(p, 4)], "NONE"), (lambda p: [phq9(p, 5)], "MILD"), (lambda p: [phq9(p, 9)], "MILD"),
    (lambda p: [phq9(p, 10)], "MODERATE"), (lambda p: [phq9(p, 14)], "MODERATE"), (lambda p: [phq9(p, 15)], "SEVERE"),
    (lambda p: [phq9(p, 1, question9=1)], "SEVERE"),
    (lambda p: [phq9(p, 25, NOW - timedelta(days=9), question9=3), phq9(p, 6)], "MILD"),
    (lambda p: [gad7(p, 4)], "NONE"), (lambda p: [gad7(p, 5)], "MILD"), (lambda p: [gad7(p, 10)], "MODERATE"),
    (lambda p: [gad7(p, 15)], "SEVERE"),
    (lambda p: [chat(p, "MODERATE")], "MODERATE"),
    (lambda p: [chat(p, "SEVERE", NOW - timedelta(days=9)), chat(p, "MILD")], "MILD"),
    (lambda p: [chat(p, "MODERATE", NOW - timedelta(days=9)), chat(p, None)], "MODERATE"),
    (lambda p: [chat(p, "CRITICAL"), alert(p, "HIGH")], "CRITICAL"),
    (lambda p: [chat(p, "CRITICAL"), alert(p, "CRITICAL", acknowledged_at=NOW)], "SEVERE"),
    (lambda p: [chat(p, "CRITICAL")], "CRITICAL"),
    (lambda p: [phq9(p, 12), gad7(p, 6), chat(p, "MILD")], "MODERATE"),
])
def test_risk_level_is_the_worst_sign(therapist, rows, expected):
    who = person()
    save(who, *rows(who))
    [row] = triage(therapist)
    assert row["risk_level"] == expected


def test_an_ordinary_message_later_does_not_hide_an_alert(therapist):
    who = person()
    save(who, alert(who, when=NOW - timedelta(hours=1)), chat(who, "NONE", crisis_flag=False, condition="Normal"))
    [row] = triage(therapist)
    assert (row["risk_level"], row["open_alerts"]) == ("CRITICAL", 1)


def test_an_old_open_alert_is_never_pushed_out_by_newer_people(therapist):
    waiting = person(last_active=NOW - timedelta(days=400))
    save(waiting, alert(waiting, when=NOW - timedelta(days=400)))
    others = [person() for _ in range(30)]
    save(*others, *[chat(p, "MILD") for p in others for _ in range(3)])
    rows = triage(therapist)
    assert len(rows) == 31  # one row per person, not per chat
    assert rows[0]["patient_id"] == str(waiting.patient_id)


def test_order_is_risk_then_latest_alert_then_activity(therapist):
    calm_old, calm_new, high, critical_old, critical_new = (person(last_active=NOW - timedelta(days=n)) for n in (9, 8, 0, 1, 7))
    save(calm_old, calm_new, high, critical_old, critical_new, alert(high, "HIGH"),
         alert(critical_old, when=NOW - timedelta(days=5)), alert(critical_new, when=NOW - timedelta(days=4)))
    order = [critical_new, critical_old, high, calm_new, calm_old]
    assert [r["patient_id"] for r in triage(therapist)] == [str(p.patient_id) for p in order]


def test_deleted_people_disappear_everywhere(therapist):
    who, other = person(), person()
    save(who, other, alert(who), alert(other), chat(who, "CRITICAL"))
    in_database(lambda db: d.erase_patient(db, who.patient_id))
    assert [r["patient_id"] for r in triage(therapist)] == [str(other.patient_id)]
    assert [e["patient_id"] for e in therapist.get(LOG).json()["events"]] == [str(other.patient_id)]
    assert therapist.get(f"/api/dashboard/patient/{who.patient_id}/mood-trend").status_code == 404


def test_triage_uses_the_same_few_queries_for_any_number_of_people(therapist):
    @contextmanager
    def counting():
        seen = []
        def note(_connection, _cursor, statement, *_rest):
            if statement.lstrip().upper().startswith("SELECT"):
                seen.append(statement)
        event.listen(Engine, "before_cursor_execute", note)
        try:
            yield seen
        finally:
            event.remove(Engine, "before_cursor_execute", note)

    counts = []
    for _ in range(2):
        for who in [person() for _ in range(5)]:
            save(who, alert(who), phq9(who, 5), chat(who, "MILD"))
        with counting() as queries:
            triage(therapist)
        counts.append(len(queries))
    assert counts[0] == counts[1] <= 8


# Mood trend

def test_mood_trend_returns_what_was_saved(therapist):
    who, other = person(), person()
    save(who, other, mood(who, TODAY, 8, sleep_hours=7.5, stress_level=2), mood(who, TODAY - timedelta(days=1), 3),
         mood(other, TODAY, 1), gad7(other, 21))
    body = trend(therapist, who)
    assert body["days"] == [
        {"date": (TODAY - timedelta(days=1)).isoformat(), "mood_score": 3, "sleep_hours": None, "stress_level": None},
        {"date": TODAY.isoformat(), "mood_score": 8, "sleep_hours": 7.5, "stress_level": 2}]
    assert body["phq9"] == body["gad7"] == []
    assert body["phq9_first"] is body["phq9_latest"] is body["phq9_change"] is None
    assert body["improved_by_5_or_more"] is False


def test_only_the_last_30_entries_are_shown_but_the_streak_counts_all(therapist):
    who = person()
    save(who, *[mood(who, TODAY - timedelta(days=n)) for n in range(40)])
    body = trend(therapist, who)
    assert [day["date"] for day in body["days"]] == [(TODAY - timedelta(days=n)).isoformat() for n in range(29, -1, -1)]
    assert body["checkin_streak_days"] == 40


@pytest.mark.parametrize("scores, change, improved", [
    ([20, 17, 14, 11], -9, True), ([10, 20, 15], 5, False), ([12, 7], -5, True), ([12, 8], -4, False),
    ([9, 9], 0, False), ([18], None, False)])
def test_change_is_measured_from_the_first_score(therapist, scores, change, improved):
    who = person()
    save(who, *[phq9(who, s, NOW - timedelta(days=30 - n)) for n, s in enumerate(scores)])
    body = trend(therapist, who)
    assert [r["score"] for r in body["phq9"]] == scores
    assert (body["phq9_first"], body["phq9_latest"]) == (scores[0], scores[-1])
    assert (body["phq9_change"], body["improved_by_5_or_more"]) == (change, improved)
    assert triage(therapist)[0]["phq9"]["change_since_first"] == change


def test_a_person_with_only_a_gad7_result_is_not_empty(therapist):
    who = person()
    save(who, gad7(who, 18))
    assert [r["score"] for r in trend(therapist, who)["gad7"]] == [18]


@pytest.mark.parametrize("days_ago, streak", [
    ([], 0), ([0, 0, 0, 0, 0], 1), ([0, 1, 1, 2], 3), ([1, 2], 2), ([2, 3], 0), ([0, 2, 3], 1), ([-1, 0], 2), ([-40, 0], 1)])
def test_streak_counts_days_in_a_row(days_ago, streak):
    today = date(2026, 3, 1)
    assert dashboard.checkin_streak([today - timedelta(days=n) for n in days_ago], today) == streak


def test_unknown_or_malformed_person(therapist):
    save()
    assert therapist.get(f"/api/dashboard/patient/{uuid.uuid4()}/mood-trend").status_code == 404
    assert therapist.get("/api/dashboard/patient/PT-9041/mood-trend").status_code == 422


# Alerts

def test_crisis_log_and_acknowledge(therapist):
    who = person()
    older, newer = alert(who, "HIGH", "THIRD_PARTY", NOW - timedelta(days=2)), alert(who, "CRITICAL", "MEDICAL")
    save(who, older, newer)
    events = therapist.get(LOG).json()["events"]
    assert [e["event_id"] for e in events] == [str(newer.event_id), str(older.event_id)]
    first = events[1]
    assert datetime.fromisoformat(first.pop("created_at")) == NOW - timedelta(days=2)
    assert first == {"event_id": str(older.event_id), "patient_id": str(who.patient_id),
                     "label": "Patient " + str(who.patient_id)[:6].upper(), "source": "chat", "category": "THIRD_PARTY",
                     "level": "HIGH", "trigger_type": "EXPLICIT", "trigger_text": "example words", "acknowledged_at": None}

    done = therapist.post(f"{LOG}/{newer.event_id}/acknowledge").json()
    assert done["event_id"] == str(newer.event_id) and done["acknowledged_at"]
    assert therapist.post(f"{LOG}/{newer.event_id}/acknowledge").json() == done  # the first time is kept
    assert [e["event_id"] for e in therapist.get(LOG, params={"open_only": True}).json()["events"]] == [str(older.event_id)]
    assert len(therapist.get(LOG).json()["events"]) == 2
    [row] = triage(therapist)
    assert (row["risk_level"], row["open_alerts"], row["last_alert"]["category"]) == ("SEVERE", 1, "MEDICAL")
    assert therapist.post(f"{LOG}/{uuid.uuid4()}/acknowledge").status_code == 404


# Database problems

def all_private_calls(client):
    return [client.get(TRIAGE), client.get(LOG), client.get(f"/api/dashboard/patient/{uuid.uuid4()}/mood-trend"),
            client.post(f"{LOG}/{uuid.uuid4()}/acknowledge")]


def test_missing_tables_are_an_error_until_the_gateway_makes_them(therapist):
    assert therapist.get("/health").json() == {"status": "degraded", "service": "dashboard-service", "database": "unavailable"}
    for answer in all_private_calls(therapist):
        assert (answer.status_code, answer.json()) == (503, {"detail": dashboard.DATABASE_PROBLEM})
    who = person()
    save(who)  # the gateway starts later; the dashboard needs no restart to see its data
    assert therapist.get("/health").json() == {"status": "healthy", "service": "dashboard-service", "database": "connected"}
    assert len(triage(therapist)) == 1


def service_with_database(monkeypatch, url):
    monkeypatch.setenv("DATABASE_URL", url)
    return TestClient(dashboard.app, headers={"Authorization": "Bearer " + auth.create_therapist_token()})


def test_a_database_that_cannot_be_opened_is_an_error(monkeypatch, tmp_path):
    with service_with_database(monkeypatch, f"sqlite:///{tmp_path.as_posix()}/missing/folder/x.db") as client:
        assert client.get("/health").json()["database"] == "unavailable"
        for answer in all_private_calls(client):
            assert (answer.status_code, answer.json()) == (503, {"detail": dashboard.DATABASE_PROBLEM})


def test_a_postgresql_server_that_is_down_is_an_error(monkeypatch):
    # This raises ConnectionRefusedError, not a SQLAlchemyError. One call only, because each takes two seconds on Windows.
    with service_with_database(monkeypatch, "postgresql://user:pw@localhost:1/none") as client:
        answer = client.get(TRIAGE)
        assert (answer.status_code, answer.json()) == (503, {"detail": dashboard.DATABASE_PROBLEM})


def test_nothing_claims_a_connection_without_checking(client):
    assert client.get("/").status_code == 404


def test_patient_queries_compare_ids_as_uuid_on_postgresql():
    from sqlalchemy.dialects.postgresql import asyncpg
    for table in (d.DailyMoodLog, d.PHQ9Response, d.GAD7Response):
        assert "::UUID" in str((table.patient_id == uuid.uuid4()).compile(dialect=asyncpg.dialect()))


# Sample data

def test_sample_is_clearly_invented_and_has_the_real_shape(client):
    who = person()
    save(who, alert(who), phq9(who, 5), gad7(who, 5))
    body = client.get("/api/dashboard/sample").json()  # no sign-in, and nothing real in it
    assert body["sample"] is True and "invented" in body["notice"]
    assert [p["label"] for p in body["patients"]] == ["Sample patient 1", "Sample patient 2", "Sample patient 3"]
    assert {e["label"] for e in body["events"]} <= {p["label"] for p in body["patients"]}
    assert str(who.patient_id) not in str(body)

    client.headers["Authorization"] = "Bearer " + auth.create_therapist_token()
    [real] = triage(client)
    [real_event] = client.get(LOG).json()["events"]
    assert all(p.keys() == real.keys() for p in body["patients"])
    assert all(e.keys() == real_event.keys() for e in body["events"])
    for part in ("last_alert", "phq9", "gad7"):
        assert all(p[part].keys() == real[part].keys() for p in body["patients"] if p[part])


def test_browser_access_is_limited_to_the_configured_pages(client):
    ask = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    allowed = client.options(TRIAGE, headers={**ask, "Origin": "http://localhost:5173"})
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in client.options(TRIAGE, headers={**ask, "Origin": "http://evil.example"}).headers
