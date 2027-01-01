"""Playing a visitor's garden end to end: plant, ask the robot, let days pass.

Real behaviour tree, real MuJoCo physics, simulated clock, no page and no AI.

    python demo/tests/test_play.py            # everything
    python demo/tests/test_play.py routine    # only tests with "routine" in the name
"""

from __future__ import annotations

import contextlib
import io
import json
import math
import sys
import tempfile
from pathlib import Path

import yaml

from _harness import GH1_CONFIG, GH1_MAP, REPO, run_tests

sys.path.insert(0, str(REPO / "demo" / "tools"))

from build_assets import write_demo_config  # noqa: E402
from test_session import reply  # noqa: E402

from growmate_demo import page  # noqa: E402
from growmate_demo.garden import KINDS, Garden, GardenError  # noqa: E402
from growmate_demo.play import GardenSession  # noqa: E402
from growmate_demo.scene import PARTS, garden_scene  # noqa: E402
from growmate_demo.season import DRY_BELOW  # noqa: E402
from growmate_demo.world_native import NativeWorld  # noqa: E402

FOLDER = Path(tempfile.mkdtemp(prefix="growmate_play_"))
CONFIG = FOLDER / "demo.yaml"
write_demo_config(GH1_CONFIG, CONFIG)
BASE = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
PARTS_JSON = json.loads(PARTS.read_text(encoding="utf-8"))["bodies"]
_rigs = 0


class Rig:
    """One visitor playing. ``text`` is a saved garden."""

    def __init__(self, name="salad", text=None, **settings):
        global _rigs
        _rigs += 1
        garden = Garden.read(text or page.ready_made(name, GH1_MAP))
        for key, value in settings.items():
            garden.set(key, value)
        world = NativeWorld(garden_scene(garden.fit(BASE), PARTS_JSON))
        with contextlib.redirect_stdout(io.StringIO()):
            self.s = GardenSession(world, FOLDER / str(_rigs), CONFIG, garden)
        count = self.s.robot.on_watered
        self.s.robot.on_watered = lambda index: (self.watered.append(index), count(index))
        self.mark()

    def mark(self):
        self._log = len(self.s.bridge.command_log)
        self.watered = []

    def ask(self, action, target=None, confirmed=True, **more):
        self.mark()
        return self.s.run(f"{action} {target or ''}", reply(action, target, **more), confirmed)

    def finish(self, started=None, seconds=1800):
        assert started is None or started["kind"] == "started", started
        for _ in range(seconds):
            self.s.advance(1.0)
            if not self.s.state()["running"]:
                return self.s.state()["result"]
        raise AssertionError(f"still running: {self.s.state()['task']}")

    def motion(self):
        commands = [r.command for r in self.s.bridge.command_log[self._log:]]
        return [c for c in commands if c[0] in "MHT" or c == "D_W_1"]

    def my(self):
        return self.s.state()["my"]

    def plants(self):
        return self.my()["plants"]

    def dry(self):
        return sorted(int(i) for i, p in self.plants().items() if p["dry"])

    def set(self, index, growth=None, moisture=None):
        if growth is not None:
            self.s.plot.plants[index].growth = growth
        if moisture is not None:
            self.s.robot.set_moisture(index, moisture)


# ---------- The robot in a visitor's garden ---------------------------------


def test_a_new_garden_has_something_to_do():
    my = Rig().my()
    assert len(my["plants"]) == 12 and (my["day"], my["weather"]) == (1, Rig().s.season.weather_on(1))
    assert 0 < sum(p["dry"] for p in my["plants"].values()) < 12


def test_water_the_dry_ones_waters_exactly_those():
    rig = Rig(day_s=300, weather="mild")
    dry = rig.dry()
    result = rig.finish(rig.ask("water_smart"))
    assert result["status"] == "success" and sorted(rig.watered) == dry, (result, rig.watered, dry)
    assert rig.dry() == [] and rig.my()["tally"]["waterings"] == len(dry)


def test_planting_then_asking_for_it_works():
    rig = Rig()
    assert rig.ask("water", "marigolds")["kind"] == "started" and "don't see any" in rig.finish()["say"]
    done = rig.s.edit("add", {"kind": "Marigold", "x": 2400, "y": 620})
    assert done["ok"] and rig.plants()[str(done["index"])]["label"] == "marigold"
    result = rig.finish(rig.ask("water", "marigolds"))
    assert result["status"] == "success" and rig.watered == [done["index"]], (result, rig.watered)
    assert "M 2400.0 620.0 0.0" in rig.motion()


