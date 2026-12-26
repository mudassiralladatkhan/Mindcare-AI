"""Reviewed Knowledge Base & Local Hybrid RAG Retriever.

Seeds curated educational resources, structured interventions (from `services/shared/wellness_library.json`),
and the authentic-only recovery story library (zero fabricated testimonials).

Uses deterministic TF-IDF / token-overlap + tag boosting so it works reliably offline without external
vector databases, while exposing a clean retrieval interface ready for pgvector/ChromaDB later.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SHARED_DIR
from app.models.entities import Intervention, SupportResource

DATA_DIR = Path(__file__).resolve().parents[1] / "data"

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "have", "has", "had",
    "you", "your", "our", "but", "not", "can", "will", "about", "into", "when", "what", "how", "why",
    "all", "any", "very", "just", "been", "feel", "feeling", "also", "some", "more", "than", "then",
}


def _tokens(text: str) -> List[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [w for w in words if len(w) >= 3 and w not in _STOPWORDS]


async def seed_resources_and_interventions(db: AsyncSession) -> None:
    # 1. Seed curated knowledge base resources
    kb = json.loads((DATA_DIR / "knowledge_base.json").read_text(encoding="utf-8"))
    for item in kb.get("resources", []):
        existing = await db.get(SupportResource, item["resource_id"])
        if existing is None:
            db.add(SupportResource(**item, review_status="approved", is_authentic_verified=True))

    # 2. Seed authentic recovery stories (strictly empty unless verified consent-based entries are provided)
    stories_data = json.loads((DATA_DIR / "recovery_stories.json").read_text(encoding="utf-8"))
    for st in stories_data.get("stories", []):
        if not st.get("consent_verified"):
            continue  # never import unverified testimonials
        rid = st["story_id"]
        if await db.get(SupportResource, rid) is None:
            db.add(
                SupportResource(
                    resource_id=rid,
                    resource_type="recovery_story",
                    topic="recovery",
                    title=st["title"],
                    summary=st["summary"],
                    body_text=st["body_text"],
                    source_org=st["source_org"],
                    review_date=st["review_date"],
                    evidence_status="lived_experience_consent_verified",
                    limitations=st["limitations"],
                    tags=st.get("tags", ["recovery"]),
                    review_status="approved",
                    is_authentic_verified=True,
                )
            )

    # 3. Seed interventions from shared wellness library + gentle CBT / movement items
    wl = json.loads((SHARED_DIR / "wellness_library.json").read_text(encoding="utf-8"))
    cat_map = {"BREATHWORK": "BREATHING", "SOMATIC": "GROUNDING", "JOURNALING": "CBT"}
    for ex in wl.get("exercises", []):
        iid = ex["id"]
        if await db.get(Intervention, iid) is not None:
            continue
        db.add(
            Intervention(
                intervention_id=iid,
                title=ex["title"],
                category=cat_map.get(ex.get("category", ""), "GROUNDING"),
                duration_mins=int(ex.get("duration_mins") or 5),
                target_needs=[ex["target_need"].lower()] if ex.get("target_need") else [],
                description=ex.get("description", ""),
                steps_json=ex.get("steps", []),
                rationale=ex.get("rationale", ""),
                caution=ex.get("caution"),
                evidence_status="evidence_informed",
                breathing_json=ex.get("breathing"),
            )
        )

    extra_interventions = [
        {
            "intervention_id": "cbt_thought_record",
            "title": "Balanced Thought Record",
            "category": "CBT",
            "duration_mins": 6,
            "target_needs": ["cbt_activities", "work_stress", "racing_thoughts_sleep"],
            "description": "Examine a painful thought alongside supporting and contradicting evidence, then write a fairer alternative.",
            "steps_json": [
                "Write the situation in one neutral sentence.",
                "Write the automatic thought that stood out most.",
                "List facts that support that thought.",
                "List facts that don't fit or offer another angle.",
                "Write a balanced thought you would offer a friend.",
            ],
            "rationale": "Writing both sides slows down catastrophic loops and builds perspective without forced positivity.",
            "caution": None,
            "evidence_status": "evidence_informed",
        },
        {
            "intervention_id": "cbt_behavioral_activation",
            "title": "One Small Achievable Step",
            "category": "CBT",
            "duration_mins": 3,
            "target_needs": ["low_energy", "cbt_activities", "depression"],
            "description": "Pick one gentle task under 2 minutes to interrupt exhaustion and withdrawal without pressure.",
            "steps_json": [
                "Choose one tiny action: drink water, open a window, step outside for two minutes, or send a short hello.",
                "Do only that step — no need to feel motivated first.",
                "Acknowledge completing it, however small it felt.",
                "Stop there, or choose one more small step if you want.",
            ],
            "rationale": "Small actions can gently restore a sense of momentum when energy is depleted.",
            "caution": None,
            "evidence_status": "evidence_informed",
        },
        {
            "intervention_id": "movement_gentle_walk",
            "title": "Unhurried 10-Minute Walk & Shoulder Release",
            "category": "MOVEMENT",
            "duration_mins": 10,
            "target_needs": ["physical_activity", "work_stress", "low_energy", "quick_reset"],
            "description": "Light, comfortable everyday movement to release physical tightness and shift focus outward.",
            "steps_json": [
                "Stand comfortably and roll both shoulders back slowly three times.",
                "Walk at an easy, conversational pace indoors or outdoors for 5–10 minutes.",
                "Notice the rhythm of your footsteps and three things around you.",
                "Finish with a drink of water and a slow exhale.",
            ],
            "rationale": "Accessible gentle movement supports stress release and breaks prolonged sitting or rumination.",
            "caution": "General wellness idea, not a medical prescription. Stop if dizzy, unwell, or in pain.",
            "evidence_status": "general_wellbeing",
        },
    ]
    for item in extra_interventions:
        if await db.get(Intervention, item["intervention_id"]) is None:
            db.add(Intervention(**item))

    await db.commit()


async def retrieve_resources(
    db: AsyncSession,
    query: str,
    *,
    tags: Optional[List[str]] = None,
    resource_type: Optional[str] = None,
    limit: int = 3,
) -> List[Dict[str, Any]]:
    """BM25/TF-IDF-inspired retrieval over approved reviewed resources with citations."""
    stmt = select(SupportResource).where(SupportResource.review_status == "approved")
    if resource_type:
        stmt = stmt.where(SupportResource.resource_type == resource_type)
    docs = (await db.scalars(stmt)).all()
    if not docs:
        return []

    q_tokens = _tokens(query)
    tag_set = {t.lower() for t in (tags or [])}
    doc_tokens = [
        _tokens(f"{d.title} {d.summary} {d.body_text} {' '.join(d.tags or [])}") for d in docs
    ]
    df: Counter[str] = Counter()
    for toks in doc_tokens:
        for tok in set(toks):
            df[tok] += 1
    n_docs = len(docs)

    scored: List[tuple[float, SupportResource]] = []
    for doc, toks in zip(docs, doc_tokens):
        tf = Counter(toks)
        score = 0.0
        for qt in q_tokens:
            if tf[qt]:
                idf = math.log((n_docs + 1) / (df[qt] + 0.5)) + 1.0
                score += (1 + math.log(tf[qt])) * idf
        doc_tags = {t.lower() for t in (doc.tags or [])}
        overlap = len(tag_set & doc_tags)
        score += overlap * 2.2
        if score > 0 or (not q_tokens and not tag_set):
            scored.append((score, doc))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [
        {
            "resource_id": d.resource_id,
            "resource_type": d.resource_type,
            "topic": d.topic,
            "title": d.title,
            "summary": d.summary,
            "body_text": d.body_text,
            "url": d.url,
            "source_org": d.source_org,
            "review_date": d.review_date,
            "evidence_status": d.evidence_status,
            "limitations": d.limitations,
            "tags": d.tags,
            "relevance_score": round(score, 2),
        }
        for score, d in scored[:limit]
    ]
