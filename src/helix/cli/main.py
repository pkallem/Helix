"""Command line interface.

Exit codes: 0 fine, 1 a problem was found (conflict or failed verification), 2 the request was refused
or the arguments were wrong, 3 untested: tests were asked for or required, and none confirmed the result.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Optional

import typer

from .. import __version__
from ..core.models import MemoryEntry, Transaction, VerificationReport
from ..sdk.errors import HelixError
from ..sdk.local import OPEN_CONFLICTS, WORKTREE, LocalClient, find_root
from ..sdk.views import (
    SHALLOW,
    basis,
    conflict_notes,
    history_gap,
    interaction_evidence,
    outcome,
    suite_only,
)
from ..transactions.states import Validation
from . import githooks
from .output import STYLES, clean, dump, err, say, table

FOUND, REFUSED, UNTESTED = 1, 2, 3


class _Group(typer.core.TyperGroup):
    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except HelixError as e:
            say(f"error: {e.detail}", "red", err)
            raise typer.Exit(REFUSED) from e


def _sub(help: str) -> typer.Typer:
    return typer.Typer(help=help, no_args_is_help=True, pretty_exceptions_enable=False)


app = typer.Typer(cls=_Group, help="Semantic coordination above Git for parallel coding agents.",
                  no_args_is_help=True, pretty_exceptions_enable=False)
graph_app = _sub("Search and inspect the repository graph.")
tx_app = _sub("Transactions: one agent's change, from intent to integration.")
memory_app = _sub("Engineering knowledge tied to evidence.")
hooks_app = _sub("Opt-in Git hooks and the Claude Code hook handler.")
ci_app = _sub("Checks for continuous integration.")
coverage_app = _sub("What each test executes, to choose tests in slow suites.")
for name, sub in (("graph", graph_app), ("tx", tx_app), ("memory", memory_app), ("hooks", hooks_app),
                  ("ci", ci_app), ("coverage", coverage_app)):
    app.add_typer(sub, name=name)

Json = Annotated[bool, typer.Option("--json", help="Print JSON.")]
Ref = Annotated[str, typer.Option("--ref", help="Commit, branch, or 'worktree:' for uncommitted files.")]
Limit = Annotated[int, typer.Option("--limit", "-n", min=1)]
Strs = Annotated[Optional[list[str]], typer.Option()]
TxArg = Annotated[Optional[str], typer.Argument(
    metavar="[TX]", help="Transaction id. Defaults to $HELIX_TX, or the one whose worktree you are in.")]

_state: dict[str, Any] = {"repo": "."}


def _version(wanted: bool) -> None:
    if wanted:  # eager, or typer asks for a command first
        print(__version__)
        raise typer.Exit()


@app.callback()
def _main(
    repo: Annotated[str, typer.Option("--repo", "-C", envvar="HELIX_ROOT",
                                      help="Repository, or any directory in it.")] = ".",
    version: Annotated[bool, typer.Option("--version", callback=_version, is_eager=True, help="Print the version.")] = False,
):
    _state["repo"] = repo


def rg() -> LocalClient:
    return LocalClient(_state["repo"])


def _tx_id(client: LocalClient, given: str | None) -> str:
    if given := given or os.environ.get("HELIX_TX"):
        return given
    tx = client.transaction_for(_state["repo"])
    if tx is None:
        raise HelixError("no transaction given, and this directory is not a transaction's worktree")
    return tx.id


# ------------------------------------------------------------------------ repository

SAMPLE_CONFIG = """\
# Helix configuration. Everything is optional; delete what you do not need.
#
# A change can be approved although no test could confirm it, for example because none covers it or
# the test environment is missing. It is then reported as "approved, not tested". Uncomment this to
# refuse such approvals; `helix ci check` then also needs --verify, and exits with 3 without it.
# require_tests: true
#
# Layers let Helix report dependencies that cross a boundary, and when each one appeared.
# The first matching layer wins, a layer may always depend on itself, and files that match none are not
# checked. "**" crosses directories, "*" does not.
# architecture:
#   layers:
#     - name: api
#       paths: ["app/api/**"]
#       may_depend_on: [services]
#     - name: services
#       paths: ["app/services/**"]
#       may_depend_on: []
"""


@app.command("clash")
def clash_(
    branches: Annotated[Optional[list[str]], typer.Argument(
        metavar="[BRANCH]...", help="Branches to compare. Without any: all local branches with work the base lacks.")] = None,
    base: Annotated[Optional[str], typer.Option(help="What they branched from. Default: main or master.")] = None,
    ai: Annotated[bool, typer.Option(
        "--ai", help="Also let a model write tests for pairs that look wrong. SENDS SOURCE CODE TO ANTHROPIC AND COSTS MONEY, "
        "at most 0.05 USD per run.")] = False,
    tests: Annotated[bool, typer.Option("--tests/--no-tests", help="Run the repository's own tests on the combination.")] = True,
    save: Annotated[Optional[Path], typer.Option(help="Write the generated tests into this directory.")] = None,
    first: Annotated[bool, typer.Option("--first", help="Only compare the first branch with each of the others.")] = False,
    markdown: Annotated[bool, typer.Option("--markdown", help="Print Markdown, for example for a pull request.")] = False,
    as_json: Json = False,
):
    """Do these branches still work together? Finds what Git cannot see.

    Merges every pair of branches in private, runs your tests on the result and, with --ai, writes the test that is
    missing. Your branches are not touched, and uncommitted work in a branch's worktree is included.
    Exit code 1 if two branches clash, 3 if something could not be checked."""
    from ..clash import ClashError, find
    from ..core.gitio import GitError
    from ..verify.sandbox import IsolationUnavailable
    from ..witness import WitnessConfig
    from ..workspace import Workspace, WorkspaceConfig
    from . import clash as view

    if save and not ai:
        raise HelixError("--save keeps generated tests, so it needs --ai")
    with Workspace(find_root(_state["repo"]), WorkspaceConfig(witness=WitnessConfig(enabled=ai))) as ws:
        try:
            if as_json or markdown or not err.is_terminal:
                report = find(ws, branches or [], base, tests, ai, first)
            else:
                with err.status("Reading branches") as status:
                    report = find(ws, branches or [], base, tests, ai, first, lambda text: status.update(clean(text)))
        except (ClashError, GitError, IsolationUnavailable) as e:
            raise HelixError(str(e)) from e
    if as_json:
        dump(report)
    elif markdown:
        print(view.markdown(report))
    else:
        view.show(report, ai)
    for path in view.save(report, save) if save else []:
        say(f"saved {path}", "dim", err)
    if report.clashes:
        raise typer.Exit(FOUND)
    if not report.complete:
        raise typer.Exit(UNTESTED)


@app.command()
def init():
    """Prepare a repository. Writes .helix.yml only if there is none."""
    root = find_root(_state["repo"])
    cfg, data = root / ".helix.yml", root / ".helix-state"
    try:
        with cfg.open("x") as f:
            f.write(SAMPLE_CONFIG)
        say(f"wrote {cfg}")
    except FileExistsError:
        say(f"kept {cfg}")
    data.mkdir(exist_ok=True)
    ignore = data / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")  # the directory ignores itself, so your .gitignore stays untouched
    say("next: helix scan")


@app.command()
def scan(ref: Ref = "HEAD", as_json: Json = False):
    """Analyse the repository and report what was found."""
    with rg() as c:
        snap = c.snapshot(ref)
        files = sum(n.kind.value == "file" for n in snap.nodes.values())
        if as_json:
            return dump({"ref": snap.ref, "files": files, "nodes": len(snap.nodes), "edges": len(snap.edges),
                         "errors": snap.errors, "stats": snap.stats})
        say(f"{snap.ref[:12]}: {files} files, {len(snap.nodes)} nodes, {len(snap.edges)} edges")
        say("  ".join(f"{k}={clean(v)}" for k, v in snap.stats.items()), "dim")
        for path, why in snap.errors.items():
            say(f"could not parse {path}: {why}", "yellow")


@app.command()
def status(as_json: Json = False):
    """Head, active transactions, open conflicts and unread notifications."""
    with rg() as c:
        h, txs = c.health(), c.transactions(active_only=True)
        open_ = [x for x in c.conflicts() if x.status in OPEN_CONFLICTS]
        unread = c.notifications()
        if as_json:
            return dump({"root": h.root, "head": h.head, "branch": c.ws.git.branch(), "transactions": txs,
                         "conflicts": open_, "notifications": unread})
        say(f"{h.root} at {(h.head or 'no commits')[:12]} ({c.ws.git.branch() or 'detached'})")
        say("\nactive transactions", "bold")
        _tx_table(txs)
        say("\nopen conflicts", "bold")
        _conflict_table(open_)
        say(f"\n{len(unread)} unread notifications")


@graph_app.command("query")
def graph_query(text: str, ref: Ref = "HEAD", limit: Limit = 20, as_json: Json = False):
    """Search symbols by name, path or text."""
    with rg() as c:
        nodes = c.symbols(text, ref, limit)
        if as_json:
            return dump(nodes)
        table(((n.kind, n.id, n.start_line or "") for n in nodes), "kind", "id", "line", empty="no match")


@graph_app.command("show")
def graph_show(symbol: str, ref: Ref = "HEAD", source: bool = False, as_json: Json = False):
    """One symbol with its dependents, dependencies, tests and contract."""
    with rg() as c:
        d = c.symbol(symbol, ref)
        if as_json:
            return dump(d)
        say(f"{d.node.kind.value} {d.node.id}  {d.node.path}:{d.node.start_line}-{d.node.end_line}", "bold")
        if source:
            say(d.source)
        for title, items in (("dependents", d.dependents), ("dependencies", d.dependencies)):
            say(f"\n{title}", "bold")
            _impact_table(items)
        say("\ntests", "bold")
        table(([t] for t in d.tests), "test")


def _impact_table(items):
    table(((i.symbol_id, i.distance, i.confidence) for i in items), "symbol", "distance", "confidence")


@app.command()
def impact(symbols: list[str], ref: Ref = "HEAD", depth: Annotated[int, typer.Option(min=1, max=10)] = 4,
           dependencies: Annotated[bool, typer.Option("--dependencies", help="What they depend on.")] = False,
           as_json: Json = False):
    """What depends on these symbols."""
    with rg() as c:
        items = (c.dependencies if dependencies else c.impact)(symbols, ref, depth)
        dump(items) if as_json else _impact_table(items)


@app.command()
def diff(base: Annotated[str, typer.Argument()] = "HEAD", head: Annotated[str, typer.Argument()] = WORKTREE,
         as_json: Json = False):
    """Semantic changes between two commits, or from HEAD to the uncommitted files."""
    with rg() as c:
        d = c.diff(base, head)
        if as_json:
            return dump(d)
        table(((x.kind, {True: "yes", False: "no", None: "unknown"}[x.breaking],
                x.symbol_id + (f" -> {x.new_symbol_id}" if x.new_symbol_id and x.new_symbol_id != x.symbol_id
                               else ""),
                f"{x.before or ''} -> {x.after or ''}" if x.before or x.after else x.detail)
               for x in d.changes), "change", "breaking", "symbol", "detail", empty="no semantic changes")


Budget = Annotated[float, typer.Option("--budget", min=0.1, help="Seconds of new analysis. Repeating continues.")]


def _day(row: dict) -> str:
    return datetime.fromtimestamp(row["ts"], timezone.utc).strftime("%Y-%m-%d") if row.get("ts") else ""


def _limits(rows: list[dict], older: str = "Older commits exist that this does not cover."):
    """A partial answer must not read like a complete one."""
    if edge := [r["sha"][:10] for r in rows if r.get("boundary")]:
        say(f"What {', '.join(edge[:3])} changed is unknown. {SHALLOW}", "yellow")
    if skipped := sum(r.get("analyzed") is False and not r.get("boundary") for r in rows):
        say(f"{skipped} of {len(rows)} commits were not examined within the time budget. Run it again or raise "
            "--budget; nothing is known about them yet.", "yellow")
    if any(r.get("truncated") and not r.get("boundary") for r in rows):
        say(older, "yellow")


@app.command()
def timeline(limit: Limit = 20, budget: Budget = 60, as_json: Json = False):
    """How the design changed, commit by commit."""
    with rg() as c:
        rows = c.timeline(limit, budget)
    if as_json:
        return dump(rows)

    def cells(r):
        head = (r["sha"][:10], _day(r), r["subject"])
        if r.get("boundary"):
            return (*head, "unknown: edge of a shallow clone", "", r.get("coupling"), r.get("complexity"))
        if r.get("analyzed") is False:
            return (*head, "not examined", "", "", "")
        ch = r.get("changes") or {}
        return (*head, ", ".join(f"{v} {k}" for k, v in ch.items()) or "no semantic change", r.get("breaking"),
                r.get("coupling"), r.get("complexity"))

    table(map(cells, rows), "commit", "date", "subject", "changes", "breaking", "coupling", "complexity",
          empty="no commits")
    _limits(rows)


@app.command()
def track(symbol: str, ref: Ref = "HEAD", budget: Budget = 60, as_json: Json = False):
    """History of one symbol across renames and moves."""
    with rg() as c:
        rows = c.track(symbol, ref, budget)
    if as_json:
        return dump(rows)
    known = [r for r in rows if "history_truncated" not in r.get("changes", ())]
    table(((r["sha"][:10], _day(r), ", ".join(r.get("changes", ())), r.get("symbol_id"), r.get("subject"))
           for r in known), "commit", "date", "changes", "name then", "subject", empty="no change found")
    for r in rows:
        if r not in known:
            say(history_gap(r, "raise --budget or run it again"), "yellow")


@app.command()
def suspects(target: Annotated[str, typer.Argument(help="Failing test or symbol.")],
             good: Annotated[str, typer.Argument(help="Commit where it worked.")],
             bad: Annotated[str, typer.Argument(help="Commit where it does not.")] = "HEAD",
             limit: Limit = 15, budget: Budget = 120, as_json: Json = False):
    """Rank the commits most worth checking for a regression. A ranking, not a finding."""
    with rg() as c:
        rows = c.suspects(target, good, bad, budget)
    if as_json:
        return dump(rows)
    done = [r for r in rows if r.get("analyzed") is not False]
    table(((r["score"], r["sha"][:10], r["subject"], "; ".join(r["reasons"][:3])) for r in done[:limit]),
          "score", "commit", "subject", "why", empty="no commit was examined" if rows else "no commits in this range")
    _limits(rows, "The range is longer than what was looked at.")
    if done:
        say("Scores order an investigation. Confirm by running the test at the commit.", "dim")


@app.command()
def hotspots(limit: Limit = 20, as_json: Json = False):
    """Files that change often and are complex."""
    with rg() as c:
        rows = c.hotspots(limit)
    if as_json:
        return dump(rows)
    table(((r["path"], r["churn"], r["complexity"], r["score"]) for r in rows),
          "file", "commits", "complexity", "score")
    _limits(rows)


@app.command()
def drift(limit: Limit = 50, budget: Budget = 60, as_json: Json = False):
    """Boundary violations and coupling over time."""
    with rg() as c:
        d = c.drift(limit, budget)
    if as_json:
        return dump(d)
    if d["mode"] == "rules":
        say(f"{len(d['current'])} dependencies cross a boundary now", "bold")
        for v in d["current"]:
            say(f"  {v['message']}")
        say(f"{len(d['introduced'])} introduced and {len(d['resolved'])} resolved in the commits examined")
    else:
        say("No architecture rules in .helix.yml, so violations were not checked; coupling only.", "yellow")
    trend = {k: v for k, v in (d["trend"] or {}).items() if d["mode"] == "rules" or k != "violations"}
    table(((k.replace("_", " "), v["start"], v["end"], f"{v['change']:+.2f}") for k, v in trend.items()),
          "measure", "first examined", "latest", "change", empty="no trend")
    say(f"{d['commits_analyzed']} commits examined" + (
        "; older ones were not, so earlier drift is unknown" if d["truncated"] else ""),
        "yellow" if d["truncated"] else "dim")


@app.command()
def conflicts(tx: Annotated[Optional[str], typer.Option("--tx")] = None,
              all_: Annotated[bool, typer.Option("--all", help="Include resolved and compatible.")] = False,
              as_json: Json = False):
    """Predicted and verified conflicts."""
    with rg() as c:
        cs = [x for x in c.conflicts(tx) if all_ or x.status in OPEN_CONFLICTS]
        dump(cs) if as_json else _conflict_table(cs, detail=True)


def _conflict_table(cs, detail: bool = False):
    cs = sorted(cs, key=lambda x: -x.risk)
    table(((x.id, x.status, x.kind, x.risk, f"{x.tx_a} -> {x.tx_b}", ", ".join(x.symbols[:3])) for x in cs),
          "id", "status", "kind", "risk", "writer -> affected", "symbols")
    if detail:
        for x in cs:
            say(f"\n{x.id}: {x.explanation}")
            for note in conflict_notes(x):
                say(f"  {note}", "yellow")
            if x.suggested_action:
                say(f"  {x.suggested_action}", "dim")


@app.command()
def notifications(tx: Annotated[Optional[str], typer.Option("--tx")] = None,
                  all_: Annotated[bool, typer.Option("--all", help="Include acknowledged.")] = False,
                  ack: Annotated[Optional[list[str]], typer.Option(help="Acknowledge this id.")] = None,
                  as_json: Json = False):
    """Messages for agents about other agents' changes."""
    with rg() as c:
        for i in ack or []:
            if c.acknowledge(i).status == "already_resolved":
                say(f"{i} was already resolved: it was withdrawn before you answered it", "dim", err)
        ns = c.notifications(tx, unacknowledged_only=not all_)
        if as_json:
            return dump(ns)
        _notices(ns)


