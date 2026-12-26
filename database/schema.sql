-- MindCare AI database for PostgreSQL.
-- Generated from services/shared/database.py. Do not edit by hand; run:
--   python services/shared/database.py > database/schema.sql
-- The gateway creates these tables on its own at start-up, so running this file is optional.

CREATE TABLE IF NOT EXISTS patients (
    patient_id UUID NOT NULL,
    consent_given BOOLEAN NOT NULL,
    consent_changed_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    last_active TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (patient_id)
);


CREATE TABLE IF NOT EXISTS daily_mood_logs (
    log_id UUID NOT NULL,
    patient_id UUID NOT NULL,
    log_date DATE NOT NULL,
    mood_score INTEGER NOT NULL,
    sleep_hours FLOAT,
    sleep_quality VARCHAR(30),
    stress_level INTEGER,
    activities JSON NOT NULL,
    reflection_note TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (log_id),
    FOREIGN KEY(patient_id) REFERENCES patients (patient_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_daily_mood_logs_patient_id ON daily_mood_logs (patient_id);

CREATE TABLE IF NOT EXISTS gad7_responses (
    response_id UUID NOT NULL,
    patient_id UUID NOT NULL,
    answers JSON NOT NULL,
    total_score INTEGER NOT NULL,
    severity_label VARCHAR(30) NOT NULL,
    taken_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (response_id),
    FOREIGN KEY(patient_id) REFERENCES patients (patient_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_gad7_responses_patient_id ON gad7_responses (patient_id);

CREATE TABLE IF NOT EXISTS journal_entries (
    entry_id UUID NOT NULL,
    patient_id UUID NOT NULL,
    kind VARCHAR(20) NOT NULL,
    title VARCHAR(160) NOT NULL,
    text TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (entry_id),
    FOREIGN KEY(patient_id) REFERENCES patients (patient_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_journal_entries_patient_id ON journal_entries (patient_id);

CREATE TABLE IF NOT EXISTS phq9_responses (
    response_id UUID NOT NULL,
    patient_id UUID NOT NULL,
    answers JSON NOT NULL,
    total_score INTEGER NOT NULL,
    severity_label VARCHAR(30) NOT NULL,
    taken_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (response_id),
    FOREIGN KEY(patient_id) REFERENCES patients (patient_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_phq9_responses_patient_id ON phq9_responses (patient_id);

CREATE TABLE IF NOT EXISTS sessions (
    session_id UUID NOT NULL,
    patient_id UUID NOT NULL,
    started_at TIMESTAMP WITH TIME ZONE NOT NULL,
    ended_at TIMESTAMP WITH TIME ZONE,
    condition VARCHAR(60),
    severity VARCHAR(20),
    polyvagal_state VARCHAR(30),
    avg_sentiment FLOAT,
    sentiment_count INTEGER NOT NULL,
    message_count INTEGER NOT NULL,
    crisis_flag BOOLEAN NOT NULL,
    PRIMARY KEY (session_id),
    FOREIGN KEY(patient_id) REFERENCES patients (patient_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_sessions_patient_id ON sessions (patient_id);

CREATE TABLE IF NOT EXISTS wellness_feedback (
    feedback_id UUID NOT NULL,
    patient_id UUID NOT NULL,
    exercise_id VARCHAR(60) NOT NULL,
    exercise_title VARCHAR(160) NOT NULL,
    category VARCHAR(30) NOT NULL,
    helpfulness VARCHAR(30) NOT NULL,
    feedback_notes TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (feedback_id),
    FOREIGN KEY(patient_id) REFERENCES patients (patient_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_wellness_feedback_patient_id ON wellness_feedback (patient_id);

CREATE TABLE IF NOT EXISTS crisis_events (
    event_id UUID NOT NULL,
    patient_id UUID NOT NULL,
    session_id UUID,
    source VARCHAR(20) NOT NULL,
    category VARCHAR(20) NOT NULL,
    level VARCHAR(10) NOT NULL,
    trigger_type VARCHAR(30) NOT NULL,
    trigger_text TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    acknowledged_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (event_id),
    FOREIGN KEY(patient_id) REFERENCES patients (patient_id) ON DELETE CASCADE,
    FOREIGN KEY(session_id) REFERENCES sessions (session_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_crisis_events_created_at ON crisis_events (created_at);
CREATE INDEX IF NOT EXISTS ix_crisis_events_patient_id ON crisis_events (patient_id);
CREATE INDEX IF NOT EXISTS ix_crisis_events_session_id ON crisis_events (session_id);

CREATE TABLE IF NOT EXISTS messages (
    message_id UUID NOT NULL,
    session_id UUID NOT NULL,
    position INTEGER NOT NULL,
    sender VARCHAR(10) NOT NULL,
    content TEXT NOT NULL,
    intent VARCHAR(40),
    sentiment_score FLOAT,
    condition_pred VARCHAR(60),
    framework_used VARCHAR(160),
    details JSON,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (message_id),
    CONSTRAINT ck_messages_sender CHECK (sender IN ('patient', 'bot')),
    FOREIGN KEY(session_id) REFERENCES sessions (session_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_messages_session_id ON messages (session_id);
