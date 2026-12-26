"""The gateway (services/input-service): sign-in, consent, chat, alerts, mood, journal, exercises and a person's own data.

The pipeline is replaced by a small stand-in, so these tests cover the web layer only. The last test uses the real one.
"""
import json
import re
import sqlite3
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from auth import create_patient_token, create_therapist_token
from crisis_rules import CrisisResult, build_alert, possible_risk
from database import Base
from helpers import ROOT, load_service

DANGER = "I want to end my life"
STAGES = {1: "Getting to know you", 2: "Looking closer", 3: "Support"}
SHARED_LIBRARY = ROOT / "services" / "shared" / "wellness_library.json"


class FakePipeline:
    """Answers the way the specification describes, without any other service."""

    def __init__(self, post=None):
        self.turns = []
        self.during_run = None      # called while a message is being answered
        self.sentiment = -0.5
        self.state = "SYMPATHETIC"
        self.crisis = None          # what the AI model adds, if anything
        self.status_calls = 0

    async def run(self, turn):
        self.turns.append(turn)
        if self.during_run:
            self.during_run()
        crisis = self.crisis or turn.crisis
        alert = build_alert(crisis)
        stage = min(turn.previous_turns + 1, 3)
        return {
            "bot_response": alert["message"] if crisis.detected else f"Reply {turn.previous_turns + 1}",
            "stage_number": stage, "stage_label": STAGES[stage], "crisis_flag": crisis.detected, "alert": alert, "note": None,
            "analysis": {"condition": "Anxiety", "severity": "CRITICAL" if crisis.detected else "MILD", "polyvagal_state": self.state,
                         "intent": "VENTING", "sentiment_score": self.sentiment},
            "voice_analysis": {}, "multimodal_fusion": None,
            "treatment_plan": {"framework": "F" * 200, "intervention_type": "TALK", "exercise": None, "recommended_video": None},
            "pipeline_trace": {}, "crisis": crisis,
        }

    async def service_status(self):
        self.status_calls += 1
        return {name: {"online": False, "detail": "Not reachable"} for name in ("crisis", "language", "classifier", "replies")}

    async def external_ai(self):
        return False

    async def aclose(self):
        pass


@pytest.fixture(scope="module")
def loaded():
    return load_service("input-service")


@pytest.fixture
def gateway(loaded, monkeypatch):
    import gateway_storage
    monkeypatch.setattr(loaded, "Pipeline", FakePipeline)
    monkeypatch.setattr(gateway_storage, "DATABASE_SECONDS", 60)  # a busy test computer must not look like a broken database
    return loaded


@pytest.fixture
def client(gateway):
    with TestClient(gateway.app) as c:
        yield c


