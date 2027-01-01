"""Run the whole demo on this computer, AI included. Nothing leaves it.

    venv-demo/Scripts/python demo/tools/run_local.py      (or double-click demo/run_local.cmd)

The published page asks a Cloudflare Worker to turn speech into text, text into
a job, and gardening questions into answers. Here faster-whisper and gemma3:4b in
Ollama do that instead, with the Worker's own prompts. Needs demo/requirements-local.txt and a built page
(``npm run build`` in demo/web).
"""

from __future__ import annotations

import io
import json
import sys
import threading
import time
import urllib.request
import wave
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Dict, Optional

DEMO = Path(__file__).resolve().parents[1]
DIST = DEMO / "web" / "dist"
PROMPT = DEMO / "worker" / "src" / "prompt.gen.json"
ANSWER_PROMPT = DEMO / "worker" / "src" / "answer.json"
PORT = 4175
MODEL = "gemma3:4b"
OLLAMA = "http://localhost:11434/api/chat"
WINDOW = 8192       # tokens. Ollama's usual 4096 is too small for the prompt: it would drop half of it
HINT = ("Commands for a garden robot: sow three basil, water the tomatoes, clear the weeds. "
        "Plants: basil, lettuce, marigold, pepper, scallion, spearmint, tomato.")
MAX_BODY = 1024 * 1024


def listener() -> Callable[[bytes], str]:
    """Speech to text, for the 16 kHz WAV clips the page sends."""
    import numpy as np
    from faster_whisper import WhisperModel

    whisper = WhisperModel("base.en", device="cpu", compute_type="int8")
    one_at_a_time = threading.Lock()

    def transcribe(body: bytes) -> str:
        with wave.open(io.BytesIO(body)) as clip:
            sound = np.frombuffer(clip.readframes(clip.getnframes()), np.int16).astype(np.float32) / 32768
        with one_at_a_time:
            parts, _ = whisper.transcribe(sound, language="en", vad_filter=True, initial_prompt=HINT)
            return " ".join(part.text.strip() for part in parts).strip()

    return transcribe


def ask_ollama(text: str, keep: str = "2h", model: str = MODEL) -> str:
    """The job in ``text``, as the model wrote it. ``keep`` is how long the
    model stays loaded: loading takes longer than the page waits for an answer."""
    return _chat(PROMPT, [{"role": "user", "content": text}], keep, model, 0.1, 400, format="json")


def answer_question(text: str, before: Optional[dict] = None, keep: str = "2h", model: str = MODEL) -> str:
    """A gardening question's answer. ``before`` is the last {question, answer}."""
    earlier = [{"role": "user", "content": before["question"]},
               {"role": "assistant", "content": before["answer"]}] if before else []
    return _chat(ANSWER_PROMPT, [*earlier, {"role": "user", "content": text}], keep, model, 0.2, 180).strip()


def _chat(prompt: Path, messages: list, keep: str, model: str, temperature: float, longest: int, **more) -> str:
    system = {"role": "system", "content": json.loads(prompt.read_text(encoding="utf8"))["prompt"]}
    body = {"model": model, "stream": False, "keep_alive": keep, **more,
            "options": {"temperature": temperature, "num_predict": longest, "num_ctx": WINDOW},
            "messages": [system, *messages]}
    request = urllib.request.Request(OLLAMA, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=180) as reply:
        return json.load(reply)["message"]["content"]


def classify(body: bytes) -> str:
    return ask_ollama(json.loads(body)["text"])


def answer(body: bytes) -> str:
    asked = json.loads(body)
    return answer_question(asked["text"], asked.get("before"))


class Page(SimpleHTTPRequestHandler):
    """The built page, and the Worker's calls."""

    protocol_version = "HTTP/1.1"
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".mjs": "text/javascript",
                      ".wasm": "application/wasm", ".webp": "image/webp"}
    answers: Dict[str, Callable[[bytes], str]] = {}

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        answer = self.answers.get(self.path)
        if not answer or not 0 < size <= MAX_BODY:
            self.close_connection = True  # the body is left unread
            return self.reply(400 if answer else 404, {"error": "bad_request"})
        body = self.rfile.read(size)
        if self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            return self.reply(403, {"error": "forbidden"})
        began = time.time()
        try:
            text = answer(body)
        except Exception as err:  # the page explains it, and offers the examples
            print(f"  {self.path} failed: {err}", flush=True)
            return self.reply(503, {"error": "ai_unavailable"})
        print(f"  {self.path} {time.time() - began:.1f} s", flush=True)
        self.reply(200, {"text": text})

    def reply(self, code: int, what: dict):
        data = json.dumps(what).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")  # so a rebuilt page shows at once
        super().end_headers()

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows, True would let two copies share the port

    def handle_error(self, *args):
        pass  # browsers drop connections all the time


def serve(port: int, answers: Dict[str, Callable[[bytes], str]], folder: Path = DIST) -> Server:
    handler = type("LocalPage", (Page,), {"answers": answers})
    return Server(("127.0.0.1", port), partial(handler, directory=str(folder)))


def main() -> int:
    if not (DIST / "index.html").exists():
        print("The page isn't built yet. Run `npm run build` in demo/web first.")
        return 1
    try:
        server = serve(PORT, answers := {})
    except OSError:
        print(f"Port {PORT} is in use. The demo may already be running: http://localhost:{PORT}")
        return 1
    print("Loading speech to text...", flush=True)
    answers.update({"/api/transcribe": listener(), "/api/classify": classify, "/api/answer": answer})
    print(f"Loading {MODEL} (up to a minute the first time)...", flush=True)
    try:
        ask_ollama("turn on the lights")
    except Exception as err:
        print(f"  Ollama didn't answer ({err}). Only the examples will work until it does.")
    address = f"http://localhost:{PORT}"
    print(f"\nReady: {address}\nKeep this window open. Press Ctrl+C here to stop.\n", flush=True)
    if "--no-browser" not in sys.argv:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
