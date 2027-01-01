/** Changing the garden in the 3D view: click the soil to plant, drag a plant to
 * move it, or do either with the keyboard. Python has the last word on every
 * spot. */
import type { Done } from "./brain.ts";
import type { View } from "./view.ts";

export interface Kind {
  kind: string; // as in the map
  name: string; // "a marigold"
}
interface Spot {
  x: number; // mm
  y: number;
}
export interface Hooks {
  /** Why nothing can go there, or null. `moving`: the plant that would. */
  problem(spot: Spot, moving: number | null): string | null;
  add(kind: string, spot: Spot): Done;
  move(index: number, spot: Spot): Done;
  /** Open a plant's card, or close it. */
  select(index: number | null): void;
  /** What a plant is called. */
  nameOf(index: number): string;
  hint(text: string, bad?: boolean): void;
  /** The chosen kind has changed. */
  chose(kind: string | null): void;
  /** How far the robot reaches, mm. */
  reach(): [x: number, y: number];
  robotWorks(): boolean;
  done(): void;
}

const TOUCH = matchMedia("(pointer: coarse)").matches;
const CLICK = TOUCH ? "Tap" : "Click";
const DRAG_PX = 6;
const STEP_MM = 50; // one press of an arrow key
const SNAP_MM = 10;
const ARROWS: Record<string, [ahead: number, right: number]> = {
  ArrowUp: [1, 0], ArrowDown: [-1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1],
};

export class Builder {
  on = false;
  private kind: Kind | null = null;
  private moving: number | null = null; // the plant whose new spot is being chosen
  private marker: Spot | null = null;
  private grab: { index: number; id: number; x: number; y: number; dx: number; dy: number; dragged: boolean } | null = null;

  constructor(
    private readonly view: View,
    private readonly canvas: HTMLCanvasElement,
    private readonly hooks: Hooks,
  ) {
    // Before the camera's own listeners, so a plant can be dragged without turning the view.
    canvas.addEventListener("pointerdown", this.press, { capture: true });
    canvas.addEventListener("pointermove", this.hover);
    canvas.addEventListener("pointerup", this.release, { capture: true });
    canvas.addEventListener("pointercancel", () => this.letGo());
    canvas.addEventListener("pointerleave", () => !this.grab && this.view.draft(null));
    addEventListener("keydown", this.key, { capture: true });
  }

  start() {
    this.on = true;
    this.clear();
  }

  stop() {
    this.letGo();
    this.clear();
    this.on = false;
  }

  /** Choose what to plant; the same again, or null, chooses nothing. */
  choose(kind: Kind | null) {
    const again = kind?.kind === this.kind?.kind;
    this.clear();
    if (!kind || again) return;
    this.kind = kind;
    this.hooks.chose(kind.kind);
    this.hooks.select(null);
    this.explain();
    this.canvas.focus({ preventScroll: true }); // for the arrow keys
  }

  startMove(index: number) {
    this.clear();
    this.moving = index;
    this.hooks.select(null);
    this.explain();
    this.canvas.focus({ preventScroll: true });
  }

  /** Someone clicked or tapped at `spot`, on plant `index` if that isn't null. */
  click(spot: Spot | null, index: number | null) {
    if (this.kind || this.moving !== null) return this.put(spot);
    this.hooks.select(index);
    this.explain();
  }

  private clear() {
    this.kind = null;
    this.moving = null;
    this.marker = null;
    this.view.draft(null);
    this.hooks.chose(null);
    this.explain();
  }

  private explain() {
    this.hooks.hint(
      this.kind ? `${CLICK} the soil to plant ${this.kind.name}.${TOUCH ? "" : " Or use the arrow keys and Enter."}`
      : this.moving !== null ? `${CLICK} where the ${this.hooks.nameOf(this.moving)} should go.`
      : `Choose a plant to add. Or ${CLICK.toLowerCase()} one in the bed to move or remove it.`,
    );
  }

  private put(spot: Spot | null) {
    if (!spot) return;
    const at = snap(spot);
    const done = this.moving !== null ? this.hooks.move(this.moving, at) : this.hooks.add(this.kind!.kind, at);
    this.view.draft(null);
    if (!done.ok) return this.hooks.hint(done.why, true);
    if (this.moving === null) return this.hooks.hint(`Planted. ${CLICK} again for another.`);
    this.clear();
    this.hooks.hint("Moved.");
  }

