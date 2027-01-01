"""Generate everything the page and the Worker need from this repo.

    (cd demo/web && npm ci)
    python demo/tools/build_assets.py

Writes (all git-ignored):
    demo/web/public/gen/scene.xml    the MuJoCo scene, with FarmBot's 3D parts
    demo/web/public/gen/parts.json   those parts again, for beds of other sizes
    demo/web/public/gen/farmbot-license.txt
    demo/web/public/gen/plants/      the plant models, and which plant gets which
    demo/web/public/gen/brain.zip    GrowMate's Python, the gh1 map, demo.yaml
    demo/web/public/gen/pyodide/     Python for the browser, and its packages
    demo/worker/src/prompt.gen.json  the classifier prompt, from AICore

Run it again after changing the brain, the map, or the prompt. Pyodide is
served from the demo's own site so a visitor's browser talks to nobody else.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "src"), str(REPO / "src" / "growmate_voice"), str(REPO / "demo" / "py")]

import yaml  # noqa: E402

from growmate_demo.scene import PARTS, PLANTS, PROBE_OFFSET_MM, build_scene, plant_looks  # noqa: E402

MAP = REPO / "tools" / "maps" / "gh1.yaml"
CONFIG = REPO / "src" / "growmate_pi" / "config" / "gh1.yaml"
WEB_OUT = REPO / "demo" / "web" / "public" / "gen"
FARMBOT_LICENCE = REPO / "demo" / "farmbot_parts" / "LICENSE"
PROMPT_OUT = REPO / "demo" / "worker" / "src" / "prompt.gen.json"

# The depth gh1's soil thresholds were measured at (see gh1.yaml).
PROBE_Z_MM = -435

PYODIDE = "314.0.8"     # the same version as in demo/web/package.json
PYODIDE_NPM = REPO / "demo" / "web" / "node_modules" / "pyodide"
PYODIDE_CORE = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip")
PYODIDE_CDN = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full"
PACKAGES = ("pydantic", "pyyaml", "fastapi", "pyparsing")
# Pure-Python packages from PyPI that Pyodide doesn't ship.
WHEELS = {"py-trees": "py_trees==2.4.0", "pydot": "pydot==4.0.1"}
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


def write_plants(out: Path, garden: dict) -> None:
    out.mkdir(exist_ok=True)
    for name in ("plants.bin", "leaves.webp", "soil.webp", "soil_normal.webp"):
        shutil.copy(PLANTS.parent / name, out / name)
    shutil.copy(PLANTS.parents[1] / "CREDITS.txt", out / "credits.txt")
    shutil.copy(PLANTS.parents[1] / "HELIOS-LICENSE.txt", out / "helios-license.txt")
    models = json.loads(PLANTS.read_text(encoding="utf-8"))["models"]
    (out / "plants.json").write_text(json.dumps({"models": models, "looks": plant_looks(garden)}), encoding="utf-8")


def write_pyodide(out: Path) -> None:
    """Pyodide's core from npm, and only the packages the brain imports.

    Every package is checked against a hash: Pyodide's own lock file for its
    packages, and that lock file ships in the npm package, which npm verifies.
    """
    version = json.loads((PYODIDE_NPM / "package.json").read_text(encoding="utf-8"))["version"]
    if version != PYODIDE:
        raise SystemExit(f"demo/web has Pyodide {version}, expected {PYODIDE}")
    out.mkdir(parents=True, exist_ok=True)
    lock = json.loads((PYODIDE_NPM / "pyodide-lock.json").read_text(encoding="utf-8"))
    available, wanted, queue = lock["packages"], {}, list(PACKAGES)
    while queue:
        name = queue.pop().lower().replace("_", "-")
        if name not in wanted:
            wanted[name] = available[name]
            queue += available[name]["depends"]
    for package in wanted.values():
        path = out / package["file_name"]
        if not path.exists() or _sha256(path) != package["sha256"]:
            with urllib.request.urlopen(f"{PYODIDE_CDN}/{path.name}", timeout=60) as response:
                path.write_bytes(response.read())
        if _sha256(path) != package["sha256"]:
            path.unlink()
            raise SystemExit(f"{path.name} does not match its published hash")

    for name, requirement in WHEELS.items():
        stem = requirement.replace("==", "-")
        if not list(out.glob(f"{stem}-*.whl")):
            subprocess.run([sys.executable, "-m", "pip", "download", "--quiet", "--no-deps",
                            "--disable-pip-version-check", "--only-binary=:all:",
                            "--dest", str(out), requirement], check=True)
        path = next(out.glob(f"{stem}-*.whl"))
        wanted[name] = {
            "name": name, "version": requirement.split("==")[1], "file_name": path.name,
            "sha256": _sha256(path), "install_dir": "site", "package_type": "package",
            "imports": [requirement.split("==")[0]], "depends": [], "unvendored_tests": False}
    lock["packages"] = dict(sorted(wanted.items()))
    (out / "pyodide-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    for name in PYODIDE_CORE:
        shutil.copy(PYODIDE_NPM / name, out / name)
    keep = {*PYODIDE_CORE, "pyodide-lock.json", *(p["file_name"] for p in wanted.values())}
    for path in out.iterdir():
        if path.name not in keep:
            path.unlink()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    WEB_OUT.mkdir(parents=True, exist_ok=True)
    PROMPT_OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(MAP, Path(tmp) / "active_map.yaml")
        config = Path(tmp) / "demo.yaml"
        write_demo_config(CONFIG, config)
        scene, garden = build_scene(MAP, config)
        (WEB_OUT / "scene.xml").write_text(scene, encoding="utf-8")
        shutil.copy(PARTS, WEB_OUT / "parts.json")
        write_plants(WEB_OUT / "plants", garden)
        write_brain(WEB_OUT / "brain.zip", config)
        shutil.copy(FARMBOT_LICENCE, WEB_OUT / "farmbot-license.txt")   # goes with scene.xml's parts
        prompt = classifier_prompt(config, Path(tmp))
    PROMPT_OUT.write_text(json.dumps({"prompt": prompt}, ensure_ascii=False, indent=1), encoding="utf-8")
    write_pyodide(WEB_OUT / "pyodide")
    files = [p for p in sorted(WEB_OUT.rglob("*")) if p.is_file()] + [PROMPT_OUT]
    for path in files:
        print(f"{path.stat().st_size / 1024:9.1f} KB  {path.relative_to(REPO).as_posix()}")
    print(f"{sum(p.stat().st_size for p in files) / 1e6:9.1f} MB  in total, before compression")


if __name__ == "__main__":
    main()
