"""Run a script in a process of its own, for limits that cannot be undone in this one.

SQLite's heap limit is for the whole process and can only be lowered, so a test that lowers
it must not do so where the other tests run.
"""

import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]


def run_child(script: str) -> dict:
    """What the script prints as its one line of JSON."""
    done = subprocess.run(
        [sys.executable, "-B", "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=50
    )
    if done.returncode:
        raise AssertionError(f"the script ended with {done.returncode}:\n{done.stderr[-3000:]}")
    return json.loads(done.stdout)
