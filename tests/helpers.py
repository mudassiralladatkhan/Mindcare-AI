"""Loads the services for testing. Each one has its own main.py, so they are loaded by path under separate names."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]


def load_service(folder: str, module: str = "main") -> ModuleType:
    """load_service("crisis-engine") gives services/crisis-engine/main.py as a fresh module."""
    path = ROOT / "services" / folder / f"{module}.py"
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    name = f"{folder.replace('-', '_')}_{module}"
    spec = importlib.util.spec_from_file_location(name, path)
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[name] = loaded
    spec.loader.exec_module(loaded)
    return loaded
