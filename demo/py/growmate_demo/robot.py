"""A virtual FarmBot: takes command strings, moves the MuJoCo gantry, and sends
back the replies the firmware would.

One queued item is one busy cycle, as on the real robot. A tool change is four
moves and a pin check (``map_handler/tool_sequencer.py``), so the brain sees
the tool seat halfway through it.

The seeder's needle picks a seed up when its suction is on in a tray pocket, and
lets it go when the suction ends. A seed counts as planted once it is in the
soil and the brain has put it on the map.

Two jobs are programs of the robot's own, as in AURA: ``P_9`` reads the soil
beside every plant, and ``I_2`` crosses the bed with the camera. Each is one
busy cycle here, so the brain can wait for it to end.

Water and soil are a simple model: watering raises one plant's moisture, and
the probe's reading falls as moisture rises, between the two values measured
on gh1.
"""

from __future__ import annotations

import math
import re
from collections import deque
from typing import Callable, Deque, Dict, Iterator, List, Optional, Tuple

# Fastest speed across the bed and up/down, mm/s. "real" is gh1's firmware
# setting (400 steps/s at 5 and 25 steps per mm). "game" is for My garden, where
# the robot has to get round the bed in a fraction of a short day.
PACES = {"demo": (1000.0, 300.0), "real": (80.0, 16.0), "game": (2000.0, 900.0)}
_RAMP_S = 0.4          # time to reach full speed
_ARRIVED_MM = 1.0
_STOPPED_MM_S = 5.0
_REPORT_EVERY_S = 0.1  # position reports while moving

_SAFE_LIFT_MM = 80.0
_SLIDES = {1: (-100.0, 0.0), 2: (100.0, 0.0), 3: (0.0, -100.0), 4: (0.0, 100.0)}

# gh1, measured 2026-07-15: 476 in dry soil, 225 in wet soil, 1022 in air.
_READING_DRY, _READING_WET, _READING_AIR = 476.0, 225.0, 1022
_BARE_SOIL = 0.1       # moisture of dry bed
_PROBE_REACH_MM = 250.0
_SPRAY_RADIUS_MM = 100.0
_FULL_WATERING = 0.8

_NOZZLE, _PROBE, _WEEDER, _SEEDER = "watering_nozzle", "soil_sensor", "weeder", "seeder"
_WEEDS_AT_MM = -430.0   # the weeder's tip is in the soil from about here down
_POCKET_MM = 11.0       # how far off the middle of a pocket the needle still finds a seed
_NEEDLE_IN_MM = 3.0     # the needle is this much shorter than the soil probe
_SOIL_PIN, _TOOL_PIN = 59, 63
_BESIDE_MM = 100.0      # from a stem to where its soil is read
_CAMERA_SEES_MM = 700.0         # the width of bed in one photo, when crossing it
_NEAR_MM = 150.0        # a photo this close to a stem is a photo of that plant
_TOOL_CMD = re.compile(r"T_([1-5])_([12])")

Cycle = Callable[[], Iterator[None]]


class _Fault(Exception):
    """The firmware would report an error (R03) and stop the sequence."""


def reading_for(moisture: float) -> int:
    """What the soil probe reads in soil this wet (0 to 1)."""
    return round(_READING_DRY - moisture * (_READING_DRY - _READING_WET))