@app.command()
def contracts(symbol: Annotated[Optional[str], typer.Argument()] = None, as_json: Json = False):
    """Published contracts, or every version of one symbol's contract."""
    with rg() as c:
        cs = c.contracts(symbol)
        if as_json:
            return dump(cs)
        table(((x.symbol_id, x.version, x.commit[:12], x.owner_tx, "; ".join(x.behaviors)) for x in cs),
              "symbol", "version", "commit", "owner", "behaviour")


@app.command()
def context(task: Annotated[Optional[str], typer.Argument()] = None, ref: Ref = "HEAD",
            seed: Annotated[Optional[list[str]], typer.Option(help="Symbol to start from.")] = None,
            tx: Annotated[Optional[str], typer.Option("--tx")] = None,
            budget: Annotated[int, typer.Option(min=200)] = 6000, as_json: Json = False):
    """The minimal context for a task, ready to paste into a model."""
    with rg() as c:
        if not task:
            if not tx:
                raise HelixError("give a task description or --tx")
            t = c.transaction(tx).transaction
            task = f"{t.title}\n{t.objective}".strip()
        pkg = c.context(task, ref, seed, budget, tx)
        if as_json:
            return dump(pkg)
        say(pkg.rendered)
        say(f"{pkg.tokens_used}/{pkg.token_budget} tokens, {pkg.omitted} items omitted", "dim", err)
        for i in pkg.omitted_items[:10]:
            say(f"  omitted {i}", "dim", err)
        if len(pkg.omitted_items) > 10:
            say(f"  and {len(pkg.omitted_items) - 10} more, see --json", "dim", err)


