"""Sowing seeds: when the robot refuses, where it sows, and what it claims.

A bed with no ``seeding:`` settings must refuse: nobody has recorded where its
seeds are or how deep to sow. The settings used here are stand-ins for the
simulated robot, not measurements.

Also here: the whole-bed moisture check has to fetch its probe first.

Run:  PYTHONPATH=src python tools/test_sowing.py
"""

from __future__ import annotations

import contextlib
import io
import math
import os
import sys
import tempfile
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
_STATE = Path(tempfile.mkdtemp(prefix="growmate_sow_"))
os.environ["FARMBOT_STATE_DIR"] = str(_STATE)
os.environ["FARMBOT_SEED_MAP"] = str(REPO / "tools" / "maps" / "gh1.yaml")

from growmate_pi import intent_server  # noqa: E402
from growmate_pi.bt import builder  # noqa: E402
from growmate_pi.bt.action_nodes import EnsureTool, MoveTo  # noqa: E402
from growmate_pi.bt.builder import build_tree  # noqa: E402
from growmate_pi.bt.condition_nodes import CheckAvailable, CheckBounds  # noqa: E402
from growmate_pi.bt.executor import execute_tree, read_tts_text  # noqa: E402
from growmate_pi.event_log import EventLog  # noqa: E402
from growmate_pi.farmbot_ros2_bridge import CommandRecord, FarmBotROS2Bridge  # noqa: E402
from growmate_pi.garden_config import GardenConfig  # noqa: E402
from growmate_pi.schemas import Intent  # noqa: E402
from growmate_pi.task_state import get_task_state  # noqa: E402
from growmate_pi.tool_state import get_tool_state  # noqa: E402

CONFIGS = REPO / "src" / "growmate_pi" / "config"
SEEDS = {"Basil": {"x": 10.0, "y": 2260.0, "z": -285.0},
         "Tomato": {"x": 10.0, "y": 2300.0, "z": -285.0},
         "Mixed Pepper": {"x": 10.0, "y": 2340.0, "z": -285.0},
         "Scallion": {"x": 10.0, "y": 2380.0, "z": -285.0, "aliases": ["spring onion"]}}
SOWING = {"sow_z": -415, "spacing_mm": 210, "seeds": SEEDS}
builder._ANNOUNCE_PAUSE_S = 0.0         # nobody is listening


def garden(name: str = "gh1.yaml", **changes) -> GardenConfig:
    data = yaml.safe_load((CONFIGS / name).read_text(encoding="utf-8"))
    data.update(changes)
    path = _STATE / f"cfg_{len(list(_STATE.glob('cfg_*')))}.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return GardenConfig(path)


def plant(x: float, y: float, kind: str = "Basil") -> dict:
    return {"x": x, "y": y, "z": 0.0, "name": f"{kind} #1", "index": 1, "species": kind,
            "type": kind.lower(), "water_quantity": 2.0}


class Ran:
    """One request on a fresh simulated robot."""

    def __init__(self, g: GardenConfig, *targets, intents=(), plants=None, weeds=(), tool="seeder",
                 breaks_at=None, stop_at=None, limit_s=300.0):
        with contextlib.redirect_stdout(io.StringIO()):
            bridge = FarmBotROS2Bridge(ros2_enabled=False)
        get_tool_state().set(tool) if tool else get_tool_state().clear()
        get_task_state().clear_estop()
        self.commands, send = [], bridge.publish

        def publish(command, track=False):
            self.commands.append(command)
            if stop_at and command.startswith(stop_at):
                get_task_state().request_estop()
            if breaks_at and command.startswith(breaks_at):
                return CommandRecord(command, "error", "", "broken on purpose")
            return send(command, track)

        bridge.publish = publish
        before = intent_server.find_all_plants_in_garden, intent_server.find_weeds
        if plants is not None:
            intent_server.find_all_plants_in_garden = lambda: [dict(p) for p in plants]
        intent_server.find_weeds = lambda: [dict(w) for w in weeds]
        intent_server._event_log = EventLog(":memory:")
        asked = list(intents) or [Intent(action="sow_seeds", target=t, response="Sowing.") for t in targets]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                root = build_tree(bridge, g, asked)
                self.leaves = [n for n in root.iterate() if not n.children]
                self.result = execute_tree(root, timeout_s=limit_s, tick_hz=100)
        finally:
            intent_server.find_all_plants_in_garden, intent_server.find_weeds = before
            get_task_state().clear_estop()
        self.status, self.said = self.result.status, read_tts_text()
        self.moves = [tuple(float(v) for v in c.split()[1:]) for c in self.commands if c.startswith("M ")]
        self.spots = [(x, y) for x, y, z in self.moves if z == g.seeding().sow_z] if g.seeding() else []
        self.events = intent_server._event_log.recent(limit=50)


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


