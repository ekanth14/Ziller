"""Root tests get the same isolation as cryptoscope/tests: never touch production governor state."""
import pytest

from cryptoscope.security.halt_state import GovernorState


@pytest.fixture(autouse=True)
def isolated_governor_state(tmp_path, monkeypatch):
    path = tmp_path / "governor.db"
    monkeypatch.setenv("GOVERNOR_STATE_DB", str(path))
    monkeypatch.delenv("TRADING_MODE", raising=False)
    monkeypatch.setenv("ZILLERS_ANALYSTS", "0")        # news / market-data analysts make network calls; tests opt in
    monkeypatch.setenv("ZILLERS_ENTRY_MODE", "taker")  # never the live paper account's maker / BNB settings
    monkeypatch.setenv("ZILLERS_BNB_FEES", "0")
    monkeypatch.setenv("ZILLERS_MEMES", "0")  # meme sleeve fetches live tickers; tests opt in
    from cryptoscope.agents import decision_models
    monkeypatch.setattr(decision_models, "RUNTIME_FILE", tmp_path / "no_sidecar.json")   # never the live sidecar
    GovernorState(path).resume_local_admin(admin_reauthenticated=True, actor="isolated-test-admin")