def test_moving_and_removing_change_where_the_robot_goes():
    rig = Rig()
    tomatoes = [i for i, p in rig.s.plot.plants.items() if p.kind == "Tomato"]
    assert rig.s.edit("move", {"index": tomatoes[0], "x": 2400, "y": 700})["ok"]
    assert rig.s.edit("remove", {"index": tomatoes[1]})["ok"]
    rig.finish(rig.ask("water", "tomatoes"))
    assert rig.watered == [tomatoes[0]] and "M 2400.0 700.0 0.0" in rig.motion(), rig.motion()


def test_moves_beyond_a_small_bed_are_refused():
    rig = Rig()                         # 3 m long; the same move is fine on the full-size bed
    result = rig.finish(rig.ask("move", params={"x": 4000, "y": 500, "z": 0}))
    assert result["status"] == "failure" and rig.motion() == [], (result, rig.motion())
    assert rig.finish(rig.ask("move", params={"x": 2600, "y": 1200, "z": 0}))["status"] == "success"


def test_named_places_are_inside_a_small_bed():
    rig = Rig()
    for place in ("bed 2", "bed 3"):
        assert rig.finish(rig.ask("move", place))["status"] == "success", place


def test_an_empty_bed_answers_politely():
    rig = Rig("empty")
    for action, target in (("water_all", None), ("water_smart", None), ("water", "basil"),
                           ("check_sensor", "basil"), ("check_sensor", None)):
        answer = rig.ask(action, target)
        result = rig.finish(answer) if answer["kind"] == "started" else answer
        assert result["say"] and rig.motion() == [], (action, result, rig.motion())
    rig.s.advance(10)
    assert rig.my()["plants"] == {}
    assert rig.finish(rig.ask("go_home"))["status"] == "success"


# ---------- Changing things -------------------------------------------------


def test_edits_wait_for_the_robot():
    rig = Rig()
    before = rig.s.plot.write()
    rig.ask("water", "basil")
    rig.s.advance(5)
    for op, args in (("add", {"kind": "Basil", "x": 2400, "y": 620}), ("move", {"index": 1, "x": 2400, "y": 620}),
                     ("remove", {"index": 1}), ("harvest", {"index": 1}), ("undo", {})):
        answer = rig.s.edit(op, args)
        assert not answer["ok"] and "robot" in answer["why"], (op, answer)
    assert rig.s.plot.write() == before
    assert rig.s.edit("set", {"weather": "hot"})["ok"] and rig.my()["weather"] == "hot"     # no plan depends on it
    rig.finish()
    assert rig.s.edit("remove", {"index": 1})["ok"]


def test_nonsense_edits_are_refused():
    rig = Rig()
    before = rig.s.save()
    for op, args in (("add", {"kind": "Basil", "x": 9000, "y": 1}), ("add", {"kind": "Basil"}), ("add", {}),
                     ("add", {"kind": "Basil", "x": "a", "y": None}), ("move", {"index": 77, "x": 600, "y": 600}),
                     ("remove", {"index": "1"}), ("set", {"soil": "lava"}), ("set", {"plants": {}}), ("set", {"length": 6}),
                     ("harvest", {"index": 99}), ("explode", {}), ("find", {"index": 1})):
        answer = rig.s.edit(op, args)
        assert answer["ok"] is False and answer["why"], (op, args, answer)
    assert rig.s.save() == before


def test_a_spot_can_be_checked_before_planting():
    rig = Rig()
    before = rig.s.save()
    assert rig.s.spot_problem(2400, 620) is None
    assert "lettuce" in rig.s.spot_problem(650, 300) and rig.s.spot_problem(650, 300, 1) is None     # plant 1 is moving there
    assert rig.s.spot_problem(50, 300) and rig.s.save() == before


def test_a_garden_can_be_checked_before_opening():
    good = json.loads(page.check(Rig().s.share()))
    bad = json.loads(page.check("hello"))
    assert good == {"ok": True} and not bad["ok"] and bad["why"].endswith(".")


def test_harvest_needs_a_full_grown_plant():
    rig = Rig()
    rig.set(1, growth=0.99)
    assert not rig.s.edit("harvest", {"index": 1})["ok"] and "1" in rig.plants()
    rig.set(1, growth=1.0)
    assert rig.plants()["1"]["ready"] and rig.s.edit("harvest", {"index": 1})["ok"]
    assert "1" not in rig.plants() and rig.my()["tally"]["harvest"] == {"lettuce": 1}


