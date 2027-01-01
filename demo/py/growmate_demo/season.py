"""Time in a visitor's garden: weather, drying soil, growing plants and weeds.

Everything here is invented to make a pleasant game. None of it predicts a real
plant, and nothing from it is a research result.

Time moves in ticks of a fixed share of a day, and every dice roll depends only
on the garden's seed and the day, so the same garden always goes the same way
whatever the frame rate.
"""

from __future__ import annotations

import math
import random
from typing import Dict, Iterable, List, Optional, Tuple

from growmate_demo.garden import KINDS, MOST_WEEDS, SOWN, TICKS_PER_DAY, Garden

# ---- Starting values. demo/tests/test_play.py checks that they make a fair game. ----
DRYING = 0.20                   # moisture lost a day: loam, mild weather, a pepper
SOIL = {"sandy": 1.5, "loam": 1.0, "clay": 0.6}
WEATHER = {"mild": 1.0, "hot": 1.6, "rainy": 0.4}
RAIN = 0.5                      # moisture gained on a rainy day
CHANGING = (("mild", 0.5), ("hot", 0.3), ("rainy", 0.2))
GROW = {"quick": 2.0, "normal": 1.0, "slow": 0.5}
SPROUTS_IN = 0.5                # days for a seed to come up, in damp soil
WEEDS_PER_M2 = 0.06             # a day
WEED_REACH_MM = 250.0           # plants this close to a weed grow at half speed
WEED_CLEAR_MM = 130.0          # a weed comes up at least this far from a stem

# The brain calls soil dry at a reading of 400 or more; this is the moisture there.
DRY_BELOW = (476 - 399.5) / (476 - 225)
_LIMP = 0.05                    # as droopy as a plant gets

_DAWN, _DUSK = 6.0, 22.0        # nights are skipped


def droop(moisture: float) -> float:
    """How far a plant droops, 0 to 1."""
    return min(max((DRY_BELOW - moisture) / (DRY_BELOW - _LIMP), 0.0), 1.0)


def _weed_spot(garden: Garden, weeds: Iterable[Tuple[float, float]], dice: random.Random) -> Optional[Tuple[float, float]]:
    """Somewhere a weed could come up, or None."""
    reach = garden.workspace()
    others = [(p.x, p.y) for p in garden.plants.values()] + list(weeds)
    for _ in range(40):         # a crowded bed may have no room
        x = round(dice.uniform(200, reach["x_max"] - 100), 1)
        y = round(dice.uniform(50, reach["y_max"] - 50), 1)
        if all(math.hypot(ox - x, oy - y) >= WEED_CLEAR_MM for ox, oy in others):
            return x, y
    return None


def first_weeds(garden: Garden, count: int = 2) -> List[List[float]]:
    """The weeds a ready-made bed starts with."""
    dice, weeds = random.Random(5), []
    for _ in range(count):
        spot = _weed_spot(garden, weeds, dice)
        if spot:
            weeds.append(list(spot))
    return weeds


class Season:
    def __init__(self, garden: Garden, robot):
        """``robot`` holds the soil's moisture, since it waters and measures it."""
        self._garden = garden
        self._robot = robot
        self.day = 1
        self.weeds: Dict[int, Tuple[float, float]] = {}
        self._tick = 0          # of the day
        self._owed = 0.0        # part of the next tick
        self._last_weed = 0

    @property
    def tick(self) -> int:
        """How far through the day it is, for ``carry_on``."""
        return self._tick

    def carry_on(self, day: int, tick: int, weeds) -> None:
        """Pick up where a saved garden left off."""
        self.day, self._tick = day, tick
        for x, y in weeds:
            self._weed(x, y)

    @property
    def hour(self) -> float:
        return _DAWN + (_DUSK - _DAWN) * self._tick / TICKS_PER_DAY

    def advance(self, dt_s: float) -> bool:
        """Let ``dt_s`` seconds of play pass. True if a new morning has started."""
        self._owed += dt_s * TICKS_PER_DAY / self._garden.day_s
        morning = False
        while self._owed >= 1 - 1e-9:
            self._owed -= 1
            morning |= self._step()
        return morning

    def skip_to_morning(self) -> None:
        self._owed = 0.0
        while not self._step():
            pass

    def weather_on(self, day: int) -> str:
        setting = self._garden.weather
        if setting != "changing":
            return setting
        roll = self._dice("weather", day).random()
        for weather, share in CHANGING:
            roll -= share
            if roll < 0:
                return weather
        return CHANGING[-1][0]

    # ---------- One tick ------------------------------------------------------

    def _step(self) -> bool:
        g, weather = self._garden, self.weather_on(self.day)
        drying = DRYING * SOIL[g.soil] * WEATHER[weather] / TICKS_PER_DAY
        rain = RAIN / TICKS_PER_DAY if weather == "rainy" else 0.0
        for index, plant in g.plants.items():
            kind = KINDS[plant.kind]
            moisture = self._robot.moisture[index]
            self._robot.moisture[index] = min(max(moisture - drying * kind.thirst + rain, 0.0), 1.0)
            if moisture > DRY_BELOW and plant.growth < 0:
                plant.growth = min(0.0, plant.growth - SOWN * GROW[g.grow] / (SPROUTS_IN * TICKS_PER_DAY))
            elif moisture > DRY_BELOW and plant.growth < 1:
                speed = GROW[g.grow] * (0.5 if self._weedy(plant) else 1.0)
                plant.growth = min(1.0, plant.growth + speed / (kind.days * TICKS_PER_DAY))
        self._tick += 1
        if self._tick < TICKS_PER_DAY:
            return False
        self._tick = 0
        self.day += 1
        self._weeds_come_up()
        return True

    def _weedy(self, plant) -> bool:
        return any(math.hypot(plant.x - x, plant.y - y) <= WEED_REACH_MM for x, y in self.weeds.values())

    def _weeds_come_up(self) -> None:
        reach = self._garden.workspace()
        dice = self._dice("weeds", self.day)
        expected = WEEDS_PER_M2 * reach["x_max"] * reach["y_max"] / 1e6
        count = int(expected) + (dice.random() < expected % 1)
        if self.day == 2:
            count = max(count, 1)       # so everyone meets one early
        for _ in range(min(count, MOST_WEEDS - len(self.weeds))):
            spot = _weed_spot(self._garden, self.weeds.values(), dice)
            if spot:
                self._weed(*spot)

    def _weed(self, x: float, y: float) -> None:
        self._last_weed += 1
        self.weeds[self._last_weed] = (x, y)

    def _dice(self, what: str, day: int) -> random.Random:
        return random.Random(f"{self._garden.seed} {what} {day}")
