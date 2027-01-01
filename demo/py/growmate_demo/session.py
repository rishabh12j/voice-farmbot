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
from pathlib import Path
from typing import List, Optional

import py_trees
from pydantic import ValidationError

from growmate_demo.bridge import DemoBridge
from growmate_demo.clock import SimClock
from growmate_demo.robot import PACES, VirtualFarmBot
from growmate_demo.scene import read_garden
from growmate_pi import intent_server
from growmate_pi.bt import executor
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

_NEEDS_CAMERA = {"photo", "panorama", "scan_bed", "find_plants", "label_plants"}
_NOT_UNDERSTOOD = "I didn't understand that. Could you try again?"
_NO_CAMERA = ("The camera and weeding jobs aren't in this demo. "
              "Try asking me to water something or check its soil.")
_NO_MOISTURE_SWEEP = ("I can't check the whole bed at once in this demo. "
                      "Try 'check the basil', or 'water the dry marigolds'.")
_NO_QUESTIONS = ("I can't answer gardening questions in this demo. "
                 "I can water plants, check their soil, and move around the bed.")
_LONGEST_REPLY = 300


class DemoSession:
    _cant = _NEEDS_CAMERA | {"scan_weeds", "clear_weeds"}
    _why_not = _NO_CAMERA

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
        self._owed = 0.0
        self._steps = 0

    # ---------- Commands ------------------------------------------------------

    def hear(self, text: str) -> dict:
        """Look for a stop word before any AI is asked, as the app does."""
        words = text.lower()
        if any(w in words for w in _STOP_WORDS):
            self.stop()
            return {"kind": "stopped", "say": "Emergency stop, robot halted."}
        if "reset" in words and self._task.estop_requested():
            self.reset()
            return {"kind": "reset", "say": "Ready again."}
        return {"kind": "needs_ai"}

    def run(self, text: str, model_text: str, confirmed: bool = False) -> dict:
        """Act on the AI's reply to ``text``."""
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
        return {**self._act(text, items, confirmed), "understood": understood}

    def _act(self, text: str, items: List[dict], confirmed: bool) -> dict:
        if not items:
            return _say(_NOT_UNDERSTOOD)
        actions = {i["action"] for i in items}
        if "emergency_stop" in actions:
            self.stop()
            return {"kind": "stopped", "say": "Emergency stop, robot halted."}
        if actions & self._cant:
            return _say(self._why_not)
        if "check_moisture" in actions:
            return _say(_NO_MOISTURE_SWEEP)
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

        executor._reset_blackboard()
        root.setup_with_descendants()
        self._root = self._shown = root
        self._intents = intents
        self._result = None
        self._started_at = self.clock.now
        return {"kind": "started"}

    def _read_reply(self, text: str, model_text: str) -> Optional[List[dict]]:
        """The AI's reply as intents, cleaned up by the app's own rules."""
        parsed = self._ai._parse_json_full(model_text)
        if not isinstance(parsed, dict):
            return None
        if isinstance(parsed.get("intents"), list):
            items = self._ai._flatten_intents(parsed["intents"])
        else:
            items = [parsed] if "action" in parsed else None

        for i in items or []:
            if not isinstance(i.get("action"), str) or i["action"] not in AICore.ACTIONS:
                i["action"] = "general_question"
            reply = i.get("response")
            i["response"] = (reply.strip()[:_LONGEST_REPLY] if isinstance(reply, str) else "") or (
                "I wasn't sure what to do with that. Could you rephrase?"
                if i["action"] == "general_question" else "Done.")
            if i["action"] == "general_question" and i.get("question"):
                i["response"] = _NO_QUESTIONS   # "Let me look that up" would be a lie
            if i["action"] == "water_all":
                named = self._plant_named_in(text)
                if named:
                    i["action"], i["target"] = "water", named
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
        elif self.clock.now - self._started_at >= executor.DEFAULT_TIMEOUT_S:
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


def _words(text: str) -> List[str]:
    return "".join(c if c.isalpha() else " " for c in text.lower()).split()


def _say(text: str) -> dict:
    return {"kind": "say", "say": text}
