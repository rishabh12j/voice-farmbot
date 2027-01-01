/** The first thing a visitor sees: what this is, and two ways in. It can be
 * answered while the robot is still loading. */
import { $ } from "./ui.ts";

export interface Ways {
  /** Carry on with the garden they have. */
  carryOn(): void;
  /** Start a new one. */
  start(name: string): void;
  look(): void;
  closed(): void;
}

const box = $<HTMLDialogElement>("dialog.welcome");
const [home, starts, status] = [$(".welcome .home-page"), $(".welcome .starts"), $(".welcome-status")];
const [play, again] = [$(".welcome .play"), $(".welcome .again")];
let day: number | null = null; // of the garden they have

export const isOpen = () => box.open;
export const close = () => box.close();
export const say = (text: string) => void (status.textContent = text);

export function connect(ways: Ways) {
  play.addEventListener("click", () => (day === null ? choose(true) : ways.carryOn()));
  again.addEventListener("click", () => choose(true));
  $(".welcome .back").addEventListener("click", () => choose(false));
  $(".welcome .look").addEventListener("click", ways.look);
  for (const button of document.querySelectorAll<HTMLButtonElement>("[data-start]"))
    button.addEventListener("click", () => ways.start(button.dataset.start!));
  box.addEventListener("close", ways.closed);
}

/** `saved`: which day their own garden is on, if they have one. */
export function open(saved: number | null) {
  show(saved);
  choose(false);
  if (!box.open) box.showModal();
  play.focus();
}

export function show(saved: number | null) {
  day = saved;
  play.textContent = day === null ? "Play" : `Continue: day ${day}`;
  again.hidden = $(".welcome .replaces").hidden = day === null;
}

/** Which garden to start with, or back to the two ways in. */
function choose(on: boolean) {
  home.hidden = on;
  starts.hidden = !on;
  if (on) $("[data-start]").focus();
  else play.focus();
}
