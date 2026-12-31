import "@fontsource-variable/atkinson-hyperlegible-next/wght.css";
import "./style.css";

import { classify, explain } from "./api.ts";
import { type Answer, Brain, type State } from "./brain.ts";
import { loadGarden } from "./plants.ts";
import * as ui from "./ui.ts";
import { View } from "./view.ts";
import { World } from "./world.ts";

const GEN = `${import.meta.env.BASE_URL}gen/`;
const LONGEST_FRAME_S = 0.1; // a slow frame slows the garden; it never leaps
const REFRESH_MS = 100;

interface Example {
  text: string;
  reply: string;
}

let recorded: { model: string; examples: Example[] };
let brain: Brain | null = null;
let view: View | null = null;
let state: State | null = null;
let rate = 1;
/** What the visitor said and the AI's reply; `recordedFrom` is the model, if the reply is a recorded one. */
type Asked = { text: string; reply: string; recordedFrom?: string };
let pending: Asked | null = null;
let turn = 0; // goes up when a question to the AI is asked, or no longer matters
let thinking = false;
let announced = false;
let lastResult = 0;

// ---- Talking to the robot ----

async function ask(text: string) {
  text = text.trim();
  if (!brain || !text) return;
  ui.addLine("you", text);
  if (pending && /^(yes|yeah|yep|sure|ok|okay|go ahead|do it|please do)\b/i.test(text)) return confirm(true);
  if (pending && /^(no|nope|cancel|never ?mind)\b/i.test(text)) return confirm(false);
  dropQuestion();

  // Stop words never wait for the AI.
  const wasRunning = brain.state().running;
  const heard = brain.hear(text);
  if (heard.kind !== "needs_ai") {
    if (!(heard.kind === "stopped" && wasRunning)) show(heard); // the job's own ending says it
    return refresh();
  }
  const now = brain.state();
  if (now.stopped || now.running) return show(brain.run(text, ""));

  const mine = ++turn;
  thinking = true;
  refresh();
  let reply: string | undefined;
  let problem = "";
  try {
    reply = await classify(text);
  } catch (err) {
    console.warn(err);
    problem = explain(err);
    reply = recorded.examples.find((e) => e.text === text)?.reply;
  }
  if (mine !== turn) return; // stopped, or asked something else, meanwhile
  thinking = false;
  if (reply === undefined) ui.addLine("robot", problem);
  else show(brain.run(text, reply), { text, reply, recordedFrom: problem ? recorded.model : undefined });
  refresh();
}

function show(answer: Answer, asked?: Asked) {
  if (answer.understood) ui.showChoice(answer.understood, asked?.recordedFrom);
  if (answer.say) ui.addLine("robot", answer.say);
  if (answer.kind === "confirm" && asked) {
    pending = asked;
    ui.showConfirm(true);
  }
}

function confirm(yes: boolean) {
  const asked = pending;
  dropQuestion();
  if (!asked || !brain) return;
  if (yes) show(brain.run(asked.text, asked.reply, true), asked);
  else ui.addLine("robot", "Okay, I won't.");
  refresh();
}

function dropQuestion() {
  pending = null;
  ui.showConfirm(false);
}

function stop() {
  if (!brain) return;
  turn++;
  thinking = false;
  dropQuestion();
  const wasRunning = brain.state().running;
  brain.stop();
  if (!wasRunning) ui.addLine("robot", "Emergency stop, robot halted.");
  refresh();
}

function reset() {
  brain?.reset();
  ui.addLine("robot", "Ready again.");
  refresh();
}

/** Bring the page up to date with the garden. */
function refresh() {
  if (!brain) return;
  state = brain.state();
  if (state.task && !announced) ui.addLine("robot", `${state.task.label}.`);
  announced = Boolean(state.task);
  if (state.result && state.result.id !== lastResult) {
    lastResult = state.result.id;
    ui.addLine("robot", state.result.say);
  }
  ui.showState(state, thinking);
}

// ---- Time ----

let lastFrame = performance.now();
let lastRefresh = 0;

function frame(now: number) {
  requestAnimationFrame(frame);
  const dt = Math.min((now - lastFrame) / 1000, LONGEST_FRAME_S);
  lastFrame = now;
  if (document.hidden) return; // the garden waits for the visitor
  brain?.advance(dt * rate);
  if (now - lastRefresh >= REFRESH_MS) {
    lastRefresh = now;
    refresh();
  }
  if (view) {
    view.render(dt);
    ui.placeLabel(state, view.labelSpot());
  }
}

// ---- Starting up ----

function connect(examples: Example[]) {
  ui.$("form.controls").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = ui.input.value;
    ui.input.value = "";
    void ask(text);
  });
  ui.$(".stop").addEventListener("click", stop);
  ui.$(".reset").addEventListener("click", reset);
  ui.$(".yes").addEventListener("click", () => confirm(true));
  ui.$(".no").addEventListener("click", () => confirm(false));
  addEventListener("keydown", (event) => event.key === "Escape" && stop());
  ui.choices("view", (v) => view?.look(v as "bed" | "robot"));
  ui.choices("pace", (v) => brain?.setPace(v));
  ui.choices("rate", (v) => (rate = Number(v)));
  ui.$(".examples ul").append(
    ...examples.map(({ text }) => {
      const button = Object.assign(document.createElement("button"), { type: "button", textContent: text, disabled: true });
      button.addEventListener("click", () => void ask(text));
      const item = document.createElement("li");
      item.append(button);
      return item;
    }),
  );
}

async function start() {
  recorded = await (await fetch("/examples.json")).json();
  connect(recorded.examples);
  const [world, garden] = await Promise.all([World.load(`${GEN}scene.xml`), loadGarden(`${GEN}plants/`)]);
  try {
    view = new View(ui.$<HTMLCanvasElement>("canvas"), world, garden);
  } catch (err) {
    console.warn(err);
    const note = ui.$(".no-3d");
    note.textContent = "This browser has 3D graphics turned off, so the garden can't be drawn. You can still give commands and follow the steps.";
    note.hidden = false;
  }
  requestAnimationFrame(frame);
  ui.setStatus("Waking the robot up… The first visit can take 15 seconds.");
  await new Promise((painted) => setTimeout(painted, 50));
  brain = await Brain.load(world, GEN);
  (window as any).growmate = { state: () => brain!.state(), robotTop: () => view?.robotTop(), garden: () => view?.garden() }; // for the tests, and the curious
  ui.setReady("true");
  refresh();
}

start().catch((err) => {
  console.error(err);
  ui.setReady("error");
  ui.setStatus("The garden didn't load. Check your connection, then reload the page.");
});
