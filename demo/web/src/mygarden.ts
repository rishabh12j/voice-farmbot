/** The panel and the plant card for the visitor's own garden. */
import type { Done, MyGarden, Resized, State, Weather } from "./brain.ts";
import type { Kind } from "./builder.ts";
import { $ } from "./ui.ts";

export interface Actions {
  edit(op: string, args: object): Done;
  pause(on: boolean): void;
  nextMorning(): Done;
  /** Start or stop changing the garden. */
  build(on: boolean): void;
  choose(kind: Kind): void;
  startMove(index: number): void;
  /** Start again with a ready-made garden. */
  fresh(name: string): void;
  resized(length: number, width: number): Resized;
  /** Carry on with this garden instead. */
  open(garden: string): void;
  /** A link that holds this garden. */
  link(): Promise<string>;
  /** Save everything to a file. */
  toFile(): void;
  /** Open a file, after asking. Returns what's wrong with it, or "". */
  fromFile(file: File): Promise<string>;
  /** Show which plant the card is about. */
  mark(index: number | null): void;
}

const DAMP = 0.6; // soil wetter than this is called wet
const WEATHER: Record<Weather, string> = { mild: "Mild", hot: "Hot", rainy: "Rainy" };
const MASS = new Set(["basil", "spearmint"]); // "2 basil", not "2 basils"

const panel = $(".plot");
const card = $(".plant-card");
const pickOne = $<HTMLButtonElement>(".plant-card .pick");
const pickAll = $<HTMLButtonElement>(".pick-all");
const pause = $<HTMLButtonElement>(".pause");
const routine = $<HTMLSelectElement>(".routine");

let my: MyGarden | null = null;
let moisture: State["moisture"] = {};
let selected: number | null = null;
let actions: Actions;

export function connect(to: Actions) {
  actions = to;
  pause.addEventListener("click", () => actions.pause(!my?.paused));
  $(".morning").addEventListener("click", () => report(actions.nextMorning()));
  routine.addEventListener("change", () => report(actions.edit("set", { routine: routine.value })));
  pickAll.addEventListener("click", () => {
    for (const index of ripe()) if (!report(actions.edit("harvest", { index }))) break;
  });
  pickOne.addEventListener("click", () => {
    if (selected !== null && report(actions.edit("harvest", { index: selected }))) select(null);
  });
  $(".plant-card .close").addEventListener("click", () => select(null));
  connectBuild();
}

// ---- Changing the garden ----

const hintLine = $(".hint");
const linkBox = $(".link");
let fresh = ""; // the ready-made garden they may want
let warned = ""; // the plants they've been told a smaller bed would lose
const sizes = [...document.querySelectorAll<HTMLSelectElement>("[data-size]")]; // length, width

