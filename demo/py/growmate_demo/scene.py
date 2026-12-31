"""Builds the MuJoCo scene of the gh1 greenhouse from its map and config.

Positions are in metres with the robot's own origin, so world (x, y, z) is the
gantry position / 1000. z = 0 is the top of travel.

The robot's joints, servos and tool couplings are real MuJoCo parts. Its looks
are FarmBot's own 3D parts for the v1.7 Genesis XL (demo/farmbot_parts); they
carry no weight, and the masses here are estimates. There are no collisions,
and plants are drawn as seedlings: the map's adult heights (tomatoes reach 1 m)
would stand taller than the gantry's clearance.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import yaml

PARTS = Path(__file__).resolve().parents[2] / "farmbot_parts" / "parts.json"

# Gantry height at which the soil probe's tip touches the soil. An estimate:
# gh1's readings were calibrated at z = -435, a few cm into the bed.
SOIL_Z_MM = -400.0
# The probe goes in this far along +x from the stem.
PROBE_OFFSET_MM = 100.0
_PROBE_LENGTH = 0.075                        # FarmBot's soil sensor, below the head
_SOIL = SOIL_Z_MM / 1000 - _PROBE_LENGTH     # soil surface in the scene, m
_FLOOR = _SOIL - 0.40

# FarmBot's own layout for a Genesis XL, m: the outside of the bed, and the
# top of its walls, which carry the gantry's tracks.
_BED_X, _BED_Y, _BED_TOP, _WALL = (-0.15, 5.85), (-0.02, 2.84), -0.40, 0.04

_DRY_SOIL, _WET_SOIL = (0.56, 0.46, 0.37), (0.25, 0.18, 0.14)
_WOOD = (0.72, 0.60, 0.46)


def soil_colour(moisture: float) -> Tuple[float, float, float]:
    m = min(max(moisture, 0.0), 1.0)
    return tuple(d + (w - d) * m for d, w in zip(_DRY_SOIL, _WET_SOIL))


def read_garden(map_path, config_path) -> dict:
    """The plants, tools and limits, in mm, keyed by plant index / tool name."""
    plants = yaml.safe_load(Path(map_path).read_text(encoding="utf-8"))["plant_details"]["plants"]
    config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    return {
        "plants": {
            int(p["identifiers"]["index"]): {
                "name": p["identifiers"]["plant_name"],
                "x": float(p["position"]["x"]),
                "y": float(p["position"]["y"]),
                "water_s": float(p["plant_details"]["water_quantity"]),
            } for p in plants.values()
        },
        "tools": {name: dict(tool) for name, tool in config["tools"].items()},
        "workspace": dict(config["robot"]["workspace"]),
        "soil_z": SOIL_Z_MM,
    }


def build_scene(map_path, config_path) -> Tuple[str, dict]:
    garden = read_garden(map_path, config_path)
    tools = garden["tools"]
    parts = json.loads(PARTS.read_text(encoding="utf-8"))["bodies"]
    static = [*_bed(), *_looks("track", parts), *_rack(tools, parts)]
    for index, plant in garden["plants"].items():
        static += _plant(index, plant)
    bodies = [_robot(garden["workspace"], parts), *(_tool(n, t, parts) for n, t in tools.items())]
    welds = [w for n, t in tools.items() for w in _welds(n, t)]
    newline = "\n    "
    xml = f"""<mujoco model="growmate_gh1">
  <compiler angle="degree" eulerseq="zyx"/>
  <option timestep="0.002" integrator="implicitfast"/>
  <visual>
    <global offwidth="1600" offheight="900"/>
    <headlight ambient="0.45 0.45 0.45" diffuse="0.5 0.5 0.5" specular="0.1 0.1 0.1"/>
  </visual>
  <default>
    <geom contype="0" conaffinity="0" mass="0"/>
    <equality solref="0.004 1"/>
  </default>
  <asset>
    {newline.join(_mesh_assets(parts))}
  </asset>
  <worldbody>
    <light pos="2 -2 4" dir="0.2 0.5 -1" directional="true" diffuse="0.6 0.6 0.6"/>
    {newline.join(bodies)}
    {newline.join(static)}
  </worldbody>
  <equality>
    {newline.join(welds)}
  </equality>
  <actuator>
    <position name="x" joint="x" kp="40000" dampratio="1"/>
    <position name="y" joint="y" kp="20000" dampratio="1"/>
    <position name="z" joint="z" kp="8000" dampratio="1"/>
  </actuator>
