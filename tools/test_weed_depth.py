"""Weeding contract test: how deep the weeder goes, and what the robot claims.

``clear_weeds`` used to lower the weeder to a fixed z=-150, which by gh1's soil
calibration (probe at z=-435) stops well above the soil, and then said
"Cleared 4 weeds". Now the depth is measured per greenhouse
(``weeding.plunge_z``), a garden without one refuses, and the robot only says
what it can know: where the weeder went, not whether a weed came out.

A weeder that does reach the soil stays there after a stop. The next job must
lift it straight up before anything moves sideways.

Run (no ROS, no robot, no LLM):

    PYTHONPATH=src python tools/test_weed_depth.py
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import get_args

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "tools")]

_STATE = Path(tempfile.mkdtemp(prefix="growmate_weeds_"))
shutil.copy(REPO / "tools" / "maps" / "gh1.yaml", _STATE / "active_map.yaml")
os.environ["FARMBOT_STATE_DIR"] = str(_STATE)

import calibrate_tools  # noqa: E402
from growmate_pi import intent_server  # noqa: E402
from growmate_pi.bt import builder  # noqa: E402
from growmate_pi.bt.action_nodes import EnsureTool, MoveTo, StowTool  # noqa: E402
from growmate_pi.bt.builder import build_subtree, build_tree  # noqa: E402
from growmate_pi.bt.condition_nodes import CheckAvailable, CheckBounds  # noqa: E402
from growmate_pi.bt.executor import execute_tree, read_tts_text  # noqa: E402
from growmate_pi.event_log import EventLog  # noqa: E402
from growmate_pi.farmbot_ros2_bridge import FarmBotROS2Bridge  # noqa: E402
from growmate_pi.garden_config import GardenConfig  # noqa: E402
from growmate_pi.schemas import Action, Intent  # noqa: E402
from growmate_pi.tool_state import get_tool_state  # noqa: E402

builder._ANNOUNCE_PAUSE_S = 0.0     # nothing here listens to the announcement

CONFIGS = REPO / "src" / "growmate_pi" / "config"
WEEDS = [{"x": 1000.0, "y": 500.0, "radius": 12.0}, {"x": 1400.0, "y": 900.0, "radius": 8.0}]
LOW = {"x": 2000.0, "y": 700.0, "z": -445.0}


def garden(name: str = "gh1.yaml", **weeding) -> GardenConfig:
    """A greenhouse's real config, with extra ``weeding:`` settings."""
    if not weeding:
        return GardenConfig(CONFIGS / name)
    data = yaml.safe_load((CONFIGS / name).read_text(encoding="utf-8"))
    data["weeding"] = weeding
    path = _STATE / f"cfg_{len(list(_STATE.glob('cfg_*')))}.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return GardenConfig(path)


def quiet_bridge() -> FarmBotROS2Bridge:
    with contextlib.redirect_stdout(io.StringIO()):
        return FarmBotROS2Bridge(ros2_enabled=False)


class Ran:
    """One request on a fresh simulated robot."""

    def __init__(self, g: GardenConfig, *intents: Intent, weeds=(), at=None, tool=None):
        bridge = quiet_bridge()
        if at:
            bridge._on_uart(type("Line", (), {"data": f"R82 X{at['x']} Y{at['y']} Z{at['z']}"})())
            assert bridge.position() == at, bridge.position()
        get_tool_state().set(tool) if tool else get_tool_state().clear()
        intent_server.find_weeds = lambda: [dict(w) for w in weeds]
        intent_server._event_log = EventLog(":memory:")
        with contextlib.redirect_stdout(io.StringIO()):
            root = build_tree(bridge, g, list(intents))
            self.leaves = [n for n in root.iterate() if not n.children]
            self.result = execute_tree(root, tick_hz=50)
        self.status = self.result.status
        self.said = read_tts_text()
        self.commands = [r.command for r in bridge.command_log]
        self.moves = [tuple(float(v) for v in c.split()[1:]) for c in self.commands if c.startswith("M ")]
        self.events = intent_server._event_log.recent(limit=50)


def weed(g: GardenConfig, **how) -> Ran:
    # The weeder is on already unless a test says otherwise; fetching it is slow.
    return Ran(g, Intent(action="clear_weeds", response="Clearing the weeds."),
               **{"weeds": WEEDS, "tool": "weeder", **how})


