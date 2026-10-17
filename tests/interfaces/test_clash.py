"""``helix clash`` on real repositories, with a scripted model."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from helix import clash
from helix.cli.main import app
from helix.verify.sandbox import IsolationUnavailable, Sandbox
from helix.witness import Reply, Usage, WitnessConfig
from helix.witness.provider import AnthropicProvider
from helix.workspace import Workspace, WorkspaceConfig

SETUP = Path(__file__).parents[2] / "examples" / "clash" / "setup.py"
try:
    Sandbox.select()
except IsolationUnavailable:
    pytestmark = pytest.mark.skip(reason="no sandbox here, so no test may run")


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def shop(tmp_path):
    subprocess.run([sys.executable, str(SETUP), str(tmp_path / "shop")], check=True, capture_output=True)
    return tmp_path / "shop"


@pytest.fixture
def model(monkeypatch):
    prompts, tests = [], [{"first": 1, "second": 2, "reason": "Change 1 returns cents, change 2 expects dollars.",
                           "code": "from shop.shipping import shipping\n\ndef test_1():\n    assert shipping(['pen']) == 5\n"}]  # fmt: skip

    def complete(self, prompt):
        prompts.append(prompt)
        return Reply(json.dumps({"tests": tests, "addressed_to_you": []}), Usage(1000, 200))

    monkeypatch.setattr(AnthropicProvider, "complete", complete)
    return prompts, tests


def run(root, *args):
    return CliRunner().invoke(app, ["-C", str(root), "clash", *args])


def test_existing_tests_miss_it_and_nothing_is_sent_without_ai(shop, model):
    r = run(shop)
    assert r.exit_code == 0, r.output
    assert "2 pass" in r.output and "not a proof" in r.output and "Traceback" not in r.output
    assert model[0] == []


def test_a_generated_test_shows_the_clash(shop, model, tmp_path):
    r = run(shop, "agent-1", "agent-2", "--ai", "--save", str(tmp_path / "kept"))
    assert r.exit_code == 1, r.output
    assert "agent-1 returns cents, agent-2 expects dollars." in r.output
    assert "cannot run without agent-2" in r.output and "fails" in r.output and "not checked" not in r.output
    kept = (tmp_path / "kept" / "test_clash_1.py").read_text()
    assert "shipping(['pen']) == 5" in kept
    run(shop, "--ai", "--save", str(tmp_path / "kept"))
    assert len(model[0]) == 1, "the same two changes are not paid for twice"
    assert (tmp_path / "kept" / "test_clash_2.py").exists() and (tmp_path / "kept" / "test_clash_1.py").read_text() == kept


def test_a_wrong_accusation_is_not_reported(shop, model):
    model[1][0]["code"] = "from shop.cart import receipt\n\ndef test_1():\n    assert receipt(['pen']) == 'Total: $2.50'\n"
    r = run(shop, "--ai")
    assert r.exit_code == 0, r.output
    assert "No clash found" in r.output


def test_the_authors_own_tests_find_it_for_free(shop, model):
    git(shop, "checkout", "-q", "agent-2")
    (shop / "tests/test_shipping.py").write_text("from shop.shipping import shipping\n\ndef test_small():\n    assert shipping(['pen']) == 5\n")
    r = run(shop, "--json")  # the file is not committed: work in progress counts
    data = json.loads(r.stdout)
    assert r.exit_code == 1 and model[0] == []
    [c] = data["clashes"]
    assert c["found_by"] == "tests" and c["failing"] == ["tests/test_shipping.py::test_small"] and "assert" in c["error"]
    assert next(s for s in data["sides"] if s["name"] == "agent-2")["worktree"]
    status = subprocess.run(["git", "status", "--porcelain"], cwd=shop, capture_output=True, text=True).stdout
    assert status == " M tests/test_shipping.py\n"


def test_the_same_lines(shop):
    git(shop, "checkout", "-qb", "agent-3", "main")
    (shop / "shop/prices.py").write_text("def price(item):\n    return 1\n")
    git(shop, "commit", "-qam", "Flat price")
    r = run(shop, "agent-1", "agent-3")
    assert r.exit_code == 1 and "both edit the same lines in shop/prices.py" in r.output


def test_only_the_first_branch_is_compared(shop):
    git(shop, "checkout", "-qb", "agent-3", "main")
    (shop / "note.md").write_text("hello\n")
    git(shop, "add", "-A")
    git(shop, "commit", "-qm", "Note")
    tests = json.loads(run(shop, "agent-3", "agent-1", "agent-2", "--first", "--json").stdout)["tests"]
    assert set(tests) == {"agent-3 + agent-1", "agent-3 + agent-2"}
    assert len(json.loads(run(shop, "--json").stdout)["tests"]) == 3


def test_markdown_cannot_be_hijacked(shop, model):
    model[1][0]["reason"] = "See <img src=x> @everyone [here](http://evil) | x"
    model[1][0]["code"] += "\n# ```\n# <script>\n"
    r = run(shop, "agent-1", "agent-2", "--ai", "--markdown")
    assert r.exit_code == 1 and "1 clash found" in r.output and "**✗ fails**" in r.output
    text, code = r.output.split("````python")[0], r.output.split("````python")[1]
    assert "<img" not in text and "@everyone" not in text and "http://" not in text and "\\](" in text
    assert code.rstrip().endswith("````")


@pytest.mark.parametrize("args, says", [
    (["agent-1", "--first"], "in question first"),
    (["agent-1"], "nothing to compare"), (["agent-1", "nope"], "no branch or commit named 'nope'"),
    (["agent-1", "main"], "main changes nothing"), (["--base", "nope"], "no branch or commit named 'nope'"),
    (["--save", "x"], "needs --ai"), (["agent-1", "--upload-pack=x"], ""),
])  # fmt: skip
def test_what_cannot_be_compared(shop, args, says):
    r = run(shop, *args)
    assert r.exit_code == 2 and says in r.output and "Traceback" not in r.output


def test_branch_names_and_messages_cannot_control_the_terminal(shop, model):
    git(shop, "checkout", "-q", "agent-1")
    git(shop, "commit", "-q", "--allow-empty", "-m", "cents \x1b]0;owned\x07[red]x")
    r = run(shop)
    assert "\x1b" not in r.output and "[red]x" in r.output


def test_trouble_with_the_model_is_not_called_clean(shop, monkeypatch):
    monkeypatch.setattr(AnthropicProvider, "complete", lambda self, prompt: Reply("{}", Usage(10, 1)))
    r = run(shop, "--ai")
    assert r.exit_code == 3 and "not checked: the AI check" in r.output


def test_nothing_is_left_in_the_repository(shop):
    def refs():
        return subprocess.run(["git", "for-each-ref"], cwd=shop, capture_output=True, text=True).stdout

    before = refs()
    with Workspace(shop, WorkspaceConfig(witness=WitnessConfig(enabled=False))) as ws:
        clash.find(ws, [])
    assert refs() == before
