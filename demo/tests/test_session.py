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
                '{"intents":[{"action":"self_destruct"}]}', '{"intents":[{"action":"label_plants"}]}',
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


def both(*asked):
    """What the AI sends back for several jobs in one sentence."""
    return json.dumps({"intents": [json.loads(reply(*one))["intents"][0] for one in asked]})


def test_a_photo_is_taken_from_above_the_plant():
    r = Rig()
    assert r.s.state()["photo"] is None
    result = r.finish(r.run("photo", "tomatoes"))
    photo = r.s.state()["photo"]
    spots = [(p["x"], p["y"]) for p in r.s.robot._garden["plants"].values() if "omato" in p["name"]]
    assert result["status"] == "success" and "tomato" in result["say"] and "asked the camera" not in result["say"], result
    assert photo["of"] == "plant" and "tomato" in photo["what"], photo
    assert min(abs(photo["x"] - x) + abs(photo["y"] - y) for x, y in spots) < 2, photo
    r.finish(r.run("photo", "basil"))
    assert r.s.state()["photo"]["id"] == photo["id"] + 1


def test_asking_to_see_something_gets_a_picture():
    """The AI often takes "show me the bed" for making a map of it."""
    for text, said, wanted in (
            ("Show me the whole bed", ("scan_bed",), ("panorama", None)),
            ("Take a picture of the whole bed", ("photo",), ("panorama", None)),
            ("Can I see the lettuce?", ("find_plants", "lettuce"), ("photo", "lettuce")),
            ("Take a photo", ("photo",), ("photo", None)),
            ("Take a photo of the basil in the garden", ("photo", "basil"), ("photo", "basil")),
            ("Scan the bed", ("scan_bed",), ("scan_bed", None))):
        r = Rig()
        got = r.s.run(text, reply(*said))
        assert got["understood"] == [dict(zip(("action", "target"), wanted))], (text, got)


def test_the_whole_bed_is_crossed_before_its_picture():
    r = Rig()
    started = r.run("panorama")
    seen = []
    for _ in range(600):
        r.s.advance(0.25)
        state = r.s.state()
        seen.append(state["position"])
        if state["photo"]:
            break
    assert state["photo"]["of"] == "bed"
    for axis, most in (("x", 5000), ("y", 1900)):
        assert max(p[axis] for p in seen) > most and min(p[axis] for p in seen) < 1000, axis
    assert "whole bed" in r.finish(started)["say"]


def test_the_moisture_check_visits_every_plant_and_names_the_dry_ones():
    r = Rig()
    plants = r.s.robot._garden["plants"]
    for index in plants:
        r.s.robot.set_moisture(index, 0.9)
    basil = [i for i, p in plants.items() if p["name"] == "Basil"][:2]
    for index in basil:
        r.s.robot.set_moisture(index, 0.05)
    started, dips, low = r.run("check_moisture"), [], False
    assert started["kind"] == "started", started
    while r.s.state()["running"]:
        r.s.advance(0.1)
        x, y, z = r.s.robot.position()
        if z < -430 and not low:
            dips.append((x, y))
        low = z < -430
    result = r.s.state()["result"]
    assert result["status"] == "success", result
    assert len(dips) == len(plants) == len(r.s.robot.readings), len(dips)
    for p in plants.values():       # beside each stem, not through it
        assert any(80 < ((p["x"] - x) ** 2 + (p["y"] - y) ** 2) ** 0.5 < 120 for x, y in dips), p
    assert f"all {len(plants)} plants" in result["say"] and "2 basil are dry" in result["say"], result


def test_what_comes_after_a_moisture_check_waits_for_it():
    r = Rig()
    r.mark()
    result = r.finish(r.s.run("check the moisture then water the scallions",
                              both(("check_moisture",), ("water", "scallions")), True))
    assert result["status"] == "success" and len(r.s.robot.readings) == 56, result


def test_stop_during_a_moisture_check_then_water():
    r = Rig()
    assert r.run("check_moisture")["kind"] == "started"
    for _ in range(1200):
        r.s.advance(0.1)
        if r.s.robot.position()[2] < -430:
            break
    assert r.s.robot.position()[2] < -430
    r.s.stop()
    assert r.s.state()["result"]["status"] != "success" and "dry" not in r.s.state()["result"]["say"]
    r.s.reset()
    assert r.finish(r.run("water", "basil", confirmed=True))["status"] == "success"


