/** The panel and the plant card for the visitor's own garden. */
import type { Done, MyGarden, State, Weather } from "./brain.ts";
import { $ } from "./ui.ts";

export interface Actions {
  edit(op: string, args: object): Done;
  pause(on: boolean): void;
  nextMorning(): Done;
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
}

/** Say why something couldn't be done, where it was asked. */
function report(done: Done): boolean {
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
  pickAll.hidden = !ripe().length;
  put(pause, my.paused ? "Carry on" : "Pause days");
  if (document.activeElement !== routine) routine.value = String(my.settings.routine);
  showCard();
}

function showCard() {
  const plant = selected === null ? null : my?.plants[selected];
  card.hidden = !plant;
  if (!plant) return;
  put(card.querySelector("h2")!, plant.label[0].toUpperCase() + plant.label.slice(1));
  const wet = moisture[selected!] ?? 0;
  put(card.querySelector(".soil-now")!, plant.dry ? "Dry soil. It needs water." : wet < DAMP ? "Damp soil." : "Wet soil.");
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
