"""Starts MindCare AI 2.0 locally: FastAPI backend (:8010) + React/Vite frontend (:5174).

    python run_v2.py

Press Ctrl+C to stop both processes cleanly.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
WEB = ROOT / "web"
VITE = WEB / "node_modules" / "vite" / "bin" / "vite.js"


def main() -> int:
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    api_cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8010"]
    web_cmd = [shutil.which("node") or "node", str(VITE)]

    print("Starting MindCare AI 2.0 API on http://127.0.0.1:8010 ...")
    api_proc = subprocess.Popen(api_cmd, cwd=BACKEND, env=env)
    print("Starting MindCare AI 2.0 Web on http://127.0.0.1:5174 ...")
    web_proc = subprocess.Popen(web_cmd, cwd=WEB, env=env)

    print("\nOpen http://127.0.0.1:5174 in your browser. Press Ctrl+C to stop.\n")
    try:
        while api_proc.poll() is None and web_proc.poll() is None:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopping MindCare AI 2.0 ...")
    finally:
        for proc in (web_proc, api_proc):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