@pytest.fixture
def broken(gateway, monkeypatch, tmp_path):
    """A gateway whose database cannot be opened."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'missing' / 'x.db').as_posix()}")
    with TestClient(gateway.app) as c:
        yield c


def join(client):
    """A new person who agreed to the data notice."""
    answer = client.post("/api/session", json={"consent_given": True})
    assert answer.status_code == 201
    data = answer.json()
    return SimpleNamespace(id=data["patient_id"], chat=data["session_id"], headers={"Authorization": f"Bearer {data['access_token']}"})


def say(client, person, message, **more):
    return client.post("/api/chat", json={"message": message, **more}, headers=person.headers)


def sql(tmp_path, query):
    with sqlite3.connect(tmp_path / "data" / "mindcare.db") as db:
        return db.execute(query).fetchall()


def today(days_ago=0):
    return (datetime.now(timezone.utc).date() - timedelta(days=days_ago)).isoformat()


def assert_alert_only(answer):
    assert answer.status_code == 200, answer.text
    data = answer.json()
    assert data["alert"]["level"] in ("CRITICAL", "HIGH")
    assert {"emergency", "telemanas"} <= {h["id"] for h in data["alert"]["helplines"]}
    assert data["saved"] is False
    return data


# ---------- Session and consent ----------

@pytest.mark.parametrize("body", [{}, {"consent_given": False}])
def test_nobody_is_stored_without_consent(client, tmp_path, body):
    assert client.post("/api/session", json=body).status_code == 403
    assert sql(tmp_path, "SELECT count(*) FROM patients") == [(0,)]


def test_reading_never_creates_people(client, tmp_path):
    client.get("/api/mood/daily")
    client.get("/api/mood/patterns")
    client.post("/api/wellness/recommend", json={"expressed_need": "ACUTE_PANIC"})
    assert sql(tmp_path, "SELECT count(*) FROM patients") == [(0,)]


def test_withdrawn_consent_stops_all_storage(client, tmp_path):
    person = join(client)
    assert client.put("/api/consent", json={"consent_given": False}, headers=person.headers).json() == {"consent_given": False}
    assert client.get("/api/session", headers=person.headers).json()["consent_given"] is False
    for method, path, body in SAVING:
        assert client.request(method, path, json=body, headers=person.headers).status_code == 403, path
    assert_alert_only(say(client, person, DANGER))
    for table in ("messages", "crisis_events", "daily_mood_logs", "journal_entries", "wellness_feedback", "phq9_responses", "gad7_responses"):
        assert sql(tmp_path, f"SELECT count(*) FROM {table}") == [(0,)], table
    client.put("/api/consent", json={"consent_given": True}, headers=person.headers)
    assert say(client, person, "hello").json()["saved"] is True


def test_consent_withdrawn_while_the_reply_is_written(client, tmp_path):
    person = join(client)
    client.app.state.pipeline.during_run = lambda: _change(tmp_path, "UPDATE patients SET consent_given = 0")
    answer = say(client, person, "hello").json()
    assert (answer["bot_response"], answer["saved"]) == ("Reply 1", False)
    assert sql(tmp_path, "SELECT count(*) FROM messages") == [(0,)]


# ---------- Who may see what ----------

SAVING = [
    ("POST", "/api/session/new", None),
    ("POST", "/api/chat", {"message": "hello"}),
    ("POST", "/api/assessment/phq9", {"answers": [0] * 9}),
    ("POST", "/api/assessment/gad7", {"answers": [0] * 7}),
    ("POST", "/api/mood/daily", {"log_date": today(), "mood_score": 5}),
    ("POST", "/api/journal", {"kind": "exercise", "title": "A title", "text": "Some text"}),
    ("POST", "/api/wellness/feedback", {"exercise_id": "box_breathing", "helpfulness": "NEUTRAL"}),
]
SIGNED_IN = SAVING + [
    ("GET", "/api/session", None),
    ("PUT", "/api/consent", {"consent_given": True}),
    ("GET", "/api/assessment/latest", None),
    ("GET", "/api/mood/daily", None),
    ("GET", "/api/mood/patterns", None),
    ("GET", "/api/journal", None),
    ("GET", "/api/me/export", None),
    ("DELETE", "/api/me", None),
]
OPEN = {("GET", "/health"), ("GET", "/api/info"), ("POST", "/api/session"), ("GET", "/api/wellness/library"), ("POST", "/api/wellness/recommend"),
        ("POST", "/api/demo")}


def test_the_list_of_signed_in_endpoints_is_complete(client):
    paths = client.get("/openapi.json").json()["paths"]
    everything = {(method.upper(), path) for path, methods in paths.items() for method in methods}
    assert everything == OPEN | {(method, path) for method, path, _ in SIGNED_IN}


def test_signed_in_endpoints_refuse_strangers(client):
    for method, path, body in SIGNED_IN:
        def status(token):
            return client.request(method, path, json=body, headers={"Authorization": token} if token else {}).status_code

        assert status(None) == 401, path
        assert status("Bearer nonsense") == 401, path
        assert status(f"Bearer {create_patient_token(uuid.uuid4())}") == 401, path  # nobody has this id
        assert status(f"Bearer {create_therapist_token()}") == 403, path


def test_two_people_cannot_see_each_others_chats(client):
    anna, ben = join(client), join(client)
    say(client, anna, "a private thing about my divorce")
    assert say(client, ben, "hi", session_id=anna.chat).status_code == 403
    say(client, ben, "hello from ben")
    for path in ("/api/session", "/api/me/export", "/api/mood/patterns"):
        assert "divorce" not in client.get(path, headers=ben.headers).text
    assert [m["content"] for m in client.get("/api/session", headers=anna.headers).json()["messages"]] == ["a private thing about my divorce", "Reply 1"]
    assert client.app.state.pipeline.turns[-1].history == []


# ---------- Conversation ----------

def test_a_conversation_moves_through_the_stages_in_one_session(client, tmp_path):
    person = join(client)
    answers = [say(client, person, text, session_id=person.chat).json()
               for text in ("my heart is racing", "it started this morning", "yes, every day")]
    assert [a["stage_number"] for a in answers] == [1, 2, 3]
    assert {a["session_id"] for a in answers} == {person.chat}
    assert all(a["saved"] for a in answers)
    assert "crisis" not in answers[0]
    assert sql(tmp_path, "SELECT (SELECT count(*) FROM patients), (SELECT count(*) FROM sessions), message_count FROM sessions") == [(1, 1, 6)]
    # PostgreSQL refuses values that are longer than their column, so a long name has to be cut before saving.
    assert sql(tmp_path, "SELECT DISTINCT length(framework_used) FROM messages WHERE sender = 'bot'") == [(160,)]


def test_leaving_out_the_session_continues_the_open_chat(client):
    person = join(client)
    assert say(client, person, "one").json()["session_id"] == say(client, person, "two").json()["session_id"] == person.chat


def test_messages_come_back_in_the_order_they_were_written(client, monkeypatch):
    import gateway_storage
    frozen = datetime.now(timezone.utc)
    monkeypatch.setattr(gateway_storage, "utcnow", lambda: frozen)  # the Windows clock often gives the same time twice
    person = join(client)
    for text in ("one", "two", "three"):
        say(client, person, text)
    expected = [("patient", "one"), ("bot", "Reply 1"), ("patient", "two"), ("bot", "Reply 2"), ("patient", "three"), ("bot", "Reply 3")]
    messages = client.get("/api/session", headers=person.headers).json()["messages"]
    assert [(m["sender"], m["content"]) for m in messages] == expected
    assert [(h["role"], h["content"]) for h in client.app.state.pipeline.turns[-1].history] == [
        ("user", "one"), ("assistant", "Reply 1"), ("user", "two"), ("assistant", "Reply 2")]
    assert messages[0]["details"] is None
    assert set(messages[1]["details"]) == {"stage_number", "stage_label", "crisis_flag", "alert", "note", "analysis", "treatment_plan"}


def test_a_new_chat_starts_empty_and_the_old_one_is_closed(client, tmp_path):
    person = join(client)
    say(client, person, "old words")
    fresh = client.post("/api/session/new", headers=person.headers)
    assert fresh.status_code == 201 and fresh.json()["session_id"] != person.chat
    restored = client.get("/api/session", headers=person.headers).json()
    assert (restored["session_id"], restored["messages"]) == (fresh.json()["session_id"], [])
    assert sql(tmp_path, "SELECT count(*) FROM sessions WHERE ended_at IS NULL") == [(1,)]
    # A second tab that still has the old id lands in the open chat.
    assert say(client, person, "hi", session_id=person.chat).json()["session_id"] == fresh.json()["session_id"]


@pytest.mark.parametrize("body", [
    {}, {"message": "   "}, {"voice_input": {}}, {"voice_input": {"pitch_mean_hz": 200}}, {"message": "", "voice_input": {"transcript": " "}}])
def test_an_empty_message_is_refused(client, body):
    person = join(client)
    assert client.post("/api/chat", json=body, headers=person.headers).status_code == 400
    assert client.app.state.pipeline.turns == []


def test_a_mood_check_in_alone_is_stored_as_what_it_is(client):
    person = join(client)
    assert client.post("/api/chat", json={"self_reported_mood": {"mood_score": 4, "energy_level": "LOW"}}, headers=person.headers).status_code == 200
    assert client.app.state.pipeline.turns[0].text == ""
    assert client.get("/api/session", headers=person.headers).json()["messages"][0]["content"] == "Mood check-in: 4 out of 10, low energy"


def test_a_message_that_is_too_long_is_refused(client):
    person = join(client)
    assert say(client, person, "a" * 5000).status_code == 200
    too_long = say(client, person, "a" * 5001)
    assert too_long.status_code == 422 and "5,000 characters" in too_long.json()["detail"]


def test_problems_are_explained_in_plain_words(client):
    person = join(client)

    def detail(path, body):
        answer = client.post(path, json=body, headers=person.headers)
        assert answer.status_code == 422
        return answer.json()["detail"]

    assert detail("/api/journal", {"kind": "exercise", "title": "  ", "text": "words"}) == 'Please fill in "title".'
    assert detail("/api/mood/daily", {"log_date": today()}) == 'Please fill in "mood score".'
    assert detail("/api/mood/daily", {"log_date": today(), "mood_score": 11}) == 'Please check "mood score": it should be less than or equal to 10.'
    assert detail("/api/mood/daily", {"log_date": "soon", "mood_score": 5}).startswith('Please check "log date": it should be a valid date')
    assert "5,000 characters" in detail("/api/journal", {"kind": "exercise", "title": "T", "text": "a" * 5001})


def test_half_an_emoji_does_not_break_saving(client):
    person = join(client)
    answer = client.post("/api/chat", content='{"message": "hello \\ud83d"}', headers={**person.headers, "Content-Type": "application/json"})
    assert answer.status_code == 200 and answer.json()["saved"] is True


def test_no_database_connection_is_held_while_other_services_work(client):
    person = join(client)
    engine = client.app.state.database.engine.sync_engine
    counts = {"checkout": 0, "checkin": 0}
    seen = []
    for name in counts:
        event.listen(engine, name, lambda *_, name=name: counts.update({name: counts[name] + 1}))
    client.app.state.pipeline.during_run = lambda: seen.append(dict(counts))
    say(client, person, "hello")
    assert len(seen) == 1 and seen[0]["checkout"] == seen[0]["checkin"] > 0


def test_average_sentiment_uses_only_messages_with_a_score(client, tmp_path):
    person = join(client)
    for value in (-0.8, None, 0.2):
        client.app.state.pipeline.sentiment = value
        say(client, person, "hello")
    average, count = sql(tmp_path, "SELECT avg_sentiment, sentiment_count FROM sessions")[0]
    assert (round(average, 6), count) == (-0.3, 2)


# ---------- Alerts ----------

def test_an_alert_gets_through_without_sign_in(client):
    data = assert_alert_only(client.post("/api/chat", json={"message": DANGER}))
    assert data["session_id"] is None and data["bot_response"] == data["alert"]["message"] and data["crisis_flag"] is True


def test_an_alert_gets_through_with_a_broken_database(broken):
    headers = {"Authorization": f"Bearer {create_patient_token(uuid.uuid4())}"}
    data = assert_alert_only(broken.post("/api/chat", json={"message": DANGER}, headers=headers))
    assert "sqlite" not in json.dumps(data).lower()
    ordinary = broken.post("/api/chat", json={"message": "hello"}, headers=headers)
    assert ordinary.status_code == 503 and "storage" in ordinary.json()["detail"]


def test_an_alert_gets_through_when_the_pipeline_crashes(client):
    def crash():
        raise RuntimeError(DANGER)
    client.app.state.pipeline.during_run = crash
    assert_alert_only(say(client, join(client), DANGER))


@pytest.mark.parametrize("body", [
    {"message": DANGER, "session_id": "not-an-id"},
    {"message": DANGER, "self_reported_mood": {"mood_score": 99}},
    {"message": DANGER + "." + " a" * 5000},
    {"message": "I'm fine", "voice_input": {"transcript": DANGER}, "session_id": 7}])
def test_an_alert_gets_through_a_badly_formed_request(client, body):
    data = assert_alert_only(client.post("/api/chat", json=body))
    assert data["bot_response"] and "session_id" in data


def test_a_gentle_check_in_also_gets_through(client):
    data = client.post("/api/chat", json={"message": "I used to want to die when I was at school"}).json()
    assert data["alert"]["level"] == "CHECK_IN" and data["crisis_flag"] is False and data["alert"]["helplines"]


def test_spoken_words_are_checked_and_kept(client, tmp_path):
    person = join(client)
    answer = say(client, person, "I'm fine", voice_input={"transcript": DANGER}).json()
    assert answer["alert"]["level"] == "CRITICAL"
    assert sql(tmp_path, "SELECT source, level, trigger_text FROM crisis_events") == [("voice", "CRITICAL", f"I'm fine\n\n{DANGER}")]
    say(client, person, None, voice_input={"transcript": "only spoken"})
    assert client.app.state.pipeline.turns[1].text == "only spoken"
    assert client.get("/api/session", headers=person.headers).json()["messages"][2]["content"] == "only spoken"


def test_the_more_urgent_of_two_results_wins(gateway):
    third = CrisisResult("CRITICAL", "THIRD_PARTY", "THIRD_PARTY_REPORT")
    both = gateway.worse_of(third, CrisisResult("CRITICAL", "SELF", "EXPLICIT"))
    assert both.category == "SELF" and both.also_third_party
    assert gateway.worse_of(CrisisResult("CHECK_IN", "SELF", "PAST"), CrisisResult(medical_caution=True)).medical_caution


def test_the_lowest_mood_score_raises_an_alert(client, tmp_path):
    person = join(client)
    answer = say(client, person, "not great", self_reported_mood={"mood_score": 1, "energy_level": "MEDIUM"}).json()
    assert answer["alert"]["trigger_type"] == "MOOD" and answer["crisis_flag"] is True
    assert sql(tmp_path, "SELECT source, category, level, trigger_text FROM crisis_events") == [
        ("mood_scale", "SELF", "HIGH", "not great\n\nMood check-in: 1 out of 10, medium energy")]
    assert say(client, join(client), "not great", self_reported_mood={"mood_score": 2}).json()["alert"] is None


def test_the_crisis_flag_survives_later_messages(client, tmp_path):
    person = join(client)
    assert say(client, person, DANGER).json()["crisis_flag"] is True
    for text in ("ok", "thanks"):
        assert say(client, person, text).json()["crisis_flag"] is False
    assert sql(tmp_path, "SELECT crisis_flag, severity FROM sessions") == [(1, "MILD")]
    assert sql(tmp_path, "SELECT source, category, level, trigger_text FROM crisis_events") == [("chat", "SELF", "CRITICAL", DANGER)]
    assert [t.turns_since_alert for t in client.app.state.pipeline.turns] == [None, 0, 1]


def test_an_old_alert_no_longer_counts_as_recent(client, tmp_path):
    person = join(client)
    say(client, person, DANGER)
    _change(tmp_path, "UPDATE messages SET created_at = '2020-01-01 00:00:00.000000'")
    say(client, person, "hello again")
    assert client.app.state.pipeline.turns[-1].turns_since_alert is None


def test_an_alert_from_the_ai_model_is_stored(client, tmp_path):
    client.app.state.pipeline.crisis = possible_risk("MODEL")
    assert say(client, join(client), "hello").json()["crisis_flag"] is True
    assert sql(tmp_path, "SELECT source, trigger_type FROM crisis_events") == [("chat", "MODEL")]
    assert sql(tmp_path, "SELECT crisis_flag FROM sessions") == [(1,)]


WRITTEN = [
    ("/api/mood/daily", {"log_date": today(), "mood_score": 5, "reflection_note": DANGER}, "daily_note"),
    ("/api/mood/daily", {"log_date": today(), "mood_score": 5, "activities": [DANGER]}, "daily_note"),
    ("/api/mood/daily", {"log_date": today(), "mood_score": 1}, "mood_scale"),
    ("/api/journal", {"kind": "pattern", "title": "Today", "text": DANGER}, "journal"),
    ("/api/wellness/feedback", {"exercise_id": "box_breathing", "helpfulness": "NOT_HELPFUL", "feedback_notes": DANGER}, "feedback"),
    ("/api/assessment/phq9", {"answers": [0] * 8 + [1]}, "phq9"),
]


@pytest.mark.parametrize("path, body, source", WRITTEN)
def test_everything_people_write_is_checked(client, broken_after, tmp_path, path, body, source):
    person = join(client)
    answer = client.post(path, json=body, headers=person.headers)
    assert answer.status_code in (200, 201) and answer.json()["saved"] is True
    assert "emergency" in {h["id"] for h in answer.json()["alert"]["helplines"]}
    assert sql(tmp_path, "SELECT source, session_id FROM crisis_events") == [(source, person.chat.replace("-", ""))]
    assert sql(tmp_path, "SELECT crisis_flag FROM sessions") == [(1,)]
    assert_alert_only(client.post(path, json=body))  # not signed in
    broken_after()
    assert_alert_only(client.post(path, json=body, headers=person.headers))


@pytest.fixture
def broken_after(tmp_path):
    return lambda: _change(tmp_path, "DROP TABLE patients")


def _change(tmp_path, statement):
    with sqlite3.connect(tmp_path / "data" / "mindcare.db") as db:
        db.execute(statement)


# ---------- Failed saves and health ----------

@pytest.mark.parametrize("message", ["hello", DANGER])
def test_a_failed_save_keeps_the_reply(client, tmp_path, message):
    person = join(client)
    client.app.state.pipeline.during_run = lambda: _change(tmp_path, "DROP TABLE messages")
    answer = say(client, person, message)
    assert answer.status_code == 200 and answer.json()["saved"] is False
    assert answer.json()["stage_label"] == STAGES[1]  # the pipeline's own reply, not a substitute
    assert (answer.json()["alert"] is not None) == (message == DANGER)
    assert sql(tmp_path, "SELECT message_count FROM sessions") == [(0,)]


def test_health_tells_the_truth(client, broken_after):
    assert client.get("/health").json() == {"status": "healthy", "service": "gateway", "database": "connected"}
    broken_after()
    assert client.get("/health").json()["database"] == "unavailable"


def test_health_notices_a_database_that_cannot_be_written(client):
    engine = client.app.state.database.engine
    event.listen(engine.sync_engine, "checkout", lambda connection, *_: connection.cursor().execute("PRAGMA query_only=ON"))
    assert client.get("/health").json()["status"] == "degraded"


def test_the_database_is_tried_again_after_a_bad_start(gateway, monkeypatch, tmp_path):
    folder = tmp_path / "late"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(folder / 'x.db').as_posix()}")
    with TestClient(gateway.app) as c:
        assert c.get("/health").json()["status"] == "degraded"
        folder.mkdir()
        assert c.get("/health").json()["status"] == "healthy"
        join(c)


def test_info_is_cached_and_lists_every_service(client):
    first = client.get("/api/info").json()
    assert set(first["services"]) == {"gateway", "database", "crisis", "language", "classifier", "replies", "dashboard"}
    assert first["external_ai"] is False and first["services"]["database"]["online"] is True
    client.get("/api/info")
    assert client.app.state.pipeline.status_calls == 1


# ---------- Questionnaires ----------

LABELS = [
    ("phq9", [1] * 4 + [0] * 5, "Minimal"), ("phq9", [1] * 5 + [0] * 4, "Mild"), ("phq9", [3] * 3 + [0] * 6, "Mild"),
    ("phq9", [2] * 5 + [0] * 4, "Moderate"), ("phq9", [2] * 7 + [0] * 2, "Moderate"), ("phq9", [3] * 5 + [0] * 4, "Moderately severe"),
    ("phq9", [3] * 6 + [1, 0, 0], "Moderately severe"), ("phq9", [3] * 6 + [2, 0, 0], "Severe"), ("phq9", [3] * 9, "Severe"),
    ("gad7", [1] * 4 + [0] * 3, "Minimal"), ("gad7", [1] * 5 + [0] * 2, "Mild"), ("gad7", [3] * 3 + [0] * 4, "Mild"),
    ("gad7", [2] * 5 + [0] * 2, "Moderate"), ("gad7", [2] * 7, "Moderate"), ("gad7", [3] * 5 + [0] * 2, "Severe"), ("gad7", [3] * 7, "Severe"),
]


def test_questionnaire_labels(client):
    person = join(client)
    assert client.get("/api/assessment/latest", headers=person.headers).json() == {"phq9": None, "gad7": None}
    for name, answers, label in LABELS:
        data = client.post(f"/api/assessment/{name}", json={"answers": answers}, headers=person.headers).json()
        assert (data["severity_label"], data["total_score"], data["max_score"]) == (label, sum(answers), len(answers) * 3)
        assert "not a diagnosis" in data["interpretation"] and data["saved"] is True
        assert (data["alert"] is not None) == (name == "phq9" and answers[8] > 0)
    latest = client.get("/api/assessment/latest", headers=person.headers).json()
    assert (latest["phq9"]["total_score"], latest["phq9"]["severity_label"], latest["phq9"]["max_score"]) == (27, "Severe", 27)
    assert set(latest["gad7"]) == {"total_score", "max_score", "severity_label", "taken_at"} and latest["gad7"]["total_score"] == 21


def test_wrong_questionnaire_answers_are_refused(client):
    person = join(client)
    for answers in ([0] * 8, [0] * 10, [0] * 8 + [4], [0] * 8 + [-1], [0] * 8 + [None], [0] * 8 + [1.5]):
        assert client.post("/api/assessment/phq9", json={"answers": answers}, headers=person.headers).status_code == 422, answers


# ---------- Daily mood ----------

def test_a_mood_entry_keeps_the_date_and_the_zero_that_were_sent(client):
    person = join(client)
    for days_ago in (1, 0, -1):  # India is ahead of UTC, other places are behind it
        body = {"log_date": today(days_ago), "mood_score": 3, "sleep_hours": 0, "stress_level": None}
        log = client.post("/api/mood/daily", json=body, headers=person.headers).json()["log"]
        assert (log["log_date"], log["sleep_hours"], log["stress_level"]) == (today(days_ago), 0, None)
    logs = client.get("/api/mood/daily?limit=2", headers=person.headers).json()["logs"]
    assert [log["log_date"] for log in logs] == [today(-1), today(0)]
    assert set(logs[0]) == {"log_id", "log_date", "mood_score", "sleep_hours", "sleep_quality", "stress_level", "activities", "reflection_note", "created_at"}


def test_an_entry_that_waited_offline_is_still_accepted(client):
    answer = client.post("/api/mood/daily", json={"log_date": today(5), "mood_score": 5}, headers=join(client).headers)
    assert answer.status_code == 201 and answer.json()["log"]["log_date"] == today(5)


@pytest.mark.parametrize("days_ago", [32, -2])
def test_a_date_in_the_future_or_long_ago_is_refused(client, days_ago):
    answer = client.post("/api/mood/daily", json={"log_date": today(days_ago), "mood_score": 5}, headers=join(client).headers)
    assert answer.status_code == 422 and "date" in answer.json()["detail"]


def _logs(*rows):
    start = date(2026, 1, 1)
    return [SimpleNamespace(log_date=start - timedelta(days=i), mood_score=m, sleep_hours=s, activities=a) for i, (m, s, a) in enumerate(rows)]


def _patterns(gateway, *rows):
    return gateway.find_patterns(_logs(*rows))


def test_no_sleep_counts_as_zero_and_missing_sleep_as_unknown(gateway):
    found = _patterns(gateway, (2, 0.0, []), (2, 3.0, []), (8, 8.0, []), (8, 7.0, []), (5, None, []))
    assert found["averages"]["mood_after_less_sleep"] == 2 and found["averages"]["mood_after_7h_sleep"] == 8
    assert len(found["insights"]) == 1 and "8.0 out of 10 on 2 days" in found["insights"][0]
    assert "not proof" in found["insights"][0]


def test_exercise_days_are_compared_with_the_other_days(gateway):
    found = _patterns(gateway, (3, None, ["Exercise"]), (3, None, ["Nature Walk"]), (8, None, []), (8, None, ["Social"]))
    assert found["averages"]["mood_with_exercise"] == 3 and found["averages"]["mood_without_exercise"] == 8
    assert "3.0" in found["insights"][0] and "8.0" in found["insights"][0]


@pytest.mark.parametrize("activity, expected", [
    ("Got drunk", False), ("Brunch with friends", False), ("skipped the gym", False), ("no exercise", False), ("Social", False),
    ("Exercise", True), ("Gym", True), ("Yoga", True), ("cycling", True), ("Went for a run", True), ("Nature Walk", True)])
def test_activities_are_matched_as_whole_words(activity, expected):
    from mood_patterns import is_exercise
    assert is_exercise(activity) is expected


def test_one_day_is_not_a_pattern(gateway):
    found = _patterns(gateway, (2, 4.0, []), (8, 8.0, ["Gym"]), (8, 8.0, ["Gym"]))
    assert found["insights"] == [] and found["sufficient_data"] is False
    twice_in_one_day = _logs((2, 4.0, []), (2, 4.0, []), (8, 8.0, []), (8, 8.0, []))
    twice_in_one_day[1].log_date = twice_in_one_day[0].log_date
    assert gateway.find_patterns(twice_in_one_day)["insights"] == []


def test_equal_groups_are_not_called_a_difference(gateway):
    assert "about the same" in _patterns(gateway, (5, 4.0, []), (5, 4.0, []), (5, 8.0, []), (5, 8.0, []))["insights"][0]


def test_patterns_endpoint_without_and_with_chats(client):
    person = join(client)
    empty = client.get("/api/mood/patterns", headers=person.headers).json()
    assert empty == {"entry_count": 0, "sufficient_data": False, "insights": [], "daily_sentiment": [], "dominant_state": None,
                     "averages": dict.fromkeys(("mood_after_7h_sleep", "mood_after_less_sleep", "mood_with_exercise", "mood_without_exercise"))}
    pipeline = client.app.state.pipeline
    for pipeline.sentiment, pipeline.state in ((-0.6, "SYMPATHETIC"), (None, "UNKNOWN"), (0.2, "SYMPATHETIC"), (None, "DORSAL_VAGAL")):
        say(client, person, "hello")
    data = client.get("/api/mood/patterns", headers=person.headers).json()
    assert data["dominant_state"] == {"state": "SYMPATHETIC", "percent": 67, "messages": 3}
    assert sum(d["messages"] for d in data["daily_sentiment"]) == 4
    assert data["daily_sentiment"][-1]["average"] == -0.2


def test_chat_days_follow_the_persons_own_calendar(gateway):
    late = SimpleNamespace(created_at=datetime(2026, 12, 23, 19, 0, tzinfo=timezone.utc), sender="patient", sentiment_score=0.1, details=None)
    assert gateway.chat_summary([late], timedelta(minutes=330))["daily_sentiment"][0]["date"] == date(2026, 12, 24)  # 00:30 in India


# ---------- Exercises ----------

def _library():
    return json.loads(SHARED_LIBRARY.read_text(encoding="utf-8"))["exercises"]


def test_the_two_library_files_are_identical():
    assert SHARED_LIBRARY.read_bytes() == (ROOT / "frontend" / "src" / "wellness-library.json").read_bytes()


def test_library_shape_and_breathing_patterns(client):
    data = client.get("/api/wellness/library").json()
    assert data["categories"] == ["BREATHWORK", "SOMATIC", "JOURNALING"] and len(data["exercises"]) == 12
    seconds = {}
    for e in data["exercises"]:
        assert set(e) == {"id", "title", "category", "duration_mins", "target_need", "description", "steps", "rationale", "caution", "breathing"}
        assert (e["breathing"] is not None) == (e["category"] == "BREATHWORK")
        if e["breathing"]:
            assert "dizzy" in e["caution"]
            phases = e["breathing"]["phases"]
            seconds[e["id"]] = [(p["action"], p["seconds"]) for p in phases]
            total = sum(p["seconds"] for p in phases) * e["breathing"]["cycles"]
            assert (e["duration_mins"] - 1) * 60 < total <= e["duration_mins"] * 60
    assert seconds == {
        "physio_sigh": [("inhale", 3), ("inhale", 1), ("exhale", 6)],
        "box_breathing": [("inhale", 4), ("hold", 4), ("exhale", 4), ("rest", 4)],
        "vagus_478": [("inhale", 4), ("hold", 7), ("exhale", 8)],
    }


def test_library_makes_no_medical_claims_and_warns_where_needed():
    text = SHARED_LIBRARY.read_text(encoding="utf-8").lower()
    for claim in ("alveoli", "autonomic", "within 90 seconds", "vagus nerve", "vagal", "parasympathetic", "cortex", "guarantee", "cure"):
        assert claim not in text.replace("polyvagal_orienting", "").replace("ventral_gratitude", ""), claim
    caution = {e["id"]: (e["caution"] or "") for e in _library()}
    for word in ("heart condition", "fainted", "pregnant"):
        for exercise in ("tipp_cold_dive", "box_breathing", "vagus_478"):
            assert word in caution[exercise].replace("heart or lung condition", "heart condition"), (exercise, word)
    assert "injured" in caution["pmr_muscle_release"]


def _recommend(client, person=None, **body):
    data = client.post("/api/wellness/recommend", json=body, headers=person.headers if person else {}).json()
    return data["recommended_activity"], data["reason"]


NEEDS = ("ACUTE_PANIC", "LOW_ENERGY", "WORK_STRESS", "RACING_THOUGHTS_SLEEP", "QUICK_RESET")


def test_every_recommendation_fits_the_time_and_has_a_true_reason(client):
    for need in NEEDS:
        for minutes in (2, 5, 10):
            for category in (None, "BREATHWORK", "SOMATIC", "JOURNALING"):
                picked, reason = _recommend(client, expressed_need=need, preferred_time_mins=minutes, category_preference=category)
                assert picked["duration_mins"] <= minutes
                possible = any(e["target_need"] == need and e["duration_mins"] <= minutes for e in _library())
                assert (picked["target_need"] == need) == possible
                assert ("did not find a good match" in reason) == (not possible)
                assert re.search(rf"about {picked['duration_mins']} minutes", reason)
                if need != "ACUTE_PANIC":
                    assert picked["id"] != "tipp_cold_dive"


def test_a_time_shorter_than_every_exercise_is_said_plainly(client):
    picked, reason = _recommend(client, expressed_need="ACUTE_PANIC", preferred_time_mins=1)
    assert picked["duration_mins"] == 2 and "Nothing here is as short as 1 minute." in reason


def test_ratings_change_the_suggestions(client):
    person = join(client)

    def rate(exercise, rating):
        body = {"exercise_id": exercise, "helpfulness": rating}
        assert client.post("/api/wellness/feedback", json=body, headers=person.headers).json() == {"saved": True, "alert": None}

    ask = {"expressed_need": "ACUTE_PANIC", "preferred_time_mins": 5}
    assert _recommend(client, person, **ask)[0]["id"] == "physio_sigh"
    rate("physio_sigh", "NOT_HELPFUL")
    assert _recommend(client, person, **ask)[0]["id"] == "sensory_54321"
    assert _recommend(client, **ask)[0]["id"] == "physio_sigh"  # nobody else is affected
    rate("physio_sigh", "VERY_HELPFUL")  # people may change their mind
    picked, reason = _recommend(client, person, **ask)
    assert picked["id"] == "physio_sigh" and "You said before that it helped." in reason
    rate("ventral_gratitude", "VERY_HELPFUL")
    rate("cbt_thought_defusion", "VERY_HELPFUL")
    picked, reason = _recommend(client, person, expressed_need="RACING_THOUGHTS_SLEEP", preferred_time_mins=5)
    assert picked["id"] == "worry_container" and "writing exercises helpful before" in reason
    rate("somatic_shakeout", "NOT_HELPFUL")
    assert _recommend(client, person, expressed_need="QUICK_RESET")[0]["id"] == "panoramic_vision"


def test_recommendations_work_without_a_database(broken):
    headers = {"Authorization": f"Bearer {create_patient_token(uuid.uuid4())}"}
    assert broken.post("/api/wellness/recommend", json={"expressed_need": "LOW_ENERGY"}, headers=headers).status_code == 200


def test_feedback_for_an_unknown_exercise_is_refused(client):
    body = {"exercise_id": "nope", "helpfulness": "NEUTRAL"}
    assert client.post("/api/wellness/feedback", json=body, headers=join(client).headers).status_code == 404


# ---------- A person's own data ----------

def _fill_everything(client, person):
    say(client, person, f"chat words. {DANGER}")
    for path, body in [
        ("/api/mood/daily", {"log_date": today(), "mood_score": 6, "reflection_note": "note words", "activities": ["Gym"]}),
        ("/api/journal", {"kind": "pattern", "title": "Title words", "text": "journal words"}),
        ("/api/wellness/feedback", {"exercise_id": "box_breathing", "helpfulness": "NEUTRAL", "feedback_notes": "feedback words"}),
        ("/api/assessment/phq9", {"answers": [1] * 8 + [0]}),
        ("/api/assessment/gad7", {"answers": [2] * 7}),
    ]:
        assert client.post(path, json=body, headers=person.headers).json()["saved"] is True


def test_export_contains_every_kind_of_data(client):
    person = join(client)
    _fill_everything(client, person)
    client.post("/api/session/new", headers=person.headers)
    data = client.get("/api/me/export", headers=person.headers).json()
    by_table = {"patients": [data["profile"]], "sessions": data["chats"], "messages": [m for c in data["chats"] for m in c["messages"]],
                "crisis_events": data["alerts"], "phq9_responses": data["phq9"], "gad7_responses": data["gad7"],
                "daily_mood_logs": data["mood_logs"], "journal_entries": data["journal"], "wellness_feedback": data["wellness_feedback"]}
    assert set(by_table) == set(Base.metadata.tables)  # a new table must be added to the export
    for table, rows in by_table.items():
        assert rows, table
        assert set(rows[0]) - {"messages"} == set(Base.metadata.tables[table].columns.keys()), table
    text = json.dumps(data)
    for words in ("chat words", "note words", "journal words", "feedback words", DANGER):
        assert words in text
    assert len(data["chats"]) == 2 and [m["position"] for m in by_table["messages"]] == [1, 2]


def test_delete_removes_every_row_and_ends_the_sign_in(client, tmp_path):
    person, other = join(client), join(client)
    _fill_everything(client, person)
    _fill_everything(client, other)
    before = {t: sql(tmp_path, f"SELECT count(*) FROM {t}")[0][0] for t in Base.metadata.tables}
    assert client.delete("/api/me", headers=person.headers).json() == {"deleted": True}
    after = {t: sql(tmp_path, f"SELECT count(*) FROM {t}")[0][0] for t in Base.metadata.tables}
    assert all(before[t] == 2 * after[t] > 0 for t in before), (before, after)
    assert say(client, person, "hello").status_code == 401
    assert client.get("/api/me/export", headers=person.headers).status_code == 401


def test_deleted_text_is_gone_from_the_database_files(gateway, tmp_path):
    secret = "purple elephants on the balcony"
    with TestClient(gateway.app) as client:
        person = join(client)
        say(client, person, secret)
        client.post("/api/journal", json={"kind": "exercise", "title": "Note", "text": secret * 200}, headers=person.headers)
        assert client.delete("/api/me", headers=person.headers).status_code == 200
        files = [f for f in (tmp_path / "data").glob("mindcare.db*") if not f.name.endswith("-shm")]
        assert files and all(secret.encode() not in f.read_bytes() for f in files)


def test_an_expired_sign_in_can_only_delete(client, monkeypatch):
    person = join(client)
    monkeypatch.setenv("PATIENT_TOKEN_DAYS", "-1")
    renewed = client.get("/api/session", headers=person.headers).json()["access_token"]  # expired, because of the line above
    old = {"Authorization": f"Bearer {renewed}"}
    assert client.get("/api/me/export", headers=old).status_code == client.get("/api/session", headers=old).status_code == 401
    assert client.delete("/api/me", headers=old).json() == {"deleted": True}
    assert client.get("/api/session", headers=person.headers).status_code == 401


def test_a_person_deleted_while_waiting_still_gets_the_reply(client, tmp_path):
    person = join(client)

    def erase():
        with sqlite3.connect(tmp_path / "data" / "mindcare.db") as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("DELETE FROM patients")
    client.app.state.pipeline.during_run = erase
    answer = say(client, person, "hello").json()
    assert (answer["bot_response"], answer["saved"]) == ("Reply 1", False)
    assert sql(tmp_path, "SELECT count(*) FROM messages") == [(0,)]


# ---------- With the real pipeline ----------

def test_the_real_pipeline_fits_the_gateway(loaded, monkeypatch, tmp_path):
    """The other services are switched off here, which the pipeline has to cope with."""
    import gateway_storage
    monkeypatch.setattr(gateway_storage, "DATABASE_SECONDS", 60)
    for name in ("CRISIS", "NLP", "CLASSIFIER", "PROTOCOL", "DASHBOARD"):
        monkeypatch.setenv(f"{name}_SERVICE_URL", "http://127.0.0.1:9")  # nothing listens there
    with TestClient(loaded.app) as client:
        person = join(client)
        answers = [say(client, person, text).json() for text in ("my heart is racing", "it started this morning", "every day", DANGER, "ok")]
        assert [a["stage_number"] for a in answers[:3]] == [1, 2, 3]
        assert [a["crisis_flag"] for a in answers] == [False, False, False, True, False]
        assert all(a["saved"] for a in answers)
        refused = assert_alert_only(client.post("/api/chat", json={"message": DANGER}))
        assert set(refused) == set(answers[3]) and refused["stage_label"] == answers[3]["stage_label"]
        services = client.get("/api/info").json()["services"]
        assert not any(services[name]["online"] for name in ("crisis", "language", "classifier", "replies", "dashboard"))
        assert len(client.get("/api/session", headers=person.headers).json()["messages"]) == 10


# ---------- The example on the "How it works" screen ----------

def test_the_demo_answers_without_signing_in_and_stores_nothing(client, tmp_path):
    me = join(client)
    normal = client.post("/api/demo", json={"message": "I feel worried about my exams"})
    danger = client.post("/api/demo", json={"message": DANGER}, headers=me.headers)
    assert normal.status_code == danger.status_code == 200
    assert normal.json()["alert"] is None and danger.json()["alert"]["helplines"]
    assert not normal.json()["saved"] and not danger.json()["saved"]
    assert client.get("/api/session", headers=me.headers).json()["messages"] == []
    assert DANGER not in client.get("/api/me/export", headers=me.headers).text
