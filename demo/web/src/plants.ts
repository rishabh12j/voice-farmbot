/** The plants and the soil, drawn from their own models (demo/plants).
 * MuJoCo only knows where Maynooth's plants stand and how tall they are, and
 * nothing about the visitor's. */
import * as THREE from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

interface Model {
  plant: string;
  height: number;
  vertices: number;
  triangles: number;
  position: number;
  normal: number;
  uv: number;
  shade: number;
  index: number;
}
interface Look {
  model: string;
  turn: number;
  scale: number;
}
export interface GardenFiles {
  models: Record<string, Model>;
  looks: Record<string, Look>;
  raw: ArrayBuffer;
  leaves: THREE.Texture;
  soil: THREE.Texture;
  soilNormal: THREE.Texture;
}

export async function loadGarden(folder: string): Promise<GardenFiles> {
  const file = async (name: string) => {
    const response = await fetch(folder + name);
    if (!response.ok) throw new Error(`${name}: ${response.status}`);
    return response;
  };
  const textures = new THREE.TextureLoader();
  const [{ models, looks }, raw, leaves, soil, soilNormal] = await Promise.all([
    file("plants.json").then((r) => r.json()),
    file("plants.bin").then((r) => r.arrayBuffer()),
    textures.loadAsync(folder + "leaves.webp"),
    textures.loadAsync(folder + "soil.webp"),
    textures.loadAsync(folder + "soil_normal.webp"),
  ]);
  leaves.colorSpace = soil.colorSpace = THREE.SRGBColorSpace;
  leaves.flipY = false; // the atlas counts from the top
  leaves.anisotropy = soil.anisotropy = soilNormal.anisotropy = 8;
  for (const t of [soil, soilNormal]) t.wrapS = t.wrapT = THREE.RepeatWrapping;
  return { models, looks, raw, leaves, soil, soilNormal };
}

const SEEDLING = 0.25; // how big a plant starts, next to full-grown
const SEED = "seeds"; // drawn for anything not up yet, whatever it will be
const LABEL = 0.05; // how far the label beside a sown seed stands out of the soil, m
const LIMP = 0.65; // how tall a plant that badly needs water stands
const FRESH = new THREE.Color(1, 1, 1);
const PARCHED = new THREE.Color(1, 0.82, 0.42); // the leaves' own colour is multiplied by this

/** A plant as it is drawn: where it leaves the soil (m), and how it's doing. */
export interface Planted {
  x: number;
  y: number;
  look: Look;
  growth: number;
  droop: number;
}

/** Which model stands for plant number `index`. Neighbours of a kind differ. */
export function lookOf({ models }: GardenFiles, index: number, kind: string): Look {
  const kinds = Object.keys(models).filter((name) => models[name].plant === kind);
  return { model: kinds[index % kinds.length], turn: (index * 137.508) % 360, scale: 0.9 + 0.1 * ((index * 0.618) % 1) };
}

const isSeed = (plant: Planted) => plant.growth < 0;

