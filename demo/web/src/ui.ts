/** Everything on the page except the 3D view. */
import type { Answer, State, Step } from "./brain.ts";
import { describe } from "./steps.ts";

export function $<T extends HTMLElement>(selector: string): T {
  const found = document.querySelector<T>(selector);
  if (!found) throw new Error(`missing ${selector}`);
  return found;
}

const talk = $(".talk");
const chose = $(".chose");
const askBox = $(".ask");
const status = $(".status");
const list = $<HTMLOListElement>(".work ol");
const work = $(".work");
const label = $(".follow-label");
const resetButton = $<HTMLButtonElement>(".reset");
const speakButton = $<HTMLButtonElement>(".speak");
const notice = $(".notice");
export const input = $<HTMLInputElement>("input[name=command]");

const KEEP_LINES = 40;

export function addLine(who: "you" | "robot" | "note", text: string) {
  const line = document.createElement("p");
  line.className = who;
  line.textContent = text;
  talk.append(line);
  while (talk.childElementCount > KEEP_LINES) talk.firstElementChild!.remove();
  showLatest();
}

/** A photo in the conversation. Its caption is read out with the other lines. */
export function addPhoto({ src, width, height }: { src: string; width: number; height: number }, caption: string) {
  const figure = document.createElement("figure");
  const image = Object.assign(new Image(width, height), { src, alt: caption });
  figure.append(image, Object.assign(document.createElement("figcaption"), { textContent: caption }));
  talk.append(figure);
  while (talk.childElementCount > KEEP_LINES) talk.firstElementChild!.remove();
  showLatest();
}

function showLatest() {
  talk.scrollTop = talk.scrollHeight;
  talk.lastElementChild?.scrollIntoView({ block: "nearest" }); // on a phone the conversation can be below the fold
}

/** Forget the conversation. */
export function clearTalk() {
  talk.replaceChildren();
  chose.hidden = true;
}

/** The commands to try: another garden has other plants. */
export function showExamples(texts: string[], pick: (text: string) => void) {
  const off = input.disabled;
  $(".examples ul").replaceChildren(...texts.map((text) => {
    const button = Object.assign(document.createElement("button"), { type: "button", textContent: text, disabled: off });
    button.addEventListener("click", () => pick(text));
    const item = document.createElement("li");
    item.append(button);
    return item;
  }));
}

const JOBS: Record<string, string> = {
  water_smart: "water only the dry ones",
  water_all: "water everything",
  check_sensor: "check the soil",
  check_moisture: "check the whole bed's soil",
  sow_seeds: "sow seeds",
  mount_tool: "fetch a tool",
  stow_tool: "put the tool back",
  light_on: "lights on",
  light_off: "lights off",
  general_question: "no robot job",
};

/** What the AI picked, shown apart from what the tree then does with it. */
export function showChoice(understood: Answer["understood"], recordedFrom?: string) {
  chose.hidden = !understood?.length;
  if (!understood?.length) return;
  const jobs = understood.map(({ action, target }) => {
    const name = JOBS[action] ?? action.replaceAll("_", " ");
    return target && action !== "general_question" ? `${name}: ${target}` : name;
  });
  chose.replaceChildren(
    recordedFrom ? "Recorded AI answer: " : "The AI chose: ",
    Object.assign(document.createElement("strong"), { textContent: jobs.join(", then ") }),
  );
  if (recordedFrom) chose.append(` (${recordedFrom})`);
}

export function showConfirm(visible: boolean) {
  askBox.hidden = !visible;
  if (!visible) return;
  $(".yes").focus({ preventScroll: true });
  askBox.scrollIntoView({ block: "end" }); // on a phone it can start below the fold
}

export function setStatus(text: string) {
  if (status.textContent !== text) status.textContent = text;
}

export function setReady(ready: "true" | "error") {
  document.body.dataset.ready = ready;
  if (ready !== "true") return;
  for (const control of document.querySelectorAll<HTMLButtonElement | HTMLInputElement>(
    ".controls [disabled], .examples [disabled], .places [disabled]",
  ))
    control.disabled = false;
}

let shown: { name: string; item: HTMLLIElement | null }[] = [];
let lastShown: HTMLLIElement | null = null; // so scrolling back isn't undone until the next step

