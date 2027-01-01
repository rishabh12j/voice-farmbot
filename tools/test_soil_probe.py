"""Soil-probe depth contract test.

The soil probe was calibrated in the ground (gh1: probe at z=-435), but the
trees read it at z=0, the top of travel. Up there it reads air, which is above
``dry_above``, so ``water_smart`` would call every plant dry. ``soil.probe_z``
makes the trees lower the probe before each reading and raise it afterwards.

The setting is OFF unless a config defines it, and with it off the trees must be
exactly what the thesis evaluation ran (on gh1.yaml). Only the simulation's
default config, farmbot.yaml, has it on.

Run (no ROS, no robot, no LLM):

    PYTHONPATH=src python tools/test_soil_probe.py
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

_STATE = Path(tempfile.mkdtemp(prefix="growmate_probe_"))
shutil.copy(REPO / "tools" / "maps" / "gh1.yaml", _STATE / "active_map.yaml")
os.environ["FARMBOT_STATE_DIR"] = str(_STATE)

from growmate_pi.bt.action_nodes import EnsureTool, MoveTo, ReadSensor, RecordSoil  # noqa: E402
from growmate_pi.bt.builder import build_tree  # noqa: E402
from growmate_pi.bt.condition_nodes import CheckBounds  # noqa: E402
from growmate_pi.bt.executor import execute_tree, read_tts_text  # noqa: E402
from growmate_pi.farmbot_ros2_bridge import FarmBotROS2Bridge  # noqa: E402
from growmate_pi.garden_config import GardenConfig  # noqa: E402
from growmate_pi.intent_server import find_plants_by_species  # noqa: E402
from growmate_pi.schemas import Intent  # noqa: E402

GH1 = REPO / "src" / "growmate_pi" / "config" / "gh1.yaml"


def garden(**soil) -> GardenConfig:
    """gh1.yaml with extra ``soil:`` settings."""
    data = yaml.safe_load(GH1.read_text(encoding="utf-8"))
    data["soil"].update(soil)
    path = _STATE / f"cfg_{len(list(_STATE.glob('cfg_*')))}.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return GardenConfig(path)


def leaves(g: GardenConfig, action: str, target=None):
    root = build_tree(FarmBotROS2Bridge(ros2_enabled=False), g,
                      [Intent(action=action, target=target)])
    return [n for n in root.iterate() if not n.children]


def sensing_path(nodes):
    """(x, y, z) of each move and "READ" for each reading, up to the last one's
    raise. The watering pass that follows the second tool change is dropped."""
    out, tools = [], 0
    for n in nodes:
        if isinstance(n, EnsureTool):
            tools += 1
            if tools == 2:
                break
        elif isinstance(n, MoveTo):
            out.append(n._static)
        elif isinstance(n, (RecordSoil, ReadSensor)):
            out.append("READ")
    return out


def unguarded(nodes):
    """MoveTo leaves with no CheckBounds on the same coordinates since the
    previous move."""
    bad, seen = [], set()
    for n in nodes:
        if isinstance(n, CheckBounds):
            seen.add(n._static)
        elif isinstance(n, MoveTo):
            if n._static not in seen:
                bad.append(n.name)
            seen = set()
    return bad


def main() -> int:
    failures = 0

    def check(label: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f": {detail}" if detail and not ok else ""))
        failures += not ok

    marigolds = [(float(p["x"]), float(p["y"])) for p in find_plants_by_species("marigold")]
    x0, y0 = marigolds[0]

    print("\n=== Off by default ===")
    off = GardenConfig(GH1)
    check("gh1.yaml has no probe depth", off.soil_probe() is None)
    check("gh2's config has none either", GardenConfig(GH1.with_name("farmbotdev.yaml")).soil_probe() is None)
    check("the simulation's default config has one",
          GardenConfig(GH1.with_name("farmbot.yaml")).soil_probe() == (-435.0, 100.0))
    check("water_smart reads at the top of travel, as evaluated",
          sensing_path(leaves(off, "water_smart", "marigold"))
          == [s for x, y in marigolds for s in ((x, y, 0.0), "READ")])
    check("check_sensor is unchanged",
          sensing_path(leaves(off, "check_sensor", "marigold")) == [(x0, y0, 0.0), "READ"])

    print("\n=== On: lower, read, raise ===")
    on = garden(probe_z=-435, probe_offset_mm=100)
    check("depth and offset are read from the config", on.soil_probe() == (-435.0, 100.0))
    check("offset defaults to 0", garden(probe_z=-435).soil_probe() == (-435.0, 0.0))

    def dip(x, y):
        return [(x + 100, y, 0.0), (x + 100, y, -435.0), "READ", (x + 100, y, 0.0)]

    path = sensing_path(leaves(on, "water_smart", "marigold"))
    check("water_smart dips beside every plant",
          path == [s for x, y in marigolds for s in dip(x, y)], str(path[:5]))
    path = sensing_path(leaves(on, "check_sensor", "marigold"))
    check("check_sensor dips beside the plant", path == dip(x0, y0), str(path))
    path = sensing_path(leaves(on, "check_sensor", "bed 2"))
    check("check_sensor dips at a named place", path == dip(0.0, 1400.0), str(path))

    for action, target in (("water_smart", None), ("water_smart", "marigold"),
                           ("check_sensor", "marigold"), ("check_sensor", "bed 2")):
        nodes = leaves(on, action, target)
        moves = sum(isinstance(n, MoveTo) for n in nodes)
        bad = unguarded(nodes)
        check(f"{action}({target}): all {moves} moves are bounds-checked", moves > 0 and not bad, str(bad[:3]))

    # With no plant named, "here" is wherever the tool change left the gantry:
    # the tool rack. Never lower the probe there.
    bridge = FarmBotROS2Bridge(ros2_enabled=False)
    with contextlib.redirect_stdout(io.StringIO()):
        result = execute_tree(build_tree(bridge, on, [Intent(action="check_sensor")]))
        said = read_tts_text()
    check("no plant named: asks which one and stays still",
          result.status == "success" and not bridge.command_log and "which plant" in said.lower(),
          f"{result.status} {[r.command for r in bridge.command_log]} {said!r}")

    print("\n=== A depth outside the workspace is refused ===")
    bridge = FarmBotROS2Bridge(ros2_enabled=False)
    with contextlib.redirect_stdout(io.StringIO()):
        result = execute_tree(build_tree(bridge, garden(probe_z=-600), [Intent(action="water_smart", target="marigold")]))
    sent = [r.command for r in bridge.command_log]
    failed = [n.name for n in result.node_results if n.status == "failure"]
    check("stops at the bounds check",
          result.status == "failure" and bool(failed) and failed[0].startswith("CheckBounds"), str(failed))
    check("the bad depth is never sent", bool(sent) and not any(c.endswith("-600.0") for c in sent), str(sent))

    print(f"\nFailures: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_STATE, ignore_errors=True)
    sys.exit(code)
