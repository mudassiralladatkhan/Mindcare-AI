import os

import pytest

import auth  # imported first: it loads a developer's .env file, which the fixture below then clears

SETTINGS = ("DATABASE_URL", "JWT_SECRET_KEY", "THERAPIST_PASSWORD", "OPENAI_API_KEY", "OPENAI_MODEL", "MODEL_PATH", "CRISIS_MODEL_PATH",
            "CRISIS_SERVICE_URL", "NLP_SERVICE_URL", "CLASSIFIER_SERVICE_URL", "PROTOCOL_SERVICE_URL", "DASHBOARD_SERVICE_URL",
            "CORS_ORIGINS", "PATIENT_TOKEN_DAYS", "ACCESS_TOKEN_EXPIRE_MINUTES", "LOG_LEVEL", "HOST", "PORT")


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: loads the real AI model (skipped when its files are missing)")


@pytest.fixture(autouse=True)
def private_environment(monkeypatch, tmp_path):
    """Every test gets its own empty data folder and none of the developer's own settings."""
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MINDCARE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(auth, "_secret_cache", None)
    assert "DATABASE_URL" not in os.environ
