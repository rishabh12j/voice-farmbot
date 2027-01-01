"""Builds the MuJoCo scene: the gh1 greenhouse from its map and config, or a
visitor's own bed.

Positions are in metres with the robot's own origin, so world (x, y, z) is the
gantry position / 1000. z = 0 is the top of travel.

The robot's joints, servos and tool couplings are real MuJoCo parts. Its looks
are FarmBot's own 3D parts for the v1.7 Genesis XL (demo/farmbot_parts); they
carry no weight, and the masses here are estimates. There are no collisions.

MuJoCo has a plain post for each plant; the page draws a realistic one from
demo/plants in its place. They are young plants: the map's adult heights
(tomatoes reach 1 m) would stand taller than the gantry's clearance.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import yaml

PARTS = Path(__file__).resolve().parents[2] / "farmbot_parts" / "parts.json"
PLANTS = Path(__file__).resolve().parents[2] / "plants" / "models" / "plants.json"

# Shapes that only stand in for something the page draws with its own models.
STAND_IN_GROUP = 3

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
_REACH_MM = (5691.2, 2734.0)                 # how far the robot goes over that bed
# The track and gantry have detail only at their ends. For a smaller bed, what
# lies past these points (x along the track, y across it, m) slides in.
_FAR_X, _FAR_Y = 2.7, 1.4

_DRY_SOIL, _WET_SOIL = (0.56, 0.46, 0.37), (0.25, 0.18, 0.14)
_LEAF = (0.30, 0.58, 0.25)
_WOOD = (0.72, 0.60, 0.46)
_TRAY = (0.16, 0.17, 0.18)
# Roughly the seeds' own colours, lightest to darkest along the tray.
_SEEDS = ((0.90, 0.85, 0.72), (0.18, 0.15, 0.13), (0.42, 0.28, 0.18), (0.12, 0.12, 0.13),
          (0.80, 0.66, 0.40), (0.93, 0.83, 0.55), (0.86, 0.74, 0.52))
_NEEDLE = 0.072                              # FarmBot's seeder, below the head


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
        "seeds": {kind: (at["x"], at["y"], at["z"])
                  for kind, at in config.get("seeding", {}).get("seeds", {}).items()},
        "soil_z": SOIL_Z_MM,
        "probe_z": float(config.get("soil", {}).get("probe_z") or config["robot"]["workspace"]["z_min"]),
    }


def build_scene(map_path, config_path) -> Tuple[str, dict]:
    garden = read_garden(map_path, config_path)
    parts = json.loads(PARTS.read_text(encoding="utf-8"))["bodies"]
    posts = [post for index, look in plant_looks(garden).items()
             for post in _plant(index, garden["plants"][index], look["height"])]
    return _scene(garden["tools"], garden["workspace"], parts, posts), garden


def garden_scene(config: dict, parts: dict) -> str:
    """A visitor's bed; ``config`` comes from ``Garden.fit``. Its plants come
    and go, so only the page has them."""
    workspace = config["robot"]["workspace"]
    short = [round((full - workspace[key]) / 1000, 4) for full, key in zip(_REACH_MM, ("x_max", "y_max"))]
    fitted = {body: [{**m, "vertex": _slide_in(m["vertex"], *short)} for m in meshes]
              if body in ("track", "gantry") else meshes for body, meshes in parts.items()}
    return _scene(config["tools"], workspace, fitted, _seed_tray(config["seeding"]["seeds"]), *short)


def _slide_in(vertex: List[float], short_x: float, short_y: float) -> List[float]:
    if not (short_x or short_y):
        return vertex
    moved = list(vertex)
    for i in range(0, len(vertex), 3):
        if vertex[i] > _FAR_X:
            moved[i] = round(vertex[i] - short_x, 5)
        if vertex[i + 1] > _FAR_Y:
            moved[i + 1] = round(vertex[i + 1] - short_y, 5)
    return moved


def _scene(tools: Dict[str, dict], workspace: dict, parts: dict, extras: List[str],
           short_x: float = 0.0, short_y: float = 0.0) -> str:
    """``short_x``, ``short_y``: how much smaller the bed is than a Genesis XL's, m."""
    static = [*_bed(short_x, short_y), *_looks("track", parts), *_rack(tools, parts), *extras]
    bodies = [_robot(workspace, parts, short_y), *(_tool(n, t, parts) for n, t in tools.items())]
    welds = [w for n, t in tools.items() for w in _welds(n, t)]
    newline = "\n    "
    return f"""<mujoco model="growmate_gh1">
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


def _robot(workspace: dict, parts: dict, short_y: float) -> str:
    limits = {
        "x": (0, workspace["x_max"]), "y": (0, workspace["y_max"]),
        "z": (workspace["z_min"], workspace["z_max"]),
    }

    def joint(axis: str, direction: str) -> str:
        lo, hi = limits[axis]
        return (f'<joint name="{axis}" type="slide" axis="{direction}" '
                f'range="{_nums((lo / 1000 - 0.02, hi / 1000 + 0.02))}"/>')

    # The lamp strip runs along the underside of the beam.
    lamp = _box((-0.036, -0.12, 0.133), (-0.022, 2.86 - short_y, 0.142), (0.95, 0.95, 0.9), name="led")
    return f"""<body name="gantry" gravcomp="1">{joint("x", "1 0 0")}
      {_weight(20, (0.03, 1.5 - short_y / 2, 0.03), (-0.03, 1.37 - short_y / 2, 0.17))}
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


