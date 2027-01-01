/** Free roam: the camera looks around from where it is, and goes anywhere over
 * the garden. Drag to look; walk with the keys, the on-screen arrows, the
 * wheel, a right-drag, or two fingers. */
import * as THREE from "three";

const KEYS: Record<string, Way> = {
  KeyW: "forward", ArrowUp: "forward",
  KeyS: "back", ArrowDown: "back",
  KeyA: "left", ArrowLeft: "left",
  KeyD: "right", ArrowRight: "right",
  KeyE: "up", KeyQ: "down",
};
export type Way = "forward" | "back" | "left" | "right" | "up" | "down";
const WAYS: Record<Way, [ahead: number, right: number, up: number]> = {
  forward: [1, 0, 0], back: [-1, 0, 0], left: [0, -1, 0], right: [0, 1, 0], up: [0, 0, 1], down: [0, 0, -1],
};
const STEEPEST = Math.PI / 2 - 0.02;
const STEP_S = 0.25; // one press of an on-screen arrow from the keyboard

export class Roam {
  on = false;
  still = false; // a drag on the garden means something else just now
  private yaw = 0;
  private pitch = 0;
  private readonly going = new Map<string, Way>(); // what's held down, and where it goes
  private readonly pace = new THREE.Vector3();
  private readonly glide = new THREE.Vector3(); // still to travel, from the wheel
  private readonly fingers = new Map<number, { x: number; y: number }>();

  constructor(
    private readonly camera: THREE.PerspectiveCamera,
    private readonly canvas: HTMLCanvasElement,
    private readonly room: THREE.Box3,
    /** Someone pressed a walking key in another view. */
    private readonly wanted: () => void,
  ) {
    canvas.tabIndex = 0;
    canvas.addEventListener("pointerdown", this.press);
    canvas.addEventListener("pointermove", this.drag);
    for (const over of ["pointerup", "pointercancel"] as const)
      canvas.addEventListener(over, (event) => this.fingers.delete(event.pointerId));
    canvas.addEventListener("wheel", this.wheel, { passive: false });
    addEventListener("keydown", this.key);
    addEventListener("keyup", (event) => this.going.delete(event.code));
    addEventListener("blur", () => this.going.clear());
  }

  start() {
    const { x, y, z } = this.facing();
    this.yaw = Math.atan2(y, x);
    this.pitch = Math.asin(z);
    this.on = true;
  }

  stop() {
    this.on = false;
    this.going.clear();
    this.fingers.clear();
    this.pace.set(0, 0, 0);
    this.glide.set(0, 0, 0);
  }

  /** `who` is holding something down that goes `way`. */
  hold = (who: string, way: Way) => void this.going.set(who, way);
  letGo = (who: string) => void this.going.delete(who);
  step(way: Way) {
    const who = `step-${way}`;
    this.hold(who, way);
    setTimeout(() => this.letGo(who), STEP_S * 1000);
  }

  update(dt: number) {
    const want = new THREE.Vector3();
    for (const way of this.going.values()) want.add(new THREE.Vector3(...WAYS[way]));
    want.normalize().multiplyScalar(this.speed());
    this.pace.lerp(want, 1 - Math.exp(-dt * 12));
    const [cos, sin] = [Math.cos(this.yaw), Math.sin(this.yaw)];
    const { x: ahead, y: right, z: up } = this.pace;
    this.camera.position.add(new THREE.Vector3(cos * ahead + sin * right, sin * ahead - cos * right, up).multiplyScalar(dt));
    const part = this.glide.clone().multiplyScalar(1 - Math.exp(-dt * 10));
    this.camera.position.add(part);
    this.glide.sub(part);
    this.room.clampPoint(this.camera.position, this.camera.position);

    const flat = Math.cos(this.pitch);
    this.camera.lookAt(this.camera.position.clone().add(new THREE.Vector3(cos * flat, sin * flat, Math.sin(this.pitch))));
  }

  facing = () => this.camera.getWorldDirection(new THREE.Vector3());

  /** Metres a second: slow among the leaves, brisk from high up. */
  private speed = () => 0.5 + 0.8 * (this.camera.position.z - this.room.min.z);

  private press = (event: PointerEvent) => {
    this.canvas.focus({ preventScroll: true }); // so the keys walk, not type
    if (!this.on || this.still) return;
    this.canvas.setPointerCapture(event.pointerId);
    this.fingers.set(event.pointerId, { x: event.clientX, y: event.clientY });
  };

  private drag = (event: PointerEvent) => {
    const from = this.fingers.get(event.pointerId);
    if (!this.on || !from) return;
    const [dx, dy] = [event.clientX - from.x, event.clientY - from.y];
    const [other] = [...this.fingers].filter(([id]) => id !== event.pointerId).map(([, at]) => at);
    const apart = other && Math.hypot(from.x - other.x, from.y - other.y);
    from.x = event.clientX;
    from.y = event.clientY;
    if (other) {
      // Each finger does half of the sliding, and spreading them goes closer.
      this.slide(dx / 2, dy / 2);
      this.camera.position.addScaledVector(this.facing(), (Math.hypot(from.x - other.x, from.y - other.y) - apart) * this.perPixel() * 2);
    } else if (event.buttons & 2) this.slide(dx, dy);
    else {
      const turn = (this.camera.fov * Math.PI) / 180 / this.canvas.clientHeight; // the view stays under the hand
      this.yaw += dx * turn;
      this.pitch = THREE.MathUtils.clamp(this.pitch + dy * turn, -STEEPEST, STEEPEST);
    }
  };

  private slide(dx: number, dy: number) {
    const size = this.perPixel();
    const across = new THREE.Vector3().setFromMatrixColumn(this.camera.matrix, 0);
    const upward = new THREE.Vector3().setFromMatrixColumn(this.camera.matrix, 1);
    this.camera.position.addScaledVector(across, -dx * size).addScaledVector(upward, dy * size);
  }

  /** How many metres of garden a pixel covers, straight ahead. */
  private perPixel(): number {
    const down = -this.facing().z;
    const height = this.camera.position.z - this.room.min.z;
    const away = Math.min(down > 0.05 ? height / down : Infinity, 8);
    return (2 * away * Math.tan((this.camera.fov * Math.PI) / 360)) / this.canvas.clientHeight;
  }

  private wheel = (event: WheelEvent) => {
    if (!this.on) return;
    event.preventDefault();
    const box = this.canvas.getBoundingClientRect();
    const towards = new THREE.Vector3(
      ((event.clientX - box.left) / box.width) * 2 - 1, 1 - ((event.clientY - box.top) / box.height) * 2, 0.5,
    ).unproject(this.camera).sub(this.camera.position).normalize();
    const lines = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 33 : 1;
    const turned = THREE.MathUtils.clamp(event.deltaY * lines, -200, 200) / 100;
    this.glide.addScaledVector(towards, -turned * this.speed() * 0.12);
  };

  private key = (event: KeyboardEvent) => {
    const way = KEYS[event.code];
    if (!way || event.ctrlKey || event.metaKey || event.altKey) return;
    // Only when the garden, or nothing, has the keyboard: not while typing or scrolling the steps.
    const where = document.activeElement;
    if (where && where !== document.body && !this.canvas.parentElement!.contains(where)) return;
    event.preventDefault();
    if (!this.on) this.wanted();
    if (this.on) this.hold(event.code, way);
  };
}
