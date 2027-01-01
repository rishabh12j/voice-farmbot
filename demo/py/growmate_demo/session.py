"""One visitor's garden: what the page calls.

The page sends the visitor's words and the AI's raw reply. The reply is only
ever read as a list of allowed actions; the brain's own tree builder then
decides what happens, with every safety check in place.

This does the job of ``intent_server``'s ``/intent`` endpoint and worker
thread. A browser page can't block, so instead of running a tree to its end
the page calls ``advance()`` and the tree is ticked from there.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path
from typing import Callable, Iterable, List, Optional

import py_trees
from pydantic import ValidationError

from growmate_demo.bridge import DemoBridge
from growmate_demo.clock import SimClock
from growmate_demo.garden import KINDS
from growmate_demo.robot import PACES, VirtualFarmBot, reading_for
from growmate_demo.scene import read_garden
from growmate_pi import intent_server
from growmate_pi.bt import executor
from growmate_pi.bt.action_nodes import PublishCmd, Respond
from growmate_pi.bt.builder import build_tree
from growmate_pi.event_log import EventLog
from growmate_pi.garden_config import GardenConfig
from growmate_pi.schemas import Intent
from growmate_pi.task_state import get_task_state
from growmate_pi.tool_state import get_tool_state
from growmate_voice.ai_core import AICore

STEP_S = 0.01
_STEPS_PER_TICK = round(1 / (executor.TICK_HZ * STEP_S))

# The app's rules (growmate_voice/app.py).
_STOP_WORDS = ("stop", "halt", "emergency", "freeze", "abort")
_CONFIRM_FROM_PLANTS = 5

_MAPPING = {"scan_bed", "find_plants", "label_plants"}
_TO_SEE = {"show", "see", "look", "photo", "photos", "picture", "pictures", "photograph", "image", "view", "panorama"}
_ALL_OF_IT = {"bed", "garden", "greenhouse", "everything", "plants"}
_ELSEWHERE = {"sow_seeds", "clear_weeds", "scan_weeds"}     # only My garden changes
_NOT_UNDERSTOOD = "I didn't understand that. Could you try again?"
_HAS_A_MAP = ("This bed already has a map, so I don't need to make one. "
              "Try asking for a photo, or a picture of the whole bed.")
_GO_THERE = ("Seeds and weeds are for My garden, where things grow. "
             "Shall I open it and do that there?")
_NO_ANSWER = "I can't answer questions right now, but I can still look after the bed."
_LONGEST_REPLY = 300
_LONGEST_ANSWER = 900
# Starts of questions, for when the AI notes none. "and in winter?" is one too.
_ASKS = re.compile(r"(?:and |but |so |ok |okay )*(?:what|when|where|which|who|why|how|can|could|should|would|is|are|do|does|will|did|have|has|tell me)\b", re.I)

# "How is my garden doing?" and the like, when nothing else is asked. Anything
# this doesn't know goes to the AI.
_ALL = r"(?:(?:my|the|our|your) (?:garden|plants|bed|crops|greenhouse)|everything|things)"
_WANT = r"(?:dry|thirsty|ripe|ready(?: to (?:pick|harvest|eat))?)"
_CARE = re.compile("|".join((
    rf"how(?: s| is| are|re)? {_ALL}(?: doing| going| looking| getting on)?",
    rf"(?:what|which)(?: plants?| ones?)?(?: s| is| are) {_WANT}",
    r"(?:what|which)(?: plants?| ones?)? needs? (?:water(?:ing)?|picking|harvesting|doing)",
    rf"(?:is|are) (?:anything|any|any plants|any of (?:my|the) plants) {_WANT}",
    r"(?:does|do) (?:anything|any plants|any of (?:my|the) plants) need (?:water(?:ing)?|picking|harvesting|doing)",
    r"what (?:should|can) i do(?: next)?",
)))
# Questions about the robot itself. Only fixed code knows the answers: the AI
# once told a visitor that the robot had a trowel and a watering can.
_HAVE = (r"(?: (?:are|is) (?:there|available)| (?:do|can|does) (?:you|we|i|it|the robot|growmate) (?:have|got|use|pick up|fetch|hold|sow|plant)"
         r"| have you(?: got)?)")
_ABOUT_IT = {
    "_my_tools": re.compile(rf"(?:what|which) (?:\w+ )?(?:tools?|heads?|attachments?){_HAVE}?(?: available| there)?"
                            r"|(?:what (?:s|is|are)|list|name|show me|tell me|tell me about)(?: all)? (?:your|the|the robots?|the robot s)"
                            r"(?: available)? (?:tools|heads|attachments)"),
    "_my_jobs": re.compile(r"what (?:can|do) (?:you|it|the robot|growmate) do|what (?:jobs|things) can (?:you|it|the robot) do"
                           r"|how (?:can|do) you help(?: me)?|what can i (?:ask|say|tell)(?: to)?(?: you| it| the robot)?(?: to do)?|help"),
    "_my_seeds": re.compile(rf"(?:what|which)(?: kinds? of)? seeds?{_HAVE}|what can (?:you|the robot) (?:sow|plant)"),
    "_my_plants": re.compile(r"(?:what|which) plants (?:do (?:i|we|you) have|are there|have i got|are (?:in|growing in) (?:my|the|this) \w+)"
                             r"|what (?:s|is|are) (?:planted|growing)(?: here| in (?:my|the|this) \w+)?"),
}
# Any other question about the robot. The helper doesn't know and would guess.
_HAS_IT = re.compile(r"(?:do you have|have you got|does (?:it|the robot) have|has (?:it|the robot) got) an? "
                     r"(?!\w* ?(?:tips?|ideas?|suggestions?|favou?rite|minute|moment|name|question|plan|recipe)\b)")
_A_TOOL = re.compile(r"\b(?:tools?|trowel|spade|shovel|fork|rake|hoe|hose|watering can|secateurs|shears|scissors|knife"
                     r"|nozzle|seeder|probe|sensor|weeder|digging)\b")
_THE_ROBOT = re.compile(r"\b(?:the|this|your) robots?\b")     # not "why is it yellow, robot?"
_NOT_ABOUT_ME = "I don't know that about the robot. You can ask what I can do, or what tools I have."
_TOOLS_ARE_FOR = {"watering_nozzle": "for watering", "soil_sensor": "for checking how damp the soil is",
                  "seeder": "for sowing", "weeder": "for weeding"}
# Asking how or when to do something isn't asking for it to be done.
_HOW_TO = re.compile(r"(?:how (?:do|can|should|would|does|often|deep|far|long|many|much (?:\w+ )?(?:do|does|should))\b"
                     r"|why\b|when (?:should|can|do|does|is|are|will)\b|tell me about\b|(?:what|which)\b.*\btools?\b)")
# Nor are these, but the soil probe may know the answer: "does the basil need water?"
_ASKING = re.compile(r"(?:(?:should|do|can|could|may|will|must) (?:i|we|my|the)\b|does\b|is it\b|will\b"
                     r"|what (?:should|can|do|does|grows|causes|is|s|are)\b)")
_CHECKS = {"check_sensor", "check_moisture"}
_IS_IT_DRY = re.compile(r"(?:is|are) (?:the|my) (.+?)(?: plants?)? (?:(?:too|very|still|getting) )?(?:dry|thirsty|wet|damp|moist)"
                        r"|(?:does|do) (?:the|my) (.+?)(?: plants?)? need (?:some |any |more )?water(?:ing)?")
_PESTS = re.compile(r"\b(?:\w*fly|\w*flies|aphids?|slugs?|snails?|caterpillars?|pests?|bugs?|insects?|mites?|ants?"
                    r"|mildew|blight|mou?ld|fungus|spots?)\b", re.I)
_LONGEST_SWEEP_S = 4 * 3600.0       # a whole big bed at the real robot's speed
_CHATTER = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|so|robot|growmate|please) )+"
                      r"|(?: (?:please|today|now|right now|this morning|at the moment|robot|growmate))+$")
_SAME_FOR_MANY = {"basil", "spearmint"}     # "2 basil", not "2 basils"


class DemoSession:
    _elsewhere = _ELSEWHERE

    def __init__(self, world, state_dir: Path, config_path: Path):
        """``state_dir`` must hold ``active_map.yaml``, as on the robot."""
        os.environ["FARMBOT_STATE_DIR"] = str(state_dir)
        self.clock = SimClock()
        self.clock.install()
        self.robot = VirtualFarmBot(
            world, read_garden(Path(state_dir) / "active_map.yaml", config_path))
        self.bridge = DemoBridge(self.robot)
        self.garden = GardenConfig(config_path)
        self._ai = AICore(str(config_path))    # its reply parsing only; no model here

        # What build_app() sets up on the robot.
        intent_server._bridge = self.bridge
        intent_server._garden = self.garden
        intent_server._event_log = EventLog(":memory:")
        self._task = get_task_state()
        self._task.end()
        self._task.clear_estop()
        get_tool_state().clear()

        self._root: Optional[py_trees.behaviour.Behaviour] = None   # running tree
        self._shown: Optional[py_trees.behaviour.Behaviour] = None  # last one started
        self._intents: List[Intent] = []
        self._result: Optional[dict] = None
        self._count = 0
        self._started_at = 0.0
        self._limit_s = executor.DEFAULT_TIMEOUT_S
        self._owed = 0.0
        self._steps = 0

    # ---------- Commands ------------------------------------------------------

    def hear(self, text: str) -> dict:
        """Look for a stop word before any AI is asked, as the app does."""
        words, said = text.lower(), _plainly(text)
        # "How do I stop slugs?" mustn't halt a robot that is standing still.
        idle = self._root is None and self.robot.idle
        if any(w in words for w in _STOP_WORDS) and not (idle and (_HOW_TO.match(said) or _ASKING.match(said))):
            self.stop()
            return {"kind": "stopped", "say": "Emergency stop, robot halted."}
        if "reset" in words and self._task.estop_requested():
            self.reset()
            return {"kind": "reset", "say": "Ready again."}
        if _CARE.fullmatch(said):
            return _say(self.care_report())
        for answer, asked in _ABOUT_IT.items():
            if asked.fullmatch(said):
                return _say(getattr(self, answer)())
        return {"kind": "needs_ai"}

    def question(self, text: str, model_text: str) -> Optional[str]:
        """The gardening question in ``text``, if the AI found one, for the
        helper to answer. ``run`` then gets the answer."""
        items = self._read_reply(text, model_text) or []
        for i in items:
            if i["action"] != "general_question":
                continue
            if all(j["action"] == "general_question" for j in items):
                # Their own words: what the AI noted may have lost something.
                asks = i.get("question") or text.rstrip().endswith("?") or _ASKS.match(text.strip())
                return text.strip() if asks and not self._about_itself(text) else None
            if self._about_itself(i.get("question")):
                continue
            if isinstance(i.get("question"), str) and i["question"].strip():
                return i["question"].strip()
        return None

    def run(self, text: str, model_text: str, confirmed: bool = False, answer: Optional[str] = None) -> dict:
        """Act on the AI's reply to ``text``. ``answer`` is the helper's, to the
        question in it: only ever something to say."""
        if self._task.estop_requested():
            return {"kind": "stopped_latched",
                    "say": "The robot is stopped. Press reset before sending another command."}
        if self._root is not None:
            return {"kind": "busy", "say": "I'm still working on the last command. "
                                           "Give me a moment, or press stop."}
        items = self._read_reply(text, model_text) or []
        understood = [{"action": i["action"],
                       "target": i["target"] if isinstance(i.get("target"), str) else None}
                      for i in items]
        if self.question(text, model_text):
            questions = [i for i in items if i["action"] == "general_question"]
            asked = next((i for i in questions if i.get("question")), questions[0])
            asked["response"] = _as_speech(answer) or _NO_ANSWER
            if len(questions) == len(items):
                items = [asked]     # one answer to all of it
        return {**self._act(text, items, confirmed), "understood": understood}

    def _act(self, text: str, items: List[dict], confirmed: bool) -> dict:
        if not items:
            return _say(_NOT_UNDERSTOOD)
        actions = {i["action"] for i in items}
        if "emergency_stop" in actions:
            self.stop()
            return {"kind": "stopped", "say": "Emergency stop, robot halted."}
        if actions & _MAPPING:
            return _say(_HAS_A_MAP)
        if actions & self._elsewhere:
            return {"kind": "offer", "say": _GO_THERE}
        if actions == {"general_question"}:
            return _say(" ".join(dict.fromkeys(i["response"] for i in items)))

        try:
            intents = [Intent(action=i["action"], target=self._as_they_said(text, i.get("target")),
                              params=i.get("params") or {}, response=i["response"],
                              question=i.get("question")) for i in items]
            if not confirmed:
                job = self._big_job(intents)
                if job:
                    heard = text.strip().rstrip(".!?")
                    return {"kind": "confirm", "say": f"I heard you say: {heard}. Should I {job}?"}
            root = build_tree(self.bridge, self.garden, intents)
        except (ValidationError, ValueError, TypeError):
            return _say(_NOT_UNDERSTOOD)   # right action, nonsense details
        self._wait_and_tell(root)

        executor._reset_blackboard()
        root.setup_with_descendants()
        self._root = self._shown = root
        self._intents = intents
        self._result = None
        self._started_at = self.clock.now
        return {"kind": "started"}

    def _wait_and_tell(self, root: py_trees.behaviour.Behaviour) -> None:
        """Photos and the whole-bed soil check: wait for them, then say what came of it.

        On the robot these belong to other programs, which don't tell the brain
        when they end. So there it can only say that it asked.
        """
        self._limit_s = executor.DEFAULT_TIMEOUT_S
        tell = {"P_9": self._dry_ones, "I_1": self._about_the_photo, "I_2": self._about_the_photo}
        for node in list(root.iterate()):
            if isinstance(node, PublishCmd) and node._command in tell:
                node._verify, node._timeout_s = True, _LONGEST_SWEEP_S
                self._limit_s = _LONGEST_SWEEP_S
                after = node.parent.children[node.parent.children.index(node) + 1:]
                reply = next(n for n in after if isinstance(n, Respond))
                node.parent.replace_child(reply, _Tell(tell[node._command]))

    def _read_reply(self, text: str, model_text: str) -> Optional[List[dict]]:
        """The AI's reply as intents, cleaned up by the app's own rules."""
        parsed = self._ai._parse_json_full(model_text)
        if not isinstance(parsed, dict):
            return None
        if isinstance(parsed.get("intents"), list):
            items = self._ai._flatten_intents(parsed["intents"])
        else:
            items = [parsed] if "action" in parsed else None

        actions, said = {str(i.get("action")) for i in items or []}, _plainly(text)
        if items and actions != {"general_question"} and (
                _HOW_TO.match(said) or (_ASKING.match(said) and not actions <= _CHECKS and not _TO_SEE & set(_words(text)))
                or (actions <= {"scan_weeds", "clear_weeds"} and _PESTS.search(text))):
            items = [{"action": "general_question", "question": text.strip(), "response": ""}]
        dry = _IS_IT_DRY.fullmatch(said)
        plant = dry and (dry[1] or dry[2])
        if plant and actions == {"general_question"} and intent_server.find_plants_by_species(plant):
            items = [{"action": "check_sensor", "target": plant, "response": f"Let me check the {plant}."}]
        for i in items or []:
            if not isinstance(i.get("action"), str) or i["action"] not in AICore.ACTIONS:
                i["action"] = "general_question"
            reply = i.get("response")
            i["response"] = (reply.strip()[:_LONGEST_REPLY] if isinstance(reply, str) else "") or (
                "I wasn't sure what to do with that. Could you rephrase?"
                if i["action"] == "general_question" else "Done.")
            if i["action"] in ("scan_bed", "find_plants", "photo") and _TO_SEE & set(_words(text)):
                # It often takes "show me the bed" for making a map of it.
                i["action"] = "panorama" if not i.get("target") and _ALL_OF_IT & set(_words(text)) else "photo"
            if i["action"] == "water_all":
                named = self._plant_named_in(text)
                if named:
                    i["action"], i["target"] = "water", named
        for i in items or []:
            if i["action"] == "general_question":
                alone = all(j["action"] == "general_question" for j in items)
                i["response"] = self._about_itself(text if alone else i.get("question")) or i["response"]
        return items

    @staticmethod
    def _plant_named_in(text: str) -> Optional[str]:
        return next((w for w in _words(text)
                     if len(w) > 3 and intent_server.find_plants_by_species(w)), None)

    @staticmethod
    def _as_they_said(text: str, target):
        """The visitor's plural where the AI gave the singular, for the replies.
        The brain finds the same plants either way."""
        if isinstance(target, str):
            for plural in (f"{target}s", f"{target}es"):
                if plural.lower() in _words(text):
                    return plural.lower()
        return target

    @staticmethod
    def _big_job(intents: List[Intent]) -> Optional[str]:
        """What to ask the visitor to confirm, if anything."""
        for i in intents:
            if i.action == "water_all":
                return "water every plant"
            if i.action == "water" and i.target:
                n = len(intent_server.find_plants_by_species(i.target))
                if n >= _CONFIRM_FROM_PLANTS:
                    name = i.target if i.target.endswith("s") else f"{i.target} plants"
                    return f"water all {n} {name}"
        return None

    def stop(self) -> None:
        """Emergency stop. Works at any time and needs a reset afterwards."""
        self._task.request_estop()
        self.bridge.emergency_stop()
        self._abandon()

    def reset(self) -> None:
        """Clear a stop.

        On the robot a person first looks it over. Here the demo does that
        part: it lifts the head clear and tells the brain which tool is on.
        """
        if self._root is not None:
            self.stop()
        self.bridge.reset_emergency_stop()
        self._task.clear_estop()
        x, y, _ = self.robot.position()
        self.robot.submit(f"M {x:.1f} {y:.1f} 0")
        if self.robot.mounted_tool:
            get_tool_state().set(self.robot.mounted_tool)
        else:
            get_tool_state().clear()

    def set_pace(self, pace: str) -> None:
        if pace not in PACES:
            raise ValueError(f"unknown pace {pace!r}")
        self.robot.pace = pace

    # ---------- Time ----------------------------------------------------------

    def advance(self, dt: float) -> None:
        """Let ``dt`` seconds pass in the garden."""
        self._owed += dt
        while self._owed >= STEP_S - 1e-9:
            self._owed -= STEP_S
            self.clock.advance(STEP_S)
            self.robot.update(STEP_S)
            self._steps += 1
            if self._root is not None and self._steps % _STEPS_PER_TICK == 0:
                self._tick()

    def _tick(self) -> None:
        # A tree may only start on a quiet robot: the brain counts finished
        # commands, and one left over from before would count as its own.
        if self._root.status == py_trees.common.Status.INVALID and not self.robot.idle:
            return
        self._root.tick_once()
        if self._root.status != py_trees.common.Status.RUNNING:
            self._finish(partial=False)
        elif self.clock.now - self._started_at >= self._limit_s:
            self._root.stop(py_trees.common.Status.INVALID)
            self._finish(partial=True)

    def _abandon(self) -> None:
        """After a stop: tick the tree so it notices, and end it."""
        for _ in range(5):
            if self._root is None:
                return
            self._root.tick_once()
            if self._root.status != py_trees.common.Status.RUNNING:
                self._finish(partial=False)
        if self._root is not None:
            self._root.stop(py_trees.common.Status.INVALID)
            self._finish(partial=True)

    def _finish(self, partial: bool) -> None:
        """Same outcome wording and logging as ``_execute_intent_tree``."""
        root, self._root = self._root, None
        self._task.end()
        tree = executor._result_from_root(root, partial=partial)
        say = executor.read_tts_text()
        if tree.status == "success":
            say = say or " ".join(i.response for i in self._intents)
        else:
            say = f"{say} {intent_server._friendly_failure(tree)}"
        for intent in self._intents:
            intent_server._log_intent_outcome(intent, tree.status, bridge=self.bridge)
        self._count += 1
        self._result = {
            "id": self._count,
            "status": tree.status,
            "say": say.strip(),
            "failed_step": None if tree.status == "success" else intent_server._summarise_error(tree),
        }

    # ---------- How things are ------------------------------------------------

    def _is_dry(self, reading: int) -> bool:
        return reading >= self.garden.soil_thresholds()[0]

    def _kinds(self, indexes: Iterable[int]) -> str:
        """These plants by kind: "2 basil and 1 tomato"."""
        plants = self.robot._garden["plants"]
        kinds = Counter(_called(plants[i]["name"]) for i in indexes)
        return _listed([f"{n} {name if n == 1 else _many(name)}" for name, n in kinds.most_common()])

    def _dry_ones(self) -> str:
        """What the probe has just found."""
        read = self.robot.readings
        dry = [i for i, reading in read.items() if self._is_dry(reading)]
        checked = f"I checked the soil by all {len(read)} plants." if len(read) > 1 else "I checked the soil by your one plant."
        if not dry:
            return f"{checked} {'None of them are' if len(read) > 1 else 'It is not'} dry."
        return f"{checked} {self._kinds(dry)} {'is' if len(dry) == 1 else 'are'} dry. To water them, say 'water the dry ones'."

    def _about_the_photo(self) -> str:
        return f"Here's {self._what(self.robot.photo)}."

    def _what(self, photo: dict) -> str:
        if photo["of"] == "bed":
            return "a picture of the whole bed"
        plant = self.robot._garden["plants"].get(photo["plant"])
        return f"a photo from above the {_called(plant['name'])}" if plant else "a photo of the bed below the camera"

    def care_report(self) -> str:
        """What needs doing. From the garden itself, not from the AI."""
        dry = [i for i, m in self.robot.moisture.items() if self._is_dry(reading_for(m))]
        return self._needs_water(dry)

    def _needs_water(self, dry: List[int]) -> str:
        return f"{self._kinds(dry)} {'needs' if len(dry) == 1 else 'need'} water." if dry else "Nothing needs water."

    def _about_itself(self, asked) -> Optional[str]:
        """The answer, if ``asked`` is a question about the robot."""
        if not isinstance(asked, str) or not (asked.rstrip().endswith("?") or _ASKS.match(asked.strip())):
            return None
        said, robot = _plainly(asked), _THE_ROBOT.search(" ".join(_words(asked)))
        if _HAS_IT.match(said) or (_A_TOOL.search(said) and (robot or "your" in said.split())):
            return self._my_tools()
        return _NOT_ABOUT_ME if robot else None

    def _my_tools(self) -> str:
        names = sorted(self.garden.tools_by_name(), key=lambda name: (name not in _TOOLS_ARE_FOR, name))
        each = [f"the {name.replace('_', ' ')} {_TOOLS_ARE_FOR.get(name, '(I can fetch it, but have no job for it yet)')}"
                for name in names]
        return f"I have {len(names)} tools: {_listed(each)}. I fetch the right one myself when you ask for a job."

    def _my_jobs(self) -> str:
        more = (" In My garden I can also sow seeds and clear weeds." if "sow_seeds" in self._elsewhere else "")
        jobs = ["water the plants", "check the soil", *([] if more else ["sow seeds", "clear weeds"]), "take photos",
                "tell you how the garden is doing"]
        return f"I can {_listed(jobs)}.{more} You can also ask me about gardening."

    def _my_seeds(self) -> str:
        seeding = self.garden.seeding()
        if "sow_seeds" in self._elsewhere or seeding is None:
            return "I only sow seeds in My garden. Open it, and say something like 'sow three basil'."
        return f"I have seeds for {_listed([_called(kind) for kind in seeding.seeds])}. Say something like 'sow three basil'."

    def _my_plants(self) -> str:
        plants = self.robot._garden["plants"]
        if not plants:
            return "Nothing is planted yet."
        return f"There {'is 1 plant' if len(plants) == 1 else f'are {len(plants)} plants'}: {self._kinds(plants)}."

    # ---------- For the page --------------------------------------------------

    def state(self) -> dict:
        """Everything the page shows, ready for JSON."""
        x, y, z = self.robot.position()
        task = self._task.snapshot()
        return {
            "position": {"x": round(x, 1), "y": round(y, 1), "z": round(z, 1)},
            "tool": self.robot.mounted_tool,
            "pump": self.robot.pump_on,
            "light": self.robot.light_on,
            "photo": self.robot.photo and {**self.robot.photo, "what": self._what(self.robot.photo)},
            "moisture": {str(i): round(m, 3) for i, m in self.robot.moisture.items()},
            "stopped": self._task.estop_requested(),
            "running": self._root is not None,
            "task": {
                "label": task["task_label"], "step": task["current_step"],
                "total": task["total_steps"], "now": task["current_label"],
            } if task["task_active"] else None,
            "steps": self._tree_steps(),
            "result": self._result,
        }

    def _tree_steps(self) -> List[dict]:
        if self._shown is None:
            return []
        unvisited = "waiting" if self._root is not None else "skipped"
        return [{
            "name": n.name,
            "status": unvisited if n.status == py_trees.common.Status.INVALID else n.status.name.lower(),
            "note": n.feedback_message or "",
        } for n in self._shown.iterate() if not n.children]


class _Tell(Respond):
    """Says something that is only known once the steps before it are done."""

    def __init__(self, what: Callable[[], str]):
        super().__init__("")
        self._what = what

    def update(self):
        self._message = self._what()
        return super().update()


def _as_speech(answer: Optional[str]) -> str:
    """The helper's words without any marks meant for a page."""
    return " ".join(re.sub(r"[*`#]+|^\s*[-•]\s+", "", answer or "", flags=re.M).split())[:_LONGEST_ANSWER]


def _called(name: str) -> str:
    return KINDS[name].label if name in KINDS else name.replace("_", " ").lower()


def _many(name: str) -> str:
    return name if name in _SAME_FOR_MANY else f"{name}es" if name.endswith("o") else f"{name}s"


def _listed(things: List[str]) -> str:
    return " and ".join(filter(None, [", ".join(things[:-1]), things[-1] if things else ""]))


def _plainly(text: str) -> str:
    """Small letters and no "hey GrowMate" or "please"."""
    return _CHATTER.sub("", " ".join(_words(text)))


def _words(text: str) -> List[str]:
    return "".join(c if c.isalpha() else " " for c in text.lower()).split()


def _say(text: str) -> dict:
    return {"kind": "say", "say": text}