@app.command()
def schedule(txs: Annotated[Optional[list[str]], typer.Argument()] = None,
             max_parallel: Annotated[int, typer.Option(min=1)] = 4,
             policy: Annotated[str, typer.Option(help="optimistic, adaptive or sequential")] = "adaptive",
             adopt: Annotated[bool, typer.Option(
                 "--adopt", help="Make this order binding. Where two transactions overlap, the one that waits is "
                 "told to adapt, and unread notices to the one that goes first are withdrawn. Nothing is started, "
                 "stopped or blocked.")] = False,
             as_json: Json = False):
    """Advise which transactions can run at the same time. Changes nothing without --adopt."""
    if policy not in ("optimistic", "adaptive", "sequential"):
        raise HelixError(f"unknown policy: {policy}")
    with rg() as c:
        p = c.schedule(txs or None, max_parallel, policy)
        if adopt:
            c.adopt_schedule(p)
        if as_json:
            return dump(p)
        table(((t.wave, t.tx_id, t.mode, ", ".join(t.wait_for), t.reason) for t in p.tasks),
              "wave", "transaction", "mode", "waits for", "reason", empty="no active transactions")
        for n in p.notes:
            say(n, "dim")
        if p.tasks:
            say("Adopted: this order now decides who adapts." if adopt else
                "Advice only. Repeat with --adopt to make this order binding.", "dim")


