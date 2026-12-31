// Turns FarmBot's own 3D parts into meshes for the MuJoCo scene.
//
//   cd demo/farmbot_parts && npm ci && node convert.mjs
//
// Reads the FarmBot web app's models (MIT, see LICENSE) at a pinned commit,
// puts each part where that app puts it for a v1.7 Genesis XL, removes detail
// too small to see, and writes parts.json. The result is committed, so this
// only needs running again to change a part. The numbers in LAYOUT are the web
// app's (frontend/three_d_garden/bot/), in mm.
import { mkdir, readFile, writeFile } from "node:fs/promises";

import { NodeIO } from "@gltf-transform/core";
import { ALL_EXTENSIONS } from "@gltf-transform/extensions";
import draco3d from "draco3dgltf";
import { MeshoptSimplifier } from "meshoptimizer";
import sharp from "sharp";
import * as THREE from "three";

const COMMIT = "d1b7d2ea2aed5549ec236f99e0f2347c28f40ad6";
const SOURCE = `https://raw.githubusercontent.com/FarmBot/Farmbot-Web-App/${COMMIT}/public/3D`;
const CACHE = new URL("./.cache/", import.meta.url);

const PI = Math.PI;
const SILVER = [0.75, 0.75, 0.75];
const ALUMINIUM = [0.86, 0.87, 0.88];

// The web app's "Genesis XL" size. Its machine frame has z = 0 at the top of
// the bed walls; ours has it at the top of travel, which is 400 mm higher.
const [COLUMN, BEAM, Z_AXIS, SIDES] = [500, 3000, 1000, [-40, 2840]];
const TOP_OF_TRAVEL = COLUMN + 40 - 140;
const gantry = (x, y, z) => [x, y, z - TOP_OF_TRAVEL];
// A mounted tool hangs this far below the head's origin.
const TOOL_Z = 35 / 2 - 15 - 9;

// `raw` parts are placed by their bare mesh, as the web app does, ignoring the
// position stored in the file. `detail` is the largest shape error, in mm.
const LAYOUT = {
  gantry: [
    ...SIDES.flatMap((y, i) => [
      { shape: "column", length: COLUMN, at: gantry(-43, y, 30), turn: [0, 0, PI / 2] },
      { part: i ? "right_bracket" : "left_bracket", raw: true, colour: SILVER,
        at: gantry(-43, y - (i ? 170 : 0), COLUMN - 30), turn: [PI / 2, PI / 2, 0] },
      { part: "horizontal_motor_housing", raw: true, colour: SILVER,
        at: gantry(-73, y + (i ? 25 : -5), COLUMN + 80), turn: [0, PI, i ? PI : 0] },
      { part: "gantry_wheel_plate", mirrorY: !i,
        at: gantry(-53, y + (i ? 23 : -3), -30), turn: [0, 0, PI / 2 + (i ? 0 : PI)] },
    ]),
    { shape: "beam", length: BEAM, at: gantry(-39, BEAM - 130, COLUMN + 40), turn: [PI / 2, 0, 0] },
    { part: "box", at: gantry(-73, -40, COLUMN - 190), turn: [0, 0, PI / 2] },
  ],
  carriage: [
    { part: "cross_slide", at: gantry(-12.5, 5, COLUMN + 105), turn: [0, 0, PI / 2] },
  ],
  utm: [
    { part: "utm", detail: 0.35, at: [0, 0, 0], turn: [0, 0, PI / 2] },
    { shape: "z_axis", length: Z_AXIS, at: [-11, 35, 0], turn: [0, 0, 0] },
    { part: "housing_vertical", raw: true, only: "80mm Vertical Motor Housing", colour: SILVER,
      at: [-7, -11, Z_AXIS - 80], turn: [0, 0, PI] },
    { part: "z_axis_motor_mount", raw: true, colour: SILVER, at: [-6, -30, Z_AXIS - 80], turn: [0, 0, PI] },
    { part: "vacuum_pump_cover", at: [1, 55, 490], turn: [0, 0, PI / 2] },
    { part: "z_stop", raw: true, colour: SILVER, at: [-16, 45, 110], turn: [0, PI / 2, 0] },
    { part: "z_stop", raw: true, colour: SILVER, at: [-16, 45, 780], turn: [0, PI / 2, 0] },
  ],
  watering_nozzle: [{ part: "watering_nozzle", detail: 0.35, at: [0, 0, TOOL_Z + 10], turn: [0, 0, PI / 2] }],
  soil_sensor: [{ part: "soil_sensor", detail: 0.35, at: [0, 0, TOOL_Z + 10], turn: [0, 0, PI / 2] }],
  seeder: [{ part: "seeder", detail: 0.35, at: [0, 0, TOOL_Z + 10], turn: [0, 0, PI / 2] }],
  weeder: [{ part: "weeder", raw: true, detail: 0.35, at: [-25, 20, TOOL_Z + 10], turn: [0, 0, -PI] }],
  rotating_weeder: [
    { part: "rotary_tool_base", detail: 0.35, at: [0, 0, TOOL_Z + 10], turn: [0, 0, PI / 2] },
    { part: "rotary_tool_implement", detail: 0.35, at: [3, 0, TOOL_Z - 42], turn: [-PI / 18, 0, PI / 2], order: "ZYX" },
  ],
  // The board behind the tools; the scene repeats it every 300 mm.
  toolbay: [{ part: "toolbay_3", at: [0, 0, -9], turn: [0, 0, -PI / 2] }],
  track: SIDES.map((y, i) => (
    { shape: "track", length: 6000, at: gantry(i ? -150 : 5850, y + (i ? 17.5 : 2.5), 2),
      turn: [-PI / 2, i ? PI / 2 : -PI / 2, 0] })),
};

