"""Pytest fixtures for MindCare AI 2.0 backend tests."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import reset_settings_for_tests
from app.main import create_app


@pytest_asyncio.fixture
async def client(tmp_path: Path):
    db_file = tmp_path / "test_v2.db"
    fernet_key = Fernet.generate_key().decode("ascii")
    reset_settings_for_tests(
        data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        jwt_secret_key="test-secret-key-for-mindcare-v2-suite-minimum-length",
        encryption_key=fernet_key,
        openai_api_key="",
        gemini_api_key="",
        local_llm_base_url="",
        clinician_bootstrap_email="clinician@example.test",
        clinician_bootstrap_password="StrongClinicianPass!23",
    )
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