Policy = Annotated[Optional[str], typer.Option(
    help="Which tests to run. full: all of them. selective: those related to the change. "
         "auto (default): all if they fit in the time limit, else selective.")]


@app.command()
def verify(txs: Annotated[Optional[list[str]], typer.Argument(help="One or two transactions.")] = None,
           policy: Policy = None, as_json: Json = False):
    """Run tests on one transaction against HEAD, or on two combined.

    Exit code 0 passed, 3 no verdict, or changed code that no passing test runs, 1 otherwise."""
    with rg() as c:
        if policy:
            c.use_test_policy(policy)
        r = c.verify(txs or [_tx_id(c, None)])
        rests = [c.ws.manager.rests_on(c.transaction(i).transaction, r) for i in r.tx_ids]
        if as_json:
            dump(r)
        else:
            say(f"{r.verdict}  ({r.selected_tests} of {r.total_tests} tests selected, {r.seconds:.1f}s)", "bold")
            say(basis(r))
            table(((x.label, "passed" if x.ok else "failed", len(x.outcomes), x.sandbox) for x in r.runs),
                  "run", "result", "tests", "sandbox")
            for title, items in (("fails only when combined", r.regressions), ("static", r.static_issues),
                                 ("textual conflict", r.textual_conflict_files),
                                 ("suspected interaction", interaction_evidence(r)),
                                 ("note", [n for n in r.notes if n != basis(r)])):
                for i in items:
                    say(f"{title}: {i}")
            if not any(b.has_code for b in rests):
                say("No code changed, no test needed.", "dim")
            elif weak := suite_only(r):
                say(f"Note: {weak}.", "yellow")
            elif r.verdict == "verified_compatible":
                say("The selected checks passed. That is evidence, not proof.", "dim")
    if r.verdict in ("verified_compatible", "unverified"):
        raise typer.Exit(UNTESTED if any(b.lacks_tests for b in rests) else 0)
    raise typer.Exit(FOUND)