// ---- Reading the source files ----

const io = new NodeIO().registerExtensions(ALL_EXTENSIONS)
  .registerDependencies({ "draco3d.decoder": await draco3d.createDecoderModule() });

async function fetched(path) {
  const cached = new URL(path.replace("/", "_"), CACHE);
  try {
    return await readFile(cached);
  } catch {
    const response = await fetch(`${SOURCE}/${path}`);
    if (!response.ok) throw new Error(`${path}: ${response.status}`);
    const bytes = Buffer.from(await response.arrayBuffer());
    await mkdir(CACHE, { recursive: true });
    await writeFile(cached, bytes);
    return bytes;
  }
}

/** The part's triangles as [colour, corner, corner, corner], in metres. */
async function trianglesOf({ part, raw, only, colour }) {
  const document = await io.readBinary(new Uint8Array(await fetched(`models/${part}.glb`)));
  const out = [];
  for (const node of document.getRoot().listNodes()) {
    const mesh = node.getMesh();
    if (!mesh || (only && node.getName() !== only)) continue;
    const world = new THREE.Matrix4().fromArray(node.getWorldMatrix());
    const instances = node.getExtension("EXT_mesh_gpu_instancing");
    const matrices = raw ? [new THREE.Matrix4()] : !instances ? [world] : copies(instances).map((m) => world.clone().multiply(m));
    for (const primitive of mesh.listPrimitives()) {
      const material = primitive.getMaterial();
      const base = material?.getBaseColorFactor() ?? [1, 1, 1, 1];
      const texture = material?.getBaseColorTexture();
      const pixels = texture && (await sharp(texture.getImage()).removeAlpha().raw().toBuffer({ resolveWithObject: true }));
      const [position, uv, index] = [primitive.getAttribute("POSITION"), primitive.getAttribute("TEXCOORD_0"), primitive.getIndices()];
      for (let t = 0; t < index.getCount(); t += 3) {
        const corners = [0, 1, 2].map((k) => index.getScalar(t + k));
        // Palette textures are flat blocks of colour, so one sample will do.
        const rgb = colour ?? (pixels ? texel(pixels, uv.getElement(corners[0], [])) : base.slice(0, 3).map(toSrgb));
        for (const matrix of matrices)
          out.push([rgb, ...corners.map((c) => new THREE.Vector3(...position.getElement(c, [])).applyMatrix4(matrix))]);
      }
    }
  }
  if (!out.length) throw new Error(`${part}: nothing found`);
  return out;
}

function copies(instances) {
  const [t, r, s] = ["TRANSLATION", "ROTATION", "SCALE"].map((k) => instances.getAttribute(k));
  return Array.from({ length: (t ?? r ?? s).getCount() }, (_, i) => new THREE.Matrix4().compose(
    new THREE.Vector3(...(t?.getElement(i, []) ?? [0, 0, 0])),
    new THREE.Quaternion(...(r?.getElement(i, []) ?? [0, 0, 0, 1])),
    new THREE.Vector3(...(s?.getElement(i, []) ?? [1, 1, 1]))));
}

function texel({ data, info }, [u, v]) {
  const at = (f, n) => Math.min(n - 1, Math.max(0, Math.floor((f - Math.floor(f)) * n)));
  const i = (at(v, info.height) * info.width + at(u, info.width)) * info.channels;
  return [data[i] / 255, data[i + 1] / 255, data[i + 2] / 255];
}

const toSrgb = (c) => (c <= 0.0031308 ? c * 12.92 : 1.055 * c ** (1 / 2.4) - 0.055);

/** An aluminium beam: FarmBot's cross-section, pulled out to its length. */
async function beamOf({ shape, length }) {
  const svg = (await fetched(`shapes/${shape}.svg`)).toString();
  // The outline is the biggest path; the others are bores, seen only end-on.
  const outline = [...svg.matchAll(/\sd="([^"]+)"/g)].map((m) => pathPoints(m[1]))
    .sort((a, b) => Math.abs(THREE.ShapeUtils.area(b)) - Math.abs(THREE.ShapeUtils.area(a)))[0];
  const geometry = new THREE.ExtrudeGeometry(new THREE.Shape(outline), { steps: 1, depth: length, bevelEnabled: false });
  const p = geometry.getAttribute("position");
  return Array.from({ length: p.count / 3 }, (_, t) => [ALUMINIUM,
    ...[0, 1, 2].map((k) => new THREE.Vector3().fromBufferAttribute(p, t * 3 + k).divideScalar(1000))]);
}

