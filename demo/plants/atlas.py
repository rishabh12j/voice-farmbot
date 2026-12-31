"""The leaf atlas: every leaf, petal, stem and fruit skin on one image.

Leaves are cut from photos. Where a photo shows a leaf at an angle, it is
flattened between hand-traced edges (`BASIL`, `PETAL`), so its outline comes
from the shape and not from the picture.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

WIDTH, HEIGHT = 1024, 1280
MARGIN = 8       # pixels of repeated edge around a tile, so neighbours don't bleed in

# Traced on the photos, in pixels, from the stalk to the tip.
BASIL = {
    "left": [(1157, 1290), (1050, 1290), (960, 1337), (915, 1400), (851, 1500), (799, 1600), (789, 1700),
             (774, 1800), (772, 1900), (780, 2000), (824, 2100), (876, 2200), (892, 2300)],
    "middle": [(1157, 1290), (1145, 1400), (1125, 1500), (1106, 1600), (1082, 1700), (1062, 1800), (1046, 1900),
               (1020, 2000), (978, 2095), (935, 2200), (892, 2300)],
    "right": [(1157, 1290), (1235, 1325), (1287, 1375), (1335, 1430), (1362, 1500), (1364, 1600), (1350, 1700),
              (1335, 1800), (1310, 1900), (1240, 2000), (1190, 2075), (1135, 2150), (1090, 2200), (990, 2262), (892, 2300)],
}
PETAL = {   # the big one at the lower left; its tip is an edge, not a point
    "left": [(885, 1015), (840, 985), (790, 975), (748, 972), (700, 1015), (655, 1075), (642, 1110)],
    "right": [(950, 1200), (930, 1235), (880, 1268), (840, 1300), (800, 1328)],
    "tip": [(642, 1110), (640, 1160), (645, 1200), (700, 1265), (745, 1318), (800, 1328)],
}


class Atlas:
    def __init__(self) -> None:
        self.image = np.zeros((HEIGHT, WIDTH, 3), np.float32) + np.array([0.30, 0.47, 0.18], np.float32)
        self.boxes = {}
        self.shelf = [0, 0, 0]       # x, y and height of the row being filled

    def add(self, name: str, pixels: np.ndarray) -> None:
        h, w = pixels.shape[:2]
        x, y, tall = self.shelf
        if x + w + 2 * MARGIN > WIDTH:
            x, y, tall = 0, y + tall, 0
        if y + h + 2 * MARGIN > HEIGHT:
            raise ValueError(f"no room for {name}")
        self.image[y:y + h + 2 * MARGIN, x:x + w + 2 * MARGIN] = np.pad(
            pixels, ((MARGIN, MARGIN), (MARGIN, MARGIN), (0, 0)), mode="edge")
        # A far-off plant is drawn from a shrunken atlas, where neighbours blend:
        # carry on the tile's own colours below it, over whatever stays empty.
        self.image[y + h + 2 * MARGIN:, x:x + w + 2 * MARGIN] = self.image[y + h + 2 * MARGIN - 1, x:x + w + 2 * MARGIN]
        self.boxes[name] = (x + MARGIN + 0.5, y + MARGIN + 0.5, w - 1, h - 1)
        self.shelf = [x + w + 2 * MARGIN, y, max(tall, h + 2 * MARGIN)]

    def tile(self, name: str):
        """Turns a place on a tile (0..1 along, 0..1 across) into a place on the atlas."""
        x, y, w, h = self.boxes[name]

        def place(along, across) -> np.ndarray:
            return np.stack([(x + np.clip(along, 0, 1) * w) / WIDTH, (y + np.clip(across, 0, 1) * h) / HEIGHT], -1)
        return place

    def save(self, path: Path) -> None:
        Image.fromarray((np.clip(self.image, 0, 1) * 255 + 0.5).astype(np.uint8)).save(path, quality=88, method=6)


# ---------- Cut-out photos --------------------------------------------------------


def cutout(path: Path, width: int) -> tuple:
    """A leaf photo with a see-through background: its colours, spread outwards
    past the edge, and its lower and upper edge for each column (0..1)."""
    image = Image.open(path).convert("RGBA")
    height = round(image.height * width / image.width / 8) * 8
    rgba = np.asarray(image.resize((width, height), Image.LANCZOS), np.float32) / 255
    solid = rgba[..., 3] > 0.9
    core = solid.copy()
    for _ in range(3):               # the photos have a pale fringe: leave it out
        core[1:-1, 1:-1] = (core[1:-1, 1:-1] & core[:-2, 1:-1] & core[2:, 1:-1] & core[1:-1, :-2] & core[1:-1, 2:])
        core[0] = core[-1] = core[:, 0] = core[:, -1] = False
    colour = spread(rgba[..., :3], core)
    columns = np.flatnonzero(core.sum(0) > 1)
    first, last = columns[0], columns[-1]
    low, high = core.argmax(0) / height, 1 - core[::-1].argmax(0) / height
    u = np.arange(first, last + 1)
    have = core.any(0)[u]
    low, high = np.interp(u, u[have], low[u][have]), np.interp(u, u[have], high[u][have])
    return colour, u / (width - 1), low, high


def spread(rgb: np.ndarray, known: np.ndarray) -> np.ndarray:
    """Fill the unknown pixels with the nearest known colours."""
    rgb, known = rgb.copy(), known.copy()
    while not known.all():
        total, count = np.zeros_like(rgb), np.zeros(known.shape)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            near = shifted(known, dy, dx)
            total += shifted(rgb, dy, dx) * near[..., None]
            count += near
        new = ~known & (count > 0)
        rgb[new] = total[new] / count[new][:, None]
        known |= new
    return rgb


def shifted(a: np.ndarray, dy: int, dx: int) -> np.ndarray:
    out = np.zeros_like(a)
    h, w = a.shape[:2]
    out[max(dy, 0):h + min(dy, 0), max(dx, 0):w + min(dx, 0)] = a[max(-dy, 0):h + min(-dy, 0), max(-dx, 0):w + min(-dx, 0)]
    return out


# ---------- Flattened photos ------------------------------------------------------


def sample(image: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    x, y = np.clip(x, 0, image.shape[1] - 1.001), np.clip(y, 0, image.shape[0] - 1.001)
    i, j = x.astype(int), y.astype(int)
    fx, fy = (x - i)[..., None], (y - j)[..., None]
    return ((image[j, i] * (1 - fx) + image[j, i + 1] * fx) * (1 - fy)
            + (image[j + 1, i] * (1 - fx) + image[j + 1, i + 1] * fx) * fy)


def along(path, n: int) -> np.ndarray:
    path = np.asarray(path, float)
    length = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])
    at = np.linspace(0, length[-1], n)
    return np.stack([np.interp(at, length, path[:, k]) for k in (0, 1)], -1)


def flatten_leaf(photo: np.ndarray, left, middle, right, w: int, h: int, inset: float = 0.03) -> np.ndarray:
    """Straighten a leaf: its middle vein becomes the middle row of a rectangle."""
    left, middle, right = (along(p, w) for p in (left, middle, right))
    c = np.linspace(-1 + inset, 1 - inset, h)[:, None, None]
    at = np.where(c < 0, middle + (left - middle) * -c, middle + (right - middle) * c)
    return sample(photo, at[..., 0], at[..., 1])


def flatten_petal(photo: np.ndarray, left, right, tip, w: int, h: int) -> np.ndarray:
    left, right, tip = along(left, w), along(right, w), along(tip, h)
    s, c = np.linspace(0, 1, w)[None, :, None], np.linspace(0.02, 0.98, h)[:, None, None]
    straight = left * (1 - c) + right * c
    round_tip = tip[:, None] - (tip[0] * (1 - c) + tip[-1] * c)
    at = straight + round_tip * s ** 2
    return sample(photo, at[..., 0], at[..., 1])


# ---------- Drawn parts -----------------------------------------------------------


def noise(w: int, h: int, seed: int, cells=((8, 4), (32, 12), (96, 32))) -> np.ndarray:
    rng = np.random.default_rng(seed)
    total = np.zeros((h, w))
    for k, (cw, ch) in enumerate(cells):
        rough = Image.fromarray(rng.normal(size=(ch, cw)).astype(np.float32))
        total += np.asarray(rough.resize((w, h), Image.BICUBIC)) / (k + 1)
    return total / total.std()


def skin(w: int, h: int, stops, seed: int, rough: float = 0.04, grain=((8, 4), (32, 12), (96, 32))) -> np.ndarray:
    """A colour that changes along the tile, with natural unevenness.
    ``stops``: (place 0..1, (r, g, b))."""
    x = np.linspace(0, 1, w)
    places = [p for p, _ in stops]
    row = np.stack([np.interp(x, places, [c[k] for _, c in stops]) for k in range(3)], -1)
    return np.clip(row[None] * (1 + rough * noise(w, h, seed, grain)[..., None]), 0, 1).astype(np.float32)


def veins(w: int, h: int, count: int, slope: float) -> np.ndarray:
    """Light veins and the soft bulges between them, as a brightness factor."""
    s, c = np.meshgrid(np.linspace(0, 1, w), np.linspace(-1, 1, h))
    wave = (s - slope * np.abs(c) ** 0.85) * count
    away = np.abs(wave - np.round(wave)) * 2          # 0 on a side vein, 1 between two
    bulge = 0.84 + 0.24 * np.sin(away * np.pi / 2) * (1 - 0.35 * np.abs(c))
    side = 0.17 * np.exp(-(away / 0.10) ** 2) * (1 - 0.6 * np.abs(c))
    middle = 0.42 * np.exp(-(np.abs(c) / 0.035) ** 2) * (1 - 0.5 * s)
    return (bulge + side + middle)[..., None]
