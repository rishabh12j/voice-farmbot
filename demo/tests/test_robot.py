"""The virtual FarmBot must behave like the real one as far as the brain can tell.

    python demo/tests/test_robot.py
"""

from __future__ import annotations

import contextlib
import io
import math
import sys
import time as real_time
from types import SimpleNamespace

from _harness import GH1_CONFIG, GH1_MAP, run_tests

import py_trees  # noqa: E402

from growmate_demo.bridge import DemoBridge  # noqa: E402
from growmate_demo.clock import SimClock  # noqa: E402
from growmate_demo.robot import VirtualFarmBot  # noqa: E402
from growmate_demo.scene import build_scene  # noqa: E402
from growmate_demo.world_native import NativeWorld  # noqa: E402
from growmate_pi.bt.action_nodes import EnsureTool, MoveTo  # noqa: E402
from growmate_pi.tool_state import get_tool_state  # noqa: E402

XML, GARDEN = build_scene(GH1_MAP, GH1_CONFIG)
CLOCK = SimClock()
CLOCK.install()
DT = 0.01


def rig(pace="demo"):
    world = NativeWorld(XML)
    robot = VirtualFarmBot(world, GARDEN)
    robot.pace = pace
    with contextlib.redirect_stdout(io.StringIO()):
        bridge = DemoBridge(robot)
    get_tool_state().clear()

    def run(seconds, until=None):
        for i in range(round(seconds / DT)):
            if until is not None and until():
                return i * DT
            CLOCK.advance(DT)
            robot.update(DT)
        assert until is None, f"still waiting after {seconds} s"
        return seconds

    def do(command, seconds=120):
        """Publish and wait for the robot to go quiet."""
        assert bridge.publish(command).status == "simulated", command
        return run(seconds, until=lambda: robot.idle)

    return SimpleNamespace(world=world, robot=robot, bridge=bridge, run=run, do=do)


def where(r):
    p = r.bridge.position()
    return (p["x"], p["y"], p["z"])


def plant(index):
    return GARDEN["plants"][index]


def tick(r, node, seconds):
    """Tick one brain node at 10 Hz, as the session will."""
    for _ in range(round(seconds / 0.1)):
        node.tick_once()
        if node.status != py_trees.common.Status.RUNNING:
            return node.status
        r.run(0.1)
    return node.status


def test_move_takes_time_and_arrives():
    r = rig()
    r.bridge.publish("M 2000 1000 0")
    assert r.bridge.completion_count() == 0, "finished inside publish()"
    r.run(0.1)
    assert r.bridge.is_busy()
    r.run(10)
    assert math.dist(where(r), (2000, 1000, 0)) < 1
    assert r.bridge.completion_count() == 1 and not r.bridge.is_busy()
    assert math.dist(r.world.position(), where(r)) < 0.1, "reported position is not the real one"


def test_changing_pace_takes_effect_in_the_middle_of_a_move():
    r = rig("real")
    r.bridge.publish("M 2500 0 0")
    r.run(3)
    for pace, slowest, fastest in [("demo", 800, 1050), ("real", 60, 130)]:
        before = r.world.position()[0]
        r.robot.pace = pace
        for _ in range(10):
            last = r.world.position()[0]
            r.run(0.1)
            assert r.world.position()[0] >= last - 0.5, f"went backwards after switching to {pace}"
        assert slowest < r.world.position()[0] - before < fastest, (pace, before, r.world.position()[0])
    r.run(30)
    assert math.dist(where(r), (2500, 0, 0)) < 1 and r.bridge.completion_count() == 1


def test_longest_move_beats_the_brains_timeout_at_real_pace():
    r = rig("real")
    assert 60 < r.do("M 5691.2 2734 0") < 90   # MOVE_TIMEOUT_S


def test_mount_and_pin():
    r = rig()
    r.bridge.publish("D_C")
    r.run(1)
    assert r.bridge.last_reading(63)[0] == 1
    r.do("T_2_1")
    assert r.robot.mounted_tool == "watering_nozzle"
    r.do("D_C")
    assert r.bridge.last_reading(63)[0] == 0