/** All the plants in a bed, one instanced mesh per model. */
export class Plants {
  readonly group = new THREE.Group();
  private readonly material: THREE.MeshStandardMaterial;
  private readonly plain = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 1 });
  private readonly meshes = new Map<string, THREE.InstancedMesh>();
  private plants: ReadonlyMap<number, Planted> = new Map();
  private drawnAs = "";

  constructor(
    private readonly files: GardenFiles,
    private readonly soilZ: number,
  ) {
    this.material = new THREE.MeshStandardMaterial({ map: files.leaves, vertexColors: true, side: THREE.DoubleSide, roughness: 0.62 });
  }

  show(plants: ReadonlyMap<number, Planted>) {
    const now = [...plants].map(([i, p]) => `${i} ${p.x} ${p.y} ${p.growth} ${p.droop.toFixed(2)}`).join();
    if (now === this.drawnAs) return;
    this.drawnAs = now;
    this.plants = plants;
    const byModel = new Map<string, number[]>();
    for (const [index, plant] of plants) {
      const name = isSeed(plant) ? SEED : plant.look.model;
      byModel.set(name, [...(byModel.get(name) ?? []), index]);
    }
    for (const [name, mesh] of this.meshes) if (!byModel.has(name)) mesh.count = 0;
    const [at, turn, matrix, colour] = [new THREE.Vector3(), new THREE.Quaternion(), new THREE.Matrix4(), new THREE.Color()];
    for (const [name, indexes] of byModel) {
      const mesh = this.meshFor(name, indexes.length);
      indexes.forEach((index, slot) => {
        const plant = plants.get(index)!;
        turn.setFromAxisAngle(new THREE.Vector3(0, 0, 1), (plant.look.turn * Math.PI) / 180);
        mesh.setMatrixAt(slot, matrix.compose(at.set(plant.x, plant.y, this.soilZ), turn, size(plant)));
        mesh.setColorAt(slot, isSeed(plant) ? FRESH : colour.lerpColors(FRESH, PARCHED, plant.droop));
      });
      mesh.count = indexes.length;
      mesh.instanceMatrix.needsUpdate = mesh.instanceColor!.needsUpdate = true;
      mesh.computeBoundingSphere();
    }
  }

  private meshFor(name: string, room: number): THREE.InstancedMesh {
    const old = this.meshes.get(name);
    if (old && old.instanceMatrix.count >= room) return old;
    const [shape, material] = name === SEED ? [mound, this.plain] : [() => geometry(this.files, this.files.models[name]), this.material];
    const mesh = new THREE.InstancedMesh(old?.geometry ?? shape(), material, Math.ceil(room / 8) * 8);
    mesh.name = name === SEED ? SEED : this.files.models[name].plant;
    mesh.castShadow = mesh.receiveShadow = true;
    old?.removeFromParent();
    old?.dispose();
    this.meshes.set(name, mesh);
    this.group.add(mesh);
    return mesh;
  }

  /** How many plants of each kind are drawn, and how many seeds. */
  drawn(): Record<string, number> {
    const drawn: Record<string, number> = {};
    for (const mesh of this.meshes.values()) if (mesh.count) drawn[mesh.name] = (drawn[mesh.name] ?? 0) + mesh.count;
    return drawn;
  }

  /** How tall each plant is drawn, m. */
  heights = (): Map<number, number> =>
    new Map([...this.plants].map(([index, plant]) => [index, isSeed(plant) ? LABEL : size(plant).z * this.files.models[plant.look.model].height]));

  /** Where a plant leaves the soil. */
  base(index: number): THREE.Vector3 | null {
    const plant = this.plants.get(index);
    return plant ? new THREE.Vector3(plant.x, plant.y, this.soilZ) : null;
  }

  dispose() {
    for (const mesh of this.meshes.values()) {
      mesh.geometry.dispose();
      mesh.dispose();
    }
    this.material.dispose();
    this.plain.dispose();
  }
}

/** What marks a sown seed: a little heap of soil, and a label stuck in it. */
function mound(): THREE.BufferGeometry {
  const heap = new THREE.SphereGeometry(0.036, 18, 6, 0, 2 * Math.PI, 0, Math.PI / 2).rotateX(Math.PI / 2).scale(1, 1, 0.42);
  const label = new THREE.BoxGeometry(0.016, 0.002, LABEL + 0.02).translate(0.034, 0, LABEL / 2 - 0.01);
  for (const [shape, colour] of [[heap, 0x5b4433], [label, 0xf3efe2]] as const) {
    const [r, g, b] = new THREE.Color(colour).toArray();
    const count = shape.attributes.position.count;
    shape.setAttribute("color", new THREE.BufferAttribute(Float32Array.from({ length: count * 3 }, (_, i) => [r, g, b][i % 3]), 3));
  }
  return mergeGeometries([heap, label])!;
}

function size({ look, growth, droop }: Planted): THREE.Vector3 {
  if (growth < 0) return new THREE.Vector3(1, 1, 1);
  const full = look.scale * (SEEDLING + (1 - SEEDLING) * growth);
  const wide = full * (1 + 0.08 * droop); // leaves that hang down also hang out
  return new THREE.Vector3(wide, wide, full * (1 - (1 - LIMP) * droop));
}

