import "@fontsource-variable/atkinson-hyperlegible-next/wght.css";
import "./style.css";

import { type Asked as Before, answer as askHelper, classify, explain, explainUnanswered, explainUnheard, transcribe } from "./api.ts";
import { type Answer, type Brain, type Done, Python, type State } from "./brain.ts";
import { Builder } from "./builder.ts";
import * as first from "./first.ts";
import * as keep from "./keep.ts";
import * as plot from "./mygarden.ts";
import { loadGarden } from "./plants.ts";
import * as ui from "./ui.ts";
import type { Way } from "./roam.ts";
import { type Camera, View } from "./view.ts";
import * as welcome from "./welcome.ts";
import { VoiceProblem, canSpeak, hush, onVoices, record, speak, unlockSpeech } from "./voice.ts";
import { World } from "./world.ts";

const GEN = `${import.meta.env.BASE_URL}gen/`;
const LONGEST_FRAME_S = 0.1; // a slow frame slows the garden; it never leaps
const REFRESH_MS = 100;
const MAX_CHARS = 200; // the Worker's limits
const MAX_ANSWER_CHARS = 900;

// The whole of what was said has to mean yes: "yes, but only the dry ones" is a new request.
const YES = /^(yes|yeah|yep|yup|sure|ok|okay|go ahead|do it|please do)([\s,.!]+(yes|please|sure|thanks|thank you|go ahead|do it|water (them|it)( all)?))*[\s.!]*$/i;
const NO = /^(no|nope|cancel|never ?mind|don'?t)\b/i;
/** "So three basil." A number of something, and nothing more, was "sow". */
const SO = /^so,? (?=(?:an?|some|one|two|three|four|five|six|\d+) [a-z]+(?: [a-z]+)?[.!]?$)/i;
/** Speech to text picks its own capitals and punctuation. */
const plain = (text: string) => text.toLowerCase().replace(/[^a-z ]/g, "");

interface Example {
  text: string;
  reply: string;
  answer?: string; // the helper's, if it's a question
}

let recorded: { model: string; examples: Example[]; garden: Example[] };
let python: Python | null = null;
let world: World;
let brain: Brain | null = null;
let view: View | null = null;
let state: State | null = null;
let rate = 1;
let pace = "demo";
/** What the visitor said and the AI's reply; `recordedFrom` is the model, if the reply is a recorded one. */
type Asked = { text: string; reply: string; answer?: string; recordedFrom?: string; inMine?: boolean }; // inMine: it has to happen in My garden
let pending: Asked | null = null;
let stops = 0; // how often Stop was pressed
let turn = 0; // goes up when a question to the AI is asked, or no longer matters
let thinking = false;
let answering = false; // it was a question, so the helper is thinking too
let before: Before | undefined; // the last question, and its answer
let announced = false;
/** While the microphone is in use, or a clip is being turned into text. */
interface Talk {
  stage: "opening" | "listening" | "reading";
  done: AbortController;
  cancel: AbortController;
}
let mic: Talk | null = null;
let lastResult = 0;
let lastNote = 0;
let lastPhoto = 0;

/** The robot answers, aloud too if the visitor wants that. */
function reply(text: string) {
  ui.addLine("robot", text);
  if (aloud && !mic) speak(text); // it would only hear itself
}

// ---- Commands ----

async function ask(text: string) {
  text = text.trim();
  if (!brain || !text) return;
  setBuilding(false); // the robot needs time to pass
  hush();
  ui.addLine("you", text);
  if (pending && YES.test(text)) return confirm(true);
  if (pending && NO.test(text)) return confirm(false);
  dropQuestion();

  // Stop words never wait for the AI.
  const wasRunning = brain.state().running;
  const heard = brain.hear(text);
  if (heard.kind !== "needs_ai") {
    ui.showChoice(undefined);
    if (!(heard.kind === "stopped" && wasRunning)) show(heard); // the job's own ending says it
    return refresh();
  }
  const now = brain.state();
  if (now.stopped || now.running) return show(brain.run(text, ""));
  if (text.length > MAX_CHARS) return reply("That was a lot at once. Try one short command.");

  const mine = ++turn;
  [thinking, answering] = [true, false];
  refresh();
  let heardAs: string | undefined;
  let answer: string | undefined;
  let problem = "";
  const example = [...recorded.examples, ...recorded.garden].find((e) => plain(e.text) === plain(text));
  try {
    heardAs = await classify(text);
  } catch (err) {
    console.warn(err);
    problem = explain(err);
    heardAs = example?.reply;
  }
  if (mine !== turn) return; // stopped, or asked something else, meanwhile
  const question = heardAs === undefined ? null : brain.question(text, heardAs)?.slice(0, MAX_CHARS);
  if (question) {
    answering = true;
    refresh();
    try {
      answer = await askHelper(question, before);
      if (mine !== turn) return; // they never see this one
      before = answer.trim() ? { question, answer: answer.slice(0, MAX_ANSWER_CHARS) } : undefined;
    } catch (err) {
      console.warn(err);
      if (example?.answer) problem ||= explain(err);
      answer = example?.answer ?? explainUnanswered(err);
    }
    if (mine !== turn) return;
  }
  thinking = answering = false;
  if (heardAs === undefined) reply(problem);
  else show(brain.run(text, heardAs, false, answer), { text, reply: heardAs, answer, recordedFrom: problem ? recorded.model : undefined });
  refresh();
}

function show(answer: Answer, asked?: Asked) {
  if (answer.understood) ui.showChoice(answer.understood, asked?.recordedFrom);
  if (answer.say) reply(answer.say);
  if ((answer.kind === "confirm" || answer.kind === "offer") && asked) {
    pending = { ...asked, inMine: answer.kind === "offer" };
    ui.showConfirm(true);
  }
}

function confirm(yes: boolean) {
  const asked = pending;
  dropQuestion();
  if (!asked || !brain) return;
  if (yes && asked.inMine) return void takeAlong(asked);
  if (yes) show(brain.run(asked.text, asked.reply, true, asked.answer), asked);
  else reply("Okay, I won't.");
  refresh();
}

/** Go to My garden and do there what was asked here. */
async function takeAlong(asked: Asked) {
  const before = stops;
  await enter("mine");
  if (place !== "mine" || !brain) return; // it didn't load, and that has been said
  if (stops !== before) return reply("I stopped, so I haven't done that. Ask again if you still want it.");
  ui.addLine("you", asked.text);
  show(brain.run(asked.text, asked.reply, false, asked.answer), asked);
  refresh();
}

function dropQuestion() {
  pending = null;
  ui.showConfirm(false);
}

function stop() {
  if (!brain) return;
  stops++;
  turn++;
  thinking = answering = false;
  cancelTalk();
  hush();
  dropQuestion();
  const wasRunning = brain.state().running;
  brain.stop();
  if (!wasRunning) reply("Emergency stop, robot halted.");
  refresh();
}

function reset() {
  brain?.reset();
  reply("Ready again.");
  refresh();
}

// ---- Voice ----

let toldWhere = false; // the visitor knows where their voice goes
let aloud = false;
let aloudChosen = false; // the visitor pressed the button, so talking no longer changes it

function tapSpeak() {
  if (mic?.stage === "listening") return mic.done.abort();
  if (mic) return cancelTalk();
  if (!aloudChosen) setAloud(true);
  unlockSpeech();
  if (toldWhere) void listen();
  else ui.showNotice(true);
}

async function listen() {
  if (!brain || mic) return;
  hush();
  const mine: Talk = { stage: "opening", done: new AbortController(), cancel: new AbortController() };
  mic = mine;
  const reach = (stage: Talk["stage"]) => {
    mine.stage = stage;
    refresh();
  };
  refresh();
  let text = "";
  let problem = "";
  try {
    const clip = await record(mine.done.signal, mine.cancel.signal, () => reach("listening"));
    reach("reading");
    text = (await transcribe(clip)).replace(SO, "Sow ");
    if (!text) problem = "I didn't catch that. Please try again.";
  } catch (err) {
    if (!mine.cancel.signal.aborted) console.warn(err);
    problem = err instanceof VoiceProblem ? err.message : explainUnheard(err);
  }
  if (mine.cancel.signal.aborted) return;
  mic = null;
  if (text) await ask(text);
  // They may have been trying to stop it.
  else reply(brain.state().running ? `${problem} To stop the robot, press the red Stop button.` : problem);
  refresh();
}

function cancelTalk() {
  ui.showNotice(false);
  mic?.cancel.abort();
  mic = null;
  refresh();
}

function setAloud(on: boolean) {
  aloud = on;
  ui.showAloud(on);
  if (!on) hush();
}

/** Bring the page up to date with the garden. */
function refresh() {
  if (!brain) return;
  state = brain.state();
  if (state.task && !announced) reply(`${state.task.label}.`);
  announced = Boolean(state.task);
  if (state.photo && state.photo.id !== lastPhoto) {
    lastPhoto = state.photo.id;
    const caption = state.photo.what[0].toUpperCase() + state.photo.what.slice(1);
    if (view) ui.addPhoto(view.photo(state.photo), caption);
    else ui.addLine("note", "The picture can't be drawn, because this browser has 3D graphics turned off.");
  }
  if (state.result && state.result.id !== lastResult) {
    lastResult = state.result.id;
    reply(state.result.say);
  }
  const note = state.my?.note; // about the robot's morning job
  if (note && note.id !== lastNote) {
    lastNote = note.id;
    reply(note.text);
  }
  if (state.my && state.my.day !== savedDay) save(); // a new morning
  view?.tend(state);
  plot.show(state);
  first.show(state);
  ui.showState(state, moving ? "moving" : mic?.stage ?? (answering ? "answering" : thinking ? "thinking" : null));
}

// ---- Which garden ----

type Place = "maynooth" | "mine";
let place: Place = "maynooth";
let kept: string | null = null; // the visitor's garden, as last saved
let savedDay = 0;
let moving = false;
let heading: Place = "maynooth"; // while moving
let arrived: Promise<void> = Promise.resolve();
let after: (() => void) | null = null; // where to go once that's done

function save() {
  if (place !== "mine" || !brain) return;
  kept = brain.save();
  savedDay = brain.state().my!.day;
  plot.showUnsaved(!keep.saveGarden(kept));
}

const text = async (file: string) => {
  const response = await fetch(GEN + file);
  if (!response.ok) throw new Error(`${file}: ${response.status}`);
  return response.text();
};
/** Each file is fetched once, when it is first needed. */
const files = new Map<string, Promise<string>>();
function once(file: string): Promise<string> {
  const coming = files.get(file) ?? text(file);
  files.set(file, coming);
  coming.catch(() => files.delete(file)); // so it can be tried again
  return coming;
}

/** Go to a garden. `saved`: this garden of the visitor's, instead of the one they left. */
function enter(to: Place, saved?: string, isNew = false): Promise<void> {
  if (!python || !brain) return Promise.resolve();
  if (!moving) return (arrived = go(to, saved, isNew));
  if (to === heading && !saved && !after) return arrived; // already on the way
  return new Promise((there) => (after = () => void enter(to, saved, isNew).then(there))); // the last one asked for counts
}

async function go(to: Place, saved: string | undefined, isNew: boolean) {
  if (!python || !brain) return;
  [moving, heading] = [true, to];
  refresh();
  try {
    const file = await once(to === "mine" ? "parts.json" : "scene.xml");
    await new Promise((painted) => setTimeout(painted, 50));
    save();
    isNew ||= to === "mine" && !saved && !kept;
    const garden = to === "mine" ? (saved ?? kept ?? readyMade("salad")) : undefined;
    const next = await World.load(garden ? python.sceneFor(garden, file) : file);
    // Nothing waits from here on, so nobody sees half a garden.
    leave();
    [world, place] = [next, to];
    brain = python.open(world, garden);
    view?.show(world, to === "mine");
    if (to === "maynooth") brain.setPace(pace);
    ui.press("view", "bed");
    ui.showPad(false);
    const examples = (to === "mine" ? recorded.garden : recorded.examples).map((e) => e.text);
    ui.showExamples(examples, ask);
    ui.input.placeholder = examples[0];
    applyPause();
    save();
    if (isNew) first.begin(!Object.keys(brain.state().my!.plants).length);
    if (damaged && to === "mine") {
      damaged = false;
      reply("I couldn't read your saved garden, so here is a new one.");
    }
    else if (isNew) reply("This is your garden. Ask me to water the dry ones, or press Next morning to watch it grow.");
  } catch (err) {
    console.error(err);
    reply(to === "mine" ? "My garden didn't load. Check your connection, then try again." : "The Demo Greenhouse didn't load. Check your connection, then try again.");
  }
  moving = false;
  ui.press("place", place);
  document.body.dataset.place = place;
  keep.savePlace(place);
  refresh();
  const then = after;
  after = null;
  then?.();
}

// ---- The welcome ----

let wish: (() => void) | null = null; // chosen while the robot was still loading

function choose(what: () => void) {
  if (python) {
    welcome.close();
    return what();
  }
  wish = what;
  welcome.say("Getting the robot ready… Then your choice opens by itself.");
}

function goHome() {
  setBuilding(false);
  cancelTalk();
  save();
  welcome.say("");
  welcome.open(keep.dayOf(kept));
  applyPause();
}

/** A garden to start from, with weather and weeds of its own. */
function readyMade(name: string): string {
  const garden = JSON.parse(python!.readyMade(name));
  garden.seed = Math.floor(Math.random() * 2 ** 31);
  return JSON.stringify(garden);
}

// ---- Changing it ----

let builder: Builder | null = null; // needs the 3D view
let building = false;
let paused = false; // by the visitor; days also wait while they build
let damaged = false; // the saved garden couldn't be read

const applyPause = () => place === "mine" && brain?.pause(paused || building || welcome.isOpen());

function setBuilding(on: boolean) {
  if (on === building) return;
  building = on;
  plot.showBuild(on);
  if (on) builder ? builder.start() : plot.hint("Planting needs the 3D view, which is turned off in this browser.");
  else builder?.stop();
  applyPause();
  refresh();
}

// ---- Links and files ----

let shared = ""; // a garden from a link or a file, until the visitor decides

async function openLink() {
  const garden = await keep.fromLink();
  if (garden === null) return false;
  welcome.close();
  if (!python!.check(garden).ok) {
    if (kept && place !== "mine") await enter("mine");
    reply("That link doesn't have a garden I can open. It may have been cut short.");
  } else if (kept) {
    shared = garden;
    plot.askShared(true, "Someone shared a garden with you.");
  } else await enter("mine", garden);
  return true;
}

async function openFile(file: File): Promise<string> {
  const garden = await keep.fromFile(file);
  const checked = python!.check(garden);
  if (!checked.ok) return checked.why;
  shared = garden;
  plot.askShared(true, `${file.name} holds a garden.`);
  return "";
}

async function answerShared(open: boolean) {
  plot.askShared(false);
  if (open) await enter("mine", shared);
  else if (place !== "mine") await enter("mine");
}

/** Drop everything that belongs to the garden we're in. */
function leave() {
  turn++;
  thinking = answering = false;
  before = undefined;
  cancelTalk();
  hush();
  dropQuestion();
  plot.select(null);
  if (building) builder?.start(); // nothing chosen any more
  paused = false;
  brain!.close();
  world.free();
  brain = null;
  lastResult = lastNote = lastPhoto = 0;
  announced = false;
  ui.clearTalk();
}

/** Do something to the visitor's garden, and show it at once. */
const changing = (change: (brain: Brain) => Done): Done => {
  if (moving) return { ok: false, why: "The garden is still getting ready. Try again in a moment." }; // it would be lost
  const done: Done = brain ? change(brain) : { ok: false, why: "" };
  if (done.ok) save();
  refresh();
  return done;
};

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

function connect() {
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
  addEventListener("keydown", (event) => event.key === "Escape" && !welcome.isOpen() && stop());
  ui.$(".to-welcome").addEventListener("click", goHome);
  first.connect({
    water: () => void ask("Water the dry ones"),
    sow: () => void ask("Sow three basil"),
    morning: () => ui.$(".morning").click(),
  }, () => state?.result?.id ?? 0);
  ui.$(".speak").addEventListener("click", tapSpeak);
  ui.$(".agree").addEventListener("click", () => {
    toldWhere = true;
    ui.showNotice(false);
    void listen();
  });
  ui.$(".decline").addEventListener("click", () => ui.showNotice(false));
  ui.$(".aloud").addEventListener("click", () => {
    aloudChosen = true;
    setAloud(!aloud);
    if (aloud && !mic) speak("I'll read my replies aloud.");
  });
  const offerAloud = () => (ui.$(".aloud").hidden = !canSpeak());
  onVoices(offerAloud);
  offerAloud();
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) return;
    save(); // a phone may not bring the page back
    hush();
    if (mic && mic.stage !== "reading") cancelTalk(); // nobody expects to be heard from another tab
  });
  ui.choices("view", (v) => {
    view?.look(v as Camera);
    ui.showPad(v === "free" && Boolean(view));
  });
  for (const arrow of document.querySelectorAll<HTMLButtonElement>("[data-go]")) {
    const way = arrow.dataset.go as Way;
    const letGo = () => view?.roam.letGo(way);
    arrow.addEventListener("pointerdown", (event) => {
      arrow.setPointerCapture(event.pointerId);
      view?.roam.hold(way, way);
    });
    for (const over of ["pointerup", "pointercancel", "lostpointercapture"]) arrow.addEventListener(over, letGo);
    arrow.addEventListener("contextmenu", (event) => event.preventDefault()); // a long press on a phone
    arrow.addEventListener("click", (event) => event.detail === 0 && view?.roam.step(way)); // pressed with a key
  }
  ui.choices("pace", (v) => brain?.setPace((pace = v)));
  ui.choices("rate", (v) => (rate = Number(v)));
  ui.choices("place", (v) => {
    setBuilding(false);
    if (v !== place) void enter(v as Place);
  });
  plot.connect({
    edit: (op, args) => changing((b) => b.edit(op, args)),
    nextMorning: () => changing((b) => b.nextMorning()),
    pause: (on) => {
      paused = on;
      applyPause();
      refresh();
    },
    build: setBuilding,
    choose: (kind) => builder?.choose(kind),
    startMove: (index) => builder?.startMove(index),
    fresh: (name) => void enter("mine", readyMade(name)),
    resized: (length, width) => brain!.resized(length, width),
    open: (garden) => void enter("mine", garden),
    link: () => keep.toLink(brain!.share()),
    toFile: () => keep.toFile(brain!.save(), `my-garden-day-${brain!.state().my!.day}.json`),
    fromFile: openFile,
    mark: (index) => view?.mark(index),
  });
  ui.showExamples(recorded.examples.map((e) => e.text), ask);
  ui.$(".open-shared").addEventListener("click", () => void answerShared(true));
  ui.$(".keep-mine").addEventListener("click", () => void answerShared(false));
  addEventListener("hashchange", () => python && void openLink());
}

