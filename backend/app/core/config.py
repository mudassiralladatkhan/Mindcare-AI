"""Environment-driven settings for MindCare AI 2.0.

Never hardcodes API keys or secrets. Reads `.env` from the repository root if present.
"""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

REPO_ROOT = Path(__file__).resolve().parents[3]
SHARED_DIR = REPO_ROOT / "services" / "shared"

try:
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env", override=False)
except ImportError:
    pass

_PLACEHOLDER_SECRETS = {
    "",
    "CHANGE_THIS_TO_A_SECURE_RANDOM_SECRET_KEY_FOR_PRODUCTION",
}


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _parse_origins(raw: str) -> List[str]:
    if not raw.strip():
        return [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:5174",
            "http://localhost:5174",
        ]
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class Settings:
    app_name: str = "MindCare AI 2.0"
    app_env: str = field(default_factory=lambda: _env("APP_ENV", "development"))
    data_dir: Path = field(default_factory=lambda: Path(_env("MINDCARE_V2_DATA_DIR") or str(REPO_ROOT / "data")))
    database_url: str = field(default_factory=lambda: _env("MINDCARE_V2_DATABASE_URL"))
    jwt_secret_key: str = field(default_factory=lambda: _env("JWT_SECRET_KEY"))
    access_token_minutes: int = field(default_factory=lambda: int(_env("ACCESS_TOKEN_MINUTES", "60")))
    refresh_token_days: int = field(default_factory=lambda: int(_env("REFRESH_TOKEN_DAYS", "30")))
    encryption_key: str = field(default_factory=lambda: _env("DATA_ENCRYPTION_KEY"))
    cors_origins: List[str] = field(default_factory=lambda: _parse_origins(_env("CORS_ORIGINS")))

    # LLM providers (all optional; app falls back honestly to rule-based responses when unset)
    default_llm_provider: str = field(default_factory=lambda: _env("DEFAULT_LLM_PROVIDER", "auto").lower())
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    openai_model: str = field(default_factory=lambda: _env("OPENAI_MODEL", "gpt-4o-mini"))
    openai_base_url: str = field(default_factory=lambda: _env("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY"))
    gemini_model: str = field(default_factory=lambda: _env("GEMINI_MODEL", "gemini-2.0-flash"))
    local_llm_base_url: str = field(default_factory=lambda: _env("LOCAL_LLM_BASE_URL"))
    local_llm_model: str = field(default_factory=lambda: _env("LOCAL_LLM_MODEL", "llama3.2"))
    llm_timeout_seconds: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT_SECONDS", "15")))
    llm_max_retries: int = field(default_factory=lambda: int(_env("LLM_MAX_RETRIES", "1")))
    llm_rate_limit_per_minute: int = field(default_factory=lambda: int(_env("LLM_RATE_LIMIT_PER_MINUTE", "20")))

    # Optional ML / NLP adapters
    model_path: str = field(default_factory=lambda: _env("MODEL_PATH", str(REPO_ROOT / "models" / "mindcare-model-final")))
    enable_bert_adapter: bool = field(default_factory=lambda: _env("ENABLE_BERT_ADAPTER", "false").lower() == "true")

    # Data retention (days; 0 = disabled)
    audit_retention_days: int = field(default_factory=lambda: int(_env("AUDIT_RETENTION_DAYS", "365")))
    default_country: str = field(default_factory=lambda: _env("DEFAULT_COUNTRY", "IN").upper())

    # Optional admin/clinician bootstrap password (never hardcoded)
    clinician_bootstrap_email: str = field(default_factory=lambda: _env("CLINICIAN_BOOTSTRAP_EMAIL"))
    clinician_bootstrap_password: str = field(default_factory=lambda: _env("CLINICIAN_BOOTSTRAP_PASSWORD"))

    _cached_secret: Optional[str] = field(default=None, init=False, repr=False)

    def resolved_data_dir(self) -> Path:
        folder = self.data_dir.expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def resolved_database_url(self) -> str:
        url = self.database_url.strip()
        if not url:
            return f"sqlite+aiosqlite:///{(self.resolved_data_dir() / 'mindcare_v2.db').as_posix()}"
        for prefix in ("postgresql://", "postgres://"):
            if url.startswith(prefix):
                return "postgresql+asyncpg://" + url[len(prefix):]
        if url.startswith("sqlite://"):
            return "sqlite+aiosqlite://" + url[len("sqlite://"):]
        return url

    def resolved_jwt_secret(self) -> str:
        if self.jwt_secret_key not in _PLACEHOLDER_SECRETS:
            return self.jwt_secret_key
        if self._cached_secret is None:
            secret_file = self.resolved_data_dir() / ".v2_jwt_secret"
            try:
                # "x" fails if another process just created the file first, instead of silently
                # overwriting it — without this, two server processes starting at the same moment
                # could each generate and write their own secret, so tokens signed by one would
                # look invalid to the other.
                with open(secret_file, "x", encoding="ascii") as f:
                    f.write(secrets.token_urlsafe(48))
                try:
                    os.chmod(secret_file, 0o600)
                except OSError:
                    pass
            except FileExistsError:
                pass
            # Whether this process just wrote the file or another one won the race, always read
            # back from disk so every process ends up using the one secret that was actually saved.
            self._cached_secret = secret_file.read_text(encoding="ascii").strip()
        return self._cached_secret

    def configured_llm_providers(self) -> List[str]:
        providers: List[str] = []
        if self.openai_api_key:
            providers.append("openai")
        if self.gemini_api_key:
            providers.append("gemini")
        if self.local_llm_base_url:
            providers.append("local")
        providers.append("rules")
        return providers


_settings: Optional[Settings] = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings_for_tests(**overrides: object) -> Settings:
    global _settings
    _settings = Settings(**overrides)  # type: ignore[arg-type]
    return _settings