def test_undo_brings_back_growth_and_moisture():
    rig = Rig()
    rig.set(1, growth=1.0, moisture=0.42)
    rig.set(2, growth=0.37, moisture=0.61)
    before = rig.s.save()
    assert not rig.my()["can_undo"] and not rig.s.edit("undo", {})["ok"]
    for op, args in (("harvest", {"index": 1}), ("remove", {"index": 2}), ("move", {"index": 3, "x": 2400, "y": 620}),
                     ("add", {"kind": "Basil", "x": 2400, "y": 300})):
        assert rig.s.edit(op, args)["ok"], op
    for _ in range(4):
        assert rig.my()["can_undo"] and rig.s.edit("undo", {})["ok"]
    now, then = json.loads(rig.s.save()), json.loads(before)
    assert sorted(now["plants"]) == sorted(then["plants"])
    assert now["progress"]["harvest"] == {} and rig.plants()["1"]["growth"] == 1.0
    assert (rig.s.robot.moisture[1], rig.s.robot.moisture[2], rig.plants()["2"]["growth"]) == (0.42, 0.61, 0.37)
    assert not rig.my()["can_undo"]


def test_resizing_keeps_what_fits_and_how_it_was_doing():
    rig = Rig("maynooth", weather="mild")
    rig.s.next_morning()
    rig.set(1, growth=0.77, moisture=0.66)
    first = rig.s.plot.plants[1]
    asked = json.loads(json.dumps(rig.s.resized(4.5, 2)))
    assert asked["lost"] and sum(asked["lost"].values()) == 56 - len(json.loads(asked["garden"])["plants"])
    assert len(rig.plants()) == 56                  # nothing has changed yet
    small = Rig(text=asked["garden"])
    assert (small.s.plot.length, small.s.plot.width, small.my()["day"]) == (4.5, 2, 2)
    kept = [i for i, p in small.s.plot.plants.items() if (p.x, p.y) == (first.x, first.y)]
    assert kept and (small.plants()[str(kept[0])]["growth"], small.s.robot.moisture[kept[0]]) == (0.77, 0.66)
    weeds = list(small.my()["weeds"].values())
    assert all(x <= small.my()["reach"][0] and y <= small.my()["reach"][1] for x, y in weeds)
    assert rig.s.resized(3.3, 2)["why"]


def test_every_size_of_bed_gets_watered():
    """The brain fetches the probe, then swaps it for the nozzle, at every size."""
    for length, width in ((3, 3), (6, 1.5), (4.5, 2)):
        garden = json.loads(Rig("empty").s.share())
        reach = Garden(length=length, width=width).workspace()
        x, y = reach["x_max"] - 100, reach["y_max"] - 50       # the far corner
        garden.update(length=length, width=width, plants=[["Basil", 200, 50], ["Tomato", x, y], ["Lettuce_little_gem", 200, y]])
        rig = Rig(text=json.dumps(garden), weather="mild", day_s=600)
        rig.set(2, moisture=0.1)
        result = rig.finish(rig.ask("water_smart"))
        assert result["status"] == "success" and 2 in rig.watered, (length, width, result)
        assert rig.dry() == []


# ---------- Weeds -----------------------------------------------------------


def weedy(*spots, **settings) -> Rig:
    """A salad bed with weeds at these spots (mm)."""
    rig = Rig(**{"weather": "mild", "day_s": 600, **settings})
    rig.s.season.weeds.clear()
    rig.s.season.carry_on(3, 0, spots)
    return rig


WEEDS = ((750, 460), (1500, 780), (2100, 200))


def test_clear_the_weeds_pulls_them_all_and_no_plants():
    rig = weedy(*WEEDS)
    before = {i: (p["x"], p["y"]) for i, p in rig.plants().items()}
    started = rig.ask("clear_weeds")
    assert started["understood"][0]["action"] == "clear_weeds"
    result = rig.finish(started)
    assert result["status"] == "success" and "can't tell" in result["say"], result
    assert rig.my()["weeds"] == {} and rig.my()["tally"]["weeds"] == 3
    assert {i: (p["x"], p["y"]) for i, p in rig.plants().items()} == before
    assert Rig(text=rig.s.save()).my()["tally"]["weeds"] == 3


