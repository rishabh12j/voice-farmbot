"""A visitor's own garden, played: the demo's robot, plus days that pass and
plants that can be changed.

The brain is the same one. It reads the plant map again before every command,
so a plant added here is a plant it can look after.
"""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import yaml

from growmate_demo.garden import KINDS, MOST_PLANTS, SETTINGS, Garden, GardenError, Plant
from growmate_demo.season import DRY_BELOW, WEED_CLEAR_MM, Season, droop
from growmate_demo.session import DemoSession, _say
from growmate_pi import intent_server
from growmate_pi.bt.builder import MOST_SEEDS, MOST_SEEDS_IN_ALL, sow_requests

_NEW_SOIL = 0.5         # moisture around something just planted
_MOST_UNDO = 50
_WEEDER_REACH_MM = 60
_BED_SIZE = ("length", "width")     # needs a new scene, so not a setting to flip

_NOTHING_PLANTED = "Nothing is planted in this bed yet, so there's nothing to water."
_NOTHING_TO_CHECK = "Nothing is planted in this bed yet, so there's no soil to check."
_NO_WEEDS = "There are no weeds in the bed right now."
_WEED_IN_THE_WAY = "A weed has come up where the plant was. Ask the robot to clear the weeds, then undo."
_ON_A_WEED = "There's a weed there. Ask the robot to clear the weeds first."
_WAIT = "The robot is working. Wait until it has finished, or press stop."
_ODD = "That didn't work. Please try again."
_ROUTINES = {
    "dry": ("water_smart", "I'm watering the dry plants."),
    "all": ("water_all", "I'm watering everything."),
}


