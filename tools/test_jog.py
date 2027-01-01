"""Jog contract test: a jog starts from where the robot is, not where the app thinks.

The app used to keep its own position, which only jogs and Home updated. After a
voice job it was wrong, and since every jog sends all three axes, pressing "up"
could first drive the robot across the bed. With a tool in the soil that drags
it. Now the app reads the position the robot publishes (``R82`` on
``/uart_receive``), through the intent server's ``/status`` when there is one.

Run (no ROS, no robot, no LLM; needs the app's own packages):

    PYTHONPATH="src;src/growmate_voice" python tools/test_jog.py
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import threading
import time
import traceback
import types
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "src" / "growmate_voice")]
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")     # the app prints emoji

from fastapi.testclient import TestClient  # noqa: E402

import growmate_voice.app as app  # noqa: E402
from growmate_voice.ros2_publisher import ROS2Publisher  # noqa: E402


class FakePi:
    """Stands in for the intent server: says where the robot is, notes what it is sent."""

    def __init__(self, position, reply=None):
        self.position, self.sent, self.busy = position, [], False
        self.reply = reply or {"status": "success", "tts_text": "Done."}
        pi = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send({"ok": True, "position": pi.position, "verify_enabled": True, "task": {}, "busy": pi.busy})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                params = body["intents"][0]["params"]
                pi.sent.append((params["x"], params["y"], params["z"]))
                if pi.reply["status"] == "success":
                    pi.position = dict(params)      # it got there
                self._send(pi.reply)

            def log_message(self, *_):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/intent"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class FakeRobot:
    """The app's own ROS link, for when there is no intent server."""

    ros2_enabled = True

    def __init__(self, position):
        self._position, self.sent, self.moving = position, [], False

    def busy(self):
        return self.moving

    def position(self):
        return self._position

    def execute(self, commands):
        self.sent += commands
        return [types.SimpleNamespace(status="sent") for _ in commands]


@contextlib.contextmanager
def page(pi=None, robot=None, thinks=(0.0, 0.0, 0.0)):
    """The app, believing the robot is at ``thinks``."""
    state = app._STATE
    before = state.pi_url, state.robot, state.pos_x, state.pos_y, state.pos_z
    state.pi_url, state.robot = pi and pi.url, robot
    state.pos_x, state.pos_y, state.pos_z = thinks
    try:
        yield TestClient(app.app)
    finally:
        state.pi_url, state.robot, state.pos_x, state.pos_y, state.pos_z = before
        if pi:
            pi.close()


def jog(client, direction, step=100):
    return client.post("/api/jog", json={"dir": direction, "step": step}).json()


def test_jog_starts_where_a_voice_job_left_the_robot():
    pi = FakePi({"x": 2000.0, "y": 700.0, "z": -435.0})
    with page(pi) as client:
        answer = jog(client, "z+")
    assert pi.sent == [(2000.0, 700.0, -335.0)], pi.sent
    assert (answer["x"], answer["y"], answer["z"]) == (2000.0, 700.0, -335.0) and answer["ok"], answer


def test_only_the_pressed_axis_changes():
    for direction, want in {"x+": (2050.5, 700.25, -12.5), "x-": (1950.5, 700.25, -12.5), "y+": (2000.5, 750.25, -12.5),
                            "y-": (2000.5, 650.25, -12.5), "z-": (2000.5, 700.25, -62.5), "z+": (2000.5, 700.25, 0.0)}.items():
        pi = FakePi({"x": 2000.5, "y": 700.25, "z": -12.5})
        with page(pi, thinks=(5.0, 5.0, 0.0)) as client:
            jog(client, direction, 50)
        assert pi.sent == [want], (direction, pi.sent)


def test_no_position_means_no_command():
    for unknown in (None, {"x": 100.0, "y": None, "z": 0.0}):
        pi = FakePi(unknown)
        with page(pi) as client:
            answer = jog(client, "x+")
        assert pi.sent == [] and not answer["ok"], answer
        assert "home" in answer["tts_text"].lower(), answer


def test_a_moving_robot_is_not_jogged():
    """Mid-move, "one step from here" would be a step from a place it is only passing."""
    pi = FakePi({"x": 900.0, "y": 700.0, "z": -435.0})
    pi.busy = True      # AURA's own soil sweep, say, which no intent is waiting for
    with page(pi) as client:
        answer = jog(client, "x+")
    assert pi.sent == [] and not answer["ok"] and "moving" in answer["tts_text"], answer
    robot = FakeRobot({"x": 900.0, "y": 700.0, "z": -200.0})
    robot.moving = True
    with page(robot=robot) as client:
        answer = jog(client, "x+")
    assert robot.sent == [] and not answer["ok"] and "moving" in answer["tts_text"], answer