def test_a_weeder_that_stops_above_the_soil_pulls_nothing():
    rig = weedy(*WEEDS)
    rig.s.garden.config["weeding"]["plunge_z"] = -150       # what the real robot used to do
    assert rig.finish(rig.ask("clear_weeds"))["status"] == "success"
    assert len(rig.my()["weeds"]) == 3


def test_only_the_weeder_pulls_weeds_and_only_close_by():
    rig = weedy(*WEEDS)
    rig.finish(rig.ask("check_sensor", "tomato"))           # the probe goes into the soil
    assert len(rig.my()["weeds"]) == 3
    rig.s.robot.on_weeding(750 + 61, 460)
    assert len(rig.my()["weeds"]) == 3
    rig.s.robot.on_weeding(750 + 59, 460)
    assert len(rig.my()["weeds"]) == 2


def test_stop_while_the_weeder_is_down_then_water():
    rig = weedy(*WEEDS)
    rig.ask("clear_weeds")
    for _ in range(6000):
        rig.s.advance(0.05)
        if rig.s.robot.mounted_tool == "weeder" and rig.s.robot.position()[2] < -400:
            break
    else:
        raise AssertionError("the weeder never went down")
    rig.s.stop()
    rig.s.advance(1)
    x, y, z = rig.s.robot.position()
    assert z < -300
    rig.s.reset()
    for _ in range(40):
        rig.s.advance(0.05)
        now = rig.s.robot.position()
        assert max(abs(now[0] - x), abs(now[1] - y)) < 2     # straight up, never through the soil
    assert now[2] > -2
    assert rig.finish(rig.ask("water_smart"))["status"] == "success" and rig.dry() == []


def sown(rig):
    return [p for p in rig.plants().values() if p["growth"] < 0]


def test_sowing_puts_seeds_at_free_spots():
    rig = Rig()
    before = rig.plants()
    result = rig.finish(rig.ask("sow_seeds", "three basil"))
    assert result["status"] == "success" and "sowing 3 basil seeds" in result["say"], result
    new = {i: p for i, p in rig.plants().items() if i not in before}
    assert [(p["kind"], p["growth"] < 0) for p in new.values()] == [("Basil", True)] * 3, new
    assert {i: p for i, p in rig.plants().items() if i in before}.keys() == before.keys()
    for i in new:
        assert rig.s.plot.spot_problem(new[i]["x"], new[i]["y"], moving=int(i)) is None
    # The brain sees them too, so they can be watered like any other plant.
    rig.ask("water", "basil")
    rig.finish()
    assert {int(i) for i in new} <= set(rig.watered)


def test_sown_seeds_come_up():
    rig = Rig(weather="mild")
    rig.finish(rig.ask("sow_seeds", "a tomato"))
    assert len(sown(rig)) == 1
    rig.s.next_morning()
    rig.s.advance(rig.s.plot.day_s / 2)
    assert sown(rig) == [] and len(rig.plants()) == 13


def test_seeds_are_kept_shared_and_taken_out_again():
    rig = Rig()
    rig.finish(rig.ask("sow_seeds", "two scallions"))
    saved = rig.s.save()
    assert len(Garden.read(rig.s.share()).plants) == 14
    for left in (13, 12):
        assert rig.s.edit("undo", {})["ok"]
        assert len(rig.plants()) == left
    assert rig.finish(rig.ask("water_smart"))["status"] == "success"
    assert len(sown(Rig(text=saved))) == 2


def test_every_size_of_bed_and_every_seed_can_be_sown():
    for length, width in ((3, 1.5), (4, 3), (6, 2)):
        rig = Rig("empty", length=length, width=width)
        rig.finish(rig.ask("sow_seeds", "lettuce, basil, spearmint, scallion, marigold, pepper and tomato"), 3600)
        assert sorted(p["kind"] for p in rig.plants().values()) == sorted(KINDS), (length, width, rig.plants())


def test_a_bed_that_holds_no_more_says_so():
    rig = Rig("empty", length=6, width=3)
    spots = [(x, y) for x in range(300, 5500, 300) for y in range(300, 2600, 300)]
    for x, y in spots[:78]:
        assert rig.s.edit("add", {"kind": "Basil", "x": x, "y": y})["ok"], (x, y)
    answer = rig.ask("sow_seeds", "three basil")
    assert answer["kind"] == "say" and "room for 2 more" in answer["say"] and rig.motion() == [], answer
    rig.finish(rig.ask("sow_seeds", "two basil"))
    answer = rig.ask("sow_seeds", "basil")
    assert answer["kind"] == "say" and "holds 80 plants" in answer["say"], answer


