"""Configuration of the whole system."""

from dataclasses import FrozenInstanceError, asdict, replace

import pytest

from helix.conflict.detector import DetectorConfig
from helix.workspace import ClientConfig, WorkspaceConfig


def test_client_defaults():
    assert asdict(WorkspaceConfig().client) == {
        "style": "full", "lookup_chars": 700, "notice_chars": 900, "early_line": True, "sync_on_notice": True}
    assert replace(ClientConfig(), style="lean").style == "lean"
    with pytest.raises(FrozenInstanceError):
        WorkspaceConfig().client.style = "lean"


@pytest.mark.parametrize("bad", [
    {"style": "brief"}, {"style": ""}, {"lookup_chars": 0}, {"notice_chars": -1}, {"notice_chars": 900.0},
    {"lookup_chars": True}, {"early_line": "false"}, {"sync_on_notice": None}])
def test_client_refuses_nonsense(bad):
    with pytest.raises(ValueError, match=next(iter(bad))):
        ClientConfig(**bad)


def test_rebinding_is_an_ablation():
    off = WorkspaceConfig.ablate("rebinding")
    assert WorkspaceConfig().detector.rebinding and off == WorkspaceConfig(detector=DetectorConfig(rebinding=False))
    with pytest.raises(ValueError, match="unknown"):
        WorkspaceConfig.ablate("rebinding", "client")


def test_client_settings_reach_the_context_engine_and_the_manager(tmp_path):
    import subprocess
    from dataclasses import replace

    from helix.workspace import Workspace, WorkspaceConfig

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    cfg = WorkspaceConfig()
    cfg.client = replace(cfg.client, style="lean", lookup_chars=300, notice_chars=400)
    ws = Workspace(tmp_path, config=cfg)
    assert ws.context.lookup_chars == 300
    assert ws.manager.client is cfg.client
    ws.close()


def test_witness_check_is_off_unless_the_caller_switches_it_on(tmp_path):
    import subprocess

    from helix.witness import WitnessChecker
    from helix.witness.config import WitnessConfig
    from helix.workspace import Workspace

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    # a repository must not be able to have its reader's code sent away
    (tmp_path / ".helix.yml").write_text("witness:\n  enabled: true\nwitness_delay: 0\n")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "one"],
                   cwd=tmp_path, check=True)
    with Workspace(tmp_path) as ws:
        assert not ws.config.witness.enabled and ws.witness is None
        assert ws.manager.check_witnesses() == [] and ws.manager._witnesses is None
    with Workspace(tmp_path, WorkspaceConfig(witness=WitnessConfig(enabled=True))) as ws:
        assert isinstance(ws.witness, WitnessChecker) and ws.manager._witnesses is not None
        assert ws.manager.check_witnesses() == []  # nothing open, so nothing is asked