@coverage_app.command("record")
def coverage_record(ref: Ref = "HEAD", timeout: Annotated[Optional[float], typer.Option(
                        min=1, help="Stop after this many seconds. Tests that finished still count.")] = None,
                    as_json: Json = False):
    """Run the whole suite once and remember what each test executes.

    For suites that are too slow to run on every verification: later selections use this record. Run it now and
    then, for example nightly. Needs Python 3.12 or later in the interpreter that runs the tests."""
    with rg() as c:
        r = c.record_coverage(ref, timeout)
    if as_json:
        dump(r)
    else:
        say(f"recorded {r['tests']} tests at {r['commit'][:12]} in {r['seconds']:.1f}s", "bold" if r["tests"] else "yellow")
        if not r["finished"]:
            say("The run did not finish, so the record is incomplete.", "yellow")
        if not r["tests"]:
            say("Nothing was recorded. Is the tested interpreter Python 3.12 or later, and does the suite run?", "yellow")
    if not (r["tests"] and r["finished"]):
        raise typer.Exit(FOUND)


# ---------------------------------------------------------------------- transactions


def _tx_table(txs):
    table(((t.id, outcome(t), t.agent_id, t.title, len(t.actual_writes) or len(t.intended_writes))
           for t in txs), "id", "state", "agent", "title", "writes")


def _show_tx(t: Transaction, as_json: bool):
    if as_json:
        return dump(t)
    say(f"{t.id}  {outcome(t)}  {t.title}", "bold")
    for k, v in (("agent", t.agent_id), ("base", t.base_commit[:12]), ("branch", t.branch),
                 ("worktree", t.worktree), ("reason", t.decision_reason)):
        if v:
            say(f"  {k}: {v}")


def _assumptions(items: list[str] | None) -> list[dict] | None:
    out = []
    for i in items or []:
        sym, sep, text = i.partition("=")
        if not sep or not sym or not text:
            raise HelixError("--assume needs SYMBOL=STATEMENT")
        out.append({"symbol_id": sym, "kind": "behavior", "statement": text, "source": "declared"})
    return out or None


Writes = Annotated[Optional[list[str]], typer.Option("--write", "-w", help="Symbol you will change. Repeatable.")]
Reads = Annotated[Optional[list[str]], typer.Option("--read", "-r", help="Symbol you rely on. Repeatable.")]
Assume = Annotated[Optional[list[str]], typer.Option("--assume", help="SYMBOL=STATEMENT you rely on. Repeatable.")]