function connectBuild() {
  $(".change").addEventListener("click", () => actions.build(true));
  $(".done").addEventListener("click", () => actions.build(false));
  $(".undo").addEventListener("click", () => {
    const done = actions.edit("undo", {});
    hint(done.ok ? "Undone." : done.why, !done.ok);
  });
  for (const button of document.querySelectorAll<HTMLButtonElement>("[data-kind]")) {
    const name = button.textContent!.toLowerCase();
    button.addEventListener("click", () => actions.choose({ kind: button.dataset.kind!, name: MASS.has(name) ? name : `a ${name}` }));
  }
  for (const choice of document.querySelectorAll<HTMLSelectElement>("[data-setting]"))
    choice.addEventListener("change", () => {
      const value = choice.dataset.setting === "day_s" ? Number(choice.value) : choice.value;
      report(actions.edit("set", { [choice.dataset.setting!]: value }));
    });
  for (const size of sizes) size.addEventListener("change", () => resize());
  $(".resize").addEventListener("click", () => resize(true));
  $(".keep-size").addEventListener("click", () => askLost(false));
  for (const button of document.querySelectorAll<HTMLButtonElement>("[data-fresh]"))
    button.addEventListener("click", () => {
      fresh = button.dataset.fresh!;
      askFresh(true);
    });
  $(".start-again").addEventListener("click", () => {
    askFresh(false);
    actions.fresh(fresh);
  });
  $(".keep-this").addEventListener("click", () => askFresh(false));
  $(".plant-card .move").addEventListener("click", () => selected !== null && actions.startMove(selected));
  $(".plant-card .remove").addEventListener("click", () => {
    if (selected === null) return;
    const done = actions.edit("remove", { index: selected });
    hint(done.ok ? "Removed." : done.why, !done.ok);
    if (done.ok) select(null);
  });
  $(".copy-link").addEventListener("click", async () => {
    const [link, box] = [await actions.link(), linkBox.querySelector("input")!];
    box.value = link;
    linkBox.hidden = false;
    const copied = await navigator.clipboard?.writeText(link).then(() => true, () => false);
    put($(".plot-note"), copied ? "Copied. Paste it wherever you like." : "Copy the link from the box.");
    if (!copied) box.select();
  });
  $(".to-file").addEventListener("click", () => {
    actions.toFile();
    put($(".plot-note"), "Saved with your downloads.");
  });
  const file = $<HTMLInputElement>(".file");
  $(".from-file").addEventListener("click", () => file.click());
  file.addEventListener("change", async () => {
    const chosen = file.files?.[0];
    if (chosen) put($(".plot-note"), await actions.fromFile(chosen));
    file.value = ""; // so the same one can be chosen again
  });
}

/** Change to the chosen size. Worked out again when they agree, since they may
 * have moved or planted something after being asked. */
function resize(agreed = false) {
  const other = actions.resized(Number(sizes[0].value), Number(sizes[1].value));
  if (!report(other) || !other.ok) return askLost(false);
  const lost = list(other.lost);
  if (!lost || (agreed && lost === warned)) {
    $(".lost-ask").hidden = true;
    return actions.open(other.garden);
  }
  warned = lost;
  put($(".lost-ask p"), `These won't fit in a bed that size: ${lost}. You can't undo it.`);
  askLost(true);
}

function askLost(ask: boolean) {
  $(".lost-ask").hidden = !ask;
  if (ask) $(".resize").focus();
  else showSize();
}

/** The bed as it is, not as they were thinking of making it. */
function showSize() {
  for (const size of sizes) if (my) size.value = String(my.settings[size.dataset.size!]);
}

function askFresh(ask: boolean) {
  $(".fresh-ask").hidden = !ask;
  if (ask) $(".start-again").focus();
}

export function showBuild(on: boolean) {
  document.body.classList.toggle("building", on);
  $(".build").hidden = !on;
  linkBox.hidden = true;
  askFresh(false);
  askLost(false);
  put($(".plot-note"), "");
  select(null);
  if (on) panel.scrollIntoView({ block: "start" });
}

/** What to do next, or what's wrong with that. */
export function hint(text: string, bad = false) {
  put(hintLine, text);
  hintLine.classList.toggle("bad", bad);
}

export const nameOf = (index: number) => my?.plants[index]?.label ?? "plant";
export const reach = () => my!.reach;
export const showUnsaved = (unsaved: boolean) => void ($(".unsaved").hidden = !unsaved);
/** Ask whether a garden they were sent, or chose, should replace theirs. */
export function askShared(ask: boolean, about = "") {
  $(".shared").hidden = !ask;
  if (!ask) return;
  put($(".shared p"), `${about} Opening it replaces the garden you have.`);
  $(".shared").scrollIntoView({ block: "nearest" });
}

/** Say why something couldn't be done, where it was asked. */
function report(done: { ok: true } | { ok: false; why: string }): boolean {
  put($(".plot-note"), done.ok ? "" : done.why);
  return done.ok;
}

