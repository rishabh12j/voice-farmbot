"""The seven plants in gh1's garden, and a weed for the game, each as a function
that builds one.

Tomato, pepper and lettuce are grown by Helios, a plant simulator from UC Davis
(https://github.com/PlantSimulationLab/PyHelios). It has no basil, spearmint,
marigold or scallion, so those four are built here, and so is the weed.

All of them are young plants, under 18 cm: the robot's tools pass over the bed
at about 19 cm. Helios's are grown older, then shrunk, with larger leaves and
thicker stems than a true miniature would have.
"""

from __future__ import annotations

import math
from typing import Callable, List, NamedTuple

import numpy as np

from atlas import Atlas, spread
from shapes import RESTING, UP, Mesh, blade, fruit, heading, level, tube, unit

GOLDEN = 137.508


class Grown(NamedTuple):
    leaves: List[Callable]      # each: (along 0..1, across 0..1) -> points
    stems: list                 # (nodes, radii)
    twigs: list


# ---------- Helios ----------------------------------------------------------------


def grow(library: str, age: float, seed: int) -> Grown:
    from pyhelios import Context, PlantArchitecture
    from pyhelios.types import vec3

    def xyz(points) -> np.ndarray:
        return np.array([[p.x, p.y, p.z] for p in points])

    with Context() as context, PlantArchitecture(context) as plants:
        context.seedRandomGenerator(seed)
        plants.loadPlantModelFromLibrary(library)
        plant = plants.buildPlantInstanceFromLibrary(vec3(0, 0, 0), age)
        leaves = []
        for leaf in plants.getPlantLeafObjectIDs(plant):
            points, places = [], []
            for piece in context.getObjectPrimitiveUUIDs(leaf):
                uv = context.getPrimitiveTextureUV(piece)
                if len(uv):             # pieces without a picture are the leaf's stalk
                    points.append(xyz(context.getPrimitiveVertices(piece)))
                    places.append([[q.x, q.y] if hasattr(q, "x") else list(q) for q in uv])
            if points:
                leaves.append(surface(np.concatenate(points), np.concatenate(places)))

        def tubes(ids):
            return [(xyz(context.getTubeObjectNodes(i)), np.array(context.getTubeObjectNodeRadii(i))) for i in ids]
        return Grown(leaves, tubes(plants.getPlantInternodeObjectIDs(plant)), tubes(plants.getPlantPetioleObjectIDs(plant)))


def straightest(library: str, age: float, seed: int) -> Grown:
    """The most upright of four plants; now and then Helios grows one that leans over."""
    grown = [grow(library, age, 10 * seed + k) for k in range(4)]

    def lean(plant: Grown) -> float:
        nodes = max(plant.stems, key=lambda s: len(s[0]))[0]
        return np.hypot(*nodes[:, :2].T).max() / nodes[:, 2].max()
    return min(grown, key=lean)


def surface(points: np.ndarray, places: np.ndarray) -> Callable:
    """A leaf as a function of its picture's coordinates.

    Helios leaves are grids of small triangles. A wavy one (lettuce) is read off
    its grid; a small one gets a smooth surface fitted through its points.
    """
    us, vs = np.unique(places[:, 0].round(4)), np.unique(places[:, 1].round(4))
    if len(us) > 12:
        sheet = np.full((len(us), len(vs), 3), np.nan)
        sheet[np.searchsorted(us, places[:, 0].round(4)), np.searchsorted(vs, places[:, 1].round(4))] = points
        # Helios leaves out squares with no leaf in them; the outline skips those too.
        sheet = spread(np.nan_to_num(sheet), ~np.isnan(sheet[..., 0]))

        def read(u, v):
            i, j = np.interp(u, us, np.arange(len(us))), np.interp(v, vs, np.arange(len(vs)))
            a, b = np.minimum(i.astype(int), len(us) - 2), np.minimum(j.astype(int), len(vs) - 2)
            fa, fb = (i - a)[..., None], (j - b)[..., None]
            return ((sheet[a, b] * (1 - fa) + sheet[a + 1, b] * fa) * (1 - fb)
                    + (sheet[a, b + 1] * (1 - fa) + sheet[a + 1, b + 1] * fa) * fb)
        return read

    def terms(u, v):
        w = np.abs(v - 0.5)
        return np.stack([np.ones_like(u), u, u * u, u ** 3, v, v * u, v * u * u, w, w * u, w * w], -1)
    fit = np.linalg.lstsq(terms(places[:, 0], places[:, 1]), points, rcond=None)[0]
    return lambda u, v: terms(u, v) @ fit


