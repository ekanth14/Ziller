"""Create the isolated environments for the Lab's research engines (work/environments/<name>).

    python scripts/setup_engines.py                 # all four
    python scripts/setup_engines.py vectorbt nautilus

Each engine gets its own Python 3.12 environment (uv when available, else venv + pip) with pinned versions from
cryptoscope/engines/runner.py ENGINES, then a probe import checks that its compiled parts load on this machine.
The app's .venv is never touched: these engines pin numpy / pandas / numba / torch / tensorflow differently.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cryptoscope.engines.runner import ENGINES, setup  # noqa: E402


def main(argv):
    names = argv or list(ENGINES)
    bad = [n for n in names if n not in ENGINES]
    if bad:
        print(f"unknown engine(s): {', '.join(bad)}; choose from {', '.join(ENGINES)}")
        return 2
    ok = True
    for name in names:
        print(f"setting up {name}: {', '.join(ENGINES[name]['packages'])}")
        ok = setup(name) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
