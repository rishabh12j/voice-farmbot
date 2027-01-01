"""A visitor's own garden: the bed, what is planted in it, and its settings.

Gardens arrive from saved files and shared links, so ``Garden.read`` trusts
nothing. ``save_map`` writes the same ``active_map.yaml`` a real greenhouse
has; the brain reads it again before every command.
"""

from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional

import yaml


class GardenError(ValueError):
    """Something the visitor asked for can't be done. They are shown the message."""


class Kind(NamedTuple):
    label: str          # what people call it
    days: float         # from seedling to full size, at normal speed
    thirst: float       # how fast it dries its soil, next to a pepper
    water_s: float      # how long the robot waters it, as in gh1's map


# Invented starting values, apart from water_s. Tuned by demo/tests/test_play.py.
KINDS: Dict[str, Kind] = {
    "Lettuce_little_gem": Kind("lettuce", 6, 1.3, 5.0),
    "Basil": Kind("basil", 6, 1.2, 2.0),
    "Spearmint": Kind("spearmint", 6, 1.1, 2.0),
    "Scallion": Kind("scallion", 7, 0.8, 2.0),
    "Marigold": Kind("marigold", 7, 0.7, 2.0),
    "Mixed Pepper": Kind("pepper", 9, 1.0, 3.0),
    "Tomato": Kind("tomato", 10, 1.2, 5.0),
}

LENGTHS = (3, 3.5, 4, 4.5, 5, 5.5, 6)       # m
WIDTHS = (1.5, 2, 2.5, 3)
SETTINGS = {
    "length": LENGTHS,
    "width": WIDTHS,
    "soil": ("sandy", "loam", "clay"),
    "weather": ("changing", "mild", "hot", "rainy"),
    "day_s": (60, 180, 300, 600),           # how long a day takes, seconds
    "grow": ("quick", "normal", "slow"),
    "routine": ("none", "dry", "all"),      # what the robot does each morning
}

MOST_PLANTS = 80
MOST_WEEDS = 12
TICKS_PER_DAY = 240
# The soil probe goes in 100 mm beside a stem. Any closer than this and it
# could be nearer to the neighbour.
SPACING_MM = 210.0
SOWN = -0.1                 # the growth of a seed just sown; it is a seedling at 0
# Where the seed tray's first pocket is in a full-size bed, mm: past the tool
# rack, and as high. One pocket for each kind of plant.
_TRAY_X, _TRAY_Y, _POCKET_MM = 10.0, 2350.0, 30.0
_ALSO_CALLED = {"Scallion": ["spring onion", "green onion"], "Spearmint": ["mint"]}
_LONGEST_TEXT = 60_000
_MOST_BRACKETS = 300         # a full bed needs about 100; more could nest too deep to parse
_BIGGEST_SEED = 2**31
_LONGEST_PLAY = 100_000         # days
_BIGGEST_COUNT = 1_000_000
# How wet each plant's soil is in a new garden, in turn: one fine, one thirsty,
# one about to be. So there is something to do, and something to choose.
_START_MOISTURE = (0.9, 0.2, 0.5)
_BROKEN = "That garden couldn't be read. It may be damaged, or from a different version."


@dataclass
class Plant:
    kind: str
    x: float            # mm, like everything the robot is told
    y: float
    growth: float = 0.0  # 0 is a seedling, 1 is full-grown; below 0 it's still a seed