class VirtualFarmBot:
    def __init__(self, world, garden: dict):
        self._world = world
        self._garden = garden
        self._tools = {t["index"]: name for name, t in garden["tools"].items()}
        self.on_busy: Callable[[bool], None] = lambda busy: None
        self.on_uart: Callable[[str], None] = lambda line: None
        self.on_watered: Callable[[int], None] = lambda index: None     # the plant's number
        self.on_weeding: Callable[[float, float], None] = lambda x, y: None     # the weeder is in the soil here
        self.on_sown: Callable[[str, float, float], None] = lambda kind, x, y: None

        self.pace = "demo"
        self.mounted_tool: Optional[str] = None
        self.pump_on = False
        self.suction = False
        self.seed: Optional[str] = None         # the kind on the needle
        self._in_soil: List[Tuple[str, float, float]] = []      # sown, but not on the map yet
        self.light_on = False
        self.estopped = False
        self.readings: Dict[int, int] = {}      # from the last check of every plant
        self.photo: Optional[dict] = None       # the last one; the page draws it
        self._photos = 0
        # Every third plant starts wet, so "water the dry ones" has a choice.
        self.moisture: Dict[int, float] = {
            i: 0.9 if i % 3 == 0 else _BARE_SOIL for i in garden["plants"]}
        for i, m in self.moisture.items():
            world.set_soil(i, m)

        self._queue: Deque[Cycle] = deque()
        self._pin_check_waiting = False
        self._current: Optional[Iterator[None]] = None
        self._dt = 0.0
        self._watering: Optional[int] = None    # the plant the water is going to

    # ---------- What the bridge and session use ------------------------------

    @property
    def idle(self) -> bool:
        return self._current is None and not self._queue

    def position(self) -> Tuple[float, float, float]:
        return self._world.position()

    def submit(self, command: str) -> bool:
        """Accept a command. False if this robot has no such command.

        Only a stop acts at once. Everything else is queued, because the brain
        starts watching for completion after this returns.
        """
        cycles = self._parse(command.strip())
        if cycles is None:
            return False
        if not self.estopped:
            self._queue.extend(cycles)
        return True

    def update(self, dt: float) -> None:
        """Advance the robot by ``dt`` seconds."""
        self._dt = dt
        if self._current is None and self._queue:
            self._current = self._queue.popleft()()
            self.on_busy(True)
        if self._current is not None:
            try:
                next(self._current)
            except StopIteration:
                self._finish()
            except _Fault:
                self._queue.clear()
                self._pin_check_waiting = False
                self.on_uart("R03")
                self._finish()
        self._world.step(dt)
        if self.pump_on:
            self._wet_soil(dt)
        if self.mounted_tool == _WEEDER:
            x, y, z = self._world.position()
            if z <= _WEEDS_AT_MM:
                self.on_weeding(x, y)
        if self.suction and self.mounted_tool == _SEEDER and self.seed is None:
            self.seed = next((kind for kind, at in self._garden.get("seeds", {}).items()
                              if math.dist(at, self._world.position()) <= _POCKET_MM), None)

    # ---------- Commands ------------------------------------------------------

    def _parse(self, command: str) -> Optional[list]:
        """The busy cycles for a command, or None if it isn't one."""
        if command == "e":
            self._stop()
            return []
        if command == "E":
            self.estopped = False
            return []
        if command == "D_C":
            # Read as soon as the current move ends, even inside a tool
            # change. One waiting read answers every request made so far.
            if not self._pin_check_waiting and not self.estopped:
                self._pin_check_waiting = True
                self._queue.appendleft(self._check_pin)
            return []
        if command == "D_S_C":
            return [self._read_soil]
        if command in ("D_W_1", "D_W_0"):
            return [lambda: self._switch(self._set_pump, command == "D_W_1")]
        if command in ("D_V_1", "D_V_0"):
            return [lambda: self._switch(self._set_suction, command == "D_V_1")]
        if command in ("D_L_1", "D_L_0"):
            return [lambda: self._switch(self._set_light, command == "D_L_1")]
        if command == "P_9":
            return [self._read_every_plant]
        if command == "I_1":
            return [self._take_photo]
        if command == "I_2":
            return [self._cross_the_bed]
        if command == "H_0":
            return [lambda: self._move(0.0, 0.0, 0.0)]
        tool = _TOOL_CMD.fullmatch(command)
        if tool:
            return self._tool_change(self._tools[int(tool[1])], mount=tool[2] == "1")
        head, *rest = command.split() or [""]
        if head == "M" and len(rest) == 3:
            try:
                x, y, z = (float(v) for v in rest)
            except ValueError:
                return None
            if all(map(math.isfinite, (x, y, z))):
                return [lambda: self._move(x, y, z)]
        if head == "P_1" and len(rest) == 9:
            self._put_on_map(rest[7], float(rest[0]), float(rest[1]))
            return []
        return None

    def _stop(self) -> None:
        """Emergency stop: hold position, pump and suction off, forget everything queued."""
        self.estopped = True
        self._queue.clear()
        self._pin_check_waiting = False
        self._set_pump(False)
        self.suction, self.seed = False, None
        self._world.set_target(*self._world.position())
        if self._current is not None:
            self.on_uart("R03")
            self._finish()

    def _finish(self) -> None:
        self._current = None
        self._report_position()
        self.on_busy(False)

    def _report_position(self) -> None:
        x, y, z = self._world.position()
        self.on_uart(f"R82 X{x:.2f} Y{y:.2f} Z{z:.2f}")

    # ---------- Busy cycles (one step per update) -----------------------------

    def _pause(self, seconds: float) -> Iterator[None]:
        t = 0.0
        while t < seconds:
            t += self._dt
            yield

    def _move(self, x: float, y: float, z: float) -> Iterator[None]:
        w = self._garden["workspace"]
        # A millimetre of slack for rounding, no more.
        if not (-1 <= x <= w["x_max"] + 1 and -1 <= y <= w["y_max"] + 1
                and w["z_min"] - 1 <= z <= w["z_max"] + 1):
            raise _Fault
        start, goal = self._world.position(), (x, y, z)
        pace = None
        t, since_report = 0.0, 0.0
        done = 0.0
        while done < 1.0:
            if pace != self.pace:       # also in the middle of a move: carry on from here
                pace = self.pace
                across, vertical = PACES[pace]
                full_speed_s = max(abs(x - start[0]) / across, abs(y - start[1]) / across,
                                   abs(z - start[2]) / vertical)
                t = _when(done, full_speed_s)
            t += self._dt
            since_report += self._dt
            done = _progress(t, full_speed_s)
            self._world.set_target(*(a + (b - a) * done for a, b in zip(start, goal)))
            if since_report >= _REPORT_EVERY_S:
                since_report = 0.0
                self._report_position()
            yield
        while (max(abs(a - b) for a, b in zip(self._world.position(), goal)) >= _ARRIVED_MM
               or self._world.speed() >= _STOPPED_MM_S):
            yield

    def _tool_change(self, tool: str, mount: bool) -> list:
        t = self._garden["tools"][tool]
        dx, dy = _SLIDES[t["release_dir"]]
        slot = (t["x"], t["y"])
        beside = (t["x"] + dx, t["y"] + dy)
        low, high = t["z"], t["z"] + _SAFE_LIFT_MM

        def seat():
            if self.mounted_tool is not None:
                raise _Fault
            yield from self._move(*slot, high)

        def seat_down():
            yield from self._move(*slot, low)
            self.mounted_tool = tool
            self._world.attach(tool)

        def let_go():
            if self.mounted_tool == tool:
                self.mounted_tool = self.seed = None
                self._world.release(tool)
            yield from self._move(*slot, high)

        if mount:
            return [seat, seat_down, lambda: self._move(*beside, low),
                    lambda: self._move(*beside, high), self._check_pin]
        return [lambda: self._move(*beside, high), lambda: self._move(*beside, low),
                lambda: self._move(*slot, low), let_go, self._check_pin]

    def _check_pin(self) -> Iterator[None]:
        self._pin_check_waiting = False
        yield from self._pause(0.2)
        self.on_uart(f"R41 P{_TOOL_PIN} V{0 if self.mounted_tool else 1}")

    def _read_soil(self) -> Iterator[None]:
        yield from self._pause(0.5)
        self.on_uart(f"R41 P{_SOIL_PIN} V{self._soil_reading()}")

    def _read_every_plant(self) -> Iterator[None]:
        """As AURA does it: in the map's order, and home at the end."""
        self.readings = {}
        if self.mounted_tool != _PROBE:
            raise _Fault
        reach, deepest = self._garden["workspace"]["x_max"], self._garden["probe_z"]
        for index, p in list(self._garden["plants"].items()):
            x = p["x"] + _BESIDE_MM if p["x"] + _BESIDE_MM <= reach else p["x"] - _BESIDE_MM
            yield from self._move(x, p["y"], 0.0)
            yield from self._move(x, p["y"], deepest)
            yield from self._pause(0.3)
            self.readings[index] = self._soil_reading()
            yield from self._move(x, p["y"], 0.0)
        yield from self._move(0.0, 0.0, 0.0)

    def _take_photo(self) -> Iterator[None]:
        yield from self._pause(0.4)
        self._photograph("plant" if self._nearest_plant(_NEAR_MM) is not None else "soil")
        yield from self._pause(0.4)

    def _cross_the_bed(self) -> Iterator[None]:
        w = self._garden["workspace"]
        rows = math.ceil(w["y_max"] / _CAMERA_SEES_MM)
        ends = [_CAMERA_SEES_MM / 2, w["x_max"] - _CAMERA_SEES_MM / 2]
        for row in range(rows):
            y = w["y_max"] * (row + 0.5) / rows
            for x in ends:
                yield from self._move(x, y, 0.0)
            ends.reverse()
        self._photograph("bed")
        yield from self._pause(0.4)

    def _photograph(self, of: str) -> None:
        x, y, z = self._world.position()
        self._photos += 1
        index = self._nearest_plant(_NEAR_MM) if of == "plant" else None
        self.photo = {"id": self._photos, "of": of, "x": round(x, 1), "y": round(y, 1), "z": round(z, 1),
                      "plant": index}

    def _switch(self, setter: Callable[[bool], None], on: bool) -> Iterator[None]:
        yield from self._pause(0.1)
        setter(on)

    # ---------- Plants that come and go ---------------------------------------

    def plant(self, index: int, plant: dict, moisture: float) -> None:
        """Add a plant, or change one that is there. ``plant`` is as in ``read_garden``."""
        self._garden["plants"][index] = plant
        self.set_moisture(index, moisture)

    def unplant(self, index: int) -> None:
        del self._garden["plants"][index], self.moisture[index]

    def set_moisture(self, index: int, moisture: float) -> None:
        self.moisture[index] = min(max(moisture, 0.0), 1.0)
        self._world.set_soil(index, self.moisture[index])

    # ---------- Water and soil ------------------------------------------------

    def _set_pump(self, on: bool) -> None:
        self.pump_on = on
        self._world.set_water(on and self.mounted_tool == _NOZZLE)
        if not on and self._watering is not None:
            index, self._watering = self._watering, None
            self.on_watered(index)

    def _set_suction(self, on: bool) -> None:
        self.suction = on
        if not on and self.seed:
            x, y, z = self._world.position()
            if z <= self._garden["soil_z"] - _NEEDLE_IN_MM:
                self._in_soil.append((self.seed, x, y))
            self.seed = None

    def _put_on_map(self, name: str, x: float, y: float) -> None:
        """Only a seed that is really there comes up."""
        for seed in self._in_soil:
            kind, at_x, at_y = seed
            if kind.replace(" ", "_") == name and math.hypot(at_x - x, at_y - y) <= _POCKET_MM:
                self._in_soil.remove(seed)
                return self.on_sown(kind, x, y)

    def _set_light(self, on: bool) -> None:
        self.light_on = on
        self._world.set_light(on)

    def _nearest_plant(self, within_mm: float) -> Optional[int]:
        x, y, _ = self._world.position()
        distance, index = min(((math.hypot(p["x"] - x, p["y"] - y), i)
                               for i, p in self._garden["plants"].items()), default=(math.inf, None))
        return index if distance <= within_mm else None

    def _wet_soil(self, dt: float) -> None:
        index = self._nearest_plant(_SPRAY_RADIUS_MM)
        if index is None or self.mounted_tool != _NOZZLE:
            return
        gain = _FULL_WATERING * dt / self._garden["plants"][index]["water_s"]
        self.set_moisture(index, self.moisture[index] + gain)
        self._watering = index

    def _soil_reading(self) -> int:
        z = self._world.position()[2]
        if self.mounted_tool != _PROBE or z > self._garden["soil_z"]:
            return _READING_AIR
        index = self._nearest_plant(_PROBE_REACH_MM)
        return reading_for(_BARE_SOIL if index is None else self.moisture[index])


