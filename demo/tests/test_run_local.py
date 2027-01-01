"""The local runner must answer the page the way the Worker does.

    python demo/tests/test_run_local.py
"""

from __future__ import annotations

import http.client
import io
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


def test_the_whole_prompt_fits():
    """Past its window Ollama drops half the prompt without saying so."""
    sent, real = [], run_local.urllib.request.urlopen

    def fake(request, timeout):
        sent.append(json.loads(request.data))
        return io.BytesIO(b'{"message": {"content": "{}"}}')

    run_local.urllib.request.urlopen = fake
    try:
        run_local.ask_ollama("water everything")
    finally:
        run_local.urllib.request.urlopen = real
    options, letters = sent[0]["options"], sum(len(m["content"]) for m in sent[0]["messages"])
    assert options.get("num_ctx", 4096) >= letters / 3.5 + options["num_predict"], (options, letters)


def test_questions_go_out_with_the_one_before():
    sent, real = [], run_local.urllib.request.urlopen

    def fake(request, timeout):
        sent.append(json.loads(request.data))
        return io.BytesIO(b'{"message": {"content": " Every few days. "}}')

    run_local.urllib.request.urlopen = fake
    try:
        before = {"question": "How often should I water basil?", "answer": "Every day or two."}
        assert run_local.answer(json.dumps({"text": "and in winter?", "before": before}).encode()) == "Every few days."
        run_local.answer(b'{"text": "why?"}')
    finally:
        run_local.urllib.request.urlopen = real
    assert [m["role"] for m in sent[0]["messages"]] == ["system", "user", "assistant", "user"]
    assert sent[0]["messages"][2]["content"] == "Every day or two."
    assert [m["role"] for m in sent[1]["messages"]] == ["system", "user"]
    # Another window would make Ollama load the model again, which takes longer than the page waits.
    assert sent[0]["options"]["num_ctx"] == run_local.WINDOW and "format" not in sent[0]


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
