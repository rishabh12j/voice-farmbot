"""The browser's way in: a session whose results are JSON text.

``world.ts`` provides the world. It is a JavaScript object, so positions are
copied into Python values here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import yaml

from growmate_demo.garden import Garden, GardenError
from growmate_demo.play import GardenSession
from growmate_demo.scene import garden_scene
from growmate_demo.season import first_weeds
from growmate_demo.session import DemoSession

_APP = Path(__file__).resolve().parents[1]     # where brain.zip was unpacked
_MAP, _CONFIG = _APP / "state" / "active_map.yaml", _APP / "demo.yaml"


def ready_made(name: str, map_path: Path = _MAP) -> str:
    """A garden to start from, as the text of a saved one."""
    garden = Garden.ready_made(name, map_path)
    weeds = first_weeds(garden) if garden.plants else []    # something for the weeder to do on day 1
    return garden.write({**garden.opening(), "weeds": weeds})


def check(garden_json: str) -> str:
    """Whether this is a garden that can be opened, and if not, why not."""
    try:
        Garden.read(garden_json)
    except GardenError as err:
        return json.dumps({"ok": False, "why": str(err)})
    return json.dumps({"ok": True})


def scene_for(garden_json: str, parts_json: str) -> str:
    """The MuJoCo scene for a saved garden. ``parts_json`` is FarmBot's 3D parts."""
    config = yaml.safe_load(_CONFIG.read_text(encoding="utf-8"))
    return garden_scene(Garden.read(garden_json).fit(config), json.loads(parts_json)["bodies"])


class _PageWorld:
    def __init__(self, js_world):
        self._js = js_world

    def __getattr__(self, name):
        return getattr(self._js, name)

    def position(self):
        return tuple(self._js.position().to_py())


class Page:
    def __init__(self, js_world, garden_json: Optional[str] = None):
        """Without a garden, this is the Maynooth demo."""
        world = _PageWorld(js_world)
        self._session = (
            DemoSession(world, _MAP.parent, _CONFIG) if garden_json is None
            else GardenSession(world, _APP / "garden", _CONFIG, Garden.read(garden_json)))
        self.advance = self._session.advance

    def call(self, method: str, *args) -> str:
        return json.dumps(getattr(self._session, method)(*args))

    def edit(self, op: str, args_json: str) -> str:
        return json.dumps(self._session.edit(op, json.loads(args_json)))
