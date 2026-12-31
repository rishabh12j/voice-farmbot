"""Small tools for building plant shapes: leaf blades, stems, fruit, shading.

Metres, z up, with the plant's stem leaving the soil at the origin.
"""

from __future__ import annotations

import math

import numpy as np

UP = np.array([0.0, 0.0, 1.0])
RESTING = 0.005      # a leaf that reaches the soil lies on it, this high


def unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-12)


def heading(yaw: float, pitch: float) -> np.ndarray:
    """A direction from degrees around the stem and degrees above the horizon."""
    a, b = math.radians(yaw), math.radians(pitch)
    return np.array([math.cos(a) * math.cos(b), math.sin(a) * math.cos(b), math.sin(b)])


class Mesh:
    """Triangles with smooth normals, atlas coordinates and a colour tint."""

    def __init__(self) -> None:
        self.parts = []
        self.count = 0

    def grid(self, points: np.ndarray, uv: np.ndarray, tint=(1, 1, 1), closed: bool = False) -> None:
        """A sheet of rows x columns points. ``closed``: the last column meets the first."""
        rows, cols = points.shape[:2]
        at = np.arange(rows * cols).reshape(rows, cols)
        a, b, c, d = at[:-1, :-1].ravel(), at[1:, :-1].ravel(), at[1:, 1:].ravel(), at[:-1, 1:].ravel()
        faces = np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)])
        p = points.reshape(-1, 3)
        area = np.cross(p[faces[:, 1]] - p[faces[:, 0]], p[faces[:, 2]] - p[faces[:, 0]])
        keep = np.linalg.norm(area, axis=1) > 2e-10
        faces, area = faces[keep], area[keep]
        normal = np.zeros_like(p)
        for k in range(3):
            np.add.at(normal, faces[:, k], area)
        if closed:
            sheet = normal.reshape(rows, cols, 3)
            sheet[:, 0] = sheet[:, -1] = sheet[:, 0] + sheet[:, -1]
        used = np.unique(faces)
        renumber = np.zeros(len(p), int)
        renumber[used] = np.arange(len(used))
        tints = np.broadcast_to(np.asarray(tint, float), (rows, cols, 3)).reshape(-1, 3)
        self.parts.append((p[used], unit(normal[used]), uv.reshape(-1, 2)[used], tints[used],
                           renumber[faces] + self.count))
        self.count += len(used)

    def arrays(self) -> tuple:
        return tuple(np.concatenate([part[k] for part in self.parts]) for k in range(5))


def bend(start, forward, up, length: float, droop: float, s: np.ndarray):
    """Points, directions and upward normals along an arc that droops by ``droop`` degrees."""
    forward, up = unit(forward), unit(up)
    angle = math.radians(droop) * s
    along = np.cos(angle)[:, None] * forward - np.sin(angle)[:, None] * up
    above = np.cos(angle)[:, None] * up + np.sin(angle)[:, None] * forward
    step = np.diff(s, prepend=s[0])[:, None] * length
    middle = (along + np.roll(along, 1, 0)) / 2
    middle[0] = along[0]
    return np.asarray(start) + np.cumsum(middle * step, 0), along, above


def level(forward) -> np.ndarray:
    """The upper side of a leaf that points ``forward`` and is not rolled over."""
    side = np.cross(UP, forward)
    side = unit(side) if np.linalg.norm(side) > 1e-6 else np.array([0.0, 1.0, 0.0])
    return unit(np.cross(forward, side))


def blade(mesh: Mesh, tile, start, forward, up, length: float, width: float, profile, *,
          droop: float = 0, fold: float = 0, cup: float = 0, wave: float = 0, stations=8,
          across: int = 3, tint=(1, 1, 1), phase: float = 0) -> np.ndarray:
    """One leaf or petal. ``profile(s)`` is its half-width (1 = widest) from base to tip.

    ``fold`` lifts the edges like an open book, ``cup`` curls them down, and
    ``wave`` ripples them, each as a share of the half-width. Returns the tip.
    """
    s = np.linspace(0, 1, stations) if isinstance(stations, int) else np.asarray(stations, float)
    points, along, above = bend(start, forward, up, length, droop, s)
    side = np.cross(above, along)
    c = np.linspace(-1, 1, across)
    half = (profile(s) * width / 2)[:, None, None]
    lift = fold * np.abs(c) - cup * c ** 2 + wave * np.abs(c) * np.sin(s[:, None] * 14 + phase + c * 1.3)
    sheet = points[:, None] + side[:, None] * (c[None, :, None] * half) + above[:, None] * (lift[..., None] * half)
    sheet[..., 2] = np.maximum(sheet[..., 2], RESTING)
    mesh.grid(sheet, tile(np.repeat(s[:, None], across, 1), np.repeat((0.5 + 0.5 * c)[None], len(s), 0)), tint)
    return points[-1]


