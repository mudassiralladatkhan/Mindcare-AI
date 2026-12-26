"""Checks the files that install, configure, start and describe the app, because nothing else would notice a mistake there."""
from __future__ import annotations

import ast
import fnmatch
import http.client
import importlib.util
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml  # installed together with transformers
from dotenv import dotenv_values

from helpers import ROOT

PORTS = {"input-service": 8001, "nlp-engine": 8002, "ml-classifier": 8003, "protocol-engine": 8004,
         "crisis-engine": 8005, "dashboard-service": 8006}
DATABASE_SERVICES = {"input-service", "dashboard-service"}
SHARED = ROOT / "services" / "shared"
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
DOCKERFILES = [*(ROOT / "services" / name / "Dockerfile" for name in PORTS), ROOT / "nginx/Dockerfile", ROOT / "frontend/Dockerfile"]


def read(path) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def code_files(folder: Path) -> list[Path]:
    return [p for p in sorted(folder.rglob("*.py")) if not p.name.startswith("test_")]


def load_launcher():
    spec = importlib.util.spec_from_file_location("run_local", ROOT / "run_local.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_local"] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


# --- Python packages ---------------------------------------------------------------------------------------------

PACKAGE_OF = {"jwt": "pyjwt", "dotenv": "python-dotenv", "vaderSentiment": "vadersentiment"}
COMES_WITH = {"starlette": "fastapi", "numpy": "transformers", "safetensors": "transformers"}


def imported_modules(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found


def needed_packages(service: str) -> set[str]:
    """Every package a service imports, including through the shared files it uses."""
    own = code_files(ROOT / "services" / service)
    local, to_read, packages = {p.stem for p in own}, list(own), set()
    seen = set()
    while to_read:
        path = to_read.pop()
        seen.add(path)
        for module in imported_modules(path):
            shared = SHARED / f"{module}.py"
            if module in local or module in sys.stdlib_module_names:
                continue
            if shared.exists():
                to_read += [shared] if shared not in seen else []
            else:
                packages.add(COMES_WITH.get(module, PACKAGE_OF.get(module, module)).lower())
    return packages


def listed_packages(path) -> dict[str, str]:
    lines = [line.split("#")[0].strip() for line in read(path).splitlines()]
    return {re.split(r"[\[><=]", line)[0].lower(): line for line in lines if line and not line.startswith("-r")}


# Only imported when an extra crisis model is set up, which the project does not include.
OPTIONAL_PACKAGES = {"crisis-engine": {"torch", "transformers"}}


@pytest.mark.parametrize("service", PORTS)
def test_requirements_list_what_the_service_uses_and_nothing_else(service):
    expected = needed_packages(service) - OPTIONAL_PACKAGES.get(service, set()) | {"uvicorn", "python-dotenv"}
    if service in DATABASE_SERVICES:
        expected |= {"aiosqlite", "asyncpg"}  # SQLAlchemy picks these by name at run time, so no import shows the need
    assert set(listed_packages(f"services/{service}/requirements.txt")) == expected


def test_installed_versions_fit_the_requirements():
    from importlib.metadata import PackageNotFoundError, version
    from packaging.requirements import Requirement  # installed together with pytest

    for path in [*(f"services/{s}/requirements.txt" for s in PORTS), "requirements-dev.txt"]:
        for line in listed_packages(path).values():
            requirement = Requirement(line)
            assert {s.operator for s in requirement.specifier} == {">=", "<"}, line
            try:
                assert version(requirement.name) in requirement.specifier, line
            except PackageNotFoundError:
                assert requirement.name == "spacy", f"{line} is not installed"  # optional, and large


def test_the_main_requirements_file_pulls_in_all_six():
    assert set(re.findall(r"^-r (.+)$", read("requirements.txt"), re.M)) == {f"services/{s}/requirements.txt" for s in PORTS}
    assert "-r requirements.txt" in read("requirements-dev.txt")


# --- Settings ----------------------------------------------------------------------------------------------------

SET_PER_SERVICE = {"HOST", "PORT"}  # one value cannot fit all six, so these do not belong in .env


def settings_read_by_the_code() -> set[str]:
    found = set()
    for path in code_files(ROOT / "services"):
        text = path.read_text(encoding="utf-8")
        found |= set(re.findall(r"""(?:getenv\(|environ\.get\(|environ\[)\s*["'](\w+)["']""", text))
        # service_url("NLP", 8002), or the pair ("NLP", 8002) in a table that is passed on to it
        found |= {f"{name}_SERVICE_URL" for name in re.findall(r"""\(["']([A-Z]+)["'], 800\d\)""", text)}
    return found


def settings_in_the_example() -> set[str]:
    return set(re.findall(r"^(?:# )?([A-Z][A-Z_]+)=", read(".env.example"), re.M))


def test_the_example_lists_exactly_the_settings_the_code_reads():
    assert settings_in_the_example() == settings_read_by_the_code() - SET_PER_SERVICE


def test_an_unchanged_example_file_is_safe(monkeypatch):
    """Copying .env.example to .env must not switch on a password, a key or an outside service that everyone can read here."""
    import auth
    values = dotenv_values(ROOT / ".env.example")
    assert not any(values.values()), "every line with a value must be commented out"
    for name, value in values.items():
        monkeypatch.setenv(name, value or "")
    assert not auth.TherapistLogin.enabled()
    assert len(auth._secret()) >= 40


def test_the_old_placeholder_key_is_never_used(monkeypatch):
    import auth
    monkeypatch.setenv("JWT_SECRET_KEY", "CHANGE_THIS_TO_A_SECURE_RANDOM_SECRET_KEY_FOR_PRODUCTION")
    assert "CHANGE" not in auth._secret()


@pytest.mark.parametrize("path", [".env", "data/mindcare.db", "data/mindcare.db-wal", "data/.jwt_secret", "services/input-service/new.db",
                                  "frontend/node_modules/x", ".venv/x"])
def test_git_ignores_private_and_generated_files(path):
    if not (ROOT / ".git").exists():
        pytest.skip("not a Git clone")
    assert subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT).returncode == 0


