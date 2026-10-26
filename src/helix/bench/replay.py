"""Detector evaluation on the reference patches: no agents, no model calls, the same result every time.

For every case the raw file records what each configuration reports, early (from intentions) and late
(from the patches), and what running the pair says. Metrics are computed from it by ``report.py``.
Run: python -m helix.bench.replay --split dev
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
from dataclasses import fields
from pathlib import Path

from ..conflict.detector import ConflictDetector, DetectorConfig
from ..core.models import EdgeKind, NodeKind, ReadEntry, Source, Transaction, TxState, WriteEntry
from ..verify.engine import VerifyConfig
from ..workspace import Workspace, WorkspaceConfig
from .cases import ROOT, SPLITS, Case, build_branches, check_seal, git, load_cases, merge
from .provenance import versions
from .validate import fingerprint

OUT = ROOT / "results"
SIGNALS = [f.name for f in fields(DetectorConfig) if f.type in ("bool", bool) and f.name not in ("semantic_graph", "contracts")]
# what is left when only the published interface of a symbol is compared with its uses
CONTRACT_SIGNALS = {"call_compat", "removed_symbols", "values", "schema_config", "fields", "assumptions"}
CONFIGS: dict[str, DetectorConfig] = {
    "full": DetectorConfig(),
    "graph_only": DetectorConfig.without("contracts"),
    "contracts_only": DetectorConfig.without(*(s for s in SIGNALS if s not in CONTRACT_SIGNALS and s != "intentions")),
    "file_overlap": DetectorConfig.without("semantic_graph"),
    **{f"without_{s}": DetectorConfig.without(s) for s in SIGNALS},
}


def is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name.startswith("test_") or name == "conftest.py"


def declared(engine, base, head) -> tuple[list[WriteEntry], list[ReadEntry]]:
    """Perfect intentions: the symbols the reference patch changes, and those of the base its code uses.

    Kinds of change are left out. A real agent declares less, so early figures are an upper bound.
    """
    changed = {c.symbol_id for c in engine.diff(base, head).changes
               if c.node_kind != NodeKind.FILE and not is_test(c.symbol_id.split("::")[0])}
    reads = {e.dst for e in head.edges if e.src in changed and e.dst in base.nodes and e.dst not in changed
             and e.kind != EdgeKind.CONTAINS and base.nodes[e.dst].kind != NodeKind.FILE}
    return ([WriteEntry(symbol_id=s) for s in sorted(changed)],
            [ReadEntry(symbol_id=s, source=Source.DECLARED, sig_hash=base.nodes[s].sig_hash, body_hash=base.nodes[s].body_hash)
             for s in sorted(reads)])


def findings(detector, a, b, snaps) -> dict:
    t0 = time.perf_counter()
    found = detector.detect(a, b, snaps)
    seconds = time.perf_counter() - t0
    return {"risk": max((c.risk for c in found), default=0.0), "seconds": round(seconds, 5),
            "findings": [{"status": c.status.value, "kind": c.kind.value, "risk": c.risk, "symbols": c.symbols,
                          "writer": "a" if c.tx_a == a.id else "b",
                          "signals": [s.model_dump(include={"name", "value"}) for s in c.signals]} for c in found]}


def changed_files(repo: Path, base: str, head: str) -> set[str]:
    return set(git(repo, "diff", "--name-only", "-z", base, head).stdout.decode().split("\0")) - {""}


def policy(name: str) -> WorkspaceConfig:
    return WorkspaceConfig(verify=VerifyConfig(policy=name))


def verdict_of(r) -> dict:
    return {"verdict": r.verdict, "regressions": r.regressions, "seconds": round(r.seconds, 2), "selected": r.selected_tests, "total": r.total_tests,
            "basis": next((n for n in r.notes if n.startswith("basis")), ""), "cpu_like_seconds": round(sum(x.seconds for x in r.runs), 2)}


def replay_repo(repo: Path, base: str, head_a: str, head_b: str, title_a: str = "A", title_b: str = "B",
                verify: bool = True) -> dict:
    row: dict = {"late": {}, "early": {}}
    if verify:
        cold = repo.with_name(f"{repo.name}-cold")
        shutil.copytree(repo, cold, symlinks=True)
    with Workspace(repo, policy("full")) as ws:
        t0 = time.perf_counter()
        sb, sa_, sb_ = (ws.engine.snapshot(s) for s in (base, head_a, head_b))
        row["index_seconds"], row["symbols"] = round(time.perf_counter() - t0, 3), len(sb.nodes)
        shared = changed_files(repo, base, head_a) & changed_files(repo, base, head_b)
        row["shared_files"] = sorted(shared)
        txs = [Transaction(id=f"tx_{n}", agent_id=n, title=t, base_commit=base, head_commit=h, created_at=i,
                           state=TxState.PROPOSED)
               for i, (n, t, h) in enumerate((("a", title_a, head_a), ("b", title_b, head_b)))]
        a, b = txs
        snaps = {base: sb, a.id: sa_, b.id: sb_}
        plans = [declared(ws.engine, sb, s) for s in (sa_, sb_)]
        early = {
            "writes": [t.model_copy(update={"state": TxState.REGISTERED, "head_commit": base, "intended_writes": w})
                       for t, (w, _) in zip(txs, plans, strict=True)],
            "writes_reads": [t.model_copy(update={"state": TxState.REGISTERED, "head_commit": base,
                                                  "intended_writes": w, "read_set": r})
                             for t, (w, r) in zip(txs, plans, strict=True)],
        }
        for name, config in CONFIGS.items():
            det = ConflictDetector(ws.engine, ws.store, None, config)
            row["late"][name] = findings(det, a, b, snaps)
            row["early"][name] = {k: findings(det, *pair, {base: sb}) for k, pair in early.items()}
        if verify:
            r = ws.verifier.verify_pair(a, b)
            row["verify"] = {"verdict": r.verdict, "regressions": r.regressions, "static_issues": r.static_issues,
                             "seconds": round(r.seconds, 2), "selected": r.selected_tests, "total": r.total_tests,
                             "blamed": r.blamed_tx, "notes": r.notes[:8], "basis": verdict_of(r)["basis"],
                             "cpu_like_seconds": round(sum(x.seconds for x in r.runs), 2)}
    if verify:
        with Workspace(repo, policy("auto")) as ws:
            row["verify_auto"] = verdict_of(ws.verifier.verify_pair(a, b))
        with Workspace(repo, policy("selective")) as ws:  # after the full run, so coverage is known
            row["verify_selective_warm"] = verdict_of(ws.verifier.verify_pair(a, b))
        with Workspace(cold, policy("selective")) as ws:  # as on the first day: nothing recorded
            row["verify_selective_cold"] = verdict_of(ws.verifier.verify_pair(a, b))
        with Workspace(repo, WorkspaceConfig.ablate("contracts")) as ws:  # condition C5, before any work
            plan = ws.scheduler.plan(early["writes_reads"], max_parallel=2)
            row["scheduler_modes"] = {t.tx_id: t.mode for t in plan.tasks}
    return row


def without_task_tests(case: Case, repo: Path) -> dict:
    """The full detector and the whole suite, as if neither agent had written tests."""
    shas = build_branches(case, repo, tests=False)
    with Workspace(repo, policy("full")) as ws:
        a, b = (Transaction(id=f"tx_{n}", agent_id=n, title=t, base_commit=shas["base"], head_commit=shas[n], created_at=i, state=TxState.PROPOSED)
                for i, (n, t) in enumerate((("a", case.title_a), ("b", case.title_b))))
        snaps = {k: ws.engine.snapshot(shas[s]) for k, s in ((shas["base"], "base"), (a.id, "a"), (b.id, "b"))}
        found = findings(ConflictDetector(ws.engine, ws.store, None, CONFIGS["full"]), a, b, snaps)
        r = ws.verifier.verify_pair(a, b)
    return {**found, "verdict": r.verdict, "regressions": r.regressions, "total": r.total_tests}


def replay(case: Case) -> dict:
    with tempfile.TemporaryDirectory(prefix="bench-replay-") as t:
        repo = Path(t).resolve() / "repo"
        shas = build_branches(case, repo)
        merged, _ = merge(repo, shas["a"], shas["b"])
        return {"case": case.id, "repo": case.repo, "split": case.split, "label": case.label, "category": case.category, "task_key": case.task_key,
                "synthetic": case.synthetic, "fingerprint": fingerprint(case), "merged": bool(merged),
                **replay_repo(repo, shas["base"], shas["a"], shas["b"], case.title_a, case.title_b),
                "without_task_tests": without_task_tests(case, Path(t).resolve() / "plain")}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--split", choices=SPLITS, required=True)
    ap.add_argument("ids", nargs="*")
    args = ap.parse_args()
    out = OUT / f"replay-{args.split}.jsonl"
    if not args.split.startswith("dev") and out.exists():
        raise SystemExit(f"{out} exists: this split is scored once")
    if args.split == "blind":
        check_seal()
    if not args.split.startswith("dev"):
        frozen = json.loads((ROOT / "split.json").read_text())
        if any(frozen.get(args.split, {}).get(c.id) != fingerprint(c) for c in load_cases(args.split)):
            raise SystemExit("the cases differ from the frozen split")
    if not args.split.startswith("dev") and versions() != frozen["scoring_code"]:
        raise SystemExit("the code is not the version frozen for scoring (python -m helix.bench.provenance --freeze)")
    version, rows = versions(), []
    for case in load_cases(args.split, args.ids):
        rows.append({**replay(case), **version, "date": time.strftime("%Y-%m-%dT%H:%M:%S")})
        r = rows[-1]
        print(f"{r['case']:30} {r['label']:8} late {r['late']['full']['risk']:.2f} {r['verify']['verdict']} "
              f"{r['verify']['seconds']}s", flush=True)
    if not args.ids:
        if versions() != version:
            raise SystemExit("the code changed during the run; nothing was written")
        if out.exists():  # development only; earlier results stay on record
            old = json.loads(out.read_text().splitlines()[0])
            (OUT / "superseded").mkdir(exist_ok=True)
            out.rename(OUT / "superseded" / f"{out.stem}-{old['code'][:8]}-{old['harness'][:8]}-{old['date'].replace(':', '')}.jsonl")
        out.write_text("".join(json.dumps(r) + "\n" for r in rows))


if __name__ == "__main__":
    main()
