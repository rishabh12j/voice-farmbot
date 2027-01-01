"""The visitor's own garden: what may be planted where, and reading it back.

    python demo/tests/test_garden.py
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from pathlib import Path

import yaml

from _harness import GH1_CONFIG, GH1_MAP, run_tests

from growmate_demo.garden import KINDS, MOST_PLANTS, SPACING_MM, Garden, GardenError
from growmate_demo.robot import VirtualFarmBot
from growmate_demo.scene import PROBE_OFFSET_MM
from growmate_pi import intent_server

CONFIG = yaml.safe_load(GH1_CONFIG.read_text(encoding="utf-8"))
STATE = Path(tempfile.mkdtemp(prefix="growmate_garden_"))


def empty() -> Garden:
    return Garden.ready_made("empty", GH1_MAP)


def for_robot(g: Garden) -> dict:
    return {"plants": {i: {"name": p.kind, "x": p.x, "y": p.y, "water_s": KINDS[p.kind].water_s}
                       for i, p in g.plants.items()}, "tools": {}, "soil_z": -400.0}


def refused(do) -> str:
    try:
        do()
    except GardenError as err:
        assert str(err) and str(err)[0].isupper() and str(err).endswith("."), str(err)
        return str(err)
    raise AssertionError("it was accepted")


def test_ready_made_gardens():
    salad, maynooth = Garden.ready_made("salad", GH1_MAP), Garden.ready_made("maynooth", GH1_MAP)
    assert (len(salad.plants), salad.length, salad.width, salad.day_s) == (12, 3, 1.5, 180)
    assert (len(maynooth.plants), maynooth.length, maynooth.width, maynooth.day_s) == (56, 6, 3, 600)
    assert empty().plants == {}
    for g in (salad, maynooth):
        for i, p in g.plants.items():
            assert g.spot_problem(p.x, p.y, moving=i) is None, (i, p, g.spot_problem(p.x, p.y, moving=i))


def test_the_bed_sets_the_robots_reach():
    assert Garden.ready_made("maynooth", GH1_MAP).workspace() == {
        "x_max": 5691.2, "y_max": 2734.0, "z_min": -500, "z_max": 0}
    small = Garden.ready_made("salad", GH1_MAP).workspace()
    assert (round(small["x_max"], 1), small["y_max"]) == (2691.2, 1234.0)


def test_write_then_read_gives_the_same_garden():
    for name in ("salad", "maynooth", "empty"):
        g = Garden.ready_made(name, GH1_MAP)
        g.soil, g.weather, g.grow, g.routine, g.seed = "clay", "hot", "quick", "dry", 42
        back = Garden.read(g.write())
        assert back.write() == g.write()
        assert [(p.kind, p.x, p.y) for p in back.plants.values()] == [(p.kind, p.x, p.y) for p in g.plants.values()]
        assert all(p.growth == 0 for p in back.plants.values())     # a layout, not its progress


def test_bad_gardens_are_refused():
    good = json.loads(Garden.ready_made("salad", GH1_MAP).write())
    Garden.read(json.dumps(good))

    def changed(**new):
        return json.dumps({**good, **new})

    spot = good["plants"][0]
    grid = [["Basil", 200 + 220 * (i % 11), 60 + 220 * (i // 11)] for i in range(MOST_PLANTS + 1)]
    bad = {
        "nothing": "", "not JSON": "garden", "a list": "[]", "a number": "7", "null": "null",
        "another version": changed(v=2), "no version": json.dumps({k: v for k, v in good.items() if k != "v"}),
        "no plants": json.dumps({k: v for k, v in good.items() if k != "plants"}),
        "plants not a list": changed(plants={"1": spot}), "half a plant": changed(plants=[["Basil", 500]]),
        "unknown kind": changed(plants=[["Triffid", 500, 500]]), "kind not text": changed(plants=[[["Basil"], 500, 500]]),
        "NaN": changed(plants=[["Basil", math.nan, 500]]), "endless": changed(plants=[["Basil", math.inf, 500]]),
        "text for a number": changed(plants=[["Basil", "500", 500]]), "true for a number": changed(plants=[["Basil", True, 500]]),
        "off the bed": changed(plants=[["Basil", 4000, 500]]), "two at one spot": changed(plants=[spot, spot]),
        "too many": changed(length=6, width=3, plants=grid),
        "unknown soil": changed(soil="lava"), "soil not text": changed(soil=["loam"]), "odd length": changed(length=3.1),
        "huge bed": changed(length=600), "instant days": changed(day_s=0), "seed not whole": changed(seed=1.5),
        "negative seed": changed(seed=-1), "a megabyte": changed(note="x" * 1_000_000),
        "very deep": "[" * 50_000, "deep inside": changed(plants=[json.loads("[" * 300 + "]" * 300)]),
    }
    for what, text in bad.items():
        try:
            refused(lambda: Garden.read(text))
        except Exception as exc:
            raise AssertionError(f"{what}: {exc!r}"[:300]) from None


def test_deep_nesting_never_reaches_the_parser():
    """Python's parser would run a browser tab out of stack, which nothing can catch."""
    real, json.loads = json.loads, lambda text: (_ for _ in ()).throw(AssertionError("parsed"))
    try:
        refused(lambda: Garden.read("[" * 50_000))
    finally:
        json.loads = real


