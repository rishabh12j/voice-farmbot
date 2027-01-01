/** Draws the MuJoCo scene with three.js. The robot, tools and bed are the
 * MuJoCo model's own shapes. The plants and the soil are drawn from demo/plants,
 * where MuJoCo has stand-ins; the light, the ground and the falling water are
 * added here. */
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

import { type GardenFiles, plantMeshes, Soil } from "./plants.ts";
import { Roam } from "./roam.ts";
import type { World } from "./world.ts";

const STAND_IN_GROUP = 3; // growmate_demo/scene.py
const DROPS = 90;
// Height of the upright above the head, in metres.
const UPRIGHT = 1.0;
const UP = new THREE.Vector3(0, 0, 1);

// MuJoCo's cylinders stand along z, three.js's along y.
const SHAPES: Record<number, () => THREE.BufferGeometry> = {
  2: () => new THREE.SphereGeometry(1, 20, 14),
  4: () => new THREE.SphereGeometry(1, 20, 14),
  5: () => new THREE.CylinderGeometry(1, 1, 2, 32).rotateX(Math.PI / 2),
  6: () => new THREE.BoxGeometry(2, 2, 2),
};
const [PLANE, SPHERE, CAPSULE, CYLINDER, MESH] = [0, 2, 3, 5, 7];
// Edges sharper than this are drawn as edges, not as rounded corners.
const SMOOTH = Math.cos((38 * Math.PI) / 180);

export type Camera = "bed" | "robot" | "free";

export class View {
  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(38, 1, 0.05, 60);
  private readonly controls: OrbitControls;
  readonly roam: Roam;
  private readonly moving: { mesh: THREE.InstancedMesh; slot: number; geom: number }[] = [];
  private readonly plants: THREE.InstancedMesh[];
  private readonly soil: Soil;
  private readonly parts: { mesh: THREE.Mesh; body: number }[] = [];
  private readonly drops: THREE.InstancedMesh;
  private readonly led = new THREE.MeshStandardMaterial({ color: 0xf4f4ea, roughness: 0.4 });
  private readonly lamp = new THREE.PointLight(0xffe9c4, 0, 3.5, 1.2);
  private readonly head: number;
  private readonly soilZ: number;
  private readonly sun = new THREE.DirectionalLight(0xfff3df, 2.6);
  private readonly calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  private following = false;
  private flying: { to: THREE.Vector3; look: THREE.Vector3 } | null = null;
  private wetFor = 0;

