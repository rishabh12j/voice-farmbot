"""The plant models must fit this garden, and be light enough for a web page.

    python demo/tests/test_plants.py
"""

from __future__ import annotations

import json
import math
import sys

import numpy as np

from _harness import GH1_CONFIG, GH1_MAP, REPO, run_tests

from growmate_demo.scene import plant_looks, read_garden  # noqa: E402

FOLDER = REPO / "demo" / "plants" / "models"
MODELS = json.loads((FOLDER / "plants.json").read_text(encoding="utf-8"))["models"]
RAW = (FOLDER / "plants.bin").read_bytes()
GARDEN = read_garden(GH1_MAP, GH1_CONFIG)
LOOKS = plant_looks(GARDEN)

# The tallest a plant can be before a tool on its way to the rack would hit it
# (test_scene.py checks that against the real parts).
TALLEST = 0.18


def arrays(model):
    """One model's vertices (m), normals, texture coordinates, shades and triangles."""
    def part(name, kind, width):
        return np.frombuffer(RAW, kind, model["vertices"] * width, model[name]).reshape(-1, width)
    return (part("position", "<i2", 3) * 1e-5, part("normal", "i1", 3) / 127.0,
            part("uv", "<u2", 2) / 65535.0, part("shade", "u1", 3) / 255.0,
            np.frombuffer(RAW, "<u2", model["triangles"] * 3, model["index"]).reshape(-1, 3))


def test_every_plant_in_the_map_gets_a_model_of_its_own_kind():
    assert set(LOOKS) == set(GARDEN["plants"]) and len(LOOKS) == 56
    for index, look in LOOKS.items():
        assert MODELS[look["model"]]["plant"] == GARDEN["plants"][index]["name"], index


def test_plants_of_a_kind_do_not_all_look_the_same():
    for name in {p["name"] for p in GARDEN["plants"].values()}:
        mine = [LOOKS[i] for i, p in GARDEN["plants"].items() if p["name"] == name]
        assert len({look["model"] for look in mine}) >= min(len(mine), 2), name
        assert len({round(look["turn"]) for look in mine}) == len(mine), name


def test_plants_stand_on_the_soil_and_under_the_tools():
    for index, look in LOOKS.items():
        z = arrays(MODELS[look["model"]])[0][:, 2] * look["scale"]
        assert -0.012 <= z.min() <= 0.001, f"{look['model']} starts at {z.min():.3f}"
        assert 0.07 <= z.max() <= TALLEST, f"{look['model']} is {z.max():.3f} tall"
        assert abs(z.max() - look["height"]) < 0.001, look["model"]


def test_weeds_are_small_and_look_different():
    weeds = {name: m for name, m in MODELS.items() if m["plant"] == "Nettle"}
    assert len(weeds) >= 2
    for name, model in weeds.items():
        at = arrays(model)[0]
        assert -0.012 <= at[:, 2].min() <= 0.001 and 0.05 <= at[:, 2].max() < 0.09, name
        assert np.hypot(at[:, 0], at[:, 1]).max() < 0.06, name      # clear of the nearest stem
        assert model["triangles"] < 3000, name


def test_neighbours_do_not_grow_through_each_other():
    """Leaves may touch, but a plant must not reach another plant's stem."""
    reach = {i: LOOKS[i]["scale"] * np.hypot(*arrays(MODELS[LOOKS[i]["model"]])[0][:, :2].T).max()
             for i in LOOKS}
    plants = GARDEN["plants"]
    for i, a in plants.items():
        gap, j = min((math.dist((a["x"], a["y"]), (b["x"], b["y"])) / 1000, j)
                     for j, b in plants.items() if j != i)
        assert reach[i] + reach[j] < 1.12 * gap, f"{a['name']} {i} and {j}: {reach[i]:.3f} + {reach[j]:.3f} in {gap:.3f}"


def test_models_are_sound():
    for name, model in MODELS.items():
        position, normal, uv, shade, index = arrays(model)
        assert index.max() == len(position) - 1, name
        assert np.abs(np.linalg.norm(normal, axis=1) - 1).max() < 0.03, name
        assert shade.min() > 0.05 and shade.max() > 0.8, name
        a, b, c = (position[index[:, k]] for k in range(3))
        flat = np.linalg.norm(np.cross(b - a, c - a), axis=1) < 1e-10
        assert flat.mean() < 0.06, f"{name}: {flat.mean():.0%} of triangles have no area"
        assert 0 <= uv.min() and uv.max() <= 1, name


def test_the_garden_is_light_enough():
    triangles = sum(MODELS[look["model"]]["triangles"] for look in LOOKS.values())
    assert triangles < 260_000, triangles
    assert len(RAW) < 1.8e6, len(RAW)
    images = sum(p.stat().st_size for p in FOLDER.glob("*.webp"))
    assert 0 < images < 1.6e6, images


if __name__ == "__main__":
    sys.exit(run_tests(globals()))
