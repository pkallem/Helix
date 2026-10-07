"""Repository history at the level of symbols.

Every per-commit result is cached under its sha, so a second call only pays for new commits. Every
walk is bounded; when a bound cuts history short the result says so instead of looking complete.
"""

from __future__ import annotations

import hashlib
import inspect
import itertools
import json
import re
import time
from collections import Counter
from pathlib import Path

from ..core.gitio import CommitInfo, Git, GitError
from ..core.models import (
    ChangeKind,
    Edge,
    EdgeKind,
    ImpactItem,
    NodeKind,
    Provenance,
    SemanticDiff,
    Snapshot,
    SymbolChange,
)
from . import lineage
from .architecture import ArchitectureRules, structure_metrics

BULK_FILES = 30  # a commit touching more files than this says little about which files belong together

# How much a change of this kind, somewhere in the target's dependencies, raises suspicion.
# Hand-set ordering, not fitted to data.
_SUSPICION = {
    ChangeKind.REMOVED: 0.95, ChangeKind.SIGNATURE: 0.9, ChangeKind.FIELDS: 0.85, ChangeKind.VALUE: 0.8,
    ChangeKind.RENAMED: 0.75, ChangeKind.BODY: 0.6, ChangeKind.MOVED: 0.5, ChangeKind.ADDED: 0.35,
}
_MANIFESTS = ("requirements", "pyproject.toml", "setup.py", "setup.cfg", "package.json", "package-lock.json",
              "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "Pipfile", "Dockerfile", "tox.ini",
              "pytest.ini", "tsconfig.json")
RANKING_NOTE = ("Heuristic ranking by static dependency overlap, not a diagnosis. "
                "Confirm by running the test at the suspect and its parent, or with git bisect.")


