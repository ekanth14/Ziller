"""The daily backup must hold the live trade records, prove that it restores, and never claim success when it does not."""
from __future__ import annotations

import json
import sqlite3
import zipfile
from datetime import datetime

import pytest

from cryptoscope.storage.sqlite import connect_database
from cryptoscope.telegram import notify
from scripts import daily_backup as d

NOW = datetime(2026, 12, 22, 20, 30)


@pytest.fixture
def root(tmp_path):
    for name in d.REQUIRED:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        db = connect_database(path)
        db.execute("CREATE TABLE trades(symbol TEXT, pnl REAL)")
        db.execute("INSERT INTO trades VALUES ('STRKUSDT', -0.02)")
        db.commit()
        db.close()
    (tmp_path / "work/runtime/lessons.json").write_text('{"active": 3}', encoding="utf-8")
    return tmp_path


@pytest.fixture
def alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda text, *a, **k: sent.append(text))
    return sent


def folder(root):
    return root / d.FOLDER


def test_the_zip_holds_every_record_and_leaves_nothing_else_behind(root, tmp_path_factory):
    result = d.back_up(root, NOW)
    assert result["passed"] and result["files"] == 3 and result["problems"] == {}
    assert [p.name for p in folder(root).iterdir()] == ["zillers-20261222-203000.zip"]
    out = tmp_path_factory.mktemp("restore")
    with zipfile.ZipFile(folder(root) / result["file"]) as z:
        assert sorted(z.namelist()) == sorted([*d.REQUIRED, "work/runtime/lessons.json"])
        z.extractall(out)
    db = sqlite3.connect(out / d.REQUIRED[0])
    assert db.execute("SELECT * FROM trades").fetchall() == [("STRKUSDT", -0.02)]
    db.close()


def test_rows_still_in_the_write_ahead_log_are_included_while_a_bot_is_connected(root):
    bot = connect_database(root / d.REQUIRED[0])
    bot.execute("INSERT INTO trades VALUES ('TRXUSDT', 0.05)")
    bot.commit()                                                       # still only in the -wal file
    bot.execute("INSERT INTO trades VALUES ('UNCOMMITTED', 1)")        # an open write must not block or leak in
    result = d.back_up(root, NOW)
    bot.rollback()
    bot.close()
    assert result["passed"]
    with zipfile.ZipFile(folder(root) / result["file"]) as z:
        z.extract(d.REQUIRED[0], root / "out")
    db = sqlite3.connect(root / "out" / d.REQUIRED[0])
    assert [r[0] for r in db.execute("SELECT symbol FROM trades")] == ["STRKUSDT", "TRXUSDT"]
    db.close()


def test_one_broken_file_is_reported_and_the_rest_is_still_saved(root, alerts):
    (root / "work/runtime/learning.db").write_bytes(b"not a database" * 100)
    assert d.main(["--root", str(root)]) == 1
    last = json.loads((folder(root) / "last_result.json").read_text(encoding="utf-8"))
    assert not last["passed"] and list(last["problems"]) == ["work/runtime/learning.db"] and last["files"] == 3
    assert len(alerts) == 1 and "learning.db" in alerts[0]


def test_a_missing_trade_journal_is_a_failure(root, alerts):
    (root / d.REQUIRED[0]).unlink()
    assert d.main(["--root", str(root)]) == 1
    assert "trading_journal.db (missing)" in alerts[0]


def test_a_zip_that_does_not_restore_is_a_failure(root, monkeypatch):
    real = zipfile.ZipFile.extractall

    def damaged(self, path, *a, **k):
        real(self, path, *a, **k)
        (path / "work/runtime/lessons.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(zipfile.ZipFile, "extractall", damaged)
    result = d.back_up(root, NOW)
    assert not result["passed"] and result["problems"] == {"work/runtime/lessons.json": "restored copy differs"}


def test_success_is_quiet_and_an_older_backup_is_never_replaced(root, alerts):
    assert d.main(["--root", str(root)]) == 0 and alerts == []
    d.back_up(root, NOW)
    before = (folder(root) / "zillers-20261222-203000.zip").read_bytes()
    with pytest.raises(FileExistsError):
        d.back_up(root, NOW)
    assert (folder(root) / "zillers-20261222-203000.zip").read_bytes() == before