def test_spots():
    g = empty()
    first = g.add("Basil", 1000, 700)
    assert "basil" in g.spot_problem(1209, 700) and g.spot_problem(1210, 700) is None
    assert g.spot_problem(1000, 700, moving=first) is None      # its own spot is free to it
    reach = g.workspace()
    for x, y in ((199, 700), (reach["x_max"] - 99, 700), (1000, 49), (1000, reach["y_max"] - 49), (math.nan, 700)):
        assert g.spot_problem(x, y), (x, y)
    for x, y in ((200, 700), (reach["x_max"] - 100, 700), (1500, 50), (1500, reach["y_max"] - 50)):
        assert g.spot_problem(x, y) is None, (x, y)


def test_planting_moving_and_removing():
    g = empty()
    basil = g.add("Basil", 1000, 700)
    tomato = g.add("Tomato", 1500, 700)
    assert basil != tomato
    g.plants[tomato].growth = 0.5
    g.move(tomato, 1600, 800)
    assert (g.plants[tomato].x, g.plants[tomato].y, g.plants[tomato].growth) == (1600, 800, 0.5)
    assert "basil" in refused(lambda: g.move(tomato, 1100, 700))
    assert g.plants[tomato].x == 1600                           # a refused move changes nothing
    assert "basil" in refused(lambda: g.add("Marigold", 1000, 750))
    refused(lambda: g.add("Triffid", 2000, 700))
    g.remove(basil)
    assert list(g.plants) == [tomato]
    assert g.add("Basil", 1000, 700) not in (tomato, basil)     # a number is never used twice
    for missing in (basil, 99, "x"):
        refused(lambda: g.remove(missing))
        refused(lambda: g.move(missing, 2000, 700))


def test_resizing_says_which_plants_no_longer_fit():
    g = Garden.ready_made("maynooth", GH1_MAP)
    small = Garden(length=3, width=1.5)
    too_far = [i for i, p in g.plants.items() if small.spot_problem(p.x, p.y)]
    assert g.resize(6, 3) == []
    lost = g.resize(3, 1.5)
    assert lost == too_far and 0 < len(lost) < 56
    assert (g.length, g.width, len(g.plants)) == (3, 1.5, 56 - len(lost))
    assert Garden.read(g.write()).write() == g.write()      # still a garden that can be opened
    for size in ((3.1, 1.5), (3, 9), ("3", 1.5), (None, None)):
        refused(lambda: g.resize(*size))
        assert (g.length, g.width) == (3, 1.5), size