function pathPoints(d) {
  const tokens = d.match(/[a-z]|-?(?:\d*\.\d+|\d+\.?)(?:e-?\d+)?/gi);
  const points = [];
  let [i, x, y, command] = [0, 0, 0, ""];
  const next = () => Number(tokens[i++]);
  while (i < tokens.length) {
    if (/[a-z]/i.test(tokens[i])) command = tokens[i++];
    const relative = command === command.toLowerCase();
    const [ox, oy] = relative ? [x, y] : [0, 0];
    switch (command.toLowerCase()) {
      case "z": continue;
      case "m": case "l": [x, y] = [ox + next(), oy + next()]; break;
      case "h": x = ox + next(); break;
      case "v": y = oy + next(); break;
      case "c": {
        const c = [0, 1, 2].map(() => new THREE.Vector2(ox + next(), oy + next()));
        points.push(new THREE.CubicBezierCurve(new THREE.Vector2(x, y), ...c).getPoint(0.5));
        [x, y] = [c[2].x, c[2].y];
        break;
      }
      default: throw new Error(`path command ${command}`);
    }
    points.push(new THREE.Vector2(x, y));
  }
  return points.filter((p, k) => p.distanceTo(points[(k + 1) % points.length]) > 0.02);
}

// ---- Placing and simplifying ----

async function placed(item) {
  const triangles = await (item.part ? trianglesOf(item) : beamOf(item));
  const matrix = new THREE.Matrix4().compose(
    new THREE.Vector3(...item.at).divideScalar(1000),
    new THREE.Quaternion().setFromEuler(new THREE.Euler(...item.turn, item.order ?? "XYZ")),
    new THREE.Vector3(1, item.mirrorY ? -1 : 1, 1));
  return triangles.map(([rgb, a, b, c]) => {
    const [p, q, r] = [a, b, c].map((v) => v.applyMatrix4(matrix));
    return matrix.determinant() < 0 ? [rgb, p, r, q] : [rgb, p, q, r];
  });
}

/** One mesh per colour: shared corners joined, then details below `detail` dropped. */
function meshes(triangles, detail) {
  const byColour = new Map();
  for (const [rgb, ...corners] of triangles) {
    const key = rgb.map((c) => (Math.round(c * 20) / 20).toFixed(2)).join(" ");
    if (!byColour.has(key)) byColour.set(key, { seen: new Map(), vertex: [], face: [] });
    const { seen, vertex, face } = byColour.get(key);
    for (const corner of corners) {
      const at = corner.toArray().map((v) => Math.round(v * 1e5) / 1e5);
      const id = at.join();
      if (!seen.has(id)) seen.set(id, vertex.push(at) - 1);
      face.push(seen.get(id));
    }
  }
  return [...byColour].flatMap(([key, { vertex, face }]) => {
    const [kept] = MeshoptSimplifier.simplify(
      new Uint32Array(face), new Float32Array(vertex.flat()), 3, 0, detail / 1000, ["ErrorAbsolute", "Prune"]);
    const slot = new Map();
    const faces = [];
    for (let t = 0; t < kept.length; t += 3) {
      const [a, b, c] = kept.subarray(t, t + 3);
      if (a === b || b === c || a === c) continue;
      for (const v of [a, b, c]) faces.push(slot.get(v) ?? (slot.set(v, slot.size), slot.size - 1));
    }
    return faces.length >= 12
      ? [{ rgb: key.split(" ").map(Number), vertex: [...slot.keys()].flatMap((v) => vertex[v]), face: faces }] : [];
  });
}

await MeshoptSimplifier.ready;
const out = {};
for (const [body, items] of Object.entries(LAYOUT)) {
  // Beams keep every edge of their profile; parts lose the invisible ones.
  const done = [];
  for (const item of items) done.push(...meshes(await placed(item), item.shape ? 0.02 : item.detail ?? 0.6));
  // Same colour on the same body: one mesh, so the scene stays small.
  const merged = new Map();
  for (const { rgb, vertex, face } of done) {
    const into = merged.get(rgb.join()) ?? merged.set(rgb.join(), { rgb, vertex: [], face: [] }).get(rgb.join());
    const offset = into.vertex.length / 3;
    for (const v of vertex) into.vertex.push(v);
    for (const f of face) into.face.push(f + offset);
  }
  out[body] = [...merged.values()];
  const triangles = out[body].map((m) => m.face.length / 3);
  console.log(`${body.padEnd(16)} ${String(triangles.reduce((a, b) => a + b, 0)).padStart(6)} triangles in ${triangles.length} colours`);
}
await writeFile(new URL("./parts.json", import.meta.url), JSON.stringify({ commit: COMMIT, bodies: out }));