  /** Throws if the browser has no 3D graphics. */
  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly world: World,
    files: GardenFiles,
    /** Someone pressed a walking key, so wants to roam. */
    wantsToRoam: () => void,
  ) {
    const phone = matchMedia("(max-width: 820px)").matches;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, phone ? 1.75 : 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer.toneMapping = THREE.NeutralToneMapping;

    this.head = world.id("body", "utm");
    const bed = world.id("geom", "bed_soil");
    const [at, half] = [world.data.geom_xpos, world.model.geom_size];
    this.soilZ = at[bed * 3 + 2] + half[bed * 3 + 2];
    const spots = new Map(Object.keys(files.looks).map((index) => {
      const post = world.id("geom", `plant_${index}`);
      return [Number(index), new THREE.Vector3(at[post * 3], at[post * 3 + 1], this.soilZ)];
    }));
    this.plants = plantMeshes(files, spots);
    this.soil = new Soil(files, { x: at[bed * 3], y: at[bed * 3 + 1], width: half[bed * 3] * 2, depth: half[bed * 3 + 1] * 2, z: this.soilZ }, spots);
    this.scene.add(this.soil.mesh, ...this.plants);
    this.addShapes();
    this.addParts();
    this.addSurroundings(phone ? 1024 : 2048);
    this.drops = new THREE.InstancedMesh(
      new THREE.SphereGeometry(0.0055, 8, 6),
      new THREE.MeshStandardMaterial({ color: 0x8fd0f5, roughness: 0.1, transparent: true, opacity: 0.85 }),
      DROPS,
    );
    this.drops.frustumCulled = false;
    this.drops.count = 0;
    this.scene.add(this.drops);

    this.camera.up.copy(UP);
    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.enableDamping = true;
    this.controls.minDistance = 0.6;
    this.controls.maxDistance = 14;
    this.controls.maxPolarAngle = Math.PI / 2 - 0.05;
    this.controls.addEventListener("start", () => (this.flying = null));
    // Anywhere over the bed and a few metres around it, from just above the soil.
    const room = new THREE.Box3(new THREE.Vector3(-5, -8, this.soilZ + 0.06), new THREE.Vector3(12, 10, 7));
    this.roam = new Roam(this.camera, canvas, room, wantsToRoam);
    this.resize();
    this.look("bed", true);
    new ResizeObserver(() => this.resize()).observe(canvas.parentElement!);
  }

  look(at: Camera, now = false) {
    this.following = at === "robot";
    this.controls.zoomToCursor = at === "bed"; // not while following, which keeps the robot in the middle
    this.controls.enabled = at !== "free";
    if (at === "free") {
      this.flying = null;
      return this.roam.start();
    }
    if (this.roam.on) {
      this.roam.stop();
      this.controls.target.copy(this.camera.position).add(this.roam.facing().multiplyScalar(2)); // turn from where it looks now
    }
    const head = this.headPosition();
    const narrow = this.camera.aspect < 1.25;
    this.flying = this.following
      ? { look: head.clone().setZ(-0.28), to: head.clone().add(new THREE.Vector3(1.25, -1.35, 0.75)) }
      : {
          look: new THREE.Vector3(2.75, 1.3, -0.55),
          to: narrow ? new THREE.Vector3(8.9, -5.1, 5.4) : new THREE.Vector3(6.1, -4.2, 3.5),
        };
    if (now || this.calm) {
      this.camera.position.copy(this.flying.to);
      this.controls.target.copy(this.flying.look);
      this.flying = null;
    }
  }

  /** Where the camera is and which way it faces. */
  where() {
    return { at: this.camera.position.toArray(), facing: this.roam.facing().toArray() };
  }

  /** How far down the canvas the top of the robot's upright is, in CSS pixels. */
  robotTop(): number {
    return this.onScreen(this.headPosition().add(new THREE.Vector3(0, 0, UPRIGHT))).y;
  }

  /** What is drawn in the bed: how many plants of each kind, and how wet the
   * soil looks beside each plant, 0 to 1. */
  garden() {
    const drawn: Record<string, number> = {};
    for (const mesh of this.plants) drawn[mesh.name] = (drawn[mesh.name] ?? 0) + mesh.count;
    return { drawn, wetness: this.soil.drawn() };
  }

  /** Where to put the robot's label, in CSS pixels: above its upright, or
   * just above the head when the view is too close to show the upright. */
  labelSpot(): { x: number; y: number; visible: boolean } {
    return this.onScreen(this.headPosition().add(new THREE.Vector3(0, 0, this.following ? 0.2 : UPRIGHT)));
  }

  private onScreen(at: THREE.Vector3): { x: number; y: number; visible: boolean } {
    const p = at.project(this.camera);
    const { clientWidth: w, clientHeight: h } = this.canvas;
    return { x: ((p.x + 1) / 2) * w, y: ((1 - p.y) / 2) * h, visible: Math.abs(p.x) < 1 && Math.abs(p.y) < 1 && p.z < 1 };
  }

  render(dt: number) {
    this.moveShapes();
    this.soil.update(this.world.changedSoil);
    this.pour(dt);
    const lit = this.world.light;
    this.led.emissive.set(lit ? 0xffdf9e : 0x000000);
    this.led.emissiveIntensity = lit ? 2.5 : 0;
    this.lamp.intensity = lit ? 5 : 0;
    const head = this.headPosition();
    this.lamp.position.set(head.x + 0.1, head.y, 0.1);

    const ease = 1 - Math.exp(-dt * 5);
    if (this.roam.on) this.roam.update(dt);
    else if (this.flying) {
      this.camera.position.lerp(this.flying.to, ease);
      this.controls.target.lerp(this.flying.look, ease);
      if (this.camera.position.distanceTo(this.flying.to) < 0.02) this.flying = null;
    } else if (this.following) {
      const drift = head.setZ(-0.28).sub(this.controls.target).multiplyScalar(ease);
      this.controls.target.add(drift);
      this.camera.position.add(drift);
    }
    if (!this.roam.on) this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }

  // ---- Building the scene ----

  private addShapes() {
    const { model } = this.world;
    const byShape = new Map<number, number[]>();
    const ledGeom = this.world.id("geom", "led");
    for (let g = 0; g < model.ngeom; g++) {
      const type = model.geom_type[g];
      if (type === PLANE || type === MESH || model.geom_group[g] === STAND_IN_GROUP) continue;
      const shape = type === CAPSULE ? CYLINDER : type;
      // The lamp strip glows, so it needs a material of its own.
      const key = g === ledGeom ? -1 : shape;
      byShape.set(key, [...(byShape.get(key) ?? []), g]);
    }
    const colour = new THREE.Color();
    for (const [key, geoms] of byShape) {
      const shape = SHAPES[key === -1 ? 6 : key]();
      const material = key === -1 ? this.led : new THREE.MeshStandardMaterial({ roughness: 0.78 });
      const mesh = new THREE.InstancedMesh(shape, material, geoms.length);
      mesh.frustumCulled = false;
      mesh.castShadow = mesh.receiveShadow = true;
      geoms.forEach((geom, slot) => {
        const c = model.geom_rgba;
        colour.setRGB(c[geom * 4], c[geom * 4 + 1], c[geom * 4 + 2], THREE.SRGBColorSpace);
        mesh.setColorAt(slot, colour);
        this.place(mesh, slot, geom);
        if (model.geom_bodyid[geom] !== 0) this.moving.push({ mesh, slot, geom });
      });
      this.scene.add(mesh);
    }
  }

  /** FarmBot's 3D parts: all of a body's meshes become one coloured mesh. */
  private addParts() {
    const { model, data } = this.world;
    const material = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.55, metalness: 0.1 });
    const byBody = new Map<number, number[]>();
    for (let g = 0; g < model.ngeom; g++)
      if (model.geom_type[g] === MESH) {
        const body = model.geom_bodyid[g];
        byBody.set(body, [...(byBody.get(body) ?? []), g]);
      }
    for (const [body, geoms] of byBody) {
      const size = geoms.reduce((sum, g) => sum + model.mesh_facenum[model.geom_dataid[g]] * 9, 0);
      const [position, normal, colour] = [0, 1, 2].map(() => new Float32Array(size));
      const toBody = pose(data.xpos, data.xmat, body).invert();
      const rgb = new THREE.Color();
      let at = 0;
      for (const g of geoms) {
        const shape = corners(model, model.geom_dataid[g], pose(data.geom_xpos, data.geom_xmat, g).premultiply(toBody));
        position.set(shape.position, at);
        normal.set(shape.normal, at);
        rgb.setRGB(model.geom_rgba[g * 4], model.geom_rgba[g * 4 + 1], model.geom_rgba[g * 4 + 2], THREE.SRGBColorSpace);
        for (let i = 0; i < shape.position.length; i += 3) rgb.toArray(colour, at + i);
        at += shape.position.length;
      }
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position", new THREE.BufferAttribute(position, 3));
      geometry.setAttribute("normal", new THREE.BufferAttribute(normal, 3));
      geometry.setAttribute("color", new THREE.BufferAttribute(colour, 3));
      const mesh = new THREE.Mesh(geometry, material);
      mesh.castShadow = mesh.receiveShadow = true;
      mesh.matrixAutoUpdate = false;
      this.parts.push({ mesh, body });
      this.scene.add(mesh);
    }
  }

  private addSurroundings(shadowSize: number) {
    const dark = matchMedia("(prefers-color-scheme: dark)").matches;
    const sky = new THREE.Color(dark ? 0x1b2a24 : 0xdfe9e2);
    this.scene.background = sky;
    this.scene.fog = new THREE.Fog(sky, 11, 24);
    const ground = new THREE.Mesh(
      new THREE.CircleGeometry(26, 48),
      new THREE.MeshStandardMaterial({ color: dark ? 0x2d3f35 : 0xaebfae, roughness: 1 }),
    );
    ground.position.set(2.8, 1.4, this.soilZ - 0.4);
    ground.receiveShadow = true;
    this.scene.add(ground);

    this.scene.add(new THREE.HemisphereLight(0xeaf4ff, 0x8a7a62, dark ? 1.1 : 1.7));
    this.sun.intensity = dark ? 1.7 : 2.6;
    this.sun.position.set(5.2, -3.2, 6);
    this.sun.target.position.set(2.8, 1.4, -0.5);
    this.sun.castShadow = true;
    this.sun.shadow.mapSize.set(shadowSize * 2, shadowSize);
    this.sun.shadow.bias = -0.0004;
    this.sun.shadow.normalBias = 0.012;
    Object.assign(this.sun.shadow.camera, { left: -4, right: 4, top: 3.2, bottom: -3.2, near: 1, far: 14 });
    this.scene.add(this.sun, this.sun.target, this.lamp);
  }

  // ---- Each frame ----

  private static readonly matrix = new THREE.Matrix4();

  private place(mesh: THREE.InstancedMesh, slot: number, geom: number) {
    const { model, data } = this.world;
    const [s, x, r] = [model.geom_size, data.geom_xpos, data.geom_xmat];
    const [i, p, q] = [geom * 3, geom * 3, geom * 9];
    const type = model.geom_type[geom];
    const [sx, sy, sz] =
      type === SPHERE ? [s[i], s[i], s[i]]
      : type === CYLINDER ? [s[i], s[i], s[i + 1]]
      : type === CAPSULE ? [s[i], s[i], s[i + 1] + s[i]]
      : [s[i], s[i + 1], s[i + 2]];
    // prettier-ignore
    View.matrix.set(
      r[q] * sx, r[q + 1] * sy, r[q + 2] * sz, x[p],
      r[q + 3] * sx, r[q + 4] * sy, r[q + 5] * sz, x[p + 1],
      r[q + 6] * sx, r[q + 7] * sy, r[q + 8] * sz, x[p + 2],
      0, 0, 0, 1,
    );
    mesh.setMatrixAt(slot, View.matrix);
  }

  private moveShapes() {
    for (const { mesh, slot, geom } of this.moving) {
      this.place(mesh, slot, geom);
      mesh.instanceMatrix.needsUpdate = true;
    }
    const { xpos, xmat } = this.world.data;
    for (const { mesh, body } of this.parts) {
      pose(xpos, xmat, body, mesh.matrix);
      mesh.matrixWorldNeedsUpdate = true;
    }
  }

  /** Water falls from the nozzle to the soil in about a third of a second. */
  private pour(dt: number) {
    this.wetFor = this.world.water ? this.wetFor + dt : 0;
    this.drops.count = this.world.water ? DROPS : 0;
    if (!this.world.water) return;
    const head = this.headPosition();
    const top = head.z - 0.022;
    for (let i = 0; i < DROPS; i++) {
      const start = i / DROPS;
      const t = (this.wetFor * 2.8 + start) % 1;
      const fallen = this.wetFor * 2.8 + start >= 1 || t > start ? t : 0;
      const angle = i * 2.4;
      const spread = 0.022 * Math.sqrt((i % 17) / 17) * (1 + 0.9 * fallen);
      View.matrix.makeTranslation(
        head.x + Math.cos(angle) * spread,
        head.y + Math.sin(angle) * spread,
        top - (top - this.soilZ) * fallen ** 1.6,
      );
      this.drops.setMatrixAt(i, View.matrix);
    }
    this.drops.instanceMatrix.needsUpdate = true;
  }

  private headPosition(): THREE.Vector3 {
    const x = this.world.data.xpos;
    return new THREE.Vector3(x[this.head * 3], x[this.head * 3 + 1], x[this.head * 3 + 2]);
  }

  private resize() {
    const { clientWidth: w, clientHeight: h } = this.canvas.parentElement!;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }
}

