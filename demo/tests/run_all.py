"""Run the demo's Python tests, spread over a few processes.

    python demo/tests/run_all.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKERS = max(1, min(6, (os.cpu_count() or 2) // 2))


def tests_in(path: Path) -> list:
    return re.findall(r"^def (test_\w+)", path.read_text(encoding="utf-8"), re.M)


def run(job) -> tuple:
    path, name = job
    done = subprocess.run([sys.executable, str(path), *([name] if name else [])],
                          capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    lines = [line for line in done.stdout.splitlines() if re.match(r"  \[(PASS|FAIL)\]", line)]
    # Failing without saying which test did (a crash, say) must not look clean.
    if done.returncode and not any("[FAIL]" in line for line in lines):
        lines.append(f"  [FAIL] {path.name} {name or ''}: {(done.stderr or done.stdout).strip()[-600:]}")
    return lines


def main() -> int:
    slow = [HERE / "test_session.py", HERE / "test_play.py"]      # run test by test
    jobs = [(path, name) for path in slow for name in tests_in(path)]
    jobs.sort(key=lambda job: not any(word in job[1] for word in ("any_moment", "healthy")))    # longest first
    jobs += [(path, None) for path in sorted(HERE.glob("test_*.py")) if path not in slow]
    with ThreadPoolExecutor(WORKERS) as pool:
        lines = [line for result in pool.map(run, jobs) for line in result]
    print("\n".join(lines))
    expected = sum(len(tests_in(path)) for path in HERE.glob("test_*.py"))
    failures = sum("[FAIL]" in line for line in lines) + max(0, expected - len(lines))
    print(f"\nFailures: {failures}/{expected}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