class TimeMachine:
    def __init__(self, root, store, engine):
        self.git = Git(root)
        self.git.run("rev-parse", "--git-dir")  # fail now, not as an apparently empty history
        self.store = store
        self.engine = engine
        self._ns = f"history.v2.{_engine_fingerprint(engine)}"
        self._mined: tuple | None = None

    # ------------------------------------------------------------------ plumbing

    def _head(self, ref: str = "HEAD") -> str | None:
        try:
            return self.git.resolve(ref)
        except GitError:
            if ref == "HEAD":
                return None  # no commits yet
            raise

    def _cached(self, key: str, compute):
        raw = self.store.cache_get(self._ns, key)
        if raw is not None:
            return json.loads(raw)
        value = compute()
        self.store.cache_put(self._ns, key, json.dumps(value).encode())
        return value

    def _commits(self, spec: str, limit: int, first_parent=False) -> tuple[list[CommitInfo], int]:
        """Children before parents, at most ``limit``, and how many exist in total.

        ``spec`` must name commits by sha: Git is asked twice, and a branch can move in between."""
        extra = ["--first-parent"] if first_parent else []
        order = self.git.run("rev-list", "--topo-order", *extra, spec, "--").split()
        rank = {sha: i for i, sha in enumerate(order)}  # log sorts by date, which clock skew can break
        # A fetch that deepens a shallow clone in between can still show the second call more commits.
        found = [c for c in self.git.log(spec, limit=limit, first_parent=first_parent) if c.sha in rank]
        return sorted(found, key=lambda c: rank[c.sha]), len(order)

    def _snap(self, sha: str | None) -> Snapshot:
        return self.engine.snapshot(sha) if sha else Snapshot(ref="empty")

    def _diff(self, base: str | None, head: str) -> SemanticDiff:
        return SemanticDiff.model_validate(self._cached(
            f"diff:{base}:{head}",
            lambda: self.engine.diff(self._snap(base), self._snap(head)).model_dump(mode="json")))

    def _own_changes(self, c: CommitInfo) -> list[SymbolChange]:
        """What the commit itself changed. For a merge that is only what differs from every parent;
        the rest was already attributed to the commits being merged."""
        diffs = [self._diff(p, c.sha).changes for p in c.parents or [None]]
        if len(diffs) == 1:
            return diffs[0]
        touched = [{x.new_symbol_id or x.symbol_id for x in d} for d in diffs[1:]]
        return [x for x in diffs[0] if all((x.new_symbol_id or x.symbol_id) in t for t in touched)]

    def _boundary(self) -> set[str]:
        """Commits whose parents a shallow clone left out. Git shows them as if they were root commits,
        so everything in their tree looks added by them. Nothing may be attributed to them."""
        listed = self.git.root / self.git.run("rev-parse", "--git-path", "shallow").strip()
        return set(listed.read_text().split()) if listed.is_file() else set()

    def coverage(self, limit: int = 1000, ref: str = "HEAD") -> dict:
        """How much history a call bounded by ``limit`` can see."""
        head = self._head(ref)
        total = int(self.git.run("rev-list", "--count", head).strip()) if head else 0
        shallow = self.git.run("rev-parse", "--is-shallow-repository").strip() == "true"
        return {"total_commits": total, "examined": min(total, limit), "shallow_clone": shallow,
                "truncated": total > limit or shallow}

    # ------------------------------------------------------------------ evolution

    def evolution(self, base: str, head: str) -> SemanticDiff:
        return self._diff(self.git.resolve(base), self.git.resolve(head))

    def timeline(self, limit: int = 200, budget_s: float = 60.0) -> list[dict]:
        """Newest first. Rows past the time budget have ``analyzed: False`` and no counts; calling again
        continues from the cache. The oldest row has ``truncated: True`` when older commits exist.
        A commit at the edge of a shallow clone has ``boundary: True`` and structure metrics, but no
        change counts: what it changed cannot be known without its parent."""
        head = self._head()
        if limit < 1 or not head:
            return []
        commits, total = self._commits(head, limit)
        deadline, rows, edge = time.monotonic() + budget_s, [], self._boundary()
        for c in commits:
            key = f"row:{c.sha}"
            row = {"sha": c.sha, "ts": c.ts, "author": c.author, "subject": c.subject,
                   "merge": len(c.parents) > 1, "analyzed": True, "truncated": False}
            if c.sha in edge:
                row.update(boundary=True, analyzed=False)
                if not rows or time.monotonic() < deadline:
                    row.update(self._cached(f"metrics:{c.sha}", lambda c=c: structure_metrics(self._snap(c.sha))))
                rows.append(row)
                continue
            hit = self.store.cache_get(self._ns, key)
            if hit is not None or not rows or time.monotonic() < deadline:
                row.update(self._cached(key, lambda c=c: self._summarize(c)))
            else:
                row["analyzed"] = False
            rows.append(row)
        rows[-1]["truncated"] = total > len(commits) or self.coverage(ref=head)["shallow_clone"]
        return rows

    def _summarize(self, c: CommitInfo) -> dict:
        changes, snap = self._own_changes(c), self._snap(c.sha)
        return {
            "changes": dict(Counter(x.kind.value for x in changes)),
            "breaking": sum(x.breaking is True for x in changes),
            "breaking_unknown": sum(x.breaking is None for x in changes),
            "files_changed": len(c.files) if len(c.parents) < 2 else
            len(self.git.changed_files(c.parents[0], c.sha)),
            "nodes": len(snap.nodes), "edges": len(snap.edges), "parse_errors": len(snap.errors),
            **structure_metrics(snap),
        }

    def track(self, symbol_id: str, ref: str = "HEAD", limit: int = 1000, max_analyzed: int = 200,
              budget_s: float = 60.0) -> list[dict]:
        """Every commit that changed the symbol or something defined inside it, newest first, under
        whatever name it had then. Formatting and comments do not count as a change.

        Works for a symbol already deleted at ``ref``, and goes on past a deletion to an earlier life of
        the same name. If a bound or a shallow clone ends the walk before the origin, the last row has
        ``truncated: True`` and change ``history_truncated``. An empty list means the symbol never
        existed in this history.
        """
        tip = self._head(ref)
        if not tip:
            return []
        commits, total = self._commits(tip, limit)
        snap = self._snap(tip)
        node = snap.nodes.get(symbol_id)
        # Ids such as config:KEY are not tied to one file, so no commit can be skipped for them.
        pathless = "::" not in symbol_id and (node.path != symbol_id if node else ":" in symbol_id)
        # per commit: the id the symbol has there, and whether it exists there
        at: dict[str, tuple[str, bool]] = {tip: (symbol_id, node is not None)}
        rows, analyzed, cut, last, edge = [], 0, None, None, None
        deadline, boundary = time.monotonic() + budget_s, self._boundary()

        def reach(p: str, sid: str, exists: bool) -> None:
            # Two branches can lead here, and the one that deleted the symbol must not hide the other.
            if p not in at or (exists and not at[p][1]):
                at[p] = (sid, exists)

        for c in commits:
            if c.sha not in at:
                continue
            sid, present = at[c.sha]
            path, last = sid.split("::")[0], c
            if c.sha in boundary:  # its parent is missing, so it cannot be compared with anything
                edge = c if edge is None or present else edge
                continue
            seen: list[tuple[list[SymbolChange], str | None, float]] = []
            for p in c.parents or [None]:
                files = c.files if len(c.parents) < 2 else self.git.changed_files(p, c.sha)
                if not pathless and not any(path in (new, old) for _, new, old in files):
                    if p:
                        reach(p, sid, present)
                    seen.append(([], sid if present else None, 1.0))
                    continue
                if not present and not pathless and not self._mentions(p, path, sid):
                    if p:
                        reach(p, sid, False)
                    seen.append(([], None, 1.0))
                    continue
                key = f"step:{p}:{c.sha}:{present:d}:{sid}"
                if self.store.cache_get(self._ns, key) is None:
                    if analyzed >= max_analyzed or time.monotonic() > deadline:
                        cut = c
                        break
                    analyzed += 1
                raw, prev, conf = self._cached(
                    key, lambda p=p, c=c, sid=sid, present=present, files=files: self._step(p, c.sha, sid, present, files))
                seen.append(([SymbolChange.model_validate(x) for x in raw], prev, conf))
                if p:
                    reach(p, prev or sid, prev is not None)
            if cut:
                break
            # A merge is an event for the symbol only if it differs from every parent.
            row = self._track_row(c, sid, present, seen)
            if row:
                rows.append(row)
        reached_origin = bool(rows) and "added" in rows[-1]["changes"]
        stop = next((c for c in (cut, edge) if c and at[c.sha][1]), None)  # it existed where the walk ended
        if not stop and not reached_origin:
            stop = cut or edge or (last if total > len(commits) else None)
        if not stop:
            return rows
        sid, existed = at[stop.sha]
        limits = f"stopped after {len(commits)} of {total} commits and {analyzed} analyses"
        if stop is edge:
            limits = "origin unknown: this clone is shallow and the parents of this commit are missing"
        if not rows and node is None and not existed:
            # Never seen so far. Look further back, only at commits touching its path.
            found, complete = (None, False) if pathless or cut else self._find_deletion(
                tip, symbol_id, {c.sha for c in commits} | boundary, max_analyzed - analyzed, deadline)
            if found:
                rows.append(found)
                limits = "deleted here; earlier history was not examined, raise the limit to see it"
                stop = CommitInfo(found["sha"], [], found["author"], found["ts"], found["subject"])
            elif complete and not boundary:
                return []  # no commit ever removed it, so it never existed
            else:
                limits += f"; {symbol_id} was not seen, so whether it ever existed is unknown"
        rows.append({**_meta(stop), "symbol_id": sid, "previous_id": None,
                     "changes": ["history_truncated"], "before": None, "after": None, "breaking": None,
                     "detail": limits, "confidence": 1.0, "truncated": True})
        return rows

    def _mentions(self, ref: str | None, path: str, sid: str) -> bool:
        """Cheap test before an analysis: a file without the bare name in its text cannot define the symbol."""
        if ref is None:
            return False
        try:
            text = self.git.show(ref, path)
        except GitError:
            return False  # no such file there
        return sid == path or re.split(r"[.:]", sid)[-1].encode() in text

    def _find_deletion(self, tip: str, sid: str, seen: set[str], max_analyzed: int,
                       deadline: float) -> tuple[dict | None, bool]:
        """(row of the newest commit outside ``seen`` that removed ``sid``, whether every candidate was tried)."""
        path = sid.split("::")[0]
        # --full-history: default simplification drops side branches whose result was later discarded
        for sha in self.git.run("rev-list", "--topo-order", "--full-history", tip, "--", path).split():
            if sha in seen:
                continue
            c = self.git.log(sha, limit=1)[0]
            if not any(self._mentions(p, path, sid) for p in c.parents):
                continue
            if max_analyzed < 1 or time.monotonic() > deadline:
                return None, False
            max_analyzed -= 1
            if sid in self._snap(sha).nodes:
                continue
            steps = [self._step(p, sha, sid, False, []) for p in c.parents]
            row = self._track_row(c, sid, False, [([SymbolChange.model_validate(x) for x in raw], prev, conf)
                                                  for raw, prev, conf in steps])
            if row:
                return row, False
        return None, True

    def _step(self, parent: str | None, sha: str, sid: str, present: bool, files: list) -> tuple:
        """How ``sid`` at ``sha`` differs from ``parent``: (changes, its id there or None, confidence)."""
        diff, base = self._diff(parent, sha), self._snap(parent)
        if present:
            prev, conf = lineage.backward(sid, diff, base, files)
            hits = [x for x in diff.changes if x.new_symbol_id == sid
                    or (x.symbol_id in (sid, prev) and x.new_symbol_id in (None, sid))]
            if not hits and prev == sid:
                hits = _member_change(sid, diff, self._snap(sha).nodes[sid].kind)
        else:  # gone at sha: did this commit remove it?
            prev, conf = (sid, 1.0) if sid in base.nodes else (None, 0.0)
            hits = [x for x in diff.changes if x.symbol_id == sid] if prev else []
        return [x.model_dump(mode="json") for x in hits], prev, conf

    @staticmethod
    def _track_row(c: CommitInfo, sid: str, present: bool, seen: list) -> dict | None:
        hits, prev, conf = seen[0]
        for other, other_prev, _ in seen:
            if not other and other_prev is not None and (other_prev == sid):
                return None  # unchanged against this parent
        if not present and any(p is None for _, p, _ in seen):
            return None  # a parent already lacked it
        kinds = list(dict.fromkeys(x.kind.value for x in hits))
        if not present:
            moved = next((x.new_symbol_id for x in hits if x.new_symbol_id), None)
            kinds = kinds or ["removed"]
            prev, detail = sid, f"became {moved}" if moved else ""
        else:
            detail = "; ".join(x.detail for x in hits if x.detail)
            if prev is None:
                kinds = kinds or ["added"]
            elif prev != sid and not {"renamed", "moved"} & set(kinds):
                kinds.insert(0, "moved" if prev.split("::")[0] != sid.split("::")[0] else "renamed")
                detail = detail or "through its containing file or class"
        if not kinds:
            return None
        shown = next((x for x in hits if x.before or x.after), None)
        breaking = [x.breaking for x in hits]
        return {**_meta(c), "symbol_id": sid, "previous_id": prev, "changes": kinds,
                "before": shown.before if shown else None, "after": shown.after if shown else None,
                "breaking": True if True in breaking else None if None in breaking or not hits else False,
                "detail": detail, "confidence": min([x.confidence for x in hits] + ([conf] if prev else [])),
                "truncated": False}

    # ------------------------------------------------------------------ mining

    def _mine(self, limit: int, bulk: int = BULK_FILES, ref: str = "HEAD") -> dict:
        """Which files each ordinary commit touched, under the names those files have at ``ref``."""
        head = self._head(ref)
        if not head or limit < 1:
            return {"head": head, "commits": [], "bulk": 0, "truncated": False}
        last = self._mined  # one read: another thread may replace it
        if last and last[0] == (head, limit, bulk):
            return last[1]
        commits, _ = self._commits(head, limit)
        alive, alias, out, skipped, edge = set(self.git.ls_tree(head)), {}, [], 0, self._boundary()
        for c in commits:
            if c.sha in edge:  # lists the whole tree as added
                continue
            files = {alias.get(new, new) for _, new, _ in c.files}
            for st, new, old in c.files:  # commits below this one know the file by its old name
                if st == "R" and old:
                    alias[old] = alias.get(new, new)
            if len(c.files) > bulk:
                skipped += 1
            elif files:
                out.append((c, files & alive))
        mined = {"head": head, "commits": out, "bulk": skipped, "truncated": self.coverage(limit, head)["truncated"]}
        self._mined = ((head, limit, bulk), mined)
        return mined

    def co_change(self, min_support: int = 3, limit_commits: int = 1000, bulk: int = BULK_FILES,
                  ref: str = "HEAD") -> list[Edge]:
        """Files that change in the same commits. Directed: confidence is P(dst changes | src changes), so
        each pair appears twice. Merges and commits over ``bulk`` files are skipped, and attrs say so.
        Correlation, not dependency."""
        mined = self._mine(limit_commits, bulk, ref)
        single, pair = Counter(), Counter()
        for _, files in mined["commits"]:
            single.update(files)
            pair.update(itertools.combinations(sorted(files), 2))
        n, out = len(mined["commits"]), []
        for (a, b), support in pair.items():
            if support < max(1, min_support):
                continue
            for src, dst in ((a, b), (b, a)):
                conf = support / single[src]
                out.append(Edge(
                    src=src, dst=dst, kind=EdgeKind.CO_CHANGES, provenance=Provenance.HISTORY,
                    confidence=round(conf, 4), evidence=f"{support} of {single[src]} commits touching {src}",
                    attrs={"support": support, "confidence": round(conf, 4),
                           "lift": round(conf * n / single[dst], 4), "commits_considered": n,
                           "bulk_commits_skipped": mined["bulk"], "truncated": mined["truncated"]}))
        return sorted(out, key=lambda e: (-e.attrs["support"], -e.confidence, -e.attrs["lift"], e.src, e.dst))

    def hotspots(self, limit: int = 20, limit_commits: int = 1000) -> list[dict]:
        """Files ranked by commits touching them x summed cyclomatic complexity of their functions at HEAD."""
        mined = self._mine(limit_commits)
        if not mined["commits"]:
            return []
        churn, authors, latest = Counter(), {}, {}
        for c, files in mined["commits"]:
            for f in files:
                churn[f] += 1
                authors.setdefault(f, set()).add(c.author)
                latest[f] = max(latest.get(f, 0), c.ts)
        by_file: dict[str, list] = {}
        for n in self._snap(mined["head"]).nodes.values():
            if n.kind in (NodeKind.FUNCTION, NodeKind.METHOD) and n.complexity:
                by_file.setdefault(n.path, []).append(n)
        rows = []
        for path, funcs in by_file.items():
            if churn[path]:
                cx = sum(n.complexity for n in funcs)
                top = sorted(funcs, key=lambda n: (-n.complexity, n.id))[:3]
                rows.append({"path": path, "churn": churn[path], "complexity": cx, "score": churn[path] * cx,
                             "authors": len(authors[path]), "last_changed": latest[path],
                             "top_symbols": [{"id": n.id, "complexity": n.complexity} for n in top],
                             "commits_considered": len(mined["commits"]),
                             "bulk_commits_skipped": mined["bulk"], "truncated": mined["truncated"]})
        return sorted(rows, key=lambda r: (-r["score"], r["path"]))[:limit]

    # ------------------------------------------------------------------ architecture

    def drift(self, rules: ArchitectureRules | None = None, limit: int = 50,
              budget_s: float = 60.0) -> dict:
        """Today's rules applied to past trunk commits (first parents), oldest first.

        Without rules only the coupling trend is reported, and mode is "coupling". Newer commits are
        analysed first, so running out of time shortens the past and sets ``truncated``.
        """
        rules = ArchitectureRules.load(self.git.root) if rules is None else rules
        out: dict = {"mode": "rules" if rules else "coupling", "points": [], "current": [], "introduced": [],
                     "resolved": [], "trend": None, "commits_analyzed": 0, "truncated": False,
                     "layers": [x.model_dump() for x in rules.layers]}
        head = self._head()
        if not head or limit < 1:
            return out
        commits, total = self._commits(head, limit, first_parent=True)
        previous: dict[str, dict] | None = None
        deadline, analyzed, edge = time.monotonic() + budget_s, [], self._boundary()
        for c in commits:
            if analyzed and time.monotonic() > deadline:
                break
            # default arguments: bind this commit, not the loop variable
            m = self._cached(f"metrics:{c.sha}", lambda c=c: structure_metrics(self._snap(c.sha)))
            found = self._cached(f"arch:{rules.fingerprint}:{c.sha}", lambda c=c: [
                {**v.model_dump(), "key": v.key} for v in rules.check(self._snap(c.sha))]) if rules else []
            analyzed.append((c, m, found))
        for c, m, found in reversed(analyzed):
            now = {v["key"]: v for v in found}
            out["points"].append({**_meta(c), **m, "violations": len(now)})
            if previous is not None:
                out["introduced"] += [{**_meta(c), "violation": v} for k, v in now.items() if k not in previous]
                out["resolved"] += [{**_meta(c), "violation": v} for k, v in previous.items() if k not in now]
            elif total == len(analyzed) and c.sha not in edge:  # the root commit introduced whatever it contains
                out["introduced"] += [{**_meta(c), "violation": v} for v in now.values()]
            previous = now
        first, last = out["points"][0], out["points"][-1]
        out.update(current=list((previous or {}).values()), commits_analyzed=len(analyzed),
                   truncated=total > len(analyzed) or self.coverage(ref=head)["shallow_clone"],
                   trend={k: {"start": first[k], "end": last[k], "change": round(last[k] - first[k], 4)}
                          for k in ("coupling", "cross_module_ratio", "mean_complexity", "violations")})
        return out

    # ------------------------------------------------------------------ regressions

    def suspects(self, test_or_symbol: str, good: str, bad: str, limit: int = 200,
                 budget_s: float = 120.0) -> list[dict]:
        """Commits in good..bad ranked by whether, how and how closely they touched what the target
        depends on. A ranking to order an investigation, never a finding: see each row's ``note``.
        Commits past the time budget are listed last with ``analyzed: False``."""
        good, bad = self.git.resolve(good), self.git.resolve(bad)
        closure: dict[str, ImpactItem] = {}
        found = False
        for sha in (bad, good):  # good as well: a dependency deleted since is only visible there
            snap = self._snap(sha)
            ids = lineage.resolve(test_or_symbol, snap)
            if not ids:
                continue
            found = True
            ids += [n.id for i in ids if i == snap.nodes[i].path for n in snap.nodes.values()
                    if n.path == i and n.id != i]
            for item in [ImpactItem(symbol_id=i, distance=0, confidence=1.0, path=[i]) for i in ids] + \
                    self.engine.dependencies(snap, ids, max_depth=6):
                old = closure.get(item.symbol_id)
                if old is None or (item.distance, -item.confidence) < (old.distance, -old.confidence):
                    closure[item.symbol_id] = item
        if not found:
            raise ValueError(f"{test_or_symbol!r} is not a known symbol at either end of the range")
        commits, total = self._commits(f"{good}..{bad}", limit)
        target_dir = test_or_symbol.split("::")[0].rpartition("/")[0]
        rows, deadline, edge = [], time.monotonic() + budget_s, self._boundary()
        for c in commits:
            if c.sha in edge:
                rows.append({**_meta(c), "score": 0.0, "analyzed": False, "touched": [],
                             "reasons": ["not analysable: its parent is not in this shallow clone"]})
                continue
            if rows and time.monotonic() > deadline:
                rows.append({**_meta(c), "score": 0.0, "analyzed": False, "touched": [],
                             "reasons": ["not analysed: time budget spent, call again to continue"]})
                continue
            changes = self._own_changes(c)
            touched = _touches(changes, closure)
            for x in changes:  # older commits know a renamed dependency by its former name
                if x.new_symbol_id in closure and x.symbol_id not in closure:
                    closure[x.symbol_id] = closure[x.new_symbol_id]
            reasons, miss = [], 1.0
            for t in touched:
                miss *= 1 - t["weight"]
                where = "the target itself" if t["distance"] == 0 else f"a dependency at distance {t['distance']}"
                reasons.append(f"{t['change']} change to {t['symbol_id']}, {where}")
            files = {p for _, new, old in c.files for p in (new, old) if p}
            if not touched and files & {i.split("::")[0] for i in closure}:
                miss *= 0.9
                reasons.append("touched a file the target depends on, but no symbol known to be used")
            manifests = sorted(f for f in files if f.rsplit("/", 1)[-1].startswith(_MANIFESTS))
            if manifests:
                miss *= 0.85
                reasons.append(f"changed build or dependency files: {', '.join(manifests[:3])}")
            fixtures = sorted(f for f in files if f.rsplit("/", 1)[-1] == "conftest.py"
                              and (target_dir + "/").startswith(f.rpartition("/")[0]))
            if fixtures:
                miss *= 0.7
                reasons.append(f"changed pytest fixtures that may apply: {', '.join(fixtures)}")
            if len(c.parents) > 1:
                sides = [bool(_touches(self._diff(p, c.sha).changes, closure)) for p in c.parents]
                if all(sides):
                    miss *= 0.5
                    reasons.append("first commit combining changes to the target's dependencies from every parent")
            rows.append({**_meta(c), "score": round(1 - miss, 4), "analyzed": True, "touched": touched[:20],
                         "reasons": reasons[:20] or ["no static link to the target found"]})
        rows.sort(key=lambda r: (-r["score"], not r["analyzed"]))  # stable: ties stay newest first
        for i, r in enumerate(rows, 1):
            r.update(rank=i, note=RANKING_NOTE, truncated=total > len(commits))
        return rows


