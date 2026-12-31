/** Draws the MuJoCo scene with three.js. Every shape comes from the MuJoCo
 * model; only the light, the ground and the falling water are added here. */
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

import type { World } from "./world.ts";

const WET_SOIL = [0.25, 0.18, 0.14]; // growmate_demo/scene.py
const SOIL_Z = -0.5;
const DROPS = 90;
const UP = new THREE.Vector3(0, 0, 1);

// MuJoCo's cylinders stand along z, three.js's along y.
const SHAPES: Record<number, () => THREE.BufferGeometry> = {
  2: () => new THREE.SphereGeometry(1, 20, 14),
  4: () => new THREE.SphereGeometry(1, 20, 14),
  5: () => new THREE.CylinderGeometry(1, 1, 2, 32).rotateX(Math.PI / 2),
  6: () => new THREE.BoxGeometry(2, 2, 2),
};
const [PLANE, SPHERE, CAPSULE, CYLINDER] = [0, 2, 3, 5];

export type Camera = "bed" | "robot";

export class View {
  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(38, 1, 0.05, 60);
  private readonly controls: OrbitControls;
  private readonly moving: { mesh: THREE.InstancedMesh; slot: number; geom: number }[] = [];
  private readonly soil = new Map<number, { mesh: THREE.InstancedMesh; slot: number; dry: THREE.Color }>();
  private readonly drops: THREE.InstancedMesh;
  private readonly led = new THREE.MeshStandardMaterial({ color: 0xf4f4ea, roughness: 0.4 });
  private readonly lamp = new THREE.PointLight(0xffe9c4, 0, 3.5, 1.2);
  private readonly head: number;
  private readonly sun = new THREE.DirectionalLight(0xfff3df, 2.6);
  private readonly calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  private following = false;
  private flying: { to: THREE.Vector3; look: THREE.Vector3 } | null = null;
  private wetFor = 0;

  /** Throws if the browser has no 3D graphics. */
  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly world: World,
  ) {
    const phone = matchMedia("(max-width: 820px)").matches;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, phone ? 1.75 : 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.toneMapping = THREE.NeutralToneMapping;

    this.head = world.id("body", "utm");
    this.addShapes();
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
    this.resize();
    this.look("bed", true);
    new ResizeObserver(() => this.resize()).observe(canvas.parentElement!);
  }

  look(at: Camera, now = false) {
    this.following = at === "robot";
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

  /** Where the robot's head is on the canvas, in CSS pixels. */
  headOnScreen(): { x: number; y: number; visible: boolean } {
    const p = this.headPosition().setZ(this.headPosition().z + 0.2).project(this.camera);
    const { clientWidth: w, clientHeight: h } = this.canvas;
    return { x: ((p.x + 1) / 2) * w, y: ((1 - p.y) / 2) * h, visible: Math.abs(p.x) < 1 && Math.abs(p.y) < 1 && p.z < 1 };
  }

  render(dt: number) {
    this.moveShapes();
    this.colourSoil();
    this.pour(dt);
    const lit = this.world.light;
    this.led.emissive.set(lit ? 0xffdf9e : 0x000000);
    this.led.emissiveIntensity = lit ? 2.5 : 0;
    this.lamp.intensity = lit ? 5 : 0;
    const head = this.headPosition();
    this.lamp.position.set(head.x + 0.15, head.y, 0.3);

    const ease = 1 - Math.exp(-dt * 5);
    if (this.flying) {
      this.camera.position.lerp(this.flying.to, ease);
      this.controls.target.lerp(this.flying.look, ease);
      if (this.camera.position.distanceTo(this.flying.to) < 0.02) this.flying = null;
    } else if (this.following) {
      const drift = head.setZ(-0.28).sub(this.controls.target).multiplyScalar(ease);
      this.controls.target.add(drift);
      this.camera.position.add(drift);
    }
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }

  // ---- Building the scene ----

  private addShapes() {
    const { model } = this.world;
    const byShape = new Map<number, number[]>();
    const ledGeom = this.world.id("geom", "led");
    for (let g = 0; g < model.ngeom; g++) {
      const type = model.geom_type[g];
      if (type === PLANE) continue;
      const shape = type === CAPSULE ? CYLINDER : type;
      // The lamp strip glows, so it needs a material of its own.
      const key = g === ledGeom ? -1 : shape;
      byShape.set(key, [...(byShape.get(key) ?? []), g]);
    }
    const slots = new Map<number, { mesh: THREE.InstancedMesh; slot: number }>();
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
        slots.set(geom, { mesh, slot });
        this.place(mesh, slot, geom);
        if (model.geom_bodyid[geom] !== 0) this.moving.push({ mesh, slot, geom });
      });
      this.scene.add(mesh);
    }
    for (const index of Array.from({ length: 200 }, (_, i) => i + 1)) {
      let geom: number;
      try {
        geom = this.world.id("geom", `soil_${index}`);
      } catch {
        continue;
      }
      const at = slots.get(geom)!;
      const dry = new THREE.Color();
      at.mesh.getColorAt(at.slot, dry);
      this.soil.set(index, { ...at, dry });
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
    ground.position.set(2.8, 1.4, SOIL_Z - 0.4);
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
  }

  private colourSoil() {
    for (const [index, moisture] of this.world.changedSoil) {
      const patch = this.soil.get(index);
      if (!patch) continue;
      const wet = new THREE.Color().setRGB(WET_SOIL[0], WET_SOIL[1], WET_SOIL[2], THREE.SRGBColorSpace);
      patch.mesh.setColorAt(patch.slot, patch.dry.clone().lerp(wet, Math.min(moisture, 1)));
      patch.mesh.instanceColor!.needsUpdate = true;
    }
    this.world.changedSoil.clear();
  }

  /** Water falls from the nozzle to the soil in about a third of a second. */
  private pour(dt: number) {
    this.wetFor = this.world.water ? this.wetFor + dt : 0;
    this.drops.count = this.world.water ? DROPS : 0;
    if (!this.world.water) return;
    const head = this.headPosition();
    const top = head.z - 0.055;
    for (let i = 0; i < DROPS; i++) {
      const start = i / DROPS;
      const t = (this.wetFor * 2.8 + start) % 1;
      const fallen = this.wetFor * 2.8 + start >= 1 || t > start ? t : 0;
      const angle = i * 2.4;
      const spread = 0.022 * Math.sqrt((i % 17) / 17) * (1 + 0.9 * fallen);
      View.matrix.makeTranslation(
        head.x + Math.cos(angle) * spread,
        head.y + Math.sin(angle) * spread,
        top - (top - SOIL_Z) * fallen ** 1.6,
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