def test_every_bed_has_a_tray_with_every_seed():
    for length, width in ((3, 1.5), (4.5, 2), (6, 3)):
        config = Garden(length=length, width=width).fit(CONFIG)
        seeding, reach = config["seeding"], config["robot"]["workspace"]
        assert set(seeding["seeds"]) == set(KINDS)
        rack = max(t["y"] for t in config["tools"].values())
        for kind, at in seeding["seeds"].items():
            assert rack + 180 < at["y"] < reach["y_max"] - 100 and at["x"] == 10, (width, kind, at)
        assert seeding["spacing_mm"] >= SPACING_MM


def test_a_sown_seed_is_younger_than_a_seedling():
    garden = Garden()
    index = garden.sow("Basil", 600, 600)
    assert garden.plants[index].growth == -0.1
    saved = garden.write({**garden.opening(), "growth": [-0.04]})
    assert Garden.read(saved).plants[1].growth == -0.04
    for impossible in (-0.11, 1.01):
        try:
            Garden.read(garden.write({**garden.opening(), "growth": [impossible]}))
        except GardenError:
            continue
        raise AssertionError(impossible)


def test_the_bed_can_be_full():
    g = Garden.ready_made("empty", GH1_MAP)
    g.length, g.width = 6, 3
    for i in range(MOST_PLANTS):
        g.add("Basil", 300 + 220 * (i % 20), 300 + 220 * (i // 20))
    assert str(MOST_PLANTS) in refused(lambda: g.add("Basil", 300, 2400))


def test_the_brain_sees_a_changed_map():
    os.environ["FARMBOT_STATE_DIR"] = str(STATE)
    g = empty()
    path = STATE / "active_map.yaml"
    g.save_map(path)
    assert intent_server.find_all_plants_in_garden() == []
    made = {kind: g.add(kind, 400 + 300 * i, 700) for i, kind in enumerate(KINDS)}
    g.save_map(path)
    for kind, index in made.items():
        for word in (KINDS[kind].label, KINDS[kind].label + "s"):
            found = intent_server.find_plants_by_species(word)
            assert [(p["index"], p["x"], p["y"]) for p in found] == [
                (index, g.plants[index].x, 700.0)], (word, found)
            assert found[0]["water_quantity"] == KINDS[kind].water_s
    g.remove(made["Basil"])
    g.save_map(path)
    assert intent_server.find_plants_by_species("basil") == []


def test_probe_reads_the_right_plant_at_the_closest_spacing():
    """The probe goes in beside the stem, towards the next plant along."""
    g = empty()
    mine = g.add("Basil", 1000, 700)
    g.add("Basil", 1210, 700)
    robot = VirtualFarmBot(StillWorld(1000 + PROBE_OFFSET_MM, 700), for_robot(g))
    assert robot._nearest_plant(250) == mine


def test_a_robot_with_no_plants():
    robot = VirtualFarmBot(StillWorld(1000, 700), for_robot(empty()))
    assert robot._nearest_plant(250) is None and robot.moisture == {}
    robot.mounted_tool, robot.pump_on = "watering_nozzle", True
    robot.update(0.01)                                          # waters bare soil
    robot.plant(3, {"name": "Basil", "x": 1000, "y": 700, "water_s": 2.0}, 0.5)
    for _ in range(50):
        robot.update(0.01)
    assert abs(robot.moisture[3] - 0.7) < 1e-9, robot.moisture
    robot.unplant(3)
    assert robot.moisture == {} and robot._nearest_plant(250) is None
    robot.update(0.01)


class StillWorld:
    """A robot body that stays where it is put."""

    def __init__(self, x: float, y: float):
        self._at = (x, y, 0.0)

    def position(self):
        return self._at

    def __getattr__(self, name):
        return lambda *args: None


if __name__ == "__main__":
    sys.exit(run_tests(globals(), sys.argv[1:]))
