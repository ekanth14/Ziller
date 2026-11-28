"""The decision-model sidecar runs on the Intel Arc GPU (PyTorch XPU) when it can, the CPU otherwise."""
import sys
import types

from cryptoscope.models_sidecar import server


def _fake_torch(monkeypatch, xpu):
    t = types.ModuleType("torch")
    t.xpu = types.SimpleNamespace(is_available=lambda: xpu)
    monkeypatch.setitem(sys.modules, "torch", t)


def test_auto_uses_the_gpu_only_when_torch_sees_it(monkeypatch):
    for k in ("ZILLERS_SIDECAR_DEVICE", "ZILLERS_SIDECAR_DEVICE_THX02", "ZILLERS_SIDECAR_DEVICE_LAYA"):
        monkeypatch.delenv(k, raising=False)
    _fake_torch(monkeypatch, True)
    assert server.pick_device("laya") == "xpu"
    _fake_torch(monkeypatch, False)
    assert server.pick_device("laya") == "cpu"


def test_thx02_stays_on_the_cpu_beside_ollama_unless_asked(monkeypatch):
    for k in ("ZILLERS_SIDECAR_DEVICE", "ZILLERS_SIDECAR_DEVICE_THX02"):
        monkeypatch.delenv(k, raising=False)
    _fake_torch(monkeypatch, True)
    assert server.pick_device("thx02") == "cpu"
    monkeypatch.setenv("ZILLERS_SIDECAR_DEVICE_THX02", "xpu")
    assert server.pick_device("thx02") == "xpu"


def test_operator_can_force_cpu_globally_or_per_model(monkeypatch):
    _fake_torch(monkeypatch, True)
    monkeypatch.setenv("ZILLERS_SIDECAR_DEVICE", "cpu")
    assert server.pick_device("laya") == "cpu"
    monkeypatch.setenv("ZILLERS_SIDECAR_DEVICE", "auto")
    monkeypatch.setenv("ZILLERS_SIDECAR_DEVICE_LAYA", "cpu")
    assert server.pick_device("laya") == "cpu" and server.pick_device("thx02") == "xpu"   # global "auto" set


def test_no_torch_means_cpu(monkeypatch):
    monkeypatch.delenv("ZILLERS_SIDECAR_DEVICE", raising=False)
    monkeypatch.setitem(sys.modules, "torch", None)       # import torch raises ImportError
    assert server.pick_device("thx02") == "cpu"


def test_gpu_load_failure_falls_back_to_cpu(monkeypatch):
    calls = []

    def loader():
        dev = server.pick_device("fake")
        server.DEVICES["fake"] = dev
        calls.append(dev)
        if dev == "xpu":
            raise RuntimeError("UR_RESULT_ERROR_OUT_OF_DEVICE_MEMORY")
        return "model"
    _fake_torch(monkeypatch, True)
    monkeypatch.delenv("ZILLERS_SIDECAR_DEVICE", raising=False)
    monkeypatch.delenv("ZILLERS_SIDECAR_DEVICE_FAKE", raising=False)
    monkeypatch.setitem(server.LOADERS, "fake", (loader, lambda m, s, q: {}))
    slot = server.Slot("fake")
    assert slot.get() == "model" and calls == ["xpu", "cpu"]
    h = slot.health()
    assert h["device"] == "cpu" and h["loaded"] and h["error"] is None   # START ALL treats any error as a failure
    assert "GPU memory full" in h["note"]


def test_gpu_models_warm_up_before_reporting_loaded_cpu_models_do_not(monkeypatch):
    asked = []

    def ask(m, s, q):
        asked.append(s)
        if len(asked) == 1:
            raise RuntimeError("warm-up hiccup")          # ignored: the model still loads
        return {}
    monkeypatch.setitem(server.LOADERS, "fake", (lambda: "model", ask))
    monkeypatch.setitem(server.DEVICES, "fake", "cpu")
    server._warm_up("fake", "model")
    assert asked == []
    monkeypatch.setitem(server.DEVICES, "fake", "xpu")
    server._warm_up("fake", "model")
    server._warm_up("fake", "model")
    assert asked == [server.WARM_UP_STATE] * 2