def outline(cut: tuple, count: int, smooth: int = 1) -> tuple:
    """The few places along a leaf that keep its outline best, with its edges there.
    ``smooth``: pixels to average the edges over first, for a ragged leaf."""
    _, u, low, high = cut
    low, high = (np.convolve(np.pad(e, smooth // 2, "edge"), np.ones(smooth) / smooth, "valid") for e in (low, high))
    chosen = [0, len(u) - 1]
    while len(chosen) < count:
        chosen.sort()
        error = np.maximum(np.abs(low - np.interp(u, u[chosen], low[chosen])),
                           np.abs(high - np.interp(u, u[chosen], high[chosen])))
        error[chosen] = 0
        chosen.append(int(error.argmax()))
    chosen.sort()
    return u[chosen], low[chosen], high[chosen]


def picture_leaf(mesh: Mesh, tile, leaf: Callable, edges: tuple, bigger: float, across: int, tint) -> None:
    """Helios's leaf, cut along the outline in its picture, so nothing is see-through."""
    u, low, high = edges
    c = np.linspace(-1, 1, across)
    middle = np.clip(0.5, low, high)
    rows = np.where(c[None] < 0, middle[:, None] + (low - middle)[:, None] * -c, middle[:, None] + (high - middle)[:, None] * c)
    along = np.repeat(u[:, None], across, 1)
    points = leaf(along, 1 - rows)                   # pictures count down, Helios counts up
    stalk = leaf(np.array([0.0]), np.array([0.5]))
    points = stalk + (points - stalk) * bigger
    points[..., 2] = np.maximum(points[..., 2], RESTING)
    mesh.grid(points, tile(along, rows), tint)


def fitted(plant: Grown, height: float, reach: float, bigger: float) -> tuple:
    """Scales that bring a grown plant to this height and reach (m)."""
    tips = np.concatenate([leaf(np.array([0.0, 0.5, 1.0]), np.array([0.5, 0.5, 0.5])) for leaf in plant.leaves])
    size = tips[2::3] - tips[0::3]
    tips[2::3] += size * (bigger - 1)
    up = height / tips[:, 2].max()
    return min(up, reach / np.hypot(tips[:, 0], tips[:, 1]).max()), up


def shrunk(plant: Grown, height: float, reach: float, bigger: float) -> Grown:
    flat, up = fitted(plant, height, reach, bigger)
    scale = np.array([flat, flat, up])
    return Grown([lambda u, v, leaf=leaf: leaf(u, v) * scale for leaf in plant.leaves],
                 [(n * scale, r * up) for n, r in plant.stems], [(n * scale, r * up) for n, r in plant.twigs])


def woody(mesh: Mesh, atlas: Atlas, plant: Grown, stem: str, thick: float, thin: float) -> None:
    """Stems, leaf stalks, and the short stalk between a leaf and its twig."""
    longest = max(plant.stems, key=lambda s: len(s[0]))
    for nodes, radii in plant.stems:
        main = nodes is longest[0]
        keep = np.unique(np.linspace(0, len(nodes) - 1, 9 if main else 3).round().astype(int))
        t = np.linspace(1, 0, len(keep))
        nodes = nodes[keep]
        if main:
            nodes = np.concatenate([[nodes[0] - UP * 0.008], nodes])
            t = np.concatenate([[1.15], t])
        tube(mesh, atlas.tile(stem), nodes, thin + (thick - thin) * t if main else thin * 1.3, 6 if main else 4)
    joints = [n for n, _ in plant.stems]
    for nodes, _ in plant.twigs:
        if np.linalg.norm(nodes[-1] - nodes[0]) > 0.004:
            keep = np.unique(np.linspace(0, len(nodes) - 1, 4).round().astype(int))
            tube(mesh, atlas.tile(stem), nodes[keep], np.linspace(thin * 1.1, thin * 0.7, len(keep)), 4)
            joints.append(nodes)
    joints = np.concatenate([between(n) for n in joints])
    for leaf in plant.leaves:
        base = leaf(np.array([0.0]), np.array([0.5]))[0]
        near = joints[np.linalg.norm(joints - base, axis=1).argmin()]
        if np.linalg.norm(near - base) > 0.0015:
            tube(mesh, atlas.tile(stem), [near, base], thin * 0.6, 3)


def between(nodes: np.ndarray) -> np.ndarray:
    t = np.linspace(0, len(nodes) - 1, 4 * len(nodes))
    return np.stack([np.interp(t, np.arange(len(nodes)), nodes[:, k]) for k in range(3)], -1)


def stem_at(plant: Grown, share: float) -> np.ndarray:
    nodes = between(max(plant.stems, key=lambda s: len(s[0]))[0])
    return nodes[np.abs(nodes[:, 2] - share * nodes[:, 2].max()).argmin()]


def hang(mesh: Mesh, atlas: Atlas, stem: str, start, yaw: float, out: float, down: float, radius: float) -> np.ndarray:
    """A stalk that leaves the stem and bends down. Returns its end."""
    a = heading(yaw, 0)
    nodes = [start, start + a * out * 0.5 + UP * 0.006, start + a * out * 0.9 + UP * 0.002, start + a * out - UP * down]
    tube(mesh, atlas.tile(stem), nodes, np.linspace(radius * 1.2, radius, 4), 4)
    return np.array(nodes[-1])


def calyx(mesh: Mesh, tile, at, axis, size: float) -> None:
    """The green star on top of a tomato or a pepper."""
    out = unit(np.cross(axis, [0.3, 0.9, 0.2]))
    for k in range(5):
        a = 2 * math.pi * k / 5
        way = math.cos(a) * out + math.sin(a) * np.cross(axis, out)
        blade(mesh, tile, at, unit(way + 0.1 * axis), -axis, size, size * 0.35, lambda s: 1 - s ** 1.4, droop=35, stations=3, across=3)


def tomato(atlas: Atlas, cuts: dict, seed: int) -> Mesh:
    mesh, rng = Mesh(), np.random.default_rng(seed)
    plant = shrunk(grow("tomato", 24, seed), 0.172, 0.118, 1.5)
    edges = outline(cuts["tomato"], 11)
    for leaf in plant.leaves:
        picture_leaf(mesh, atlas.tile("tomato"), leaf, edges, 1.5, 3, shade_of_green(rng))
    woody(mesh, atlas, plant, "tomato stem", 0.0034, 0.0011)
    for k, share in enumerate((0.30, 0.46, 0.60)):
        yaw = seed * 71 + k * GOLDEN
        start = stem_at(plant, share)
        for j in range(3 if k else 2):
            radius = rng.uniform(0.0095, 0.0125) * (1 - 0.12 * k)
            end = hang(mesh, atlas, "tomato stem", start, yaw + (j - 1) * 34, 0.026 + 0.010 * (j % 2), 0.004 + 0.007 * j, 0.0009)
            ripe = "tomato skin" if rng.random() < (0.85 if k < 2 else 0.35) else "green tomato skin"
            fruit(mesh, atlas.tile(ripe), end - UP * radius * 0.88, -UP + 0.15 * heading(yaw, 0), radius, tall=0.88)
            calyx(mesh, atlas.tile("tomato stem"), end - UP * 0.0006, UP, radius * 0.95)
    return mesh


def pepper(atlas: Atlas, cuts: dict, seed: int, colour: str) -> Mesh:
    mesh, rng = Mesh(), np.random.default_rng(seed)
    plant = shrunk(straightest("capsicum", 72, seed), 0.172, 0.112, 2.8)
    edges = outline(cuts["pepper"], 8)
    for leaf in plant.leaves:
        picture_leaf(mesh, atlas.tile("pepper"), leaf, edges, 2.8, 3, shade_of_green(rng))
    woody(mesh, atlas, plant, "pepper stem", 0.0036, 0.0012)
    for k, share in enumerate((0.42, 0.55, 0.68)):
        radius = 0.0145 - 0.0015 * k
        end = hang(mesh, atlas, "pepper stem", stem_at(plant, share), seed * 53 + k * GOLDEN, 0.030, 0.003, 0.0013)
        ripe = colour if k < 2 else "green pepper skin"
        fruit(mesh, atlas.tile(ripe), end - UP * radius * 1.1, -UP + 0.2 * heading(rng.uniform(0, 360), 0), radius,
              tall=1.2, lobes=4, dent=0.28, taper=0.25, rows=9, cols=16)
        calyx(mesh, atlas.tile("pepper stem"), end + UP * 0.0002, UP, radius * 0.6)
    return mesh


def lettuce(atlas: Atlas, cuts: dict, seed: int) -> Mesh:
    mesh, rng = Mesh(), np.random.default_rng(seed)
    # Little Gem has a tight heart, which Helios's looser lettuce lacks: put a
    # smaller, more upright plant inside a larger one.
    for part, (tall, wide, points) in enumerate(((0.098, 0.100, 13), (0.118, 0.060, 11))):
        plant = shrunk(grow("butterlettuce", 30, 10 * seed + part), tall, wide, 1.0)
        edges = outline(cuts["lettuce"], points, 61)
        for leaf in plant.leaves[part * 4:]:
            tint = np.array([[0.97, 1.0, 0.92], [1.0, 1.0, 0.94]][part]) * rng.uniform(0.92, 1.0)
            picture_leaf(mesh, atlas.tile("lettuce"), leaf, edges, 1.0, 5, tint)
    fruit(mesh, atlas.tile("lettuce base"), (0, 0, 0.004), UP, 0.013, tall=0.9, rows=6, cols=10)
    return mesh


def shade_of_green(rng) -> np.ndarray:
    """No two leaves are quite the same colour."""
    warm = rng.uniform(-0.05, 0.05)
    return np.clip(np.array([0.95 + warm, 0.96, 0.93 - warm]) * rng.uniform(0.88, 1.04), 0, 1)


# ---------- Built here --------------------------------------------------------------


def oval(s):
    return np.sin(np.pi * np.clip(s, 0, 1) ** 0.78) ** 0.72


def lance(s):
    return np.sin(np.pi * np.clip(s, 0, 1) ** 0.68) ** 0.85


def toothed(teeth: int, depth: float):
    """A narrow leaf with saw teeth, and the places along it that draw them."""
    s = np.linspace(0, 1, 2 * teeth + 1)
    return (lambda t: lance(t) * (1 - depth * (np.round(t * 2 * teeth) % 2))), s


def leafy_stem(mesh, atlas, rng, start, lean, height, *, nodes, leaf, stem, radius, turn=0.0) -> np.ndarray:
    """A square-stemmed herb: pairs of leaves, each pair at right angles to the last.
    ``leaf(mesh, start, yaw, share, size)`` draws one; ``share`` is how far up it sits."""
    t = np.linspace(0, 1, nodes + 1)
    line = np.asarray(start) + np.outer(t * height, UP) + np.outer(t ** 1.5 * height, [lean[0], lean[1], 0])
    line[1:-1] += rng.normal(0, 0.0012, (nodes - 1, 3))
    tube(mesh, atlas.tile(stem), np.concatenate([[line[0] - UP * 0.008], line]),
         np.concatenate([[radius], np.linspace(radius, radius * 0.45, nodes + 1)]), 5)
    for k in range(1, nodes + 1):
        for side in (0, 180):
            leaf(mesh, line[k], turn + 90 * k + side + rng.uniform(-14, 14), t[k], rng)
    return line


def basil(atlas: Atlas, cuts: dict, seed: int) -> Mesh:
    mesh, rng = Mesh(), np.random.default_rng(seed)

    def leaf(mesh, start, yaw, share, rng, size=1.0):
        length = size * (0.034 + 0.034 * math.sin(math.pi * min(share * 0.95 + 0.12, 1))) * rng.uniform(0.9, 1.1)
        pitch = -8 + 62 * share ** 2.2 + rng.uniform(-8, 8)
        way = heading(yaw, pitch)
        stalk = np.asarray(start) + way * 0.009 * size
        tube(mesh, atlas.tile("basil stem"), [start, stalk], 0.0009, 3)
        blade(mesh, atlas.tile("basil"), stalk, way, level(way), length, length * 0.74, oval, droop=52 * (1 - 0.3 * share),
              fold=0.50, cup=0.95, wave=0.05, stations=8, across=5, phase=rng.uniform(0, 6), tint=shade_of_green(rng))

    def side_shoot(line, k, yaw):
        way = heading(yaw, 30)
        end = line[k] + way * 0.026
        tube(mesh, atlas.tile("basil stem"), [line[k], end], [0.0011, 0.0008], 4)
        for j in range(4):
            leaf(mesh, end, yaw + 90 * j + 45, 0.55 + 0.1 * (j % 2), rng, 0.62)

    for k, (height, nodes) in enumerate(((0.140, 5), (0.112, 4), (0.098, 4))):
        a = math.radians(seed * 40 + k * 120)
        away = np.array([math.cos(a), math.sin(a)])
        line = leafy_stem(mesh, atlas, rng, [*(away * 0.012 * (k > 0)), 0], away * (0.05 + 0.27 * (k > 0)), height,
                          nodes=nodes, leaf=leaf, stem="basil stem", radius=0.0025, turn=seed * 25 + k * 40)
        for j in range(1, nodes - 1):
            side_shoot(line, j, seed * 31 + k * 40 + j * 90 + 45)
    return mesh


def mint(atlas: Atlas, cuts: dict, seed: int) -> Mesh:
    mesh, rng = Mesh(), np.random.default_rng(seed)
    profile, places = toothed(7, 0.17)

    def leaf(mesh, start, yaw, share, rng):
        length = (0.027 + 0.024 * math.sin(math.pi * min(share * 0.9 + 0.1, 1))) * rng.uniform(0.9, 1.1)
        way = heading(yaw, 2 + 58 * share ** 2.5 + rng.uniform(-8, 8))
        blade(mesh, atlas.tile("mint"), start, way, level(way), length, length * 0.56, profile, droop=30, fold=0.42,
              cup=0.30, stations=places, across=3, tint=shade_of_green(rng))

    for k in range(11):
        a = math.radians(k * GOLDEN + seed * 30)
        away = np.array([math.cos(a), math.sin(a)])
        far = math.sqrt(k / 11)
        height = 0.155 - 0.060 * far + rng.uniform(-0.01, 0.01)
        leafy_stem(mesh, atlas, rng, [*(away * 0.042 * far), 0], away * (0.05 + 0.24 * far), height,
                   nodes=round(height / 0.0195), leaf=leaf, stem="mint stem", radius=0.0016, turn=k * 50)
    return mesh


def nettle(atlas: Atlas, cuts: dict, seed: int) -> Mesh:
    """A young stinging nettle: darker than the mint, with broad leaves that
    taper to a point and stand in crosses up a single stem."""
    mesh, rng = Mesh(), np.random.default_rng(100 + seed)
    teeth, places = toothed(6, 0.24)

    def leaf(mesh, start, yaw, share, rng):
        length = (0.040 - 0.020 * share) * rng.uniform(0.9, 1.1)
        way = heading(yaw, 12 + 46 * share ** 2 + rng.uniform(-6, 6))
        stalk = np.asarray(start) + way * 0.010 * (1 - 0.6 * share)
        tube(mesh, atlas.tile("mint stem"), [start, stalk], 0.0008, 3)
        blade(mesh, atlas.tile("mint"), stalk, way, level(way), length, length * 0.70, teeth, droop=38, fold=0.36,
              cup=0.25, stations=places, across=3, tint=shade_of_green(rng) * np.array([0.46, 0.60, 0.50]))

    for k in range(1 + seed % 2):       # one shoot, or two
        a = math.radians(seed * 80 + k * 180)
        away = np.array([math.cos(a), math.sin(a)]) * (k > 0 or seed % 2)
        height = (0.058 if k == 0 else 0.044) + 0.003 * seed
        leafy_stem(mesh, atlas, rng, [*(away * 0.010), 0], away * 0.16, height,
                   nodes=4 - k, leaf=leaf, stem="mint stem", radius=0.0017, turn=seed * 35 + k * 45)
    return mesh


def marigold(atlas: Atlas, cuts: dict, seed: int, petals: str) -> Mesh:
    mesh, rng = Mesh(), np.random.default_rng(seed)

    def feather(start, yaw, pitch, length):
        """A leaf made of narrow leaflets in pairs, like a feather."""
        way = heading(yaw, pitch)
        up = level(way)
        t = np.linspace(0, 1, 6)
        angle = np.radians(42) * t
        line = start + np.cumsum(np.concatenate([[np.zeros(3)], (np.cos(angle)[:, None] * way - np.sin(angle)[:, None] * up)[1:]]), 0) * length / 5
        tube(mesh, atlas.tile("marigold stem"), line, np.linspace(0.0009, 0.0004, 6), 3)
        for k in range(1, 6):
            ahead = unit(line[k] - line[k - 1])
            above = level(ahead)
            side = np.cross(above, ahead)
            size = length * (0.30 + 0.16 * math.sin(math.pi * t[k])) * rng.uniform(0.9, 1.1)
            for way2 in ((ahead + 1.25 * side, ahead - 1.25 * side) if k < 5 else (ahead,)):
                blade(mesh, atlas.tile("marigold leaf"), line[k], unit(way2), above, size, size * 0.27, lance,
                      droop=22, fold=0.35, stations=[0, 0.3, 0.66, 1], across=3, tint=shade_of_green(rng))

    def flower(at, axis, size, open_=1.0):
        axis = unit(axis)
        x = unit(np.cross(axis, [0.2, 0.9, 0.3]))
        y = np.cross(axis, x)
        tube(mesh, atlas.tile("marigold stem"), [at - axis * 0.013, at - axis * 0.008, at - axis * 0.002, at + axis * 0.001],
             [0.0013, 0.0040, 0.0048, 0.0040], 7)
        wide = lambda s: (0.30 + 0.70 * np.sin(np.pi / 2 * np.clip(s * 1.25, 0, 1))) * np.sqrt(np.clip(1.02 - np.clip((s - 0.72) / 0.28, 0, 1) ** 2 * 0.62, 0, 1))
        for ring, (count, tilt, length, height) in enumerate(((8, 8, 1.0, 0.0), (7, 27, 0.86, 0.0012), (6, 46, 0.68, 0.0022), (4, 64, 0.5, 0.003))):
            for k in range(count):
                a = 2 * math.pi * (k + 0.5 * (ring % 2)) / count + rng.uniform(-0.08, 0.08)
                out = math.cos(a) * x + math.sin(a) * y
                e = math.radians(tilt + (1 - open_) * 55 + rng.uniform(-6, 6))
                way = math.cos(e) * out + math.sin(e) * axis
                above = math.cos(e) * axis - math.sin(e) * out
                blade(mesh, atlas.tile(petals), at + axis * height + out * 0.002, way, above, size * length, size * length * 0.95,
                      wide, droop=24, cup=0.25, wave=0.16, stations=[0, 0.4, 0.75, 0.93, 1], across=4, phase=rng.uniform(0, 6),
                      tint=np.clip(np.array([1, 1, 1]) * rng.uniform(0.9, 1.0), 0, 1))
        for k in range(8):
            a, r = k * 2.39996, 0.0042 * math.sqrt((k + 0.5) / 8)
            out = math.cos(a) * x + math.sin(a) * y
            blade(mesh, atlas.tile("stamen"), at + axis * 0.002 + out * r, unit(axis + 0.35 * out), out, size * 0.36, 0.0021, oval,
                  stations=3, across=3)

    for k in range(8):
        a = math.radians(k * GOLDEN + seed * 47)
        away = np.array([math.cos(a), math.sin(a), 0])
        far = math.sqrt(k / 8)
        height = 0.152 - 0.050 * far + rng.uniform(-0.006, 0.006)
        t = np.linspace(0, 1, 6)
        line = np.outer(t * height, UP) + np.outer(t ** 1.3, away) * height * 0.50 * far + away * 0.004
        tube(mesh, atlas.tile("marigold stem"), np.concatenate([[line[0] - UP * 0.008], line]), np.concatenate([[0.0021], np.linspace(0.0021, 0.0011, 6)]), 5)
        for j in range(1, 5):
            for side in (0, 180):
                if j > 1 or side == 0:
                    feather(line[j], k * 50 + 90 * j + side + rng.uniform(-20, 20), 22 + rng.uniform(-10, 14), rng.uniform(0.046, 0.058) * (1 - 0.10 * j))
        axis = UP + away * (0.15 + 0.55 * far)
        if k < 6:
            flower(line[-1] + UP * 0.012, axis, rng.uniform(0.0185, 0.0215))
        else:
            flower(line[-1] + UP * 0.012, axis, 0.012, open_=0.15)
    return mesh


def scallion(atlas: Atlas, cuts: dict, seed: int) -> Mesh:
    mesh, rng = Mesh(), np.random.default_rng(seed)
    tile = atlas.tile("scallion")
    for k in range(5):
        a = math.radians(k * GOLDEN + seed * 60)
        away = np.array([math.cos(a), math.sin(a), 0])
        far = math.sqrt(k / 5)
        base = away * 0.017 * far
        lean = unit(UP + away * 0.16 * far + rng.normal(0, 0.03, 3))
        tall = rng.uniform(0.040, 0.050)
        fat = rng.uniform(0.0040, 0.0052)
        shank = np.array([base - UP * 0.008, base + lean * 0.004, base + lean * tall * 0.5, base + lean * tall, base + lean * tall * 1.12])
        tube(mesh, tile, shank, [fat * 1.15, fat * 1.1, fat * 0.92, fat * 0.95, fat * 0.3], 8, along=(0.0, 0.36))
        fan = rng.uniform(0, 180)             # a scallion's leaves fan out in one plane
        for j in range(4):
            length = (0.130 - 0.012 * j) * rng.uniform(0.72, 1.0)
            out = heading(fan + 180 * (j % 2) + rng.uniform(-12, 12), 0)
            t = np.linspace(0, 1, 9)
            first = math.radians(3 + 3.5 * j)
            bend_ = math.radians(rng.uniform(12, 40) + 14 * (j == 3))
            angle = first + bend_ * t ** 1.6
            way = np.cos(angle)[:, None] * lean + np.sin(angle)[:, None] * out
            line = base + lean * tall * (0.86 + 0.03 * j) + out * fat * 0.2 + np.cumsum(np.concatenate([[np.zeros(3)], way[1:] * length / 8]), 0)
            radii = fat * rng.uniform(0.78, 1.0) * np.array([0.45, 0.58, 0.64, 0.64, 0.60, 0.50, 0.38, 0.22, 0.04])
            tube(mesh, tile, line, radii, 6, along=(0.34, 1.0), tint=shade_of_green(rng))
    return mesh
