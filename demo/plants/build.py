"""Build the garden's plant models and soil pictures.

    python -m venv venv-plants                      (Python 3.10 or newer)
    venv-plants/Scripts/python -m pip install -r demo/plants/requirements.txt
    venv-plants/Scripts/python demo/plants/build.py

Only needed after changing a plant: the results in models/ are kept in the
repo. See README.md for where the photos come from.
"""

from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import species  # noqa: E402
from atlas import BASIL, PETAL, Atlas, cutout, flatten_leaf, flatten_petal, skin, spread, veins  # noqa: E402
from shapes import ambient  # noqa: E402

CACHE, OUT = HERE / ".cache", HERE / "models"
POLYHAVEN = "https://dl.polyhaven.org/file/ph-assets"
COMMONS = "https://upload.wikimedia.org/wikipedia/commons"
PHOTOS = {
    "nettle_plant_diff_2k.jpg": (f"{POLYHAVEN}/Models/jpg/2k/nettle_plant/nettle_plant_diff_2k.jpg",
                                 "7baf0c5bf0695ddbba590baba686e284803244703959092526eb2bc226724351"),
    "nettle_plant_alpha_2k.png": (f"{POLYHAVEN}/Models/png/2k/nettle_plant/nettle_plant_alpha_2k.png",
                                  "0efece04fcc2780e7a13cd92ad3acd8eb7ad5f84fc4b66beb4402af06b229434"),
    "farm_soil_diff_1k.jpg": (f"{POLYHAVEN}/Textures/jpg/1k/farm_soil/farm_soil_diff_1k.jpg",
                              "bfa2850109d1018ecb25342d9f17a5a81e826f7c67edfcaa7c878b60e62cc010"),
    "farm_soil_nor_gl_1k.jpg": (f"{POLYHAVEN}/Textures/jpg/1k/farm_soil/farm_soil_nor_gl_1k.jpg",
                                "d67b68bf19c1176af28b19cbc55e13365ef4653faa7a00650fe9ffed5e03b35a"),
    "basil.jpg": (f"{COMMONS}/d/df/Basil_%284164304153%29.jpg",
                  "05e961fb5436a03225b5606cb41989e2a69d177219ce1705d61a8bdc5e7ae7cb"),
    "marigold.jpg": (f"{COMMONS}/1/1a/French_marigold%2C_Beechview%2C_2022-08-21.jpg",
                     "7d4eeca424f75cb37aecff58c794c5566a2eca2f9dcf1efe417cc5a8a1175a6e"),
}

# Name in the garden's map (or the game's) -> its models.
PLANTS = {
    "Tomato": [lambda a, c, seed=s: species.tomato(a, c, seed) for s in (1, 2, 3)],
    "Mixed Pepper": [lambda a, c, seed=s, skin=k: species.pepper(a, c, seed, skin)
                     for s, k in ((1, "red pepper skin"), (2, "yellow pepper skin"), (3, "red pepper skin"))],
    "Lettuce_little_gem": [lambda a, c, seed=s: species.lettuce(a, c, seed) for s in (1, 2, 3)],
    "Basil": [lambda a, c, seed=s: species.basil(a, c, seed) for s in (1, 2)],
    "Spearmint": [lambda a, c: species.mint(a, c, 1)],
    "Marigold": [lambda a, c, seed=s, p=p: species.marigold(a, c, seed, p)
                 for s, p in ((1, "red petal"), (2, "orange petal"), (3, "red petal"))],
    "Scallion": [lambda a, c, seed=s: species.scallion(a, c, seed) for s in (1, 2, 3)],
    # The weed in the game. Last, so that adding it left the plants' data as it was.
    "Nettle": [lambda a, c, seed=s: species.nettle(a, c, seed) for s in (1, 2, 3)],
}


