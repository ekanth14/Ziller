"""Daily local backup of ZILLERS' live records: one zip a day in work/backups/daily, proven to restore.

    .venv/Scripts/python.exe scripts/daily_backup.py

Copies the databases and small record files of work/runtime plus data/orders.db while ZILLERS keeps running, zips
them, unpacks the zip again and compares every file with what was copied. Only a zip that passes counts as a backup.
Nothing is ever deleted or restored automatically: to restore, stop ZILLERS and copy files out of the zip.
The zips hold the login database (hashed passwords), so they stay in work/, which git ignores.

Windows Task Scheduler runs it every day (scripts/schedule_daily_backup.ps1). A failure exits with 1, is written to
work/backups/daily/last_result.json and is sent to the owner's own alert channel.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cryptoscope.ops.databases import logical_fingerprint  # noqa: E402
from cryptoscope.storage.sqlite import connect_database  # noqa: E402

FOLDER = "work/backups/daily"
REQUIRED = ("work/runtime/trading_journal.db", "work/runtime/orchestrator_execution.db")   # the trade history itself


def live_files(root: Path) -> list[Path]:
    runtime = root / "work/runtime"
    found = [p for pattern in ("*.db", "*.json", "*.jsonl") for p in runtime.glob(pattern)]
    return sorted(p for p in [*found, root / "data/orders.db"] if p.is_file())


def fingerprint(path: Path) -> str:
    """Contents of a file; for a database its rows, after SQLite's own integrity check."""
    if path.suffix != ".db":
        return hashlib.sha256(path.read_bytes()).hexdigest()
    with closing(sqlite3.connect(path)) as db:
        state = db.execute("PRAGMA integrity_check").fetchone()[0]
        if state != "ok":
            raise ValueError("integrity check failed")
        return logical_fingerprint(db)


def copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix != ".db":
        shutil.copy2(source, target)
        return
    with closing(connect_database(source, readonly=True)) as live, closing(sqlite3.connect(target)) as copy:
        live.backup(copy)                                    # one consistent snapshot, also while a bot is writing
        copy.execute("PRAGMA journal_mode=DELETE")           # a single file, without -wal and -shm companions


def back_up(root: Path = ROOT, now: datetime | None = None) -> dict:
    """Make and verify one backup. Returns {at, passed, file, files, size_mb, problems}; one bad file never stops it."""
    now = now or datetime.now()
    folder = root / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"zillers-{now:%Y%m%d-%H%M%S}.zip"
    problems: dict[str, str] = {}
    prints: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=folder, ignore_cleanup_errors=True) as tmp:
        copies, restored, partial = Path(tmp, "copies"), Path(tmp, "restored"), Path(tmp, "backup.zip")
        for source in live_files(root):
            name = source.relative_to(root).as_posix()
            try:
                copy_file(source, copies / name)
                prints[name] = fingerprint(copies / name)
            except Exception as exc:                         # one unreadable file must not lose the others
                problems[name] = type(exc).__name__
        for name in REQUIRED:
            if name not in prints:
                problems.setdefault(name, "missing")
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as z:
            for name in prints:
                z.write(copies / name, name)
        with zipfile.ZipFile(partial) as z:
            z.extractall(restored)
        for name, before in prints.items():
            try:
                if fingerprint(restored / name) != before:
                    problems[name] = "restored copy differs"
            except Exception as exc:
                problems[name] = f"restore failed: {type(exc).__name__}"
        if target.exists():
            raise FileExistsError(target.name)               # never replace an older backup
        os.replace(partial, target)
    return {"at": now.isoformat(timespec="seconds"), "passed": not problems, "file": target.name, "files": len(prints),
            "size_mb": round(target.stat().st_size / 1e6, 1), "problems": problems}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Back up ZILLERS' live records once.")
    parser.add_argument("--root", type=Path, default=ROOT)
    root = parser.parse_args(argv).root.resolve()
    try:
        result = back_up(root)
    except Exception as exc:
        result = {"at": datetime.now().isoformat(timespec="seconds"), "passed": False, "file": None,
                  "problems": {"backup": type(exc).__name__}}
    line = json.dumps(result)
    try:
        folder = root / FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "last_result.json").write_text(line, encoding="utf-8")
        with open(folder / "history.jsonl", "a", encoding="utf-8") as log:
            log.write(line + "\n")
    except OSError:
        pass                                                 # e.g. a full disk: the alert below still goes out
    if sys.stdout:                                           # None under pythonw, which the daily task uses
        print(line)
    if not result["passed"]:
        try:
            from cryptoscope.telegram.notify import send
            send("ZILLERS daily backup failed: " + ", ".join(f"{k} ({v})" for k, v in list(result["problems"].items())[:5]))
        except Exception:
            pass
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
