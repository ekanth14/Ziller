"""What a release publishes: complete enough to run, and nothing that belongs to one person's computer."""
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
import build_packages  # noqa: E402


def test_package_holds_what_the_app_opens_and_nothing_private():
    files = build_packages.app_files()
    assert {"cryptoscope/dashboard/__main__.py", "core/quant/rustcore.py", "config/research.json", ".env.example", "requirements.txt",
            "scripts/zillers_keepalive.ps1", "scripts/zillers_stop.ps1", "integrations/clodds-risk/cli.mjs", "LICENSE"} <= set(files)
    private = re.compile(r"(^|/)(\.env|credentials|work|tests|\.claude)(/|$)|\.(db|sqlite3?|log|pem|key)$")
    assert [f for f in files if private.search(f)] == []
    texts = ((f, (ROOT / f).read_text(encoding="utf-8", errors="ignore")) for f in files if not f.endswith((".png", ".webp", ".woff2", ".ico")))
    assert [f for f, text in texts if re.search(r"C:[\\/]+Users[\\/]+(?!<|you\b|x y)\w", text)] == []


def test_docs_name_the_version_that_is_published():
    version = build_packages.version()
    for name in ("README.md", "packaging/npm/README.md", "packaging/RELEASE_NOTES.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert set(re.findall(r"ekanth14-ziller-(\d+\.\d+\.\d+)\.tgz", text)) == {version}, name


def test_docker_build_cannot_see_settings_or_records():
    rules = [r for r in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines() if r and not r.startswith("#")]
    copied = re.findall(r"^COPY (?:--chown=\S+ )?([\w.]+) \.", (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.M)
    assert rules[0] == "*" and {r[1:] for r in rules if r.startswith("!")} == set(copied)


def test_requirements_cover_everything_the_app_loads_at_start():
    """Found on 2026-12-23: joblib and lightgbm were missing, so a fresh install could not open the dashboard."""
    listed = {re.split(r"[=<>;\s]", line)[0].lower() for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
              if line.strip() and not line.startswith("#")}
    comes_with = {"sklearn": "scikit-learn", "telegram": "python-telegram-bot", "pandas_ta_classic": "pandas-ta-classic", "pandas": "pandas-ta-classic"}
    # Run on their own, each with its own requirements: engine workers, the terminal UI and model training.
    separate = ("cryptoscope/engines/workers/", "cryptoscope/tui/", "cryptoscope/research/laya/train_evaluate.py")
    missing = set()
    for name in build_packages.app_files():
        if not name.startswith(("cryptoscope/", "core/")) or not name.endswith(".py") or name.startswith(separate):
            continue
        for node in ast.parse((ROOT / name).read_text(encoding="utf-8")).body:
            modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
            for module in {m.split(".")[0] for m in modules} - set(sys.stdlib_module_names) - {"cryptoscope", "core"}:
                if comes_with.get(module, module).lower() not in listed:
                    missing.add((module, name))
    assert missing == set()
