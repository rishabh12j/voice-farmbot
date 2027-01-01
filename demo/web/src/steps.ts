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
  ["CheckBounds", (d) => `${/[a-z]/i.test(d) ? d : "That spot"} is inside the safe area`],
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
  ["MoveTo.tray", () => "Go to the seed tray"],
  ["Plunge.tray", () => "Lower the needle into the seeds"],
  ["Raise.tray", () => "Lift the needle"],
  ["MoveTo.spot", () => "Go to the free spot"],
  ["Plunge.sow", () => "Lower the seed into the soil"],
  ["Raise.sow", () => "Lift the needle"],
  ["SuctionOn", () => "Turn the suction on, to hold a seed"],
  ["SuctionOff", () => "Turn the suction off, to let it go"],
  ["AddPlant", () => "Put it on the map"],
  ["MoveTo", (d) => (d ? `Go to ${d}` : "Go there")],
  ["Plunge.probe", () => "Lower the probe into the soil"],
  ["Raise.probe", () => "Lift the probe"],
  ["OverWeed", () => "Go over the weed"],
  ["Plunge", () => "Lower the weeder into the soil"],
  ["Raise.first", () => "Lift the tool clear first"],
  ["Raise", () => "Lift the weeder"],
  ["RecordSoil", () => "Read the soil"],
  ["ReadSensor", () => "Read the soil"],
  ["PumpOn", () => "Turn the water on"],
  ["Pulse", (d) => `Water for ${parseInt(d)} seconds`],
  ["PumpOff", () => "Turn the water off"],
  ["GoHome", () => "Go home"],
  ["TakePhoto", () => "Take the photo"],
  ["Panorama", () => "Cross the bed, taking photos"],
  ["CheckMoisture", () => "Read the soil beside every plant"],
];
// Announcements, progress counters and logging: nothing the robot does.
const BOOKKEEPING = /^(BeginTask|EndTask|AnnouncePause|Step|Sense|Water|Weed\(|Log|Skip|Respond|Summarise|NotStopped|Gave up)/;
// Only worth showing when it was needed: turning the suction off after something went wrong.
const JUST_IN_CASE = /^SuctionOff\.after/;

/** How to show a step, or null if it's only bookkeeping. */
export function describe(step: Step): Line | null {
  if (JUST_IN_CASE.test(step.name) && (step.status === "waiting" || step.status === "skipped")) return null;
  const [, head, detail = ""] = step.name.match(/^([^(]*)(?:\((.*)\))?$/) ?? [, step.name];
  for (const [rules, check] of [[CHECKS, true], [ACTIONS, false]] as const) {
    const rule = rules.find(([start]) => head!.startsWith(start));
    if (rule) return { text: rule[1](detail, step), check };
  }
  return BOOKKEEPING.test(step.name) ? null : { text: step.name, check: false };
}
