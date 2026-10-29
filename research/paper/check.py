"""Structural checks for the manuscript when LaTeX is not installed. This does not replace compiling it."""

import json
import re
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
tex = re.sub(r"(?<!\\)%.*", "", (here / "main.tex").read_text())
tables = {n: re.sub(r"(?<!\\)%.*", "", (here / f"{n}.tex").read_text()) for n in re.findall(r"\\input\{(tables/\w+)\}", tex)}
bib = (here / "references.bib").read_text()
problems = []

stack = []
for kind, name in re.findall(r"\\(begin|end)\{([^}]*)\}", tex):
    if kind == "begin":
        stack.append(name)
    elif not stack or stack.pop() != name:
        problems.append(f"environment {name} is closed but was not the innermost one open")
problems += [f"environment {n} is never closed" for n in stack]

for label, text in (("main.tex", tex), ("references.bib", re.sub(r"(?m)^%.*", "", bib))):
    depth = 0
    for c in re.sub(r"\\[{}\\]", "", text):
        depth += (c == "{") - (c == "}")
        if depth < 0:
            break
    if depth:
        problems.append(f"{label}: unbalanced braces")
if len(re.findall(r"(?<!\\)\$", tex)) % 2:
    problems.append("odd number of $ signs")

keys = re.findall(r"@\w+\{([^,\s]+),", bib)
cited = {k.strip() for group in re.findall(r"\\cite\{([^}]*)\}", tex) for k in group.split(",")}
problems += [f"duplicate bibliography key {k}" for k in sorted({k for k in keys if keys.count(k) > 1})]
problems += [f"no bibliography entry for {k}" for k in sorted(cited - set(keys))]

made = [here.parent / "results" / f"{n}.tex" for n in re.findall(r"\\result\{(\w+)\}", tex)]
labels = re.findall(r"\\label\{([^}]*)\}", tex + "".join(tables.values()) + "".join(f.read_text() for f in made if f.exists()))
problems += [f"no label {r}" for r in sorted(set(re.findall(r"\\ref\{([^}]*)\}", tex)) - set(labels))]
for name, text in tables.items():
    if text.count("{") != text.count("}") or text.count(r"\begin{") != text.count(r"\end{"):
        problems.append(f"{name}: unbalanced")

# Typed figures must be the ones in the result files.
root = here.parent.parent


def load(path):
    return json.loads((root / path).read_text())


def need(table, wanted, where):
    for want in wanted:
        if want.replace("%", r"\%") not in tables.get(f"tables/{table}", ""):
            problems.append(f"tables/{table}: {want} ({where}) is in the result file and not in the table")


for package in ("pint", "mpmath", "sympy"):
    pooled = load(f"research/results/engine_accuracy_{package}.json")["pooled"]
    silent = round(pooled["diff_silent_share"] * pooled["diff_mutants"])  # the stored share is rounded
    need("engine", [f"{pooled['traced_direct_missing_share']:.1%}", f"{pooled['tests_for_share_returned']:.1%}", f"{pooled['resolver_precision']:.1%}",
                    f"{pooled['traced_direct_pairs']:,}", f"/{pooled['diff_mutants']:,}"], package)  # fmt: skip
    if abs(silent - {"pint": 0, "mpmath": 0, "sympy": 104}[package]) > 5:
        problems.append(f"engine: unreported changes of {package} disagree with the result file")

names = {"witness, guards removed": "Model writes tests, guards removed (criterion)", "witness, as accepted": r"\quad as accepted", "pairs with a test, not run": r"\quad tests not run",
         "asked for pairs": "Model asked for pairs only", "detector": "Static detector", "queue, existing tests": "Queue, existing tests",
         "queue, tests of both sides too": "Queue, both authors' tests"}  # fmt: skip
w4 = {s["split"]: s for s in load("benchmark/results/w4-score.json")["splits"]}
for arm, row in names.items():
    cells = [f"{a['found']} [{a['recall_exact'][0]:.2f}, {a['recall_exact'][1]:.2f}] & {a['false']}" for a in (w4[s]["all"]["arms"][arm] for s in ("blind", "heldout"))]
    need("unseen", [f"{row} & {' & '.join(cells)} "], "W4")
