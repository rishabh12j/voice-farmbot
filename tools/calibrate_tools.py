#!/usr/bin/env python3
"""Jog-and-capture helper for FarmBot tool-bay positions.

Jog the EMPTY UTM onto each tool sitting in its bay (app d-pad,
keyboard_controller, or `ros2 topic pub /keyboard_topic ... 'M x y z'`), press
Enter here, and this grabs the live gantry position from the intent server's
``/status`` (the R82 position the bridge parses). At the end it prints:

  * the one-time ``T_n_0`` registration commands (publish each to write the tool
    into the active map), and
  * the ``farmbot.yaml`` ``tools:`` block to paste into config.

``--weeder-depth`` measures how low the weeder has to go instead: with the
weeder ON, jog it down until it just touches the soil, in three or more places.
It prints the ``weeding:`` block to paste. Until a greenhouse has one, the robot
refuses to clear weeds. This script only reads positions; it never moves the robot.

Stdlib only (urllib) so it runs with any python, venv or system.

Run on the Pi, with bringup + the intent server up and the gantry homed::

    python3 tools/calibrate_tools.py
    python3 tools/calibrate_tools.py --tools soil_sensor:2,watering_nozzle:1
    python3 tools/calibrate_tools.py --pi-url http://localhost:8000
    python3 tools/calibrate_tools.py --weeder-depth
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request


def _get_position(base_url: str):
    with urllib.request.urlopen(base_url + "/status", timeout=5) as r:
        body = json.load(r)
    return body.get("position")


# The weeder goes this far past the deepest place it touched the soil.
WEED_DEPTH_MM = 15.0
MIN_TOUCHES = 3
UNEVEN_MM = 30.0


def plunge_depth(touches):
    """(plunge_z, warning or None) from the heights where the weeder touched soil."""
    if len(touches) < MIN_TOUCHES:
        raise ValueError(f"need at least {MIN_TOUCHES} places, got {len(touches)}")
    spread = max(touches) - min(touches)
    warning = None
    if spread > UNEVEN_MM:
        warning = (f"The soil differs by {spread:.0f} mm between these places. In the "
                   f"highest one the weeder would go {spread + WEED_DEPTH_MM:.0f} mm deep. "
                   "Level the bed, or measure again.")
    return round(min(touches) - WEED_DEPTH_MM, 1), warning


def measure_weeder(base: str) -> int:
    print("Weeder depth. Put the WEEDER on, then jog it down until the tip just touches")
    print(f"the soil. Do this in at least {MIN_TOUCHES} places, away from plants.\n")
    touches = []
    while True:
        ans = input(f"  Place {len(touches) + 1}: touching the soil? Enter = record, d = done: ")
        if ans.strip().lower() == "d":
            break
        try:
            z = (_get_position(base) or {}).get("z")
        except Exception as exc:  # noqa: BLE001
            print(f"  ! couldn't read /status: {exc}")
            continue
        if z is None:
            print("  ! no position yet. Move the gantry once so it reports, then retry.")
            continue
        touches.append(float(z))
        print(f"  recorded z={z}   (raise the weeder before moving to the next place)")
    try:
        depth, warning = plunge_depth(touches)
    except ValueError as exc:
        print(f"Nothing to paste: {exc}.")
        return 1
    if warning:
        print(f"\n! {warning}")
    print("\n===== paste into this greenhouse's config =====")
    print(f"weeding:\n  plunge_z: {depth}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Capture FarmBot tool-bay positions")
    ap.add_argument("--pi-url", default="http://localhost:8000",
                    help="intent server base URL (default http://localhost:8000)")
    ap.add_argument("--tools",
                    default="watering_nozzle:1,soil_sensor:2,seeder:3,weeder:4",
                    help="comma list of name:index to calibrate")
    ap.add_argument("--weeder-depth", action="store_true",
                    help="measure how low the weeder has to go, instead of the tool bays")
    args = ap.parse_args(argv)

    base = args.pi_url.rstrip("/")
    if base.endswith("/intent"):
        base = base[: -len("/intent")]
    if args.weeder_depth:
        return measure_weeder(base)

    tools = []
    for item in args.tools.split(","):
        item = item.strip()
        if not item:
            continue
        name, _, idx = item.partition(":")
        tools.append((name.strip(), int(idx) if idx.strip() else len(tools) + 1))

    print("Tool-bay calibration — jog the EMPTY UTM onto each tool, then Enter.")
    print("Position is read from the intent server (R82). Ctrl-C to abort.\n")

    captured = []
    for name, idx in tools:
        print(f"--- {name} (T{idx}) ---")
        ans = input(f"  Jog onto {name}'s seated position, then Enter "
                    f"(s = skip): ").strip().lower()
        if ans == "s":
            print("  skipped\n")
            continue
        try:
            pos = _get_position(base)
        except Exception as exc:  # noqa: BLE001
            print(f"  ! couldn't read /status: {exc}\n")
            continue
        if not pos or pos.get("x") is None:
            print("  ! no position yet — move the gantry once so it reports, "
                  "then retry\n")
            continue
        x, y, z = pos["x"], pos["y"], pos["z"]
        print(f"  captured  x={x}  y={y}  z={z}")
        rd_raw = input("  release_dir (1=-x  2=+x  3=-y  4=+y): ").strip()
        try:
            rd = int(rd_raw)
            if rd not in (1, 2, 3, 4):
                raise ValueError
        except ValueError:
            print("  ! invalid release_dir, defaulting to 1")
            rd = 1
        captured.append((name, idx, x, y, z, rd))
        print()

    if not captured:
        print("Nothing captured.")
        return 0

    print("\n===== register (publish each line on the Pi) =====")
    for name, idx, x, y, z, rd in captured:
        print("ros2 topic pub --once /keyboard_topic std_msgs/msg/String "
              f"\"{{data: 'T_{idx}_0 {name} {x} {y} {z} {rd}'}}\"")

    print("\n===== farmbot.yaml  tools:  block =====")
    print("tools:")
    for name, idx, x, y, z, rd in captured:
        print(f"  {name}: {{index: {idx}, x: {x}, y: {y}, z: {z}, release_dir: {rd}}}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