def unguarded(nodes) -> list:
    """Moves with no CheckBounds on the same spot since the move before."""
    bad, seen = [], set()
    for n in nodes:
        if isinstance(n, CheckBounds):
            seen.add(n._static)
        elif isinstance(n, MoveTo):
            if n._static not in seen:
                bad.append(n.name)
            seen = set()
    return bad


def shape(root) -> list:
    return [(type(n).__name__, n.name, getattr(n, "_static", None), getattr(n, "_cmd", None))
            for n in root.iterate() if "BeginTask" not in n.name]


# ---------- How deep ------------------------------------------------------------


def test_no_depth_means_no_weeding():
    for name in ("gh1.yaml", "farmbotdev.yaml", "farmbot.yaml"):
        g = garden(name)
        assert g.weed_plunge_z() is None, name
        ran = weed(g, tool=None)
        assert ran.status == "success" and ran.commands == [], (name, ran.status, ran.commands)
        assert "how deep" in ran.said and "haven't tried" in ran.said, ran.said


def test_one_weed_is_a_weed():
    for count, label in ((1, "Clearing 1 weed"), (2, "Clearing 2 weeds")):
        g = garden(plunge_z=-445)
        intent_server.find_weeds = lambda: WEEDS[:count]
        root = build_tree(quiet_bridge(), g, [Intent(action="clear_weeds", response="")])
        assert [n._label for n in root.iterate() if n.name.startswith("BeginTask")] == [label]


def test_no_weeds_still_asks_for_a_scan():
    for g in (garden(), garden(plunge_z=-445)):
        ran = weed(g, weeds=[])
        assert ran.commands == [] and ran.said == (
            "I don't have any weeds on record yet — say 'scan for weeds' first, then ask me to clear them."), ran.said


def test_it_goes_to_the_measured_depth():
    g = garden(plunge_z=-445)
    assert g.weed_plunge_z() == -445.0
    ran = weed(g, tool=None)
    assert ran.status == "success", ran.result
    assert ran.commands[0] == "T_4_1", ran.commands      # fetched first
    assert ran.moves == [(w["x"], w["y"], z) for w in WEEDS for z in (0.0, -445.0, 0.0)], ran.moves
    assert unguarded(ran.leaves) == []


def test_a_depth_outside_the_limits_is_refused():
    ran = weed(garden(plunge_z=-600))
    assert ran.status == "failure", ran.status
    assert ran.moves == [(WEEDS[0]["x"], WEEDS[0]["y"], 0.0)], ran.moves


def test_there_is_no_fallback_depth():
    from growmate_pi.bt import action_nodes
    assert not hasattr(action_nodes, "WEED_PLUNGE_Z")


# ---------- What it claims ------------------------------------------------------


def test_it_never_says_cleared():
    ran = weed(garden(plunge_z=-445))
    assert "cleared" not in ran.said.lower(), ran.said
    assert "ran the weeder over 2 weed spots" in ran.said and "can't tell" in ran.said, ran.said
    assert {e["event_type"] for e in ran.events} == {"weeder_pass"}, ran.events


def test_one_weed_reads_well():
    assert "over 1 weed spot." in weed(garden(plunge_z=-445), weeds=WEEDS[:1]).said


# ---------- After a stop --------------------------------------------------------


def test_next_command_lifts_first_after_a_stop():
    for intent in (Intent(action="water", target="spearmint"), Intent(action="go_home"),
                   Intent(action="panorama"), Intent(action="check_moisture"),
                   Intent(action="check_sensor", target="basil"), Intent(action="move", target="basil")):
        probe = intent.action == "check_sensor"     # the other tool that goes into the soil
        ran = Ran(garden(), intent, at=LOW, tool="soil_sensor" if probe else "weeder")
        moving = [c for c in ran.commands if c.startswith(("M ", "T_", "H_", "P_", "I_"))]
        assert moving[0] == "M 2000.0 700.0 0.0" and len(moving) > 1, (intent.action, moving[:3])
        assert ran.status == "success", (intent.action, ran.result)
        lift = next(i for i, n in enumerate(ran.leaves) if isinstance(n, MoveTo))
        assert any(isinstance(n, CheckAvailable) for n in ran.leaves[:lift])
        assert unguarded(ran.leaves[:lift + 1]) == []


def test_changing_tools_also_lifts_first():
    for intent in (Intent(action="mount_tool", target="nozzle"), Intent(action="stow_tool")):
        bridge = quiet_bridge()
        bridge._pos_x, bridge._pos_y, bridge._pos_z = LOW["x"], LOW["y"], LOW["z"]
        get_tool_state().set("weeder")
        nodes = [n for n in build_tree(bridge, garden(), [intent]).iterate() if not n.children]
        first = next(n for n in nodes if isinstance(n, (MoveTo, EnsureTool, StowTool)))
        assert isinstance(first, MoveTo) and first._static == (2000.0, 700.0, 0.0), (intent.action, first.name)


