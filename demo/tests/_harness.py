"""Shared bits for the demo's script-style tests (no pytest, like tools/)."""

from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Sequence

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "src"), str(REPO / "src" / "growmate_voice"), str(REPO / "demo" / "py")]

GH1_MAP = REPO / "tools" / "maps" / "gh1.yaml"
GH1_CONFIG = REPO / "src" / "growmate_pi" / "config" / "gh1.yaml"


def run_tests(namespace: dict, only: Sequence[str] = ()) -> int:
    """Run the ``test_*`` functions in ``namespace``; return the exit code.
    ``only`` limits it to tests whose name contains one of those words."""
    tests = [(n, f) for n, f in namespace.items() if n.startswith("test_") and callable(f)
             and (not only or any(word in n for word in only))]
    failures = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  [PASS] {name}", flush=True)
        except Exception as exc:
            failures += 1
            where = traceback.extract_tb(exc.__traceback__)[-1]
            print(f"  [FAIL] {name}: {type(exc).__name__}: {exc} "
                  f"({Path(where.filename).name}:{where.lineno}: {where.line})", flush=True)
    print(f"\nFailures: {failures}/{len(tests)}")
    return 1 if failures or not tests else 0
