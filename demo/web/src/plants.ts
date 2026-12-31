/** The plants and the soil, drawn from their own models (demo/plants).
 * MuJoCo only knows where each plant stands and how tall it is. */
import * as THREE from "three";

interface Model {
  plant: string;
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

/** One instanced mesh per model. `spots`: where each plant leaves the soil. */
export function plantMeshes(files: GardenFiles, spots: Map<number, THREE.Vector3>): THREE.InstancedMesh[] {
  const material = new THREE.MeshStandardMaterial({
    map: files.leaves,
    vertexColors: true,
    side: THREE.DoubleSide,
    roughness: 0.62,
  });
  const byModel = new Map<string, number[]>();
  for (const index of spots.keys()) {
    const { model } = files.looks[index];
    byModel.set(model, [...(byModel.get(model) ?? []), index]);
  }
  return [...byModel].map(([name, plants]) => {
    const mesh = new THREE.InstancedMesh(geometry(files, files.models[name]), material, plants.length);
    mesh.name = files.models[name].plant;
    mesh.castShadow = mesh.receiveShadow = true;
    const [turn, size, matrix] = [new THREE.Quaternion(), new THREE.Vector3(), new THREE.Matrix4()];
    plants.forEach((index, slot) => {
      const look = files.looks[index];
      turn.setFromAxisAngle(new THREE.Vector3(0, 0, 1), (look.turn * Math.PI) / 180);
      mesh.setMatrixAt(slot, matrix.compose(spots.get(index)!, turn, size.setScalar(look.scale)));
    });
    mesh.computeBoundingSphere();
    return mesh;
  });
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

/** The top of the bed: a photo of soil that darkens where it has been watered. */
export class Soil {
  readonly mesh: THREE.Mesh;
  private readonly map: THREE.DataTexture;
  private readonly moisture = new Map<number, number>();
  private readonly columns: number;
  private readonly rows: number;

  constructor(
    files: GardenFiles,
    private readonly bed: { x: number; y: number; width: number; depth: number; z: number },
    private readonly spots: Map<number, THREE.Vector3>,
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
      shader.vertexShader = shader.vertexShader
        .replace("#include <common>", "#include <common>\nattribute vec2 place;\nvarying vec2 vPlace;")
        .replace("#include <begin_vertex>", "#include <begin_vertex>\nvPlace = place;");
      shader.fragmentShader = shader.fragmentShader
        .replace("#include <common>", "#include <common>\nuniform sampler2D wetness;\nvarying vec2 vPlace;")
        .replace(
          "#include <map_fragment>",
          `#include <map_fragment>
          float wet = texture2D(wetness, vPlace).r;
          // The same photo at another size breaks up its repeats.
          float patches = texture2D(map, vMapUv * 0.23 + 0.4).g;
          float grey = dot(diffuseColor.rgb, vec3(0.4, 0.4, 0.2)) * (0.98 + 0.75 * patches);
          vec3 loam = mix(diffuseColor.rgb, grey * vec3(1.18, 1.0, 0.84), 0.62);
          diffuseColor.rgb = loam * mix(vec3(3.1, 3.0, 2.9), vec3(0.62, 0.52, 0.45), wet);`,
        )
        .replace("#include <roughnessmap_fragment>", "#include <roughnessmap_fragment>\nroughnessFactor = mix(1.0, 0.8, wet);");
    };
    this.mesh = new THREE.Mesh(ground, material);
    this.mesh.position.set(bed.x, bed.y, bed.z);
    this.mesh.receiveShadow = true;
  }

  /** Bring the picture up to date with the garden. Empties `changed`. */
  update(changed: Map<number, number>) {
    if (!changed.size) return;
    for (const [index, moisture] of changed) this.moisture.set(index, Math.min(moisture, 1));
    changed.clear();
    const data = this.map.image.data as Uint8Array;
    data.fill(0);
    const reach = Math.ceil((WET_WIDTH * 1.4) / TEXEL);
    for (const [index, moisture] of this.moisture) {
      const [cx, cy] = this.texel(index);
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

  /** How wet the soil is drawn beside each plant, 0 to 1. */
  drawn(): Record<number, number> {
    const data = this.map.image.data as Uint8Array;
    return Object.fromEntries([...this.spots.keys()].map((index) => {
      const [x, y] = this.texel(index);
      return [index, data[y * this.columns + x] / 255];
    }));
  }

  private texel(index: number): [number, number] {
    const { x, y } = this.spots.get(index)!;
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
