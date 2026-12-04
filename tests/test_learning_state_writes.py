"""The learning agent's state files stay whole, and tests never run it on the live work/runtime.

Regression for 28 Nov 23:39: test dashboards each started a learning agent on work/runtime; their reviews wrote
adapt_state.json through one shared "adapt_state.tmp" at the same time, the file ended in a stray "}", and START ALL
showed "Self-improving loop ... last adapt never".
"""
import json
import threading


def test_concurrent_writers_always_leave_a_whole_json_file(tmp_path):
    from cryptoscope.learning.adapt import _write_json
    target = tmp_path / "adapt_state.json"
    errors = []

    def writer(n):
        try:
            for i in range(40):
                _write_json(target, {"writer": n, "i": i, "pad": "x" * (n * 97 + i)})   # different sizes per writer
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
    threads = [threading.Thread(target=writer, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    doc = json.loads(target.read_text(encoding="utf-8"))         # never "Extra data"
    assert set(doc) == {"writer", "i", "pad"}
    assert not list(tmp_path.glob("*.tmp"))                       # no temp files left behind


def test_test_dashboards_do_not_start_the_learning_agent():
    import os
    assert os.environ.get("ZILLERS_LEARNING") == "0"              # set for every test by tests/conftest.py
