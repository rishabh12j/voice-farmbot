"""Intent JSON -> py_trees tree.

The builder is the V2 equivalent of ``AICore._intent_to_tree`` from the legacy
``growmate_voice`` package: it owns the deterministic mapping from a flat
action string to a structurally correct subtree, with safety conditions
inserted up-front.

The research-claim contract (CLAUDE.md §6 rule 2) lives here. Adding an
action without the right preceding ``CheckAvailable`` / ``CheckBounds`` /
``CheckPlantFound`` is a research-claim violation, not a typo.
"""

from __future__ import annotations

import math
import re
import time as _time
import uuid as _uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

import py_trees

from growmate_pi.farmbot_ros2_bridge import FarmBotROS2Bridge
from growmate_pi.garden_config import GardenConfig
from growmate_pi.schemas import Intent

from growmate_pi.bt.action_nodes import (
    CheckDry,
    CheckEstop,
    EmergencyStop,
    EnsureTool,
    HOME_TIMEOUT_S,
    LogPlantEvent,
    MOVE_TIMEOUT_S,
    MoveTo,
    NoteSkip,
    PUMP_TIMEOUT_S,
    PublishCmd,
    ReadSensor,
    RecordSoil,
    Respond,
    StepNotify,
    StowTool,
    SummariseSmart,
    TaskBoundary,
    Wait,
)
from growmate_pi.bt.condition_nodes import (
    CheckAvailable,
    CheckBounds,
    CheckPlantFound,
    ResolveTarget,
)


# Seconds the multi-plant trees wait after task_state.start() before the
# first MoveTo. Long enough for the browser TTS to speak "Watering 3
# marigolds." before the gantry begins moving. Tick-aware Wait so an
# estop during this window still halts within one tick.
_ANNOUNCE_PAUSE_S = 2.5

# Bed-scan grid (scan_bed). Step ~= camera FOV at the calibration height so the
# whole bed is covered; SCAN_Z MUST match the I_0 calibration height or the
# pixel->mm scale won't hold. Slow (small FOV) — a one-time setup; cap the extent
# via SCAN_MAX_*_MM for quick/partial runs.
SCAN_STEP_MM = 160.0
SCAN_Z = -250.0
SCAN_DWELL_S = 2.0       # let detection finish at a static spot before moving on
SCAN_MAX_X_MM: Optional[float] = None
SCAN_MAX_Y_MM: Optional[float] = None

# The most seeds of one kind sown in one go. Each takes its own trip to the tray.
MOST_SEEDS = 6
MOST_SEEDS_IN_ALL = 12       # in one request. At full travel 16 took the half hour a job may last


def _seq(name: str, *children) -> py_trees.composites.Sequence:
    s = py_trees.composites.Sequence(name=name, memory=True)
    s.add_children(list(children))
    return s


def _safety_and_target(
    bridge: FarmBotROS2Bridge,
    garden: GardenConfig,
    target: Optional[str],
):
    """Standard safety + resolution prefix used by plant-targeted intents."""
    return [
        CheckAvailable(bridge),
        ResolveTarget(garden, target),
        CheckPlantFound(),
        CheckBounds(garden),
    ]


def _target_resolvable(garden: GardenConfig, target: str) -> bool:
    """True if ``target`` resolves the way ``_move_to_named_target`` will.

    Mirrors that function's resolution order exactly — live active_map first,
    config second — so a caller can decide to refuse *before* committing to a
    tool change or any motion, and can never refuse a target the move would
    have found. Keep the two in step: if the resolution order changes there, it
    changes here.
    """
    from growmate_pi.intent_server import find_plants_by_species

    if find_plants_by_species(target):
        return True
    return garden.resolve_target(target) is not None


def _refuse_unknown_target(label: str, target: str) -> py_trees.behaviour.Behaviour:
    """Clean refusal for a target that resolves to nothing.

    Q-design, same as ``_tree_water``: an unknown place is a user-vocabulary
    problem, not a robot malfunction. SUCCESS + a spoken "I don't see any X",
    never a tree FAILURE and never a fallback coordinate.
    """
    return _seq(
        f"{label} {target} (no match)",
        Respond(f"I don't see any {target} in this garden. "
                "Tell me a different plant."),
    )


def _move_to_named_target(
    bridge: FarmBotROS2Bridge,
    garden: GardenConfig,
    target: str,
) -> List[py_trees.behaviour.Behaviour]:
    """Guarded nodes to move to a NAMED target — position from the live
    active_map FIRST (authoritative, same source as water/move), config only
    for named non-plant locations. Shared by photo and check_sensor so every
    plant-targeting move uses one source of plant truth; the config
    garden.plants positions are a stale snapshot and must not drive motion.

    On a known map plant: CheckBounds+MoveTo on the map's explicit coords.
    Otherwise: the config ResolveTarget path (a named location, or — for an
    unknown target — a ResolveTarget that fails so CheckPlantFound aborts the
    tree cleanly, preserving photo/check_sensor's prior behaviour).
    """
    from growmate_pi.intent_server import find_plants_by_species

    matches = find_plants_by_species(target)
    if matches:
        p = matches[0]
        px, py, pz = float(p["x"]), float(p["y"]), 0.0
        return [
            CheckBounds(garden, x=px, y=py, z=pz),
            MoveTo(bridge, x=px, y=py, z=pz, verify=True,
                   timeout_s=MOVE_TIMEOUT_S, check_mm=garden.position_verify_mm()),
        ]
    return [
        ResolveTarget(garden, target),
        CheckPlantFound(),
        CheckBounds(garden),
        MoveTo(bridge, verify=True, timeout_s=MOVE_TIMEOUT_S,
               check_mm=garden.position_verify_mm()),
    ]


def _named_target_xy(garden: GardenConfig, target: str) -> Tuple[float, float]:
    """(x, y) of a target ``_target_resolvable`` has already accepted, from the
    same sources in the same order as ``_move_to_named_target``."""
    from growmate_pi.intent_server import find_plants_by_species

    matches = find_plants_by_species(target)
    if matches:
        return float(matches[0]["x"]), float(matches[0]["y"])
    place = garden.resolve_target(target)
    return float(place.x), float(place.y)


def _guarded_move(bridge: FarmBotROS2Bridge, garden: GardenConfig, x: float,
                  y: float, z: float, name: str) -> List[py_trees.behaviour.Behaviour]:
    """One verified move and the bounds check that belongs to it."""
    return [
        CheckBounds(garden, x=x, y=y, z=z, name=f"CheckBounds.{name}"),
        MoveTo(bridge, x=x, y=y, z=z, verify=True, timeout_s=MOVE_TIMEOUT_S,
               name=name, check_mm=garden.position_verify_mm()),
    ]


def _dip_probe(
    bridge: FarmBotROS2Bridge,
    garden: GardenConfig,
    x: float,
    y: float,
    label: str,
    read: py_trees.behaviour.Behaviour,
) -> List[py_trees.behaviour.Behaviour]:
    """Travel beside (x, y), lower the soil probe, ``read``, raise it again.

    Only for gardens that set ``soil.probe_z``. Each of the three moves has its
    own CheckBounds, so a bad depth or offset fails closed. The lower and raise
    names reuse the weeder's ``Plunge``/``Raise`` prefixes so a failure is
    spoken the same way.
    """
    probe_z, offset_x = garden.soil_probe()
    px = x + offset_x
    return [
        *_guarded_move(bridge, garden, px, y, 0.0, f"MoveTo.sense({label})"),
        *_guarded_move(bridge, garden, px, y, probe_z, f"Plunge.probe({label})"),
        read,
        *_guarded_move(bridge, garden, px, y, 0.0, f"Raise.probe({label})"),
    ]


# ---------- Per-action subtree builders ---------------------------------------