def tube(mesh: Mesh, tile, nodes, radii, sides: int = 5, tint=(1, 1, 1), along=(0.0, 1.0)) -> None:
    """A round stem through ``nodes``. ``along``: which stretch of the tile it wears."""
    nodes = np.asarray(nodes, float)
    radii = np.broadcast_to(np.asarray(radii, float), len(nodes))
    direction = unit(np.gradient(nodes, axis=0))
    side = np.cross(direction[0], UP if abs(direction[0][2]) < 0.9 else [1.0, 0, 0])
    turn = np.linspace(0, 2 * math.pi, sides + 1)
    turn[-1] = 0
    rings = []
    for d, node, r in zip(direction, nodes, radii):
        side = unit(side - d * (side @ d))
        rings.append(node + r * (np.cos(turn)[:, None] * side + np.sin(turn)[:, None] * np.cross(d, side)))
    length = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(nodes, axis=0), axis=1))])
    a = along[0] + (along[1] - along[0]) * length / length[-1]
    mesh.grid(np.array(rings), tile(np.repeat(a[:, None], sides + 1, 1),
                                    np.repeat(np.linspace(0, 1, sides + 1)[None], len(nodes), 0)), tint, closed=True)


def fruit(mesh: Mesh, tile, middle, axis, radius, *, tall: float = 1.0, lobes: int = 0,
          dent: float = 0.12, taper: float = 0.0, rows: int = 8, cols: int = 12, tint=(1, 1, 1)) -> None:
    """A tomato or a bell pepper. ``axis`` points from the stalk to the far end."""
    axis = unit(axis)
    x = unit(np.cross(axis, [0.31, 0.95, 0.1]))
    y = np.cross(axis, x)
    t = np.linspace(0, math.pi, rows)[:, None]
    turn = np.linspace(0, 2 * math.pi, cols + 1)[None]
    r = np.sin(t) ** (0.8 if lobes else 1.0) * (1 - taper * (1 - np.cos(t)) / 2)
    r = r * (1 + (0.09 * np.cos(lobes * turn) if lobes else 0 * turn))
    z = -np.cos(t) * tall + dent * np.exp(-(np.sin(t) / 0.35) ** 2) * np.sign(np.cos(t))
    points = (np.asarray(middle) + radius * (r[..., None] * (np.cos(turn)[..., None] * x + np.sin(turn)[..., None] * y)
                                             + np.broadcast_to(z, r.shape)[..., None] * axis))
    mesh.grid(points, tile(np.broadcast_to(t / math.pi, r.shape), np.broadcast_to(turn / (2 * math.pi), r.shape)),
              tint, closed=True)


def ambient(points: np.ndarray, normals: np.ndarray, faces: np.ndarray, *, cell: float = 0.007,
            thickness: float = 55.0) -> np.ndarray:
    """How much sky each vertex sees through the plant's own leaves, 0..1.

    Baked in, because the page's lights don't work this out: without it the
    inside of a plant is as bright as the outside and it looks like plastic.
    """
    corners = points[faces]
    area = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1) / 2
    low = points.min(0) - cell
    size = np.ceil((np.ptp(points, 0) + 2 * cell) / cell).astype(int) + 1
    leafy = np.zeros(size)
    for weights in ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1 / 3, 1 / 3, 1 / 3)):
        at = ((np.einsum("k,nkd->nd", np.array(weights), corners) - low) / cell).astype(int)
        np.add.at(leafy, tuple(at.T), area / 4)
    leafy /= cell ** 3                       # leaf area per volume, 1/m
    total, seen = 0.0, np.zeros(len(points))
    for k in range(24):                      # an even spread of directions over the sky
        up = (k + 0.5) / 24
        way = np.array([*(math.sqrt(1 - up * up) * np.array([math.cos(k * 2.39996), math.sin(k * 2.39996)])), up])
        through = np.zeros(len(points))
        for step in range(1, 15):
            at = ((points + way * cell * (step + 0.6) - low) / cell).astype(int)
            inside = ((at >= 0) & (at < size)).all(1)
            through[inside] += leafy[tuple(at[inside].T)] * cell
        weight = 0.35 + 0.65 * up
        seen += weight * np.exp(-through * thickness / 100)
        total += weight
    return seen / total
