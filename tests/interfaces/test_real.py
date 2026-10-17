"""The same interfaces over the real workspace: two changes that merge cleanly in Git, pass alone and fail
together, driven through MCP, the CLI and HTTP."""

import json
import os
import subprocess
import sys
from pathlib import Path

import anyio
import fakes
import pytest
from mcp import Client, StdioServerParameters
from typer.testing import CliRunner

from helix.cli.main import app
from helix.sdk import LocalClient

FILES = {
    "shop/__init__.py": "",
    "shop/price.py": "def total(items):\n    \"\"\"Sum in cents.\"\"\"\n    return sum(items)\n",
    "shop/invoice.py": "from shop.price import total\n\n\ndef line(items):\n    return f\"{total(items)} cents\"\n",
    "tests/test_price.py": "from shop.price import total\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n",
    "tests/test_invoice.py": "from shop.invoice import line\n\n\ndef test_line():\n    assert line([1, 2]).endswith('cents')\n",
    "conftest.py": "",
}
# A makes the currency argument mandatory and fixes the callers it can see; B adds a new caller.
A = {"shop/price.py": "def total(items, currency):\n    return sum(items), currency\n",
     "shop/invoice.py": "from shop.price import total\n\n\ndef line(items):\n    return f\"{total(items, 'EUR')[0]} cents\"\n",
     "tests/test_price.py": "from shop.price import total\n\n\ndef test_total():\n    assert total([1, 2], 'EUR') == (3, 'EUR')\n"}
B = {"shop/report.py": "from shop.price import total\n\n\ndef summary(items):\n    return {'total': total(items)}\n",
     "tests/test_report.py": "from shop.report import summary\n\n\ndef test_summary():\n    assert summary([1, 2]) == {'total': 3}\n"}


@pytest.fixture
def shop(tmp_path):
    return fakes.make_repo(tmp_path / "shop", FILES)


def edit(root, files):
    for name, text in files.items():
        (Path(root) / name).write_text(text)


def cli(repo, *args, code=0):
    r = CliRunner().invoke(app, ["-C", str(repo), *args])
    assert r.exit_code == code, r.output
    return json.loads(r.stdout) if "--json" in args else r.stdout


def body(result):
    text = "".join(c.text for c in result.content)
    assert not result.is_error, text
    head, _, rest = text.rpartition("\n\n")
    return head, json.loads(rest)


def test_two_agents_over_mcp(shop):
    async def go():
        env = {k: v for k, v in os.environ.items() if not k.startswith("HELIX_")}

        def agent(name):
            return Client(StdioServerParameters(
                command=sys.executable, args=["-m", "helix.cli", "-C", str(shop), "mcp"],
                env={**env, "HELIX_AGENT": name}), read_timeout_seconds=120)

        async with agent("alice") as alice, agent("bob") as bob:  # two processes, one store
            _, sym = body(await alice.call_tool("inspect_symbol", {"symbol_id": "shop/price.py::total"}))
            assert any("shop/invoice.py::line" in d for d in sym["dependents"]) and sym["tests"]
            _, a = body(await alice.call_tool("register_task", {"title": "Add currency", "writes": ["shop/price.py::total"]}))
            _, b = body(await bob.call_tool("register_task", {"title": "Report", "reads": ["shop/price.py::total"]}))
            assert (a["agent"], b["agent"]) == ("alice", "bob")
            edit(a["worktree"], A)
            edit(b["worktree"], B)
            await alice.call_tool("check_conflicts", {"tx_id": a["tx_id"]})
            _, seen = body(await bob.call_tool("check_conflicts", {"tx_id": b["tx_id"]}))
            hit = next(c for c in seen["conflicts"] if c["writer"] == a["tx_id"])
            assert hit["affected"] == b["tx_id"] and hit["status"] == "detected"

            _, run = body(await bob.call_tool("request_verification", {"tx_id": b["tx_id"], "other_tx_id": a["tx_id"]}))
            assert "summary" in str(run["untested_interactions"])  # the test that ran it failed
            assert run["verdict"] == "verified_regression" and "test_report" in str(run["fails_only_when_combined"])
            assert set(run["tested_commits"]) == {a["tx_id"], b["tx_id"]}

            _, done = body(await alice.call_tool("complete_task", {"tx_id": a["tx_id"], "action": "integrate"}))
            assert done["outcome"] == "committed, selected checks passed", done
            # bob asks about something else and still learns that the trunk broke him
            alerts, _ = body(await bob.call_tool("find_symbols", {"query": "summary"}))
            assert f"for {b['tx_id']}:" in alerts and "\n| " in alerts and len(alerts) < 2500, alerts
            await bob.call_tool("sync_task", {"tx_id": b["tx_id"]})
            edit(b["worktree"], {"shop/report.py": B["shop/report.py"].replace("total(items)", "total(items, 'EUR')[0]")})
            _, done = body(await bob.call_tool("complete_task", {"tx_id": b["tx_id"], "action": "integrate"}))
            assert done["state"] == "committed", done

    anyio.run(go)
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=shop, check=True)