</mujoco>
"""
    return xml, garden


# ---------- XML helpers ---------------------------------------------------------


def _nums(values: Sequence[float]) -> str:
    return " ".join(f"{v:.5g}" for v in values)


def _geom(kind: str, size: Sequence[float], rgb: Sequence[float], *,
          pos: Sequence[float] = (0, 0, 0), **attrs) -> str:
    extra = "".join(f' {k}="{v if isinstance(v, (str, int, float)) else _nums(v)}"'
                    for k, v in attrs.items())
    return (f'<geom type="{kind}" size="{_nums(size)}" pos="{_nums(pos)}" '
            f'rgba="{_nums((*rgb, 1))}"{extra}/>')


def _box(lo: Sequence[float], hi: Sequence[float], rgb, **attrs) -> str:
    """A box from corner to corner."""
    return _geom("box", [(b - a) / 2 for a, b in zip(lo, hi)], rgb,
                 pos=[(a + b) / 2 for a, b in zip(lo, hi)], **attrs)


def _rod(a: Sequence[float], b: Sequence[float], radius: float, rgb, **attrs) -> str:
    extra = "".join(f' {k}="{v}"' for k, v in attrs.items())
    return (f'<geom type="capsule" fromto="{_nums((*a, *b))}" size="{radius:.5g}" '
            f'rgba="{_nums((*rgb, 1))}"{extra}/>')


# ---------- FarmBot's 3D parts --------------------------------------------------


def _mesh_assets(parts: dict) -> List[str]:
    # "shell": the parts are looks only, and not all are watertight solids.
    return [f'<mesh name="{body}_{i}" inertia="shell" vertex="{" ".join(map(str, m["vertex"]))}" '
            f'face="{" ".join(map(str, m["face"]))}"/>'
            for body, meshes in parts.items() for i, m in enumerate(meshes)]


def _looks(body: str, parts: dict, pos: Sequence[float] = (0, 0, 0)) -> List[str]:
    return [f'<geom type="mesh" mesh="{body}_{i}" pos="{_nums(pos)}" rgba="{_nums((*m["rgb"], 1))}"/>'
            for i, m in enumerate(parts[body])]


def _weight(kg: float, half: Sequence[float], pos: Sequence[float]) -> str:
    """The mass of a solid box, given its half sizes."""
    x, y, z = (4 * h * h for h in half)
    return (f'<inertial mass="{kg}" pos="{_nums(pos)}" '
            f'diaginertia="{_nums([kg * (y + z) / 12, kg * (x + z) / 12, kg * (x + y) / 12])}"/>')


# ---------- The robot -----------------------------------------------------------


def _robot(workspace: dict, parts: dict) -> str:
    limits = {
        "x": (0, workspace["x_max"]), "y": (0, workspace["y_max"]),
        "z": (workspace["z_min"], workspace["z_max"]),
    }

    def joint(axis: str, direction: str) -> str:
        lo, hi = limits[axis]
        return (f'<joint name="{axis}" type="slide" axis="{direction}" '
                f'range="{_nums((lo / 1000 - 0.02, hi / 1000 + 0.02))}"/>')

    # The lamp strip runs along the underside of the beam.
    lamp = _box((-0.036, -0.12, 0.133), (-0.022, 2.86, 0.142), (0.95, 0.95, 0.9), name="led")
    return f"""<body name="gantry" gravcomp="1">{joint("x", "1 0 0")}
      {_weight(20, (0.03, 1.5, 0.03), (-0.03, 1.37, 0.17))}
      {"".join(_looks("gantry", parts))}{lamp}
      <body name="carriage" gravcomp="1">{joint("y", "0 1 0")}
        {_weight(4, (0.08, 0.07, 0.06), (0, 0, 0.2))}
        {"".join(_looks("carriage", parts))}
        <body name="utm" gravcomp="1">{joint("z", "0 0 1")}
          {_weight(2, (0.02, 0.02, 0.5), (0, 0.045, 0.5))}
          {"".join(_looks("utm", parts))}
        </body>
      </body>
    </body>"""


# ---------- Tools ---------------------------------------------------------------


def _at(tool: dict) -> List[float]:
    return [tool["x"] / 1000, tool["y"] / 1000, tool["z"] / 1000]


def _tool(name: str, tool: dict, parts: dict) -> str:
    return (f'<body name="{name}" pos="{_nums(_at(tool))}" gravcomp="1"><freejoint/>'
            f'{_weight(0.3, (0.035, 0.035, 0.01), (0, 0, -0.01))}{"".join(_looks(name, parts))}</body>')


def _welds(name: str, tool: dict) -> List[str]:
    """A tool is held by the rack or by the head; the robot switches between."""
    return [
        f'<weld name="{name}_rack" body1="world" body2="{name}" '
        f'relpose="{_nums(_at(tool))} 1 0 0 0"/>',
        f'<weld name="{name}_head" body1="utm" body2="{name}" '
        f'relpose="0 0 0 1 0 0 0" active="false"/>',
    ]


def _rack(tools: Dict[str, dict], parts: dict) -> List[str]:
    """FarmBot's three-slot tool bays, side by side on a board behind the bed wall."""
    ys = sorted(t["y"] / 1000 for t in tools.values())
    x, _, z = _at(next(iter(tools.values())))
    middles = [ys[0] + 0.1 + 0.3 * k for k in range(math.ceil(len(ys) / 3))]
    looks = [geom for y in middles for geom in _looks("toolbay", parts, (x, y, z))]
    return looks + [_box((_BED_X[0] + _WALL, middles[0] - 0.15, _BED_TOP - 0.05),
                         (x - 0.105, middles[-1] + 0.15, z - 0.015), _WOOD)]