@dataclass
class Garden:
    length: float = 3
    width: float = 1.5
    soil: str = "loam"
    weather: str = "changing"
    day_s: int = 180
    grow: str = "normal"
    routine: str = "none"
    seed: int = 1
    plants: Dict[int, Plant] = field(default_factory=dict)
    progress: Optional[dict] = None     # how far a saved garden had got
    _last: int = 0      # the highest plant number given out

    # ---------- Reading and writing -------------------------------------------

    @classmethod
    def read(cls, text: str) -> "Garden":
        if len(text) > _LONGEST_TEXT or text.count("[") + text.count("{") > _MOST_BRACKETS:
            raise GardenError(_BROKEN)
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            raise GardenError(_BROKEN) from None
        if not isinstance(data, dict) or data.get("v") != 1 or not isinstance(data.get("plants"), list):
            raise GardenError(_BROKEN)
        garden = cls()
        for name in SETTINGS:
            garden.set(name, data.get(name))
        seed = data.get("seed")
        if type(seed) is not int or not 0 <= seed < _BIGGEST_SEED:
            raise GardenError(_BROKEN)
        garden.seed = seed
        for entry in data["plants"]:
            if not (isinstance(entry, list) and len(entry) == 3 and isinstance(entry[0], str)
                    and all(type(v) in (int, float) for v in entry[1:])):
                raise GardenError(_BROKEN)
            garden.add(*entry)
        if "progress" in data:
            garden._read_progress(data["progress"])
        return garden

    def _read_progress(self, got) -> None:
        reach, labels = self.workspace(), {kind.label for kind in KINDS.values()}

        def whole(value, least, most) -> bool:
            return type(value) is int and least <= value <= most

        def part(value, most=1.0, least=0.0) -> bool:
            return type(value) in (int, float) and least <= value <= most

        def shares(values, least=0.0) -> bool:
            return (isinstance(values, list) and len(values) == len(self.plants)
                    and all(part(value, least=least) for value in values))

        if not (isinstance(got, dict)
                and whole(got.get("day"), 1, _LONGEST_PLAY) and whole(got.get("tick"), 0, TICKS_PER_DAY - 1)
                and shares(got.get("growth"), least=SOWN) and shares(got.get("moisture"))
                and isinstance(got.get("weeds"), list) and len(got["weeds"]) <= MOST_WEEDS
                and all(isinstance(w, list) and len(w) == 2 and part(w[0], reach["x_max"]) and part(w[1], reach["y_max"])
                        for w in got["weeds"])
                and isinstance(got.get("harvest"), dict)
                and all(k in labels and whole(n, 0, _BIGGEST_COUNT) for k, n in got["harvest"].items())
                and whole(got.get("waterings"), 0, _BIGGEST_COUNT)
                and whole(got.get("pulled"), 0, _BIGGEST_COUNT)):
            raise GardenError(_BROKEN)
        self.progress = got
        for plant, growth in zip(self.plants.values(), got["growth"]):
            plant.growth = growth

    def write(self, progress: Optional[dict] = None) -> str:
        """The layout and settings, and how far it has got if that is given."""
        return json.dumps({
            "v": 1, **{name: getattr(self, name) for name in SETTINGS}, "seed": self.seed,
            "plants": [[p.kind, p.x, p.y] for p in self.plants.values()],
            **({"progress": progress} if progress else {})}, separators=(",", ":"))

    def opening(self) -> dict:
        """The progress of a garden nobody has played yet."""
        return {"day": 1, "tick": 0, "growth": [p.growth for p in self.plants.values()],
                "moisture": [_START_MOISTURE[i % 3] for i in range(len(self.plants))],
                "weeds": [], "harvest": {}, "waterings": 0, "pulled": 0}

    def set(self, name: str, value) -> None:
        """Change a setting. Only the listed choices are allowed."""
        # "type" keeps True from passing for 1; the scan keeps lists out of "in".
        if name not in SETTINGS or type(value) not in (str, int, float) or value not in SETTINGS[name]:
            raise GardenError(_BROKEN)
        setattr(self, name, value)

    @classmethod
    def ready_made(cls, name: str, map_path: Path) -> "Garden":
        """``salad``, ``maynooth`` (from gh1's map) or ``empty``."""
        if name == "empty":
            return cls()
        if name == "salad":
            garden, rows = cls(), (
                (300, ("Lettuce_little_gem",) * 4),
                (620, ("Basil", "Basil", "Basil", "Scallion")),
                (940, ("Tomato", "Tomato", "Scallion", "Scallion")))
            for y, kinds in rows:
                for i, kind in enumerate(kinds):
                    garden.add(kind, 500 + 500 * i, y)
        elif name == "maynooth":
            garden = cls(length=6, width=3, day_s=600)
            plants = yaml.safe_load(Path(map_path).read_text(encoding="utf-8"))["plant_details"]["plants"]
            for p in plants.values():
                garden.add(p["identifiers"]["plant_name"], float(p["position"]["x"]), float(p["position"]["y"]))
        else:
            raise GardenError("There is no garden with that name.")
        # Planted over several days, so the first harvest isn't all at once.
        for i, plant in garden.plants.items():
            plant.growth = round(0.1 + 0.15 * (i * 0.618 % 1) + 0.15 * (i % 3), 3)
        return garden

    def save_map(self, path: Path) -> None:
        """Write ``active_map.yaml`` for the brain. As JSON, which is YAML too
        and much quicker to write in a browser."""
        reach = self.workspace()
        Path(path).write_text(json.dumps({
            "map_reference": {"x_len": reach["x_max"], "y_len": reach["y_max"]},
            "plant_details": {"plant_count": len(self.plants), "plants": {
                str(index): {
                    "identifiers": {"index": index, "plant_name": p.kind},
                    "plant_details": {"water_quantity": KINDS[p.kind].water_s},
                    "position": {"x": p.x, "y": p.y, "z": 0.0},
                    "status": {"growth_stage": "Planned"},
                } for index, p in self.plants.items()}},
        }), encoding="utf-8")

    def fit(self, config: dict) -> dict:
        """A copy of a full-size greenhouse's config for a bed this size."""
        fitted, reach = copy.deepcopy(config), self.workspace()
        narrower = (3 - self.width) * 1000
        for tool in fitted["tools"].values():
            tool["y"] = round(tool["y"] - narrower, 1)
        for place in fitted["garden"]["locations"]:
            full = config["robot"]["workspace"]["y_max"]
            place["position"]["y"] = round(place["position"]["y"] * reach["y_max"] / full)
        fitted["robot"]["workspace"] = reach
        # Right for this drawn soil only. On a real bed it has to be measured.
        fitted["weeding"] = {"plunge_z": -445}
        rack_z = next(iter(fitted["tools"].values()))["z"]
        fitted["seeding"] = {"sow_z": -415, "spacing_mm": SPACING_MM, "seeds": {
            kind: {"x": _TRAY_X, "y": round(_TRAY_Y + _POCKET_MM * i - narrower, 1), "z": rack_z,
                   "aliases": _ALSO_CALLED.get(kind, [])} for i, kind in enumerate(KINDS)}}
        fitted["safety"]["workspace_bounds"].update(x=[0, reach["x_max"]], y=[0, reach["y_max"]])
        return fitted

    # ---------- The bed -------------------------------------------------------

    def workspace(self) -> dict:
        """How far the robot reaches, mm. The full-size bed is gh1's."""
        return {"x_max": round(5691.2 - (6 - self.length) * 1000, 1),
                "y_max": round(2734.0 - (3 - self.width) * 1000, 1),
                "z_min": -500, "z_max": 0}

    def spot_problem(self, x: float, y: float, moving: Optional[int] = None) -> Optional[str]:
        """Why nothing can be planted at (x, y), or None. ``moving`` is the
        plant being moved there, which isn't in its own way."""
        reach = self.workspace()
        # The probe needs 100 mm more beside the plant, and the tool rack is at x = 0.
        if not (200 <= x <= reach["x_max"] - 100 and 50 <= y <= reach["y_max"] - 50):
            return "The robot couldn't look after a plant there. Try further in from the edge."
        for index, p in self.plants.items():
            if index != moving and math.hypot(p.x - x, p.y - y) < SPACING_MM:
                return f"That's too close to the {KINDS[p.kind].label}."
        return None

    # ---------- Planting ------------------------------------------------------

    def add(self, kind: str, x: float, y: float) -> int:
        """Plant a seedling. Returns its number."""
        if kind not in KINDS:
            raise GardenError("This garden doesn't have that kind of plant.")
        if len(self.plants) >= MOST_PLANTS:
            raise GardenError(f"The bed is full. It holds {MOST_PLANTS} plants.")
        self._check(x, y)
        self._last += 1
        self.plants[self._last] = Plant(kind, round(x, 1), round(y, 1))
        return self._last

    def sow(self, kind: str, x: float, y: float) -> int:
        """As ``add``, but it is still a seed."""
        index = self.add(kind, x, y)
        self.plants[index].growth = SOWN
        return index

    def move(self, index: int, x: float, y: float) -> None:
        plant = self.find(index)
        self._check(x, y, moving=index)
        plant.x, plant.y = round(x, 1), round(y, 1)

    def remove(self, index: int) -> None:
        self.find(index)
        del self.plants[index]

    def resize(self, length: float, width: float) -> List[int]:
        """Change the bed's size. Plants it no longer reaches are taken out;
        returns their numbers."""
        before = self.length, self.width
        try:
            self.set("length", length)
            self.set("width", width)
        except GardenError:
            self.length, self.width = before
            raise
        lost = [i for i, p in self.plants.items() if self.spot_problem(p.x, p.y, moving=i)]
        for index in lost:
            del self.plants[index]
        return lost

    def find(self, index: int) -> Plant:
        if index not in self.plants:
            raise GardenError("That plant isn't there any more.")
        return self.plants[index]

    def _check(self, x: float, y: float, moving: Optional[int] = None) -> None:
        problem = self.spot_problem(x, y, moving)
        if problem:
            raise GardenError(problem)
