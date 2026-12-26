# MindCare AI 2.0 — Guide, Architecture & Known Limitations

> **Clinical Disclaimer:** MindCare AI 2.0 is an experimental, supportive reflection platform — NOT a medical device,
> diagnostic tool, therapist, or emergency service. In immediate danger in India, call **112** or **Tele-MANAS on 14416** (free, 24/7).

## Quick Start (Local)

```powershell
# 1. Install backend dependencies (once)
python -m pip install -r backend/requirements.txt

# 2. Install frontend dependencies (once)
npm --prefix web install

# 3. Start both API (:8010) and React Web App (:5174)
python run_v2.py
```

Open **http://127.0.0.1:5174**.

## Running Tests

```powershell
# Backend tests (all 2.0 phases)
python -m pytest backend/tests -o asyncio_mode=auto -v

# Existing v1 frontend tests (still preserved)
npm --prefix frontend test
```

## Architecture Summary

- **`backend/` (FastAPI Modular Monolith, port `8010`)**
  - **22 SQLAlchemy Entities + Alembic (`backend/alembic/`)**: users, consent_records, conversations, messages, conversation_summaries, mental_state_snapshots, reported_symptoms, emotional_observations, triggers, assessments, assessment_results, interventions, intervention_sessions, support_resources, resource_feedback, mood_entries, progress_records, crisis_events, clinician_profiles, clinician_assignments, care_plans, audit_logs.
  - **Optional Fernet Field Encryption**: set `DATA_ENCRYPTION_KEY` in `.env` to encrypt sensitive text columns at rest.
  - **Multi-Provider LLM Abstraction (`app/services/llm_providers.py`)**: OpenAI, Gemini, local OpenAI-compatible servers (e.g. Ollama), and an honest offline `rules` fallback — with SSE streaming, retries, timeouts, per-user rate limiting, token tracking, consent gating, and post-generation safety validation (`output_safety.py`).
  - **3-Level Mental-State Intelligence (`app/services/mental_state_service.py`)**: Level 1 message analysis with `user_reported` / `ai_inferred` / `uncertain` provenance & evidence excerpts; Level 2 rolling session summaries; Level 3 user-editable longitudinal profile.
  - **Independent Crisis Layer (`app/services/crisis_service.py`)**: Directly reuses `services/shared/crisis_rules.py`, `crisis_words.py`, `helplines.json`, and `sensitive_topics.py`. LLMs can never override safety decisions.
  - **Reviewed RAG & Resources (`app/services/rag_service.py`)**: Curated education on nervous-system basics (non-prescriptive), CBT, sleep, gentle movement, optional external video search, and an authentic-only recovery stories library (zero fabricated testimonials).
  - **Assessments (`app/services/assessment_service.py`)**: PHQ-9, GAD-7, PSS-10 (with reverse scoring on items 4, 5, 7, 8), and Sleep & Wellbeing check-in.
  - **Clinician Portal API (`app/api/clinician.py`)**: RBAC (`clinician`/`admin`), assignment scoping, consent-gated transcript review, care-plan creation/approval, alert acknowledgement, and audit logs.
- **`web/` (React + Vite, port `5174`)**
  - Warm Ivory & Sage Sanctuary design covering all 17 screens, SSE streaming chat, offline crisis safety check (`web/src/safety/`), interactive breathing orb, grounding checklist, CBT thought record, assessments, progress charts, RAG library, recovery stories, privacy settings, and clinician portal.

## Honest Limitations & Roadmap

1. **No clinical validation yet:** Automated mental-state extraction and the optional BERT classifier have not been evaluated on prospective clinical datasets. Outputs are tentative self-reflection cues, never diagnoses.
2. **External LLMs require keys & consent:** Without `OPENAI_API_KEY`, `GEMINI_API_KEY`, or `LOCAL_LLM_BASE_URL` (and user `external_llm_consent`), chat honestly runs on `rule-based-v2`.
3. **Recovery stories start empty:** By design, no fictional testimonials are included; populate `backend/app/data/recovery_stories.json` only with consent-verified, reviewed real stories.
4. **Vector search:** Currently uses deterministic BM25/TF-IDF retrieval over SQLAlchemy; `pgvector` or ChromaDB can be plugged into `rag_service.py` as the knowledge base grows.
5. **Notifications:** Currently in-app only; no external SMS/email gateway is wired.
6. **Docker Compose (`docker-compose.v2.yml`):** Provided for PostgreSQL deployment; verify container builds on your target host before production use.