function geometry({ raw }: GardenFiles, m: Model): THREE.BufferGeometry {
  const shape = new THREE.BufferGeometry();
  const position = Float32Array.from(new Int16Array(raw, m.position, m.vertices * 3), (v) => v * 1e-5); // from hundredths of a mm
  shape.setAttribute("position", new THREE.BufferAttribute(position, 3));
  shape.setAttribute("normal", new THREE.BufferAttribute(new Int8Array(raw, m.normal, m.vertices * 3), 3, true));
  shape.setAttribute("uv", new THREE.BufferAttribute(new Uint16Array(raw, m.uv, m.vertices * 2), 2, true));
  shape.setAttribute("color", new THREE.BufferAttribute(new Uint8Array(raw, m.shade, m.vertices * 3), 3, true));
  shape.setIndex(new THREE.BufferAttribute(new Uint16Array(raw, m.index, m.triangles * 3), 1));
  return shape;
}

// ---- Soil ----

const WET_WIDTH = 0.15; // how far a watering spreads from the stem, m
const TEXEL = 0.0125; // m of soil per point of the wetness map
const PICTURE = 1.05; // m of soil the photo covers
// The photo's own colour is multiplied by these. Darker would look like wetter.
const KINDS: Record<string, [number, number, number]> = { loam: [1, 1, 1], sandy: [1.32, 1.2, 0.98], clay: [1.18, 0.82, 0.68] };

/** The top of the bed: a photo of soil that darkens where it has been watered. */
export class Soil {
  readonly mesh: THREE.Mesh;
  private readonly map: THREE.DataTexture;
  private spots: ReadonlyMap<number, { x: number; y: number }> = new Map();
  private moisture = new Map<number, number>();
  private drawnAs = "";
  private readonly tint = new THREE.Color(1, 1, 1);
  private readonly columns: number;
  private readonly rows: number;

  constructor(
    files: GardenFiles,
    private readonly bed: { x: number; y: number; width: number; depth: number; z: number },
  ) {
    this.columns = Math.ceil(bed.width / TEXEL);
    this.rows = Math.ceil(bed.depth / TEXEL);
    this.map = new THREE.DataTexture(new Uint8Array(this.columns * this.rows), this.columns, this.rows, THREE.RedFormat);
    this.map.magFilter = this.map.minFilter = THREE.LinearFilter;
    this.map.unpackAlignment = 1;
    this.map.needsUpdate = true;

    const ground = new THREE.PlaneGeometry(bed.width, bed.depth, Math.round(bed.width / 0.035), Math.round(bed.depth / 0.035));
    const at = ground.attributes.position;
    const uv = ground.attributes.uv;
    const place = new Float32Array(at.count * 2);
    for (let i = 0; i < at.count; i++) {
      const [x, y] = [at.getX(i) + bed.x, at.getY(i) + bed.y];
      at.setZ(i, lumps(x, y));
      place.set([uv.getX(i), uv.getY(i)], i * 2);
      uv.setXY(i, x / PICTURE, y / PICTURE);
    }
    ground.computeVertexNormals();
    ground.setAttribute("place", new THREE.BufferAttribute(place, 2));

    const material = new THREE.MeshStandardMaterial({
      map: files.soil,
      normalMap: files.soilNormal,
      normalScale: new THREE.Vector2(1.1, 1.1),
      roughness: 1,
    });
    material.onBeforeCompile = (shader) => {
      shader.uniforms.wetness = { value: this.map };
      shader.uniforms.tint = { value: this.tint };
      shader.vertexShader = shader.vertexShader
        .replace("#include <common>", "#include <common>\nattribute vec2 place;\nvarying vec2 vPlace;")
        .replace("#include <begin_vertex>", "#include <begin_vertex>\nvPlace = place;");
      shader.fragmentShader = shader.fragmentShader
        .replace("#include <common>", "#include <common>\nuniform sampler2D wetness;\nuniform vec3 tint;\nvarying vec2 vPlace;")
        .replace(
          "#include <map_fragment>",
          `#include <map_fragment>
          float wet = texture2D(wetness, vPlace).r;
          // The same photo at another size breaks up its repeats.
          float patches = texture2D(map, vMapUv * 0.23 + 0.4).g;
          float grey = dot(diffuseColor.rgb, vec3(0.4, 0.4, 0.2)) * (0.98 + 0.75 * patches);
          vec3 loam = mix(diffuseColor.rgb, grey * vec3(1.18, 1.0, 0.84), 0.62);
          diffuseColor.rgb = loam * tint * mix(vec3(3.1, 3.0, 2.9), vec3(0.62, 0.52, 0.45), wet);`,
        )
        .replace("#include <roughnessmap_fragment>", "#include <roughnessmap_fragment>\nroughnessFactor = mix(1.0, 0.8, wet);");
    };
    this.mesh = new THREE.Mesh(ground, material);
    this.mesh.position.set(bed.x, bed.y, bed.z);
    this.mesh.receiveShadow = true;
  }