def test_git_keeps_the_example_file():
    if not (ROOT / ".git").exists():
        pytest.skip("not a Git clone")
    assert subprocess.run(["git", "check-ignore", "-q", "--no-index", ".env.example"], cwd=ROOT).returncode == 1


# --- Docker ------------------------------------------------------------------------------------------------------

def kept_out_of_images(path: str) -> bool:
    """A small version of Docker's own .dockerignore matching, enough for the patterns used here."""
    parts = path.split("/")
    parents = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
    for pattern in (line for line in read(".dockerignore").splitlines() if line and not line.startswith("#")):
        for parent in parents:
            if pattern.startswith("**/"):
                if fnmatch.fnmatchcase(parent.split("/")[-1], pattern[3:]):
                    return True
            elif parent == pattern or (parent.count("/") == pattern.count("/") and fnmatch.fnmatchcase(parent, pattern)):
                return True
    return False


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: p.parent.name)
def test_every_copied_file_exists_and_reaches_the_image(dockerfile):
    sources = re.findall(r"^COPY (?!--from)(.+) \S+$", dockerfile.read_text(encoding="utf-8"), re.M)
    assert sources
    for source in " ".join(sources).split():
        assert (ROOT / source).exists(), source
        assert not kept_out_of_images(source.rstrip("/")), source


@pytest.mark.parametrize("path", [".env", ".env.local", "data/mindcare.db", "services/input-service/mindcare.db", "models/mindcare-model-final/model.safetensors",
                                  "frontend/node_modules/vite", "services/shared/__pycache__/auth.cpython-312.pyc", ".git/config"])
def test_private_and_large_files_stay_out_of_the_images(path):
    assert kept_out_of_images(path)


