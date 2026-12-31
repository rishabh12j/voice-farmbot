"""Let ``tools/evaluate_v2.py`` score the demo's hosted model.

The evaluator talks to Ollama. This pretends to be Ollama and passes each
utterance to the Worker's ``/api/classify``, so what gets scored is exactly
what a visitor gets: the Worker's prompt, model and settings. The evaluator's
own prompt is dropped.

    npx wrangler dev                                    # in demo/worker
    python demo/tools/hosted_ollama_shim.py             # port 11500
    GROWMATE_OLLAMA_URL=http://localhost:11500 python tools/evaluate_v2.py ...

It stays under the Worker's 20 requests a minute, and stops at the first AI
error so a used-up daily allowance can't be scored as wrong answers.
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

_GAP_S = 3.2


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--worker", default="http://localhost:8787")
    ap.add_argument("--port", type=int, default=11500)
    args = ap.parse_args()
    last = [0.0]

    class Shim(BaseHTTPRequestHandler):
        def _reply(self, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # /api/tags: the evaluator looks for its model's name
            self._reply({"models": [{"name": "gemma3:4b (hosted stand-in)"}]})

        def do_POST(self):  # /api/chat
            asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            text = asked["messages"][-1]["content"]
            time.sleep(max(0.0, last[0] + _GAP_S - time.monotonic()))
            last[0] = time.monotonic()
            request = urllib.request.Request(
                f"{args.worker}/api/classify", json.dumps({"text": text}).encode(),
                {"Content-Type": "application/json", "Origin": args.worker})
            try:
                with urllib.request.urlopen(request, timeout=55) as response:
                    content = json.loads(response.read())["text"]
            except (urllib.error.URLError, TimeoutError) as exc:
                print(f"STOPPING: the Worker failed ({exc}). Discard this run from here on.", flush=True)
                os._exit(1)
            print(f"{time.monotonic() - last[0]:5.1f} s  {text[:60]}", flush=True)
            self._reply({"message": {"role": "assistant", "content": content}, "done": True})

        def log_message(self, *_):
            pass

    print(f"Ollama stand-in on http://localhost:{args.port} -> {args.worker}", flush=True)
    HTTPServer(("127.0.0.1", args.port), Shim).serve_forever()


if __name__ == "__main__":
    main()
