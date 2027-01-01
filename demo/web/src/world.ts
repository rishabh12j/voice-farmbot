/** The robot's body: MuJoCo running in this page. The methods with
 * underscores are called from Python (growmate_demo/robot.py); units are mm
 * there and metres in the scene. */
import loadMujoco, { type MainModule, type MjData, type MjModel } from "@mujoco/mujoco";
import wasmUrl from "@mujoco/mujoco/mujoco.wasm?url";

let engine: Promise<MainModule> | undefined; // shared by every garden

export class World {
  water = false;
  light = false;
  /** Soil patches whose colour has changed since the view last looked. */
  readonly changedSoil = new Map<number, number>();
  private readonly timestep: number;

  private constructor(
    private readonly mj: MainModule,
    readonly model: MjModel,
    readonly data: MjData,
  ) {
    this.timestep = model.opt.timestep;
    mj.mj_forward(model, data);
  }

  /** `scene` is MuJoCo's XML. */
  static async load(scene: string | Promise<string>): Promise<World> {
    const [mj, xml] = await Promise.all([(engine ??= loadMujoco({ locateFile: () => wasmUrl })), scene]);
    const model = mj.MjModel.from_xml_string(xml);
    if (!model) throw new Error("MuJoCo could not read the scene");
    return new World(mj, model, new mj.MjData(model));
  }

  /** MuJoCo's memory isn't the browser's, so it has to be given back. */
  free() {
    this.data.delete();
    this.model.delete();
  }

  /** How much memory MuJoCo has taken, in bytes. */
  memory = (): number => this.data.qpos.buffer.byteLength; // a view of all of it

  id(kind: "body" | "geom" | "equality", name: string): number {
    const type = { body: 1, geom: 5, equality: 17 }[kind]; // mjtObj
    const id = this.mj.mj_name2id(this.model, type, name);
    if (id < 0) throw new Error(`no ${kind} named ${name}`);
    return id;
  }

  // ---- Called from Python ----

  set_target(x: number, y: number, z: number) {
    const ctrl = this.data.ctrl;
    ctrl[0] = x / 1000;
    ctrl[1] = y / 1000;
    ctrl[2] = z / 1000;
  }

  position(): [number, number, number] {
    const q = this.data.qpos;
    return [q[0] * 1000, q[1] * 1000, q[2] * 1000];
  }

  speed(): number {
    const v = this.data.qvel;
    return Math.max(Math.abs(v[0]), Math.abs(v[1]), Math.abs(v[2])) * 1000;
  }

  attach(tool: string) {
    this.weld(tool, true);
  }

  release(tool: string) {
    this.weld(tool, false);
  }

  private weld(tool: string, onHead: boolean) {
    const active = this.data.eq_active;
    active[this.id("equality", `${tool}_rack`)] = onHead ? 0 : 1;
    active[this.id("equality", `${tool}_head`)] = onHead ? 1 : 0;
  }

  set_water(on: boolean) {
    this.water = on;
  }

  set_light(on: boolean) {
    this.light = on;
  }

  set_soil(index: number, moisture: number) {
    this.changedSoil.set(index, moisture);
  }

  step(dt: number) {
    for (let i = Math.round(dt / this.timestep); i > 0; i--) this.mj.mj_step(this.model, this.data);
  }
}