def test_weeding_again_also_lifts_first():
    assert weed(garden(plunge_z=-445), at=LOW, tool="weeder").moves[0] == (2000.0, 700.0, 0.0)


def test_it_lifts_once_for_several_jobs():
    ran = Ran(garden(), Intent(action="light_on"), Intent(action="move", target="basil"), Intent(action="go_home"), at=LOW)
    assert ran.commands.count("M 2000.0 700.0 0.0") == 1, ran.commands


def test_a_reading_just_off_the_bed_does_not_block_the_lift():
    ran = Ran(garden(), Intent(action="go_home"), at={"x": -0.4, "y": 2734.3, "z": -445.0})
    assert ran.moves[0] == (0.0, 2734.0, 0.0) and ran.status == "success", (ran.moves, ran.status)


def test_it_stays_put_when_lifting_would_be_wrong():
    still = [Intent(action="light_on"), Intent(action="scan_weeds"), Intent(action="photo"),
             Intent(action="general_question", response="Hello.")]
    for intent in still:            # nothing moves, and the camera looks from where it is
        assert Ran(garden(), intent, at=LOW).moves == [], intent.action
    steering = Intent(action="move", params={"x": 2000, "y": 700, "z": -440})
    assert Ran(garden(), steering, at=LOW).moves == [(2000.0, 700.0, -440.0)]
    assert Ran(garden(), Intent(action="water", target="bananas"), at=LOW).commands == []


def test_an_emergency_stop_never_lifts():
    bridge = quiet_bridge()
    bridge._pos_x, bridge._pos_y, bridge._pos_z = 1000.0, 500.0, -445.0
    root = build_tree(bridge, garden(), [Intent(action="water", target="basil")], emergency=True)
    assert not any(isinstance(n, MoveTo) for n in root.iterate())


def test_trees_are_unchanged_when_the_head_is_up():
    targets = {"water": "basil", "move": "basil", "check_sensor": "basil", "photo": "basil",
               "mount_tool": "nozzle", "label_plants": "left lettuce", "water_smart": "basil"}
    g = garden()
    for at in (None, {"x": 1000.0, "y": 500.0, "z": 0.0}, {"x": 1000.0, "y": 500.0, "z": -4.9}):
        bridge = quiet_bridge()
        if at:
            bridge._pos_x, bridge._pos_y, bridge._pos_z = at["x"], at["y"], at["z"]
        for action in get_args(Action):
            intent = Intent(action=action, target=targets.get(action))
            assert shape(build_tree(bridge, g, [intent])) == shape(build_subtree(bridge, g, intent)), (action, at)


# ---------- Measuring it --------------------------------------------------------


def test_depth_from_measurements():
    assert calibrate_tools.plunge_depth([-430.0, -428.0, -433.0]) == (-448.0, None)
    depth, warning = calibrate_tools.plunge_depth([-400.0, -440.0, -420.0])
    assert depth == -455.0 and "40 mm" in warning, (depth, warning)
    for too_few in ([], [-430.0, -431.0]):
        try:
            calibrate_tools.plunge_depth(too_few)
        except ValueError as err:
            assert "3" in str(err)
        else:
            raise AssertionError(f"{too_few} was accepted")


def test_the_measuring_helper_prints_what_to_paste():
    heights = iter([-430.0, -428.0, -433.0])
    answers = iter(["", "", "", "d"])
    calibrate_tools._get_position = lambda base: {"x": 1.0, "y": 2.0, "z": next(heights)}
    calibrate_tools.input = lambda prompt="": next(answers)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert calibrate_tools.main(["--weeder-depth"]) == 0
    block = out.getvalue()[out.getvalue().index("weeding:"):]
    assert yaml.safe_load(block) == {"weeding": {"plunge_z": -448.0}}, block


def main() -> int:
    failures, tests = 0, [(n, f) for n, f in globals().items() if n.startswith("test_")
                          and (not sys.argv[1:] or any(word in n for word in sys.argv[1:]))]
    for name, test in tests:
        try:
            test()
            print(f"  [PASS] {name}")
        except Exception as exc:
            failures += 1
            print(f"  [FAIL] {name}: {type(exc).__name__}: {str(exc)[:300]}")
    print(f"\nFailures: {failures}/{len(tests)}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