def _tree_move(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    # Explicit coordinate move (jog from Windows app — absolute coords already
    # computed client-side). The Pi does NOT trust the client's clamping: the
    # stress test showed an out-of-bounds M command published unguarded here,
    # so the safety prefix now includes an explicit-coords CheckBounds.
    if "x" in (intent.params or {}):
        x = float(intent.params["x"])
        y = float(intent.params.get("y", 0))
        z = float(intent.params.get("z", 0))
        return _seq(
            f"Move to ({x:.0f}, {y:.0f}, {z:.0f})",
            CheckAvailable(bridge),
            CheckBounds(garden, x=x, y=y, z=z),
            MoveTo(bridge, x=x, y=y, z=z, verify=True, timeout_s=MOVE_TIMEOUT_S,
                   check_mm=garden.position_verify_mm()),
            Respond(intent.response),
        )
    # Named target move. Resolution order (single source of plant truth):
    #   1. the live active_map — where the plant ACTUALLY is (same source as
    #      _tree_water). This is authoritative; the config plant positions are
    #      a frozen snapshot that calibrate.py never refreshes, so they must
    #      not drive motion.
    #   2. the config, ONLY for named non-plant LOCATIONS (e.g. "home", a
    #      named corner) that live in config and aren't in the plant map.
    #   3. neither -> clean refusal (success + spoken), like _tree_water: an
    #      unknown place is a user-vocabulary issue, not a robot malfunction.
    target = (intent.target or "").strip()
    if not target:
        return _seq(
            "Move (no target)",
            Respond("I need to know where to move. Try 'move to the lettuce'."),
        )

    from growmate_pi.intent_server import find_plants_by_species

    # Named moves run under a TaskBoundary so the UI overlay tracks them like
    # a watering (big STOP button on screen during ANY motion), and the final
    # Respond is PAST-TENSE — it sits after the verified MoveTo in the
    # Sequence, so "Arrived" is only ever spoken once the gantry actually
    # confirmed at the target (honest-or-blank). The LLM's forward-tense
    # intent.response remains the announcement on the async path.
    task_id = _uuid.uuid4().hex[:8]
    matches = find_plants_by_species(target)
    if matches:
        p = matches[0]
        px, py, pz = float(p["x"]), float(p["y"]), 0.0
        # Full safety prefix on the explicit coords the map gave us — the map
        # branch used to skip CheckBounds; as the primary path it must guard
        # bounds like every other move (research contract, CLAUDE.md rule 2).
        return _seq(
            f"Move to {target} (map)",
            TaskBoundary("start", task_id=task_id,
                         label=f"Moving to the {target}", total_steps=1,
                         name="BeginTask(move)"),
            CheckAvailable(bridge),
            CheckBounds(garden, x=px, y=py, z=pz),
            StepNotify(1, f"moving to the {target}", name="Step(1/1)"),
            MoveTo(bridge, x=px, y=py, z=pz, verify=True,
                   timeout_s=MOVE_TIMEOUT_S, check_mm=garden.position_verify_mm()),
            Respond(f"Arrived at the {target}."),
            TaskBoundary("end", name="EndTask"),
        )
    if garden.resolve_target(target) is not None:
        # A named location (not a plant) — resolve from config, fully guarded.
        return _seq(
            f"Move to {intent.target}",
            TaskBoundary("start", task_id=task_id,
                         label=f"Moving to {target}", total_steps=1,
                         name="BeginTask(move)"),
            *_safety_and_target(bridge, garden, intent.target),
            StepNotify(1, f"moving to {target}", name="Step(1/1)"),
            MoveTo(bridge, verify=True, timeout_s=MOVE_TIMEOUT_S,
                   check_mm=garden.position_verify_mm()),
            Respond(f"Arrived at {target}."),
            TaskBoundary("end", name="EndTask"),
        )
    return _seq(
        f"Move to {target} (no match)",
        Respond(f"I don't see any {target} in this garden. "
                "Tell me a different plant."),
    )


def _tree_water(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    """Tier B: water all plants in the active map matching ``intent.target``.

    Three branches:
      1. No target supplied  -> error subtree (LLM should have given one).
      2. Target supplied but the active_map has zero matches -> a tiny
         failure tree with a clear "I don't see any X in this garden" TTS.
         This was the begonia bug from the WSL test: the LLM emitted
         water target=begonia, but the active_map has none, so before this
         we silently fell back to a placeholder coord from farmbot.yaml.
      3. Target supplied with N >= 1 matches -> a TaskBoundary("start") +
         N x (CheckEstop -> StepNotify -> MoveTo -> Pump on -> Wait ->
         Pump off -> LogPlantEvent) + TaskBoundary("end") sequence.

    The CheckEstop leaves between plants are belt-and-braces: the Wait
    inside each pulse is already tick-aware, but a checkpoint at every
    plant boundary makes the abort behaviour predictable to demo on
    stage ("press Stop now, robot halts on the next plant").
    """
    # Local import to dodge a circular: intent_server imports builder,
    # but find_plants_by_species lives in intent_server.
    from growmate_pi.intent_server import find_plants_by_species

    target = (intent.target or "").strip()
    if not target:
        return _seq(
            "Water (no target)",
            Respond("I need to know which plant to water. "
                    "Try saying 'water the tomatoes'."),
        )

    matches = find_plants_by_species(target)
    if not matches:
        # Q-design: refuse cleanly rather than fall back to water_all or
        # to a placeholder coordinate.
        return _seq(
            f"Water {target} (no match)",
            Respond(f"I don't see any {target} in this garden. "
                    "Tell me a different plant."),
        )

    # Build the per-plant duration once. Active_map carries water_quantity
    # in seconds; default to 6 s if the row is malformed.
    def _plant_duration(p: Dict[str, Any]) -> int:
        try:
            return int(float(p.get("water_quantity") or 6.0))
        except Exception:
            return 6

    task_id = _uuid.uuid4().hex[:8]
    total = len(matches)
    tools = garden.tools_by_name()
    label = f"Watering {total} {target}" if total > 1 else f"Watering one {target}"

    children: List[py_trees.behaviour.Behaviour] = [
        TaskBoundary("start", task_id=task_id, label=label, total_steps=total,
                     name=f"BeginTask({total})"),
        CheckAvailable(bridge),
        # Speak-then-move: the browser TTS announces the task label as
        # soon as task_active flips True. Give it a moment to actually
        # play before the gantry starts moving. The Wait is tick-aware,
        # so an estop press during the announcement still halts within
        # ~100 ms.
        Wait(_ANNOUNCE_PAUSE_S, name="AnnouncePause"),
        # Auto-mount the watering nozzle (idempotent: no-op if already on).
        # Verifies via pin 63 like MountTool, so a failed mount returns
        # FAILURE and aborts the water before any pump fires — the safety
        # prefix (CheckToolMounted) made real, not assumed.
        EnsureTool(bridge, "watering_nozzle", tools,
                   pin_usable=garden.tool_verify_pin()),
    ]

    for i, plant in enumerate(matches, start=1):
        x = float(plant["x"])
        y = float(plant["y"])
        z = 0.0
        duration = _plant_duration(plant)
        plant_name = str(plant.get("name") or f"plant {plant.get('index', '?')}")
        plant_index = int(plant.get("index", 0))
        step_label = f"{plant_name} ({i}/{total})"

        # Per-leaf event-log writer — bound to this specific plant. Runs
        # AFTER the pump-off so the row only exists if the cycle truly
        # completed; that's the Tier B "honest log" payoff. duration_s is the
        # EFFECT slot of the memory row (how much water this plant received).
        def _make_log_fn(p_idx: int, p_name: str,
                         p_dur: int) -> Callable[[], None]:
            def _fn() -> None:
                # Local import for the same circular-avoidance reason as above.
                from growmate_pi.intent_server import _event_log
                if _event_log is None:
                    return
                _event_log.log(
                    event_type="watered",
                    plant_index=p_idx,
                    plant_name=p_name,
                    payload={"source": "multi_plant_water", "task_id": task_id,
                             "duration_s": p_dur},
                )
            return _fn

        children.extend([
            CheckEstop(name=f"CheckEstop({i})"),
            StepNotify(i, step_label, name=f"Step({i}/{total})"),
            # Guard the map coordinate before the gantry moves — the research
            # contract's bounds prefix, made real for the multi-plant loop. A
            # corrupt/mutated active_map coord fails here (fail-closed) instead
            # of publishing an out-of-bounds M command.
            CheckBounds(garden, x=x, y=y, z=z, name=f"CheckBounds({plant_name})"),
            MoveTo(bridge, x=x, y=y, z=z, verify=True,
                   timeout_s=MOVE_TIMEOUT_S, name=f"MoveTo({plant_name})",
                   check_mm=garden.position_verify_mm()),
            PublishCmd("D_W_1", bridge, verify=True,
                       timeout_s=PUMP_TIMEOUT_S, name=f"PumpOn({i})"),
            Wait(duration, name=f"Pulse({duration}s, {i})"),
            PublishCmd("D_W_0", bridge, verify=True,
                       timeout_s=PUMP_TIMEOUT_S, name=f"PumpOff({i})"),
            LogPlantEvent(_make_log_fn(plant_index, plant_name, duration),
                          name=f"LogWatered({i})"),
        ])

    # Past-tense summary spoken after the last plant — the browser-side
    # overlay announces the forward-tense label ("Watering 3 marigolds")
    # via SpeechSynthesis at task start, so the final TTS is the
    # confirmation, not the announcement. Always overrides the LLM's
    # intent.response (which is forward-tense and doesn't know N yet).
    summary = (f"Done watering {total} {target}." if total > 1
               else f"Done watering the {target}.")
    children.append(Respond(summary, name="Summarise"))
    children.append(TaskBoundary("end", name="EndTask"))

    return _seq(label, *children)


def _tree_water_all(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    """Walk every plant in the active map, watering each in turn.

    Replaces the prior fire-and-forget ``PublishCmd("P_4")`` (which the
    firmware dispatched silently with no UI feedback) with the same
    multi-plant pattern used by ``_tree_water``: TaskBoundary("start"),
    CheckAvailable, N x (CheckEstop, StepNotify, MoveTo, PumpOn, Wait,
    PumpOff, LogPlantEvent), summary, TaskBoundary("end"). Means:

      - The blocking overlay shows up during P_4 (Bug #2 from the
        second WSL test).
      - Per-plant event log rows so "today's care" is honest about
        what actually got watered.
      - Estop interrupts mid-sequence within ~100 ms rather than
        waiting on firmware-side completion.

    Fallback: if the active map is empty (loader failure / Pi has no
    map_handler) we publish bare P_4 and let the firmware handle it —
    better than refusing the user's "water everything" outright.
    """
    from growmate_pi.intent_server import find_all_plants_in_garden

    tools = garden.tools_by_name()
    plants = find_all_plants_in_garden()
    if not plants:
        return _seq(
            "Water all (P_4 fallback)",
            CheckAvailable(bridge),
            EnsureTool(bridge, "watering_nozzle", tools,
                   pin_usable=garden.tool_verify_pin()),
            PublishCmd("P_4", bridge, name="WaterAllPlants"),
            Respond(intent.response or "Watering all plants."),
        )

    def _plant_duration(p: Dict[str, Any]) -> int:
        try:
            return int(float(p.get("water_quantity") or 6.0))
        except Exception:
            return 6

    task_id = _uuid.uuid4().hex[:8]
    total = len(plants)
    label = f"Watering all {total} plants"

    children: List[py_trees.behaviour.Behaviour] = [
        TaskBoundary("start", task_id=task_id, label=label, total_steps=total,
                     name=f"BeginTask({total})"),
        CheckAvailable(bridge),
        # Same speak-then-move pause as _tree_water. See comment there.
        Wait(_ANNOUNCE_PAUSE_S, name="AnnouncePause"),
        # Auto-mount the watering nozzle before the walk (idempotent; verified
        # via pin 63). See _tree_water for the safety rationale.
        EnsureTool(bridge, "watering_nozzle", tools,
                   pin_usable=garden.tool_verify_pin()),
    ]

    for i, plant in enumerate(plants, start=1):
        x = float(plant["x"])
        y = float(plant["y"])
        z = 0.0
        duration = _plant_duration(plant)
        plant_name = str(plant.get("name") or f"plant {plant.get('index', '?')}")
        plant_index = int(plant.get("index", 0))
        step_label = f"{plant_name} ({i}/{total})"

        def _make_log_fn(p_idx: int, p_name: str,
                         p_dur: int) -> Callable[[], None]:
            def _fn() -> None:
                from growmate_pi.intent_server import _event_log
                if _event_log is None:
                    return
                _event_log.log(
                    event_type="watered",
                    plant_index=p_idx,
                    plant_name=p_name,
                    payload={"source": "water_all", "task_id": task_id,
                             "duration_s": p_dur},
                )
            return _fn

        children.extend([
            CheckEstop(name=f"CheckEstop({i})"),
            StepNotify(i, step_label, name=f"Step({i}/{total})"),
            # Bounds prefix before the map-coordinate move (fail-closed). See
            # _tree_water for the rationale.
            CheckBounds(garden, x=x, y=y, z=z, name=f"CheckBounds({plant_name})"),
            MoveTo(bridge, x=x, y=y, z=z, verify=True,
                   timeout_s=MOVE_TIMEOUT_S, name=f"MoveTo({plant_name})",
                   check_mm=garden.position_verify_mm()),
            PublishCmd("D_W_1", bridge, verify=True,
                       timeout_s=PUMP_TIMEOUT_S, name=f"PumpOn({i})"),
            Wait(duration, name=f"Pulse({duration}s, {i})"),
            PublishCmd("D_W_0", bridge, verify=True,
                       timeout_s=PUMP_TIMEOUT_S, name=f"PumpOff({i})"),
            LogPlantEvent(_make_log_fn(plant_index, plant_name, duration),
                          name=f"LogWatered({i})"),
        ])

    children.append(Respond(f"Done watering all {total} plants.", name="Summarise"))
    children.append(TaskBoundary("end", name="EndTask"))
    return _seq(label, *children)


def _tree_water_smart(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    """Phase 1b: read each target plant's soil, water only the dry ones.

    Two passes — the soil probe and the watering nozzle are different tool heads,
    so we don't swap per plant. Pass 1: mount the probe, visit each plant, read
    soil (stored per plant). Pass 2: mount the nozzle, water only plants that
    read dry (or that we couldn't read). Honest per-plant log + a summary of how
    many were watered vs left moist. Same safety prefix + tick-and-verify as the
    other water trees.

    Falls back cleanly on no target / no map matches, like ``_tree_water``.
    """
    from growmate_pi.intent_server import (
        find_all_plants_in_garden,
        find_plants_by_species,
    )

    # Audit F4: until this greenhouse's soil thresholds are MEASURED, a
    # dry/wet decision is a guess about sensor polarity — refuse cleanly
    # rather than water on it (Q-design; honest-or-blank). check_sensor still
    # works (it speaks the raw number), and water/water_all are unaffected.
    if not garden.soil_calibrated():
        return _seq(
            "Water smart (uncalibrated)",
            Respond("My soil sensor isn't calibrated for this garden yet, so "
                    "I can't tell dry from wet. Say 'water all the "
                    f"{(intent.target or 'plants').strip()}' instead, or run "
                    "the soil calibration first."),
        )

    target = (intent.target or "").strip()
    if target:
        matches = find_plants_by_species(target)
        if not matches:
            return _seq(
                f"Water smart {target} (no match)",
                Respond(f"I don't see any {target} in this garden. "
                        "Tell me a different plant."),
            )
        scope = target
    else:
        # "water the dry ones" with no species -> check every plant.
        matches = find_all_plants_in_garden()
        if not matches:
            return _seq(
                "Water smart (empty map)",
                Respond("I don't have any plants in the map to check."),
            )
        scope = "plants"

    def _plant_duration(p: Dict[str, Any]) -> int:
        try:
            return int(float(p.get("water_quantity") or 6.0))
        except Exception:
            return 6

    tools = garden.tools_by_name()
    dry_above, wet_below = garden.soil_thresholds()
    task_id = _uuid.uuid4().hex[:8]
    total = len(matches)
    # Shared between the two passes: per-plant readings + watered/skipped tallies.
    state: Dict[str, Any] = {"readings": {}, "watered": 0, "skipped": 0}
    label = f"Smart-watering {total} {scope}"

    children: List[py_trees.behaviour.Behaviour] = [
        TaskBoundary("start", task_id=task_id, label=label, total_steps=total,
                     name=f"BeginTask({total})"),
        CheckAvailable(bridge),
        Wait(_ANNOUNCE_PAUSE_S, name="AnnouncePause"),
        # --- Pass 1: sense every plant with the soil probe ---
        EnsureTool(bridge, "soil_sensor", tools,
                   pin_usable=garden.tool_verify_pin()),
    ]
    for i, plant in enumerate(matches, start=1):
        x, y = float(plant["x"]), float(plant["y"])
        pname = str(plant.get("name") or f"plant {plant.get('index', '?')}")
        pidx = int(plant.get("index", i))
        children.extend([
            CheckEstop(name=f"CheckEstop.sense({i})"),
            StepNotify(i, f"checking {pname} ({i}/{total})", name=f"Sense({i}/{total})"),
        ])
        read = RecordSoil(bridge, state["readings"], pidx, pname,
                          dry_above=dry_above, wet_below=wet_below)
        if garden.soil_probe() is not None:
            children.extend(_dip_probe(bridge, garden, x, y, pname, read))
        else:
            children.extend([
                # Bounds prefix before the sense move (fail-closed).
                CheckBounds(garden, x=x, y=y, z=0.0, name=f"CheckBounds.sense({pname})"),
                MoveTo(bridge, x=x, y=y, z=0.0, verify=True, timeout_s=MOVE_TIMEOUT_S,
                       name=f"MoveTo.sense({pname})",
                       check_mm=garden.position_verify_mm()),
                read,
            ])

    # --- Pass 2: water only the dry ones with the nozzle ---
    children.append(EnsureTool(bridge, "watering_nozzle", tools,
                   pin_usable=garden.tool_verify_pin()))
    for i, plant in enumerate(matches, start=1):
        x, y = float(plant["x"]), float(plant["y"])
        pname = str(plant.get("name") or f"plant {plant.get('index', '?')}")
        pidx = int(plant.get("index", i))
        dur = _plant_duration(plant)

        def _make_log_fn(p_idx: int, p_name: str,
                         p_dur: int) -> Callable[[], None]:
            def _fn() -> None:
                from growmate_pi.intent_server import _event_log
                state["watered"] += 1
                if _event_log is not None:
                    # Effect: how much water AND the soil reading that
                    # justified it (pass 1's probe) — the full memory row.
                    _event_log.log(
                        event_type="watered", plant_index=p_idx, plant_name=p_name,
                        payload={"source": "water_smart", "task_id": task_id,
                                 "duration_s": p_dur,
                                 "soil_before": state["readings"].get(p_idx)})
            return _fn

        water_seq = _seq(
            f"WaterIfDry({pname})",
            CheckDry(state["readings"], pidx, dry_above=dry_above,
                     name=f"CheckDry({pname})"),
            CheckEstop(name=f"CheckEstop.water({i})"),
            StepNotify(i, f"watering {pname} ({i}/{total})", name=f"Water({i}/{total})"),
            # Bounds prefix before the water move (fail-closed).
            CheckBounds(garden, x=x, y=y, z=0.0, name=f"CheckBounds.water({pname})"),
            MoveTo(bridge, x=x, y=y, z=0.0, verify=True, timeout_s=MOVE_TIMEOUT_S,
                   name=f"MoveTo.water({pname})",
                   check_mm=garden.position_verify_mm()),
            PublishCmd("D_W_1", bridge, verify=True, timeout_s=PUMP_TIMEOUT_S,
                       name=f"PumpOn({i})"),
            Wait(dur, name=f"Pulse({dur}s, {i})"),
            PublishCmd("D_W_0", bridge, verify=True, timeout_s=PUMP_TIMEOUT_S,
                       name=f"PumpOff({i})"),
            LogPlantEvent(_make_log_fn(pidx, pname, dur), name=f"LogWatered({i})"),
        )
        # Selector: water if dry, else note the skip — either way SUCCESS so the
        # parent sequence proceeds to the next plant.
        per_plant = py_trees.composites.Selector(name=f"Plant({i}/{total})", memory=True)
        per_plant.add_children([water_seq, NoteSkip(state, pname, name=f"Skip({pname})")])
        children.append(per_plant)

    children.append(SummariseSmart(state, total, scope))
    children.append(TaskBoundary("end", name="EndTask"))
    return _seq(label, *children)


def _tree_go_home(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    # TaskBoundary so the overlay (and its STOP button) covers the homing
    # travel too; past-tense Respond only after the verified H_0 completes.
    return _seq(
        "Go home",
        TaskBoundary("start", task_id=_uuid.uuid4().hex[:8],
                     label="Heading home", total_steps=1,
                     name="BeginTask(home)"),
        CheckAvailable(bridge),
        StepNotify(1, "heading home", name="Step(1/1)"),
        PublishCmd("H_0", bridge, verify=True, timeout_s=HOME_TIMEOUT_S,
                   name="GoHome"),
        Respond("The robot is home."),
        TaskBoundary("end", name="EndTask"),
    )


def _tree_light(bridge, intent: Intent, on: bool) -> py_trees.behaviour.Behaviour:
    cmd = "D_L_1" if on else "D_L_0"
    label = "Lights on" if on else "Lights off"
    return _seq(
        label,
        CheckAvailable(bridge),
        PublishCmd(cmd, bridge, name=label),
        Respond(intent.response),
    )


def _tree_photo(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    # If a target is given, move there first; otherwise take photo at current pos.
    # Target position comes from the live active_map (via _move_to_named_target),
    # not the stale config — same source as move/water.
    #
    # Resolve-or-refuse comes FIRST, before the TaskBoundary: an unknown target
    # used to reach _move_to_named_target's ResolveTarget/CheckPlantFound and
    # abort the tree as a FAILURE mid-task, which the UI then narrated as "I
    # couldn't finish". An unknown plant name is a vocabulary problem, not a
    # malfunction — refuse cleanly like _tree_water does.
    target = (intent.target or "").strip()
    if target and not _target_resolvable(garden, target):
        return _refuse_unknown_target("Photo of", target)

    total = 2 if intent.target else 1
    children = [
        TaskBoundary("start", task_id=_uuid.uuid4().hex[:8],
                     label="Taking a photo", total_steps=total,
                     name="BeginTask(photo)"),
        CheckAvailable(bridge),
    ]
    if intent.target:
        children.append(StepNotify(1, f"moving to the {intent.target}",
                                   name=f"Step(1/{total})"))
        children.extend(_move_to_named_target(bridge, garden, intent.target))
    children.append(StepNotify(total, "taking the photo",
                               name=f"Step({total}/{total})"))
    children.append(PublishCmd("I_1", bridge, name="TakePhoto"))
    # Honest wording: I_1 is dispatched to the camera service and is NOT
    # confirmable over /busy_state — say what we actually know.
    children.append(Respond("I've asked the camera for a photo."))
    children.append(TaskBoundary("end", name="EndTask"))
    return _seq(f"Photo of {intent.target or 'current pos'}", *children)


def _tree_panorama(bridge, intent: Intent) -> py_trees.behaviour.Behaviour:
    return _seq(
        "Panorama",
        CheckAvailable(bridge),
        PublishCmd("I_2", bridge, name="Panorama"),
        # Honest wording — the stitch runs in the camera service and takes a
        # while; we know it was requested, not that it finished.
        Respond("I've asked the camera to build the panorama — "
                "it takes a little while."),
    )


def _tree_scan_weeds(bridge, intent: Intent) -> py_trees.behaviour.Behaviour:
    return _seq(
        "Scan weeds",
        CheckAvailable(bridge),
        PublishCmd("I_4", bridge, name="ScanWeeds"),
        # Honest wording — detection runs in the camera service; we know it
        # was requested, not that it finished.
        Respond("I've asked the camera to scan for weeds. Ask me to clear "
                "them once it's done."),
    )


def _tree_clear_weeds(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    """Phase 3: physically remove detected weeds with the weeder tool.

    Reads the weeds from the last detection (``find_weeds`` -> other_plants.yaml,
    robot mm), mounts the weeder, and for each in-bounds weed: move over it at
    z=0 -> plunge to ``GardenConfig.weed_plunge_z()`` -> raise. Full safety
    prefix + tick-and-verify on every move, e-stop checkpoints.

    Refuses instead of guessing when no weeds are on record, or when this bed's
    weeding depth hasn't been measured. A confirmed move shows where the weeder
    went, not that a weed came out, so the log and the summary claim only that.
    """
    from growmate_pi.intent_server import find_weeds

    weeds = find_weeds()
    if not weeds:
        return _seq(
            "Clear weeds (none on record)",
            CheckAvailable(bridge),
            Respond("I don't have any weeds on record yet — say 'scan for weeds' "
                    "first, then ask me to clear them."),
        )

    plunge_z = garden.weed_plunge_z()
    if plunge_z is None:
        return _seq(
            "Clear weeds (depth not measured)",
            Respond("I don't know how deep to weed in this garden yet, so I "
                    "haven't tried. The weeder's depth needs measuring first."),
        )

    # Detection can occasionally place a circle off-bed; only act on in-bounds
    # weeds (safety — the BT never drives the gantry out of the workspace).
    x_max = float(garden.workspace.get("x_max", 5691.2))
    y_max = float(garden.workspace.get("y_max", 2734.0))
    in_bounds = [w for w in weeds if 0.0 <= w["x"] <= x_max and 0.0 <= w["y"] <= y_max]
    skipped_oob = len(weeds) - len(in_bounds)
    if not in_bounds:
        return _seq(
            "Clear weeds (all out of bounds)",
            CheckAvailable(bridge),
            Respond("The weeds I found are outside the bed bounds — skipping for "
                    "safety. Try scanning again."),
        )

    tools = garden.tools_by_name()
    task_id = _uuid.uuid4().hex[:8]
    total = len(in_bounds)
    label = f"Clearing {total} {'weed' if total == 1 else 'weeds'}"

    children: List[py_trees.behaviour.Behaviour] = [
        TaskBoundary("start", task_id=task_id, label=label, total_steps=total,
                     name=f"BeginTask({total})"),
        CheckAvailable(bridge),
        Wait(_ANNOUNCE_PAUSE_S, name="AnnouncePause"),
        EnsureTool(bridge, "weeder", tools,
                   pin_usable=garden.tool_verify_pin()),
    ]

    for i, weed in enumerate(in_bounds, start=1):
        x, y = weed["x"], weed["y"]

        def _make_log_fn(wx: float, wy: float) -> Callable[[], None]:
            def _fn() -> None:
                from growmate_pi.intent_server import _event_log
                if _event_log is not None:
                    _event_log.log(
                        event_type="weeder_pass", plant_index=0,
                        plant_name=f"weed @({wx:.0f},{wy:.0f})",
                        payload={"source": "clear_weeds", "task_id": task_id,
                                 "x": wx, "y": wy})
            return _fn

        children.extend([
            CheckEstop(name=f"CheckEstop({i})"),
            StepNotify(i, f"weed {i}/{total}", name=f"Weed({i}/{total})"),
            # BT bounds guard before EVERY move, one per plunge level (the z
            # differs). Belt-and-braces with the Python in-bounds pre-filter
            # above: the research contract wants the guard leaf in the tree,
            # not only trust in the pre-filter (audit closure criterion #1).
            CheckBounds(garden, x=x, y=y, z=0.0, name=f"CheckBounds.over({i})"),
            MoveTo(bridge, x=x, y=y, z=0.0, verify=True, timeout_s=MOVE_TIMEOUT_S,
                   name=f"OverWeed({i})",
                   check_mm=garden.position_verify_mm()),
            CheckBounds(garden, x=x, y=y, z=plunge_z, name=f"CheckBounds.plunge({i})"),
            MoveTo(bridge, x=x, y=y, z=plunge_z, verify=True,
                   timeout_s=MOVE_TIMEOUT_S, name=f"Plunge({i})",
                   check_mm=garden.position_verify_mm()),
            CheckBounds(garden, x=x, y=y, z=0.0, name=f"CheckBounds.raise({i})"),
            MoveTo(bridge, x=x, y=y, z=0.0, verify=True, timeout_s=MOVE_TIMEOUT_S,
                   name=f"Raise({i})",
                   check_mm=garden.position_verify_mm()),
            LogPlantEvent(_make_log_fn(x, y), name=f"LogWeederPass({i})"),
        ])

    spots = "weed spot" if total == 1 else "weed spots"
    summary = (f"I ran the weeder over {total} {spots}. I can't tell whether "
               f"{'it' if total == 1 else 'they'} came out, so please check or "
               "scan again.")
    if skipped_oob:
        summary += f" Skipped {skipped_oob} outside the bed."
    children.append(Respond(summary, name="Summarise"))
    children.append(TaskBoundary("end", name="EndTask"))
    return _seq(label, *children)


_HOW_MANY = {"zero": 0, "no": 0, "a": 1, "an": 1, "one": 1, "another": 1, "two": 2, "couple": 2,
             "pair": 2, "three": 3, "some": 3, "few": 3, "several": 3, "four": 4, "five": 5,
             "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
             "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
             "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
             "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_TIMES = {"dozen": 12, "hundred": 100, "thousand": 1000}
# "basil in bed 4": where, not how many. The robot picks the spots itself.
_WHERE = re.compile(r"\b(?:in|into|at|on|near|by|beside|next to)\b.*")
_SOW_FILLERS = {"the", "my", "our", "of", "in", "more", "new", "extra", "please", "seed", "seeds",
                "seedling", "seedlings", "plant", "plants"}


def sow_requests(target: Optional[str]) -> List[Tuple[int, str]]:
    """What to sow and how many of each: "three basil and some tomatoes" ->
    ``[(3, "basil"), (3, "tomatoes")]``. Without a number it is one.

    The model hands over the whole phrase. Reading it is done here, so the
    model's own output stays flat. Half a seed counts as none, so it asks.
    """
    requests = []
    for part in re.split(r",|&|\band\b|\bplus\b", (target or "").lower()):
        count, name = None, []
        for word in re.findall(r"\d+(?:\.\d+)?(?![a-z])|[a-z0-9_']+", _WHERE.sub("", part)):
            if word in _TIMES:
                count = (1 if count is None else count) * _TIMES[word]
                continue
            number = (int(word) if word.isdigit() else 0 if re.fullmatch(r"\d+\.\d+", word)
                      else _HOW_MANY.get(word))
            if number is None and word not in _SOW_FILLERS:
                name.append(word)
            elif number is not None and count in (None, 1):     # "a few", "a couple"
                count = number
            elif number is not None and count >= 20 and number < 10:        # "twenty five"
                count += number
        if name:
            requests.append((1 if count is None else count, " ".join(name)))
    return requests


def free_spots(garden: GardenConfig, plants: List[Dict[str, Any]], weeds: List[Dict[str, Any]],
               kind: str, count: int, spacing: float) -> List[Tuple[float, float]]:
    """Up to ``count`` places to sow, each ``spacing`` mm from every plant,
    weed, edge and other spot. Nearest first: to plants of the same kind, or
    to the seed tray when there are none.
    """
    def placed(things):     # a broken position can't be kept clear of
        return [(t["x"], t["y"]) for t in things if math.isfinite(t["x"]) and math.isfinite(t["y"])]

    def rows(most: float) -> List[float]:
        step = spacing / 3
        return [round(spacing + i * step, 1) for i in range(int((most - 2 * spacing) // step) + 1)]

    def plain(name: str) -> str:
        return name.lower().replace("_", " ")

    taken = placed([*plants, *weeds])
    near = (placed(p for p in plants if plain(str(p.get("species") or "")) == plain(kind))
            or [garden.seeding().seeds[kind][:2]])
    spots: List[Tuple[float, float]] = []
    for x, y in sorted(((x, y) for x in rows(float(garden.workspace.get("x_max", 5691.2)))
                        for y in rows(float(garden.workspace.get("y_max", 2734.0)))),
                       key=lambda at: min(math.dist(at, other) for other in near)):
        if len(spots) == count:
            break
        if all(math.dist((x, y), other) >= spacing for other in taken + spots):
            spots.append((x, y))
    return spots


class _Suction(PublishCmd):
    """The seeder's suction. ``held`` is shared by one trip's on and off, so a
    trip that is cut short (the whole job ran out of time) still lets go."""

    def __init__(self, on: bool, held: Dict[str, bool], bridge, **how):
        super().__init__(f"D_V_{int(on)}", bridge, **how)
        self._on, self._held = on, held

    def initialise(self):
        super().initialise()
        self._held["on"] = self._on

    def terminate(self, new_status):
        super().terminate(new_status)
        cut_short = self._on and self._held.get("on") and new_status == py_trees.common.Status.INVALID
        if cut_short and not self._task_state.estop_requested():
            self._held["on"] = False
            self._bridge.publish("D_V_0")


def _sow_one(bridge, garden, kind: str, spot: Tuple[float, float], i: int,
             task_id: str) -> py_trees.behaviour.Behaviour:
    """Fetch one seed with the suction needle and leave it at ``spot``.

    The suction stays on while the robot travels, so if a step fails it is
    turned off on the way out. Not after a stop: that already turned it off,
    and nothing may be sent then.
    """
    tray_x, tray_y, tray_z = garden.seeding().seeds[kind]
    x, y = spot

    def log() -> None:
        from growmate_pi.intent_server import _event_log
        if _event_log is not None:
            _event_log.log(event_type="sown", plant_index=0, plant_name=kind,
                           payload={"source": "sow_seeds", "task_id": task_id, "x": x, "y": y})

    held: Dict[str, bool] = {}

    def suction(on: bool) -> py_trees.behaviour.Behaviour:
        return _Suction(on, held, bridge, verify=True, timeout_s=PUMP_TIMEOUT_S,
                        name=f"Suction{'On' if on else 'Off'}({i})")

    # P_1 as in _tree_label_plants: spaces would split the name.
    add = (f"P_1 {x:.1f} {y:.1f} 0.0 50.0 30.0 2.0 100.0 "
           f"{kind.replace(' ', '_')} Seedling")
    trip = _seq(
        f"Sow({i})",
        *_guarded_move(bridge, garden, tray_x, tray_y, 0.0, f"MoveTo.tray({i})"),
        suction(True),
        *_guarded_move(bridge, garden, tray_x, tray_y, tray_z, f"Plunge.tray({i})"),
        *_guarded_move(bridge, garden, tray_x, tray_y, 0.0, f"Raise.tray({i})"),
        *_guarded_move(bridge, garden, x, y, 0.0, f"MoveTo.spot({i})"),
        *_guarded_move(bridge, garden, x, y, garden.seeding().sow_z, f"Plunge.sow({i})"),
        suction(False),
        # Recorded as soon as it is let go, so the map is right even if the
        # way back up fails.
        PublishCmd(add, bridge, name=f"AddPlant({i})"),
        LogPlantEvent(log, name=f"LogSown({i})"),
        *_guarded_move(bridge, garden, x, y, 0.0, f"Raise.sow({i})"),
    )
    let_go = _seq(
        f"LetGo({i})",
        CheckEstop(name=f"NotStopped({i})"),
        _Suction(False, held, bridge, name=f"SuctionOff.after({i})"),
        py_trees.behaviours.Failure(name=f"Gave up({i})"),
    )
    either = py_trees.composites.Selector(name=f"Seed({i})", memory=True)
    either.add_children([trip, let_go])
    return either


def _tree_sow_seeds(bridge, garden, intent: Intent,
                    planned: Optional[List[Dict[str, Any]]] = None) -> py_trees.behaviour.Behaviour:
    """Sow seeds with the seeder, one trip to the tray for each.

    Everything that could be wrong is settled before anything moves: whether
    this bed is set up for sowing, which seeds, how many, and where they fit.
    ``planned`` holds the spots earlier sowing in the same request will fill.

    The robot can't feel a seed on its needle, so it says what it did and not
    that a seed is in the ground.
    """
    from growmate_pi.intent_server import find_all_plants_in_garden, find_weeds

    def answer(why: str, text: str) -> py_trees.behaviour.Behaviour:
        return _seq(f"Sow seeds ({why})", Respond(text))

    def spoken(kind: str) -> str:
        return kind.lower().replace("_", " ")

    def listed(things: List[str], word: str) -> str:
        return f" {word} ".join(filter(None, [", ".join(things[:-1]), things[-1]]))

    settings, tools = garden.seeding(), garden.tools_by_name()
    if settings is None or "seeder" not in tools:
        return answer("not set up", "I don't know where the seeds are or how deep to sow in this garden "
                                    "yet, so I haven't tried. The seed tray needs setting up first.")
    have = listed([spoken(kind) for kind in settings.seeds], "or")
    requests = sow_requests(intent.target)
    if not requests:
        return answer("no seed named", f"Which seeds should I sow? I can do {have}.")
    for count, name in requests:
        if garden.resolve_seed(name) is None:
            return answer("unknown seed", f"I don't have any {name} seeds. I can sow {have}.")
        if count < 1:
            return answer("no number", f"How many should I sow? I can do 1 to {MOST_SEEDS} at a time.")

    planned = [] if planned is None else planned
    plants, weeds, work, notes = find_all_plants_in_garden(), find_weeds(), [], []
    for count, name in requests:
        kind, wanted = garden.resolve_seed(name), min(count, MOST_SEEDS, MOST_SEEDS_IN_ALL - len(planned))
        if wanted < min(count, MOST_SEEDS):
            notes.append(f"{MOST_SEEDS_IN_ALL} is the most I sow in one go, so I "
                         f"{'did fewer' if wanted else 'left out the'} {spoken(kind)}.")
        spots = free_spots(garden, [*plants, *planned], weeds, kind, wanted, settings.spacing_mm)
        planned.extend({"x": x, "y": y, "species": kind} for x, y in spots)
        work.extend((kind, spot) for spot in spots)
        if len(spots) < wanted:
            notes.append(f"There was only room for {len(spots)} {spoken(kind)}." if spots
                         else f"There was no room for the {spoken(kind)}.")
        elif count > MOST_SEEDS and wanted == MOST_SEEDS:
            notes.append(f"{MOST_SEEDS} is the most I sow in one go.")
    if not work and len(planned) >= MOST_SEEDS_IN_ALL:
        return answer("enough for one go", " ".join(notes))
    if not work:
        return answer("no room", "There's no room left in the bed for more seeds. "
                                 "Something would have to come out first.")

    def seeds(kind: str) -> str:
        n = sum(k == kind for k, _ in work)
        return f"{n} {spoken(kind)} seed{'s' if n > 1 else ''}"

    what = listed([seeds(kind) for kind in dict.fromkeys(kind for kind, _ in work)], "and")
    task_id, total = _uuid.uuid4().hex[:8], len(work)
    heights = {(x, y, settings.sow_z) for _, (x, y) in work} | {settings.seeds[kind] for kind, _ in work}
    children: List[py_trees.behaviour.Behaviour] = [
        TaskBoundary("start", task_id=task_id, label=f"Sowing {what}", total_steps=total,
                     name=f"BeginTask({total})"),
        CheckAvailable(bridge),
        # A wrong depth or tray position stops here, before the seeder is fetched.
        *(CheckBounds(garden, x=x, y=y, z=z, name=f"CheckBounds.plan({x:.0f},{y:.0f})")
          for x, y, z in sorted(heights)),
        Wait(_ANNOUNCE_PAUSE_S, name="AnnouncePause"),
        EnsureTool(bridge, "seeder", tools, pin_usable=garden.tool_verify_pin()),
    ]
    for i, (kind, spot) in enumerate(work, start=1):
        children += [CheckEstop(name=f"CheckEstop({i})"),
                     StepNotify(i, f"{spoken(kind)} seed {i}/{total}", name=f"Step({i}/{total})"),
                     _sow_one(bridge, garden, kind, spot, i, task_id)]
    children += [Respond(" ".join([f"I went through sowing {what}. I can't see the seeds themselves, "
                                   "so look for shoots.", *notes]), name="Summarise"),
                 TaskBoundary("end", name="EndTask")]
    return _seq(f"Sow {what}", *children)


def _tree_scan_bed(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    """Phase 2: scan the bed, detecting plants at each grid position.

    Walks a snake grid at SCAN_STEP_MM: MoveTo (verified) -> I_4 (detect at the
    current position) -> short dwell, so the detection output accumulates plant
    positions across the whole bed. Clears the previous scan first. Feeds
    find_plants -> voice labelling. Slow (the camera FOV is small) — a one-time
    map-setup pass; cap the extent with SCAN_MAX_*_MM for quick/partial runs.
    """
    import math as _math
    from growmate_pi.intent_server import clear_detections

    x_max = float(garden.workspace.get("x_max", 5691.2))
    y_max = float(garden.workspace.get("y_max", 2734.0))
    if SCAN_MAX_X_MM is not None:
        x_max = min(x_max, SCAN_MAX_X_MM)
    if SCAN_MAX_Y_MM is not None:
        y_max = min(y_max, SCAN_MAX_Y_MM)

    nx = max(1, int(_math.ceil(x_max / SCAN_STEP_MM)))
    ny = max(1, int(_math.ceil(y_max / SCAN_STEP_MM)))
    positions: List[tuple] = []
    for ix in range(nx + 1):
        x = min(ix * SCAN_STEP_MM, x_max)
        rows = range(ny + 1) if ix % 2 == 0 else range(ny, -1, -1)  # snake
        for iy in rows:
            positions.append((x, min(iy * SCAN_STEP_MM, y_max)))

    clear_detections()  # start the scan from a clean slate
    task_id = _uuid.uuid4().hex[:8]
    total = len(positions)
    label = f"Scanning the bed ({total} spots)"

    children: List[py_trees.behaviour.Behaviour] = [
        TaskBoundary("start", task_id=task_id, label=label, total_steps=total,
                     name=f"BeginTask({total})"),
        CheckAvailable(bridge),
        Wait(_ANNOUNCE_PAUSE_S, name="AnnouncePause"),
    ]
    for i, (x, y) in enumerate(positions, start=1):
        children.extend([
            CheckEstop(name=f"CheckEstop({i})"),
            StepNotify(i, f"scanning {i}/{total}", name=f"Scan({i}/{total})"),
            # Grid coords are already clamped to config bounds above, so this
            # guard should never fire — but the contract's bounds prefix belongs
            # before every move, and it catches a future clamp/config bug.
            CheckBounds(garden, x=x, y=y, z=SCAN_Z, name=f"CheckBounds.scan({i})"),
            MoveTo(bridge, x=x, y=y, z=SCAN_Z, verify=True, timeout_s=MOVE_TIMEOUT_S,
                   name=f"MoveTo.scan({i})",
                   check_mm=garden.position_verify_mm()),
            PublishCmd("I_4", bridge, name=f"Detect({i})"),
            Wait(SCAN_DWELL_S, name=f"Dwell({i})"),
        ])
    children.append(Respond(
        "I've scanned the bed. Say 'find the plants' to label what I found.",
        name="Summarise"))
    children.append(TaskBoundary("end", name="EndTask"))
    return _seq(label, *children)


def _tree_find_plants(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    """Phase 2: stage vision-detected plants for voice labelling.

    Reads the last scan's detections (find_detected_plants -> robot mm), stores
    them as 'pending', and asks the user to name them by region. Species comes
    from the follow-up label_plants ("the left bed is lettuce"); vision supplied
    position + canopy size. If nothing's detected, asks for a scan first.
    """
    from growmate_pi.intent_server import find_detected_plants, write_pending_plants

    plants = find_detected_plants()
    if not plants:
        return _seq(
            "Find plants (none detected)",
            CheckAvailable(bridge),
            Respond("I don't see any detected plants yet — scan the bed first, "
                    "then ask me to find the plants."),
        )
    write_pending_plants(plants)
    n = len(plants)
    return _seq(
        f"Find plants ({n})",
        CheckAvailable(bridge),
        Respond(f"I found {n} plants. Tell me what they are — for example, "
                f"'the left bed is lettuce' or 'they're all tomatoes'."),
    )


def _tree_label_plants(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    """Phase 2: assign a species to a region of pending plants and add them.

    Pairs with find_plants: takes a species (intent.target / params['species'])
    and an optional region (params['region']: left/middle/right/front/back/all),
    selects the matching pending plants, adds each to the map via P_1, and drops
    them from pending. Repeat until the map is built. The species the user speaks;
    vision already gave the position + canopy size.
    """
    from growmate_pi.intent_server import (
        filter_plants_by_region,
        read_pending_plants,
        write_pending_plants,
    )

    # Keep the LLM flat: it puts the whole phrase in `target` (e.g. "left
    # lettuce", "all tomatoes", "mixed pepper"); parse region + species here.
    _REGIONS = {"left", "leftmost", "right", "rightmost", "middle", "centre",
                "center", "front", "back", "all", "everything", "rest"}
    _FILLERS = {"the", "bed", "beds", "is", "are", "be", "they", "they're",
                "them", "ones", "one", "plants", "plant", "row", "section", "a"}
    raw = str(intent.target or (intent.params or {}).get("species") or "").lower()
    region = (intent.params or {}).get("region")  # explicit param wins if present
    species_tokens = []
    for tok in raw.replace(",", " ").split():
        if tok in _REGIONS and region is None:
            region = tok
        elif tok not in _FILLERS:
            species_tokens.append(tok)
    species = " ".join(species_tokens).strip()

    pending = read_pending_plants()
    if not pending:
        return _seq(
            "Label plants (nothing pending)",
            Respond("There's nothing to label yet — say 'find the plants' first."),
        )
    if not species:
        return _seq(
            "Label plants (no species)",
            Respond("Tell me the species too, like 'the left bed is lettuce'."),
        )

    selected = filter_plants_by_region(pending, region, garden.workspace)
    if not selected:
        where = f"the {region}" if region else "that area"
        return _seq(
            "Label plants (region empty)",
            Respond(f"I don't have any plants to label in {where}."),
        )

    # P_1 plant_name is space-split by the controller, so keep it one token.
    name = species.replace(" ", "_")
    children: List[py_trees.behaviour.Behaviour] = [CheckAvailable(bridge)]
    for p in selected:
        # P_1 x y z exclusion_r canopy_r water_qty max_z plant_name growth_stage
        cmd = (f"P_1 {p['x']:.1f} {p['y']:.1f} 0.0 50.0 "
               f"{float(p.get('radius', 30.0)):.1f} 2.0 100.0 {name} Seedling")
        children.append(PublishCmd(cmd, bridge,
                                   name=f"AddPlant({p['x']:.0f},{p['y']:.0f})"))

    remaining = [p for p in pending if p not in selected]
    write_pending_plants(remaining)

    added, left = len(selected), len(remaining)
    msg = f"Added {added} {species}."
    msg += f" {left} plants left to label." if left else " That's everything — map updated."
    children.append(Respond(msg, name="Summarise"))
    return _seq(f"Label {added} as {species}", *children)


def _tree_check_sensor(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    # The soil probe is a tool head — make sure it's mounted before reading
    # (no-op if it already is). Move to the plant afterwards so the probe goes
    # in at the right spot.
    #
    # Resolve-or-refuse BEFORE EnsureTool. The old order mounted the probe at
    # step 1 and only discovered at step 2 that the target resolves to nothing:
    # ~20 s of bay choreography spent to then abort as a FAILURE, with the head
    # left on. Deciding first costs one map lookup and makes the refusal clean.
    target = (intent.target or "").strip()
    if target and not _target_resolvable(garden, target):
        return _refuse_unknown_target("Check sensor at", target)

    dips = garden.soil_probe() is not None
    if dips and not target:
        # Fetching the probe leaves the gantry at the tool rack, so "here" is
        # not a place to lower it. Ask instead.
        return _seq(
            "Check sensor (no target)",
            Respond("Which plant should I check? Try saying 'check the basil'."),
        )

    total = 3 if intent.target else 2
    children = [
        TaskBoundary("start", task_id=_uuid.uuid4().hex[:8],
                     label="Checking the soil", total_steps=total,
                     name="BeginTask(sensor)"),
        CheckAvailable(bridge),
        StepNotify(1, "getting the soil probe", name=f"Step(1/{total})"),
        EnsureTool(bridge, "soil_sensor", garden.tools_by_name(),
                   pin_usable=garden.tool_verify_pin()),
    ]
    if intent.target:
        # Move to the plant using the live active_map position (verified move,
        # so the reading is taken once the gantry has actually arrived) — same
        # source as move/water, not the stale config.
        children.append(StepNotify(2, f"moving to the {intent.target}",
                                   name=f"Step(2/{total})"))
        if not dips:
            children.extend(_move_to_named_target(bridge, garden, intent.target))
    children.append(StepNotify(total, "reading the soil",
                               name=f"Step({total}/{total})"))
    # ReadSensor speaks the result ("the soil reads 512 — that's moist"), so no
    # trailing generic Respond — that would talk over the real reading. While
    # uncalibrated it speaks the raw value without a dry/wet verdict (F4).
    dry_above, wet_below = garden.soil_thresholds()
    read = ReadSensor(bridge, dry_above=dry_above, wet_below=wet_below,
                      calibrated=garden.soil_calibrated())
    if dips:
        x, y = _named_target_xy(garden, target)
        children.extend(_dip_probe(bridge, garden, x, y, target, read))
    else:
        children.append(read)
    children.append(TaskBoundary("end", name="EndTask"))
    return _seq(f"Check sensor at {intent.target or 'current'}", *children)


def _tree_check_moisture(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    """AURA's whole-bed soil sweep (P_9), with the soil probe on.

    P_9 lowers whatever is on the robot beside every plant and doesn't fetch
    the probe itself, so the tree has to.
    """
    tools = garden.tools_by_name()
    if "soil_sensor" not in tools:
        return _seq(
            "Check moisture (no probe)",
            Respond("This robot doesn't have a soil probe, so I can't check the soil."),
        )
    return _seq(
        "Check moisture",
        TaskBoundary("start", task_id=_uuid.uuid4().hex[:8],
                     label="Checking the soil", total_steps=2,
                     name="BeginTask(moisture)"),
        CheckAvailable(bridge),
        StepNotify(1, "getting the soil probe", name="Step(1/2)"),
        EnsureTool(bridge, "soil_sensor", tools,
                   pin_usable=garden.tool_verify_pin()),
        StepNotify(2, "checking the soil", name="Step(2/2)"),
        PublishCmd("P_9", bridge, name="CheckMoisture"),
        Respond(intent.response),
        TaskBoundary("end", name="EndTask"),
    )


def _spoken_tool_list(garden: GardenConfig) -> str:
    """The heads this robot actually has, as a spoken list.

    Read from the config rather than hardcoded: gh2 has no rotating weeder, so
    it must not offer one.
    """
    names = [t.replace("_", " ") for t in sorted(garden.tools_by_name())]
    if not names:
        return "no tools at all"
    if len(names) == 1:
        return f"the {names[0]}"
    return "the " + ", the ".join(names[:-1]) + ", or the " + names[-1]


def _tree_mount_tool(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    """Put a named head on the UTM.

    ``EnsureTool`` does the work, including stowing whatever is already on —
    so "pick up the nozzle" while the probe is mounted is a full swap, and
    asking for the head that is already on is a no-op with no motion.
    """
    spoken = (intent.target or "").strip()
    if not spoken:
        return _seq(
            "Mount tool (no target)",
            Respond(f"Which tool would you like? I have "
                    f"{_spoken_tool_list(garden)}."),
        )
    tool = garden.resolve_tool(spoken)
    if tool is None:
        # Clean refusal, same Q-design as an unknown plant: never mount a
        # different head just because the name was close.
        return _seq(
            f"Mount {spoken} (unknown tool)",
            Respond(f"I don't have a {spoken}. I can pick up "
                    f"{_spoken_tool_list(garden)}."),
        )

    name = tool.replace("_", " ")
    return _seq(
        f"Mount {tool}",
        TaskBoundary("start", task_id=_uuid.uuid4().hex[:8],
                     label=f"Fetching the {name}", total_steps=1,
                     name="BeginTask(mount_tool)"),
        CheckAvailable(bridge),
        StepNotify(1, f"fetching the {name}", name="Step(1/1)"),
        EnsureTool(bridge, tool, garden.tools_by_name(),
                   pin_usable=garden.tool_verify_pin()),
        # Past-tense, and only as strong as the evidence: the seat is confirmed
        # only where the pin can be read. See StowTool for the same rule.
        Respond(f"The {name} is on."
                if garden.tool_verify_pin()
                else f"I've finished fetching the {name} — give it a quick "
                     "look to be sure it's seated."),
        TaskBoundary("end", name="EndTask"),
    )


def _tree_stow_tool(bridge, garden, intent: Intent) -> py_trees.behaviour.Behaviour:
    """Take the current head off and put it back in its bay.

    Which head that is gets decided when the node ticks, not here — see
    ``StowTool``. The node also speaks its own outcome, so there is no
    trailing Respond to contradict it when the UTM turns out to be empty.
    """
    return _seq(
        "Stow tool",
        TaskBoundary("start", task_id=_uuid.uuid4().hex[:8],
                     label="Putting the tool back", total_steps=1,
                     name="BeginTask(stow_tool)"),
        CheckAvailable(bridge),
        StepNotify(1, "putting the tool back", name="Step(1/1)"),
        StowTool(bridge, garden.tools_by_name(),
                 pin_usable=garden.tool_verify_pin()),
        TaskBoundary("end", name="EndTask"),
    )


def _tree_emergency(bridge, intent: Intent) -> py_trees.behaviour.Behaviour:
    return _seq(
        "Emergency stop",
        EmergencyStop(bridge),
        Respond(intent.response or "Emergency stop, robot halted."),
    )


def _tree_general_question(intent: Intent) -> py_trees.behaviour.Behaviour:
    """Knowledge query — no robot action. Just respond.

    On V2 the client side has already produced an answer via the LLM call.
    The Pi's job is to record it for TTS. (Future: PlanSys2 may augment.)
    """
    return _seq(
        "General question",
        Respond(intent.response),
    )


# ---------- Public API --------------------------------------------------------


def build_subtree(
    bridge: FarmBotROS2Bridge,
    garden: GardenConfig,
    intent: Intent,
    planned: Optional[List[Dict[str, Any]]] = None,
) -> py_trees.behaviour.Behaviour:
    """Map a single Intent to a py_trees subtree.

    ``planned`` is shared by the intents of one request, so that two lots of
    sowing don't choose the same spots.
    """
    a = intent.action
    if a == "move":
        return _tree_move(bridge, garden, intent)
    if a == "water":
        return _tree_water(bridge, garden, intent)
    if a == "water_all":
        return _tree_water_all(bridge, garden, intent)
    if a == "water_smart":
        return _tree_water_smart(bridge, garden, intent)
    if a == "go_home":
        return _tree_go_home(bridge, garden, intent)
    if a == "light_on":
        return _tree_light(bridge, intent, on=True)
    if a == "light_off":
        return _tree_light(bridge, intent, on=False)
    if a == "photo":
        return _tree_photo(bridge, garden, intent)
    if a == "panorama":
        return _tree_panorama(bridge, intent)
    if a == "scan_weeds":
        return _tree_scan_weeds(bridge, intent)
    if a == "clear_weeds":
        return _tree_clear_weeds(bridge, garden, intent)
    if a == "sow_seeds":
        return _tree_sow_seeds(bridge, garden, intent, planned)
    if a == "scan_bed":
        return _tree_scan_bed(bridge, garden, intent)
    if a == "find_plants":
        return _tree_find_plants(bridge, garden, intent)
    if a == "label_plants":
        return _tree_label_plants(bridge, garden, intent)
    if a == "check_sensor":
        return _tree_check_sensor(bridge, garden, intent)
    if a == "check_moisture":
        return _tree_check_moisture(bridge, garden, intent)
    if a == "mount_tool":
        return _tree_mount_tool(bridge, garden, intent)
    if a == "stow_tool":
        return _tree_stow_tool(bridge, garden, intent)
    if a == "emergency_stop":
        return _tree_emergency(bridge, intent)
    if a == "general_question":
        return _tree_general_question(intent)
    # Should never happen: schemas.Action Literal restricts this set.
    return Respond(intent.response, name=f"Unknown({a})")


# Commands that send the robot across the bed without a MoveTo of ours: homing,
# AURA's own plant routines, and the panorama.
_TRAVELLING_COMMANDS = ("H_0", "P_", "I_2")
# Reported heights within this much of the top of travel count as "up" (mm).
_HEAD_UP_MM = 5.0


def _travels(intent: Intent, tree: py_trees.behaviour.Behaviour) -> bool:
    """True if ``tree`` moves the robot somewhere of its own choosing."""
    if intent.action == "move" and "x" in (intent.params or {}):
        return False        # exact coordinates: a person is steering
    return any(isinstance(n, (MoveTo, EnsureTool, StowTool))
               or (isinstance(n, PublishCmd) and n._command.startswith(_TRAVELLING_COMMANDS))
               for n in tree.iterate())


def _lift_first(bridge, garden) -> Optional[py_trees.behaviour.Behaviour]:
    """Steps that raise a lowered head straight up, or None when it's up already.

    A stop can leave the weeder or the soil probe in the ground. ``M x y 0``
    moves all three axes at once, so without this the next job would drag the
    tool through the bed.
    """
    at = bridge.position()
    if at is None or None in at.values() or at["z"] >= -_HEAD_UP_MM:
        return None
    # A reading a hair outside the bed must not make the guard refuse to lift.
    x = min(max(at["x"], 0.0), float(garden.workspace.get("x_max", 5691.2)))
    y = min(max(at["y"], 0.0), float(garden.workspace.get("y_max", 2734.0)))
    return _seq(
        "Lift the tool first",
        TaskBoundary("start", task_id=_uuid.uuid4().hex[:8],
                     label="Lifting the tool clear first", total_steps=1,
                     name="BeginTask(lift)"),
        CheckAvailable(bridge),
        CheckBounds(garden, x=x, y=y, z=0.0, name="CheckBounds.lift"),
        StepNotify(1, "lifting the tool", name="Step(1/1)"),
        MoveTo(bridge, x=x, y=y, z=0.0, verify=True, timeout_s=MOVE_TIMEOUT_S,
               name="Raise.first", check_mm=garden.position_verify_mm()),
        TaskBoundary("end", name="EndTask"),
    )


def build_tree(
    bridge: FarmBotROS2Bridge,
    garden: GardenConfig,
    intents: List[Intent],
    emergency: bool = False,
) -> py_trees.behaviour.Behaviour:
    """Build the root tree for an entire ``IntentRequest``.

    - If ``emergency`` is True, returns a tree that publishes e-stop and
      ignores every other intent in the list.
    - If there's exactly one intent, returns its subtree directly.
    - Otherwise wraps all subtrees in one Sequence (executes in order).
    - If the head is down (after a stop, say) and a job would travel, it is
      lifted straight up first. With the head up the trees are untouched.
    """
    if emergency:
        return _seq(
            "Emergency stop",
            EmergencyStop(bridge),
            Respond("Emergency stop, robot halted."),
        )

    if not intents:
        return Respond("Nothing to do.", name="NoIntents")

    planned: List[Dict[str, Any]] = []
    children = [build_subtree(bridge, garden, i, planned) for i in intents]
    lift = (_lift_first(bridge, garden)
            if any(_travels(i, c) for i, c in zip(intents, children)) else None)
    if len(children) == 1:
        return children[0] if lift is None else _seq(children[0].name, lift, children[0])

    labels = " then ".join(i.action for i in intents)
    return _seq(labels, *([lift] if lift else []), *children)