def test_stop_while_carrying_a_seed_then_water():
    rig = Rig()
    rig.ask("sow_seeds", "three basil")
    for _ in range(6000):
        rig.s.advance(0.05)
        if rig.s.robot.seed and rig.s.robot.position()[0] > 100:
            break
    else:
        raise AssertionError("it never carried a seed")
    rig.s.stop()
    rig.s.advance(1)
    rig.s.reset()
    rig.s.advance(2)
    assert len(rig.plants()) == 12 and not rig.s.robot.suction
    assert rig.finish(rig.ask("water_smart"))["status"] == "success"
    assert rig.finish(rig.ask("sow_seeds", "a basil"))["status"] == "success" and len(rig.plants()) == 13


def test_scan_reports_the_count_without_moving():
    for spots, words in (((), "no weeds"), (WEEDS[:1], "1 weed "), (WEEDS, "3 weeds ")):
        rig = weedy(*spots)
        answer = rig.ask("scan_weeds")
        assert answer["kind"] == "say" and words in answer["say"], answer
        assert rig.motion() == []


def test_weeding_with_no_weeds_says_so():
    rig = weedy()
    answer = rig.ask("clear_weeds")
    assert answer["kind"] == "say" and "no weeds" in answer["say"] and rig.motion() == []


def test_scan_then_water_does_both():
    rig = weedy(*WEEDS)
    rig.mark()
    both = json.dumps({"intents": [json.loads(reply(a))["intents"][0] for a in ("scan_weeds", "water_smart")]})
    result = rig.finish(rig.s.run("scan for weeds then water the dry ones", both, True))
    assert "3 weeds" in result["say"] and rig.dry() == [], result


def test_photos_work_here_too():
    rig = weedy(*WEEDS)
    assert "lettuce" in rig.finish(rig.ask("photo", "lettuce"))["say"]
    assert rig.s.state()["photo"]["of"] == "plant"
    assert rig.finish(rig.ask("panorama"))["status"] == "success" and rig.s.state()["photo"]["of"] == "bed"
    answer = rig.ask("label_plants")
    assert answer["kind"] == "say" and "map" in answer["say"] and rig.motion() == []


def test_every_size_of_bed_can_be_photographed():
    for length, width in ((3, 1.5), (4.5, 3), (6, 2)):
        rig = Rig("empty", length=length, width=width)
        assert rig.finish(rig.ask("panorama"))["status"] == "success", (length, width)


def test_a_moisture_check_lists_the_dry_ones():
    rig = Rig(weather="mild", day_s=600)
    dry = rig.dry()
    say = rig.finish(rig.ask("check_moisture"))["say"]
    assert dry and "all 12 plants" in say, say
    for index in dry:
        assert KINDS[rig.s.plot.plants[index].kind].label in say, say
    empty = Rig("empty")
    answer = empty.ask("check_moisture")
    assert answer["kind"] == "say" and "Nothing is planted" in answer["say"] and empty.motion() == []


def test_undo_never_puts_a_plant_on_a_weed():
    rig = Rig("salad", weather="mild")
    there = rig.plants()["1"]
    for op, args in (("remove", {"index": 1}), ("move", {"index": 1, "x": there["x"] + 20, "y": there["y"]})):
        assert rig.s.edit(op, args)["ok"], op
        rig.s.season.weeds[900] = (there["x"] - 90, there["y"])
        before = rig.my()["plants"]
        undone = rig.s.edit("undo", {})
        assert not undone["ok"] and "weed" in undone["why"], (op, undone)
        assert rig.my()["plants"] == before
        del rig.s.season.weeds[900]
        assert rig.my()["can_undo"] and rig.s.edit("undo", {})["ok"], "it works once the weed has gone"
        assert rig.plants()["1"]["x"] == there["x"]


