"""Generate everything the page and the Worker need from this repo.

    python demo/tools/build_assets.py

Writes (all git-ignored):
    demo/web/public/gen/scene.xml    the MuJoCo scene
    demo/web/public/gen/brain.zip    GrowMate's Python, the gh1 map, demo.yaml
    demo/web/public/gen/*.whl        Python packages Pyodide doesn't ship
    demo/worker/src/prompt.gen.json  the classifier prompt, from AICore

Run it again after changing the brain, the map, or the prompt.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "src"), str(REPO / "src" / "growmate_voice"), str(REPO / "demo" / "py")]

import yaml  # noqa: E402

from growmate_demo.scene import PROBE_OFFSET_MM, build_scene  # noqa: E402

MAP = REPO / "tools" / "maps" / "gh1.yaml"
CONFIG = REPO / "src" / "growmate_pi" / "config" / "gh1.yaml"
WEB_OUT = REPO / "demo" / "web" / "public" / "gen"
PROMPT_OUT = REPO / "demo" / "worker" / "src" / "prompt.gen.json"

# The depth gh1's soil thresholds were measured at (see gh1.yaml).
PROBE_Z_MM = -435
# Pure-Python packages that Pyodide has to be given.
WHEELS = ("py_trees==2.4.0", "pydot==4.0.1")
# A fixed date, so the same sources always give the same zip.
_ZIP_DATE = (2026, 1, 1, 0, 0, 0)


def write_demo_config(source: Path, out: Path) -> None:
    """gh1.yaml plus the soil-probe depth, which gh1 itself leaves off."""
    config = yaml.safe_load(source.read_text(encoding="utf-8"))
    config["soil"].update(probe_z=PROBE_Z_MM, probe_offset_mm=PROBE_OFFSET_MM)
    out.write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True), encoding="utf-8")


def classifier_prompt(config: Path, state_dir: Path) -> str:
    """The real prompt, told what is planted the way the app tells it."""
    os.environ["FARMBOT_STATE_DIR"] = str(state_dir)
    from growmate_pi.intent_server import list_species_in_garden
    from growmate_voice.ai_core import AICore
    return AICore(str(config))._classify_prompt(live_plants=list_species_in_garden())


def write_brain(out: Path, config: Path) -> None:
    files = {"state/active_map.yaml": MAP, "demo.yaml": config}
    for package in (REPO / "src" / "growmate_pi", REPO / "demo" / "py" / "growmate_demo"):
        for path in package.rglob("*.py"):
            files[path.relative_to(package.parent).as_posix()] = path
    voice = REPO / "src" / "growmate_voice" / "growmate_voice"
    for name in ("__init__.py", "ai_core.py"):
        files[f"growmate_voice/{name}"] = voice / name
    del files["growmate_demo/world_native.py"]      # needs the desktop MuJoCo
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, path in sorted(files.items()):
            z.writestr(zipfile.ZipInfo(name, _ZIP_DATE), path.read_bytes(), zipfile.ZIP_DEFLATED)


def main() -> None:
    shutil.rmtree(WEB_OUT, ignore_errors=True)
    WEB_OUT.mkdir(parents=True)
    PROMPT_OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(MAP, Path(tmp) / "active_map.yaml")
        config = Path(tmp) / "demo.yaml"
        write_demo_config(CONFIG, config)
        (WEB_OUT / "scene.xml").write_text(build_scene(MAP, config)[0], encoding="utf-8")
        write_brain(WEB_OUT / "brain.zip", config)
        prompt = classifier_prompt(config, Path(tmp))
    PROMPT_OUT.write_text(json.dumps({"prompt": prompt}, ensure_ascii=False, indent=1), encoding="utf-8")
    subprocess.run([sys.executable, "-m", "pip", "download", "--quiet", "--no-deps",
                    "--only-binary=:all:", "--dest", str(WEB_OUT), *WHEELS], check=True)
    for path in [*sorted(WEB_OUT.iterdir()), PROMPT_OUT]:
        print(f"{path.stat().st_size / 1024:8.1f} KB  {path.relative_to(REPO).as_posix()}")


if __name__ == "__main__":
    main()