/** Where MuJoCo has body or shape `i`. */
function pose(x: ArrayLike<number>, r: ArrayLike<number>, i: number, into = new THREE.Matrix4()): THREE.Matrix4 {
  const [p, q] = [i * 3, i * 9];
  // prettier-ignore
  return into.set(
    r[q], r[q + 1], r[q + 2], x[p],
    r[q + 3], r[q + 4], r[q + 5], x[p + 1],
    r[q + 6], r[q + 7], r[q + 8], x[p + 2],
    0, 0, 0, 1,
  );
}

/** A MuJoCo mesh as separate triangles, smooth on curves and crisp at edges. */
function corners(model: World["model"], mesh: number, place: THREE.Matrix4) {
  const vertices = new Float32Array(model.mesh_vert.subarray(model.mesh_vertadr[mesh] * 3, (model.mesh_vertadr[mesh] + model.mesh_vertnum[mesh]) * 3));
  const faces = new Int32Array(model.mesh_face.subarray(model.mesh_faceadr[mesh] * 3, (model.mesh_faceadr[mesh] + model.mesh_facenum[mesh]) * 3));
  new THREE.BufferAttribute(vertices, 3).applyMatrix4(place);

  // Each face's normal, as long as its area so big faces count for more.
  const area = new Float32Array(faces.length);
  const length = new Float32Array(faces.length / 3);
  const around: number[][] = Array.from({ length: vertices.length / 3 }, () => []);
  for (let f = 0; f < faces.length; f += 3) {
    const [a, b, c] = [faces[f] * 3, faces[f + 1] * 3, faces[f + 2] * 3];
    const [ux, uy, uz] = [vertices[b] - vertices[a], vertices[b + 1] - vertices[a + 1], vertices[b + 2] - vertices[a + 2]];
    const [vx, vy, vz] = [vertices[c] - vertices[a], vertices[c + 1] - vertices[a + 1], vertices[c + 2] - vertices[a + 2]];
    area[f] = uy * vz - uz * vy;
    area[f + 1] = uz * vx - ux * vz;
    area[f + 2] = ux * vy - uy * vx;
    length[f / 3] = Math.hypot(area[f], area[f + 1], area[f + 2]) || 1e-12;
    for (let k = 0; k < 3; k++) around[faces[f + k]].push(f);
  }

  const position = new Float32Array(faces.length * 3);
  const normal = new Float32Array(faces.length * 3);
  for (let i = 0; i < faces.length; i++) {
    const own = i - (i % 3);
    let [x, y, z] = [0, 0, 0];
    for (const f of around[faces[i]]) {
      const facing = area[f] * area[own] + area[f + 1] * area[own + 1] + area[f + 2] * area[own + 2];
      if (facing < SMOOTH * length[f / 3] * length[own / 3]) continue;
      x += area[f];
      y += area[f + 1];
      z += area[f + 2];
    }
    const size = Math.hypot(x, y, z) || 1;
    normal.set([x / size, y / size, z / size], i * 3);
    position.set(vertices.subarray(faces[i] * 3, faces[i] * 3 + 3), i * 3);
  }
  return { position, normal };
}