cells = []
for split in ("blind", "heldout"):
    fewer = w4[split]["without"]
    arm = fewer["arms"]["witness, guards removed"]
    cells.append(f"{arm['found']}/{fewer['conflicts']} [{arm['recall_exact'][0]:.2f}, {arm['recall_exact'][1]:.2f}] & {arm['false']}")
need("unseen", [" & ".join(cells) + " "], "W4, fewer repositories")

w6 = load("benchmark/realmerges/data/w6-run/score.json")["table"]
for kind, expected in (("planted, all", (20, 20)), ("twin, all", (0, 10)), ("natural, all", (0, 12))):
    for arm in ("arm 1", "arm 2"):
        if (w6[kind][arm]["found"], w6[kind][arm]["of"]) != expected:
            problems.append(f"W6: {kind}, {arm} disagrees with the result file")
w8 = [json.loads(line) for line in (root / "benchmark/realmerges/data/w8/projects.jsonl").read_text().splitlines() if line.strip()]
w8 = [p for p in w8 if p.get("clean, same tree") is not None or p.get("clean, code differs")]
merges = sum(p["merges"] for p in w8)
clean = sum(v for p in w8 for k, v in p.items() if k.startswith("clean"))
need("natural", [f"{clean:,} clean merges, {len(w8)} projects", f"{sum(p.get('clean, code differs', 0) for p in w8)} with different"], "W8")
runs = [json.loads(line) for line in (root / "benchmark/realmerges/data/w8/runs.jsonl").read_text().splitlines() if line.strip()]
confirmed = {p: sum(bool(r.get("confirmed")) for r in runs if (r["project"] == "pygments") == p) for p in (True, False)}
unrunnable = sum(r.get("why") == "no test passes on the recorded merge" for r in runs)
need("natural", [f"the 224; {unrunnable} could not be run & {confirmed[False]} conflicts from 2 projects; in Pygments {confirmed[True]} with"], "W8, stage 2")
falls = [load(f"research/results/engine_accuracy_split_{p}.json")["packages"][p]["direct_missing_share"]["fall"] for p in ("pint", "mpmath")]
if rf"the fall is {falls[0]:.0%} and {falls[1]:.0%}".replace("% and", " and").replace("%", r"\%") not in tex:
    problems.append("main.tex: the falls on pint and mpmath are not those of the result files")
fall = load("research/results/engine_accuracy_split_sympy.json")["packages"]["sympy"]["direct_missing_share"]["fall"]
for want in (f"{merges:,} merges", rf"by {fall:.0%}, where at least".replace("%", r"\%")):
    if want not in tex:
        problems.append(f"main.tex: {want} is in the result file and not in the text")

# In the result sections every paragraph with a figure names an existing source in a comment.
raw = (here / "main.tex").read_text()
results = raw.partition(r"\section{Results on Unseen Cases}")[2].partition(r"\section{When Is a Queue Enough?}")[0]
if not results:
    problems.append("the result sections were not found")
for paragraph in re.split(r"\n\s*\n", results):
    text = re.sub(r"(?m)(?<!\\)%.*|\\(ref|label|cite|input|(?:sub)*section)\{[^}]*\}|\\result\{[^}]*\}\{[^}]*\}|\\pending\{.*", "", paragraph)
    if not re.search(r"\d", text):
        continue
    source = re.search(r"(?m)^% Source: (.*)", paragraph)
    if not source:
        problems.append(f"no source named for: {' '.join(text.split())[:70]}")
        continue
    for path in re.findall(r"(?:docs|research|benchmark)/[\w./-]+\.\w+", source[1]):
        if not (root / path).exists():
            problems.append(f"source {path} does not exist")
pending = [n for n in re.findall(r"\\result\{(\w+)\}", tex) if n != "#1" and not (here.parent / "results" / f"{n}.tex").exists()]

print(f"{len(cited)} works cited, {len(keys)} in the bibliography, {len(pending)} result files pending: {', '.join(pending)}")
if "TO BE INSERTED" in tex:
    print("open item: the title is still a placeholder")
print(f"{len(re.findall(r'.pending{', tex))} gaps marked in the text")
print("\n".join(problems) or "structure ok (not compiled)")
sys.exit(bool(problems))