def _member_change(sid: str, diff: SemanticDiff, kind: NodeKind) -> list[SymbolChange]:
    """A class or file has no fingerprint of its members, so changes to them are summarised here."""
    inside = (sid + ("." if "::" in sid else "::"),)
    found = [x for x in diff.changes if x.symbol_id.startswith(inside) or (x.new_symbol_id or "").startswith(inside)]
    if not found:
        return []
    names = [f"{x.kind.value} {x.symbol_id}" for x in found]
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    verdicts = {x.breaking for x in found}
    return [SymbolChange(kind=ChangeKind.BODY, symbol_id=sid, new_symbol_id=sid, node_kind=kind,
                         breaking=True if True in verdicts else None if None in verdicts else False,
                         detail=f"members changed: {', '.join(names[:5])}{more}",
                         confidence=min(x.confidence for x in found))]


def _engine_fingerprint(engine) -> str:
    """Cached diffs outlive the process, so they must not outlive the analysis code that made them."""
    source = inspect.getsourcefile(type(engine))
    files = sorted(Path(source).parent.rglob("*.py")) if source else []
    digest = hashlib.sha256(b"".join(f.read_bytes() for f in files))
    for a in getattr(engine, "registry", ()):
        digest.update(f"{a.name}:{a.version};".encode())
    return digest.hexdigest()[:12]


