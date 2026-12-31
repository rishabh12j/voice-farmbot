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
  stopped: boolean;
  running: boolean;
  task: { label: string; step: number; total: number; now: string } | null;
  steps: Step[];
  result: { id: number; status: string; say: string; failed_step: string | null } | null;
}
export interface Answer {
  kind: "started" | "confirm" | "say" | "busy" | "stopped" | "stopped_latched" | "reset" | "needs_ai";
  say?: string;
  understood?: { action: string; target: string | null }[];
}

export class Brain {
  private constructor(private readonly page: any) {}

  static async load(world: World, gen: string): Promise<Brain> {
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
    return new Brain(py.pyimport("growmate_demo.page").Page(world));
  }

  private call(method: string, ...args: unknown[]): any {
    return JSON.parse(this.page.call(method, ...args));
  }

  hear = (text: string): Answer => this.call("hear", text);
  run = (text: string, reply: string, confirmed = false): Answer => this.call("run", text, reply, confirmed);
  state = (): State => this.call("state");
  stop = () => void this.call("stop");
  reset = () => void this.call("reset");
  setPace = (pace: string) => void this.call("set_pace", pace);
  advance = (seconds: number) => void this.page.advance(seconds);
}