/** From the canvas's corner to the page's. */
function onPage({ x, y }: { x: number; y: number }) {
  const box = ui.$("canvas").getBoundingClientRect();
  return { x: box.x + x, y: box.y + y };
}

async function start() {
  const saved = keep.savedGarden();
  welcome.connect({
    carryOn: () => choose(() => void (place !== "mine" && enter("mine"))),
    start: (name) => choose(() => void enter("mine", readyMade(name), true)),
    look: () => choose(() => void (place === "maynooth" && !moving ? null : enter("maynooth"))),
    closed: applyPause,
  });
  if (!keep.hasLink()) welcome.open(keep.dayOf(saved));
  recorded = await (await fetch("/examples.json")).json();
  connect();
  const [scene, garden] = await Promise.all([World.load(once("scene.xml")), loadGarden(`${GEN}plants/`)]);
  world = scene;
  try {
    const canvas = ui.$<HTMLCanvasElement>("canvas");
    view = new View(canvas, world, garden, () => ui.$('[data-view="free"]').click(),
      (index, spot) => (building ? builder!.click(spot, index) : plot.select(index)));
    builder = new Builder(view, canvas, {
      problem: ({ x, y }, index) => brain?.spotProblem(x, y, index) ?? null,
      add: (kind, { x, y }) => changing((b) => b.edit("add", { kind, x, y })),
      move: (index, { x, y }) => changing((b) => b.edit("move", { index, x, y })),
      select: plot.select,
      nameOf: plot.nameOf,
      hint: plot.hint,
      chose: (kind) => ui.press("kind", kind ?? ""),
      reach: plot.reach,
      robotWorks: () => Boolean(state?.running),
      done: () => setBuilding(false),
    });
  } catch (err) {
    console.warn(err);
    const note = ui.$(".no-3d");
    note.textContent = "This browser has 3D graphics turned off, so the garden can't be drawn. You can still give commands and follow the steps.";
    note.hidden = false;
  }
  requestAnimationFrame(frame);
  ui.setStatus("Waking the robot up… The first visit can take 15 seconds.");
  await new Promise((painted) => setTimeout(painted, 50));
  python = await Python.load(GEN);
  brain = python.open(world);
  // For the tests, and the curious.
  (window as any).growmate = {
    state: () => brain!.state(),
    robotTop: () => view?.robotTop(),
    garden: () => view?.garden(),
    camera: () => view?.where(),
    spot: (index: number) => onPage(view!.spot(index)!),
    soil: (x: number, y: number) => onPage(view!.soilSpot(x, y)),
    signSpot: (index: number) => onPage(view!.signSpot(index)),
    save: () => brain!.save(),
    load: (saved: string) => enter("mine", saved),
    memory: () => ({ ...view?.memory(), mujoco: world.memory(), python: python!.memory() }),
  };
  kept = saved;
  if (kept && !python.check(kept).ok) [kept, damaged] = [null, true];
  first.carryOn();
  ui.setReady("true");
  refresh();
  if (wish) {
    welcome.close();
    return wish();
  }
  welcome.show(keep.dayOf(kept));
  welcome.say("The robot is ready.");
  if (!(await openLink()) && kept && keep.lastPlace() === "mine") await enter("mine");
}

start().catch((err) => {
  console.error(err);
  ui.setReady("error");
  const problem = "The garden didn't load. Check your connection, then reload the page.";
  ui.setStatus(problem);
  welcome.say(problem);
});