def test_the_care_report_matches_the_garden():
    rig = weedy(*WEEDS, weather="hot")
    for index in rig.s.plot.plants:
        rig.set(index, growth=0.5, moisture=0.9)
    assert rig.s.care_report() == "Day 3, and it's hot. Nothing needs water. There are 3 weeds."
    tomatoes = [i for i, p in rig.s.plot.plants.items() if p.kind == "Tomato"]
    for index in tomatoes:
        rig.set(index, moisture=0.1)
    rig.set(1, growth=1)
    assert rig.s.hear("How is my garden doing?")["say"] == (
        "Day 3, and it's hot. 2 tomatoes need water. 1 lettuce is ready to pick. There are 3 weeds.")
    assert "planted" in Rig("empty").s.care_report()


def test_it_knows_its_own_seeds_and_plants():
    rig = Rig("salad")
    seeds = rig.s.hear("What seeds do you have?")["say"]
    assert all(kind.label in seeds for kind in KINDS.values()), seeds
    assert "sow" in rig.s.hear("What can you do?")["say"] and "My garden" not in rig.s.hear("What can you do?")["say"]
    assert str(len(rig.plants())) in rig.s.hear("What plants do I have?")["say"]
    assert "Nothing is planted" in Rig("empty").s.hear("What is growing?")["say"]


def test_ready_made_beds_start_with_two_weeds():
    for name in ("salad", "maynooth"):
        rig = Rig(name)
        assert len(rig.my()["weeds"]) == 2, name
        for x, y in rig.my()["weeds"].values():
            assert all(math.hypot(p["x"] - x, p["y"] - y) >= 130 for p in rig.plants().values()), name
        assert rig.finish(rig.ask("clear_weeds"))["status"] == "success" and not rig.my()["weeds"]
    assert not Rig("empty").my()["weeds"]


def test_nothing_is_planted_on_a_weed():
    rig = weedy((2400, 600))
    assert "weed" in rig.s.spot_problem(2450, 650)
    before = rig.s.save()
    assert "weed" in rig.s.edit("add", {"kind": "Basil", "x": 2450, "y": 650})["why"]
    assert "weed" in rig.s.edit("move", {"index": 1, "x": 2450, "y": 650})["why"]
    assert rig.s.save() == before


def test_the_weed_list_stays_in_the_games_own_folder():
    theirs = REPO / "src" / "camera_handler" / "camera_handler" / "config" / "other_plants.yaml"
    before = theirs.read_bytes() if theirs.exists() else None
    rig = weedy(*WEEDS)
    rig.finish(rig.ask("clear_weeds"))
    assert (theirs.read_bytes() if theirs.exists() else None) == before


# ---------- Days ------------------------------------------------------------


def test_pausing_stops_the_days_but_not_the_robot():
    rig = Rig(day_s=60)
    rig.s.pause(True)
    started = rig.ask("go_home")
    rig.s.advance(90)
    assert (rig.my()["day"], rig.my()["paused"]) == (1, True) and rig.finish(started)["status"] == "success"
    rig.s.pause(False)
    rig.s.advance(61)
    assert rig.my()["day"] == 2


def test_next_morning_waits_for_the_robot():
    rig = Rig(weather="mild")
    assert rig.s.next_morning()["ok"] and rig.my()["day"] == 2
    rig.ask("water", "basil")
    rig.s.advance(3)
    answer = rig.s.next_morning()
    assert not answer["ok"] and "robot" in answer["why"] and rig.my()["day"] == 2


def test_the_morning_routine_runs_by_itself():
    for routine, waters in (("dry", "dry"), ("all", "everything")):
        rig = Rig(routine=routine, weather="mild", day_s=300)
        dry, everyone = rig.dry(), sorted(rig.s.plot.plants)
        rig.mark()
        rig.s.next_morning()
        assert rig.s.state()["running"] and rig.my()["note"]["text"], rig.my()["note"]
        assert rig.finish()["status"] == "success"
        want = everyone if waters == "everything" else dry
        assert set(rig.watered) >= set(want) and len(rig.watered) == len(set(rig.watered)), (routine, rig.watered, want)
        assert rig.motion()[-1] == "H_0"


def test_the_routine_is_skipped_when_the_robot_cant():
    rig = Rig(routine="all", day_s=60)
    rig.s.stop()
    rig.s.next_morning()
    assert not rig.s.state()["running"] and "stopped" in rig.my()["note"]["text"], rig.my()["note"]
    rig.s.reset()
    rig.s.advance(5)
    rig.s.next_morning()
    assert rig.s.state()["running"]
    rig.s.advance(62)                   # still watering when the next day starts
    assert rig.my()["day"] == 4 and rig.s.state()["running"] and "busy" in rig.my()["note"]["text"], rig.my()["note"]