@pytest.mark.parametrize("path", ["services/input-service/main.py", "services/shared/crisis_rules.json", "services/shared/database.py", "frontend/src/main.js",
                                  "frontend/index.html", "frontend/vite.config.js"])
def test_needed_files_reach_the_images(path):
    assert not kept_out_of_images(path)


def test_every_image_is_built_from_the_project_folder():
    for name, service in COMPOSE["services"].items():
        assert service["build"]["context"] == ".", name
        assert (ROOT / service["build"]["dockerfile"]) in DOCKERFILES, name
    assert len(COMPOSE["services"]) == len(DOCKERFILES)


@pytest.mark.parametrize("service", PORTS)
def test_service_image_layout_user_and_port(service):
    text, folder = read(f"services/{service}/Dockerfile"), f"/app/services/{service}"
    assert f"WORKDIR {folder}\n" in text and "COPY services/shared/ /app/services/shared/\n" in text
    assert 'CMD ["python", "main.py"]' in text
    assert f"HOST=0.0.0.0 PORT={PORTS[service]} " in text and f"EXPOSE {PORTS[service]}\n" in text
    assert text.index("USER mindcare") < text.index('CMD ["python", "main.py"]')
    assert "curl" not in text
    environment = COMPOSE["services"][service]["environment"]
    assert (environment["HOST"], environment["PORT"]) == ("0.0.0.0", str(PORTS[service]))


@pytest.mark.parametrize("service", PORTS)
@pytest.mark.parametrize("status, body, healthy", [(200, {"status": "healthy"}, True), (200, {"status": "degraded"}, None), (500, {"status": "error"}, False)])
def test_the_health_check_command_tells_the_truth(service, status, body, healthy, monkeypatch):
    """Runs the command from the Dockerfile against a pretend service."""
    if healthy is None:  # without its database a service is useless, but the others still work with less
        healthy = service not in DATABASE_SERVICES
    command = json.loads(re.search(r"HEALTHCHECK.*?CMD (\[.*?\])\n", read(f"services/{service}/Dockerfile"), re.S).group(1))
    asked = []

    class Answer:
        def __init__(self): self.status = status
        def read(self): return json.dumps(body).encode()

    class Connection:
        def __init__(self, host, port, timeout): asked.append((host, port))
        def request(self, method, path): asked.append((method, path))
        def getresponse(self): return Answer()

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    monkeypatch.setenv("PORT", "9123")  # a changed port must be followed
    assert command[:2] == ["python", "-c"]
    with pytest.raises(SystemExit) as result:
        exec(command[2], {})
    assert (not result.value.code) == healthy
    assert asked == [("127.0.0.1", 9123), ("GET", "/health")]


def test_only_nginx_can_be_reached_and_only_from_this_computer():
    published = {name: service["ports"] for name, service in COMPOSE["services"].items() if "ports" in service}
    assert published == {"nginx": ["127.0.0.1:80:8080"]}


def test_the_database_is_shared_and_the_model_cannot_be_changed():
    for service in DATABASE_SERVICES:
        assert COMPOSE["services"][service]["volumes"] == ["mindcare-data:/app/data"]
        assert COMPOSE["services"][service]["environment"]["MINDCARE_DATA_DIR"] == "/app/data"
        assert "--uid 10001" in read(f"services/{service}/Dockerfile")
    classifier = COMPOSE["services"]["ml-classifier"]
    folder = classifier["environment"]["MODEL_PATH"]
    assert classifier["volumes"] == [f"./models/mindcare-model-final:{folder}:ro"]


def test_env_file_is_optional_and_every_variable_is_known():
    known = settings_read_by_the_code() | {"PYTHONUNBUFFERED"}
    for name in PORTS:
        service = COMPOSE["services"][name]
        assert service["env_file"] == [{"path": ".env", "required": False}]
        assert set(service["environment"]) <= known, name
        assert set(re.findall(r"([A-Z][A-Z_]+)=", " ".join(re.findall(r"^ENV (.+)$", read(f"services/{name}/Dockerfile"), re.M)))) <= known
    assert "${" not in read("docker-compose.yml")