  /** Show what would go where, and whether it can. */
  private mark(spot: Spot, index: number | null): string | null {
    const at = snap(spot);
    const problem = this.hooks.problem(at, index);
    this.view.draft({ ...at, index: index ?? 0, kind: this.kind?.kind, ok: !problem });
    return problem;
  }

  // ---- Pointer ----

  private press = (event: PointerEvent) => {
    if (!this.on) return;
    if (this.grab) return this.letGo(); // a second finger: they want to move the view
    const index = event.button === 0 ? this.view.plantAt(event.offsetX, event.offsetY) : null;
    const [soil, base] = [this.view.soilAt(event.offsetX, event.offsetY), index === null ? null : this.view.spotOf(index)];
    if (index === null || !soil || !base) return;
    this.grab = { index, id: event.pointerId, x: event.clientX, y: event.clientY, dx: base.x - soil.x, dy: base.y - soil.y, dragged: false };
    this.canvas.setPointerCapture(event.pointerId);
    this.view.still(true);
  };

  private hover = (event: PointerEvent) => {
    if (!this.on) return;
    const soil = this.view.soilAt(event.offsetX, event.offsetY);
    const { grab } = this;
    if (grab) {
      if (event.pointerId !== grab.id || !soil) return;
      grab.dragged ||= Math.hypot(event.clientX - grab.x, event.clientY - grab.y) > DRAG_PX;
      if (!grab.dragged) return;
      const problem = this.mark({ x: soil.x + grab.dx, y: soil.y + grab.dy }, grab.index);
      this.hooks.hint(problem ?? "Let go to put it here.", Boolean(problem));
    } else if (soil && !event.buttons && event.pointerType !== "touch" && (this.kind || this.moving !== null)) {
      const problem = this.mark(soil, this.moving);
      if (problem) this.hooks.hint(problem, true);
      else this.explain();
    }
  };

  private release = (event: PointerEvent) => {
    const { grab } = this;
    if (!grab || event.pointerId !== grab.id) return;
    this.letGo();
    const soil = this.view.soilAt(event.offsetX, event.offsetY);
    if (!grab.dragged || !soil) return; // a click, which comes separately
    const done = this.hooks.move(grab.index, snap({ x: soil.x + grab.dx, y: soil.y + grab.dy }));
    this.hooks.hint(done.ok ? "Moved." : done.why, !done.ok);
  };

  private letGo() {
    if (!this.grab) return;
    this.grab = null;
    this.view.still(false);
    this.view.draft(null);
  }

  // ---- Keyboard ----

  private key = (event: KeyboardEvent) => {
    if (!this.on || event.ctrlKey || event.metaKey || event.altKey) return;
    const choosing = this.kind || this.moving !== null;
    if (event.key === "Escape") {
      if (this.hooks.robotWorks()) return; // then it means stop
      event.stopPropagation();
      if (choosing) this.clear();
      else this.hooks.done();
      return;
    }
    if (!choosing || document.activeElement !== this.canvas) return;
    const arrow = ARROWS[event.key];
    if (!arrow && event.key !== "Enter") return;
    event.preventDefault();
    event.stopPropagation(); // or it would walk
    const [x, y] = this.hooks.reach();
    this.marker ??= snap({ x: (x + 100) / 2, y: y / 2 });
    if (arrow) {
      const [dx, dy] = this.view.along(...arrow);
      this.marker = {
        x: Math.min(Math.max(this.marker.x + dx * STEP_MM, 200), Math.floor(x - 100)),
        y: Math.min(Math.max(this.marker.y + dy * STEP_MM, 50), Math.floor(y - 50)),
      };
    } else if (!event.repeat) return this.put(this.marker);
    const problem = this.mark(this.marker, this.moving);
    const where = `${(this.marker.x / 1000).toFixed(2)} m along, ${(this.marker.y / 1000).toFixed(2)} m across.`;
    this.hooks.hint(`${where} ${problem ?? "Press Enter to put it here."}`, Boolean(problem));
  };
}

const snap = ({ x, y }: Spot): Spot => ({ x: Math.round(x / SNAP_MM) * SNAP_MM, y: Math.round(y / SNAP_MM) * SNAP_MM });
