/** Three things to try in a visitor's first garden, ticked off as they are done. */
import type { State } from "./brain.ts";
import * as keep from "./keep.ts";
import { $ } from "./ui.ts";

const STEPS = {
  water: "Ask the robot to water the dry plants",
  sow: "Ask it to sow some basil",
  morning: "Skip to tomorrow morning",
};
type Step = keyof typeof STEPS;

const box = $(".first");
const list = $(".first ol");
const over = $(".first .over");
const close = $(".first .skip");
let order: Step[] = [];
let done = new Set<string>();
let asked = 0; // the last job before they asked for water here

export function connect(act: Record<Step, () => void>, lastJob: () => number) {
  close.addEventListener("click", () => {
    order = [];
    box.hidden = true;
    keep.saveSteps("over");
  });
  list.addEventListener("click", (event) => {
    const step = (event.target as HTMLElement).closest<HTMLElement>("[data-step]")?.dataset.step as Step | undefined;
    if (!step) return;
    if (step === "water") asked = lastJob() + 1;
    act[step]();
  });
}

/** A new garden. Only the first one comes with steps. */
export function begin(empty: boolean) {
  if (keep.savedSteps() === "over") return;
  keep.saveSteps(empty ? "sow,water,morning|" : "water,sow,morning|");
  carryOn();
}

/** After a reload, or coming back from the other garden. */
export function carryOn() {
  const [steps, ticked] = (keep.savedSteps() ?? "").split("|");
  order = steps.split(",").filter((step): step is Step => step in STEPS);
  done = new Set(ticked?.split(","));
  asked = 0;
  draw();
}

export function show(state: State) {
  box.hidden = !state.my || !order.length;
  if (box.hidden) return;
  const { my, result } = state;
  const now: Record<Step, boolean> = {
    // Nothing may be dry by then. The robot has looked, and that is enough.
    water: my!.tally.waterings > 0 || (asked > 0 && result !== null && result.id >= asked && result.status === "success"),
    sow: Object.values(my!.plants).some((plant) => plant.growth < 0),
    morning: my!.day > 1,
  };
  const fresh = order.filter((step) => now[step] && !done.has(step));
  for (const step of fresh) done.add(step);
  if (fresh.length) {
    keep.saveSteps(`${order}|${[...done].filter(Boolean)}`);
    draw();
  }
  for (const button of list.querySelectorAll("button")) button.disabled = state.running || state.stopped;
}

function draw() {
  const all = order.every((step) => done.has(step));
  over.hidden = !all;
  list.hidden = all;
  close.textContent = all ? "Got it" : "Skip these";
  list.replaceChildren(...order.map((step) => {
    const item = document.createElement("li");
    if (done.has(step)) {
      item.className = "done-step";
      item.append(Object.assign(document.createElement("span"), { className: "unseen", textContent: "Done: " }), STEPS[step]);
    } else {
      const button = Object.assign(document.createElement("button"), { type: "button", textContent: STEPS[step] });
      button.dataset.step = step;
      item.append(button);
    }
    return item;
  }));
}
