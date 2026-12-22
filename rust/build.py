"""Build the optional Rust core (rust/, no dependencies) and put it where the loader looks for it.

Usage:  python rust/build.py [--out DIR]

Output (default core/quant/_native/): zillers_core.dll | libzillers_core.so | libzillers_core.dylib
Needs cargo (https://rustup.rs). The library is optional: ZILLERS runs the Python code when it is absent.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CRATE = ROOT / "rust"


def lib_name() -> str:
    if sys.platform.startswith("win"):
        return "zillers_core.dll"
    return "libzillers_core.dylib" if sys.platform == "darwin" else "libzillers_core.so"


def build(out_dir: Path) -> Path:
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
    subprocess.run([cargo, "build", "--release", "--locked"], cwd=CRATE, check=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    target, fresh = out_dir / lib_name(), out_dir / (lib_name() + ".new")
    shutil.copy2(CRATE / "target" / "release" / lib_name(), fresh)
    try:
        os.replace(fresh, target)
    except PermissionError:     # a running ZILLERS has the old library open: Windows allows renaming it, not replacing it
        old = out_dir / (lib_name() + ".old")
        old.unlink(missing_ok=True)
        os.replace(target, old)
        os.replace(fresh, target)
        print("ZILLERS is running with the previous library; restart it to use this one.")
    return target


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "core" / "quant" / "_native")
    print(build(ap.parse_args().out))
