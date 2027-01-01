/** Draws the MuJoCo scene with three.js. The robot, tools and bed are the
 * MuJoCo model's own shapes. The plants and the soil are drawn from demo/plants;
 * the ground and the falling water are added here, the daylight in sky.ts. */
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

import type { Photo, Plant, State } from "./brain.ts";
import { type GardenFiles, type Planted, Plants, Soil, lookOf } from "./plants.ts";
import { Roam } from "./roam.ts";
import { ripeSign, thirstySign, weedSign } from "./signs.ts";
import { Sky } from "./sky.ts";
import type { World } from "./world.ts";

const STAND_IN_GROUP = 3; // growmate_demo/scene.py
const DROPS = 90;
// Height of the upright above the head, in metres.
const UPRIGHT = 1.0;
const CAMERA_BESIDE = 0.05; // from the middle of the head to the robot's camera, m
const PHOTO = { width: 960, height: 720 };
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
/** Something not planted there yet: a new plant (number 0), or one on the move. */
export interface Draft {
  index: number;
  kind?: string;
  x: number; // mm
  y: number;
  ok: boolean;
}
/** Which plants have a sign over them, and which weeds. */
interface Signs { thirsty: number[]; ripe: number[]; weeds: number[] }
const CLICK_PX = 6; // a pointer that moves further is a drag
const FINGER_PX = 24; // how close to a small plant still counts as on it

