/** Listening to the visitor, and reading replies aloud. */

export const LONGEST_S = 10;
const RATE = 16_000; // what Whisper works in
const SILENCE = 0.005; // a muted microphone stays under this; a quiet voice doesn't

/** Something the visitor can put right, in words meant for them. */
export class VoiceProblem extends Error {}

const PROBLEMS: Record<string, string> = {
  NotAllowedError: "This page isn't allowed to use the microphone. You can allow it in your browser's settings for this site, or type your command instead.",
  NotFoundError: "I can't find a microphone. You can type your command instead.",
  NotReadableError: "Another app may be using the microphone. Close it and try again, or type your command instead.",
};
const CANT_RECORD = "This browser can't record sound here. You can type your command instead.";
const HEARD_NOTHING = "I didn't hear anything. Check that your microphone isn't muted, then try again.";

/**
 * Record until `done`, or for ten seconds. `cancel` throws the recording away.
 * Either way the microphone is let go. Gives back a WAV file, because browsers
 * record in different formats and every speech model reads WAV.
 */
export async function record(done: AbortSignal, cancel: AbortSignal, onListening: () => void): Promise<Blob> {
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) throw new VoiceProblem(CANT_RECORD);
  const stream = await navigator.mediaDevices
    .getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
    .catch((err) => {
      throw new VoiceProblem(PROBLEMS[err.name] ?? CANT_RECORD, { cause: err });
    });
  const letGo = () => stream.getTracks().forEach((track) => track.stop());
  cancel.addEventListener("abort", letGo);
  try {
    cancel.throwIfAborted();
    const recorder = new MediaRecorder(stream);
    const parts: Blob[] = [];
    recorder.ondataavailable = ({ data }) => parts.push(data);
    const ended = new Promise((resolve) => (recorder.onstop = resolve));
    const finish = () => recorder.state !== "inactive" && recorder.stop();
    done.addEventListener("abort", finish);
    recorder.start();
    onListening();
    const timer = setTimeout(finish, LONGEST_S * 1000);
    await ended; // also happens when the microphone is let go or unplugged
    clearTimeout(timer);
    cancel.throwIfAborted();
    return await toWav(new Blob(parts));
  } finally {
    letGo();
  }
}

async function toWav(clip: Blob): Promise<Blob> {
  const samples = await new OfflineAudioContext(1, 1, RATE)
    .decodeAudioData(await clip.arrayBuffer())
    .then((sound) => sound.getChannelData(0))
    .catch(() => new Float32Array()); // too short to hold any sound
  if (!samples.some((s) => Math.abs(s) > SILENCE)) throw new VoiceProblem(HEARD_NOTHING);

  const bytes = samples.length * 2;
  const wav = new DataView(new ArrayBuffer(44 + bytes));
  const word = (at: number, text: string) => [...text].forEach((c, i) => wav.setUint8(at + i, c.charCodeAt(0)));
  word(0, "RIFF");
  wav.setUint32(4, 36 + bytes, true);
  word(8, "WAVEfmt ");
  wav.setUint32(16, 16, true); // size of this block
  wav.setUint16(20, 1, true); // plain samples
  wav.setUint16(22, 1, true); // one channel
  wav.setUint32(24, RATE, true);
  wav.setUint32(28, RATE * 2, true); // bytes a second
  wav.setUint16(32, 2, true); // bytes a sample
  wav.setUint16(34, 16, true); // bits a sample
  word(36, "data");
  wav.setUint32(40, bytes, true);
  samples.forEach((s, i) => wav.setInt16(44 + i * 2, Math.max(-1, Math.min(1, s)) * 0x7fff, true));
  return new Blob([wav], { type: "audio/wav" });
}

// ---- Reading aloud ----

const synth: SpeechSynthesis | undefined = window.speechSynthesis;

/** Only a voice on this device: some browsers offer voices that send the text to their maker. */
function voice(): SpeechSynthesisVoice | undefined {
  const ours = (synth?.getVoices() ?? []).filter((v) => v.localService && /^en/i.test(v.lang));
  return ours.find((v) => v.default) ?? ours.find((v) => v.lang === navigator.language) ?? ours[0];
}

export const canSpeak = () => Boolean(voice());
export const onVoices = (changed: () => void) => synth?.addEventListener?.("voiceschanged", changed);

export function speak(text: string, volume = 1) {
  const chosen = voice();
  if (!chosen) return;
  const words = Object.assign(new SpeechSynthesisUtterance(text), { voice: chosen, lang: chosen.lang, volume });
  if (!volume) words.rate = 10;
  synth!.speak(words);
}

/** iPhones only read aloud later if something was spoken during a tap. */
export const unlockSpeech = () => speak("a", 0);

export const hush = () => synth?.cancel();