def test_a_task_in_lean_style(shop):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HELIX_")}

    def agent(name):
        return Client(StdioServerParameters(
            command=sys.executable, args=["-m", "helix.cli", "-C", str(shop), "mcp"],
            env={**env, "HELIX_AGENT": name, "HELIX_CLIENT": "lean"}), read_timeout_seconds=120)

    async def say(c, name, **args):
        r = await c.call_tool(name, args)
        text = "".join(x.text for x in r.content)
        assert not r.is_error, text
        return text

    def tree(text):
        return Path(text.rpartition("Edit only in ")[2].strip())

    async def go():
        async with agent("alice") as alice, agent("bob") as bob:
            a = tree(await say(alice, "register_task", title="Add currency"))
            b = tree(await say(bob, "register_task", title="Report"))
            found = await say(bob, "lookup", what="shop/price.py::total")
            assert "shop/price.py:1" in found and "invoice" in found and len(found) <= 700
            edit(a, A)
            edit(b, B)
            assert await say(bob, "check_conflicts")
            assert "committed" in await say(alice, "complete_task", merge=True)
            untouched = (b / "shop/price.py").read_text()
            assert "check_conflicts merges it in" in await say(bob, "lookup", what="summary")
            assert (b / "shop/price.py").read_text() == untouched == FILES["shop/price.py"]  # no rebase under a lookup
            told = await say(bob, "check_conflicts")
            assert "currency" in told and len(told) < 1500, told
            assert (b / "shop/price.py").read_text() == A["shop/price.py"]  # merged in, as the description says
            sent_back = await say(bob, "complete_task", merge=True)
            assert sent_back.startswith("Not accepted.") and "test_summary" in sent_back and len(sent_back) < 2200, sent_back
            edit(b, {"shop/report.py": B["shop/report.py"].replace("total(items)", "total(items, 'EUR')[0]")})
            assert "Done: committed" in await say(bob, "complete_task", merge=True)

    anyio.run(go)
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=shop, check=True)


def branch(repo, name, files):
    subprocess.run(["git", "checkout", "-q", "-b", name, "main"], cwd=repo, check=True)
    edit(repo, files)
    for cmd in (["add", "."], ["commit", "-qm", name], ["checkout", "-q", "main"]):
        subprocess.run(["git", *cmd], cwd=repo, check=True, capture_output=True)