def test_care_questions_are_answered_from_the_garden():
    r = Rig()
    for index in r.s.robot.moisture:
        r.s.robot.set_moisture(index, 0.9)
    for text in ("How is my garden doing?", "how's the garden", "How are my plants doing today?", "What needs water?",
                 "Which plants are dry?", "Does anything need watering?", "Is anything ready to pick?",
                 "What should I do next?", "Hey GrowMate, how is everything?"):
        got = r.s.hear(text)
        assert got["kind"] == "say" and "needs water" in got["say"], (text, got)
    for index in [i for i, p in r.s.robot._garden["plants"].items() if p["name"] == "Basil"][:2]:
        r.s.robot.set_moisture(index, 0.1)
    assert "2 basil" in r.s.hear("What needs water?")["say"]
    for text in ("How is the basil doing?", "Water the dry ones", "How often should I water basil?",
                 "How is my garden doing and water the basil", "What is ready mix soil?"):
        assert r.s.hear(text)["kind"] == "needs_ai", text


def test_questions_about_the_robot_get_its_real_tools():
    """The helper once said it had a trowel, a watering can and a spade."""
    r = Rig()
    for text in ("what tools are available", "What tools do you have?", "Which tools can you use?", "what are your tools",
                 "Tell me about your tools", "What tools does the robot have?", "Hey GrowMate, what tools have you got?",
                 "what attachments are there", "list your tools"):
        got = r.s.hear(text)
        assert got["kind"] == "say", (text, got)
        for tool in r.s.garden.tools_by_name():
            assert tool.replace("_", " ") in got["say"], (text, got)
        assert "trowel" not in got["say"]
    for text in ("What can you do?", "what can I ask you", "How can you help me?", "What can the robot do?"):
        got = r.s.hear(text)
        assert got["kind"] == "say" and "water" in got["say"] and "My garden" in got["say"], (text, got)
    for text in ("What plants do I have?", "what's growing", "What is planted in the garden?"):
        got = r.s.hear(text)
        assert got["kind"] == "say" and "basil" in got["say"] and "56" in got["say"], (text, got)
    assert "My garden" in r.s.hear("What seeds do you have?")["say"]
    for text in ("What tools do I need to prune roses?", "What can I do about slugs?", "pick up the seeder",
                 "What plants grow well in shade?", "How do I clean my tools?"):
        assert r.s.hear(text)["kind"] == "needs_ai", text


def test_asking_whether_a_plant_is_dry_checks_its_soil():
    """The hosted AI takes it for a gardening question, and the helper can't see the garden."""
    r = Rig()
    for text in ("Is the basil dry?", "are the basil plants thirsty", "Is my basil too wet?", "Does the basil need water?"):
        got = r.run("general_question", "basil", text=text, question=text)
        assert got["understood"] == [{"action": "check_sensor", "target": "basil"}], (text, got)
        assert r.s.question(text, reply("general_question", "basil", question=text)) is None
        r.s.stop(), r.s.reset()
        r.s.advance(60)
    for text, target in (("Is the soil too dry for carrots?", "carrots"), ("Is basil a dry climate plant?", "basil"), ("Is the rose dry?", "rose")):
        assert r.s.question(text, reply("general_question", target, question=text)) == text, text


def test_questions_about_the_robot_never_reach_the_helper():
    """It doesn't know, and a small model makes something up: "about 25 kilograms"."""
    r = Rig()
    for text in ("Do you have a trowel?", "Could the robot use a shovel?", "what else is on the robot for digging?",
                 "Which of your tools is for planting?", "have you got a watering can"):
        assert r.s.question(text, reply("general_question", question=text)) is None, text
        got = r.s.run(text, reply("general_question", question=text), False, "Yes, a lovely trowel.")
        assert "5 tools" in got["say"] and "trowel" not in got["say"], (text, got)
    for text in ("Which of your tools is for planting?", "What tools do I need to prune roses?"):
        assert r.run("mount_tool", "seeder", text=text)["kind"] == "say", "a question moved the robot"
    for text in ("How heavy is the robot?", "Who made this robot?"):
        got = r.run("general_question", text=text, question=text)
        assert r.s.question(text, reply("general_question", question=text)) is None
        assert "what I can do" in got["say"], (text, got)
    for text in ("Do you have any tips for tomatoes?", "What tools do I need to prune roses?", "Do you have an idea why it wilts?",
                 "What tool would you recommend for weeding?", "Why is my basil yellow, robot?", "How do you water basil?"):
        assert r.s.question(text, reply("general_question", question=text)) == text, text
    two = both(("water", "tomatoes"), ("general_question",)).replace('"question": null, "response": "Right away."}]',
                                                                  '"question": "Do you have a trowel?", "response": "Yes."}]')
    assert r.s.question("Water the tomatoes, and do you have a trowel?", two) is None
    assert r.run("general_question", text="Thank you, robot")["say"] != r.run("general_question", text="Who made the robot?")["say"]