def test_a_routine_in_an_empty_bed_is_quiet():
    rig = Rig("empty", routine="all")
    rig.s.next_morning()
    assert not rig.s.state()["running"] and rig.my()["note"] is None


# ---------- Saving ----------------------------------------------------------


def test_save_and_open_carries_on_the_same_day():
    rig = Rig(weather="changing", day_s=60)
    for _ in range(3):
        rig.s.next_morning()
    rig.s.advance(20)
    rig.set(4, growth=1.0)
    rig.s.edit("harvest", {"index": 4})
    saved = rig.s.save()
    again = Rig(text=saved)
    assert again.s.save() == saved
    a, b = rig.my(), again.my()
    assert (a["day"], a["hour"], a["tally"]) == (b["day"], b["hour"], b["tally"]) and a["day"] == 4
    assert [p["growth"] for p in a["plants"].values()] == [p["growth"] for p in b["plants"].values()]
    for r in (rig, again):
        r.s.next_morning()
    assert sorted(map(tuple, rig.my()["weeds"].values())) == sorted(map(tuple, again.my()["weeds"].values()))


def test_sharing_gives_the_layout_only():
    rig = Rig()
    rig.s.next_morning()
    shared = json.loads(rig.s.share())
    assert "progress" not in shared and len(shared["plants"]) == 12
    fresh = Rig(text=rig.s.share())
    assert fresh.my()["day"] == 1 and all(p["growth"] == 0 for p in fresh.plants().values())
    assert 0 < len(fresh.dry()) < 12


def test_broken_progress_is_refused():
    good = json.loads(Rig().s.save())
    n = len(good["plants"])
    for name, value in (("growth", [0.5]), ("growth", [2] * n), ("growth", ["a"] * n), ("growth", [math.nan] * n),
                        ("moisture", None), ("moisture", [-1] * n), ("day", 0), ("day", 1.5), ("day", 10**9), ("tick", 240),
                        ("tick", -1), ("weeds", [[1e9, 5]]), ("weeds", [[700, 700]] * 13), ("weeds", "x"), ("weeds", [[700]]),
                        ("harvest", {"<b>": 1}), ("harvest", {"basil": -1}), ("harvest", []), ("waterings", "many")):
        text = json.dumps({**good, "progress": {**good["progress"], name: value}})
        try:
            Garden.read(text)
        except GardenError:
            continue
        raise AssertionError(f"accepted {name} = {str(value)[:40]}")
    for progress in ([], 7, {}, "x"):
        try:
            Garden.read(json.dumps({**good, "progress": progress}))
        except GardenError:
            continue
        raise AssertionError(f"accepted progress = {progress!r}")


# ---------- Is it a fair game? ----------------------------------------------


def _play_with_routine(name: str, days: int) -> dict:
    """Let the robot look after a ready-made garden. Mild weather, loam.

    A plant that dries out just after the robot checked it waits for the next
    morning's job, so a dry spell can last a day plus the length of a job."""
    rig = Rig(name, routine="dry", weather="mild")
    busy = seconds = 0
    dry_for = dict.fromkeys(rig.s.plot.plants, 0.0)
    worst = 0.0
    rig.finish(rig.ask("clear_weeds"))      # the routine only waters; these would slow the plants
    rig.s.next_morning()
    for _ in range(days * rig.s.plot.day_s):
        rig.s.advance(1.0)
        seconds += 1
        busy += rig.s._root is not None
        for i, m in rig.s.robot.moisture.items():
            dry_for[i] = dry_for[i] + 1 if m <= DRY_BELOW else 0.0
            worst = max(worst, dry_for[i])
    return {"busy": busy / seconds, "driest_spell_days": worst / rig.s.plot.day_s,
            "grown": min(p.growth for p in rig.s.plot.plants.values()), "day": rig.s.season.day}


def test_routine_keeps_the_salad_bed_healthy():
    got = _play_with_routine("salad", 12)
    print(f"    {got}")
    assert got["driest_spell_days"] <= 1.35 and got["busy"] < 0.5 and got["grown"] == 1.0, got


def test_routine_keeps_the_maynooth_garden_healthy():
    got = _play_with_routine("maynooth", 4)
    print(f"    {got}")
    assert got["driest_spell_days"] <= 1.35 and got["busy"] < 0.5, got


if __name__ == "__main__":
    sys.exit(run_tests(globals(), sys.argv[1:]))
