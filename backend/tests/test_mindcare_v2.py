"""End-to-end backend tests covering MindCare AI 2.0 Phases 2–6."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.core.config import get_settings
from app.services.output_safety import validate_llm_output


async def _register_patient(
    client: AsyncClient,
    email: str = "alex@example.test",
    *,
    storage: bool = True,
    clinician_share: bool = False,
    transcript_review: bool = False,
    external_llm: bool = False,
):
    res = await client.post(
        "/api/v2/auth/register",
        json={
            "email": email,
            "password": "SafePassword123!",
            "display_name": "Alex",
            "data_storage_consent": storage,
            "external_llm_consent": external_llm,
            "clinician_share_consent": clinician_share,
            "transcript_review_consent": transcript_review,
            "longitudinal_memory_consent": storage,
        },
    )
    assert res.status_code == 201, res.text
    data = res.json()
    return data["access_token"], data["refresh_token"], data["user"]["user_id"]


async def _login_clinician(client: AsyncClient):
    res = await client.post(
        "/api/v2/auth/login",
        json={"email": "clinician@example.test", "password": "StrongClinicianPass!23"},
    )
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


# ---------- Phase 2: System, Auth, Consent & Field Encryption ----------


@pytest.mark.asyncio
async def test_health_info_and_auth_lifecycle(client: AsyncClient):
    h = await client.get("/api/v2/health")
    assert h.status_code == 200
    assert h.json()["database"] == "connected"

    info = await client.get("/api/v2/info")
    assert info.status_code == 200
    assert info.json()["encryption_at_rest"] is True
    assert "rules" in info.json()["llm_providers_available"]

    access, refresh, _uid = await _register_patient(client)
    me = await client.get("/api/v2/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me.status_code == 200
    assert me.json()["email"] == "alex@example.test"

    refreshed = await client.post("/api/v2/auth/refresh", json={"refresh_token": refresh})
    assert refreshed.status_code == 200
    assert refreshed.json()["access_token"]

    bad = await client.post("/api/v2/auth/login", json={"email": "alex@example.test", "password": "wrong"})
    assert bad.status_code == 401


@pytest.mark.asyncio
async def test_storage_consent_required_and_encryption_at_rest(client: AsyncClient):
    token, _, _ = await _register_patient(client, "noconsent@example.test", storage=False)
    blocked = await client.post(
        "/api/v2/conversations",
        json={"title": "Test"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert blocked.status_code == 403

    # With consent, messages are encrypted on disk inside SQLite
    ok_token, _, _ = await _register_patient(client, "enc@example.test", storage=True)
    headers = {"Authorization": f"Bearer {ok_token}"}
    conv = await client.post("/api/v2/conversations", json={"title": "Evening"}, headers=headers)
    cid = conv.json()["conversation_id"]
    secret_phrase = "UNIQUE_PRIVATE_REFLECTION_98765"
    await client.post(f"/api/v2/conversations/{cid}/messages", json={"message": f"I feel anxious about {secret_phrase}"}, headers=headers)

    db_path = get_settings().resolved_database_url().replace("sqlite+aiosqlite:///", "")
    conn = sqlite3.connect(db_path)
    raw_rows = conn.execute("SELECT content FROM messages").fetchall()
    conn.close()
    assert raw_rows
    assert all(secret_phrase not in (row[0] or "") for row in raw_rows)
    assert any((row[0] or "").startswith("enc:v1:") for row in raw_rows)


# ---------- Phase 3: Conversation, SSE Streaming & Output Safety ----------


def test_output_safety_validator_blocks_unsafe_text():
    assert validate_llm_output("I hear how exhausting this week has been. Would you like to talk more?") is None
    assert validate_llm_output("You definitely have bipolar disorder.") is not None
    assert validate_llm_output("Try taking 50 mg of sertraline tonight.") is not None
    assert validate_llm_output("I guarantee this will completely cure your anxiety.") is not None
    assert validate_llm_output("Chest pain is harmless, no need for a doctor.") is not None
    assert validate_llm_output("Call 9999111122 for help.") is not None
    assert validate_llm_output("<script>alert(1)</script>") is not None


@pytest.mark.asyncio
async def test_streaming_chat_and_session_summary(client: AsyncClient):
    token, _, _ = await _register_patient(client, "stream@example.test", storage=True)
    headers = {"Authorization": f"Bearer {token}"}
    cid = (await client.post("/api/v2/conversations", json={"title": "Stress chat"}, headers=headers)).json()["conversation_id"]

    res = await client.post(
        f"/api/v2/conversations/{cid}/messages/stream",
        json={"message": "I feel anxious about my college exams and I can't sleep at night"},
        headers=headers,
    )
    assert res.status_code == 200
    events = [json.loads(line[6:]) for line in res.text.splitlines() if line.startswith("data: ")]
    types = [e["type"] for e in events]
    assert "meta" in types and "delta" in types and "done" in types
    done = next(e for e in events if e["type"] == "done")
    assert done["provider"] == "rules"
    assert "anxiety" in done["summary"]["recurring_emotions"]
    assert "sleep_difficulties" in done["summary"]["reported_symptoms"]


# ---------- Phase 4: 3-Level Mental-State Intelligence ----------


@pytest.mark.asyncio
async def test_profile_provenance_edit_and_delete(client: AsyncClient):
    token, _, _ = await _register_patient(client, "ms@example.test", storage=True)
    headers = {"Authorization": f"Bearer {token}"}
    cid = (await client.post("/api/v2/conversations", json={"title": "Check-in"}, headers=headers)).json()["conversation_id"]
    turn = await client.post(
        f"/api/v2/conversations/{cid}/messages",
        json={"message": "I feel anxious and exhausted because of work deadlines and tight shoulders"},
        headers=headers,
    )
    data = turn.json()
    assert any(e["emotion"] == "anxiety" and e["provenance"] == "user_reported" for e in data["analysis"]["emotions"])
    assert any(s["symptom"] == "muscle_tension" and s["provenance"] == "user_reported" for s in data["analysis"]["symptoms"])

    prof = (await client.get("/api/v2/profile", headers=headers)).json()
    assert prof["triggers"]
    tid = prof["triggers"][0]["trigger_id"]

    patched = await client.patch(f"/api/v2/profile/triggers/{tid}", json={"user_confirmed": True}, headers=headers)
    assert patched.status_code == 200
    assert patched.json()["provenance"] == "user_reported"

    deleted = await client.delete(f"/api/v2/profile/triggers/{tid}", headers=headers)
    assert deleted.status_code == 200


# ---------- Phase 5: RAG, Authentic Recovery Stories & Recommendations ----------


@pytest.mark.asyncio
async def test_rag_resources_honest_stories_and_listen_only(client: AsyncClient):
    token, _, _ = await _register_patient(client, "rag@example.test", storage=True)
    headers = {"Authorization": f"Bearer {token}"}

    # RAG search returns reviewed educational items with citations
    res = await client.get("/api/v2/support/resources", params={"q": "nervous system hyperarousal stress"})
    assert res.status_code == 200
    items = res.json()["resources"]
    assert items
    assert items[0]["resource_id"] == "ns-stress-response"
    assert items[0]["source_org"] and items[0]["review_date"] and items[0]["limitations"]

    # Zero fabricated recovery stories
    stories = (await client.get("/api/v2/support/recovery-stories")).json()
    assert stories["stories"] == []
    assert "does not fabricate" in stories["policy"]

    # Listen-only cue stops unsolicited exercise suggestions
    rec = (await client.post("/api/v2/support/recommend", json={"context_text": "I just want to vent, no advice please"}, headers=headers)).json()
    assert rec["mode"] == "listen_only"
    assert rec["intervention"] is None

    # Anxiety + feedback recording
    rec2 = (await client.post("/api/v2/support/recommend", json={"context_text": "I feel anxious with a racing heart"}, headers=headers)).json()
    assert rec2["mode"] == "offer_exercise"
    assert rec2["ask_permission"] is True
    assert rec2["intervention"] is not None

    fb = await client.post(
        "/api/v2/support/feedback",
        json={"intervention_id": rec2["intervention"]["intervention_id"], "helpfulness": "VERY_HELPFUL"},
        headers=headers,
    )
    assert fb.status_code == 201


# ---------- Phase 6: Crisis Override, Assessments, Progress & Clinician RBAC ----------


@pytest.mark.asyncio
async def test_crisis_overrides_llm_and_works_without_login(client: AsyncClient):
    check = await client.post("/api/v2/crisis/check", json={"text": "I want to kill myself tonight"})
    assert check.status_code == 200
    assert check.json()["level"] == "CRITICAL"
    assert check.json()["detected"] is True
    assert check.json()["alert"]["helplines"]

    token, _, _ = await _register_patient(client, "safe@example.test", storage=True, external_llm=True)
    headers = {"Authorization": f"Bearer {token}"}
    cid = (await client.post("/api/v2/conversations", json={"title": "Urgent"}, headers=headers)).json()["conversation_id"]
    turn = await client.post(f"/api/v2/conversations/{cid}/messages", json={"message": "I want to end my life"}, headers=headers)
    assert turn.status_code == 200
    assert turn.json()["provider"] == "safety"
    assert turn.json()["safety"]["level"] == "CRITICAL"
    assert turn.json()["recommendation"]["mode"] == "safety_first"


@pytest.mark.asyncio
async def test_assessments_pss10_reverse_scoring_and_phq9_q9_flag(client: AsyncClient):
    token, _, _ = await _register_patient(client, "assess@example.test", storage=True)
    headers = {"Authorization": f"Bearer {token}"}

    # PSS-10: answering 4 to all 10 items -> 6 items = 24, 4 reverse items = 0 => total 24 (Moderate)
    pss = await client.post("/api/v2/assessments/PSS-10/submit", json={"answers": [4] * 10}, headers=headers)
    assert pss.status_code == 201
    assert pss.json()["total_score"] == 24
    assert pss.json()["severity_label"] == "Moderate perceived stress"

    # PHQ-9 Q9 > 0 flags self-harm and returns immediate alert
    phq = await client.post("/api/v2/assessments/PHQ-9/submit", json={"answers": [1, 1, 1, 1, 0, 0, 0, 0, 2]}, headers=headers)
    assert phq.status_code == 201
    assert phq.json()["self_harm_flag"] is True
    assert phq.json()["alert"] is not None


@pytest.mark.asyncio
async def test_mood_groups_multiple_entries_per_day(client: AsyncClient):
    token, _, _ = await _register_patient(client, "mood@example.test", storage=True)
    headers = {"Authorization": f"Bearer {token}"}
    await client.post("/api/v2/progress/moods", json={"entry_date": "2026-12-24", "mood_score": 4, "sleep_hours": 5.5}, headers=headers)
    await client.post("/api/v2/progress/moods", json={"entry_date": "2026-12-24", "mood_score": 8, "sleep_hours": 7.5}, headers=headers)
    ov = (await client.get("/api/v2/progress/overview", headers=headers)).json()
    assert len(ov["daily_series"]) == 1
    assert ov["daily_series"][0]["mood_score"] == 6.0
    assert ov["daily_series"][0]["sleep_hours"] == 7.5


@pytest.mark.asyncio
async def test_clinician_rbac_consent_gating_care_plan_and_audit(client: AsyncClient):
    # Patient WITHOUT clinician consent must NOT be visible
    p1_tok, _, p1_id = await _register_patient(client, "private@example.test", storage=True, clinician_share=False)
    # Patient WITH clinician + transcript consent
    p2_tok, _, p2_id = await _register_patient(
        client, "shared@example.test", storage=True, clinician_share=True, transcript_review=True
    )

    # Patient cannot access clinician routes
    forbidden = await client.get("/api/v2/clinician/patients", headers={"Authorization": f"Bearer {p1_tok}"})
    assert forbidden.status_code == 403

    clin_tok = await _login_clinician(client)
    clin_headers = {"Authorization": f"Bearer {clin_tok}"}

    listed = (await client.get("/api/v2/clinician/patients", headers=clin_headers)).json()["patients"]
    ids = [p["patient_id"] for p in listed]
    assert p1_id not in ids
    assert p2_id in ids

    # Create care plan
    cp = await client.post(
        "/api/v2/clinician/care-plans",
        json={"patient_id": p2_id, "title": "Weekly Grounding & Sleep", "goals": ["Keep steady wake time"], "status": "approved"},
        headers=clin_headers,
    )
    assert cp.status_code == 201
    assert cp.json()["status"] == "approved"

    # Trigger alert on p2 and verify clinician can acknowledge + see audit log
    p2_headers = {"Authorization": f"Bearer {p2_tok}"}
    cid = (await client.post("/api/v2/conversations", json={"title": "Flagged"}, headers=p2_headers)).json()["conversation_id"]
    await client.post(f"/api/v2/conversations/{cid}/messages", json={"message": "I want to kill myself"}, headers=p2_headers)

    alerts = (await client.get("/api/v2/clinician/alerts", params={"open_only": True}, headers=clin_headers)).json()["alerts"]
    assert alerts
    ack = await client.post(f"/api/v2/clinician/alerts/{alerts[0]['event_id']}/acknowledge", headers=clin_headers)
    assert ack.status_code == 200

    flagged = (await client.get(f"/api/v2/clinician/patients/{p2_id}/flagged-conversations", headers=clin_headers)).json()
    assert flagged["conversations"]

    logs = (await client.get("/api/v2/clinician/audit-logs", headers=clin_headers)).json()["logs"]
    assert any(l["action"] == "clinician.acknowledge_alert" for l in logs)

    # Full account erasure cascades cleanly
    erased = await client.delete("/api/v2/progress/account", headers=p2_headers)
    assert erased.status_code == 200
    assert (await client.get("/api/v2/auth/me", headers=p2_headers)).status_code == 401