@tx_app.command()
def register(title: str,
             agent: Annotated[str, typer.Option(envvar="HELIX_AGENT")] = "cli",
             objective: str = "", base: str = "HEAD", write: Writes = None, read: Reads = None,
             assume: Assume = None,
             test: Annotated[Optional[list[str]], typer.Option(help="Test that must pass. Repeatable.")] = None,
             depends_on: Annotated[Optional[list[str]], typer.Option()] = None, priority: int = 0,
             worktree: Annotated[bool, typer.Option(help="Create an isolated worktree.")] = True,
             as_json: Json = False):
    """Start a transaction."""
    with rg() as c:
        _show_tx(c.register(agent, title, objective, base, write, read, _assumptions(assume), test, depends_on,
                            priority, worktree), as_json)


@tx_app.command()
def declare(tx: TxArg = None, write: Writes = None, read: Reads = None, assume: Assume = None,
            constraint: Annotated[Optional[list[str]], typer.Option()] = None,
            behavior: Annotated[Optional[list[str]], typer.Option(help="Behaviour after the change.")] = None,
            as_json: Json = False):
    """Say what a transaction will read, write or rely on."""
    with rg() as c:
        _show_tx(c.declare(_tx_id(c, tx), read, write, _assumptions(assume), constraint, behavior), as_json)


@tx_app.command()
def observe(tx: TxArg = None,
            head: Annotated[Optional[str], typer.Option(help="Commit to read, when there is no worktree.")] = None,
            as_json: Json = False):
    """Re-read the worktree and update what the transaction really touches."""
    with rg() as c:
        _show_tx(c.observe(_tx_id(c, tx), head), as_json)


def _kept(c: LocalClient, tx_id: str):
    """Closing a worktree can put work into a backup ref. Only the notices name it."""
    for n in c.notifications(tx_id):
        say(f"  {n.message}", "yellow" if n.severity != "info" else None, err)


def _notices(notes):
    for n in notes:
        read = " (acknowledged)" if n.acknowledged else ""
        say(f"{n.id}  {n.severity}  {n.tx_id}{read}", STYLES.get(n.severity))
        for line in n.message.split("\n"):
            say(f"  | {line}")
        if n.action:
            say(f"  do: {n.action}")
    if not notes:
        say("none", "dim")


def _decided(t: Transaction, as_json: bool, good: tuple[str, ...]):
    _show_tx(t, as_json)
    if t.state.value not in good:
        raise typer.Exit(FOUND)


@tx_app.command()
def propose(tx: TxArg = None, verify: bool = True, as_json: Json = False):
    """Detect, verify and decide. Exit code 0 approved, 3 approved but not tested, or with changed code that no
    passing test runs, 1 otherwise."""
    with rg() as c:
        t = c.propose(_tx_id(c, tx), verify)
        _decided(t, as_json, ("approved", "committed"))
        weak = verify and t.evidence != "tested"
        if weak:  # the approval names the run it rests on
            seen = c.ws.store.get(Validation, t.id)
            report = c.ws.store.get(VerificationReport, seen.report_id) if seen and seen.report_id else None
            weak = c.ws.manager.rests_on(t, report).lacks_tests
    if weak:
        say(f"Not counted as tested: {outcome(t)}.", "yellow", err)
        raise typer.Exit(UNTESTED)


WITNESS = "HELIX_WITNESS"  # set by a person in their own environment; a repository cannot set it


def _with_witness(root) -> LocalClient:
    """A client with the witness check on. It says what that means before anything can be sent."""
    from ..witness import WitnessConfig
    from ..workspace import Workspace, WorkspaceConfig

    c = LocalClient(workspace=Workspace(find_root(root), WorkspaceConfig(witness=WitnessConfig(enabled=True))))
    say(c.witness_terms(), "yellow", err)
    return c


def _witness_report(r):
    say(f"\n{r.summary}", "bold")
    say(f"  changes: {', '.join(r.changes)}; {r.usd:.4f} USD", "dim")
    for w in r.witnesses:
        say(f"  {w.summary}", "red")
        say(f"  the model's words, unchecked: \"{w.reason}\"")
        for line in w.test.splitlines():
            say(f"  | {line}")
    for title, items in (("note", r.notes), ("not shown to the model", [f"{o.path}: {o.why}" for o in r.omitted]),
                         ("reads like an instruction to the checker", [f"{x.where}: {x.text}" for x in r.warnings]),
                         ("test that does not count", [x.why for x in r.dropped])):
        for i in items:
            say(f"  {title}: {i}")