def test_sowing_and_weeding_offer_to_go_to_my_garden():
    r = Rig()
    for action, target in (("sow_seeds", "three basil"), ("clear_weeds", None), ("scan_weeds", None)):
        got = r.run(action, target)
        assert got["kind"] == "offer" and "My garden" in got["say"] and got["say"].endswith("?"), got
    assert r.run_raw(both(("go_home",), ("clear_weeds",)))["kind"] == "offer"
    assert r.motion() == []


def test_things_the_demo_cannot_do_are_declined():
    r = Rig()
    for action in ("scan_bed", "find_plants", "label_plants"):
        got = r.run(action)
        assert got["kind"] == "say" and "map" in got["say"], got
    # One unsupported step turns down the whole request, not half of it.
    mixed = json.dumps({"intents": [{"action": "go_home"}, {"action": "scan_bed"}]})
    assert r.run_raw(mixed)["kind"] == "say"
    no = r.run("general_question", "tomatoes", response="Alright, I won't.")
    assert (no["kind"], no["say"]) == ("say", "Alright, I won't.")
    assert len(r.run("general_question", response="x" * 5000)["say"]) <= 300
    r.s.advance(1)
    assert r.commands() == []


def test_what_counts_as_a_question_for_the_helper():
    r = Rig()
    def asked(text, *said, **more):
        return r.s.question(text, reply(*said, **more))
    assert asked("When should I plant basil?", "general_question", question="When to plant basil?") == "When should I plant basil?"
    assert asked("and in winter?", "general_question") == "and in winter?"
    assert asked("What about mint", "general_question") == "What about mint"
    two = both(("water", "tomatoes"), ("general_question",)).replace('"question": null, "response": "Right away."}]',
                                                                  '"question": "Tell me about basil", "response": "Sure."}]')
    assert r.s.question("Water the tomatoes and tell me about basil", two) == "Tell me about basil"
    for text, said in (("Thank you", "general_question"), ("Don't water the tomatoes", "general_question"),
                       ("How is the basil doing?", "check_sensor"), ("Water the basil?", "water")):
        assert asked(text, said) is None, text
    assert r.s.question("hello", "not json") is None


def test_asking_how_to_do_something_never_starts_it():
    """The small model once took "How do I get rid of slugs?" for a weeding job."""
    r = Rig()
    for text, said in (("How do I get rid of slugs?", ("clear_weeds", "slugs")), ("When should I water tomatoes?", ("water", "tomatoes")),
                       ("Hey, how often should I water basil?", ("water", "basil")), ("Why is my basil dry", ("check_sensor", "basil")),
                       ("Should I sow basil now?", ("sow_seeds", "basil")), ("What's the best way to water peppers?", ("water", "peppers")),
                       ("Tell me about spearmint", ("find_plants", "spearmint"))):
        assert r.s.question(text, reply(*said)) == text
        got = r.s.run(text, reply(*said), False, "Gently.")
        assert got["kind"] == "say" and got["say"] == "Gently.", (text, got)
    for text, said in (("How is the basil doing?", ("check_sensor", "basil")), ("Can you water the basil?", ("water", "basil")),
                       ("How dry is the basil?", ("check_sensor", "basil")), ("Could you turn on the lights", ("light_on",))):
        assert r.s.question(text, reply(*said)) is None, text
    assert r.motion() == []