def _seed_tray(seeds: Dict[str, dict]) -> List[str]:
    """A tray on a post beside the tool rack, with a pocket for each kind of seed."""
    places = [_at(seed) for seed in seeds.values()]
    x, z = places[0][0], places[0][2] - _NEEDLE         # where the needle's tip stops
    first, last = places[0][1], places[-1][1]
    return [
        _box((x - 0.02, first - 0.02, z - 0.02), (x + 0.02, last + 0.02, z - 0.001), _TRAY, name="seed_tray"),
        _box((x - 0.01, (first + last) / 2 - 0.02, _SOIL - 0.05), (x + 0.01, (first + last) / 2 + 0.02, z - 0.02),
             _WOOD, name="seed_post"),
        *(_geom("cylinder", (0.011, 0.001), colour, pos=(x, y, z), name=f"seeds_{kind}")
          for kind, (_, y, _), colour in zip(seeds, places, _SEEDS)),
    ]


# ---------- The bed -------------------------------------------------------------


def _bed(short_x: float, short_y: float) -> List[str]:
    (x0, x1), (y0, y1), t = _BED_X, _BED_Y, _WALL
    x1, y1 = x1 - short_x, y1 - short_y
    return [
        _geom("plane", (12, 12, 0.1), (0.55, 0.58, 0.56), pos=(2.8, 1.4, _FLOOR), name="floor"),
        _box((x0 + t, y0 + t, _FLOOR), (x1 - t, y1 - t, _SOIL), _DRY_SOIL, name="bed_soil", group=STAND_IN_GROUP),
        _box((x0, y0, _FLOOR), (x0 + t, y1, _BED_TOP), _WOOD),
        _box((x1 - t, y0, _FLOOR), (x1, y1, _BED_TOP), _WOOD),
        _box((x0, y0, _FLOOR), (x1, y0 + t, _BED_TOP), _WOOD),
        _box((x0, y1 - t, _FLOOR), (x1, y1, _BED_TOP), _WOOD),
    ]


# ---------- Plants --------------------------------------------------------------


def plant_looks(garden: dict) -> Dict[int, dict]:
    """Which model the page draws for each plant, and how. Neighbours of a kind
    get different models, turns and sizes, so they don't look copied."""
    models = json.loads(PLANTS.read_text(encoding="utf-8"))["models"]
    looks, seen = {}, {}
    for index, plant in garden["plants"].items():
        kinds = [name for name, model in models.items() if model["plant"] == plant["name"]]
        nth = seen[plant["name"]] = seen.get(plant["name"], -1) + 1
        name = kinds[nth % len(kinds)]
        scale = round(0.90 + 0.10 * ((index * 0.618) % 1), 3)
        looks[index] = {"model": name, "turn": round(index * 137.508 % 360, 1), "scale": scale,
                        "height": models[name]["height"] * scale}
    return looks


def _plant(index: int, plant: dict, height: float) -> List[str]:
    """A post as tall as the plant, on the patch of soil its water goes to."""
    x, y = plant["x"] / 1000, plant["y"] / 1000
    return [_geom("cylinder", (0.13, 0.004), _DRY_SOIL, pos=(x, y, _SOIL), name=f"soil_{index}", group=STAND_IN_GROUP),
            _geom("cylinder", (0.02, height / 2), _LEAF, pos=(x, y, _SOIL + height / 2), name=f"plant_{index}",
                  group=STAND_IN_GROUP)]
