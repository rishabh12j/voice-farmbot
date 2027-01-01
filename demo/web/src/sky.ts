/** The daylight over the garden, and the rain. In the visitor's own garden both
 * follow the day; over Maynooth it is always the same fine afternoon. */
import * as THREE from "three";

import type { Weather } from "./brain.ts";

const AFTERNOON = new THREE.Vector3(2.4, -4.6, 6.5); // where the sun stands, from the middle of the bed
const LOW_SUN = new THREE.Color(0xffb877);
// "haze" is mixed into the sky's own colour. Light and dark pages have different skies.
const LIGHT: Record<Weather, { sun: number; strength: number; fill: number; haze: [light: number, dark: number, share: number] }> = {
  mild: { sun: 0xfff3df, strength: 1, fill: 1, haze: [0, 0, 0] },
  hot: { sun: 0xffe0a8, strength: 1.2, fill: 1, haze: [0xf7e2b6, 0x40321c, 0.55] },
  rainy: { sun: 0xdfe8ee, strength: 0.4, fill: 0.85, haze: [0x93a1a9, 0x1c2529, 0.8] },
};
const [STREAKS, LONG, TALL, SPEED] = [650, 0.12, 3.4, 5.5]; // how many; m; m; m/s

export class Sky {
  private readonly dark = matchMedia("(prefers-color-scheme: dark)").matches;
  private readonly calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  private readonly clear = new THREE.Color(this.dark ? 0x1b2a24 : 0xdfe9e2);
  private readonly colour = this.clear.clone();
  private readonly fog = new THREE.Fog(this.colour, 11, 24);
  private readonly sun = new THREE.DirectionalLight(LIGHT.mild.sun);
  private readonly fill = new THREE.HemisphereLight(0xeaf4ff, 0x8a7a62);
  private readonly rain: THREE.LineSegments<THREE.BufferGeometry, THREE.LineBasicMaterial>;
  private readonly starts = new Float32Array(STREAKS); // how far each streak has fallen when the rain begins, m
  private readonly bed = new THREE.Box3();
  private weather: Weather = "mild";
  private hour: number | null = null;
  private fallen = 0;
  private sudden = true; // a new garden: no fading from the last one's weather

  constructor(scene: THREE.Scene) {
    scene.background = this.colour;
    scene.fog = this.fog;
    const size = matchMedia("(max-width: 820px)").matches ? 1024 : 2048;
    this.sun.castShadow = true;
    this.sun.shadow.mapSize.set(size * 2, size);
    this.sun.shadow.bias = -0.0004;
    this.sun.shadow.normalBias = 0.012;
    const drops = new THREE.BufferGeometry().setAttribute("position", new THREE.BufferAttribute(new Float32Array(STREAKS * 6), 3));
    this.rain = new THREE.LineSegments(drops, new THREE.LineBasicMaterial({ color: this.dark ? 0x9db2c0 : 0xf4f9fc, transparent: true, opacity: 0, depthWrite: false }));
    this.rain.frustumCulled = false;
    scene.add(this.fill, this.sun, this.sun.target, this.rain);
  }

  /** Light a bed of this size (m), with its soil at this height. */
  fit({ length, width }: { length: number; width: number }, soilZ: number) {
    this.bed.set(new THREE.Vector3(-0.35, -0.35, soilZ - 0.4), new THREE.Vector3(length + 0.35, width + 0.35, 1.15));
    this.sun.target.position.set(2.8 - (6 - length) / 2, 1.4 - (3 - width) / 2, -0.5);
    const at = this.rain.geometry.attributes.position;
    for (let i = 0; i < STREAKS; i++) {
      const [x, y] = [-1.5 + Math.random() * (length + 3), -1.5 + Math.random() * (width + 3)];
      this.starts[i] = Math.random() * TALL;
      at.setXY(i * 2, x, y);
      at.setXY(i * 2 + 1, x + 0.008, y);
    }
    this.set("mild", null);
    this.sudden = true;
  }

  /** `hour`: of the day, 6 to 22. None for the one fine afternoon. */
  set(weather: Weather, hour: number | null) {
    [this.weather, this.hour] = [weather, this.calm ? null : hour];
  }

  update(dt: number) {
    const ease = this.sudden || this.calm ? 1 : 1 - Math.exp(-dt * 2.5);
    this.sudden = false;
    const light = LIGHT[this.weather];
    const across = this.hour === null ? 0 : ((this.hour - 6) / 16) * 2 - 1; // -1 at dawn, 1 at dusk
    const low = Math.abs(across) ** 3;
    const from = this.hour === null ? AFTERNOON
      : new THREE.Vector3(5.2 * across, -4.4, 3.9 + 3.1 * Math.cos((across * Math.PI) / 2));
    this.sun.position.lerp(from.clone().add(this.sun.target.position), ease);
    this.sun.color.lerp(new THREE.Color(light.sun).lerp(LOW_SUN, low * 0.5), ease);
    const near = (now: number, goal: number) => now + (goal - now) * ease;
    this.sun.intensity = near(this.sun.intensity, (this.dark ? 1.7 : 2.6) * light.strength * (1 - 0.3 * low));
    this.fill.intensity = near(this.fill.intensity, (this.dark ? 1.1 : 1.7) * light.fill);
    const [onLight, onDark, share] = light.haze;
    this.colour.lerp(this.clear.clone().lerp(new THREE.Color(this.dark ? onDark : onLight), share), ease);
    this.fog.color.copy(this.colour);
    this.fitShadows();

    const { material } = this.rain;
    material.opacity = near(material.opacity, this.weather === "rainy" ? 0.55 : 0);
    this.rain.visible = material.opacity > 0.01;
    if (this.rain.visible) this.fall(this.calm ? 0 : dt);
  }

  private fall(dt: number) {
    this.fallen = (this.fallen + dt * SPEED) % TALL;
    const at = this.rain.geometry.attributes.position;
    for (let i = 0; i < STREAKS; i++) {
      const z = this.bed.min.z + TALL - ((this.starts[i] + this.fallen) % TALL);
      at.setZ(i * 2, z);
      at.setZ(i * 2 + 1, z + LONG);
    }
    at.needsUpdate = true;
  }

  /** Spend the shadow picture on the bed and the robot, wherever the sun is. */
  private fitShadows() {
    const { camera } = this.sun.shadow;
    const toSun = new THREE.Matrix4().lookAt(this.sun.position, this.sun.target.position, camera.up).setPosition(this.sun.position).invert();
    const seen = this.bed.clone().applyMatrix4(toSun);
    Object.assign(camera, { left: seen.min.x, right: seen.max.x, bottom: seen.min.y, top: seen.max.y, near: Math.max(-seen.max.z - 1, 0.1), far: 6 - seen.min.z });
    camera.updateProjectionMatrix();
  }

  /** What the sky is doing: for the tests. */
  now() {
    return { rain: this.rain.visible, streak: this.rain.geometry.attributes.position.getZ(0), sun: this.sun.position.toArray() };
  }
}
