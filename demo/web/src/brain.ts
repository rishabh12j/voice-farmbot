/** GrowMate's Python, running in this page. */
import type { World } from "./world.ts";

export interface Step {
  name: string;
  status: "waiting" | "running" | "success" | "failure" | "skipped";
  note: string;
}
export interface State {
  position: { x: number; y: number; z: number };
  tool: string | null;
  pump: boolean;
  light: boolean;
  moisture: Record<string, number>;
  /** The last one taken: from where (mm), and of what, in words. */
  photo: Photo | null;
  stopped: boolean;
  running: boolean;
  task: { label: string; step: number; total: number; now: string } | null;
  steps: Step[];
  result: { id: number; status: string; say: string; failed_step: string | null } | null;
  /** Only in the visitor's own garden. */
  my?: MyGarden;
}
export interface Photo {
  id: number;
  of: "plant" | "soil" | "bed";
  what: string;
  x: number;
  y: number;
  z: number;
}
export interface Plant {
  kind: string; // as in the map
  label: string; // as people say it
  x: number; // mm
  y: number;
  growth: number; // 0 to 1; below 0 it's a seed that isn't up yet
  ready: boolean;
  dry: boolean;
  droop: number; // 0 to 1
}
export type Weather = "mild" | "hot" | "rainy";
export interface MyGarden {
  day: number;
  hour: number;
  paused: boolean;
  weather: Weather;
  tomorrow: Weather;
  reach: [x: number, y: number]; // how far the robot goes, mm
  settings: { routine: string } & Record<string, string | number>;
  plants: Record<string, Plant>;
  weeds: Record<string, [number, number]>;
  tally: { harvest: Record<string, number>; waterings: number; weeds: number };
  note: { id: number; text: string } | null;
  can_undo: boolean;
}
/** Whether a change to the garden was made, and if not, why not. */
export type Done = { ok: true; index?: number } | { ok: false; why: string };
export interface Answer {
  /** "offer": only My garden can do it; shall we go there? */
  kind: "started" | "confirm" | "offer" | "say" | "busy" | "stopped" | "stopped_latched" | "reset" | "needs_ai";
  say?: string;
  understood?: { action: string; target: string | null }[];
}

export type Resized = { ok: true; garden: string; lost: Record<string, number> } | { ok: false; why: string };

/** Python itself, and what it can do without a robot. */
export class Python {
  private constructor(
    private readonly py: any,
    private readonly page: any,
  ) {}

  static async load(gen: string): Promise<Python> {
    const home = new URL(`${gen}pyodide/`, location.href).href;
    const code = fetch(`${gen}brain.zip`).then((r) => {
      if (!r.ok) throw new Error(`brain: ${r.status}`);
      return r.arrayBuffer();
    });
    const { loadPyodide } = await import(/* @vite-ignore */ `${home}pyodide.mjs`);
    const py = await loadPyodide({ indexURL: home, packageBaseUrl: home });
    await py.loadPackage(["pydantic", "pyyaml", "fastapi", "pyparsing", "pydot", "py-trees"], {
      messageCallback: () => {},
    });
    py.unpackArchive(await code, "zip", { extractDir: "/app" });
    py.runPython('import sys; sys.path.insert(0, "/app")');
    return new Python(py, py.pyimport("growmate_demo.page"));
  }

  /** Put the robot to work in `world`: the Maynooth greenhouse, or a saved garden. */
  open = (world: World, garden?: string): Brain =>
    new Brain(garden === undefined ? this.page.Page(world) : this.page.Page(world, garden));

  /** A garden to start from, as a saved one. */
  readyMade = (name: string): string => this.page.ready_made(name);
  /** Whether this is a garden that can be opened. */
  check = (garden: string): Done => JSON.parse(this.page.check(garden));
  /** MuJoCo's XML for a saved garden. `parts` is FarmBot's 3D parts. */
  sceneFor = (garden: string, parts: string): string => this.page.scene_for(garden, parts);
  /** How much memory Python has taken, in bytes. */
  memory = (): number => this.py._module.HEAPU8.length;
}

/** The robot's brain at work in one garden. */
export class Brain {
  constructor(private readonly page: any) {}

  private call(method: string, ...args: unknown[]): any {
    return JSON.parse(this.page.call(method, ...args));
  }

  hear = (text: string): Answer => this.call("hear", text);
  /** The gardening question in what was said, for the helper to answer, or null. */
  question = (text: string, reply: string): string | null => this.call("question", text, reply);
  /** `answer`: the helper's, to that question. It is only ever said. */
  run = (text: string, reply: string, confirmed = false, answer = ""): Answer => this.call("run", text, reply, confirmed, answer);
  state = (): State => this.call("state");
  stop = () => void this.call("stop");
  reset = () => void this.call("reset");
  setPace = (pace: string) => void this.call("set_pace", pace);
  advance = (seconds: number) => void this.page.advance(seconds);
  close = () => void this.page.destroy();

  // My garden only.
  edit = (op: string, args: object): Done => JSON.parse(this.page.edit(op, JSON.stringify(args)));
  pause = (on: boolean) => void this.call("pause", on);
  nextMorning = (): Done => this.call("next_morning");
  save = (): string => this.call("save");
  /** The layout and settings only. */
  share = (): string => this.call("share");
  /** This garden in a bed of another size (m), to open, and how many of each plant won't fit. */
  resized = (length: number, width: number): Resized => this.call("resized", length, width);
  /** Why nothing can be planted there (mm), or null. */
  spotProblem = (x: number, y: number, moving: number | null): string | null =>
    moving === null ? this.call("spot_problem", x, y) : this.call("spot_problem", x, y, moving);
}
