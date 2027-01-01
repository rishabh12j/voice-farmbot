"""The prompt has to fit in the window the local model is asked for.

Ollama's default window is 4096 tokens. When a prompt is longer it drops half
of it without saying so, rules and all: "water everything" then comes back as
`water` with no plant (found 2027-01). The prompt alone is close to that, and
the app's memory section takes it over.

Run:  PYTHONPATH="src;src/growmate_voice" python tools/test_prompt_room.py
"""

from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "src" / "growmate_voice")]

from growmate_voice.ai_core import AICore  # noqa: E402

CHARS_PER_TOKEN = 3.5       # measured 3.78 for this prompt on gemma3; lower is the careful side
SPECIES = [f"Plant_kind_{i}" for i in range(30)]
CARE = {s: {"count": 12, "need_water": 9, "last_watered_human": "three days ago", "last_soil": 512} for s in SPECIES}


def main() -> int:
    asked = []

    class Ollama(BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            data = json.dumps({"message": {"content": '{"intents": []}'}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    core = AICore(str(REPO / "src/growmate_voice/config/farmbot.yaml"),
                  ollama_url=f"http://127.0.0.1:{server.server_port}")
    core._classify("water everything", live_plants=SPECIES,
                   memory={"last_command": {"action": "water", "target": "basil", "ts": time.time()}, "care": CARE})
    server.shutdown()

    sent = asked[0]
    needs = sum(len(m["content"]) for m in sent["messages"]) / CHARS_PER_TOKEN + sent["options"]["num_predict"]
    window = sent["options"].get("num_ctx", 4096)
    ok = window >= needs
    print(f"  [{'PASS' if ok else 'FAIL'}] a garden of {len(SPECIES)} kinds needs about {needs:.0f} tokens; asked for {window}")
    print(f"\nFailures: {int(not ok)}/1")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