def test_the_gateway_container_knows_where_every_other_service_is():
    environment = COMPOSE["services"]["input-service"]["environment"]
    addresses = {name: value for name, value in environment.items() if name.endswith("_SERVICE_URL")}
    assert set(addresses) == {name for name in settings_read_by_the_code() if name.endswith("_SERVICE_URL")}
    assert set(addresses.values()) == {f"http://{s}:{p}" for s, p in PORTS.items() if s != "input-service"}


def test_nginx_sends_each_address_to_the_right_place():
    text = read("nginx/nginx.conf")
    routes = {path: target for path, target in re.findall(r"location (\S+) \{\s*set \$\w+ (http://\S+);", text)}
    assert routes == {"/api/dashboard": "http://dashboard-service:8006", "/api": "http://input-service:8001", "/": "http://frontend:8080"}
    assert "listen 8080;" in text and text.count("{") == text.count("}")


# --- Web page ----------------------------------------------------------------------------------------------------

def test_vite_and_npm_settings():
    config = read("frontend/vite.config.js")
    assert re.findall(r"'(/api\S*)': '(\S+)'", config) == [("/api/dashboard", "http://127.0.0.1:8006"), ("/api", "http://127.0.0.1:8001")]
    assert config.count("host: '127.0.0.1'") == 2 and config.count("strictPort: true, proxy }") == 2
    package = json.loads(read("frontend/package.json"))
    assert package["scripts"] == {"dev": "vite", "build": "vite build", "preview": "vite preview", "test": 'node --test "tests/*.test.mjs"'}


# --- run_local.py ------------------------------------------------------------------------------------------------

def test_the_launcher_starts_every_service_on_its_own_port():
    launcher = load_launcher()
    assert {p.name: p.port for p in launcher.services()} == PORTS
    for part in launcher.services():
        command = part.command()
        assert command[0] == sys.executable and Path(command[1]).exists()


def test_the_launcher_notices_a_port_in_use():
    launcher = load_launcher()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        assert not launcher.port_is_free(port)
        problems = launcher.problems_before_start([launcher.Part("crisis-engine", "Crisis check", port)])
        assert len(problems) == 1 and f"Port {port} (Crisis check) is already in use" in problems[0]
    assert launcher.port_is_free(port)


def test_the_launcher_names_missing_packages(monkeypatch):
    launcher = load_launcher()
    monkeypatch.setitem(launcher.NEEDED_PACKAGES, "surely_not_installed", "some-package")
    [problem] = launcher.problems_before_start([])
    assert "some-package" in problem and "requirements.txt" in problem and "fastapi" not in problem


def test_the_launcher_says_when_the_web_page_cannot_start(monkeypatch, tmp_path):
    launcher = load_launcher()
    monkeypatch.setattr(launcher, "port_is_free", lambda _port: True)
    web = [launcher.Part("web", "Web page", 5173)]
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: None)
    assert "Node.js is missing" in launcher.problems_before_start(web)[0]
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: "node")
    monkeypatch.setattr(launcher, "VITE", tmp_path / "vite.js")
    assert "npm install" in launcher.problems_before_start(web)[0]


def test_nothing_is_started_when_there_is_a_problem(monkeypatch, capsys):
    launcher = load_launcher()
    monkeypatch.setattr(launcher, "problems_before_start", lambda _parts: ["Port 8001 is taken."])
    monkeypatch.setattr(launcher.Part, "start", lambda self: pytest.fail("must not start"))
    assert launcher.run(launcher.services()) == 1
    assert "Port 8001 is taken." in capsys.readouterr().out