def _progress(t: float, full_speed_s: float) -> float:
    """How far along a move is at time ``t`` (0 to 1): speed up, cruise, slow
    down. ``full_speed_s`` is how long the move would take at full speed."""
    if full_speed_s <= 0:
        return 1.0
    if full_speed_s < _RAMP_S:      # too short to reach full speed
        half = math.sqrt(full_speed_s * _RAMP_S)
        rate = 1 / (half * half)
        total = 2 * half
        if t >= total:
            return 1.0
        return rate * t * t / 2 if t < half else 1 - rate * (total - t) ** 2 / 2
    total = full_speed_s + _RAMP_S
    if t >= total:
        return 1.0
    if t < _RAMP_S:
        return t * t / (2 * _RAMP_S) / full_speed_s
    if t > full_speed_s:
        return 1 - (total - t) ** 2 / (2 * _RAMP_S) / full_speed_s
    return (t - _RAMP_S / 2) / full_speed_s


def _when(done: float, full_speed_s: float) -> float:
    """The time at which a move is ``done`` (0 to 1) of the way: ``_progress`` backwards."""
    early, late = 0.0, full_speed_s + 2 * _RAMP_S
    for _ in range(40):
        middle = (early + late) / 2
        if _progress(middle, full_speed_s) < done:
            early = middle
        else:
            late = middle
    return early
