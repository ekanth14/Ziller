"""Assemble the files a GitHub release offers, from files tracked in git only, so no local secret or record can get in.

  python packaging/build_packages.py npm                              dist/release/ekanth14-ziller-<version>.tgz
  python packaging/build_packages.py windows --exe dist/ZILLERS.exe   dist/release/zillers-<version>-windows.zip

.github/workflows/release.yml runs this. The version comes from packaging/npm/package.json.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
OUT = ROOT / "dist" / "release"
FOLDERS = {"cryptoscope", "core", "config", "data", "integrations", "native", "ocaml", "rust", "scripts"}
FILES = {".env.example", "LICENSE"}


def version() -> str:
    return json.loads((PACKAGING / "npm" / "package.json").read_text(encoding="utf-8"))["version"]


def app_files() -> list[str]:
    """What the app needs to run: no tests, docs, website or git housekeeping."""
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode()
    result = []
    for name in filter(None, tracked.split("\0")):
        parts = name.split("/")
        wanted = parts[0] in FOLDERS if len(parts) > 1 else name in FILES or name.startswith("requirements")
        if wanted and "tests" not in parts and parts[-1] not in {".gitignore", ".gitkeep"}:
            result.append(name)
    return result


def stage(folder: Path) -> None:
    for name in app_files():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)


def build_npm() -> Path:
    folder = ROOT / "dist" / "npm"
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(PACKAGING / "npm", folder, ignore=shutil.ignore_patterns("test"))
    shutil.copy2(ROOT / "LICENSE", folder)
    stage(folder / "app")
    OUT.mkdir(parents=True, exist_ok=True)
    subprocess.run([shutil.which("npm"), "pack", "--silent", "--pack-destination", str(OUT)], cwd=folder, check=True)
    return OUT / f"ekanth14-ziller-{version()}.tgz"


def build_windows(exe: Path) -> Path:
    name = f"zillers-{version()}-windows"
    folder = ROOT / "dist" / name
    shutil.rmtree(folder, ignore_errors=True)
    stage(folder)
    shutil.copy2(exe, folder / "ZILLERS.exe")
    for extra in (PACKAGING / "windows").iterdir():
        shutil.copy2(extra, folder)
    for library in ("zillers_native.dll", "zillers_core.dll"):  # optional speed-ups; the app runs without them
        built = ROOT / "core" / "quant" / "_native" / library
        (folder / "core" / "quant" / "_native").mkdir(exist_ok=True)
        shutil.copy2(built, folder / "core" / "quant" / "_native")
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / f"{name}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                z.write(path, Path(name) / path.relative_to(folder))
    return target


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("package", choices=["npm", "windows"])
    ap.add_argument("--exe", type=Path, default=ROOT / "dist" / "ZILLERS.exe")
    args = ap.parse_args()
    print(build_npm() if args.package == "npm" else build_windows(args.exe.resolve()))