def test_ci_check(shop, tmp_path):
    branch(shop, "rg/currency", A)
    branch(shop, "rg/report", B)
    branch(shop, "rg/docs", {"shop/__init__.py": '"""Shop."""\n'})
    run = ("ci", "check", "--base", "main", "--head")
    r = cli(shop, *run, "rg/report", "--json", "--summary", str(tmp_path / "s.md"), code=1)
    found = {c["ref"]: c["conflicts"] for c in r["comparisons"]}
    assert any(c["status"] == "detected" for c in found["rg/currency"]) and not found["rg/docs"]
    assert "static analysis only" in (tmp_path / "s.md").read_text()
    assert "Not tested" in cli(shop, *run, "rg/docs")
    cli(shop, *run, "nosuch", code=2)
    r = cli(shop, *run, "rg/report", "--against", "rg/currency", "--verify", "--json", code=1)
    assert r["comparisons"][1]["report"]["verdict"] == "verified_regression"
    with LocalClient(shop) as c:
        assert c.transactions() == [] and c.conflicts() == []  # nothing was registered

    # The base decides whether tests are required; the pull request cannot turn that off.
    (shop / ".helix.yml").write_text("require_tests: true\n")
    subprocess.run("git add . && git commit -qm rule", shell=True, cwd=shop, check=True)
    cli(shop, *run, "rg/docs", "--against", "none", code=3)


def test_adopting_a_schedule_and_a_commit_that_is_sent_back(shop):
    from helix.core.models import Notification
    from helix.transactions.states import ScheduleOrder

    with LocalClient(shop) as c:
        a = c.register("a", "Add currency", intended_writes=[{"symbol_id": "shop/price.py::total"}])
        b = c.register("b", "Report", reads=["shop/price.py::total"])
        edit(a.worktree, A)
        edit(b.worktree, B)
        assert c.propose(a.id, verify=False).state.value == "approved"
        c.observe(b.id)
        before = c.ws.store.all(Notification)
        plan = c.schedule([a.id, b.id], policy="sequential")
        assert not c.ws.store.all(ScheduleOrder) and c.ws.store.all(Notification) == before
        first, second = sorted(plan.tasks, key=lambda t: t.wave)
        assert second.wait_for == [first.tx_id]
        c.adopt_schedule(plan)
        assert c.ws.store.get(ScheduleOrder, second.tx_id).after == [first.tx_id]
        assert not c.notifications(first.tx_id)
        orders = {o.tx_id: o for o in c.adopted_schedule().orders}
        assert orders[second.tx_id].wait_for == [first.tx_id] and orders[second.tx_id].adopted_at > 0
        assert [e.type for e in c.events()].count("schedule.adopted") == 1
        for n in before:  # acknowledging what was withdrawn or is still there: neither is an error
            assert c.acknowledge(n.id).status in ("acknowledged", "already_resolved")

        # Approved against the old trunk; then somebody commits a breaking change without Helix.
        c.abort(first.tx_id)
        assert [(o.tx_id, o.wait_for) for o in c.adopted_schedule().orders] == [(second.tx_id, [])]  # it is over
        c.abort(second.tx_id)
        d = c.register("d", "Docs", intended_writes=[{"symbol_id": "shop/report.py::summary"}])
        edit(d.worktree, B)
        assert c.propose(d.id).state.value == "approved"
        edit(shop, A)
        subprocess.run(["git", "commit", "-qam", "currency"], cwd=shop, check=True)
    r = CliRunner().invoke(app, ["-C", str(shop), "tx", "commit", d.id])
    assert r.exit_code == 1 and "not committed: needs_revision. " in r.output, r.output