def test_tool_follows_the_head_and_goes_back_in_its_slot():
    r = rig()
    slot = GARDEN["tools"]["watering_nozzle"]
    r.do("T_2_1")
    r.bridge.publish("M 3000 500 0")
    worst = 0.0
    while not r.robot.idle:
        r.run(0.05)
        worst = max(worst, math.dist(r.world.body_position("watering_nozzle"), r.world.position()))
    assert worst < 2, f"nozzle drifted {worst:.2f} mm from the head"
    r.do("T_2_2")
    assert r.robot.mounted_tool is None
    r.do("M 1000 1000 0")
    home = (slot["x"], slot["y"], slot["z"])
    assert math.dist(r.world.body_position("watering_nozzle"), home) < 1


def test_mounting_over_another_tool_is_an_error():
    r = rig()
    r.do("T_2_1")
    errors = r.bridge.error_count()
    r.do("T_1_1")
    assert r.bridge.error_count() == errors + 1 and r.robot.mounted_tool == "watering_nozzle"


def read_soil(r, index, z, offset=100):
    p = plant(index)
    r.do(f"M {p['x'] + offset} {p['y']} 0")
    r.do(f"M {p['x'] + offset} {p['y']} {z}")
    before = CLOCK.now
    r.do("D_S_C")
    value, _ = r.bridge.last_reading(59, newer_than=before)
    r.do(f"M {p['x'] + offset} {p['y']} 0")
    return value


def test_soil_needs_probe_in_soil():
    r = rig()
    assert read_soil(r, 13, -435) == 1022, "read soil with no probe on"
    r.do("T_1_1")
    assert read_soil(r, 13, 0) == 1022
    assert read_soil(r, 13, -435) == 451   # dry
    assert read_soil(r, 12, -435) == 250   # wet
    # Soil with no plant near it is just dry bed, not air.
    r.do("M 100 1400 -435")
    r.do("D_S_C")
    assert r.bridge.last_reading(59)[0] == 451


def test_watering_wets_only_the_plant_below():
    r = rig()
    p = plant(13)
    before = dict(r.robot.moisture)

    def pulse():
        r.do("D_W_1")
        r.run(p["water_s"])
        r.do("D_W_0")

    r.do(f"M {p['x']} {p['y']} 0")
    pulse()
    assert r.robot.moisture == before, "watered without the nozzle"
    r.do("T_2_1")
    r.do(f"M {p['x']} {p['y']} 0")
    pulse()
    changed = {i for i in before if r.robot.moisture[i] != before[i]}
    assert changed == {13}, changed
    assert 0.88 < r.robot.moisture[13] <= 1.0, r.robot.moisture[13]
    pulse()
    assert r.robot.moisture[13] <= 1.0


SEEDS = {"Basil": (10.0, 2350.0, -285.04), "Tomato": (10.0, 2380.0, -285.04)}
SPOT = (1000.0, 700.0)


def sower():
    """A robot with the seeder on and two kinds of seed in reach."""
    r = rig()
    r.robot._garden = {**GARDEN, "seeds": SEEDS}
    r.sown = []
    r.robot.on_sown = lambda *seed: r.sown.append(seed)
    r.do("T_3_1")
    return r


def fetch_and_sow(r, tray=SEEDS["Basil"], spot=SPOT, depth=-415):
    for command in (f"M {tray[0]} {tray[1]} 0", "D_V_1", f"M {tray[0]} {tray[1]} {tray[2]}", f"M {tray[0]} {tray[1]} 0",
                    f"M {spot[0]} {spot[1]} 0", f"M {spot[0]} {spot[1]} {depth}", "D_V_0"):
        r.do(command)


def to_map(r, kind="Basil", spot=SPOT):
    r.do(f"P_1 {spot[0]} {spot[1]} 0.0 50.0 30.0 2.0 100.0 {kind} Seedling")


def test_suction_carries_a_seed_to_where_it_ends():
    r = sower()
    fetch_and_sow(r)
    assert r.robot.seed is None and r.sown == []        # in the soil, not on the map yet
    to_map(r)
    assert r.sown == [("Basil", *SPOT)], r.sown
    to_map(r)                                           # there is only the one seed
    assert len(r.sown) == 1


def test_no_seed_no_plant():
    """Wherever the sowing goes wrong, nothing comes up."""
    for why, how in {
        "suction away from the tray": dict(tray=(300.0, 2350.0, -285.04)),
        "needle above the tray": dict(tray=(10.0, 2350.0, -200.0)),
        "let go above the soil": dict(depth=-300),
    }.items():
        r = sower()
        fetch_and_sow(r, **how)
        to_map(r)
        assert r.sown == [], why
    r = sower()
    r.do("T_3_2")
    r.do("T_2_1")           # the nozzle has no needle
    fetch_and_sow(r)
    to_map(r)
    assert r.sown == []


