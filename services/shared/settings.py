"""Settings and start-up helpers shared by every MindCare service.

Values come from the environment, or from a .env file in the project folder (copy .env.example to .env).
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import List

PROJECT_ROOT = Path(__file__).resolve().parents[2]

try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / ".env", override=False)
except ImportError:  # python-dotenv is optional: plain environment variables still work
    pass


def data_dir() -> Path:
    """Folder for the database and the login key. It is ignored by Git and must never be published."""
    folder = Path(os.getenv("MINDCARE_DATA_DIR") or PROJECT_ROOT / "data").expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def database_url() -> str:
    """The configured database, or a local SQLite file when DATABASE_URL is not set."""
    url = (os.getenv("DATABASE_URL") or "").strip()
    if not url:
        return f"sqlite+aiosqlite:///{(data_dir() / 'mindcare.db').as_posix()}"
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix):]
    if url.startswith("sqlite://"):
        return "sqlite+aiosqlite://" + url[len("sqlite://"):]
    return url


def service_url(name: str, port: int) -> str:
    """Address of another service. 127.0.0.1 rather than localhost: on Windows, localhost tries IPv6 first and is slow."""
    return (os.getenv(f"{name}_SERVICE_URL") or f"http://127.0.0.1:{port}").rstrip("/")


def allowed_origins() -> List[str]:
    """Web addresses whose pages may call the public services directly. The page normally uses a proxy and needs none."""
    raw = os.getenv("CORS_ORIGINS") or "http://localhost:5173,http://127.0.0.1:5173"
    return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]


def setup_logging(name: str) -> logging.Logger:
    logging.basicConfig(level=(os.getenv("LOG_LEVEL") or "INFO").strip().upper(), format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    return logging.getLogger(name)


def run_service(app, default_port: int) -> None:
    """Start a service. It only accepts connections from this computer unless HOST says otherwise (Docker sets it)."""
    import uvicorn

    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT") or default_port)
    print(f"Starting on http://{host}:{port}  (press Ctrl+C to stop)", file=sys.stderr)
    uvicorn.run(app, host=host, port=port, log_level=os.getenv("LOG_LEVEL", "info").lower())
