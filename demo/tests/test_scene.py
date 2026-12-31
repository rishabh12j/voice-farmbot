"""The MuJoCo scene must be the gh1 greenhouse, not a lookalike.

    python demo/tests/test_scene.py
"""

from __future__ import annotations

import math
import sys

import yaml

from _harness import GH1_CONFIG, GH1_MAP, run_tests

import mujoco  # noqa: E402

from growmate_demo.scene import PROBE_OFFSET_MM, build_scene  # noqa: E402

XML, GARDEN = build_scene(GH1_MAP, GH1_CONFIG)
MODEL = mujoco.MjModel.from_xml_string(XML)
DATA = mujoco.MjData(MODEL)
mujoco.mj_forward(MODEL, DATA)

PLANTS = [
    (p["identifiers"]["index"], p["identifiers"]["plant_name"],
     p["position"]["x"], p["position"]["y"])
    for p in yaml.safe_load(GH1_MAP.read_text())["plant_details"]["plants"].values()
]
CONFIG = yaml.safe_load(GH1_CONFIG.read_text(encoding="utf-8"))


def near(a, b, tol=1.0):
    return math.dist(a, b) <= tol


def test_plants_match_the_map():
    assert len(PLANTS) == 56 and len(GARDEN["plants"]) == 56
    for index, name, x, y in PLANTS:
        got = GARDEN["plants"][index]
        assert got["name"] == name and near((got["x"], got["y"]), (x, y)), index
        for part in ("soil", "plant"):
            pos = DATA.geom(f"{part}_{index}").xpos * 1000
            assert near(pos[:2], (x, y)), f"{part}_{index} at {pos}"


def test_tools_match_the_config():
    assert set(GARDEN["tools"]) == set(CONFIG["tools"]) and len(GARDEN["tools"]) == 5
    for name, tool in CONFIG["tools"].items():
        assert GARDEN["tools"][name]["index"] == tool["index"]
        assert near(DATA.body(name).xpos * 1000, (tool["x"], tool["y"], tool["z"])), name


def test_robot_starts_at_home_and_can_reach_everything():
    assert near(DATA.body("utm").xpos * 1000, (0, 0, 0))
    for axis, (lo, hi) in CONFIG["safety"]["workspace_bounds"].items():
        got = MODEL.joint(axis).range * 1000
        assert got[0] <= lo and got[1] >= hi, f"{axis}: {got}"


def test_probe_offset_hits_right_plant():
    for index, _, x, y in PLANTS:
        nearest = min(PLANTS, key=lambda p: math.dist((x + PROBE_OFFSET_MM, y), p[2:]))
        assert nearest[0] == index, f"{index} -> {nearest[0]}"
        assert x + PROBE_OFFSET_MM <= CONFIG["safety"]["workspace_bounds"]["x"][1]


def test_plants_clear_the_travelling_tools():
    """Tools can pass over the bed as low as z=-205, on the way to and from the
    rack. A plant drawn taller than that would visibly be driven through."""
    lowest_tool_part = min(
        DATA.geom(g).xpos[2] - DATA.body(name).xpos[2] - MODEL.geom(g).size.max()
        for name in GARDEN["tools"] for g in range(MODEL.ngeom)
        if MODEL.geom(g).bodyid[0] == MODEL.body(name).id)
    rack_travel = max(t["z"] for t in GARDEN["tools"].values()) / 1000 + 0.08
    checked = 0
    for g in range(MODEL.ngeom):
        geom, pos = MODEL.geom(g), DATA.geom(g).xpos
        near_plant = min(math.dist(pos[:2] * 1000, p[2:]) for p in PLANTS) < 130
        if geom.bodyid[0] == 0 and near_plant and not geom.name.startswith(("soil_", "bed", "floor")):
            top = pos[2] + geom.size.max()
            assert top < rack_travel + lowest_tool_part, f"{geom.name or g} top {top:.3f}"
            checked += 1
    assert checked > 5 * len(PLANTS)


if __name__ == "__main__":
    sys.exit(run_tests(globals()))