def test_a_stop_drops_the_seed_and_the_suction():
    r = sower()
    for command in ("M 10 2350 0", "D_V_1", "M 10 2350 -285.04", "M 10 2350 0"):
        r.do(command)
    assert r.robot.seed == "Basil" and r.robot.suction
    r.bridge.publish("e")
    assert r.robot.seed is None and not r.robot.suction
    r.bridge.publish("E")
    r.do(f"M {SPOT[0]} {SPOT[1]} -415")
    to_map(r)
    assert r.sown == []


def test_estop_mid_move():
    r = rig()
    r.do("T_2_1")
    r.do("D_W_1")
    r.bridge.publish("M 5000 500 0")
    r.bridge.publish("M 100 100 0")
    r.run(1.5)
    assert r.world.speed() > 500, "test is not mid-move"
    done, errors = r.bridge.completion_count(), r.bridge.error_count()
    at = r.world.position()
    r.bridge.emergency_stop()
    assert not r.robot.pump_on
    r.run(3)
    assert math.dist(r.world.position(), at) < 50 and r.world.speed() < 1
    assert r.robot.idle and not r.bridge.is_busy()
    # Busy drops on a stop, so the brain needs the error report to know the
    # move did not finish.
    assert (r.bridge.completion_count(), r.bridge.error_count()) == (done + 1, errors + 1)
    r.bridge.publish("M 100 100 0")
    r.bridge.publish("D_W_1")
    r.run(3)
    assert math.dist(r.world.position(), at) < 50 and not r.robot.pump_on
    r.bridge.reset_emergency_stop()
    r.do("M 100 100 0")
    assert math.dist(where(r), (100, 100, 0)) < 1


def test_unknown_command_is_error():
    r = rig()
    for bad in ("Z_9", "", "M 1 2", "M a b c", "M nan 0 0", "T_9_1", "I_9"):
        assert r.bridge.publish(bad).status == "error", bad
    r.run(1)
    assert r.world.position()[0] == 0 or abs(r.world.position()[0]) < 0.1
    assert r.bridge.completion_count() == 0


def test_out_of_reach_is_an_error_and_does_not_move():
    """The brain's bounds check comes first; this is the firmware's own limit."""
    r = rig()
    r.do("M 99999 0 0")
    assert r.bridge.error_count() == 1 and math.dist(r.world.position(), (0, 0, 0)) < 1


def test_brain_swaps_tools():
    r = rig()
    tools = {n: t["index"] for n, t in GARDEN["tools"].items()}
    for want in ("watering_nozzle", "soil_sensor"):
        node = EnsureTool(r.bridge, want, tools)
        assert tick(r, node, 60) == py_trees.common.Status.SUCCESS, node.feedback_message
        assert r.robot.mounted_tool == want and r.robot.idle


def test_brain_swaps_tools_in_time_at_real_pace_from_the_far_corner():
    r = rig("real")
    tools = {n: t["index"] for n, t in GARDEN["tools"].items()}
    r.robot.pace = "demo"
    assert tick(r, EnsureTool(r.bridge, "soil_sensor", tools), 60) == py_trees.common.Status.SUCCESS
    r.do("M 5691 0 0")
    r.robot.pace = "real"
    node = EnsureTool(r.bridge, "watering_nozzle", tools)
    assert tick(r, node, 130) == py_trees.common.Status.SUCCESS, node.feedback_message


def test_clock_only_moves_when_advanced():
    """A hidden tab stops the simulation but not the visitor's clock. The move
    must still be running when they come back, not timed out."""
    r = rig()
    node = MoveTo(r.bridge, x=4000, y=500, z=0, verify=True, check_mm=5)
    node.tick_once()
    r.run(0.5)
    before, saved = CLOCK.now, real_time.monotonic
    real_time.monotonic = lambda: saved() + 200
    try:
        node.tick_once()
        assert node.status == py_trees.common.Status.RUNNING, node.feedback_message
        assert CLOCK.now == before
        assert tick(r, node, 20) == py_trees.common.Status.SUCCESS, node.feedback_message
    finally:
        real_time.monotonic = saved


if __name__ == "__main__":
    sys.exit(run_tests(globals()))
