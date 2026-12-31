"""The MuJoCo scene must be the gh1 greenhouse, not a lookalike.

    python demo/tests/test_scene.py
"""

from __future__ import annotations

import math
import sys

import yaml

from _harness import GH1_CONFIG, GH1_MAP, run_tests

import mujoco  # noqa: E402

from growmate_demo.scene import (  # noqa: E402
    PROBE_OFFSET_MM, SOIL_Z_MM, STAND_IN_GROUP, build_scene, plant_looks)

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


def heights(geom):
    """Lowest and highest z of a shape, in metres."""
    g, z_axis, at = MODEL.geom(geom), DATA.geom(geom).xmat.reshape(3, 3)[2], DATA.geom(geom).xpos[2]
    if g.type[0] == mujoco.mjtGeom.mjGEOM_MESH:
        start, count = MODEL.mesh_vertadr[g.dataid[0]], MODEL.mesh_vertnum[g.dataid[0]]
        z = MODEL.mesh_vert[start:start + count] @ z_axis + at
        return z.min(), z.max()
    return at - g.size.max(), at + g.size.max()


def shapes_of(body):
    found = [g for g in range(MODEL.ngeom) if MODEL.geom(g).bodyid[0] == MODEL.body(body).id]
    assert found, body
    return found


def test_robot_and_tools_are_farmbots_own_parts():
    for body in ("gantry", "carriage", "utm", *GARDEN["tools"]):
        kinds = {MODEL.geom(g).type[0] for g in shapes_of(body) if MODEL.geom(g).name != "led"}
        assert kinds == {mujoco.mjtGeom.mjGEOM_MESH}, f"{body}: {kinds}"


def test_probe_tip_touches_the_soil_at_soil_z():
    tip = min(heights(g)[0] for g in shapes_of("soil_sensor")) - DATA.body("soil_sensor").xpos[2]
    surface = heights_of_box_top("bed_soil")
    assert abs(SOIL_Z_MM / 1000 + tip - surface) < 0.001, f"tip {tip:.4f}, soil {surface:.4f}"


def heights_of_box_top(name):
    return DATA.geom(name).xpos[2] + MODEL.geom(name).size[2]


def test_tools_meet_the_head():
    """At the head's position a tool must touch it, not float below or sink in."""
    head = min(heights(g)[0] for g in shapes_of("utm")) - DATA.body("utm").xpos[2]
    for name in GARDEN["tools"]:
        top = max(heights(g)[1] for g in shapes_of(name)) - DATA.body(name).xpos[2]
        assert -0.001 < top - head < 0.03, f"{name}: top {top:.4f}, head {head:.4f}"


def test_new_looks_do_not_change_the_weights():
    weights = {"gantry": 20, "carriage": 4, "utm": 2, **{name: 0.3 for name in GARDEN["tools"]}}
    for body, kg in weights.items():
        assert abs(MODEL.body(body).mass[0] - kg) < 1e-9, f"{body}: {MODEL.body(body).mass[0]}"


def test_plants_clear_the_travelling_tools():
    """Tools can pass over the bed as low as z=-205, on the way to and from the
    rack. A plant drawn taller than that would visibly be driven through."""
    lowest_tool_part = min(heights(g)[0] - DATA.body(name).xpos[2]
                           for name in GARDEN["tools"] for g in shapes_of(name))
    rack_travel = max(t["z"] for t in GARDEN["tools"].values()) / 1000 + 0.08
    for index, *_ in PLANTS:
        top = heights(f"plant_{index}")[1]
        assert top < rack_travel + lowest_tool_part, f"plant_{index} top {top:.3f}"


def test_stand_ins_are_as_tall_as_the_plants_the_page_draws():
    """MuJoCo has one plain post per plant; the page draws the real models."""
    soil = heights_of_box_top("bed_soil")
    looks = plant_looks(GARDEN)
    for index, *_ in PLANTS:
        for part in ("plant", "soil"):
            assert MODEL.geom(f"{part}_{index}").group[0] == STAND_IN_GROUP
        low, high = heights(f"plant_{index}")
        assert abs(low - soil) < 0.001 and abs(high - soil - looks[index]["height"]) < 0.001, index


if __name__ == "__main__":
    sys.exit(run_tests(globals()))
