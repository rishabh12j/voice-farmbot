/** The visitor's garden, kept in their own browser, and links and files that carry one. */

const GARDEN = "growmate.garden.v1";
const PLACE = "growmate.place";
const STEPS = "growmate.steps";
const MARK = "#g="; // what comes after a # is never sent to a server
const LONGEST_LINK = 20_000;
const LONGEST_GARDEN = 60_000; // garden.py reads no more than this

function read(name: string): string | null {
  try {
    return localStorage.getItem(name);
  } catch {
    return null; // some browsers and settings don't allow it
  }
}
function write(name: string, value: string): boolean {
  try {
    localStorage.setItem(name, value);
    return true;
  } catch {
    return false;
  }
}

export const savedGarden = () => read(GARDEN);
/** False if this browser won't keep it. */
export const saveGarden = (garden: string) => write(GARDEN, garden);
export const lastPlace = () => read(PLACE);
export const savedSteps = () => read(STEPS) ?? steps;
export const saveSteps = (value: string) => void ((steps = value), write(STEPS, value));
let steps: string | null = null; // for browsers that won't keep it
/** Which day a saved garden is on, or null if that can't be read. */
export function dayOf(garden: string | null): number | null {
  try {
    const day = JSON.parse(garden ?? "").progress.day;
    return Number.isInteger(day) ? day : null;
  } catch {
    return null;
  }
}
export const savePlace = (place: string) => void write(PLACE, place);

/** Save the garden in the visitor's downloads. */
export function toFile(garden: string, name: string) {
  const link = Object.assign(document.createElement("a"), { download: name, href: URL.createObjectURL(new Blob([garden], { type: "application/json" })) });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000); // the browser needs it until the download has begun
}

/** What a file holds: "" if it's too big to be a garden. */
export const fromFile = async (file: File) => (file.size > LONGEST_GARDEN ? "" : file.text().catch(() => ""));

/** A link to this page that holds the whole garden. */
export async function toLink(garden: string): Promise<string> {
  const packed = await new Response(new Blob([garden]).stream().pipeThrough(new CompressionStream("deflate-raw"))).arrayBuffer();
  const text = btoa(String.fromCharCode(...new Uint8Array(packed)));
  return `${location.origin}${location.pathname}${MARK}${text.replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "")}`;
}

export const hasLink = () => location.hash.startsWith(MARK);

/** The garden in the page's address: null if there is none, "" if it can't be read. */
export async function fromLink(): Promise<string | null> {
  if (!hasLink()) return null;
  const text = location.hash.slice(MARK.length);
  history.replaceState(null, "", location.pathname + location.search); // so a reload carries on, not starts again
  if (text.length > LONGEST_LINK) return "";
  try {
    const packed = Uint8Array.from(atob(text.replaceAll("-", "+").replaceAll("_", "/")), (c) => c.charCodeAt(0));
    const parts = new Blob([packed]).stream().pipeThrough(new DecompressionStream("deflate-raw")).pipeThrough(new TextDecoderStream()).getReader();
    let garden = "";
    for (let part = await parts.read(); !part.done; part = await parts.read()) {
      garden += part.value;
      if (garden.length > LONGEST_GARDEN) {
        void parts.cancel(); // a small link can unpack to something huge
        return "";
      }
    }
    return garden;
  } catch {
    return "";
  }
}