def test_a_server_that_is_gone_means_no_claim():
    pi = FakePi({"x": 1.0, "y": 1.0, "z": 0.0})
    pi.close()
    with page(types.SimpleNamespace(url=pi.url, close=lambda: None)) as client:
        answer = jog(client, "x+")
    assert answer["tts_text"] == app._PI_UNREACHABLE_TTS and not answer["ok"], answer


def test_busy_robot_keeps_its_real_position_on_screen():
    busy = {"status": "failure", "error": "busy", "tts_text": "I'm still working on the last command."}
    pi = FakePi({"x": 2000.0, "y": 700.0, "z": 0.0}, busy)
    with page(pi) as client:
        answer = jog(client, "x+")
    assert answer["tts_text"] == busy["tts_text"] and not answer["ok"], answer
    assert (answer["x"], answer["y"]) == (2000.0, 700.0), answer


def test_a_move_still_under_way_is_not_shown_as_finished():
    pi = FakePi({"x": 2000.0, "y": 700.0, "z": 0.0}, {"status": "running", "task_id": "1", "tts_text": "Moving."})
    with page(pi) as client:
        answer = jog(client, "x+", 500)
    assert pi.sent == [(2500.0, 700.0, 0.0)] and answer["ok"]
    assert answer["x"] == 2000.0, answer


def test_a_reading_just_outside_the_bed_is_pulled_in():
    pi = FakePi({"x": -0.4, "y": 2734.6, "z": 0.3})
    with page(pi) as client:
        jog(client, "x+")
    assert pi.sent == [(99.6, 2734.0, 0.0)], pi.sent


def test_the_position_follows_every_status_the_page_asks_for():
    pi = FakePi({"x": 1234.0, "y": 567.0, "z": -8.0})
    with page(pi) as client:
        client.get("/api/pi_status")
        now = app._position_dict()
    assert now == {"x": 1234, "y": 567, "z": -8}, now


def test_without_a_server_it_listens_to_the_robot():
    robot = FakeRobot({"x": 2000.0, "y": 700.0, "z": -435.0})
    with page(robot=robot) as client:
        answer = jog(client, "z+")
        assert robot.sent == ["M 2000 700 -335"], robot.sent
        assert answer["z"] == -435.0, answer     # not there until the robot says so
        robot._position = None
        answer = jog(client, "z+")
    assert robot.sent == ["M 2000 700 -335"] and not answer["ok"], answer


def test_with_no_robot_at_all_the_app_still_keeps_count():
    with contextlib.redirect_stdout(io.StringIO()), page(robot=ROS2Publisher(ros2_enabled=False)) as client:
        jog(client, "x+")
        answer = jog(client, "y+", 50)
    assert (answer["x"], answer["y"], answer["z"]) == (100.0, 50.0, 0.0) and answer["ok"], answer


def test_the_ros_link_reads_the_robots_own_reports():
    heard = {}

    class Node:
        def create_publisher(self, *_):
            return types.SimpleNamespace(publish=lambda msg: None)

        def create_subscription(self, kind, topic, callback, depth):
            heard[topic] = callback

        def destroy_node(self):
            pass

    rclpy = types.ModuleType("rclpy")
    rclpy.ok, rclpy.init, rclpy.create_node = lambda: True, lambda: None, lambda name: Node()
    rclpy.spin_once = lambda node, timeout_sec: time.sleep(timeout_sec)
    msgs = types.ModuleType("std_msgs.msg")
    msgs.String, msgs.Bool = type("String", (), {"data": ""}), type("Bool", (), {"data": False})
    fakes = {"rclpy": rclpy, "std_msgs": types.ModuleType("std_msgs"), "std_msgs.msg": msgs}
    before = {name: sys.modules.get(name) for name in fakes}
    sys.modules.update(fakes)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            robot = ROS2Publisher(ros2_enabled=True)
        say = lambda line: heard["uart_receive"](types.SimpleNamespace(data=line))  # noqa: E731
        assert robot.position() is None
        say("R82 X10.5 Y20.0")
        assert robot.position() is None      # no height yet
        for line in ("R82 Z-3.2", "R41 P59 V512", "R82 Xoops", "", "R82 Y21"):
            say(line)
        assert robot.position() == {"x": 10.5, "y": 21.0, "z": -3.2}, robot.position()
        for moving in (True, False):
            heard["busy_state"](types.SimpleNamespace(data=moving))
            assert robot.busy() is moving
        robot.shutdown()
    finally:
        for name, module in before.items():
            sys.modules.pop(name) if module is None else sys.modules.update({name: module})


def main() -> int:
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failures = 0
    for name, test in tests:
        try:
            test()
            print(f"  [PASS] {name}")
        except Exception as exc:
            failures += 1
            where = traceback.extract_tb(exc.__traceback__)[-1]
            print(f"  [FAIL] {name}: {type(exc).__name__}: {exc} ({Path(where.filename).name}:{where.lineno})")
    print(f"\nFailures: {failures}/{len(tests)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
