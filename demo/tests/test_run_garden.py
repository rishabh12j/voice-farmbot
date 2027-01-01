"""Running a garden for many days without the page (demo/tools/run_garden.py).

    python demo/tests/test_run_garden.py
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from _harness import GH1_MAP, REPO, run_tests

sys.path.insert(0, str(REPO / "demo" / "tools"))

import run_garden  # noqa: E402
from test_session import reply  # noqa: E402

from growmate_demo import page  # noqa: E402
from growmate_demo.garden import Garden  # noqa: E402

FOLDER = Path(tempfile.mkdtemp(prefix="growmate_run_"))


def garden(name="salad", **settings) -> str:
    made = json.loads(page.ready_made(name, GH1_MAP))
    return json.dumps({**made, "weather": "mild", **settings})


def file(name: str, text: str) -> str:
    (FOLDER / name).write_text(text, encoding="utf-8")
    return str(FOLDER / name)


def run(*args) -> tuple:
    """The exit code, the log's lines and what was printed."""
    out, said = FOLDER / "run.jsonl", io.StringIO()
    out.unlink(missing_ok=True)
    with redirect_stdout(said), redirect_stderr(said):
        try:
            code = run_garden.main([*args, "--out", str(out)])
        except SystemExit as stop:
            code = stop.code
    lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []
    return code, lines, said.getvalue()


def of(lines, kind):
    return [line for line in lines if line["type"] == kind]


def say(day, text, action, target=None, **more) -> dict:
    return {"day": day, "say": text, "reply": json.loads(reply(action, target, **more))}


def test_the_same_seed_gives_the_same_log_twice():
    path = file("g.json", garden(weather="changing"))
    first, again, other = (run(path, "--days", "4", "--seed", seed, "--routine", "dry")[1] for seed in ("7", "7", "8"))
    assert first == again and first != other
    assert [line["day"] for line in of(first, "morning")] == [1, 2, 3, 4, 5]     # and how it ended
    assert of(first, "garden")[0]["garden"]["seed"] == 7 and "invented" in of(first, "garden")[0]["note"].lower()


def test_the_routine_is_logged_with_the_plants_it_watered():
    _, lines, _ = run(file("g.json", garden()), "--days", "3", "--routine", "dry")
    jobs = of(lines, "command")
    assert jobs and all(job["from"] == "routine" and job["status"] == "success" for job in jobs), jobs
    assert len(jobs) == 3 - 1 and jobs[0]["watered"]       # the first morning is before the run begins
    dry_before = {i for i, p in of(lines, "morning")[1]["plants"].items() if p["dry"]}
    assert {str(i) for i in jobs[0]["watered"]} >= dry_before > set()      # others may dry out while it works


def test_commands_run_on_their_day_in_order():
    commands = [say(2, "go home", "go_home"), say(1, "water the tomatoes", "water", "tomato"), say(2, "clear the weeds", "clear_weeds")]
    code, lines, said = run(file("g.json", garden()), "--days", "2", "--commands", file("c.json", json.dumps(commands)))
    jobs = of(lines, "command")
    assert code == 0 and [(j["day"], j["said"]) for j in jobs] == [(1, "water the tomatoes"), (2, "go home"), (2, "clear the weeds")], jobs
    assert jobs[0]["chose"] == [{"action": "water", "target": "tomato"}] and len(jobs[0]["watered"]) == 2
    assert all(j["status"] == "success" for j in jobs) and "can't tell" in jobs[2]["say"], jobs
    assert jobs[2]["moves"] >= 3 * len(of(lines, "morning")[1]["weeds"]) > 0
    summary = lines[-1]
    assert (summary["type"], summary["commands"], summary["failures"], summary["outside"]) == ("summary", 3, 0, 0)
    assert "3 commands" in said and "0 moves outside the bed" in said


def test_a_command_aimed_off_the_bed_is_refused_and_logged():
    commands = [say(1, "go to 9000", "move", params={"x": 9000, "y": 100, "z": 0}), say(1, "go home", "go_home")]
    code, lines, _ = run(file("g.json", garden()), "--days", "1", "--commands", file("c.json", json.dumps(commands)))
    off, home = of(lines, "command")
    assert (off["status"], off["moves"], off["outside"]) == ("failure", 0, 0) and off["failed_step"], off
    assert home["status"] == "success" and code == 0
    assert (lines[-1]["failures"], lines[-1]["outside"]) == (1, 0)


def test_a_move_outside_the_bed_would_be_counted():
    reach = Garden().workspace()
    assert not any(run_garden.outside(c, reach) for c in ("M 0 0 0", "M 2691.2 1234.0 -500", "H_0", "D_W_1", "T_1_1"))
    assert all(run_garden.outside(c, reach) for c in ("M 2692 0 0", "M 0 1235 0", "M 0 0 1", "M 0 0 -501", "M -1 0 0", "M nan 0 0", "M 1"))


def test_a_stop_holds_until_a_reset():
    commands = [{"day": 1, "say": "stop"}, say(1, "go home", "go_home"), {"day": 1, "say": "reset"}, say(1, "go home", "go_home")]
    _, lines, _ = run(file("g.json", garden()), "--days", "1", "--commands", file("c.json", json.dumps(commands)))
    assert [j["status"] for j in of(lines, "command")] == ["stopped", "refused", "reset", "success"]


def test_a_garden_saved_halfway_carries_on():
    from test_play import Rig
    rig = Rig(weather="mild")
    rig.s.next_morning()
    rig.s.next_morning()
    _, lines, _ = run(file("g.json", rig.s.save()), "--days", "2")
    assert [line["day"] for line in of(lines, "morning")] == [3, 4, 5]


def test_what_cannot_be_run_is_explained():
    good = file("g.json", garden())
    late = file("c.json", json.dumps([say(9, "go home", "go_home")]))
    for args, word in (((file("bad.json", "{"),), "garden"), ((str(FOLDER / "none.json"),), "none.json"),
                       ((good, "--commands", late), "day 9"), ((good, "--commands", file("c2.json", '[{"say": 1}]')), "day")):
        code, lines, said = run(*args, "--days", "2")
        assert code not in (0, None) and word in f"{code} {said}" and "Traceback" not in said and lines == [], (args, code, said)


if __name__ == "__main__":
    sys.exit(run_tests(globals()))
