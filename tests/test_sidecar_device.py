"""The decision-model sidecar runs on the Intel Arc GPU (PyTorch XPU) when it can, the CPU otherwise."""
import sys
import types

from cryptoscope.models_sidecar import server


def _fake_torch(monkeypatch, xpu):
    t = types.ModuleType("torch")
    t.xpu = types.SimpleNamespace(is_available=lambda: xpu)
    monkeypatch.setitem(sys.modules, "torch", t)


def test_auto_uses_the_gpu_only_when_torch_sees_it(monkeypatch):
    for k in ("ZILLERS_SIDECAR_DEVICE_THX02", "ZILLERS_SIDECAR_DEVICE_LAYA"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ZILLERS_SIDECAR_DEVICE", "auto")
    _fake_torch(monkeypatch, True)
    assert server.pick_device("laya") == "xpu"
    _fake_torch(monkeypatch, False)
    assert server.pick_device("laya") == "cpu"


def test_both_models_stay_on_the_cpu_unless_the_gpu_is_asked_for(monkeypatch):
    """The pre-GPU placement that ran THX-02 + Laya beside Ollama until 28 Nov; the GPU is opt-in."""
    for k in ("ZILLERS_SIDECAR_DEVICE", "ZILLERS_SIDECAR_DEVICE_THX02", "ZILLERS_SIDECAR_DEVICE_LAYA"):
        monkeypatch.delenv(k, raising=False)
    _fake_torch(monkeypatch, True)
    assert server.pick_device("thx02") == "cpu" and server.pick_device("laya") == "cpu"
    monkeypatch.setenv("ZILLERS_SIDECAR_DEVICE_THX02", "xpu")
    assert server.pick_device("thx02") == "xpu"
    monkeypatch.setenv("ZILLERS_SIDECAR_DEVICE", "auto")
    assert server.pick_device("laya") == "xpu"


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


def test_models_that_do_not_fit_in_free_ram_are_skipped_not_loaded(monkeypatch):
    from cryptoscope.agents.decision_models import SidecarManager
    monkeypatch.setenv("ZILLERS_SIDECAR_RAM_CHECK", "1")
    mgr = SidecarManager(wsl=False)
    assert mgr.plan(["thx02", "laya"], available_gb=16.0) == (["laya", "thx02"], {})
    load, skipped = mgr.plan(["thx02", "laya"], available_gb=4.0)         # START ALL beside Ollama + desktop apps
    assert load == ["laya"] and "needs ~10.7 GB" in skipped["thx02"] and "4.0 GB free" in skipped["thx02"]
    assert mgr.plan(["thx02", "laya"], available_gb=2.0)[0] == []
    monkeypatch.setenv("ZILLERS_SIDECAR_RAM_CHECK", "0")
    assert mgr.plan(["thx02", "laya"], available_gb=2.0) == (["thx02", "laya"], {})


def test_start_all_warns_about_a_skipped_model_instead_of_waiting_for_it(monkeypatch):
    from cryptoscope.desk import startup

    class Mgr:
        skipped = {"thx02": "skipped: needs ~9.5 GB of RAM, Windows has 4.0 GB free"}

        def installed(self):
            return {"venv": True, "weights": {"thx02": True, "laya": True}, "runtime": "wsl"}

        def start(self):
            return {"ok": True, "models": ["laya"], "skipped": self.skipped}

        def status(self):
            return {"health": {"models": {"laya": {"loaded": True, "load_s": 4.0, "device": "xpu", "error": None}}}}
    monkeypatch.setattr("cryptoscope.agents.consensus.resolve_debate_model", lambda: "debate:12b")

    class Panel:
        host = "http://127.0.0.1:9"

        def models(self):
            return []
    checks = {c.key: c for c in startup.build_default_checks(
        "PAPER", kill_switch=None, risk_governor=None, fleet=None, autopilot=None, scanner=None, paper_bots=None,
        llm_panel=Panel(), laya_evaluator=None, klines=None, telegram_status=lambda: {}, decision_sidecar=Mgr(),
        sidecar_wait_s=5)}
    status, detail = checks["sidecar"].fn()
    assert status == "warn" and "laya loaded in 4.0 s on GPU" in detail and "thx02 skipped" in detail
    status, detail = checks["meta:thx02"].fn()
    assert status == "warn" and "9.5 GB" in detail


def _running_sidecar(monkeypatch, mgr, loaded):
    """A sidecar that is up and holds `loaded`; installed weights for both models."""
    from cryptoscope.agents import decision_models as dm
    monkeypatch.setattr(mgr, "installed", lambda: {"venv": True, "weights": {"thx02": True, "laya": True},
                                                   "runtime": "wsl"})
    monkeypatch.setattr(dm.MetaLabeler, "health",
                        lambda self: {"running": True, "models": {n: {"loaded": True} for n in loaded}})
    monkeypatch.setattr(mgr, "running", lambda: True)
    stops = []
    monkeypatch.setattr(mgr, "stop", lambda: stops.append(1) or (_ for _ in ()).throw(RuntimeError("restart")))
    return stops


def test_a_running_sidecar_without_thx02_restarts_with_it_once_it_fits(monkeypatch):
    """THX-02 skipped at a busy moment is loaded by a later START ALL when the RAM is there, not never."""
    import pytest
    from cryptoscope.agents.decision_models import SidecarManager
    monkeypatch.setenv("ZILLERS_SIDECAR_RAM_CHECK", "1")
    mgr = SidecarManager(wsl=True)
    stops = _running_sidecar(monkeypatch, mgr, ["laya"])
    monkeypatch.setattr(mgr, "plan", lambda names, available_gb=None, extra_gb=0.0:
                        SidecarManager.plan(mgr, names, available_gb=4.0, extra_gb=extra_gb))
    out = mgr.start()                                       # 4 GB free + Laya's 1.5: THX-02 still does not fit
    assert out["already"] and out["skipped"]["thx02"].startswith("skipped: needs ~10.7 GB") and not stops
    monkeypatch.setattr(mgr, "plan", lambda names, available_gb=None, extra_gb=0.0:
                        SidecarManager.plan(mgr, names, available_gb=12.5, extra_gb=extra_gb))
    with pytest.raises(RuntimeError, match="restart"):      # now it fits: the sidecar is restarted with both
        mgr.start()
    assert stops == [1]


def test_a_sidecar_holding_every_model_is_kept(monkeypatch):
    from cryptoscope.agents.decision_models import SidecarManager
    mgr = SidecarManager(wsl=True)
    mgr.skipped = {"thx02": "old reason"}
    stops = _running_sidecar(monkeypatch, mgr, ["laya", "thx02"])
    out = mgr.start()
    assert out["already"] and out["skipped"] == {} and mgr.skipped == {} and not stops


def test_ollama_trim_is_windows_only_and_can_be_turned_off(monkeypatch):
    from cryptoscope.agents import decision_models as dm
    monkeypatch.setenv("ZILLERS_TRIM_OLLAMA", "0")
    assert dm.trim_ollama_runners() == 0.0
    seen = []
    monkeypatch.setattr(dm, "trim_ollama_runners", lambda: seen.append(1) or 0.0)
    monkeypatch.setenv("ZILLERS_SIDECAR_RAM_CHECK", "1")
    dm.SidecarManager(wsl=False).plan(["laya"], available_gb=8.0)     # a given figure: nothing to measure
    assert seen == []
    dm.SidecarManager(wsl=False).plan(["laya"])                      # measuring: Ollama's spare copy goes first
    assert seen == [1]


def test_laya_moves_to_the_cpu_when_thx02_loads_beside_it(monkeypatch, tmp_path):
    """GPU Laya holds ~6.5 GB on this iGPU, CPU Laya 2.6 GB: next to THX-02 that decides whether both fit."""
    from cryptoscope.agents import decision_models as dm
    for k in ("ZILLERS_SIDECAR_DEVICE", "ZILLERS_SIDECAR_DEVICE_LAYA"):
        monkeypatch.delenv(k, raising=False)
    launched = {}

    class Proc:
        pid = 1

        def poll(self):
            return None
    monkeypatch.setattr(dm.subprocess, "Popen", lambda cmd, env, **kw: launched.update(env) or Proc())
    monkeypatch.setattr(dm.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(dm.MetaLabeler, "health", lambda self: {"running": False})
    for both, device in ((True, "cpu"), (False, None)):
        launched.clear()
        mgr = dm.SidecarManager(wsl=True, runtime_file=tmp_path / f"s{both}.json")
        mgr.log_path = tmp_path / "sidecar.log"
        monkeypatch.setattr(mgr, "installed", lambda: {"venv": True, "weights": {"thx02": True, "laya": True},
                                                       "runtime": "wsl"})
        monkeypatch.setattr(mgr, "plan", lambda names, available_gb=None, extra_gb=0.0, b=both:
                            (["laya", "thx02"] if b else ["laya"], {}))
        mgr.start()
        assert launched.get("ZILLERS_SIDECAR_DEVICE_LAYA") == device


def test_the_ram_check_is_off_by_default_so_thx02_is_never_skipped_for_low_free_ram(monkeypatch):
    """28 Nov: the check skipped THX-02 at 4 GB free although it loads in 6 s there (weights come via page cache)."""
    from cryptoscope.agents.decision_models import SidecarManager
    monkeypatch.delenv("ZILLERS_SIDECAR_RAM_CHECK", raising=False)
    assert SidecarManager(wsl=False).plan(["thx02", "laya"], available_gb=1.0) == (["thx02", "laya"], {})


def test_a_manager_that_knows_no_sidecar_never_kills_the_live_one(monkeypatch, tmp_path):
    """28 Nov: tests/test_master_kill.py pressed the kill switch on a test dashboard whose SidecarManager ran
    `pkill -f models_sidecar/server.py` in WSL, so every full test run stopped the live THX-02 + Laya sidecar."""
    from cryptoscope.agents import decision_models as dm
    calls = []
    monkeypatch.setattr(dm.subprocess, "run", lambda cmd, **k: calls.append(cmd))
    monkeypatch.setattr(dm, "RUNTIME_FILE", tmp_path / "isolated.json")
    mgr = dm.SidecarManager(wsl=True)
    assert mgr.runtime_file == tmp_path / "isolated.json"          # follows the patched path, not the import-time one
    mgr.stop()
    assert calls == []                                            # no process, no runtime file: WSL left alone
    mgr.runtime_file.write_text("{}")                             # a sidecar this install started earlier
    mgr.stop()
    assert len(calls) == 1 and "pkill" in calls[0][-1] and not mgr.runtime_file.exists()