def refuses(ran: Ran, *words) -> None:
    assert ran.status == "success" and ran.commands == [], (ran.status, ran.commands)
    for word in words:
        assert word in ran.said, (word, ran.said)


# ---------- When it says no -----------------------------------------------------


def test_gh1_and_gh2_refuse_without_moving():
    for name in ("gh1.yaml", "farmbotdev.yaml", "farmbot.yaml"):
        g = GardenConfig(CONFIGS / name)
        assert g.seeding() is None, name
        refuses(Ran(g, "three basil", tool=None), "how deep to sow", "haven't tried")


def test_half_finished_settings_also_refuse():
    for settings in ({"seeds": SEEDS}, {"sow_z": -415}, {"sow_z": -415, "seeds": {}}):
        assert garden(seeding=settings).seeding() is None, settings


def test_no_seeder_means_no_sowing():
    g = garden(seeding=SOWING, tools={"weeder": {"index": 4}})
    refuses(Ran(g, "basil", tool=None), "haven't tried")


def test_full_bed_and_unknown_seed_are_answered_politely():
    g = garden(seeding=SOWING)
    refuses(Ran(g, None), "Which seeds", "basil, tomato, mixed pepper or scallion")
    refuses(Ran(g, "some seeds"), "Which seeds")
    refuses(Ran(g, "two dragonfruit"), "don't have any dragonfruit seeds", "basil, tomato")
    refuses(Ran(g, "three basil and two dragonfruit"), "don't have any dragonfruit seeds")
    refuses(Ran(g, "zero basil"), "How many")
    packed = [plant(x, y) for x in range(200, 5692, 200) for y in range(200, 2735, 200)]
    refuses(Ran(g, "three basil", plants=packed), "no room")


def test_sow_z_outside_the_limits_is_refused():
    ran = Ran(garden(seeding={**SOWING, "sow_z": -600}), "three basil", tool=None)
    assert ran.status == "failure" and ran.commands == [], (ran.status, ran.commands)


# ---------- What it does --------------------------------------------------------


def test_three_basil_makes_three_guarded_trips():
    ran = Ran(garden(seeding=SOWING), "three basil")
    assert ran.status == "success", ran.result
    assert len(set(ran.spots)) == 3, ran.spots
    want = []
    for x, y in ran.spots:
        want += ["M 10.0 2260.0 0.0", "D_V_1", "M 10.0 2260.0 -285.0", "M 10.0 2260.0 0.0",
                 f"M {x} {y} 0.0", f"M {x} {y} -415.0", "D_V_0",
                 f"P_1 {x} {y} 0.0 50.0 30.0 2.0 100.0 Basil Seedling", f"M {x} {y} 0.0"]
    assert ran.commands == want, ran.commands
    assert unguarded(ran.leaves) == []
    first = next(i for i, n in enumerate(ran.leaves) if isinstance(n, (MoveTo, EnsureTool)))
    assert any(isinstance(n, CheckAvailable) for n in ran.leaves[:first])
    assert [(e["event_type"], e["plant_name"]) for e in ran.events] == [("sown", "Basil")] * 3, ran.events


def test_it_fetches_the_seeder_first():
    assert Ran(garden(seeding=SOWING), "basil", tool=None).commands[0] == "T_3_1"