export class View {
  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(38, 1, 0.05, 60);
  private readonly controls: OrbitControls;
  readonly roam: Roam;
  private readonly room = new THREE.Box3(); // where free roam can go
  // This garden's own things: `show` replaces them.
  private world!: World;
  private mine = false; // the visitor's own, where plants come and go
  private bed = new THREE.Group();
  private moving: { mesh: THREE.InstancedMesh; slot: number; geom: number }[] = [];
  private plants!: Plants;
  private weeds!: Plants;
  private soil!: Soil;
  private parts: { mesh: THREE.Mesh; body: number }[] = [];
  private head = 0;
  private soilZ = 0;
  private size = { length: 6, width: 3 }; // m
  private marked: number | null = null;
  private planted = new Map<number, Planted>();
  private drafted: Draft | null = null;
  private signs: Signs = { thirsty: [], ripe: [], weeds: [] };
  private readonly thirsty = thirstySign();
  private readonly ripe = ripeSign();
  private readonly weedy = weedSign();
  private readonly ring = new THREE.Mesh(
    new THREE.RingGeometry(0.105, 0.125, 48),
    new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.9 }),
  );
  private readonly target = new THREE.Mesh(this.ring.geometry, new THREE.MeshBasicMaterial({ transparent: true, depthTest: false }));
  private readonly drops: THREE.InstancedMesh;
  private readonly led = new THREE.MeshStandardMaterial({ color: 0xf4f4ea, roughness: 0.4 });
  private readonly lamp = new THREE.PointLight(0xffe9c4, 0, 3.5, 1.2);
  private readonly sky = new Sky(this.scene);
  private readonly calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  private following = false;
  private flying: { to: THREE.Vector3; look: THREE.Vector3 } | null = null;
  private wetFor = 0;

  /** Throws if the browser has no 3D graphics. */
  constructor(
    private readonly canvas: HTMLCanvasElement,
    world: World,
    private readonly files: GardenFiles,
    /** Someone pressed a walking key, so wants to roam. */
    wantsToRoam: () => void,
    /** Someone clicked or tapped the soil at a spot (mm), on this plant or on none. */
    onPick: (index: number | null, spot: { x: number; y: number } | null) => void,
  ) {
    const phone = matchMedia("(max-width: 820px)").matches;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, phone ? 1.75 : 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer.toneMapping = THREE.NeutralToneMapping;

    this.build(world, false);
    this.addSurroundings();
    this.target.renderOrder = 1; // over the soil
    this.scene.add(this.ring, this.target, this.weedy.points, this.thirsty.points, this.ripe.points);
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
    this.roam = new Roam(this.camera, canvas, this.room, wantsToRoam);
    this.watchClicks(onPick);
    this.resize();
    this.look("bed", true);
    new ResizeObserver(() => this.resize()).observe(canvas.parentElement!);
  }

  /** Draw another garden instead. `mine`: the visitor's own; `tend` says what grows there. */
  show(world: World, mine: boolean) {
    this.bed.removeFromParent();
    this.bed.traverse((thing) => {
      if (!(thing instanceof THREE.Mesh)) return;
      thing.geometry.dispose();
      if (thing.material !== this.led) thing.material.dispose();
      if (thing instanceof THREE.InstancedMesh) thing.dispose();
    });
    this.plants.dispose();
    this.weeds.dispose();
    this.soil.dispose();
    this.build(world, mine);
    this.look("bed", true); // at once: a click while it glides would miss
  }

  private build(world: World, mine: boolean) {
    Object.assign(this, { world, mine, bed: new THREE.Group(), moving: [], parts: [], marked: null, drafted: null, planted: new Map() });
    this.target.visible = false;
    this.head = world.id("body", "utm");
    const bed = world.id("geom", "bed_soil");
    const [at, half] = [world.data.geom_xpos, world.model.geom_size];
    this.size = { length: Math.round(half[bed * 3] * 4) / 2, width: Math.round(half[bed * 3 + 1] * 4) / 2 };
    this.soilZ = at[bed * 3 + 2] + half[bed * 3 + 2];
    this.plants = new Plants(this.files, this.soilZ);
    this.weeds = new Plants(this.files, this.soilZ);
    this.soil = new Soil(this.files, { x: at[bed * 3], y: at[bed * 3 + 1], width: half[bed * 3] * 2, depth: half[bed * 3 + 1] * 2, z: this.soilZ });
    if (!mine) {
      const planted = new Map(Object.entries(this.files.looks).map(([index, look]): [number, Planted] => {
        const post = world.id("geom", `plant_${index}`);
        return [Number(index), { x: at[post * 3], y: at[post * 3 + 1], look, growth: 1, droop: 0 }];
      }));
      this.plants.show(planted);
      this.soil.show(planted, []);
    }
    this.addShapes();
    this.addParts();
    this.bed.add(this.soil.mesh, this.plants.group, this.weeds.group);
    this.scene.add(this.bed);
    this.fitSurroundings();
    this.sign({ thirsty: [], ripe: [], weeds: [] });
  }

  /** The daylight and the room to roam follow the size of the bed. */
  private fitSurroundings() {
    const { length, width } = this.size;
    // Anywhere over the bed and a few metres around it, from just above the soil.
    this.room.set(new THREE.Vector3(-5, -8, this.soilZ + 0.06), new THREE.Vector3(length + 6, width + 7, 7));
    this.sky.fit(this.size, this.soilZ);
  }

  private sign(signs: Signs) {
    this.signs = signs;
    const [heights, weeds] = [this.plants.heights(), this.weeds.heights()];
    const over = (index: number) => this.over(index, heights.get(index)!);
    this.thirsty.show(signs.thirsty.map(over));
    this.ripe.show(signs.ripe.map(over));
    this.weedy.show(signs.weeds.map((index) => this.over(index, weeds.get(index)!, this.weeds)));
  }

  private over = (index: number, height: number, among = this.plants) => among.base(index)!.add(new THREE.Vector3(0, 0, height + 0.07));

  /** What's growing in the visitor's own garden right now. */
  tend({ my, moisture }: State) {
    if (!my || !this.mine) return;
    this.planted = new Map(Object.entries(my.plants).map(([index, p]): [number, Planted] =>
      [Number(index), { x: p.x / 1000, y: p.y / 1000, look: lookOf(this.files, Number(index), p.kind), growth: p.growth, droop: p.droop }]));
    this.showPlants();
    this.weeds.show(new Map(Object.entries(my.weeds).map(([index, [x, y]]): [number, Planted] =>
      [Number(index), { x: x / 1000, y: y / 1000, look: lookOf(this.files, Number(index), "Nettle"), growth: 1, droop: 0 }])));
    this.sky.set(my.weather, my.hour);
    this.soil.colour(String(my.settings.soil));
    this.soil.show(this.planted, Object.entries(moisture).map(([index, wet]) => [Number(index), wet]));
    const which = (is: (p: Plant) => boolean) => Object.entries(my.plants).filter(([, p]) => is(p)).map(([index]) => Number(index));
    this.sign({ thirsty: which((p) => p.dry && !p.ready), ripe: which((p) => p.ready), weeds: Object.keys(my.weeds).map(Number) });
  }

  /** Show something where it would go, or stop showing it. */
  draft(draft: Draft | null) {
    if (!draft && !this.drafted) return;
    this.drafted = draft;
    this.showPlants();
  }

  private showPlants() {
    const draft = this.drafted;
    const plants = new Map(this.planted);
    if (draft) {
      const was = plants.get(draft.index);
      if (was || (draft.kind && draft.ok)) {
        const plant = was ?? { look: lookOf(this.files, draft.index, draft.kind!), growth: 0, droop: 0 };
        plants.set(draft.index, { ...plant, x: draft.x / 1000, y: draft.y / 1000 });
      }
      this.target.position.set(draft.x / 1000, draft.y / 1000, this.soilZ + 0.014);
      this.target.material.color.set(draft.ok ? 0x9be8a8 : 0xff5a47);
    }
    this.target.visible = Boolean(draft);
    this.plants.show(plants);
  }

  /** Keep the camera where it is, whatever the pointer does. */
  still(on: boolean) {
    this.roam.still = on;
    this.controls.enabled = !on && !this.roam.on;
  }

  /** The soil at a point on the canvas (CSS pixels), in mm. */
  soilAt(x: number, y: number): { x: number; y: number } | null {
    const at = new THREE.Vector2((x / this.canvas.clientWidth) * 2 - 1, 1 - (y / this.canvas.clientHeight) * 2);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(at, this.camera);
    const hit = ray.ray.intersectPlane(new THREE.Plane(UP, -this.soilZ), new THREE.Vector3());
    return hit && { x: hit.x * 1000, y: hit.y * 1000 };
  }

  /** Where a spot on the soil (mm) is on the canvas, in CSS pixels. */
  soilSpot = (x: number, y: number) => this.onScreen(new THREE.Vector3(x / 1000, y / 1000, this.soilZ));

  /** Where a plant stands, in mm. */
  spotOf(index: number): { x: number; y: number } | null {
    const plant = this.planted.get(index);
    return plant ? { x: plant.x * 1000, y: plant.y * 1000 } : null;
  }

  /** "Ahead" and "right", as seen now, along the sides of the bed. */
  along(ahead: number, right: number): [x: number, y: number] {
    const { x, y } = this.roam.facing();
    const [ax, ay] = Math.abs(x) > Math.abs(y) ? [Math.sign(x), 0] : [0, Math.sign(y)];
    return [ax * ahead + ay * right, ay * ahead - ax * right];
  }

  /** Put a ring around a plant, or none. */
  mark(index: number | null) {
    this.marked = index;
  }

  /** Where a plant is on the canvas, in CSS pixels. */
  spot(index: number): { x: number; y: number } | null {
    const at = this.plants.base(index);
    return at && this.onScreen(at.add(new THREE.Vector3(0, 0, this.plants.heights().get(index)! / 2)));
  }

  /** Where the sign over a plant is, if it has one. */
  signSpot = (index: number) => this.onScreen(this.over(index, this.plants.heights().get(index)!));

  private watchClicks(onPick: (index: number | null, spot: { x: number; y: number } | null) => void) {
    let down: PointerEvent | null = null;
    this.canvas.addEventListener("pointerdown", (event) => (down = event.isPrimary && event.button === 0 ? event : null));
    this.canvas.addEventListener("pointerup", (event) => {
      if (down?.pointerId === event.pointerId && Math.hypot(event.clientX - down.clientX, event.clientY - down.clientY) < CLICK_PX)
        onPick(this.plantAt(event.offsetX, event.offsetY), this.soilAt(event.offsetX, event.offsetY));
      down = null;
    });
  }

  /** The plant at a point on the canvas, in CSS pixels. */
  plantAt(x: number, y: number): number | null {
    let [best, nearest] = [null as number | null, 1];
    const metre = this.canvas.clientHeight / (2 * Math.tan((this.camera.fov * Math.PI) / 360)); // in pixels, at 1 m
    const signed = new Set([...this.signs.thirsty, ...this.signs.ripe]);
    for (const [index, height] of this.plants.heights()) {
      const middle = this.plants.base(index)!.add(new THREE.Vector3(0, 0, height / 2));
      const reach = Math.max((0.55 * height * metre) / middle.distanceTo(this.camera.position), FINGER_PX);
      const at = this.onScreen(middle);
      let off = Math.hypot(at.x - x, at.y - y) / reach;
      if (signed.has(index)) {
        const sign = this.onScreen(this.over(index, height));
        off = Math.min(off, Math.hypot(sign.x - x, sign.y - y) / (FINGER_PX * 0.75));
      }
      if (at.visible && off < nearest) [best, nearest] = [index, off];
    }
    return best;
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
    const { length, width } = this.size;
    const middle = new THREE.Vector3(2.75 - (6 - length) / 2, 1.3 - (3 - width) / 2, -0.55);
    const from = narrow ? new THREE.Vector3(6.15, -6.4, 5.95) : new THREE.Vector3(3.35, -5.5, 4.05);
    const away = Math.max(length / 6, width / 3, 0.5) * 0.9 + 0.1; // the robot is as tall over a small bed
    this.flying = this.following
      ? { look: head.clone().setZ(-0.28), to: head.clone().add(new THREE.Vector3(1.25, -1.35, 0.75)) }
      : { look: middle, to: middle.clone().addScaledVector(from, away) };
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
    return { drawn: { ...this.plants.drawn(), ...this.weeds.drawn() }, sky: this.sky.now(), soil: this.soil.coloured(), wetness: this.soil.drawn(), heights: Object.fromEntries(this.plants.heights()), signs: this.signs };
  }

  /** How many shapes and pictures the graphics card holds. */
  memory() {
    const { geometries, textures } = this.renderer.info.memory;
    return { shapes: geometries, textures };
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
    if (this.mine) this.world.changedSoil.clear(); // `tend` has it
    else this.soil.update(this.world.changedSoil);
    const marked = this.marked === null ? null : this.plants.base(this.marked);
    this.ring.visible = marked !== null;
    if (marked) this.ring.position.copy(marked).setZ(this.soilZ + 0.012);
    this.pour(dt);
    this.sky.update(dt);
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

  /** A picture as the robot's camera would take it, or one of the whole bed from above. */
  photo({ of, x, y, z }: Photo): { src: string; width: number; height: number } {
    const { length, width: across } = this.size;
    const bed = of === "bed";
    const width = PHOTO.width;
    const height = bed ? Math.round(width / Math.min(Math.max(length / across, 1.2), 2.2)) : PHOTO.height;
    const lens = new THREE.PerspectiveCamera(bed ? 30 : 62, width / height, 0.03, 60);
    if (bed) {
      const fits = Math.max(across, (length * height) / width) * 0.56;
      lens.position.set(this.world.data.geom_xpos[this.world.id("geom", "bed_soil") * 3], across / 2 - 0.13, this.soilZ + fits / Math.tan((15 * Math.PI) / 180));
    } else lens.position.set(x / 1000, y / 1000 - CAMERA_BESIDE, z / 1000);
    // Three.js cameras look along -z, so this one already faces down, with the bed's length across.
    const signs = [this.ring, this.target, this.thirsty.points, this.ripe.points, this.weedy.points];
    const robot = bed ? [...this.parts.map(({ mesh }) => mesh), this.drops] : [];
    const shown = [...signs, ...robot].filter((thing) => thing.visible);
    for (const thing of shown) thing.visible = false;
    if (bed)
      for (const { mesh, slot } of this.moving) {
        mesh.setMatrixAt(slot, View.matrix.makeScale(0, 0, 0));
        mesh.instanceMatrix.needsUpdate = true;
      }
    const [was, ratio] = [this.renderer.getSize(new THREE.Vector2()), this.renderer.getPixelRatio()];
    this.renderer.setPixelRatio(1);
    this.renderer.setSize(width, height, false);
    this.renderer.render(this.scene, lens);
    const src = this.canvas.toDataURL("image/jpeg", 0.86); // before the browser clears it
    for (const thing of shown) thing.visible = true;
    this.renderer.setPixelRatio(ratio);
    this.renderer.setSize(was.x, was.y, false);
    this.render(0);
    return { src, width, height };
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
      this.bed.add(mesh);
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
      this.bed.add(mesh);
    }
  }

  private addSurroundings() {
    const dark = matchMedia("(prefers-color-scheme: dark)").matches;
    const ground = new THREE.Mesh(
      new THREE.CircleGeometry(26, 48),
      new THREE.MeshStandardMaterial({ color: dark ? 0x2d3f35 : 0xaebfae, roughness: 1 }),
    );
    ground.position.set(2.8, 1.4, this.soilZ - 0.4);
    ground.receiveShadow = true;
    this.scene.add(ground, this.lamp);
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