class GardenSession(DemoSession):
    _elsewhere = frozenset()

    def __init__(self, world, state_dir: Path, base_config: Path, garden: Garden):
        """``base_config`` is the full-size greenhouse's; this bed's own copy of
        it, and its plant map, go in ``state_dir``."""
        self.plot = garden      # ``self.garden`` is the brain's config
        state_dir = Path(state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        self._map = state_dir / "active_map.yaml"
        garden.save_map(self._map)
        config = state_dir / "garden.yaml"
        config.write_text(yaml.safe_dump(
            garden.fit(yaml.safe_load(Path(base_config).read_text(encoding="utf-8"))),
            sort_keys=False, allow_unicode=True), encoding="utf-8")
        super().__init__(world, state_dir, config)
        # Where the brain looks for what the camera has found. Here the game tells it.
        self._weed_list = state_dir / "other_plants.yaml"
        intent_server._camera_handler_config = lambda name: state_dir / name

        start = garden.progress or garden.opening()
        for index, moisture in zip(garden.plants, start["moisture"]):
            self.robot.set_moisture(index, moisture)
        self.season = Season(garden, self.robot)
        self.season.carry_on(start["day"], start["tick"], start["weeds"])
        self._harvest = dict(start["harvest"])
        self._waterings = start["waterings"]
        self._pulled = start["pulled"]
        self.robot.on_watered = self._count_watering
        self.robot.on_weeding = self._pull_weeds
        self.robot.on_sown = self._sown
        self.robot.pace = "game"
        self._paused = False
        self._note: Optional[dict] = None       # about this morning's routine
        self._notes = 0
        self._undo: List[Tuple[Callable[[], None], Optional[Tuple[float, float]]]] = []

    def _act(self, text: str, items: List[dict], confirmed: bool) -> dict:
        # With an empty map the brain hands "water everything" to the robot's
        # own map-based program, which this robot doesn't have.
        if not self.plot.plants and any(i["action"] in ("water_all", "water_smart") for i in items):
            return _say(_NOTHING_PLANTED)
        if not self.plot.plants and any(i["action"] == "check_moisture" for i in items):
            return _say(_NOTHING_TO_CHECK)
        room = MOST_PLANTS - len(self.plot.plants)
        sowing = sum(min(count, MOST_SEEDS) for i in items if i["action"] == "sow_seeds"
                     for count, _ in sow_requests(str(i.get("target") or "")))
        if min(sowing, MOST_SEEDS_IN_ALL) > room:
            return _say(f"There's only room for {room} more plant{'s' if room > 1 else ''} in this garden."
                        if room > 0 else f"The bed is full. It holds {MOST_PLANTS} plants.")
        weeds = self.season.weeds
        self._weed_list.write_text(yaml.safe_dump([[list(at), 30.0, False, True] for at in weeds.values()]),
                                   encoding="utf-8")
        items = [self._just_say(self._weed_count()) if i["action"] == "scan_weeds"
                 else self._just_say(_NO_WEEDS) if i["action"] == "clear_weeds" and not weeds
                 else i for i in items]
        return super()._act(text, items, confirmed)

    @staticmethod
    def _just_say(words: str) -> dict:
        return {"action": "general_question", "target": None, "response": words}

    def _weed_count(self) -> str:
        count = len(self.season.weeds)
        if not count:
            return _NO_WEEDS
        return f"There {'is 1 weed' if count == 1 else f'are {count} weeds'} in the bed. Say 'clear the weeds' and I'll go over {'it' if count == 1 else 'them'}."

    def care_report(self) -> str:
        plants, weeds, weather = self.plot.plants, len(self.season.weeds), self.season.weather_on(self.season.day)
        ripe = [i for i, p in plants.items() if p.growth >= 1]
        dry = [i for i in plants if i not in ripe and self.robot.moisture[i] <= DRY_BELOW]     # as the card counts them
        return " ".join(filter(None, (
            f"Day {self.season.day}, and it's {weather}.",
            self._needs_water(dry) if plants else "Nothing is planted yet.",
            f"{self._kinds(ripe)} {'is' if len(ripe) == 1 else 'are'} ready to pick." if ripe else "",
            f"There {'is 1 weed' if weeds == 1 else f'are {weeds} weeds'}." if weeds else "")))

    def _pull_weeds(self, x: float, y: float) -> None:
        for index, (wx, wy) in list(self.season.weeds.items()):
            if math.hypot(wx - x, wy - y) <= _WEEDER_REACH_MM:
                del self.season.weeds[index]
                self._pulled += 1

    def _sown(self, kind: str, x: float, y: float) -> None:
        index = self.plot.sow(kind, x, y)
        self._tell_robot(index, _NEW_SOIL)
        self._can_undo(lambda: self._take_out(index))
        self.plot.save_map(self._map)

    # ---------- Changing the garden -------------------------------------------

    def edit(self, op: str, args: dict) -> dict:
        """``add`` {kind, x, y}, ``move`` {index, x, y}, ``remove`` {index},
        ``harvest`` {index}, ``undo`` {} or ``set`` {a setting: its new value}."""
        edits = {"add": self._add, "move": self._move, "remove": self._remove,
                 "harvest": self._pick, "undo": self._go_back}
        try:
            if op == "set":
                self._set(args)
                return {"ok": True}
            if op not in edits:
                raise GardenError(_ODD)
            if self._root is not None:
                raise GardenError(_WAIT)    # its steps were planned for the garden as it is
            index = edits[op](**args)
        except GardenError as err:
            return {"ok": False, "why": str(err)}
        except TypeError:       # something missing, or not a number
            return {"ok": False, "why": _ODD}
        self.plot.save_map(self._map)
        return {"ok": True, "index": index}

    def spot_problem(self, x: float, y: float, moving: Optional[int] = None) -> Optional[str]:
        """Why nothing can be planted there, or None. ``moving``: the plant that is being moved."""
        problem = self.plot.spot_problem(x, y, moving)
        if not problem and self._weed_near(x, y):
            return _ON_A_WEED       # the weeder would come down right beside it
        return problem

    def _weed_near(self, x: float, y: float) -> bool:
        return any(math.hypot(wx - x, wy - y) < WEED_CLEAR_MM for wx, wy in self.season.weeds.values())

    def _check_spot(self, x: float, y: float, moving: Optional[int] = None) -> None:
        problem = self.spot_problem(x, y, moving)
        if problem:
            raise GardenError(problem)

    def resized(self, length: float, width: float) -> dict:
        """This garden in a bed of another size, as a saved one to open, and
        how many of each plant won't fit. Nothing changes here: the new bed
        needs a new scene."""
        if self._root is not None:
            return {"ok": False, "why": _WAIT}
        other = Garden.read(self.save())
        try:
            lost = other.resize(length, width)
        except GardenError as err:
            return {"ok": False, "why": str(err)}
        labels = [KINDS[p.kind].label for p in self.plot.plants.values()]
        reach, old = other.workspace(), other.progress
        # ``read`` numbers the plants from 1, in order.
        moisture = [m for i, m in enumerate(old["moisture"], 1) if i not in lost]
        weeds = [[x, y] for x, y in old["weeds"] if x <= reach["x_max"] - 100 and y <= reach["y_max"] - 50]
        garden = other.write({**old, "growth": [p.growth for p in other.plants.values()],
                              "moisture": moisture, "weeds": weeds})
        return {"ok": True, "garden": garden, "lost": dict(Counter(labels[i - 1] for i in lost))}

    def _set(self, changes: dict) -> None:
        if not changes or any(name not in SETTINGS or name in _BED_SIZE for name in changes):
            raise GardenError(_ODD)
        for name, value in changes.items():
            self.plot.set(name, value)

    def _add(self, kind: str, x: float, y: float) -> int:
        self._check_spot(x, y)
        index = self.plot.add(kind, x, y)
        self._tell_robot(index, _NEW_SOIL)
        self._can_undo(lambda: self._take_out(index))
        return index

    def _move(self, index: int, x: float, y: float) -> int:
        plant = self.plot.find(index)
        self._check_spot(x, y, moving=index)
        before = (plant.x, plant.y)

        def put_back():
            plant.x, plant.y = before
            self._tell_robot(index, self.robot.moisture[index])

        self.plot.move(index, x, y)
        self._tell_robot(index, self.robot.moisture[index])
        self._can_undo(put_back, before)
        return index

    def _remove(self, index: int) -> int:
        plant, moisture = self.plot.find(index), self.robot.moisture[index]
        self._take_out(index)
        self._can_undo(lambda: self._put_in(index, plant, moisture), (plant.x, plant.y))
        return index

    def _pick(self, index: int) -> int:
        plant = self.plot.find(index)
        label = KINDS[plant.kind].label
        if plant.growth < 1:
            raise GardenError(f"This {label} isn't full-grown yet.")
        self._remove(index)
        self._harvest[label] = self._harvest.get(label, 0) + 1
        put_back, spot = self._undo.pop()

        def unpick():
            put_back()
            self._harvest[label] -= 1
            if not self._harvest[label]:
                del self._harvest[label]

        self._can_undo(unpick, spot)
        return index

    def _go_back(self) -> None:
        if not self._undo:
            raise GardenError("There is nothing to undo.")
        how, spot = self._undo[-1]
        if spot and self._weed_near(*spot):
            raise GardenError(_WEED_IN_THE_WAY)
        self._undo.pop()
        how()

    def _can_undo(self, how: Callable[[], None], spot: Optional[Tuple[float, float]] = None) -> None:
        """``spot``: where undoing it puts a plant back."""
        self._undo.append((how, spot))
        del self._undo[:-_MOST_UNDO]

    def _take_out(self, index: int) -> None:
        self.plot.remove(index)
        self.robot.unplant(index)

    def _put_in(self, index: int, plant: Plant, moisture: float) -> None:
        self.plot.plants[index] = plant
        self._tell_robot(index, moisture)

    def _tell_robot(self, index: int, moisture: float) -> None:
        p = self.plot.plants[index]
        self.robot.plant(index, {"name": p.kind, "x": p.x, "y": p.y, "water_s": KINDS[p.kind].water_s}, moisture)

    def _count_watering(self, index: int) -> None:
        self._waterings += 1

    # ---------- Days ----------------------------------------------------------

    def advance(self, dt: float) -> None:
        super().advance(dt)
        if not self._paused and self.season.advance(dt):
            self._start_morning()

    def pause(self, on: bool) -> None:
        """Stop the days. The robot carries on with what it was asked."""
        self._paused = bool(on)

    def next_morning(self) -> dict:
        if self._root is not None:
            return {"ok": False, "why": _WAIT}
        self.season.skip_to_morning()
        self._start_morning()
        return {"ok": True}

    def _start_morning(self) -> None:
        """Ask the robot for its morning job, as if someone had said it."""
        self._note = None
        if self.plot.routine == "none" or not self.plot.plants:
            return
        action, doing = _ROUTINES[self.plot.routine]
        if self._task.estop_requested():
            self._say_note("The robot is stopped, so it skipped this morning's watering. Press reset to start it again.")
        elif self._root is not None:
            self._say_note("The robot was still busy, so it skipped this morning's watering.")
        else:
            self._act("", [{"action": action, "response": "The morning watering is done."},
                           {"action": "go_home", "response": ""}], confirmed=True)
            self._say_note(f"Good morning. {doing}")

    def _say_note(self, text: str) -> None:
        self._notes += 1
        self._note = {"id": self._notes, "text": text}

    # ---------- Keeping it ----------------------------------------------------

    def save(self) -> str:
        """Everything needed to carry on from here."""
        plants = self.plot.plants
        return self.plot.write({
            "day": self.season.day, "tick": self.season.tick,
            "growth": [p.growth for p in plants.values()],
            "moisture": [self.robot.moisture[i] for i in plants],
            "weeds": [list(at) for at in self.season.weeds.values()],
            "harvest": self._harvest, "waterings": self._waterings, "pulled": self._pulled})

    def share(self) -> str:
        """The layout and settings only."""
        return self.plot.write()

    # ---------- For the page --------------------------------------------------

    def state(self) -> dict:
        plot, season = self.plot, self.season
        reach = plot.workspace()
        plants = {}
        for index, p in plot.plants.items():
            moisture = self.robot.moisture[index]
            plants[str(index)] = {
                "kind": p.kind, "label": KINDS[p.kind].label, "x": p.x, "y": p.y,
                "growth": round(p.growth, 3), "ready": p.growth >= 1,
                "dry": moisture <= DRY_BELOW, "droop": round(droop(moisture), 3)}
        return {**super().state(), "my": {
            "day": season.day, "hour": round(season.hour, 2), "paused": self._paused,
            "weather": season.weather_on(season.day), "tomorrow": season.weather_on(season.day + 1),
            "reach": [reach["x_max"], reach["y_max"]],
            "settings": {name: getattr(plot, name) for name in SETTINGS},
            "plants": plants,
            "weeds": {str(i): list(at) for i, at in season.weeds.items()},
            "tally": {"harvest": dict(self._harvest), "waterings": self._waterings, "weeds": self._pulled},
            "note": self._note, "can_undo": bool(self._undo),
        }}