def _meta(c: CommitInfo) -> dict:
    return {"sha": c.sha, "ts": c.ts, "author": c.author, "subject": c.subject}


def _touches(changes: list[SymbolChange], closure: dict[str, ImpactItem]) -> list[dict]:
    out = []
    for x in changes:
        hit = closure.get(x.symbol_id) or closure.get(x.new_symbol_id or "")
        distance, conf = (hit.distance, hit.confidence) if hit else (0, 0.0)
        if not hit and "::" in x.symbol_id:
            # Calls often resolve only to the class; a changed method of it is a weaker match.
            head, _, qual = x.symbol_id.partition("::")
            owner = closure.get(f"{head}::{qual.rpartition('.')[0]}") if "." in qual else None
            if owner:
                hit, distance, conf = owner, owner.distance + 1, owner.confidence * 0.6
        if not hit or (x.node_kind == NodeKind.FILE and "::" not in hit.symbol_id and distance > 0):
            continue  # a file "changes" with any edit in it; its symbols carry the signal
        severity = _SUSPICION[x.kind]
        if x.breaking:
            severity = max(severity, 0.95)
        out.append({"symbol_id": x.new_symbol_id or x.symbol_id, "change": x.kind.value, "breaking": x.breaking,
                    "distance": distance, "path": hit.path, "detail": x.detail,
                    "weight": round(severity * conf * x.confidence / (1 + 0.5 * distance), 4)})
    return sorted(out, key=lambda t: -t["weight"])
