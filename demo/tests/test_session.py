"""End to end: a visitor's words and the AI's reply in, a garden robot out.

Real behaviour tree, real MuJoCo physics, simulated clock. The AI is the only
part stood in for, by the JSON it would have returned.

    python demo/tests/test_session.py            # everything
    python demo/tests/test_session.py stop       # only tests with "stop" in the name
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

from _harness import GH1_CONFIG, GH1_MAP, REPO, run_tests

sys.path.insert(0, str(REPO / "demo" / "tools"))

from build_assets import write_demo_config  # noqa: E402

from growmate_demo.scene import build_scene  # noqa: E402
from growmate_demo.session import DemoSession  # noqa: E402
from growmate_demo.world_native import NativeWorld  # noqa: E402

STATE = Path(tempfile.mkdtemp(prefix="growmate_demo_"))
shutil.copy(GH1_MAP, STATE / "active_map.yaml")
CONFIG = STATE / "demo.yaml"
write_demo_config(GH1_CONFIG, CONFIG)
XML, _ = build_scene(GH1_MAP, GH1_CONFIG)

MARIGOLDS = {12, 13, 14, 15, 16, 17}


def reply(action, target=None, **more):
    """What the AI sends back for one intent."""
    return json.dumps({"intents": [{"action": action, "target": target, "question": None,
                                    "response": "Right away.", **more}]})


class Rig:
    def __init__(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.s = DemoSession(NativeWorld(XML), STATE, CONFIG)
        self.mark()

    def mark(self):
        self._log = len(self.s.bridge.command_log)
        self._moisture = dict(self.s.robot.moisture)

    def run(self, action, target=None, confirmed=False, text=None, **more):
        self.mark()
        text = text or f"{action} {target or ''}"
        return self.s.run(text, reply(action, target, **more), confirmed)

    def run_raw(self, model_text, text="something"):
        self.mark()
        return self.s.run(text, model_text)

    def finish(self, started, seconds=900):
        """Let a started command play out; return its result."""
        assert started["kind"] == "started", started
        for _ in range(seconds):
            self.s.advance(1.0)
            if not self.s.state()["running"]:
                return self.s.state()["result"]
        raise AssertionError(f"still running after {seconds} s: {self.s.state()['task']}")

    def commands(self):
        return [r.command for r in self.s.bridge.command_log[self._log:]]

    def motion(self):
        return [c for c in self.commands() if c[0] in "MHT" or c == "D_W_1"]

    def watered(self):
        return {i for i, m in self.s.robot.moisture.items() if m != self._moisture[i]}


def test_water_marigolds():
    r = Rig()
    asked = r.run("water", "marigolds", text="water the marigolds")
    assert asked["kind"] == "confirm" and "6 marigolds" in asked["say"], asked
    r.s.advance(1)
    assert r.motion() == [], "moved before the visitor said yes"
    result = r.finish(r.run("water", "marigolds", confirmed=True))
    assert result["status"] == "success", result
    assert r.watered() == MARIGOLDS and "Done watering 6 marigolds" in result["say"]
    assert r.s.state()["tool"] == "watering_nozzle"


def test_the_question_reads_well_however_it_was_punctuated():
    for text in ["water the marigolds", "Water the marigolds.", "Water the marigolds!", "Water the marigolds? "]:
        asked = Rig().run("water", "marigolds", text=text)["say"]
        assert "ater the marigolds. Should I water all 6 marigolds?" in asked, asked


def test_water_only_dry():
    r = Rig()
    assert r.finish(r.run("water_smart", "marigolds"))["status"] == "success"
    assert r.watered() == {13, 14, 16, 17}, r.watered()
    result = r.finish(r.run("water_smart", "marigolds"))
    assert r.watered() == set() and "none needed water" in result["say"], result


def test_unknown_plant_never_moves():
    r = Rig()
    result = r.finish(r.run("water", "begonias"))
    assert r.motion() == [] and "don't see any begonias" in result["say"], result


def test_small_jobs_do_not_ask_first():
    r = Rig()
    assert r.finish(r.run("water", "basil"))["status"] == "success"
    assert r.watered() == {1, 2, 3, 4}


def test_watering_everything_always_asks():
    r = Rig()
    assert r.run("water_all")["kind"] == "confirm"
    # The app's rule: a named plant beats an over-broad "water_all".
    asked = r.run("water_all", text="water all the lettuces")
    assert asked["kind"] == "confirm" and "8 lettuces" in asked["say"], asked
    for text in ("water all the plants", "please water everything in the garden", "water the whole bed"):
        assert "every plant" in r.run("water_all", text=text)["say"], text


def test_other_supported_commands_finish():
    r = Rig()
    for action, target, expect in (
            ("move", "tomatoes", None), ("go_home", None, "home"),
            ("light_on", None, None), ("light_off", None, None),
            ("check_sensor", "basil", "soil reads"), ("mount_tool", "watering nozzle", None),
            ("stow_tool", None, "back")):
        result = r.finish(r.run(action, target))
        assert result["status"] == "success", (action, result)
        assert expect is None or expect in result["say"], (action, result)
    assert r.s.state()["tool"] is None


def test_two_things_in_one_sentence():
    r = Rig()
    both = json.dumps({"intents": [json.loads(reply("check_sensor", "basil"))["intents"][0],
                                   json.loads(reply("go_home"))["intents"][0]]})
    assert r.finish(r.run_raw(both))["status"] == "success"
    at = r.s.state()["position"]
    assert max(abs(v) for v in at.values()) < 1, at


def test_bad_ai_output_never_moves():
    r = Rig()
    for bad in ("", "hello", "null", "[]", "7", '{"intents":[]}', '{"intents":null}',
                '{"intents":[{"action":"self_destruct"}]}', '{"intents":[{"action":"photo"}]}',
                '{"intents":[{"action":["water"]}]}', '{"intents":[{"action":null}]}', '{"intents":[{}]}',
                '{"intents":[{"action":"water","target":5}]}',
                '{"intents":[{"action":"move","params":"fast"}]}',
                '{"intents":[{"action":"move","params":{"x":"a","y":0,"z":0}}]}',
                '{"intents":[{"action":"general_question","response":{"a":1}}]}'):
        got = r.run_raw(bad)
        assert got["kind"] == "say" and isinstance(got["say"], str) and got["say"], (bad, got)
        r.s.advance(1)
        assert r.motion() == [], bad


def test_out_of_bounds_never_published():
    r = Rig()
    for x, y, z in ((99999, 0, 0), (0, -5, 0), (100, 100, -600)):
        result = r.finish(r.run("move", params={"x": x, "y": y, "z": z}))
        assert result["status"] == "failure" and "safe area" in result["say"], result
        assert r.motion() == []


def test_things_the_demo_cannot_do_are_declined():
    r = Rig()
    for action in ("photo", "panorama", "scan_weeds", "clear_weeds", "scan_bed", "find_plants",
                   "label_plants", "check_moisture"):
        got = r.run(action)
        assert got["kind"] == "say" and "demo" in got["say"], got
    # One unsupported step turns down the whole request, not half of it.
    mixed = json.dumps({"intents": [{"action": "go_home"}, {"action": "photo"}]})
    assert r.run_raw(mixed)["kind"] == "say"
    question = r.run("general_question", question="When should I plant basil?", response="Let me look that up.")
    assert question["kind"] == "say" and "demo" in question["say"], question
    no = r.run("general_question", "tomatoes", response="Alright, I won't.")
    assert (no["kind"], no["say"]) == ("say", "Alright, I won't.")
    assert len(r.run("general_question", response="x" * 5000)["say"]) <= 300
    r.s.advance(1)
    assert r.commands() == []


def test_one_command_at_a_time():
    r = Rig()
    r.run("check_sensor", "basil")
    r.s.advance(5)
    assert r.run("go_home")["kind"] == "busy"


def test_the_page_can_show_what_the_ai_chose():
    r = Rig()
    asked = r.run("water", "marigolds")
    assert asked["understood"] == [{"action": "water", "target": "marigolds"}]
    assert r.run_raw('{"intents":[{"action":"self_destruct"}]}')["understood"] == [
        {"action": "general_question", "target": None}]
    assert r.run_raw("hello")["understood"] == []


def test_replies_use_the_visitors_own_word():
    """The AI often answers "marigold"; "Done watering 6 marigold" reads badly."""
    r = Rig()
    asked = r.run("water", "marigold", text="Water the marigolds, please")
    assert "6 marigolds?" in asked["say"], asked
    assert asked["understood"][0]["target"] == "marigold", "this shows the AI's own answer"
    for text in ("Water the scallion bed", "what about those"):
        assert "scallion plants?" in r.run("water", "scallion", text=text)["say"], text


def test_stop_words_need_no_ai():
    for words in ("stop", "STOP!", "please halt", "abort that", "freeze", "it's an emergency"):
        r = Rig()
        r.run("move", "tomatoes")
        r.s.advance(1.5)
        got = r.s.hear(words)
        assert got["kind"] == "stopped" and got["say"], words
        state = r.s.state()
        assert state["stopped"] and not state["running"]
        assert "stopped because you asked" in state["result"]["say"], state["result"]
        at = state["position"]
        r.s.advance(3)
        assert max(abs(at[k] - v) for k, v in r.s.state()["position"].items()) < 50
        assert r.run("go_home")["kind"] == "stopped_latched"
        assert r.s.hear("reset")["kind"] == "reset"
        assert not r.s.state()["stopped"]
    assert Rig().s.hear("water the marigolds") == {"kind": "needs_ai"}
    assert Rig().s.hear("reset") == {"kind": "needs_ai"}, "nothing was stopped"


def test_the_ai_saying_stop_also_stops():
    r = Rig()
    assert r.run("emergency_stop")["kind"] == "stopped" and r.s.state()["stopped"]


def test_stop_while_watering_turns_the_pump_off():
    r = Rig()
    r.run("water_smart", "tomatoes")
    for _ in range(3000):
        r.s.advance(0.1)
        if r.s.robot.pump_on:
            break
    assert r.s.robot.pump_on
    r.s.stop()
    assert not r.s.robot.pump_on and not r.s.state()["running"]
    r.s.advance(5)
    assert not r.s.robot.pump_on


def _stop_during_swap(first, last, then):
    """Stop a nozzle-to-probe swap ``t`` seconds in, reset, and carry on.

    The seat pin only says that *a* tool is on, so if the brain lost track of
    which, it would happily "water" with the soil probe.
    """
    r = Rig()
    for t in range(first, last):
        assert r.finish(r.run("mount_tool", "watering nozzle"))["status"] == "success", t
        r.run("check_sensor", "basil")
        r.s.advance(t)
        r.s.stop()
        r.s.advance(0.5)
        r.s.reset()
        r.s.robot.moisture.update({1: 0.1, 2: 0.1, 3: 0.1, 4: 0.1})
        result = r.finish(r.run(then, "basil"))
        assert result["status"] == "success", (t, result)
        if then == "water":
            assert r.s.state()["tool"] == "watering_nozzle" and r.watered() == {1, 2, 3, 4}, (t, r.watered())
        else:
            assert r.s.state()["tool"] == "soil_sensor" and "reads 451" in result["say"], (t, result)


def test_stop_at_any_moment_then_check_soil_early():
    _stop_during_swap(0, 10, "check_sensor")


def test_stop_at_any_moment_then_check_soil_middle():
    _stop_during_swap(10, 20, "check_sensor")


def test_stop_at_any_moment_then_check_soil_late():
    _stop_during_swap(20, 30, "check_sensor")


def test_stop_at_any_moment_then_water_early():
    _stop_during_swap(0, 10, "water")


def test_stop_at_any_moment_then_water_middle():
    _stop_during_swap(10, 20, "water")


def test_stop_at_any_moment_then_water_late():
    _stop_during_swap(20, 30, "water")


def test_a_command_straight_after_reset_waits_for_the_robot():
    """Reset lifts the head. If a move started before that finished, the brain
    would take the lift's completion for its own and report a failed move."""
    r = Rig()
    r.finish(r.run("move", params={"x": 1000, "y": 1000, "z": -350}))
    r.s.stop()
    r.s.reset()
    result = r.finish(r.run("move", params={"x": 5000, "y": 200, "z": 0}))
    assert result["status"] == "success", result