def test_a_shallow_clone_does_not_ask_for_another_run(shop, tmp_path):
    from helix.mcp.server import build
    from helix.sdk.views import history_gap

    for n in range(3):
        edit(shop, {"shop/price.py": FILES["shop/price.py"].replace("sum(items)", f"sum(items) + {n}")})
        subprocess.run(["git", "commit", "-qam", f"c{n}"], cwd=shop, check=True)
    clone = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "2", shop.as_uri(), str(clone)], check=True)
    symbol = "shop/price.py::total"
    for args in (["track", symbol], ["timeline"]):
        out = " ".join(cli(clone, *args).split())
        assert "git fetch --unshallow" in out and "Running this again will not help" in out, out
        assert "run it again" not in out.lower() and "within the time budget" not in out, out
    assert cli(clone, "track", symbol, "--json")[-1]["boundary"] is True
    with LocalClient(clone) as c:
        assert c.symbol(symbol).history[-1]["boundary"] is True
        server = build(c)

        async def go():
            return await server.call_tool("trace_history", {"symbol_id": symbol})
        r = anyio.run(go)
        text = "".join(x.text for x in (r if isinstance(r, list) else r.content))
        assert "unshallow" in text and "call again" not in text
    with LocalClient(shop) as c:
        assert not any("boundary" in r for r in c.track(symbol) + c.timeline())

    def gap(walked, total):
        return history_gap({"sha": "c", "detail": f"stopped after {walked} of {total} commits and 9 analyses"})
    assert gap(5, 5).endswith("; call again to continue") and "if the time budget ran out" in gap(5, 9)


def test_ci_clears_suspicions_by_the_managers_rule(shop, monkeypatch, capsys):
    from helix.cli import ci
    from helix.core.models import Conflict, ConflictKind, ConflictStatus, ImpactItem, InteractionCoverage, VerificationReport

    branch(shop, "rg/docs", {"shop/__init__.py": '"""Shop."""\n'})
    kept, gone, untested = "suspected", "verified_compatible", "unverified"
    for rule, covered, verdict, status in (
        ("pair", True, gone, gone), ("pair", False, gone, kept), ("pair", None, gone, kept),
        ("always", False, gone, gone), ("never", True, gone, kept), ("no-such-rule", True, gone, kept),
        ("always", True, untested, untested),
    ):
        with LocalClient(shop) as c:
            x = Conflict(tx_a="main", tx_b="pr", kind=ConflictKind.BEHAVIOR, status=ConflictStatus.SUSPECTED,
                         affected=[ImpactItem(symbol_id="b.py::f", distance=1, confidence=1, path=["b.py::f", "a.py::g"])])
            i = InteractionCoverage(conflict_id=x.id, writer_tx="main", reader_tx="pr", changed_symbol="a.py::g",
                                    reader_symbol="b.py::f", covered=covered)
            monkeypatch.setattr(c.ws.manager.config, "clearing_rule", rule)
            monkeypatch.setattr(c.ws.detector, "detect_against_trunk", lambda *a, **k: [x])
            monkeypatch.setattr(c.ws.verifier, "verify_against", lambda *a, **k: VerificationReport(
                tx_ids=["pr"], verdict=verdict, interactions=[i]))
            r = ci.check(c, "main", "rg/docs", [], verify=True)
            static = ci.check(c, "main", "rg/docs", [])
        case, got = (rule, covered, verdict), r.comparisons[0]
        assert got.conflicts[0].status.value == status, case
        assert list(got.evidence.values()) == [{True: "exercised", False: "open", None: "undecided"}[covered]]
        assert got.clearing[x.id].startswith("cleared: " if status == gone else "not cleared: "), case
        ci.show(r)
        for text in (capsys.readouterr().out, ci.markdown(r)):
            assert f"Clearing rule for suspicions: {rule}." in text and "cleared: " in text, case
        assert json.loads(r.model_dump_json())["clearing_rule"] == rule
        assert "Clearing rule" not in ci.markdown(static)  # nothing ran, so it decided nothing


def test_a_suite_that_runs_none_of_the_change_does_not_count(shop):
    """Nothing calls the new function, so the whole suite passes and says nothing about it."""
    new = {"shop/extra.py": "def tax(x):\n    return x * 2\n"}
    branch(shop, "rg/extra", new)
    run = ("ci", "check", "--base", "main", "--head", "rg/extra", "--against", "none", "--fail-on", "detected")
    cli(shop, *run)  # no tests were asked for
    out = " ".join(cli(shop, *run, "--verify", "--summary", str(shop.parent / "s.md"), code=3).split())
    assert "none is known to run the changed code; no passing test runs shop/extra.py::tax" in out and "Tested:" not in out
    assert "none is known to run the changed code" in (shop.parent / "s.md").read_text()
    tx = cli(shop, "tx", "register", "extra", "--json")
    edit(tx["worktree"], new)
    out = " ".join(cli(shop, "verify", tx["id"], code=3).split())
    assert "Note: tests passed, but none is known" in out and "The selected checks passed" not in out
    r = CliRunner().invoke(app, ["-C", str(shop), "tx", "propose", tx["id"]])
    assert r.exit_code == 3 and "none known to run the change" in " ".join(r.output.split())