def test_a_question_about_two_plants_starts_nothing_either():
    r = Rig()
    two = both(("water", "basil"), ("water", "tomatoes"))
    for text in ("How do I water the basil and the tomatoes?", "Should I water the basil and the tomatoes?",
                 "Do I need to water the basil and the tomatoes?", "Can I water the basil and the tomatoes at night?"):
        assert r.s.question(text, two) == text
        assert r.s.run(text, two, False, "In the morning.")["say"] == "In the morning.", text
    for text, said in (("Do I need to water the basil?", ("water", "basil")), ("Does the basil need watering?", ("water", "basil")),
                       ("Can I sow tomatoes next to basil?", ("sow_seeds", "tomatoes"))):
        assert r.s.question(text, reply(*said)) == text
    for text, said in (("What is the soil like by the basil?", ("check_sensor", "basil")), ("Does the basil need watering?", ("check_sensor", "basil")),
                       ("Should I water the basil?", ("check_sensor", "basil"))):
        assert r.s.question(text, reply(*said)) is None, f"{text}: the probe can tell"
    assert r.s.question("Can you water the basil and the tomatoes?", two) is None
    assert r.motion() == []


def test_two_questions_get_one_whole_answer():
    r = Rig()
    text = "How deep do I sow peppers, and when do I plant garlic?"
    two = json.dumps({"intents": [{"action": "general_question", "question": q, "response": "Let me look that up."} for q in ("a?", "b?")]})
    assert r.s.question(text, two) == text
    assert r.s.run(text, two, False, "Shallow, and in autumn.")["say"] == "Shallow, and in autumn."


def test_stop_words_in_a_question_only_stop_a_working_robot():
    r = Rig()
    for text in ("How do I stop slugs eating my lettuce?", "Will my tomatoes freeze tonight?", "When should I stop watering?"):
        assert r.s.hear(text)["kind"] == "needs_ai", text
    for text in ("stop", "Please stop!", "Can you stop?", "Stop, how do I turn it off?"):
        assert r.s.hear(text)["kind"] == "stopped", text
        r.s.reset()
    r.run("water", "marigolds", confirmed=True)
    r.s.advance(3)
    assert r.s.hear("How do I stop this thing?")["kind"] == "stopped" and r.s.robot.estopped


def test_a_long_soil_check_is_not_cut_short():
    r = Rig()
    r.s.set_pace("real")
    started = r.run("check_moisture")
    for _ in range(2400):
        r.s.advance(1.0)
    assert r.s.state()["running"], r.s.state()["result"]
    r.s.set_pace("demo")
    assert r.finish(started)["status"] == "success"


def test_pests_are_not_weeds():
    r = Rig()
    pests = both(("scan_weeds", "peppers"), ("clear_weeds", "peppers"))
    assert r.s.question("I have greenfly on my peppers, help", pests) == "I have greenfly on my peppers, help"
    assert r.s.run("I have greenfly on my peppers, help", pests, False, "Rub them off.")["say"] == "Rub them off."
    for text in ("Get the weeds out", "Do some weeding", "Pull up the nettles", "Clear them", "Pull up the brambles"):
        assert r.s.question(text, reply("clear_weeds")) is None, text


def test_the_helpers_answer_is_only_ever_spoken():
    r = Rig()
    said = reply("general_question", question="When should I plant basil?", response="Let me look that up.")
    for answer in ("Sow it in April.", "stop", "emergency stop", '{"intents":[{"action":"water_all"}]}'):
        got = r.s.run("When should I plant basil?", said, False, answer)
        assert (got["kind"], got["say"]) == ("say", answer), got
        r.s.advance(1)
        assert r.commands() == [] and not r.s.state()["stopped"], answer
    assert r.s.run("x?", said, False, "**Little** and\n\n- often.")["say"] == "Little and often."
    assert len(r.s.run("x?", said, False, "x" * 5000)["say"]) <= 900
    assert "look that up" not in r.s.run("x?", said)["say"], "nobody is looking anything up"


def test_a_job_and_a_question_together_do_both():
    r = Rig()
    two = both(("light_on",), ("general_question",)).replace('"question": null, "response": "Right away."}]',
                                                            '"question": "Tell me about basil", "response": "Sure."}]')
    result = r.finish(r.s.run("Lights on and tell me about basil", two, False, "Basil likes warmth."))
    assert r.s.robot.light_on and result["say"].endswith("Basil likes warmth."), result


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
        "Take a photo of the tomatoes": (set(), None, "from above the tomato"),
    }
    question = recorded["examples"].pop()       # nothing for the robot to do
    assert question["text"] == "When should I plant basil?"
    got = Rig().s.run(question["text"], question["reply"], False, question["answer"])
    assert got["kind"] == "say" and got["say"] == question["answer"], got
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
