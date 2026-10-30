# Correctness review: genome, history, memory, context

Reviewer: an independent agent that wrote none of this code. 26 December 2026. Security was out of scope.
Engine source reviewed and measured: sha256 prefix `13c75fbc99233f55` over `src/helix/genome/**/*.py`.
No source or existing test was changed. All reproductions below were run; the outputs quoted are real.

**Verdict.** What the engine reports is mostly right. What it leaves out is the problem: it often misses things
and rarely says so. The worst cases are edits that change behaviour and produce no diff entry at all, and
memories reported as fresh after the code they describe was rewritten.

## Measurements

`research/scripts/engine_accuracy.py` writes `research/results/engine_accuracy.json`. The method and every
exclusion are in its docstring.

Sample: three installed pure-Python packages, chosen because they ship tests and differ in style. They are not a
random sample, and all three are libraries. Some test files were left out (listed in the JSON). TypeScript is one
7-file project written for this review.

| | referencing 0.37.0 | jsonschema 4.26.0 | joblib 1.6.0 | pooled |
|---|---|---|---|---|
| Lines / distinct tests run | 3,384 / 118 | 10,749 / 425 | 24,310 / 132 | |
| RESOLVER call edges judged by the trace | 424 | 683 | 494 | 1,601 |
| ... of those, right | 100% | 98.5% | 99.8% | **99.3%** |
| HEURISTIC call edges judged, right | 14 of 14 | 95 of 308 | 25 of 60 | 35.1% (134 of 382) |
| Traced caller/callee pairs | 403 | 813 | 610 | 1,826 |
| ... absent from the graph | 33.7% | 29.0% | 36.9% | **32.7%** |
| ... absent, package callers only | 29 of 59 | 138 of 337 | 94 of 247 | 40.6% |
| Tests executing a function that `tests_for` returns | 64.8% | 49.3% | 19.1% | **40.8%** (of 9,999 pairs) |
| Functions for which it returns none of them | 26 of 65 | 37 of 177 | 89 of 190 | 152 of 432 |
| Returned tests that do execute the function | 45.5% | 19.9% | 67.5% | |
| Single-function mutants with no diff entry | 6 of 296 | 12 of 843 | 18 of 1,705 | 1.3% (36 of 2,844) |
| Files with a re-pointed import and no diff entry | 7 of 7 | 22 of 22 | 19 of 19 | **48 of 48** |

TypeScript, against the compiler's own resolution: 34 of 34 RESOLVER edges right, 3 of 38 pairs missing.

How to read these:
- Precision covers only edges whose call was executed and could be matched to one expression. 1,574 of 3,187
  RESOLVER edges could not be judged that way, mostly because the selected tests never reach them (joblib: 1,294).
- Precision depends on the style of the code. The wrong edges come from patterns (finding 4) that these packages
  use rarely; code built on base classes will do worse.
- Missing pairs by cause: implicit protocol methods (`__eq__`, `__getitem__`, `with`) 202, methods on a receiver
  of unknown type 133, functions called through a value 121, nested functions 81, properties 43, constructors 17.
- A further 121 pairs pass through library frames (callbacks). None is in the graph. They are not in the 32.7%.
- The mutant rate depends on the mix of mutations. By kind it is all or nothing: 19 of 19 slice reversals,
  13 of 13 changed function-level imports and 4 f-string texts were silent. Every other kind was always detected.

## Findings, by harm

### 1. Behaviour changes that produce no diff entry (critical)

`engine.diff` returns zero changes for each of these. The file appears only in `SemanticDiff.files`.