def test_the_launcher_reports_what_is_off_only_when_a_service_says_so():
    launcher = load_launcher()
    off = launcher.switched_off({"ml-classifier": {"model_loaded": False}, "crisis-engine": {"model": "failed"},
                                 "nlp-engine": {"vader": False, "spacy": False}},
                                {"external_ai": False}, {"sign_in_ready": False})
    assert [line.split(":")[0] for line in off] == ["AI model", "Tone of messages", "Finding names and places", "Extra crisis model", "Replies from OpenAI", "Therapist sign-in"]
    on = launcher.switched_off({"ml-classifier": {"model_loaded": True}, "crisis-engine": {"model": "ready"}},
                               {"external_ai": True}, {"sign_in_ready": True})
    assert on == launcher.switched_off({}, {}, {}) == []


def test_the_overview_shows_what_does_not_work(monkeypatch, capsys):
    launcher = load_launcher()
    parts = launcher.services()
    answers = {("input-service", "/health"): {"status": "degraded"},
               ("input-service", "/api/info"): {"services": {"language": {"online": True, "detail": "Not measured: tone."}}}}
    monkeypatch.setattr(launcher, "ask", lambda part, path, timeout=2: answers.get((part.name, path)))
    launcher.print_overview(parts, [p for p in parts if p.name == "ml-classifier"])
    shown = capsys.readouterr().out
    assert re.search(r"Language +http://127.0.0.1:8002 +Not measured: tone\.", shown)
    assert re.search(r"AI classifier +http://127.0.0.1:8003 +NOT RUNNING", shown)
    assert "the database cannot be reached" in shown and "Open http" not in shown


def process_exists(pid: int) -> bool:
    if os.name == "nt":
        return str(pid) in subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


# Starts run_local with pretend services that only write down their process number and then wait. They open no port.
PRETEND_APP = """
import os, sys
sys.path.insert(0, sys.argv[1])
import run_local
folder, gateway_fails = sys.argv[2], sys.argv[3] == "gateway-fails"
def command(part):
    if gateway_fails and part.name == "input-service":
        return [sys.executable, "-c", "raise SystemExit('No module named something')"]
    code = "import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(120)"
    return [sys.executable, "-c", code, os.path.join(folder, part.name + ".pid")]
run_local.Part.command = command
run_local.problems_before_start = lambda parts: []
def ask(part, path, timeout=2):
    started = [f for f in os.listdir(folder) if f.endswith(".pid") and os.path.getsize(os.path.join(folder, f))]
    return {"status": "healthy"} if len(started) == (5 if gateway_fails else 6) else None
run_local.ask = ask
sys.argv = ["run_local.py", "--no-web"]
sys.exit(run_local.main())
"""


def start_pretend_app(tmp_path, mode: str) -> "subprocess.Popen[str]":
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    return subprocess.Popen([sys.executable, "-u", "-c", PRETEND_APP, str(ROOT), str(tmp_path), mode], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **options)


def child_numbers(tmp_path) -> list[int]:
    return [int(p.read_text()) for p in tmp_path.glob("*.pid")]


def assert_all_gone(pids: list[int]) -> None:
    deadline = time.monotonic() + 5
    while any(process_exists(p) for p in pids) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not [p for p in pids if process_exists(p)]


def test_stopping_the_launcher_leaves_nothing_behind(tmp_path):
    app = start_pretend_app(tmp_path, "normal")
    try:
        shown = ""
        for line in app.stdout:
            shown += line
            if "Press Ctrl+C to stop everything" in line:
                break
        pids = child_numbers(tmp_path)
        assert len(pids) == 6 and all(process_exists(p) for p in pids), shown
        app.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
        rest, _ = app.communicate(timeout=20)
        assert app.returncode == 0 and "Everything has stopped." in rest
        assert_all_gone(pids)
    finally:
        app.kill()


def test_a_gateway_that_fails_stops_everything_and_shows_why(tmp_path):
    app = start_pretend_app(tmp_path, "gateway-fails")
    try:
        shown, _ = app.communicate(timeout=30)
        assert app.returncode == 1
        assert "Gateway stopped." in shown and "No module named something" in shown
        pids = child_numbers(tmp_path)
        assert len(pids) == 5
        assert_all_gone(pids)
    finally:
        app.kill()


# --- Documents ---------------------------------------------------------------------------------------------------