/** Open the card for a plant, or close it. */
export function select(index: number | null) {
  selected = index !== null && my?.plants[index] ? index : null;
  actions.mark(selected);
  showCard();
}

/** Bring the panel up to date. Without a garden of their own, there is no panel. */
export function show(state: State) {
  my = state.my ?? null;
  moisture = state.moisture;
  panel.hidden = !my;
  if (selected !== null && !my?.plants[selected]) select(null);
  if (!my) return;
  put($(".day"), `Day ${my.day}, ${clock(my.hour)}`);
  put($(".sky"), `${WEATHER[my.weather]} today. ${WEATHER[my.tomorrow]} tomorrow.`);
  $(".dayline span").style.width = `${(((my.hour - 6) / 16) * 100).toFixed(1)}%`;
  const plants = Object.values(my.plants);
  put($(".thirsty"), list(count(plants.filter((p) => p.dry))) || "Nothing right now");
  put($(".ripe"), list(count(plants.filter((p) => p.ready))) || "Nothing yet");
  put($(".picked"), list(my.tally.harvest) || "Nothing yet");
  const weeds = Object.keys(my.weeds).length;
  const cleared = my.tally.weeds ? ` ${my.tally.weeds} cleared so far.` : "";
  put($(".weeds"), weeds ? `${weeds}. ${weeds === 1 ? "It slows" : "They slow"} the plants near ${weeds === 1 ? "it" : "them"}.` : `None.${cleared}`);
  pickAll.hidden = !ripe().length;
  put(pause, my.paused ? "Carry on" : "Pause days");
  for (const [choice, value] of [[routine, my.settings.routine],
    ...[...document.querySelectorAll<HTMLSelectElement>("[data-setting]")].map((s) => [s, my!.settings[s.dataset.setting!]] as const)] as const)
    if (document.activeElement !== choice) choice.value = String(value);
  $<HTMLButtonElement>(".undo").disabled = !my.can_undo;
  if ($(".lost-ask").hidden && !sizes.includes(document.activeElement as HTMLSelectElement)) showSize();
  showCard();
}

function showCard() {
  const plant = selected === null ? null : my?.plants[selected];
  card.hidden = !plant;
  if (!plant) return;
  put(card.querySelector("h2")!, plant.label[0].toUpperCase() + plant.label.slice(1));
  const wet = moisture[selected!] ?? 0;
  put(card.querySelector(".soil-now")!, plant.dry ? "Dry soil. It needs water." : wet < DAMP ? "Damp soil." : "Wet soil.");
  if (plant.growth < 0) {
    put(card.querySelector(".growing")!, plant.dry ? "A sown seed. It won't come up until it's watered." : "Just sown. It should come up within a day.");
    pickOne.disabled = true;
    return;
  }
  const grown = Math.min(Math.floor(plant.growth * 100), plant.ready ? 100 : 99);
  put(card.querySelector(".growing")!,
    plant.ready ? "Full-grown. Ready to pick." : `${grown}% grown.${plant.dry ? " It won't grow until it's watered." : ""}`);
  pickOne.disabled = !plant.ready;
}

const ripe = () => Object.entries(my?.plants ?? {}).filter(([, p]) => p.ready).map(([index]) => Number(index));

function count(plants: { label: string }[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const { label } of plants) counts[label] = (counts[label] ?? 0) + 1;
  return counts;
}

/** "2 basil, 1 lettuce" */
function list(counts: Record<string, number>): string {
  const many = (label: string, n: number) => (n === 1 || MASS.has(label) ? label : label.endsWith("o") ? `${label}es` : `${label}s`);
  return Object.entries(counts).map(([label, n]) => `${n} ${many(label, n)}`).join(", ");
}

function clock(hour: number): string {
  const h = Math.floor(hour);
  return `${h % 12 || 12} ${h < 12 ? "am" : "pm"}`;
}

function put(where: Element, text: string) {
  if (where.textContent !== text) where.textContent = text;
}
