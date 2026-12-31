/** The behaviour tree's step names in plain words. */
import type { Step } from "./brain.ts";

export interface Line {
  text: string;
  /** A safety check, as opposed to something the robot does. */
  check: boolean;
}

type Rule = [head: string, text: (detail: string, step: Step) => string];

const CHECKS: Rule[] = [
  ["CheckAvailable", () => "The robot is ready"],
  ["CheckEstop", () => "Nobody has pressed stop"],
  ["CheckBounds", (d) => `${d || "That spot"} is inside the safe area`],
  ["CheckPlantFound", () => "That place is on the map"],
  ["CheckDry", (d, s) =>
    s.status === "success" ? `${d} is dry, so water it`
    : s.status === "failure" ? `${d} is wet enough, so leave it`
    : `Is ${d} dry?`],
];
const ACTIONS: Rule[] = [
  ["Resolve", (d) => `Find ${d} on the map`],
  ["EnsureTool", (d) => `Put on the ${d.replaceAll("_", " ")}`],
  ["StowTool", () => "Put the tool back"],
  ["MoveTo", (d) => (d ? `Go to ${d}` : "Go there")],
  ["Plunge.probe", () => "Lower the probe into the soil"],
  ["Raise.probe", () => "Lift the probe"],
  ["RecordSoil", () => "Read the soil"],
  ["ReadSensor", () => "Read the soil"],
  ["PumpOn", () => "Turn the water on"],
  ["Pulse", (d) => `Water for ${parseInt(d)} seconds`],
  ["PumpOff", () => "Turn the water off"],
  ["GoHome", () => "Go home"],
];
// Announcements, progress counters and logging: nothing the robot does.
const BOOKKEEPING = /^(BeginTask|EndTask|AnnouncePause|Step|Sense|Water|LogWatered|Skip|Respond|Summarise)/;

/** How to show a step, or null if it's only bookkeeping. */
export function describe(step: Step): Line | null {
  const [, head, detail = ""] = step.name.match(/^([^(]*)(?:\((.*)\))?$/) ?? [, step.name];
  for (const [rules, check] of [[CHECKS, true], [ACTIONS, false]] as const) {
    const rule = rules.find(([start]) => head!.startsWith(start));
    if (rule) return { text: rule[1](detail, step), check };
  }
  return BOOKKEEPING.test(step.name) ? null : { text: step.name, check: false };
}