def test_recorded_examples_do_what_they_say():
    recorded = json.loads((REPO / "demo/web/public/examples.json").read_text(encoding="utf-8"))
    assert recorded["model"] and recorded["date"]
    expect = {  # watered plants, tool left on, words in the reply
        "Water the marigolds": (MARIGOLDS, "watering_nozzle", "Done watering 6"),
        "Water the dry marigolds": ({13, 14, 16, 17}, "watering_nozzle", "Watered 4 of 6"),
        "How is the basil doing?": (set(), "soil_sensor", "soil reads"),
        "Water the begonias": (set(), None, "don't see any begonias"),
        "My knees hurt, please water the spearmint": ({5}, "watering_nozzle", "Done watering"),
        "Check the tomatoes, then go home": (set(), "soil_sensor", "home"),
        "Pick up the watering nozzle": (set(), "watering_nozzle", ""),
        "Turn on the lights": (set(), None, ""),
    }
    assert [e["text"] for e in recorded["examples"]] == list(expect)
    for example in recorded["examples"]:
        watered, tool, words = expect[example["text"]]
        r = Rig()
        got = r.s.run(example["text"], example["reply"])
        assert (got["kind"] == "confirm") == (example["text"] == "Water the marigolds"), (example, got)
        if got["kind"] == "confirm":
            got = r.s.run(example["text"], example["reply"], confirmed=True)
        result = r.finish(got)
        assert result["status"] == "success" and words in result["say"], (example, result)
        assert r.watered() == watered and r.s.state()["tool"] == tool, (example["text"], r.watered())