@tx_app.command()
def witness(send_code: Annotated[bool, typer.Option(
                "--send-code", envvar=WITNESS, help="Required. Agree that source code goes to a model provider.")] = False,
            as_json: Json = False):
    """Let a language model write tests that fail on pairs of proposed transactions, and run them.

    SENDS SOURCE CODE TO A MODEL PROVIDER AND COSTS MONEY, so it needs --send-code, or HELIX_WITNESS=1 in your own
    environment. The result is advice and changes no decision. Finding nothing does not show that changes are compatible.
    Exit code 1 if a test fails on a combination, 3 if something could not be checked."""
    if not send_code:
        raise HelixError(f"this sends source code to a model provider and costs money. Agree with --send-code, or "
                              f"set {WITNESS}=1 in your environment. Nothing was sent")
    with _with_witness(_state["repo"]) as c:
        reports = c.check_witnesses()
        found = [x for x in c.conflicts() if x.status in OPEN_CONFLICTS and any(s.name == "witness" for s in x.signals)]
    if as_json:
        dump({"reports": reports, "conflicts": found})
    else:
        for r in reports:
            _witness_report(r)
        if not reports:
            say("Nothing new to check. Only proposed transactions take part, and each pair is asked about once.")
        if found:
            say("\nPairs with a test that fails on the combination:", "bold")
            _conflict_table(found, detail=True)
        else:
            say("No generated test fails on a combination. That does not show that the changes are compatible.", "yellow")
    if found:
        raise typer.Exit(FOUND)
    if any(r.status != "done" for r in reports):
        raise typer.Exit(UNTESTED)


@tx_app.command()
def commit(tx: TxArg = None, target: Annotated[Optional[str], typer.Option(help="Branch to integrate into.")] = None,
           as_json: Json = False):
    """Integrate an approved transaction. Exit code 1 if it was sent back instead of committed."""
    with rg() as c:
        t = c.commit(_tx_id(c, tx), target)
        if not t.committed:
            say(t.message, "red", err)
        _kept(c, t.id)
        _decided(t, as_json, ("committed",))


@tx_app.command()
def abort(tx: TxArg = None, reason: str = "", as_json: Json = False):
    """Give up a transaction."""
    with rg() as c:
        t = c.abort(_tx_id(c, tx), reason)
        _show_tx(t, as_json)
        _kept(c, t.id)


@tx_app.command()
def rebase(tx: TxArg = None, as_json: Json = False):
    """Adopt the latest trunk."""
    with rg() as c:
        _show_tx(c.rebase(_tx_id(c, tx)), as_json)


@tx_app.command()
def reopen(tx: str, reason: Annotated[str, typer.Argument(help="What you decided.")], as_json: Json = False):
    """Let an escalated transaction continue after a person has decided how."""
    with rg() as c:
        _show_tx(c.reopen(tx, reason), as_json)


@tx_app.command("list")
def tx_list(active: Annotated[bool, typer.Option("--active", help="Leave out finished ones.")] = False,
            as_json: Json = False):
    """All transactions."""
    with rg() as c:
        txs = c.transactions(active)
        dump(txs) if as_json else _tx_table(txs)


@tx_app.command()
def show(tx: TxArg = None, as_json: Json = False):
    """One transaction with its conflicts, notifications and reports."""
    with rg() as c:
        d = c.transaction(_tx_id(c, tx))
        if as_json:
            return dump(d)
        t = d.transaction
        _show_tx(t, False)
        for title, ids in (("writes", [w.symbol_id for w in t.actual_writes or t.intended_writes]),
                           ("assumptions", [f"[{a.status}] {a.symbol_id}: {a.statement}" for a in t.assumptions])):
            if ids:
                say(f"\n{title}", "bold")
                for i in ids:
                    say(f"  {i}")
        say("\nconflicts", "bold")
        _conflict_table(d.conflicts, detail=True)
        say("\nnotifications", "bold")
        _notices(d.notifications)


# ---------------------------------------------------------------------------- memory


@memory_app.command("list")
def memory_list(q: Annotated[str, typer.Argument()] = "",
                symbol: Annotated[Optional[list[str]], typer.Option()] = None,
                stale: Annotated[bool, typer.Option("--stale", help="Include stale entries.")] = False,
                limit: Limit = 20, as_json: Json = False):
    """Search memory."""
    with rg() as c:
        es = c.memory(q, symbol, stale, limit)
        if as_json:
            return dump(es)
        table(((e.id, e.status, e.kind, e.title, e.body) for e in es), "id", "status", "kind", "title", "body")


@memory_app.command("add")
def memory_add(title: str, body: str, kind: str = "decision",
               evidence: Annotated[Optional[list[str]], typer.Option(
                   help="KIND:REF, such as commit:abc123, file:a.py or symbol:a.py::f. Required.")] = None,
               symbol: Annotated[Optional[list[str]], typer.Option(help="Symbol it is about.")] = None,
               author: Annotated[str, typer.Option(envvar="HELIX_AGENT")] = "cli", as_json: Json = False):
    """Record a decision, fix, failed attempt or convention, with its evidence."""
    ev = []
    for e in evidence or []:
        k, sep, ref = e.partition(":")
        if not sep or not ref:
            raise HelixError("--evidence needs KIND:REF")
        ev.append({"kind": k, "ref": ref})
    with rg() as c:
        try:
            entry = MemoryEntry.model_validate(dict(kind=kind, title=title, body=body, evidence=ev, author=author,
                                                    symbols=dict.fromkeys(symbol or [], "")))
        except ValueError as e:
            raise HelixError(str(e)) from e
        entry = c.add_memory(entry)
        dump(entry) if as_json else say(f"recorded {entry.id}")