def test_numbers():
    for said, want in {"basil": [(1, "basil")], "some basil": [(3, "basil")], "three basil": [(3, "basil")],
                       "3 basil seeds": [(3, "basil")], "a few more basil plants": [(3, "basil")],
                       "a couple of tomatoes": [(2, "tomatoes")], "40 basil": [(40, "basil")],
                       "an onion": [(1, "onion")], "no basil": [(0, "basil")], "": [], "the seeds": [],
                       "three basil and two tomatoes": [(3, "basil"), (2, "tomatoes")],
                       "basil, tomatoes and some spring onion": [(1, "basil"), (1, "tomatoes"), (3, "spring onion")],
                       "twenty basil": [(20, "basil")], "fifteen tomatoes": [(15, "tomatoes")],
                       "fifty five basil": [(55, "basil")], "five hundred basil": [(500, "basil")],
                       "a hundred basil": [(100, "basil")], "two dozen basil": [(24, "basil")],
                       "1.5 basil": [(0, "basil")], "basil in bed 4": [(1, "basil")],
                       "three basil by the tomatoes": [(3, "basil")],
                       }.items():
        assert builder.sow_requests(said) == want, (said, builder.sow_requests(said))


def test_it_sows_at_most_six_and_says_so():
    ran = Ran(garden(seeding=SOWING), "40 basil")
    assert len(set(ran.spots)) == 6 and "6 is the most" in ran.said, (ran.spots, ran.said)
    assert "the most" not in Ran(garden(seeding=SOWING), "basil").said


def test_it_sows_at_most_twelve_in_all_and_says_so():
    """More would run into the half-hour limit on a job with a seed on the needle."""
    ran = Ran(garden(seeding=SOWING), "six basil, six tomatoes and six peppers")
    assert len(set(ran.spots)) == 12 and "12 is the most" in ran.said and "pepper" in ran.said, (ran.spots, ran.said)
    sow = lambda what: Intent(action="sow_seeds", target=what, response="Sowing.")  # noqa: E731
    ran = Ran(garden(seeding=SOWING), intents=[sow("six basil"), sow("four tomatoes"), sow("six peppers")])
    assert len(set(ran.spots)) == 12 and "12 is the most" in ran.said, (ran.spots, ran.said)


def test_seed_names():
    g = garden(seeding=SOWING)
    for said, want in {"basil": "Basil", "basils": "Basil", "tomatoes": "Tomato", "cherry tomatoes": "Tomato",
                       "peppers": "Mixed Pepper", "the mixed peppers": "Mixed Pepper", "spring onions": "Scallion",
                       "scallions": "Scallion", "carrots": None, "": None, None: None}.items():
        assert g.resolve_seed(said) == want, (said, g.resolve_seed(said))
    assert "Mixed_Pepper Seedling" in " ".join(Ran(g, "a pepper").commands)
    assert GardenConfig(CONFIGS / "gh1.yaml").resolve_seed("basil") is None


def test_spots_keep_their_distance_from_plants_weeds_and_edges():
    g, weeds = garden(seeding=SOWING), [{"x": 2600.0, "y": 1400.0, "radius": 10.0}]
    plants = [plant(2400, 1400), plant(2800, 1000, "Tomato")]
    spots = builder.free_spots(g, plants, weeds, "Basil", 6, 210)
    assert len(spots) == 6
    others = [(p["x"], p["y"]) for p in plants + weeds]
    for i, (x, y) in enumerate(spots):
        assert 210 <= x <= 5691.2 - 210 and 210 <= y <= 2734 - 210, (x, y)
        for a, b in others + spots[:i]:
            assert math.hypot(x - a, y - b) >= 210, ((x, y), (a, b))
    # Next to the other basil, not at the far end of the bed.
    assert all(math.hypot(x - 2400, y - 1400) < 600 for x, y in spots), spots


def test_spots_in_the_real_garden():
    g, plants = garden(seeding=SOWING), intent_server.find_all_plants_in_garden()
    assert len(plants) > 50
    for kind in SEEDS:
        for x, y in builder.free_spots(g, plants, [], kind, 6, 210):
            assert all(math.hypot(x - p["x"], y - p["y"]) >= 210 for p in plants), (kind, x, y)