  /** `soil`: as in the garden's settings. */
  colour(soil: string) {
    this.tint.setRGB(...KINDS[soil]);
  }

  /** Bring the picture up to date: where the plants are, and how wet it is around them. */
  show(spots: ReadonlyMap<number, { x: number; y: number }>, moisture: Iterable<[number, number]>) {
    this.spots = spots;
    this.moisture = new Map(moisture);
    const now = [...spots].map(([i, { x, y }]) => `${i} ${x} ${y} ${Math.round((this.moisture.get(i) ?? 0) * 200)}`).join();
    if (now === this.drawnAs) return;
    this.drawnAs = now;
    this.paint();
  }

  /** The same plants as before, some with wetter soil. Empties `changed`. */
  update(changed: Map<number, number>) {
    if (!changed.size) return;
    for (const [index, moisture] of changed) this.moisture.set(index, Math.min(moisture, 1));
    changed.clear();
    this.paint();
  }

  private paint() {
    const data = this.map.image.data as Uint8Array;
    data.fill(0);
    const reach = Math.ceil((WET_WIDTH * 1.4) / TEXEL);
    for (const [index, spot] of this.spots) {
      const moisture = this.moisture.get(index) ?? 0;
      const [cx, cy] = this.texel(spot);
      for (let y = Math.max(cy - reach, 0); y <= Math.min(cy + reach, this.rows - 1); y++)
        for (let x = Math.max(cx - reach, 0); x <= Math.min(cx + reach, this.columns - 1); x++) {
          const [dx, dy] = [(x - cx) * TEXEL, (y - cy) * TEXEL];
          const angle = Math.atan2(dy, dx);
          // Water never spreads in a perfect circle.
          const edge = WET_WIDTH * (1 + 0.1 * Math.sin(3 * angle + index) + 0.07 * Math.sin(7 * angle + index * 2.3));
          const share = THREE.MathUtils.smoothstep(edge - Math.hypot(dx, dy), -0.015, 0.05);
          const at = y * this.columns + x;
          data[at] = Math.max(data[at], Math.round(255 * moisture * share));
        }
    }
    this.map.needsUpdate = true;
  }

  /** What the photo's colour is multiplied by. */
  coloured = () => this.tint.toArray();

  /** How wet the soil is drawn beside each plant, 0 to 1. */
  drawn(): Record<number, number> {
    const data = this.map.image.data as Uint8Array;
    return Object.fromEntries([...this.spots].map(([index, spot]) => {
      const [x, y] = this.texel(spot);
      return [index, data[y * this.columns + x] / 255];
    }));
  }

  dispose() {
    this.mesh.geometry.dispose();
    (this.mesh.material as THREE.Material).dispose();
    this.map.dispose();
  }

  private texel({ x, y }: { x: number; y: number }): [number, number] {
    return [
      Math.floor((x - this.bed.x + this.bed.width / 2) / TEXEL),
      Math.floor((y - this.bed.y + this.bed.depth / 2) / TEXEL),
    ];
  }
}

/** Raked soil isn't flat: clods of up to about 5 mm. */
function lumps(x: number, y: number): number {
  const clod = (Math.sin(x * 127.1 + y * 311.7) * 43758.5453) % 1; // the same clods on every visit
  return 0.0012 * (Math.sin(x * 23 + 2 * Math.sin(y * 9)) + Math.sin(y * 31 + 2 * Math.sin(x * 13))) + 0.002 * clod - 0.001;
}