def test_which_changes_need_a_test_in_ci(shop):
    edit(shop, {"settings.toml": "rate = 1\n", "README.md": "Shop\n", ".helix.yml": "require_tests: true\n"})
    subprocess.run("git add . && git commit -qm base", shell=True, cwd=shop, check=True)
    code = {"shop/extra.py": "def tax(x):\n    return x * 2\n"}
    branch(shop, "docs", {"README.md": "The shop\n"})
    branch(shop, "config", {"settings.toml": "rate = 2\n"})
    branch(shop, "mixed", {"README.md": "New\n", **code})
    subprocess.run("git checkout -qb renamed main && git mv shop/price.py price.md && git commit -qm r && git checkout -q main",
                   shell=True, cwd=shop, check=True)

    def run(head, *more, code):
        return " ".join(cli(shop, "ci", "check", "--base", "main", "--against", "none", "--head", head, *more, code=code).split())

    for more in ((), ("--verify",)):  # require_tests is set, so tests are required either way
        assert "No code changed, no test needed." in run("docs", *more, code=0)
        assert "no passing test runs shop/extra.py::tax" in run("mixed", *more, code=3) or not more
    assert "Not tested: static analysis only" in run("config", code=3)
    out = run("config", "--verify", code=0)
    assert "Note: with main, tests passed, but none is known to run the changed code." in out and "No code" not in out
    r = CliRunner().invoke(app, ["-C", str(shop), "ci", "check", "--base", "main", "--against", "none", "--head", "renamed"])
    assert r.exit_code != 0 and "No code changed" not in r.output  # code that became a document


def test_refusals_and_backups_are_said(shop):
    def run(*args, code):
        r = CliRunner().invoke(app, ["-C", str(shop), *args])
        assert r.exit_code == code, r.output
        return " ".join(r.output.split())

    subprocess.run(["git", "branch", "old"], cwd=shop, check=True)
    branch(shop, "side", {"shop/__init__.py": "x = 1\n"})
    assert "are not on 'main'" in run("tx", "register", "t", "--base", "side", code=2)
    edit(shop, {"shop/__init__.py": "y = 1\n"})
    subprocess.run(["git", "commit", "-qam", "y"], cwd=shop, check=True)
    tx = cli(shop, "tx", "register", "t", "--json")
    edit(tx["worktree"], {"shop/price.py": FILES["shop/price.py"].replace("sum(items)", "int(sum(items))")})
    cli(shop, "tx", "propose", tx["id"])
    assert "'old' lacks 1 commit(s)" in run("tx", "commit", tx["id"], "--target", "old", code=2)
    with LocalClient(shop) as c:
        assert c.waiting_for(tx["id"]) == []
    assert f"kept in refs/helix/backup/{tx['id']}/" in run("tx", "abort", tx["id"], code=0)


def test_policy_basis_and_coverage_on_a_real_suite(shop):
    branch(shop, "rg/currency", A)
    run = ("ci", "check", "--base", "main", "--head", "rg/currency", "--against", "none", "--verify")
    out = cli(shop, *run, "--policy", "full")
    assert "basis: full suite" in out and "policy is 'full'" in " ".join(out.split())
    r = cli(shop, "coverage", "record", "--ref", "main", "--json")
    assert r["finished"] and r["tests"] == 2
    r = cli(shop, *run, "--policy", "selective", "--json")
    assert any(n.startswith("basis: ") and "coverage" in n for n in r["comparisons"][0]["report"]["notes"]), r


