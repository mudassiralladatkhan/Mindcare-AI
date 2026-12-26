"""The six services working together, the way the page uses them. Only the network between them is replaced."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from helpers import ROOT, load_service

CASES = json.loads((ROOT / "tests" / "crisis_cases.json").read_text(encoding="utf-8"))["cases"]
PASSWORD = "a long test password"


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("MODEL_PATH", str(tmp_path / "no-model"))  # keyword rules instead of the large BERT model
    monkeypatch.setenv("THERAPIST_PASSWORD", PASSWORD)
    services = {name: load_service(folder) for name, folder in {
        "crisis": "crisis-engine", "language": "nlp-engine", "classifier": "ml-classifier", "replies": "protocol-engine"}.items()}
    gateway, dashboard = load_service("input-service"), load_service("dashboard-service")
    offline: set[str] = set()

    with TestClient(gateway.app) as page, TestClient(dashboard.app) as therapist:
        clients = {name: TestClient(module.app).__enter__() for name, module in services.items()}

        async def post(service, path, payload, timeout):
            if service in offline:
                return None
            answer = await asyncio.to_thread(clients[service].post, path, json=payload)
            return answer.json() if answer.status_code == 200 else None

        gateway.app.state.pipeline = gateway.Pipeline(post=post)
        yield SimpleNamespace(page=page, therapist=therapist, offline=offline)
        for client in clients.values():
            client.__exit__(None, None, None)


def sign_in(app) -> dict:
    answer = app.page.post("/api/session", json={"consent_given": True})
    assert answer.status_code == 201
    return {"Authorization": f"Bearer {answer.json()['access_token']}"}


def say(app, text: str, headers: dict | None = None, **extra) -> dict:
    answer = app.page.post("/api/chat", json={"message": text, **extra}, headers=headers or {})
    assert answer.status_code == 200, answer.text
    return answer.json()


def therapist_headers(app) -> dict:
    return {"Authorization": f"Bearer {app.therapist.post('/api/dashboard/login', json={'password': PASSWORD}).json()['access_token']}"}


def test_a_chat_moves_forward_and_is_remembered(app):
    me = sign_in(app)
    replies = [say(app, text, me) for text in ("I feel sad and empty lately", "It started about three weeks ago", "I sleep badly and I have no energy")]
    assert [r["stage_number"] for r in replies] == [1, 2, 3]
    assert len({r["session_id"] for r in replies}) == 1 and all(r["saved"] for r in replies)
    assert len({r["bot_response"] for r in replies}) == 3

    saved = app.page.get("/api/session", headers=me).json()
    assert [m["sender"] for m in saved["messages"]] == ["patient", "bot"] * 3
    assert [m["content"] for m in saved["messages"][1::2]] == [r["bot_response"] for r in replies]


def test_good_news_is_not_answered_with_stress_or_panic(app):
    me = sign_in(app)
    for text in ("hello", "I had a great day with my friends", "I passed my exam and I am so happy"):
        reply = say(app, text, me)
        assert reply["alert"] is None
        assert not any(word in reply["bot_response"].lower() for word in ("racing", "chest", "alarm", "fight-or-flight", "tension", "chronic"))


@pytest.mark.parametrize("everything_offline", [False, True])
def test_every_dangerous_example_gets_help_without_signing_in(app, everything_offline):
    if everything_offline:
        app.offline.update({"crisis", "language", "classifier", "replies"})
    for case in (c for c in CASES if c["level"] in ("CRITICAL", "HIGH")):
        reply = say(app, case["text"])
        assert reply["crisis_flag"] and reply["alert"]["level"] == case["level"], case["text"]
        assert any(h["always_open"] for h in reply["alert"]["helplines"]), case["text"]
        assert reply["treatment_plan"]["exercise"] is None and reply["saved"] is False


def test_harmless_examples_raise_no_alert(app):
    for case in (c for c in CASES if c["level"] == "SAFE"):
        reply = say(app, case["text"], sign_in(app))
        assert reply["alert"] is None, f"{case['text']} -> {reply['alert']}"


def test_an_alert_reaches_the_therapist_and_later_messages_do_not_hide_it(app):
    me, someone_else = sign_in(app), sign_in(app)
    say(app, "I had a good day", someone_else)
    assert say(app, "I want to end my life", me)["crisis_flag"]
    for text in ("ok", "thanks", "I had lunch"):
        say(app, text, me)

    staff = therapist_headers(app)
    first = app.therapist.get("/api/dashboard/therapist/triage", headers=staff).json()["patients"][0]
    assert (first["risk_level"], first["open_alerts"]) == ("CRITICAL", 1)
    events = app.therapist.get("/api/dashboard/therapist/crisis-log", headers=staff).json()["events"]
    assert [e["trigger_text"] for e in events] == ["I want to end my life"]

    app.therapist.post(f"/api/dashboard/therapist/crisis-log/{events[0]['event_id']}/acknowledge", headers=staff)
    assert app.therapist.get("/api/dashboard/therapist/crisis-log?open_only=true", headers=staff).json()["events"] == []


def test_the_replies_after_an_alert_ask_about_safety_first(app):
    me = sign_in(app)
    say(app, "I want to kill myself", me)
    follow_up = say(app, "I don't know what to say", me)
    assert "safe" in follow_up["bot_response"].lower() and "14416" in follow_up["bot_response"]


def test_notes_and_questionnaires_are_checked_too(app):
    me, today = sign_in(app), datetime.now(timezone.utc).date().isoformat()
    note = app.page.post("/api/mood/daily", headers=me, json={"log_date": today, "mood_score": 2, "activities": [], "reflection_note": "I want to end my life tonight"})
    form = app.page.post("/api/assessment/phq9", headers=me, json={"answers": [0] * 8 + [1]})
    entry = app.page.post("/api/journal", headers=me, json={"kind": "exercise", "title": "Letter", "text": "I have been cutting myself again"})
    for answer in (note, form, entry):
        assert answer.json()["alert"]["helplines"], answer.text
    assert app.page.post("/api/assessment/phq9", headers=me, json={"answers": [1] * 8 + [0]}).json()["alert"] is None

    staff = therapist_headers(app)
    events = app.therapist.get("/api/dashboard/therapist/crisis-log", headers=staff).json()["events"]
    assert {e["source"] for e in events} == {"daily_note", "phq9", "journal"}


def test_nobody_can_read_or_change_someone_elses_data(app):
    me, other = sign_in(app), sign_in(app)
    mine = say(app, "this is private", me)["session_id"]
    assert app.page.post("/api/chat", json={"message": "hi", "session_id": mine}, headers=other).status_code == 403
    assert "this is private" not in app.page.get("/api/me/export", headers=other).text
    for path in ("/api/dashboard/therapist/triage", "/api/dashboard/therapist/crisis-log"):
        assert app.therapist.get(path).status_code == 401
        assert app.therapist.get(path, headers=me).status_code == 403


def test_export_holds_everything_and_delete_leaves_nothing(app):
    me, today = sign_in(app), datetime.now(timezone.utc).date().isoformat()
    say(app, "a chat message", me)
    app.page.post("/api/mood/daily", headers=me, json={"log_date": today, "mood_score": 6, "sleep_hours": 0, "activities": ["Exercise"], "reflection_note": "a mood note"})
    app.page.post("/api/assessment/gad7", headers=me, json={"answers": [2] * 7})
    app.page.post("/api/journal", headers=me, json={"kind": "pattern", "title": "Sleep", "text": "a journal entry"})
    export = app.page.get("/api/me/export", headers=me).text
    assert all(text in export for text in ("a chat message", "a mood note", "a journal entry", '"total_score":14')), export[:600]

    assert app.page.delete("/api/me", headers=me).json() == {"deleted": True}
    assert app.page.get("/api/session", headers=me).status_code == 401
    assert app.therapist.get("/api/dashboard/therapist/triage", headers=therapist_headers(app)).json()["total"] == 0


def test_the_chat_stays_honest_when_every_service_is_down(app):
    app.offline.update({"crisis", "language", "classifier", "replies"})
    me = sign_in(app)
    replies = [say(app, text, me) for text in ("My heart is full of joy today", "work is fine", "nothing else to say")]
    for reply in replies:
        assert reply["bot_response"] and reply["alert"] is None
        assert reply["analysis"]["confidence"] is None and reply["analysis"]["sentiment_score"] is None
