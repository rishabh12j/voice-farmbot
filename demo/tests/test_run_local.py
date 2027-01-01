"""The local runner must answer the page the way the Worker does.

    python demo/tests/test_run_local.py
"""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
from pathlib import Path

from _harness import run_tests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import run_local  # noqa: E402


def broken(body):
    raise RuntimeError("no model")


def call(method, path, body=None, headers=None):
    answers = {"/api/transcribe": lambda body: f"{len(body)} bytes", "/api/classify": lambda body: json.loads(body)["text"].upper(),
               "/api/broken": broken}
    with tempfile.TemporaryDirectory() as folder:
        Path(folder, "index.html").write_text("the page")
        Path(folder, "x.wasm").write_bytes(b"wasm")
        server = run_local.serve(0, answers, Path(folder))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            port = server.server_address[1]
            link = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            link.request(method, path, body, {"Origin": f"http://127.0.0.1:{port}", **(headers or {})})
            reply = link.getresponse()
            return reply.status, reply.getheader("Content-Type"), reply.read()
        finally:
            server.shutdown()
            server.server_close()


def test_serves_the_page():
    assert call("GET", "/")[::2] == (200, b"the page")
    assert call("GET", "/x.wasm")[1] == "application/wasm"


def test_answers_in_the_shape_the_page_reads():
    status, kind, body = call("POST", "/api/transcribe", b"x" * 320_000)
    assert (status, kind, json.loads(body)) == (200, "application/json", {"text": "320000 bytes"})
    assert json.loads(call("POST", "/api/classify", b'{"text": "hi"}')[2]) == {"text": "HI"}


def test_trouble_is_the_error_the_page_explains():
    status, _, body = call("POST", "/api/broken", b"x")
    assert (status, json.loads(body)) == (503, {"error": "ai_unavailable"})


def test_other_sites_and_bad_requests_are_refused():
    assert call("POST", "/api/classify", b'{"text": "hi"}', {"Origin": "https://evil.example"})[0] == 403
    assert call("POST", "/api/nope", b"x")[0] == 404
    assert call("POST", "/api/transcribe", b"")[0] == 400


def test_two_copies_cannot_share_a_port():
    first = run_local.serve(0, {})
    try:
        run_local.serve(first.server_address[1], {}).server_close()
    except OSError:
        return
    finally:
        first.server_close()
    raise AssertionError("a second copy started on the same port")


if __name__ == "__main__":
    sys.exit(run_tests(globals()))
