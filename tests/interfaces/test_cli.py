import json
import os
import subprocess
import sys
from pathlib import Path

import fakes
import pytest

from helix.cli import githooks
from helix.core.models import Notification
from helix.sdk import HelixError

HERE = Path(__file__).parent


def cli(repo, *args, code=0, stdin="", cwd=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HELIX_")}
    p = subprocess.run([sys.executable, str(HERE / "run_fake.py"), "cli", str(repo), *args], input=stdin,
                       capture_output=True, text=True, cwd=cwd, env=env)
    assert p.returncode == code, p.stdout + p.stderr
    return p.stdout


def git(cwd, *args, code=0):
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    assert p.returncode == code, p.stderr
    return p.stdout + p.stderr


def test_init_never_overwrites(repo):
    assert "wrote" in cli(repo, "init")
    (repo / ".helix.yml").write_text("mine")
    assert "kept" in cli(repo, "init")
    assert (repo / ".helix.yml").read_text() == "mine"
    assert git(repo, "status", "--porcelain").split() == ["??", ".helix.yml"]


def test_transaction_flow_and_exit_codes(repo):
    one = json.loads(cli(repo, "tx", "register", "one", "-w", "a.py::price", "--agent", "alice", "--json"))
    two = json.loads(cli(repo, "tx", "register", "two", "-w", "a.py::price", "--no-worktree", "--json"))
    assert [t["id"] for t in json.loads(cli(repo, "tx", "list", "--json"))] == [one["id"], two["id"]]
    # inside a worktree the transaction is implied, and the main repository's store is used
    assert json.loads(cli(one["worktree"], "tx", "show", "--json"))["transaction"]["id"] == one["id"]
    cli(repo, "tx", "show", code=2)
    cli(repo, "tx", "propose", one["id"], code=1)
    cli(repo, "tx", "commit", one["id"], code=2)
    cli(repo, "verify", one["id"])
    out = " ".join(cli(repo, "verify", one["id"], two["id"], code=1).split())
    assert "never exercised by a passing test" in out and "could not be determined" in out and "does not show that it is comp" in out
    assert "basis: policy auto" in out and out.count("basis:") == 1
    assert "basis: policy full" in cli(repo, "verify", one["id"], two["id"], "--policy", "full", code=1)
    cli(repo, "verify", one["id"], "--policy", "nosuch", code=2)
    cli(repo, "ci", "check", "--base", "HEAD", "--policy", "full", code=2)  # means nothing without --verify
    assert "recorded 3 tests" in cli(repo, "coverage", "record")
    assert "did not finish" in cli(repo, "coverage", "record", "--timeout", "5", code=1)
    assert json.loads(cli(repo, "status", "--json"))["conflicts"][0]["status"] == "detected"
    note = json.loads(cli(repo, "notifications", "--json"))[0]["id"]
    assert "  | " in cli(repo, "notifications") and "Advice only" in cli(repo, "schedule")
    assert json.loads(cli(repo, "notifications", "--ack", note, "--json")) == []
    assert "Adopted" in cli(repo, "schedule", "--adopt")


def test_reads_and_untrusted_text(repo, monkeypatch):
    from types import ModuleType

    from typer.testing import CliRunner

    from helix.cli.main import app

    module = ModuleType("helix.workspace")
    module.Workspace = fakes.workspace
    monkeypatch.setitem(sys.modules, "helix.workspace", module)

    def cli(repo, *args, code=0):  # in process: this test makes about thirty calls
        r = CliRunner().invoke(app, ["-C", str(repo), *args])
        assert r.exit_code == code, r.output
        return r.stdout

    for args in (["scan"], ["status"], ["graph", "query", "price"], ["graph", "show", "a.py::price"],
                 ["impact", "a.py::price"], ["diff"], ["timeline"], ["track", "a.py::price"], ["conflicts"],
                 ["suspects", "a.py::price", "HEAD"], ["hotspots"], ["drift"],
                 ["contracts"], ["memory", "list"], ["context", "a task"], ["schedule"]):
        assert cli(repo, *args)
        json.loads(cli(repo, *args, "--json"))
    assert "\x1b[2J" not in cli(repo, "timeline")
    # what was not examined is never shown as a result
    out = cli(repo, "timeline")
    assert "not examined" in out.split("old")[1] and "Older commits exist" in out
    out = cli(repo, "suspects", "a.py::price", "HEAD")
    assert "likely" in out and "UNSEEN" not in out and "0.00" not in out and "1 of 2 commits were not examined" in out
    assert "earlier history is unknown" in cli(repo, "track", "a.py::price")
    assert "earlier drift is unknown" in cli(repo, "drift")
    cli(repo, "graph", "show", "missing", code=2)
    cli(repo, "memory", "add", "t", "b", code=2)  # no evidence
    cli(repo, "memory", "add", "t", "b", "--evidence", "commit:c0")


# --------------------------------------------------------------------------- Git hooks


def test_hooks_preserve_existing_and_never_block_by_default(repo, tmp_path):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    old = repo / ".git" / "hooks" / "pre-push"
    old.parent.mkdir(exist_ok=True)
    old.write_text(f"#!/bin/sh\ncat > '{tmp_path}/refs'\necho \"$1\" > '{tmp_path}/arg'\n"
                   f"[ ! -e '{tmp_path}/veto' ]\n")
    old.chmod(0o755)
    original = old.read_text()

    assert any("existing hook kept" in x for x in githooks.install(repo))
    githooks.install(repo)  # again: must not wrap itself
    git(repo, "push", "-q", "origin", "main")
    assert (tmp_path / "refs").read_text().startswith("refs/heads/main") and (tmp_path / "arg").read_text() == "origin\n"
    (tmp_path / "veto").touch()  # the earlier hook can still refuse
    git(repo, "push", "-q", "origin", "main:other", code=1)

    assert set(githooks.uninstall(repo)) == {"pre-push", "post-commit"}
    assert old.read_text() == original and not (repo / ".git/hooks/post-commit").exists()
    assert githooks.uninstall(repo) == []


@pytest.mark.parametrize("block", [False, True])
def test_pre_push_blocks_only_when_asked(repo, tmp_path, block):
    ws = fakes.workspace(repo)
    one = ws.manager.register("a", "one", intended_writes=[fakes_write("a.py::price")])
    ws.manager.register("b", "two", intended_writes=[fakes_write("a.py::price")], create_worktree=False)
    ws.store.close()
    githooks.install(repo, block)
    # Same script, but calling the CLI over the fake workspace.
    hook = repo / ".git" / "hooks" / "pre-push"
    hook.write_text(hook.read_text().replace("-m helix.cli", f"'{HERE / 'run_fake.py'}' cli ."))
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    out = git(one.worktree, "push", str(remote), "HEAD:refs/heads/x", code=1 if block else 0)
    assert "both write a.py::price" in out and ("push refused" in out) == block


def fakes_write(symbol):
    from helix.core.models import WriteEntry

    return WriteEntry(symbol_id=symbol)


def test_hooks_respect_a_hook_manager(repo):
    git(repo, "config", "core.hooksPath", ".husky")
    with pytest.raises(HelixError, match="hook manager"):
        githooks.install(repo)


# ------------------------------------------------------------------- Claude Code hooks


def test_claude_code_hooks(repo):
    ws = fakes.workspace(repo)
    tx = ws.manager.register("a", "one")
    ws.store.put(Notification(tx_id=tx.id, severity="critical", message="price changed", action="rebase"))
    ws.store.close()

    def hook(event, *flags, **extra):
        out = cli(repo, "hooks", "claude-code", *flags,
                  stdin=json.dumps({"session_id": "s", "cwd": tx.worktree, "hook_event_name": event, **extra}))
        return json.loads(out) if out else None

    ctx = hook("PostToolUse")["hookSpecificOutput"]
    assert ctx["hookEventName"] == "PostToolUse" and "price changed" in ctx["additionalContext"]
    assert hook("PostToolUse") is None  # once per session
    assert "systemMessage" in hook("Stop")
    assert hook("Stop", "--block-stop")["decision"] == "block"
    assert "decision" not in hook("Stop", "--block-stop", stop_hook_active=True)
    assert cli(repo, "hooks", "claude-code", stdin="not json") == ""
    assert cli(repo, "hooks", "claude-code", stdin=json.dumps({"cwd": str(repo)})) == ""


# ------------------------------------------------------------------------------- CI


def test_ci_exit_codes_and_markdown():
    from helix.cli import ci
    from helix.core.models import Conflict, ConflictKind, ConflictStatus, InteractionCoverage, VerificationReport
    from helix.transactions.basis import Basis, evidence

    def result(status=None, verdict=None, ran=True, code=True):
        cs = [Conflict(tx_a="pr", tx_b="b", kind=ConflictKind.BEHAVIOR, status=status,
                       explanation="@team <img src=x> | [x](y)")] if status else []
        own = InteractionCoverage(writer_tx="pr", reader_tx="pr", changed_symbol="a.py::f", reader_symbol="a.py::f", covered=ran)
        rep = VerificationReport(tx_ids=["pr"], verdict=verdict, interactions=[own]) if verdict else None
        return ci.Result(head="h", base="b", merge_base="m", tests_required=verdict is not None,
                         comparisons=[ci.Comparison(ref="rg/x", sha="s", role="branch", conflicts=cs, report=rep,
                                                     rests_on=Basis(*evidence("pr", rep), has_code=code))])

    S = ConflictStatus
    for r, level, code in (
        (result(), "suspected", 0), (result(S.SUSPECTED), "detected", 0), (result(S.SUSPECTED), "suspected", 1),
        (result(S.DETECTED), "detected", 1), (result(S.DETECTED), "regression", 0),
        (result(S.VERIFIED_REGRESSION), "regression", 1), (result(S.VERIFIED_REGRESSION), "never", 0),
        (result(None, "verified_regression"), "regression", 1), (result(None, "unverified"), "detected", 3),
        (result(S.DETECTED, "unverified"), "detected", 1), (result(None, "verified_compatible"), "detected", 0),
        (result(None, "verified_compatible", ran=False), "detected", 3),
        (result(None, "verified_compatible", ran=None), "detected", 0),  # it cannot be seen, which is not known to be missing
        (result(None, "unverified", code=False), "detected", 0),
        (result(None, "verified_regression", code=False), "detected", 1),
    ):
        assert ci.exit_code(r, level) == code, (r, level)
    md = ci.markdown(result(S.DETECTED))
    assert "<img" not in md and "@team" not in md and "\\|" in md


def test_untested_approval_is_said_in_words(repo, monkeypatch):
    from helix.core.models import Transaction, TxState
    from helix.sdk.views import outcome

    tx = Transaction(agent_id="a", title="t", base_commit="c", state=TxState.APPROVED)
    assert outcome(tx) == "approved, not known to be tested"  # missing evidence is never taken for a test
    assert outcome(tx.model_copy(update={"evidence": "untested"})) == "approved, not tested"
    weak = outcome(tx.model_copy(update={"evidence": "suite_only"}))
    assert weak == "approved, tests passed, none known to run the change"
    assert outcome(tx.model_copy(update={"evidence": "tested"})) == "approved, selected checks passed"
    made = json.loads(cli(repo, "tx", "register", "x", "--no-worktree", "--json"))
    assert "approved, not known to be tested" in cli(repo, "tx", "propose", made["id"], code=3)
    assert "approved, not known to be tested" in cli(repo, "tx", "list")
    cli(repo, "init")
    assert "# require_tests: true" in (repo / ".helix.yml").read_text()


def test_how_a_conflict_was_closed_and_first_seen_is_said():
    from helix.core.models import Conflict, ConflictKind, Signal
    from helix.sdk.views import conflict_notes

    c = Conflict(tx_a="a", tx_b="b", kind=ConflictKind.BEHAVIOR)
    assert conflict_notes(c) == []
    assert conflict_notes(c.model_copy(update={"cleared": "not_exercised"})) == ["cleared, not exercised"]
    assert "does not show that it is compatible" in conflict_notes(c.model_copy(update={"cleared": "exercised"}))[0]
    assert "on the combination" in conflict_notes(c.model_copy(update={"first_seen_by": "run"}))[0]
    for x in (c.model_copy(update={"first_seen_by": "witness"}),
              c.model_copy(update={"signals": [Signal(name="witness", value=1, weight=0, explanation="")]})):
        assert conflict_notes(x) == ["a language model wrote a test that fails on the combination"]


def test_version_needs_no_command():
    from typer.testing import CliRunner

    from helix import __version__
    from helix.cli.main import app

    r = CliRunner().invoke(app, ["--version"])
    assert (r.exit_code, r.output.strip()) == (0, __version__)
