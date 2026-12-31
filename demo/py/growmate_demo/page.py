"""The browser's way in: a session whose results are JSON text.

``world.ts`` provides the world. It is a JavaScript object, so positions are
copied into Python values here.
"""

from __future__ import annotations

import json
from pathlib import Path

from growmate_demo.session import DemoSession

_APP = Path(__file__).resolve().parents[1]     # where brain.zip was unpacked


class _PageWorld:
    def __init__(self, js_world):
        self._js = js_world

    def __getattr__(self, name):
        return getattr(self._js, name)

    def position(self):
        return tuple(self._js.position().to_py())


class Page:
    def __init__(self, js_world):
        self._session = DemoSession(_PageWorld(js_world), _APP / "state", _APP / "demo.yaml")
        self.advance = self._session.advance

    def call(self, method: str, *args) -> str:
        return json.dumps(getattr(self._session, method)(*args))