def test_uneven_frames_give_the_same_result():
    """Frames arrive at odd intervals; the outcome must not depend on them."""
    ends = []
    for frames in ([1.0], [0.016, 0.1, 0.033, 0.007]):
        r = Rig()
        r.run("check_sensor", "basil")
        for i in range(20000):
            r.s.advance(frames[i % len(frames)])
            if not r.s.state()["running"]:
                break
        ends.append(r.s.state()["result"]["say"])
    assert ends[0] == ends[1], ends


def test_real_pace():
    r = Rig()
    r.s.set_pace("real")
    assert r.finish(r.run("check_sensor", "basil"))["status"] == "success"
    try:
        r.s.set_pace("ludicrous")
    except ValueError:
        return
    raise AssertionError("accepted an unknown pace")


def test_state_shows_the_tree():
    r = Rig()
    assert r.s.state()["steps"] == [] and r.s.state()["result"] is None
    r.run("check_sensor", "basil")
    r.s.advance(3)
    state = r.s.state()
    json.dumps(state)
    assert state["running"] and state["task"]["label"], state["task"]
    statuses = [s["status"] for s in state["steps"]]
    assert "running" in statuses and "waiting" in statuses, statuses
    assert any(s["name"].startswith("CheckBounds") for s in state["steps"])
    r.finish({"kind": "started"})
    assert {s["status"] for s in r.s.state()["steps"]} == {"success"}


if __name__ == "__main__":
    try:
        code = run_tests(globals(), only=sys.argv[1:])
    finally:
        shutil.rmtree(STATE, ignore_errors=True)
    sys.exit(code)