def test_every_read_command_on_real_data(shop):
    edit(shop, {"shop/price.py": FILES["shop/price.py"].replace("sum(items)", "int(sum(items))")})
    subprocess.run(["git", "commit", "-qam", "int"], cwd=shop, check=True)
    assert "int" in cli(shop, "suspects", "shop/price.py::total", "HEAD~1", "HEAD")
    cli(shop, "init")
    tx = cli(shop, "tx", "register", "t", "-w", "shop/price.py::total", "--assume",
             "shop/price.py::total=returns an int", "--json")
    for args in (["scan"], ["status"], ["graph", "query", "total"], ["graph", "show", "shop/price.py::total"],
                 ["impact", "shop/price.py::total"], ["diff", "HEAD", "HEAD"], ["diff"], ["timeline"],
                 ["track", "shop/price.py::total"], ["hotspots"], ["drift"],
                 ["suspects", "shop/price.py::total", "HEAD~1"], ["conflicts", "--all"], ["notifications"], ["contracts"],
                 ["memory", "list"], ["context", "add a currency to total"], ["schedule"], ["tx", "list"],
                 ["tx", "show", tx["id"]]):
        cli(shop, *args)
        cli(shop, *args, "--json")
    cli(shop, "impact", "nope", code=2)
    cli(shop, "tx", "reopen", tx["id"], "go on", code=2)
    cli(shop, "tx", "abort", tx["id"])


def test_http_over_real_data(shop):
    from starlette.testclient import TestClient

    from helix.sdk import HttpClient, HelixError
    from helix.server.app import create_app

    with LocalClient(shop) as local, TestClient(create_app(client=local), base_url="http://127.0.0.1") as web:
        c = HttpClient(http=web)
        assert c.repo().nodes["function"] >= 2
        assert any((e.src, e.dst) == ("shop/invoice.py", "shop/price.py") for e in c.graph().edges)
        assert "def total" in c.symbol("shop/price.py::total").source
        for call in (c.timeline, c.hotspots, c.drift, c.cochange, c.reports, c.events, c.contracts):
            call()
        tx = c.register("a", "t", create_worktree=False)
        with pytest.raises(HelixError) as e:
            c.reopen(tx.id, "x")
        assert e.value.status == 409
        with pytest.raises(HelixError):
            c.propose(tx.id)


# --------------------------------------------------------------------------- witness check, with a scripted model


class Scripted:
    """Stands in for the model provider. Nothing leaves this process."""

    answers, prompts = [], []

    def __init__(self, *_a):
        pass

    def complete(self, prompt):
        from helix.witness import Reply, Usage

        self.prompts.append(prompt)
        return Reply(json.dumps({"tests": self.answers.pop(0), "addressed_to_you": []}), Usage(1000, 200))


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr("helix.witness.check.AnthropicProvider", Scripted)
    monkeypatch.delenv("HELIX_WITNESS", raising=False)
    Scripted.answers, Scripted.prompts = [], []
    return Scripted


CENTS = {"shop/price.py": FILES["shop/price.py"].replace("sum(items)", "sum(items) * 100"),
         "tests/test_price.py": FILES["tests/test_price.py"].replace("== 3", "== 300")}


def two_proposals(shop):
    with LocalClient(shop) as c:
        for title, files in (("Cents", CENTS), ("Report", B)):
            t = c.register("x", title)
            edit(t.worktree, files)
            c.propose(t.id, verify=False)


def witness(shop, *args, code, env=None):
    r = CliRunner().invoke(app, ["-C", str(shop), "tx", "witness", *args], env=env)
    assert r.exit_code == code, r.output
    return r, " ".join(r.output.split())