HELPLINES = json.loads(read("services/shared/helplines.json"))
OTHER_COUNTRIES = {"988", "911", "999", "111", "112"}


def digits(text: str) -> str:
    return re.sub(r"\D", "", text)


@pytest.mark.parametrize("path", ["README.md", "CLINICAL_DISCLAIMER.md"])
def test_every_phone_number_is_one_of_ours(path):
    known = {digits(h[key]) for h in HELPLINES["helplines"] for key in ("number", "alternative", "tel") if key in h}
    text = re.sub(r"\d{4}-\d{2}-\d{2}|https?://\S+", " ", read(path))
    long_number = r"\+?\d[\d \-]{3,}\d"
    long_numbers = {digits(n) for n in re.findall(long_number, text)}
    short_numbers = set(re.findall(r"\b\d{3}\b(?! MB)", re.sub(long_number, " ", text)))
    assert long_numbers <= known, long_numbers - known
    assert short_numbers <= OTHER_COUNTRIES, short_numbers - OTHER_COUNTRIES


def test_the_disclaimer_gives_every_helpline_with_its_hours():
    rows = [line for line in read("CLINICAL_DISCLAIMER.md").splitlines() if line.startswith("| ")]
    for helpline in HELPLINES["helplines"]:
        [row] = [r for r in rows if r.startswith(f"| {helpline['name']} |")]
        for key in ("number", "alternative", "hours", "description"):
            assert helpline.get(key, "") in row, (helpline["name"], key)
    assert f"last checked on {HELPLINES['checked_on']}" in read("CLINICAL_DISCLAIMER.md")
    assert HELPLINES["international"]["url"] in read("CLINICAL_DISCLAIMER.md")


def test_the_documents_do_not_repeat_old_false_claims():
    text = (read("README.md") + read("CLINICAL_DISCLAIMER.md")).lower()
    for claim in ("pgcrypto", "94%", "@media print", "milestone", "evidence-based", "kiran", "nimhans", "## license", "## licence"):
        assert claim not in text, claim
    assert "not encrypted" in text and "nobody has chosen a licence" in text


def test_the_readme_matches_the_project():
    text = read("README.md")
    for service, port in PORTS.items():
        assert re.search(rf"{service}\s+\({port}\)", text), service
    for path in re.findall(r"services/[\w-]+/main\.py|\w+\.py|requirements[\w-]*\.txt|\]\(([\w.]+)\)", text):
        assert not path or (ROOT / path).exists(), path
    for path in ("run_local.py", "requirements.txt", "requirements-dev.txt", ".env.example"):
        assert path in text and (ROOT / path).exists()
    assert "git lfs install" in text and "--no-web" in text and "docker compose up" in text


def test_the_gateway_file_starts_a_server_when_run_directly():
    for service, port in PORTS.items():
        assert re.search(rf'if __name__ == "__main__":\s+run_service\(app, {port}\)', read(f"services/{service}/main.py")), service


@pytest.mark.parametrize("path", ["services/shared/crisis_rules.json", "services/shared/sensitive_topics.py", "services/input-service/replies.py",
                                  "services/protocol-engine/protocol_replies.py", "services/protocol-engine/main.py", "frontend/index.html"])
def test_numbers_inside_texts_match_the_helpline_list(path):
    """The texts repeat some numbers. If one changes in helplines.json, this shows every place that still has the old one."""
    known = {digits(h[key]) for h in HELPLINES["helplines"] for key in ("number", "alternative", "tel") if key in h}
    known |= {n[2:] for n in known if n.startswith("91") and len(n) == 12}
    text = read(path)
    if path.endswith(".json"):
        text = " ".join(m["text"] for m in json.loads(text)["messages"].values())
    called = re.findall(r"\*\*(?:[^*\d]*)(\+?\d[\d -]{2,}\d)\*\*", text) + re.findall(r'href="tel:([^"]+)"', text)
    assert called and {digits(n) for n in called} <= known