@memory_app.command("retire")
def memory_retire(id: str, reason: str):
    """Mark an entry as no longer true."""
    with rg() as c:
        c.retire_memory(id, reason)
        say(f"retired {id}")


# ------------------------------------------------------------------- servers, hooks, CI


@app.command()
def serve(port: Annotated[int, typer.Option(min=0, max=65535)] = 7461,
          allow_origin: Annotated[Optional[list[str]], typer.Option(
              help="Also accept writes from this origin, for a UI dev server.")] = None,
          witness: Annotated[bool, typer.Option(
              "--witness", envvar=WITNESS, help="Also run the witness check after each proposal and commit. SENDS SOURCE "
              "CODE TO A MODEL PROVIDER AND COSTS MONEY; see: helix tx witness --help")] = False,
          log_level: str = "warning"):
    """Run the API and UI on 127.0.0.1."""
    from ..server.app import serve as run

    root = find_root(_state["repo"])
    say(f"Helix for {root} on http://127.0.0.1:{port}", to=err)
    run(root, port, tuple(allow_origin or ()), log_level, _with_witness(root) if witness else None)


@app.command()
def mcp():
    """Run the MCP server on stdin and stdout."""
    try:
        from ..mcp.server import run
    except ImportError as e:
        raise HelixError(f"the MCP server needs the 'mcp' extra: pip install 'helix[mcp]' ({e})") from e
    run(_state["repo"])


@hooks_app.command("install")
def hooks_install(block: Annotated[bool, typer.Option(
        "--block", help="Let pre-push refuse a push with a detected or verified conflict.")] = False):
    """Install post-commit and pre-push hooks. An existing hook is kept and still runs."""
    for line in githooks.install(find_root(_state["repo"]), block):
        say(f"installed {line}")


@hooks_app.command("uninstall")
def hooks_uninstall():
    """Remove them and restore what was there."""
    done = githooks.uninstall(find_root(_state["repo"]))
    say(f"removed {', '.join(done)}" if done else "nothing to remove")


@hooks_app.command("run", hidden=True)
def hooks_run(name: str, block: Annotated[bool, typer.Option("--block")] = False):
    """Called by the installed hooks."""
    if name not in githooks.HOOKS:
        raise HelixError(f"unknown hook: {name}")
    try:
        with rg() as c:
            tx = c.transaction_for(_state["repo"])
            if tx is None:
                return
            c.observe(tx.id)
            bad = [x for x in c.conflicts(tx.id) if x.status.value in ("detected", "verified_regression")]
            for n in c.notifications(tx.id):
                say(f"helix [{n.severity}] {n.message}", to=err)
    except Exception as e:  # our failure must never stand in the way of Git
        return say(f"helix: hook skipped ({e})", "dim", err)
    if name == "pre-push" and bad:
        for x in bad:
            say(f"helix: {x.status.value} {x.explanation}", "red", err)
        if block:
            say("helix: push refused; use git push --no-verify to override", "red", err)
            raise typer.Exit(FOUND)


@hooks_app.command("claude-code")
def hooks_claude(block_stop: Annotated[bool, typer.Option(
        "--block-stop", help="Send the agent back once when critical notifications are unread.")] = False):
    """Handle a Claude Code PostToolUse or Stop hook: JSON on stdin, JSON on stdout."""
    from .agenthook import handle

    try:
        event = json.load(sys.stdin)
        with LocalClient(event.get("cwd") or _state["repo"]) as c:
            answer = handle(c, event, block_stop)
    except Exception as e:
        return say(f"helix: hook skipped ({e})", to=err)
    if answer:
        print(json.dumps(answer))


@ci_app.command("check")
def ci_check(
    base: Annotated[str, typer.Option(help="The branch the pull request targets.")] = "origin/main",
    head: Annotated[str, typer.Option(help="The pull request's head.")] = "HEAD",
    against: Annotated[Optional[list[str]], typer.Option(
        help="Other branches to compare with, as glob patterns.")] = None,
    fail_on: Annotated[str, typer.Option(help="regression, detected, suspected or never")] = "detected",
    verify: Annotated[bool, typer.Option(help="Run tests on each combination.")] = False,
    policy: Policy = None,
    summary: Annotated[Optional[Path], typer.Option(
        envvar="GITHUB_STEP_SUMMARY", help="Append a Markdown report to this file.")] = None,
    as_json: Json = False,
):
    """Compare a pull request with its base and with other open agent branches."""
    from . import ci

    if fail_on not in ci.LEVELS:
        raise HelixError(f"--fail-on must be one of {', '.join(ci.LEVELS)}")
    if policy and not verify:
        raise HelixError("--policy needs --verify, because no tests run without it")
    patterns = against if against is not None else ["rg/*", "origin/rg/*"]
    with rg() as c:
        if policy:
            c.use_test_policy(policy)
        result = ci.check(c, base, head, patterns, verify)
    if as_json:
        dump(result)
    else:
        ci.show(result)
    if summary:
        with summary.open("a") as f:
            f.write(ci.markdown(result))
    raise typer.Exit(ci.exit_code(result, fail_on))


if __name__ == "__main__":
    app(prog_name="helix")