| Edit | Cause |
|---|---|
| `xs[:n]` to `xs[n:]`; `xs[::2]` to `xs[:2]`; `x[a]` to `x[a,]` | `canon` drops `:` and `,` everywhere (`analyzers/base.py:177`, `:209`), but in a slice their position is the meaning |
| `f'grant\t{x}'` to `f'revoke\t{x}'`; `f'{x:>{w}}'` to `f'{x:<{w}}'` | If an f-string segment contains any escape (`\n`, `{{`), only the escape is hashed and its text is lost (`base.py:253-268`). The same happens to a format spec that contains `{}` |
| `from v1 import calc` to `from v2 import calc`, both in the repository; `import a as f, b as g` with a and b swapped; the same in TypeScript | Imports are skipped in every hash (`python.py:576`, `:591`; `typescript.py:563`) and never compared as edges |
| A re-export removed from `__init__.py`; `export` removed from a function; `export {a}`, `export * from` or a `module.exports` entry removed | `Differ.compare` (`diff.py:237`) ignores `is_public` and EXPORTS edges. Importers break |
| `@dataclass` to `@dataclass(frozen=True)` or `(kw_only=True)`; `@pytest.fixture` to `(scope='session')`; `@app.get('/x', dependencies=[adm])` to `@app.get('/x')`; a changed `status_code` | For "interface" and route decorators only the short name counts; arguments are discarded (`python.py:734-745`) |
| TypeScript: `go()` to `private go()`; a field made `readonly`; a class decorator removed | Modifiers and class decorators are not hashed (`typescript.py:950-971`, `:1001`, `:1038`) |

Reproduction: commit `def head(xs, n): return xs[:n]`, change it to `xs[n:]`, then diff.

Effect: this reaches the core of the product. `TransactionManager.observe` builds `actual_writes` from this diff
(`transactions/manager.py:298-302`). I registered a transaction, reversed the slice in its worktree and called
`observe`: `actual_writes` was `[]` and the state stayed `registered`. Conflict detection, contracts, `suspects`,
timelines and memory all inherit the gap. The verifier runs the full suite when it finds no linked test, but not
when the same change also contains a visible edit.

Fix:
1. In `canon`, keep `:` inside `slice`, and mark one-element tuples in subscripts.
2. For a node whose children do not cover its text, emit the uncovered text. In a scan of about 100 Python files
   only `string_content` and `format_specifier` had such gaps; 32 TypeScript files had none.
3. Hash decorator arguments and modifiers.
4. Compare resolved import and export edges per file, and mark functions that use a re-pointed name.
5. As a safety net, if a file's blob changed, nothing was reported and its tokens differ, emit a BODY change on
   the file with detail "changed in a way that was not classified". That makes any future gap visible.

### 2. Stale memory reported as fresh (critical)

`MemoryBank.evaluate` returns `('fresh', '')` in all of these cases:

- memory about a **file**, after a function in it is changed or deleted;
- memory about a **class**, after a method's body or signature changes, or the method is deleted;
- memory about a directory, after anything in it changes;
- memory about a function, after a nested function in it changes (a decorator's whole behaviour, for example);
- anything in finding 1, such as a re-pointed import.

Cause: a file's or class's `body_hash` leaves out members that have their own node, and `_deps`
(`memory/store.py:107-115`) uses `dependencies()`, which drops members because they are part of the seed
(`graph.py:67`, `:74`).

Effect: the context package gives this advice to the next agent with no SUSPECT label, because it relies on the
same function (`context/engine.py:337`).

Fix: record fingerprints of all contained nodes in `MemoryBaseline`. A changed or removed member makes the entry
suspect. Also refuse, or mark as unknown, an entry whose node has no fingerprint (directories).

Dependencies two steps away are not tracked either. That matches the docstring ("direct dependencies"), but
"fresh" should be described to users that way.

### 3. `tests_for` misses most of the tests that matter, silently (high)

Pooled, it returns 40.8% of the tests that really execute a function, and none of them for 152 of 432 functions.
Nothing in the result says it is partial. Minimal cases that return `[]`:

- an override reached through its base class: `B.run` calls `self.step()`, the test calls `S().run()`, asked about `S.step`;
- an operator or protocol method: the test does `M(1) + M(2)`, asked about `M.__add__`;
- `setUp` inherited from a base TestCase in another file;
- an autouse fixture in `conftest.py`.

Cause: `linker.overrides` runs only for abstract methods (`linker.py:1172`, `:1205`), and implicit protocol calls
and inherited or autouse setup have no edges.

Effect: an agent told to "run these tests" can pass them and still break the tests that cover its change. For the
verifier, a partial selection does not trigger the full suite; only an empty one does.

Fix:
1. When a resolved method has overrides below the static type, add HEURISTIC edges to them (`ask("below", ...)` exists).
2. Add HEURISTIC edges for operators, `with`, `len`, iteration and subscripts on receivers of known type.
3. Link tests to inherited `setUp` and to autouse fixtures.
4. Return a completeness hint. Do not describe selection as covering a change unless a trace supports it;
   `ingest_trace` already provides the means.

### 4. Guesses labelled RESOLVER at 0.95 (high)

In each case Python was run to see what is really called.

| Code | Graph says | Python runs | Where |
|---|---|---|---|
| `class D(A, B)`, `A` and `B` extend `O`, `B` overrides `m`; `D().m()` | `O.m` | `B.m` | depth-first search, not the MRO: `linker.py:939-944` |
| `def run(a: A): a = B(); a.go()` | `A.go` | `B.go` | an annotation blocks later bindings: `python.py:389` |
| `impl = A()`; another function does `global impl; impl = B()` | `A.go` | `B.go` | the rebinding is dropped: `python.py:389` |
| `def f()...; f = g; f()` | `f` | `g` | `python.py:678-681` sets `rebound`; the linker never reads it |
| `def f()...; from b import *; f()` | own `f` | `b.f` | `linker.py:690` |
| `def run(b: B): b.go()` called with a subclass that overrides `go` | `B.go` | `S.go` | `linker.py:1172` |
| `self.go()` in a base class, overridden below | base `go` | override | same |

The last two contradict the module's own rule that "a possible override give[s] HEURISTIC edges"
(`linker.py:3-5`). All 11 wrong edges in the sample are of this family: 10 follow an annotation to jsonschema's
`Validator` protocol instead of the concrete class, and 1 is an override in joblib.

Effect: `Provenance.verified` is true for these edges, so the context package does not flag them.

Fix: use C3 linearisation; treat an assignment to an annotated name, a `global` rebinding, `rebound` and a later
star import as extra candidates; downgrade to HEURISTIC when `below` is not empty or the type is a Protocol.

### 5. Context packages that omit direct dependencies without saying so (high)

- **Unresolved calls are never mentioned.** For `def place(repo, o): return repo.save(o)` the package contains
  no `Repo.save` and no uncertainty about it, because `save` is in `COMMON` (`linker.py:1129`). The same happens
  with four or more candidates (`:1135`), `getattr` dispatch and operators. Only unresolved *imports* are reported
  (`context/engine.py:242`).
- **Overrides are omitted.** Seed `B.run`: only `B.step` is shown, although a subclass overrides `step`.
- **The omission notice is misleading.** With 40 direct dependencies, 15 are cut by `MAX_NEIGHBOURS`
  (`:39`, `:219`) while 590 of 6,000 tokens are used, and the text says "15 lower-ranked items were left out for space".
- **Parse errors in a dependency's file are not reported**, only those in seed files (`:240`).
- A budget of 40 produced 60 tokens. The budget is not a hard limit below about 100.

Fix: have the linker record unresolved call sites per function and list them under "Uncertain"; name omitted
direct dependencies; apply the cap only when the budget is short; check `snap.errors` for neighbours too.

### 6. Shortened history presented as complete (high for shallow clones, otherwise medium)

- **Shallow clone.** `track` reports the boundary commit as the one that `added` the symbol, `truncated: False`.
  In a depth-4 clone of a 9-commit repository it named "o4", which never touched the file. `timeline` and `drift`
  check for a shallow clone; `track` does not (`history/machine.py:192-193`). CI checkouts are usually shallow.
- **Deleted symbol beyond the limit.** `track("a.py::f", limit=3)` returns `[]` when the deletion is older, the
  same as for a name that never existed. The condition at `:193` needs rows or a present symbol. CONTRACTS.md
  promises a `history_truncated` row.
- **File ids.** `track("m.py")` lists only commits that changed module-level code or the path. On 56 files from
  random histories, 55 differed from `git log --follow`. No commit was invented and no file rename was
  missed; all 205 missing commits edited, renamed or moved a function. The docstring promises "every commit that
  changed the symbol".
- **Deleted and restored.** A file deleted and added back starts at the restoration; `git log --follow` shows
  the earlier commits.

Fix: test `is-shallow-repository` in `track`; always add the truncation row when `total > len(commits)` and no
origin was found; for file ids use changes to any member, or state the limit in the row.

### 7. `breaking: False` for changes that break callers (high, narrow)

I compared `compare_signatures` with `inspect.Signature.bind` over 4,000 random signature pairs, trying every call
with up to 4 positional and 3 keyword arguments. Of 304 "not breaking" verdicts, 18 were wrong. These are
synthetic pairs, so the rate says nothing about real code. The patterns:

- `f(a, *args)` to `f(a, b=1, *args)`: the second argument now lands in `b` (`diff.py:97-98`);
- `f(d, /)` to `f(*, d=1)`, and `f(*, b)` to `f(b, /)`: called "accepts more call forms" (`diff.py:110-113`);
- a dataclass field with a default inserted **between** others: later positional arguments shift. Order is
  compared only among fields present on both sides (`diff.py:182-185`);
- TypeScript `f({a})` to `f({b: a})`: called a rename, but the key callers must pass changed (`diff.py:86`).

In the other direction, 93 of 3,696 "breaking" verdicts still accepted every old call, all of them because the
new version takes `**kw`. That is a safe error.

### 8. Renames reported with unjustified confidence (medium)

| Removed / added | Reported |
|---|---|
| `TIMEOUT = 30` / `PORT = 30` | renamed, 0.8 |
| `DEBUG = False` / `CACHE = False` | renamed, 0.8 |
| `class NotFound(Exception): pass` / `class Timeout(Exception): pass` | renamed, 0.8 |
| `def on_open(self): pass` / `def on_close(self): pass` | renamed, 0.8 |
| `grant()` / `deny()` with the return values swapped | renamed, 0.878 |

Cause: `score` (`diff.py:289-308`) gives full marks for equal bodies, and the discount for tiny bodies is only
0.8 in the same file. Effect: an agent is told to replace `TIMEOUT` with `PORT`, and memory names the wrong
successor. Fix: below a minimum body size, require similar names or updated call sites, or stay under the threshold.

Related: "the old location still exports it" makes a move `breaking: False` when the old file imports the name
under another alias (`from b import go as _g`) or only inside a function (`diff.py:407-413`). Both break
`from a import go`.

### 9. An unreadable file looks like deleted code (medium)

A syntax error in the head version, or a file that becomes oversized or minified, gives
`removed m.py::f, breaking: True, confidence 1.0`. `Snapshot.errors` knows the reason; the diff does not mention
it. Fix: when the head path is in `errors`, set breaking to None and say why.

### 10. Changes reported for formatting only (low)

Changing the quote style of an f-string, `any((x for x in y))` to `any(x for x in y)`, splitting a string literal
into adjacent parts, or parenthesising a union annotation is reported as BODY, VALUE or SIGNATURE. Wrapping a
call over several lines with a trailing comma, and comments, are correctly ignored.

## Checked and found correct

- **Signatures**: names, kinds and defaults matched `inspect.signature` for 878 of 879 functions. The exception
  is a function defined twice under `if`/`else`; the node shows the last definition.
- **Raised exceptions**: all statically visible `raise` statements were listed for 101 of 101 functions.
- **Symbol lineage**: `track` matched the generator's own record for 224 of 224 symbols over 14 random histories
  of edits, renames, moves and file renames.
- **Mutation detection**: constants outside f-strings, operators, comparisons, negated conditions, swapped
  arguments, removed statements, renamed attributes, dropped keywords and changed defaults were always reported.
- **Name resolution**: conditional and fallback imports, factories returning a union, shadowing by loop,
  comprehension, `except` and nested names, function-level imports, closures and class scope were resolved
  correctly or labelled HEURISTIC.
- **Breaking flags**: required parameter added, parameter removed or reordered, default removed, async and
  staticmethod changes, required interface member, optional to required in TypeScript.
- **Configuration**: changes in requirements, .env, YAML, CI jobs, SQL columns, tsconfig, pyproject, Dockerfile
  and npm scripts all appear.
- **Worktree snapshots**: no changes for a clean tree; modified and untracked files are included.
- **Memory**: a changed body gives suspect, a rename gives stale with the right successor, a changed direct
  dependency gives suspect, and comments or formatting leave it fresh.
- **Truncation**: `timeline` in a shallow clone, `track` with a limit on a live symbol, and the omitted count
  in context packages are reported.

## Not checked

`incremental_link=True`, JavaScript beyond a few CommonJS cases, endpoint and mount resolution, ORM models,
`drift` rules, `co_change` statistics and `hotspots` were read but not tested against an oracle. `suspects` was
tried on one repository: it ranked a commit that re-pointed an import (finding 1) level with an innocent one.