def test_witness_needs_consent_each_time(shop, model):
    two_proposals(shop)
    (shop / ".helix.yml").write_text("witness: true\nwitness_check: {enabled: true}\n")  # a repository cannot agree
    for env in (None, {"HELIX_WITNESS": "0"}):
        _, out = witness(shop, code=2, env=env)
        assert "--send-code" in out and "Nothing was sent" in out
    assert model.prompts == []


def test_witness_reports_what_was_found_and_what_was_not(shop, model):
    two_proposals(shop)
    model.answers = [[{"first": 1, "second": 2, "reason": "Report expects units.", "code":
                       "from shop.report import summary\n\n\ndef test_1():\n    assert summary([1]) == {'total': 1}\n"}]]
    r, out = witness(shop, "--send-code", code=1)
    assert out.index("sends source code to") < out.index("generated test")
    for said in ("model claude-haiku-5-5", "0.05 USD per check", "1.00 USD for this repository", "the model's words, unchecked",
                 "| def test_1():", "a language model wrote a test"):
        assert said in out, said
    assert len(model.prompts) == 1
    r, _ = witness(shop, "--json", code=1, env={"HELIX_WITNESS": "1"})  # known: nothing is asked again
    got = json.loads(r.stdout)
    assert len(model.prompts) == 1 and got["conflicts"]


def test_finding_no_witness_is_not_called_compatible(shop, model):
    two_proposals(shop)
    model.answers = [[]]
    _, out = witness(shop, "--send-code", code=0)
    assert "does not show that the changes are compatible" in out
    _, out = witness(shop, "--send-code", code=0)
    assert "Nothing new to check" in out and "does not show that the changes are compatible" in out


def test_witness_that_could_not_check_says_so(shop, model):
    two_proposals(shop)  # no answer is prepared, so the provider fails
    _, out = witness(shop, "--send-code", code=3)
    assert "not checked" in out and "the provider failed" in out


def test_witness_without_a_commit_is_a_message(tmp_path, model):
    subprocess.run(["git", "init", "-q", str(tmp_path / "new")], check=True)
    r, out = witness(tmp_path / "new", "--send-code", code=2)
    assert not isinstance(r.exception, ValueError) and "Traceback" not in out


def test_witness_conflict_by_id_and_serve_switch(shop, model, monkeypatch):
    from helix.cli import main

    two_proposals(shop)
    model.answers = [[{"first": 1, "second": 2, "reason": "r", "code":
                       "from shop.report import summary\n\n\ndef test_1():\n    assert summary([1]) == {'total': 1}\n"}]]
    with main._with_witness(shop) as c:
        c.check_witnesses()
        found = [x for x in c.conflicts() if any(s.name == "witness" for s in x.signals)]
        assert found and c.conflict(found[0].id).id == found[0].id
    started = []
    monkeypatch.setattr("helix.server.app.serve", lambda *a: started.append(a[-1]))
    for args, env, on in (([], None, False), (["--witness"], None, True), ([], {"HELIX_WITNESS": "1"}, True)):
        r = CliRunner().invoke(app, ["-C", str(shop), "serve", *args], env=env)
        assert r.exit_code == 0, r.output
        assert ("sends source code to" in " ".join(r.output.split())) == on == (started[-1] is not None)
        if on:
            assert started[-1].ws.config.witness.enabled
            started[-1].close()


def test_without_a_sandbox_the_cli_explains_and_runs_nothing(shop, monkeypatch):
    from helix.verify.sandbox import IsolationUnavailable, Sandbox

    def none(*a, **kw):
        raise IsolationUnavailable("no working sandbox, so nothing from the repository was run")

    monkeypatch.delenv("HELIX_ALLOW_UNSANDBOXED", raising=False)
    monkeypatch.setattr(Sandbox, "select", none)
    r = CliRunner().invoke(app, ["-C", str(shop), "coverage", "record", "--ref", "main"])
    assert r.exit_code == 2 and "no working sandbox" in r.output and "HELIX_ALLOW_UNSANDBOXED=1" in r.output
