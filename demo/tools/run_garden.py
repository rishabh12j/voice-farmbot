"""Run a garden for many days without the page, and keep a log.

For testing the robot: the same behaviour trees, safety checks and physics as
on the page, about a hundred times faster, and the same run every time.

    python demo/tools/run_garden.py garden.json --days 30 --routine dry
    python demo/tools/run_garden.py salad --days 5 --commands orders.json --out run.jsonl

The garden is a file saved from the page, or salad, maynooth or empty. Commands
are a list of {"day": 3, "say": "water the tomatoes"}. Each runs in the morning
of its day, after the one before it has finished. Give one a "reply" (what the
AI would send back) to run without an AI; otherwise gemma3:4b in Ollama is
asked, and it may not answer the same way twice.

The log has one JSON object on each line: every command, and how the garden
stood each morning before anything was done, with one more at the end. Growth, drying, weather and weeds
follow invented rules, so it shows what the robot did, not how plants grow.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Callable, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "src"), str(REPO / "src" / "growmate_voice"), str(REPO / "demo" / "py"),
                str(Path(__file__).resolve().parent)]

import yaml  # noqa: E402

from build_assets import CONFIG, MAP, write_demo_config  # noqa: E402
from run_local import MODEL, ask_ollama  # noqa: E402

from growmate_demo.garden import SETTINGS, Garden, GardenError  # noqa: E402
from growmate_demo.page import ready_made  # noqa: E402
from growmate_demo.play import GardenSession  # noqa: E402
from growmate_demo.scene import PARTS, garden_scene  # noqa: E402
from growmate_demo.world_native import NativeWorld  # noqa: E402

READY_MADE = ("salad", "maynooth", "empty")
NOTE = "Growth, drying, weather and weeds follow invented rules. This is not evidence about real plants."
LOOK_EVERY_S = 0.25


def outside(command: str, reach: dict) -> bool:
    """Whether a command would take the head outside the bed."""
    head, *numbers = command.split()
    if head != "M":
        return False
    try:
        x, y, z = map(float, numbers)
    except ValueError:
        return True     # can't be shown to be inside
    return not (0 <= x <= reach["x_max"] and 0 <= y <= reach["y_max"] and reach["z_min"] <= z <= reach["z_max"])


class Run:
    def __init__(self, garden: Garden, folder: Path, log: Callable[[dict], None], ask: Callable[[str], str]):
        config = folder / "demo.yaml"
        write_demo_config(CONFIG, config)
        parts = json.loads(PARTS.read_text(encoding="utf-8"))["bodies"]
        world = NativeWorld(garden_scene(garden.fit(yaml.safe_load(config.read_text(encoding="utf-8"))), parts))
        with contextlib.redirect_stdout(io.StringIO()):
            self.session = GardenSession(world, folder / "state", config, garden)
        self._log, self._ask = log, ask
        self._reach = garden.workspace()
        self._sent = self.session.bridge.command_log
        self._watered: List[int] = []
        count = self.session.robot.on_watered
        self.session.robot.on_watered = lambda index: (self._watered.append(index), count(index))
        self._last_day = 0
        self.jobs: List[dict] = []
        self.first_day = self.session.season.day
        log({"type": "garden", "note": NOTE, "garden": json.loads(garden.write()), "day": self.first_day})

    def play(self, days: int, commands: Dict[int, List[dict]]) -> dict:
        self._last_day = self.first_day + days - 1
        self._morning()
        waiting = [c for day in sorted(commands) for c in commands[day]]
        self._morning_job()
        while self.session.season.day <= self._last_day:
            if waiting and waiting[0]["day"] <= self.session.season.day:
                self._command(waiting.pop(0))
            else:
                self._pass(self.session.next_morning)     # nothing left to do today
                self._morning_job()
        for command in waiting:     # the robot was busy until the very end
            self._keep({**self._job("person", command["say"]), "status": "not reached"})
        summary = {"type": "summary", "days": days, "commands": len(self.jobs),
                   "failures": sum(j["status"] in ("failure", "timeout", "not reached") for j in self.jobs),
                   "waterings": len(self._watered),
                   "outside": sum(outside(r.command, self._reach) for r in self._sent)}
        self._log(summary)
        return summary

    # ---------- Jobs ----------------------------------------------------------

    def _morning_job(self) -> None:
        """Whatever the robot started by itself this morning."""
        if self.session.state()["running"] and self.session.season.day <= self._last_day:
            self._finish(self._job("routine", f"morning routine: {self.session.plot.routine}"))

    def _command(self, command: dict) -> None:
        said = command["say"]
        job = self._job("person", said)
        answer = self.session.hear(said)
        if answer["kind"] == "needs_ai":
            reply = command.get("reply")
            text = self._ask(said) if reply is None else reply if isinstance(reply, str) else json.dumps(reply)
            answer = self.session.run(said, text)
            job["chose"] = answer.get("understood", [])
            if answer["kind"] == "confirm":
                job["asked"] = answer["say"]        # and the person says yes
                answer = self.session.run(said, text, confirmed=True)
        if answer["kind"] == "started":
            return self._finish(job)
        self._pass(lambda: self.session.advance(1))      # a stop or a reset takes a moment
        status = {"say": "answered", "stopped_latched": "refused"}.get(answer["kind"], answer["kind"])
        self._keep({**job, "status": status, "say": answer["say"]})

    def _job(self, who: str, said: str) -> dict:
        self._since = len(self._sent), len(self._watered), self.session.clock.now
        season = self.session.season
        return {"type": "command", "day": season.day, "hour": round(season.hour, 2), "from": who, "said": said}

    def _finish(self, job: dict) -> None:
        while self.session.state()["running"]:
            self._pass(lambda: self.session.advance(LOOK_EVERY_S))
        result = self.session.state()["result"]
        self._keep({**job, "status": result["status"], "say": result["say"], "failed_step": result["failed_step"]})

    def _keep(self, job: dict) -> None:
        sent, watered, started = self._since
        moves = [r.command for r in self._sent[sent:] if r.command.startswith("M ")]
        job.update(watered=self._watered[watered:], moves=len(moves),
                   outside=sum(outside(m, self._reach) for m in moves),
                   seconds=round(self.session.clock.now - started, 1))
        self.jobs.append(job)
        self._log(job)

    # ---------- Days ----------------------------------------------------------

    def _pass(self, time: Callable[[], object]) -> None:
        """Let time pass, and log the new day if one starts."""
        day = self.session.season.day
        time()
        if self.session.season.day != day and day <= self._last_day:
            self._morning()

    def _morning(self) -> None:
        my = self.session.state()["my"]
        self._log({"type": "morning", "day": my["day"], "weather": my["weather"],
                   "plants": {i: {"label": p["label"], "growth": p["growth"], "dry": p["dry"],
                                  "moisture": round(self.session.robot.moisture[int(i)], 3)} for i, p in my["plants"].items()},
                   "weeds": list(my["weeds"].values())})


def read_garden_file(name: str) -> Garden:
    text = ready_made(name, MAP) if name in READY_MADE else Path(name).read_text(encoding="utf-8")
    return Garden.read(text)


def read_commands(path: Optional[str], first: int, last: int) -> Dict[int, List[dict]]:
    by_day: Dict[int, List[dict]] = defaultdict(list)
    for command in json.loads(Path(path).read_text(encoding="utf-8")) if path else []:
        if not (isinstance(command, dict) and type(command.get("day")) is int and isinstance(command.get("say"), str)):
            raise ValueError(f'each command needs a "day" and something to "say": {json.dumps(command)[:80]}')
        if not first <= command["day"] <= last:
            raise ValueError(f"there is a command for day {command['day']}, but this runs from day {first} to day {last}")
        by_day[command["day"]].append(command)
    return by_day


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("garden", help="a file saved from the page, or " + ", ".join(READY_MADE))
    ap.add_argument("--days", type=int, default=10)
    ap.add_argument("--seed", type=int, help="weather and weeds (default: the garden's own)")
    ap.add_argument("--routine", choices=SETTINGS["routine"], help="what the robot does each morning (default: the garden's own)")
    ap.add_argument("--commands", metavar="FILE")
    ap.add_argument("--out", metavar="FILE", default="garden_run.jsonl")
    args = ap.parse_args(argv)
    if args.days < 1:
        ap.error("--days must be at least 1")
    try:
        garden = read_garden_file(args.garden)
        if args.seed is not None:
            garden.seed = args.seed
        if args.routine:
            garden.set("routine", args.routine)
        garden = Garden.read(garden.write(garden.progress))     # checks the seed too
        first = garden.progress["day"] if garden.progress else 1
        commands = read_commands(args.commands, first, first + args.days - 1)
    except GardenError as err:
        ap.error(f"garden {args.garden}: {err}")
    except (OSError, ValueError, TypeError) as err:
        ap.error(str(err))

    with open(args.out, "w", encoding="utf-8", newline="\n") as out, \
            tempfile.TemporaryDirectory(prefix="growmate_run_", ignore_cleanup_errors=True) as folder:
        def log(line: dict) -> None:
            out.write(json.dumps(line, ensure_ascii=False) + "\n")
            out.flush()

        try:
            summary = Run(garden, Path(folder), log, ask_ollama).play(args.days, commands)
        except OSError as err:
            ap.exit(2, f"Couldn't ask {MODEL} in Ollama ({err}). Start it, or give each command a reply.\n")
    print(f"{summary['days']} days, {summary['commands']} commands, {summary['failures']} failed, "
          f"{summary['waterings']} waterings, {summary['outside']} moves outside the bed. Log: {args.out}")
    return 1 if summary["outside"] else 0


if __name__ == "__main__":
    sys.exit(main())