/** What the page is waiting for, other than the robot. */
export type Waiting = "opening" | "listening" | "reading" | "thinking" | "answering" | "moving" | null;
const WAITING = {
  opening: "Your browser may ask to use the microphone.",
  listening: "Listening… Press Done to finish.",
  reading: "Working out what you said…",
  thinking: "Working out what you mean…",
  answering: "Thinking about your question…",
  moving: "Getting the garden ready…",
};

export function showNotice(visible: boolean) {
  notice.hidden = !visible;
  if (visible) $(".agree").focus({ preventScroll: true });
}

export const showAloud = (on: boolean) => $(".aloud").setAttribute("aria-pressed", String(on));

export function showState(state: State, waiting: Waiting) {
  const talking = waiting === "opening" || waiting === "listening" || waiting === "reading" ? waiting : "";
  if (speakButton.dataset.stage !== talking) {
    speakButton.dataset.stage = talking;
    speakButton.querySelector("span")!.textContent = !talking ? "Speak" : talking === "listening" ? "Done" : "Cancel";
  }
  resetButton.hidden = !state.stopped;
  const wasBusy = document.body.classList.contains("busy");
  document.body.classList.toggle("busy", state.running);
  if (wasBusy && !state.running) showLatest(); // the garden card has just grown back above it
  setStatus(
    waiting ? WAITING[waiting]
    : state.stopped ? "Stopped. Press Reset to carry on."
    : state.running ? working(state)
    : "Ready.",
  );
  showSteps(state.steps);
}

function working(state: State): string {
  if (!state.task) return "Working…";
  return state.task.now ? `Working: ${state.task.now}` : `${state.task.label}…`;
}

export function placeLabel(state: State | null, at: { x: number; y: number; visible: boolean }) {
  const text = state?.running ? state.task?.now : "";
  label.hidden = !text || !at.visible;
  if (label.hidden) return;
  if (label.textContent !== text) label.textContent = text!;
  const [half, width] = [label.offsetWidth / 2 + 8, label.parentElement!.clientWidth];
  const x = Math.max(half, Math.min(width - half, at.x));
  label.style.transform = `translate(${x.toFixed(1)}px, ${at.y.toFixed(1)}px) translate(-50%, -100%)`;
}

function showSteps(steps: Step[]) {
  work.hidden = !steps.length;
  const same = steps.length === shown.length && steps.every((s, i) => s.name === shown[i].name);
  if (!same) {
    shown = steps.map((step) => {
      const line = describe(step);
      if (!line) return { name: step.name, item: null };
      const item = document.createElement("li");
      item.className = line.check ? "check" : "";
      item.title = step.name;
      return { name: step.name, item };
    });
    list.replaceChildren(...shown.flatMap(({ item }) => item ?? []));
    list.scrollTop = 0;
  }
  let current: HTMLLIElement | null = null;
  steps.forEach((step, i) => {
    const { item } = shown[i];
    if (!item) return;
    if (item.dataset.status !== step.status) {
      item.dataset.status = step.status;
      item.textContent = describe(step)!.text;
    }
    if (step.status !== "waiting" && step.status !== "skipped") current = item;
  });
  // Keep the latest step in view without scrolling the page itself.
  if (current && current !== lastShown) {
    lastShown = current;
    const { offsetTop: top, offsetHeight: height } = current as HTMLLIElement;
    if (top < list.scrollTop || top + height * 2 > list.scrollTop + list.clientHeight)
      list.scrollTop = top - list.clientHeight / 2;
  }
}

let hintTimer = 0;
export function showPad(visible: boolean) {
  $(".pad").hidden = $(".roam-hint").hidden = !visible;
  clearTimeout(hintTimer);
  hintTimer = window.setTimeout(() => ($(".roam-hint").hidden = true), 9000); // then give the view back
}

/** Press one of a group of buttons without acting on it. */
export function press(name: string, value: string) {
  for (const button of document.querySelectorAll<HTMLButtonElement>(`[data-${name}]`))
    button.setAttribute("aria-pressed", String(button.dataset[name] === value));
}

/** One of a group of buttons is on at a time. */
export function choices(name: string, pick: (value: string) => void) {
  const buttons = [...document.querySelectorAll<HTMLButtonElement>(`[data-${name}]`)];
  for (const button of buttons)
    button.addEventListener("click", () => {
      press(name, button.dataset[name]!);
      pick(button.dataset[name]!);
    });
}