def photo(name: str) -> Path:
    url, sha256 = PHOTOS[name]
    path = CACHE / name
    if not path.exists():
        CACHE.mkdir(exist_ok=True)
        request = urllib.request.Request(url, headers={"User-Agent": "plant-model-builder/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            path.write_bytes(response.read())
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
        raise SystemExit(f"{name} is not the file this was built from")
    return path


def pixels(name: str) -> np.ndarray:
    return np.asarray(Image.open(photo(name)).convert("RGB"), np.float32) / 255


def helios_leaf(name: str) -> Path:
    import pyhelios
    return next(Path(pyhelios.__file__).parent.rglob(f"plantarchitecture/assets/textures/{name}"))


def make_atlas() -> tuple:
    atlas, cuts = Atlas(), {}
    for name, file, gain in (("lettuce", "RomaineLettuceLeaf.png", (1.12, 1.10, 1.1)), ("tomato", "TomatoLeaf_blade.png", (1.50, 1.42, 1.15)),
                             ("pepper", "CapsicumLeaf.png", (1.35, 1.38, 1.1))):
        cuts[name] = cutout(helios_leaf(file), 496)
        atlas.add(name, np.clip(cuts[name][0] * np.array(gain, np.float32), 0, 1))

    leaf = calm(flatten_leaf(pixels("basil.jpg"), BASIL["left"], BASIL["middle"], BASIL["right"], 496, 248))
    atlas.add("basil", np.clip(leaf * veins(496, 248, 6, 0.42) * np.array([0.74, 0.84, 0.8]), 0, 1).astype(np.float32))

    corner = (slice(1250, 1750), slice(740, 1240))      # one leaf of the scan
    solid = np.asarray(Image.open(photo("nettle_plant_alpha_2k.png")).convert("L")) > 200
    nettle = pixels("nettle_plant_diff_2k.jpg")
    nettle[corner] = spread(nettle[corner], solid[corner] & (nettle[corner].max(-1) > 0.12))
    # The clean middle of the scanned leaf, without its ragged edge.
    flat = flatten_leaf(nettle, [(1000, 1690), (890, 1660), (850, 1560), (930, 1420), (1000, 1310)],
                        [(1000, 1690), (990, 1550), (1000, 1420), (1000, 1310)],
                        [(1000, 1690), (1100, 1660), (1130, 1560), (1060, 1420), (1000, 1310)], 496, 248)
    atlas.add("mint", np.clip(flat * veins(496, 248, 8, 0.32) * np.array([1.45, 1.62, 1.25]), 0, 1).astype(np.float32))
    small = flat[::2, ::2]
    atlas.add("marigold leaf", np.clip(small * veins(small.shape[1], small.shape[0], 6, 0.5) * np.array([1.05, 1.30, 1.0]), 0, 1).astype(np.float32))

    flower = pixels("marigold.jpg")
    red = flatten_petal(flower, PETAL["left"], PETAL["right"], PETAL["tip"], 248, 184)
    atlas.add("red petal", red)
    light = red @ np.array([0.30, 0.65, 0.05], np.float32)
    light = ((light - light.min()) / np.ptp(light))[..., None]
    atlas.add("orange petal", np.array([0.93, 0.40, 0.02], np.float32) * (1 - light) + np.array([1.0, 0.74, 0.12], np.float32) * light)

    fine = ((6, 24), (24, 64), (64, 100))       # streaks that run along a stem
    atlas.add("scallion", skin(496, 64, [(0, (0.93, 0.92, 0.84)), (0.16, (0.93, 0.95, 0.84)), (0.30, (0.70, 0.83, 0.50)),
                                         (0.42, (0.42, 0.64, 0.32)), (0.7, (0.33, 0.55, 0.33)), (0.95, (0.42, 0.58, 0.31)),
                                         (1, (0.66, 0.62, 0.36))], 5, 0.05, fine))
    for k, (name, low, high) in enumerate((
            ("tomato stem", (0.36, 0.44, 0.20), (0.42, 0.58, 0.24)), ("pepper stem", (0.30, 0.42, 0.18), (0.36, 0.58, 0.22)),
            ("basil stem", (0.48, 0.56, 0.28), (0.50, 0.70, 0.30)), ("mint stem", (0.42, 0.32, 0.26), (0.40, 0.58, 0.28)),
            ("marigold stem", (0.38, 0.34, 0.22), (0.34, 0.52, 0.24)))):
        atlas.add(name, skin(120, 24, [(0, low), (1, high)], 20 + k, 0.06, fine))
    for k, (name, stalk, end) in enumerate((
            ("tomato skin", (0.86, 0.26, 0.08), (0.80, 0.09, 0.05)), ("green tomato skin", (0.40, 0.58, 0.22), (0.62, 0.72, 0.34)),
            ("red pepper skin", (0.70, 0.07, 0.04), (0.78, 0.07, 0.05)), ("yellow pepper skin", (0.92, 0.62, 0.05), (0.96, 0.70, 0.06)),
            ("green pepper skin", (0.14, 0.38, 0.09), (0.20, 0.46, 0.12)), ("lettuce base", (0.80, 0.84, 0.60), (0.86, 0.88, 0.70)),
            ("stamen", (0.86, 0.45, 0.03), (0.99, 0.72, 0.10)))):
        atlas.add(name, skin(56, 40, [(0, stalk), (0.35, end), (1, end)], 40 + k, 0.025))
    return atlas, cuts


def calm(leaf: np.ndarray) -> np.ndarray:
    """Turn the camera flash's white glare back into leaf green, without hard edges."""
    glare = Image.fromarray((np.clip((leaf.min(-1) - 0.10) / 0.22, 0, 1) * 255).astype(np.uint8))
    glare = np.asarray(glare.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(9)), np.float32)[..., None] / 255
    soft = Image.fromarray((leaf * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(3))
    fine = leaf.mean(-1, keepdims=True) / (np.asarray(soft, np.float32).mean(-1, keepdims=True) / 255 + 0.01)
    green = np.median(leaf[glare[..., 0] < 0.1], 0)
    return leaf * (1 - glare) + green * np.clip(fine, 0.8, 1.2) * glare


def even(soil: Image.Image) -> Image.Image:
    """Take out the photo's own dark patches: on the page, dark means watered."""
    w, h = soil.size
    around = Image.new("RGB", (3 * w, 3 * h))       # it repeats, so blur it across its edges
    for k in range(9):
        around.paste(soil, (k % 3 * w, k // 3 * h))
    soft = np.asarray(around.filter(ImageFilter.GaussianBlur(28)).crop((w, h, 2 * w, 2 * h)), np.float32)
    flat = np.asarray(soil, np.float32) * (soft.mean((0, 1)) / soft) ** 0.85
    return Image.fromarray(flat.round().clip(0, 255).astype(np.uint8))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    atlas, cuts = make_atlas()
    atlas.save(OUT / "leaves.webp")
    even(Image.open(photo("farm_soil_diff_1k.jpg")).convert("RGB")).save(OUT / "soil.webp", quality=74, method=6)
    Image.open(photo("farm_soil_nor_gl_1k.jpg")).convert("RGB").save(OUT / "soil_normal.webp", quality=60, method=6)

    raw, models = bytearray(), {}

    def put(values: np.ndarray) -> int:
        raw.extend(b"\0" * (-len(raw) % 4))
        raw.extend(values.tobytes())
        return len(raw) - values.nbytes

    for plant, builders in PLANTS.items():
        for k, build in enumerate(builders):
            position, normal, uv, tint, faces = build(atlas, cuts).arrays()
            sky = ambient(position, normal, faces)
            # Even the inside of a plant isn't black: leaves let some light through.
            sky = 0.28 + 0.72 * np.clip((sky - 0.05) / (np.quantile(sky, 0.95) - 0.05), 0, 1)[:, None] ** 0.8
            name = f"{plant.lower().replace(' ', '_')}_{k + 1}"
            models[name] = {
                "plant": plant, "vertices": len(position), "triangles": len(faces),
                "height": round(float(position[:, 2].max()), 4),
                "position": put((position * 1e5).round().astype("<i2")),
                "normal": put((normal * 127).round().astype("i1")),
                "uv": put((uv * 65535).round().astype("<u2")),
                "shade": put((tint * sky * 255).round().clip(0, 255).astype("u1")),
                "index": put(faces.astype("<u2")),
            }
            print(f"\r{name:22s} {len(position):6d} points {len(faces):6d} triangles  {position[:, 2].max() * 100:5.1f} cm tall  "
                  f"{np.hypot(position[:, 0], position[:, 1]).max() * 100:5.1f} cm reach", flush=True)
    (OUT / "plants.bin").write_bytes(raw)
    (OUT / "plants.json").write_text(json.dumps({"models": models}, indent=1) + "\n", encoding="utf-8", newline="\n")
    for path in sorted(OUT.iterdir()):
        print(f"{path.stat().st_size / 1024:8.0f} KB  {path.name}")


if __name__ == "__main__":
    main()