def test_two_requests_never_share_a_spot():
    for asked in (["two basil", "two tomatoes", "two basil"], ["two basil, two tomatoes and two basil"]):
        spots = Ran(garden(seeding=SOWING), *asked, plants=[]).spots
        assert len(spots) == 6, spots
        for i, (x, y) in enumerate(spots):
            assert all(math.hypot(x - a, y - b) >= 210 for a, b in spots[:i]), spots


def test_a_plant_with_a_broken_position_does_not_stop_it():
    broken = [plant(float("nan"), 400), plant(99999, 400), plant(1000, 800)]
    ran = Ran(garden(seeding=SOWING), "basil", plants=broken)
    assert ran.status == "success" and math.hypot(ran.spots[0][0] - 1000, ran.spots[0][1] - 800) < 300, ran.spots


# ---------- What it claims, and when it goes wrong ------------------------------


def test_it_never_claims_the_seed_is_in():
    said = Ran(garden(seeding=SOWING), "three basil").said
    assert said == "I went through sowing 3 basil seeds. I can't see the seeds themselves, so look for shoots.", said
    assert "sowing 1 basil seed." in Ran(garden(seeding=SOWING), "basil").said
    both = Ran(garden(seeding=SOWING), "two basil and a pepper").said
    assert "sowing 2 basil seeds and 1 mixed pepper seed." in both, both


def test_it_says_when_only_some_fitted():
    plants = [plant(x, y) for x in range(200, 5692, 200) for y in range(200, 2735, 200) if (x, y) != (3000, 1400)]
    # Taking one plant out of a tight grid leaves room for exactly one, spaced 200 mm.
    ran = Ran(garden(seeding={**SOWING, "spacing_mm": 200}), "three basil", plants=plants)
    assert len(ran.spots) == 1 and "only room for 1" in ran.said, (ran.spots, ran.said)


def test_a_broken_move_lets_go_of_the_seed():
    ran = Ran(garden(seeding=SOWING), "two basil", breaks_at="M 10.0 2260.0 -285.0")
    assert ran.status == "failure", ran.status
    assert ran.commands[-1] == "D_V_0" and ran.commands.count("D_V_1") == 1, ran.commands
    assert intent_server._friendly_failure(ran.result) == "The move didn't complete, so I stopped there."
    assert ran.events == [] and "sowing" not in ran.said


def test_running_out_of_time_lets_go_of_the_seed():
    full = Ran(garden(seeding=SOWING), "three basil").commands
    for limit in (0.15, 0.3, 0.5, 0.8):
        ran = Ran(garden(seeding=SOWING), "three basil", limit_s=limit)
        assert len(ran.commands) < len(full), "raise the count: this one finished"
        on, off = (max((i for i, c in enumerate(ran.commands) if c == cmd), default=-1) for cmd in ("D_V_1", "D_V_0"))
        assert off >= on, (limit, ran.commands)


def test_stuck_suction_is_explained():
    for command, words in (("D_V_1", "suction didn't start"), ("D_V_0", "check the robot")):
        ran = Ran(garden(seeding=SOWING), "basil", breaks_at=command)
        assert ran.status == "failure" and words in intent_server._friendly_failure(ran.result), command


def test_nothing_is_sent_after_a_stop():
    ran = Ran(garden(seeding=SOWING), "two basil", stop_at="M 10.0 2260.0 -285.0")
    assert ran.status == "failure" and ran.commands[-1] == "M 10.0 2260.0 -285.0", ran.commands
    assert "you asked me to" in intent_server._friendly_failure(ran.result)


# ---------- The whole-bed moisture check ----------------------------------------


def test_moisture_check_fetches_the_probe_first():
    check = [Intent(action="check_moisture", response="Checking.")]
    ran = Ran(garden(), intents=check, tool="weeder")
    sent = [c for c in ran.commands if c != "D_C"]      # "is a tool on?", asked while changing
    assert ran.status == "success" and sent == ["T_4_2", "T_1_1", "P_9"], ran.commands
    assert Ran(garden(), intents=check, tool="soil_sensor").commands == ["P_9"]
    refuses(Ran(garden(tools={"weeder": {"index": 4}}), intents=check, tool="weeder"), "soil probe")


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
