"""A stuck drive must never freeze /api/system/metrics (it once hung on an empty CD-ROM drive)."""
import os
import threading
import time

import pytest

from cryptoscope.desk import system_monitor as sm


def test_slow_drive_does_not_block_and_fills_cache_later(monkeypatch):
    release = threading.Event()

    def slow_mounts():
        release.wait(10)
        return [(os.path.abspath(os.sep), "")]

    monkeypatch.setattr(sm, "_fixed_mounts", slow_mounts)
    monkeypatch.setattr(sm, "DISK_WAIT", 0.2)
    m = sm.SystemMonitor()
    t0 = time.perf_counter()
    assert m.disks() == []                          # no data yet, but the request returns
    assert m.disks() == []                          # a second call does not start another worker
    assert time.perf_counter() - t0 < 1.0
    release.set()
    m._disk_worker.join(5)
    rows = m.disks()
    assert len(rows) == 1 and rows[0]["total_gb"] > 0 and 0 <= rows[0]["percent"] <= 100


@pytest.mark.skipif(os.name != "nt", reason="Windows drive types")
def test_only_fixed_drives_are_queried():
    mounts = [m for m, _ in sm._fixed_mounts()]
    assert mounts and all(len(m) == 3 and m.endswith(":\\") for m in mounts)
    import ctypes
    assert all(ctypes.windll.kernel32.GetDriveTypeW(m) == sm.DRIVE_FIXED for m in mounts)


def test_subst_and_duplicate_volumes_are_listed_once():
    """6 Dec: Android Studio's `subst Y: C:\...\Android\Sdk` showed C: twice on the System page."""
    from cryptoscope.desk.system_monitor import _unique_volumes
    serials = {"C:\\": 111, "D:\\": 222, "E:\\": 111, "Y:\\": 111, "Z:\\": None}
    out = _unique_volumes(["C:\\", "D:\\", "E:\\", "Y:\\", "Z:\\"], lambda d: d == "Y:\\", serials.get)
    assert out == ["C:\\", "D:\\", "Z:\\"]          # Y: subst skipped, E: same volume as C:, unknown serial kept
