"""The interpreter the reporter's subprocess tests run it with."""

import os
import sys

# The reporter runs on whatever python3 a machine has (macOS ships 3.9), but the tests run on the
# backend's Python. CI sets BEACON_REPORTER_PYTHON to a Python 3.9, so the hook's never-fail
# behaviour is checked on the oldest interpreter it supports (a newer standard-library call
# passes ruff and ``ast.parse`` but fails there).
REPORTER_PYTHON = os.environ.get("BEACON_REPORTER_PYTHON", sys.executable)
