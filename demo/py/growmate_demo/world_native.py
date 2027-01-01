"""The MuJoCo world for tests: the same scene and methods as the page's
``world.ts``, on the Python MuJoCo build."""

from __future__ import annotations

from typing import Tuple

import mujoco

from growmate_demo.scene import soil_colour


class NativeWorld:
    def __init__(self, xml: str):
        self._m = mujoco.MjModel.from_xml_string(xml)
        self._d = mujoco.MjData(self._m)
        self._dt = self._m.opt.timestep
        mujoco.mj_forward(self._m, self._d)

    def set_target(self, x: float, y: float, z: float) -> None:
        self._d.ctrl[:3] = (x / 1000, y / 1000, z / 1000)

    def position(self) -> Tuple[float, float, float]:
        return tuple(float(q) * 1000 for q in self._d.qpos[:3])

    def speed(self) -> float:
        return float(abs(self._d.qvel[:3]).max()) * 1000

    def attach(self, tool: str) -> None:
        self._weld(tool, mounted=True)

    def release(self, tool: str) -> None:
        self._weld(tool, mounted=False)

    def _weld(self, tool: str, mounted: bool) -> None:
        self._d.eq_active[self._m.equality(f"{tool}_rack").id] = not mounted
        self._d.eq_active[self._m.equality(f"{tool}_head").id] = mounted

    def set_water(self, on: bool) -> None:
        pass  # drawn by the page only

    def set_light(self, on: bool) -> None:
        pass  # drawn by the page only

    def set_soil(self, index: int, moisture: float) -> None:
        patch = mujoco.mj_name2id(self._m, mujoco.mjtObj.mjOBJ_GEOM, f"soil_{index}")
        if patch >= 0:      # a visitor's own plants aren't in the scene
            self._m.geom_rgba[patch][:3] = soil_colour(moisture)

    def step(self, dt: float) -> None:
        for _ in range(round(dt / self._dt)):
            mujoco.mj_step(self._m, self._d)

    def body_position(self, name: str) -> Tuple[float, float, float]:
        """World position of a body in mm (tests only)."""
        # A step leaves body positions one step behind the joints.
        mujoco.mj_kinematics(self._m, self._d)
        return tuple(float(v) * 1000 for v in self._d.body(name).xpos)
