"""All 22 relational entities for MindCare AI 2.0.

Cross-database compatible (SQLite + PostgreSQL). Uses EncryptedText on sensitive free-text fields so
enabling DATA_ENCRYPTION_KEY protects private reflections, messages, and clinician notes at rest.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.encryption import EncryptedText


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UtcDateTime(TypeDecorator):
    """Stores UTC and always returns timezone-aware UTC datetimes on SQLite & PostgreSQL."""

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
    type_annotation_map = {
        uuid.UUID: Uuid,
        datetime: UtcDateTime,
        List[str]: JSON,
        List[int]: JSON,
        Dict[str, Any]: JSON,
    }


def _user_fk(nullable: bool = False) -> Mapped[Any]:
    return mapped_column(ForeignKey("users.user_id", ondelete="CASCADE"), index=True, nullable=nullable)


# 1. Users (supports anonymous/guest, registered patient, clinician, admin)
class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('patient', 'clinician', 'admin')", name="ck_users_role"),)

    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[Optional[str]] = mapped_column(String(255), unique=True, index=True, nullable=True)
    password_hash: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str] = mapped_column(String(120), default="Member")
    role: Mapped[str] = mapped_column(String(20), default="patient", index=True)
    is_anonymous: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    preferred_language: Mapped[str] = mapped_column(String(16), default="en")
    country_code: Mapped[str] = mapped_column(String(8), default="IN")
    # Bumped on logout (and can be bumped on password change) so tokens issued before that
    # moment stop being accepted immediately, instead of staying valid until they expire.
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_active: Mapped[datetime] = mapped_column(default=utcnow)


# 2. Consent Records
class ConsentRecord(Base):
    __tablename__ = "consent_records"

    consent_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    data_storage_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    external_llm_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    clinician_share_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    transcript_review_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    longitudinal_memory_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    policy_version: Mapped[str] = mapped_column(String(32), default="2.0")
    recorded_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# 3. Conversations
class Conversation(Base):
    __tablename__ = "conversations"

    conversation_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    title: Mapped[str] = mapped_column(String(160), default="New conversation")
    status: Mapped[str] = mapped_column(String(20), default="active")  # active, archived
    crisis_flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    message_count: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)


# 4. Messages
class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (CheckConstraint("sender IN ('user', 'assistant', 'system')", name="ck_messages_sender_v2"),)

    message_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    sender: Mapped[str] = mapped_column(String(12))
    content: Mapped[str] = mapped_column(EncryptedText())
    provider: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)  # openai, gemini, local, rules, safety
    model_name: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# 5. Conversation Summaries (Level 2 session-level understanding)
class ConversationSummary(Base):
    __tablename__ = "conversation_summaries"

    summary_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = _user_fk()
    summary_text: Mapped[str] = mapped_column(EncryptedText())
    main_concerns: Mapped[List[str]] = mapped_column(JSON, default=list)
    recurring_emotions: Mapped[List[str]] = mapped_column(JSON, default=list)
    important_triggers: Mapped[List[str]] = mapped_column(JSON, default=list)
    reported_symptoms: Mapped[List[str]] = mapped_column(JSON, default=list)
    session_changes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    coping_strategies: Mapped[List[str]] = mapped_column(JSON, default=list)
    helpful_support: Mapped[List[str]] = mapped_column(JSON, default=list)
    unhelpful_support: Mapped[List[str]] = mapped_column(JSON, default=list)
    open_questions: Mapped[List[str]] = mapped_column(JSON, default=list)
    provenance: Mapped[str] = mapped_column(String(24), default="ai_inferred")
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# 6. Mental State Snapshots (Level 1 message-level & rolling profile)
class MentalStateSnapshot(Base):
    __tablename__ = "mental_state_snapshots"

    snapshot_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    conversation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"), index=True, nullable=True
    )
    message_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("messages.message_id", ondelete="SET NULL"), nullable=True
    )
    cognitive_patterns: Mapped[List[str]] = mapped_column(JSON, default=list)
    support_needs: Mapped[List[str]] = mapped_column(JSON, default=list)
    distress_estimate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    distress_source: Mapped[str] = mapped_column(String(24), default="uncertain")  # user_reported, ai_inferred, uncertain
    safety_level: Mapped[str] = mapped_column(String(20), default="SAFE")
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    uncertainty_notes: Mapped[List[str]] = mapped_column(JSON, default=list)
    evidence_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    user_corrected: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# 7. Reported Symptoms
class ReportedSymptom(Base):
    __tablename__ = "reported_symptoms"

    symptom_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    conversation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("conversations.conversation_id", ondelete="SET NULL"), nullable=True
    )
    symptom_name: Mapped[str] = mapped_column(String(80), index=True)
    category: Mapped[str] = mapped_column(String(40), default="physical")  # physical, sleep, energy, cognitive
    intensity: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 1-10 when user-reported
    provenance: Mapped[str] = mapped_column(String(24), default="user_reported")
    evidence_excerpt: Mapped[Optional[str]] = mapped_column(EncryptedText(), nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(EncryptedText(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# 8. Emotional Observations
class EmotionalObservation(Base):
    __tablename__ = "emotional_observations"

    observation_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    conversation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("conversations.conversation_id", ondelete="SET NULL"), nullable=True
    )
    emotion: Mapped[str] = mapped_column(String(60), index=True)
    valence_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # -1..1 from VADER when available
    provenance: Mapped[str] = mapped_column(String(24), default="ai_inferred")
    evidence_excerpt: Mapped[Optional[str]] = mapped_column(EncryptedText(), nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# 9. Triggers
class Trigger(Base):
    __tablename__ = "triggers"

    trigger_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    conversation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("conversations.conversation_id", ondelete="SET NULL"), nullable=True
    )
    label: Mapped[str] = mapped_column(String(80), index=True)
    category: Mapped[str] = mapped_column(String(40), default="general")
    provenance: Mapped[str] = mapped_column(String(24), default="ai_inferred")
    evidence_excerpt: Mapped[Optional[str]] = mapped_column(EncryptedText(), nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    user_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# 10. Assessments (Catalog metadata)
class Assessment(Base):
    __tablename__ = "assessments"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)  # PHQ-9, GAD-7, PSS-10, SLEEP-WB
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    item_count: Mapped[int] = mapped_column(Integer)
    max_score: Mapped[int] = mapped_column(Integer)
    license_note: Mapped[str] = mapped_column(Text)
    interpretation_note: Mapped[str] = mapped_column(Text)


# 11. Assessment Results
class AssessmentResult(Base):
    __tablename__ = "assessment_results"

    result_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    assessment_code: Mapped[str] = mapped_column(ForeignKey("assessments.code"), index=True)
    answers_json: Mapped[List[int]] = mapped_column(JSON)
    total_score: Mapped[int] = mapped_column(Integer)
    severity_label: Mapped[str] = mapped_column(String(40))
    self_harm_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    taken_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# 12. Interventions
class Intervention(Base):
    __tablename__ = "interventions"

    intervention_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(40), index=True)  # BREATHING, GROUNDING, CBT, MOVEMENT, EDUCATION
    duration_mins: Mapped[int] = mapped_column(Integer, default=5)
    target_needs: Mapped[List[str]] = mapped_column(JSON, default=list)
    description: Mapped[str] = mapped_column(Text)
    steps_json: Mapped[List[str]] = mapped_column(JSON, default=list)
    rationale: Mapped[str] = mapped_column(Text)
    caution: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    evidence_status: Mapped[str] = mapped_column(String(60), default="evidence_informed")
    breathing_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)


# 13. Intervention Sessions
class InterventionSession(Base):
    __tablename__ = "intervention_sessions"

    session_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    intervention_id: Mapped[str] = mapped_column(ForeignKey("interventions.intervention_id"), index=True)
    conversation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("conversations.conversation_id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(24), default="started")  # offered, accepted, rejected, completed, stopped
    distress_before: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    distress_after: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(EncryptedText(), nullable=True)
    started_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)


# 14. Support Resources (curated educational content, reviewed links, consent-gated recovery stories)
class SupportResource(Base):
    __tablename__ = "support_resources"

    resource_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    resource_type: Mapped[str] = mapped_column(String(40), index=True)  # article, guide, video, audio, website, recovery_story
    topic: Mapped[str] = mapped_column(String(60), index=True)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text)
    body_text: Mapped[str] = mapped_column(Text)
    url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    source_org: Mapped[str] = mapped_column(String(160))
    review_date: Mapped[str] = mapped_column(String(32))
    evidence_status: Mapped[str] = mapped_column(String(60))
    limitations: Mapped[str] = mapped_column(Text)
    tags: Mapped[List[str]] = mapped_column(JSON, default=list)
    review_status: Mapped[str] = mapped_column(String(32), default="approved")  # approved, pending_review
    is_authentic_verified: Mapped[bool] = mapped_column(Boolean, default=True)


# 15. Resource Feedback
class ResourceFeedback(Base):
    __tablename__ = "resource_feedback"

    feedback_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    resource_id: Mapped[Optional[str]] = mapped_column(ForeignKey("support_resources.resource_id"), nullable=True)
    intervention_id: Mapped[Optional[str]] = mapped_column(ForeignKey("interventions.intervention_id"), nullable=True)
    helpfulness: Mapped[str] = mapped_column(String(24))  # VERY_HELPFUL, SOMEWHAT_HELPFUL, NEUTRAL, NOT_HELPFUL, NOT_NOW
    notes: Mapped[Optional[str]] = mapped_column(EncryptedText(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# 16. Mood Entries
class MoodEntry(Base):
    __tablename__ = "mood_entries"

    entry_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    entry_date: Mapped[date] = mapped_column(Date, index=True)
    mood_score: Mapped[int] = mapped_column(Integer)  # 1-10
    distress_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 1-10
    energy_level: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    sleep_hours: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sleep_quality: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    stress_level: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 1-5
    functioning_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 1-5
    activities: Mapped[List[str]] = mapped_column(JSON, default=list)
    reflection_note: Mapped[Optional[str]] = mapped_column(EncryptedText(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# 17. Progress Records
class ProgressRecord(Base):
    __tablename__ = "progress_records"

    record_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = _user_fk()
    period_date: Mapped[date] = mapped_column(Date, index=True)
    metric_name: Mapped[str] = mapped_column(String(60), index=True)
    metric_value: Mapped[float] = mapped_column(Float)
    provenance: Mapped[str] = mapped_column(String(24), default="user_reported")
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# 18. Crisis Events
class CrisisEvent(Base):
    __tablename__ = "crisis_events"

    event_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[Optional[uuid.UUID]] = _user_fk(nullable=True)
    conversation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("conversations.conversation_id", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(24))  # chat, mood, journal, assessment, safety_check
    category: Mapped[str] = mapped_column(String(24))  # SELF, OVERDOSE, THIRD_PARTY, MEDICAL
    level: Mapped[str] = mapped_column(String(16))  # CRITICAL, HIGH, CHECK_IN
    trigger_type: Mapped[str] = mapped_column(String(40))
    trigger_text: Mapped[str] = mapped_column(EncryptedText())
    resolution_notes: Mapped[Optional[str]] = mapped_column(EncryptedText(), nullable=True)
    acknowledged_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# 19. Clinician Profiles
class ClinicianProfile(Base):
    __tablename__ = "clinician_profiles"

    profile_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.user_id", ondelete="CASCADE"), unique=True, index=True
    )
    license_number: Mapped[str] = mapped_column(String(80), default="")
    specialization: Mapped[str] = mapped_column(String(160), default="General Mental Health")
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# 20. Clinician Assignments
class ClinicianAssignment(Base):
    __tablename__ = "clinician_assignments"
    __table_args__ = (UniqueConstraint("clinician_id", "patient_id", name="uq_clinician_patient"),)

    assignment_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    clinician_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.user_id", ondelete="CASCADE"), index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.user_id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(24), default="active")
    assigned_at: Mapped[datetime] = mapped_column(default=utcnow)


# 21. Care Plans (clinician notes, follow-up records, approvals)
class CarePlan(Base):
    __tablename__ = "care_plans"

    plan_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.user_id", ondelete="CASCADE"), index=True)
    clinician_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(160))
    goals_json: Mapped[List[str]] = mapped_column(JSON, default=list)
    clinician_notes: Mapped[Optional[str]] = mapped_column(EncryptedText(), nullable=True)
    follow_up_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="draft")  # draft, approved, archived
    approved_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


# 22. Audit Logs
class AuditLog(Base):
    __tablename__ = "audit_logs"

    log_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.user_id", ondelete="SET NULL"), index=True, nullable=True
    )
    actor_role: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    target_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    target_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