# ---------- The bed -------------------------------------------------------------


def _bed() -> List[str]:
    (x0, x1), (y0, y1), t = _BED_X, _BED_Y, _WALL
    return [
        _geom("plane", (12, 12, 0.1), (0.55, 0.58, 0.56), pos=(2.8, 1.4, _FLOOR), name="floor"),
        _box((x0 + t, y0 + t, _FLOOR), (x1 - t, y1 - t, _SOIL), _DRY_SOIL, name="bed_soil"),
        _box((x0, y0, _FLOOR), (x0 + t, y1, _BED_TOP), _WOOD),
        _box((x1 - t, y0, _FLOOR), (x1, y1, _BED_TOP), _WOOD),
        _box((x0, y0, _FLOOR), (x1, y0 + t, _BED_TOP), _WOOD),
        _box((x0, y1 - t, _FLOOR), (x1, y1, _BED_TOP), _WOOD),
    ]


# ---------- Plants --------------------------------------------------------------


def _plant(index: int, plant: dict) -> List[str]:
    x, y = plant["x"] / 1000, plant["y"] / 1000
    parts = [_geom("cylinder", (0.13, 0.004), _DRY_SOIL, pos=(x, y, _SOIL), name=f"soil_{index}")]
    turn = index * 137.5   # so neighbours don't look copied
    scale = 0.9 + 0.2 * ((index * 0.618) % 1)

    def stem(height: float, radius: float, rgb) -> str:
        return _rod((x, y, _SOIL), (x, y, _SOIL + height * scale), radius, rgb,
                    name=f"plant_{index}")

    def leaves(count: int, height: float, length: float, width: float, tilt: float,
               rgb, start: float = 0.0) -> List[str]:
        """A ring of flat leaves growing outwards from the stem."""
        out = []
        for k in range(count):
            yaw = turn + start + 360 * k / count
            a, b = math.radians(yaw), math.radians(tilt)
            reach = length * scale / 2
            out.append(_geom(
                "ellipsoid", (reach, width * scale / 2, 0.004), rgb,
                pos=(x + math.cos(a) * math.cos(b) * reach, y + math.sin(a) * math.cos(b) * reach,
                     _SOIL + height * scale + math.sin(b) * reach),
                euler=(yaw, -tilt, 0)))
        return out

    def fruit(count: int, height: float, reach: float, radius: float, colours) -> List[str]:
        out = []
        for k in range(count):
            a = math.radians(turn + 40 + 360 * k / count)
            out.append(_geom("sphere", (radius,), colours[k % len(colours)], pos=(
                x + math.cos(a) * reach, y + math.sin(a) * reach, _SOIL + height * scale)))
        return out

    name = plant["name"].lower()
    if "lettuce" in name:
        light, mid = (0.62, 0.82, 0.35), (0.42, 0.68, 0.26)
        return parts + [
            _geom("ellipsoid", (0.024, 0.024, 0.034), light, pos=(x, y, _SOIL + 0.03),
                  name=f"plant_{index}"),
            *leaves(7, 0.008, 0.085, 0.055, 22, mid), *leaves(6, 0.012, 0.062, 0.045, 50, light, 25)]
    if "scallion" in name:
        green = (0.28, 0.60, 0.30)
        blades = []
        for k in range(6):
            a = math.radians(turn + 60 * k)
            blades.append(_rod((x, y, _SOIL + 0.02),
                               (x + math.cos(a) * 0.035, y + math.sin(a) * 0.035,
                                _SOIL + (0.12 + 0.01 * (k % 3)) * scale), 0.0035, green))
        return parts + [stem(0.045, 0.008, (0.90, 0.93, 0.82)), *blades]
    if "marigold" in name:
        green, orange = (0.25, 0.50, 0.22), (0.98, 0.58, 0.10)
        flowers = fruit(3, 0.105, 0.040, 0.017, [orange, (1.0, 0.75, 0.15)])
        return parts + [stem(0.115, 0.004, green), *leaves(6, 0.03, 0.075, 0.03, 20, green),
                        *leaves(5, 0.06, 0.055, 0.025, 40, green, 30), *flowers,
                        _geom("sphere", (0.021,), orange, pos=(x, y, _SOIL + 0.118 * scale))]
    if "pepper" in name:
        green = (0.16, 0.42, 0.20)
        return parts + [stem(0.13, 0.005, green), *leaves(5, 0.05, 0.085, 0.040, 15, green),
                        *leaves(5, 0.09, 0.070, 0.036, 30, green, 36),
                        *fruit(3, 0.062, 0.042, 0.013, [(0.85, 0.15, 0.12), (0.98, 0.78, 0.15)])]
    if "tomato" in name:
        green = (0.22, 0.48, 0.20)
        return parts + [stem(0.15, 0.005, green), *leaves(5, 0.04, 0.090, 0.035, 10, green),
                        *leaves(5, 0.08, 0.080, 0.032, 20, green, 36),
                        *leaves(4, 0.12, 0.055, 0.026, 35, green, 10),
                        *fruit(4, 0.070, 0.036, 0.013, [(0.88, 0.16, 0.12)])]
    # Basil and spearmint: small leafy bushes.
    green = (0.30, 0.62, 0.42) if "mint" in name else (0.30, 0.65, 0.22)
    return parts + [stem(0.095, 0.004, green), *leaves(5, 0.025, 0.075, 0.042, 15, green),
                    *leaves(5, 0.055, 0.062, 0.036, 28, green, 36),
                    *leaves(4, 0.085, 0.042, 0.026, 45, green, 15)]
