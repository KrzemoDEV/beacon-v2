"""The interpreter the reporter's subprocess tests run it with, and its installer module."""

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType
from unittest import mock

REPORTER_DIR = Path(__file__).resolve().parents[2] / "reporter"

# The reporter runs on whatever python3 a machine has (macOS ships 3.9), but the tests run on the
# backend's Python. CI sets BEACON_REPORTER_PYTHON to a Python 3.9, so the hook's never-fail
# behaviour is checked on the oldest interpreter it supports (a newer standard-library call
# passes ruff and ``ast.parse`` but fails there).
REPORTER_PYTHON = os.environ.get("BEACON_REPORTER_PYTHON", sys.executable)


def load_installer(reporter: ModuleType) -> ModuleType:
    """``beacon_install.py``, bound to this loaded copy of the reporter, as running
    ``python3 beacon_reporter.py install`` binds it: what a test sets on ``reporter``
    reaches the installer."""
    path = REPORTER_DIR / "beacon_install.py"
    spec = importlib.util.spec_from_file_location("beacon_install", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {"beacon_reporter": reporter}):
        spec.loader.exec_module(module)
    return module
