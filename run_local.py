"""Starts MindCare AI on this computer: the six services and the web page.

    python run_local.py            everything
    python run_local.py --no-web   only the services

Press Ctrl+C to stop everything. What each part prints goes to data/logs.
"""
from __future__ import annotations

import argparse
import http.client
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "services" / "shared"))

from settings import data_dir  # noqa: E402  (also loads .env)

HOST = "127.0.0.1"
START_LIMIT = 240  # seconds; loading the AI model for the first time can take a minute or more
VITE = ROOT / "frontend" / "node_modules" / "vite" / "bin" / "vite.js"

# import name -> name to install. The AI and language packages are not here, because the app works without them.
NEEDED_PACKAGES = {"fastapi": "fastapi", "uvicorn": "uvicorn", "pydantic": "pydantic", "dotenv": "python-dotenv",
                   "sqlalchemy": "sqlalchemy[asyncio]", "greenlet": "greenlet", "aiosqlite": "aiosqlite",
                   "jwt": "PyJWT", "httpx": "httpx"}


@dataclass
class Part:
    name: str      # the folder in services/, or "web"
    label: str
    port: int
    info_key: str = ""  # its name in the gateway's /api/info answer
    process: Optional["subprocess.Popen[bytes]"] = None

    @property
    def address(self) -> str:
        return f"http://{HOST}:{self.port}"

    @property
    def log(self) -> Path:
        return data_dir() / "logs" / f"{self.name}.log"

    def command(self) -> List[str]:
        if self.name == "web":
            # Vite is started directly, not through npm: npm adds processes in between that can be left behind on Windows.
            return [shutil.which("node") or "node", str(VITE)]
        return [sys.executable, str(ROOT / "services" / self.name / "main.py")]

    def start(self) -> None:
        env = {**os.environ, "HOST": HOST, "PORT": str(self.port), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        folder = ROOT / "frontend" if self.name == "web" else ROOT
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "wb") as log:
            self.process = subprocess.Popen(self.command(), cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def last_lines(self, count: int = 12) -> str:
        lines = self.log.read_text(encoding="utf-8", errors="replace").splitlines()[-count:]
        return "\n".join("    " + line for line in lines) or "    (it printed nothing)"


def services() -> List[Part]:
    return [
        Part("input-service", "Gateway", 8001, "gateway"),
        Part("nlp-engine", "Language", 8002, "language"),
        Part("ml-classifier", "AI classifier", 8003, "classifier"),
        Part("protocol-engine", "Replies", 8004, "replies"),
        Part("crisis-engine", "Crisis check", 8005, "crisis"),
        Part("dashboard-service", "Dashboard", 8006, "dashboard"),
    ]


def port_is_free(port: int) -> bool:
    with socket.socket() as s:
        # Windows lets two programs share a port unless one asks not to; Linux and Mac keep a port busy for a minute after use.
        option = socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR
        s.setsockopt(socket.SOL_SOCKET, option, 1)
        try:
            s.bind((HOST, port))
        except OSError:
            return False
    return True


def problems_before_start(parts: List[Part]) -> List[str]:
    """Everything that would stop the app from starting, in plain words."""
    found = []
    missing = [name for module, name in NEEDED_PACKAGES.items() if importlib.util.find_spec(module) is None]
    if missing:
        found.append(f"These Python packages are missing: {', '.join(missing)}.\n"
                     f"  This Python is {sys.executable}\n"
                     "  If you made a .venv folder, activate it first. Then run: python -m pip install -r requirements.txt")
    if any(p.name == "web" for p in parts):
        if not shutil.which("node"):
            found.append("Node.js is missing, so the web page cannot start. Install version 22.12 or newer from "
                         "https://nodejs.org, or use --no-web.")
        elif not VITE.exists():
            found.append("The web page's packages are missing. Run these, or use --no-web:\n  cd frontend\n  npm install")
    for part in parts:
        if not port_is_free(part.port):
            found.append(f"Port {part.port} ({part.label}) is already in use. MindCare may already be running in another "
                         "window. Close that program and try again.")
    return found


def ask(part: Part, path: str, timeout: float = 2) -> Optional[Dict[str, Any]]:
    """The answer to a GET request: its JSON, {} if it is not JSON, or None if nothing answered."""
    connection = http.client.HTTPConnection(HOST, part.port, timeout=timeout)
    try:
        connection.request("GET", path)
        body = connection.getresponse().read()
    except (OSError, http.client.HTTPException):
        return None
    finally:
        connection.close()
    try:
        answer = json.loads(body)
    except ValueError:
        return {}
    return answer if isinstance(answer, dict) else {}


def wait_until_ready(parts: List[Part], limit: float = START_LIMIT) -> List[Part]:
    """Wait for every part to answer. Returns the ones that stopped or did not answer in time."""
    waiting, failed, deadline = list(parts), [], time.monotonic() + limit
    while waiting and time.monotonic() < deadline:
        for part in list(waiting):
            if not part.running():
                waiting.remove(part)
                failed.append(part)
            elif ask(part, "/" if part.name == "web" else "/health") is not None:
                waiting.remove(part)
                print(f"  {part.label} is ready")
        if waiting:
            time.sleep(0.5)
    return failed + waiting


def stop(parts: List[Part], patience: float) -> None:
    """Stop every part. After Ctrl+C the terminal has already asked them to stop, so they first get time to finish."""
    deadline = time.monotonic() + patience
    while any(p.running() for p in parts) and time.monotonic() < deadline:
        time.sleep(0.1)
    for action in ("terminate", "kill"):
        for part in parts:
            if part.running():
                getattr(part.process, action)()
        deadline = time.monotonic() + 5
        while any(p.running() for p in parts) and time.monotonic() < deadline:
            time.sleep(0.1)


def switched_off(health: Dict[str, Dict[str, Any]], info: Dict[str, Any], dashboard: Dict[str, Any]) -> List[str]:
    """The optional parts that are off, judged only by what the services themselves report."""
    off = []
    if health.get("ml-classifier", {}).get("model_loaded") is False:
        off.append("AI model: off. Simple word rules are used instead, and they often answer \"Unclear\".")
    if health.get("nlp-engine", {}).get("vader") is False:
        off.append("Tone of messages: off, because the vaderSentiment package is missing.")
    if health.get("nlp-engine", {}).get("spacy") is False:
        off.append("Finding names and places: off. To use it, run: python -m spacy download en_core_web_sm")
    if health.get("crisis-engine", {}).get("model") == "failed":
        off.append("Extra crisis model: could not be loaded. The crisis rules still work.")
    if info.get("external_ai") is False:
        off.append("Replies from OpenAI: off. The built-in replies are used, and nothing is sent to OpenAI.")
    if dashboard.get("sign_in_ready") is False:
        off.append("Therapist sign-in: off. To use it, set THERAPIST_PASSWORD in the .env file and start again.")
    return off


def print_overview(parts: List[Part], failed: List[Part]) -> None:
    health = {p.name: ask(p, "/health") or {} for p in parts if p.name != "web" and p not in failed}
    by_name = {p.name: p for p in parts}
    info = ask(by_name["input-service"], "/api/info", timeout=10) or {}
    details = info.get("services") or {}
    dashboard = ask(by_name["dashboard-service"], "/api/dashboard/status") or {}

    print(f"\n  {'Part':<14} {'Address':<23} State")
    for part in parts:
        if part in failed:
            state = "Not answering yet" if part.running() else "NOT RUNNING"
        else:
            state = (details.get(part.info_key) or {}).get("detail") or "Running"
        print(f"  {part.label:<14} {part.address:<23} {state}")
    if health.get("input-service", {}).get("status") != "healthy":
        print("\n  PROBLEM: the database cannot be reached, so nothing is saved. Check DATABASE_URL and MINDCARE_DATA_DIR in .env.")
    off = switched_off(health, info, dashboard)
    if off:
        print("\n  Optional parts that are off:")
        for line in off:
            print(f"  - {line}")
    if "web" in by_name:
        print(f"\n  Open {by_name['web'].address} in your browser.")
    print("  Press Ctrl+C to stop everything.\n")


def report_failures(failed: List[Part]) -> None:
    for part in failed:
        what = "did not answer in time" if part.running() else "stopped"
        print(f"\n{part.label} {what}. The end of {part.log}:\n{part.last_lines()}")


def watch(parts: List[Part]) -> None:
    """Runs until Ctrl+C, and says so once if a part stops on its own."""
    alive = [p for p in parts if p.running()]
    while True:
        time.sleep(1)
        for part in [p for p in alive if not p.running()]:
            alive.remove(part)
            report_failures([part])
            print("Press Ctrl+C and start again to bring it back.")


def run(parts: List[Part]) -> int:
    problems = problems_before_start(parts)
    if problems:
        print("MindCare cannot start yet.\n")
        print("\n".join(f"- {p}" for p in problems))
        return 1

    patience = 0.0
    try:
        print("Starting. The first start can take a few minutes while the AI model loads.")
        for part in parts:
            part.start()
        failed = wait_until_ready(parts)
        report_failures(failed)
        if any(p.name in ("input-service", "web") for p in failed):
            print("\nThe app cannot work without this part, so everything is being stopped.")
            return 1
        print_overview(parts, failed)
        watch(parts)
    except KeyboardInterrupt:
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # a second Ctrl+C must not interrupt the clean-up
        print("\nStopping...")
        patience = 5.0
    finally:
        stop(parts, patience)
    print("Everything has stopped.")
    return 0


def _interrupt(_signal: int, _frame: Any) -> None:
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description="Start MindCare AI on this computer.")
    parser.add_argument("--no-web", action="store_true", help="start only the services, not the web page")
    options = parser.parse_args()
    os.chdir(ROOT)  # so that a relative MINDCARE_DATA_DIR means the same folder here and in the services
    # Being closed from outside must clean up in the same way as Ctrl+C.
    signal.signal(signal.SIGTERM, _interrupt)
    if os.name == "nt":
        signal.signal(signal.SIGBREAK, _interrupt)
    return run(services() + ([] if options.no_web else [Part("web", "Web page", 5173)]))


if __name__ == "__main__":
    sys.exit(main())
