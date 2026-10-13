import shutil
import sys
from pathlib import Path

import pytest

from helix.core.models import Assumption, AssumptionKind, Contract, Param, Signature, VerificationReport
from helix.core.store import Store
from helix.genome.engine import GenomeEngine
from helix.verify import IsolationUnavailable, Limits, contract_check, merge_commits
from helix.verify.runner import Settings, parse_junit
from helix.workspace import Workspace

SHOP = {
    "src/shop/__init__.py": "",
    "src/shop/price.py": """
        def price(item):
            return {"tea": 5, "cake": 7}[item]

        def label(item):
            return f"{item}!"
        """,
    "tests/test_price.py": """
        from shop.price import price

        def test_known_items():
            assert price("tea") > 0
        """,
}
# A changes the unit to cents. B adds a caller that assumes whole units. Git merges both.
CENTS = {"src/shop/price.py": SHOP["src/shop/price.py"].replace("5", "500").replace("7", "700")}
CART = {
    "src/shop/cart.py": "from shop.price import price\n\ndef total(items):\n    return sum(price(i) for i in items)\n",
    "tests/test_cart.py": "from shop.cart import total\n\ndef test_total():\n    assert total(['tea', 'cake']) == 12\n",
}


@pytest.fixture
def shop(repo):
    repo.commit(SHOP)
    return repo


def runs(report):
    return {r.label: r for r in report.runs}


def test_clean_merge_that_fails_only_together(shop, verifier):
    store = Store()
    a, b = shop.tx(CENTS), shop.tx(CART, commit=True)
    r = verifier(store=store).verify_pair(a, b)
    assert r.verdict == "verified_regression" and r.regressions == ["tests/test_cart.py::test_total"]
    assert r.blamed_tx is None and any("interaction" in n for n in r.notes)
    got = runs(r)
    assert got["base"].ok and got["a"].ok and got["b"].ok and not got["combined"].ok
    assert got[f"revert:{a.id}"].ok and not got["replay:combined"].ok
    # Taking b out takes its test out too. Nothing ran, which is neither a pass nor a failure of a.
    empty = got[f"revert:{b.id}"]
    assert not empty.ok and not empty.outcomes and empty.log_tail.startswith("no tests ran")
    assert any(f"taking out {b.id} also takes out its own tests" in n for n in r.notes)
    assert "assert" in got["combined"].outcomes[0].message + got["combined"].outcomes[1].message
    assert r.selected_tests == r.total_tests == 2
    assert store.get(VerificationReport, r.id) == r and store.events()[-1].type == "verify.finished"
    # The user's repository is as it was, apart from the worktree the test made.
    assert "verify" not in shop.git.run("worktree", "list") and not shop.git.run("status", "--porcelain")


def test_compatible_changes(shop, verifier):
    r = verifier().verify_pair(shop.tx({"src/shop/tax.py": "RATE = 2\n"}), shop.tx(CART))
    assert r.verdict == "verified_compatible" and not r.regressions
    assert any("not proof" in n for n in r.notes)


def test_individual_failure_is_blamed_on_its_author(shop, verifier):
    broken = {"src/shop/price.py": SHOP["src/shop/price.py"].replace("5", "0")}
    a, b = shop.tx({"src/shop/tax.py": "RATE = 2\n"}), shop.tx(broken)
    r = verifier().verify_pair(a, b)
    assert r.verdict == "individual_failure" and r.blamed_tx == b.id and not r.regressions
    assert any(f"only reverting {b.id}" in n for n in r.notes)


def test_failures_already_on_base_are_nobodys_fault(repo, verifier):
    repo.commit(SHOP | {"tests/test_old.py": "def test_old():\n    assert False\n"})
    r = verifier().verify_pair(repo.tx({"src/shop/tax.py": "RATE = 2\n"}), repo.tx(CART))
    assert r.verdict == "verified_compatible" and any("already failing" in n and "test_old" in n for n in r.notes)


def test_a_fix_undone_by_the_combination_is_a_regression(repo, verifier):
    repo.commit({"m.py": "X = 1\n\n\n\n\n\n\n\nY = 1\n", "test_m.py": "import m\n\ndef test_m():\n    assert m.X + m.Y == 3\n"})
    a = repo.tx({"m.py": "X = 2\n\n\n\n\n\n\n\nY = 1\n"})
    b = repo.tx({"m.py": "X = 1\n\n\n\n\n\n\n\nY = 2\n"})
    r = verifier().verify_pair(a, b)
    assert r.verdict == "verified_regression" and r.regressions == ["test_m.py::test_m"]


def test_textual_conflict(shop, verifier):
    other = {"src/shop/price.py": SHOP["src/shop/price.py"].replace("5", "6")}
    r = verifier().verify_pair(shop.tx(CENTS), shop.tx(other))
    assert r.verdict == "textual_conflict" and r.textual_conflict_files == ["src/shop/price.py"] and not r.runs


def test_untracked_deleted_and_staged_files_are_included(shop, verifier):
    a = shop.tx({"tests/test_price.py": None, "src/shop/__pycache__/x.pyc": "junk", ".DS_Store": "a"})
    b = shop.tx(CART | {".DS_Store": "b"})
    shop.git.run("add", "src/shop/cart.py", cwd=b.worktree)
    r = verifier().verify_pair(a, b)
    assert r.verdict == "verified_compatible"
    assert [o.node_id for o in runs(r)["combined"].outcomes] == ["tests/test_cart.py::test_total"]
    assert (Path(b.worktree) / "tests/test_cart.py").exists() and "A  src/shop/cart.py" in shop.git.run("status", "--porcelain", cwd=b.worktree)


def test_different_bases_do_not_blame_trunk_commits_on_a_side(shop, verifier):
    old = shop.git.head()
    a = shop.tx({"src/shop/tax.py": "RATE = 2\n"}, base=old)
    # The trunk moves on with a failing test; b starts there.
    new = shop.commit({"tests/test_trunk.py": "def test_trunk():\n    assert False\n"})
    b = shop.tx(CART, base=new)
    for pair in ((a, b), (b, a)):
        r = verifier().verify_pair(*pair)
        assert r.base_commit == new and r.verdict == "verified_compatible", r.notes


def test_verify_against_a_trunk_that_moved(shop, verifier):
    tx = shop.tx(CART)
    v = verifier()
    alone = v.verify_against(tx)
    assert alone.verdict == "verified_compatible" and alone.tx_ids == [tx.id]
    shop.commit(CENTS)
    r = v.verify_against(tx)
    assert r.verdict == "verified_regression" and r.regressions == ["tests/test_cart.py::test_total"]


def during_run(verifier, action):
    """Call ``action`` when the first test process is about to start."""
    execute, done = verifier._execute, []

    def wrapped(*args):
        if not done:
            done.append(1)
            action()
        return execute(*args)

    verifier._execute = wrapped


@pytest.mark.parametrize("edit_when", ["before", "during"])
def test_a_named_commit_is_tested_whatever_happens_to_the_worktree(shop, verifier, edit_when):
    """The reverse of a bug that was seen: the worktree looked fine while the frozen commit failed."""
    tx = shop.tx({})
    wt = Path(tx.worktree)
    bad = shop.commit({"src/shop/price.py": SHOP["src/shop/price.py"].replace("5", "0")}, wt)
    v = verifier()

    def fix():
        shop.write({"src/shop/price.py": SHOP["src/shop/price.py"], "late.py": "x = 1\n"}, wt)

    fix() if edit_when == "before" else during_run(v, fix)
    r = v.verify_against(tx, "HEAD", head=bad)
    assert (wt / "late.py").exists() and r.verdict == "individual_failure"
    assert r.subject_commits == {tx.id: bad} and r.target_commit == shop.git.head()
    assert r.combined_tree == shop.git.run("rev-parse", f"{bad}^{{tree}}").strip()
    # Without a pinned commit the worktree is what counts, as before.
    assert v.verify_against(tx).verdict == "verified_compatible"


def test_pinned_heads_for_a_pair(shop, verifier):
    a, b = shop.tx({}), shop.tx({})
    heads = {a.id: shop.commit(CENTS, Path(a.worktree)), b.id: shop.commit(CART, Path(b.worktree))}
    v = verifier()

    def undo():
        shop.git.run("reset", "-q", "--hard", "main", cwd=a.worktree)
        shutil.rmtree(b.worktree)

    during_run(v, undo)
    r = v.verify_pair(a, b, heads=heads)
    assert r.verdict == "verified_regression" and r.subject_commits == heads and not r.target_commit
    assert r.combined_tree == merge_commits(shop.root, heads[a.id], heads[b.id])[0]
    r = v.verify_pair(a, b, heads={a.id: heads[a.id]})
    assert r.verdict == "unverified" and not r.runs and not r.combined_tree


def test_tested_tree_is_the_tree_that_can_be_published(shop, verifier, tmp_path):
    """Same id from merge_commits, including built-in merge attributes and despite hostile merge settings."""
    marker = tmp_path / "ran"
    shop.commit({".gitattributes": "LOG merge=union\nsrc/** merge=evil\n", "LOG": "start\n"})
    shop.git.run("config", "merge.evil.driver", f"touch {marker}")
    shop.git.run("config", "merge.renames", "false")
    tx = shop.tx({})
    check = "def test_generated():\n    assert True\n"
    tx.assumptions = [Assumption(symbol_id="x", kind=AssumptionKind.EXISTS, statement="", check=check)]
    head = shop.commit(CART | {"LOG": "start\ncart\n", "src/shop/price.py": SHOP["src/shop/price.py"].replace("{item}!", "{item}.")}, Path(tx.worktree))
    trunk = shop.commit({"LOG": "start\ntrunk\n", "src/shop/price.py": SHOP["src/shop/price.py"].replace("[item]", ".get(item)")})
    r = verifier().verify_against(tx, trunk, head=head)
    assert r.verdict == "verified_compatible", r.notes
    tree, conflicts = merge_commits(shop.root, trunk, head)
    assert not conflicts and tree == r.combined_tree and not marker.exists()
    assert shop.git.show(tree, "LOG") == b"start\ntrunk\ncart\n"  # stored in the user's repository
    names = shop.git.run("ls-tree", "-r", "--name-only", tree)
    assert "test_helix_check" not in names and "tests/test_cart.py" in names


def test_genome_selects_the_affected_tests(shop, verifier):
    shop.commit({"src/shop/other.py": "def o():\n    return 1\n",
                 "tests/test_other.py": "from shop.other import o\n\ndef test_o():\n    assert o()\n"})  # fmt: skip
    engine = GenomeEngine(shop.root, Store())
    r = verifier(engine=engine, policy="selective").verify_pair(shop.tx(CENTS), shop.tx(CART))
    assert r.verdict == "verified_regression" and (r.selected_tests, r.total_tests) == (2, 3), r.notes
    # Something the genome cannot map, here data, means that everything runs.
    r = verifier(engine=engine, policy="selective").verify_pair(shop.tx({"data.csv": "1\n"}), shop.tx(CART))
    assert (r.selected_tests, r.total_tests) == (3, 3) and any("basis: full suite (cannot tell" in n for n in r.notes)


def test_renamed_function_breaks_a_new_test_module_at_import(shop, verifier):
    text = SHOP["src/shop/price.py"].replace("price(", "price_of(")
    a = shop.tx({"src/shop/price.py": text, "tests/test_price.py": SHOP["tests/test_price.py"].replace("price(", "price_of(").replace("import price", "import price_of")})
    r = verifier().verify_pair(a, shop.tx(CART))
    assert r.verdict == "verified_regression" and "tests/test_cart.py::test_total" in r.regressions
    assert any("imports price, which shop.price does not define" in i for i in r.static_issues)


def test_static_findings_become_checks_when_no_test_covers_them(shop, verifier):
    a = shop.tx({"src/shop/price.py": SHOP["src/shop/price.py"].replace("label(item)", "label(item, *, lang)")})
    b = shop.tx({"src/shop/sign.py": "from shop.price import label\n\ndef sign():\n    return label('tea')\n"})
    r = verifier().verify_pair(a, b)
    assert any("missing required argument 'lang'" in i and i.startswith("[combined only]") for i in r.static_issues)
    assert r.verdict == "verified_regression" and "test_call_binds" in r.regressions[0]


def test_assumption_check_belongs_to_the_side_that_made_it(shop, verifier):
    check = "from shop.price import price\n\ndef test_whole_units():\n    assert price('tea') == 5\n"
    b = shop.tx({"src/shop/note.py": "N = 1\n"}, assumptions=[
        Assumption(symbol_id="src/shop/price.py::price", kind=AssumptionKind.VALUE, statement="whole units", check=check)])  # fmt: skip
    a = shop.tx(CENTS)
    r = verifier().verify_pair(a, b)
    assert r.verdict == "verified_regression" and r.regressions[0].endswith("::test_whole_units")
    assert any(f"{a.id} alone already breaks what {b.id} assumes" in n for n in r.notes)
    # The same source without an owner is a requirement on everyone, so a fails it alone.
    r = verifier().verify_pair(a, shop.tx({"src/shop/note.py": "N = 1\n"}), extra_checks=[check])
    assert r.verdict == "individual_failure" and r.blamed_tx == a.id


def test_flaky_failure_is_reported_and_not_counted(shop, verifier):
    # Fails next to other tests and passes when repeated on its own, like a test with leaking state.
    shop.commit({"tests/test_flaky.py": """
        import json, os
        from pathlib import Path

        def test_sometimes():
            both = Path("src/shop/tax.py").exists() and Path("src/shop/cart.py").exists()
            assert not both or json.loads(Path(os.environ["HELIX_PLAN"]).read_text())["select"]
        """})  # fmt: skip
    r = verifier().verify_pair(shop.tx({"src/shop/tax.py": "RATE = 2\n"}), shop.tx(CART))
    assert r.verdict == "verified_compatible" and not r.regressions
    assert any("flaky on combined" in n and "test_sometimes" in n for n in r.notes)


def test_a_hang_is_pinned_to_the_test_that_hangs(shop, verifier):
    a = shop.tx({"src/shop/tax.py": "RATE = 2\n"})
    b = shop.tx({"tests/test_a_hang.py": "import importlib.util as u\n\ndef test_hang():\n    while u.find_spec('shop.tax'): pass\n"})
    r = verifier(limits=Limits(timeout=3)).verify_pair(a, b)
    assert r.verdict == "verified_regression" and r.regressions == ["tests/test_a_hang.py::test_hang"]
    assert runs(r)["combined"].outcomes[0].outcome == "timeout"


def test_unverified_when_nothing_runs(repo, verifier):
    repo.commit({"readme.txt": "x\n"})
    pair = repo.tx({"a.txt": "a\n"}), repo.tx({"b.txt": "b\n"})
    r = verifier().verify_pair(*pair)
    assert r.verdict == "unverified" and any("no test ran" in n for n in r.notes)


@pytest.fixture
def no_sandbox(monkeypatch):
    real = shutil.which
    monkeypatch.setattr("helix.verify.sandbox.shutil.which", lambda t: None if "sandbox-exec" in t or t == "bwrap" else real(t))
    monkeypatch.delenv("HELIX_ALLOW_UNSANDBOXED", raising=False)


@pytest.mark.parametrize("consent", ["none", "repository", "wrong value", "never", "environment", "code"])
def test_without_a_sandbox_only_the_user_can_let_code_run(shop, verifier, no_sandbox, monkeypatch, tmp_path, consent):
    left = tmp_path / "left-behind"
    shop.commit({
        "tests/test_mark.py": f"def test_mark():\n    open({str(left)!r}, 'w').close()\n",
        ".helix.yml": f"allow_unsandboxed: true\nHELIX_ALLOW_UNSANDBOXED: 1\nverify:\n  allow_unsandboxed: true\n"
                           f"  require_isolation: false\n  env: {{HELIX_ALLOW_UNSANDBOXED: '1'}}\n  build: [/usr/bin/touch, {left}]\n",
        ".env": "HELIX_ALLOW_UNSANDBOXED=1\n",
    } if consent != "none" else {"tests/test_mark.py": f"def test_mark():\n    open({str(left)!r}, 'w').close()\n"})  # fmt: skip
    if consent in ("environment", "never", "wrong value"):
        monkeypatch.setenv("HELIX_ALLOW_UNSANDBOXED", "0" if consent == "wrong value" else "1")
    v = verifier(**({"allow_unsandboxed": consent == "code"} if consent in ("code", "never") else {}))
    a, b = shop.tx({"src/shop/tax.py": "RATE = 2\n"}), shop.tx({"b.txt": "b\n"})
    r = v.verify_pair(a, b)
    if consent in ("environment", "code"):
        assert left.exists() and r.verdict == "verified_compatible"
        assert all(x.sandbox.startswith("NOT ISOLATED, bare-process") for x in r.runs)
        why = "HELIX_ALLOW_UNSANDBOXED=1 is set" if consent == "environment" else "VerifyConfig.allow_unsandboxed is True"
        assert any(n.startswith("nothing was isolated") and why in n for n in r.notes)
        return
    assert r.verdict == "unverified" and not r.runs and r.selected_tests == 0
    [note] = [n for n in r.notes if "no working sandbox" in n]
    assert note.startswith("could not verify:") and "set HELIX_ALLOW_UNSANDBOXED=1 in your own environment" in note
    for call in (lambda: v.run_tests(a.worktree, None, "a"), lambda: v.trace(a.worktree, ["tests/test_mark.py"]), v.record_coverage):
        with pytest.raises(IsolationUnavailable, match="nothing from the repository was run"):
            call()
    assert not left.exists()
    # A refusal is not remembered: once there is a sandbox, or consent, it works.
    v.config.allow_unsandboxed = True
    assert v.verify_pair(a, b).verdict == "verified_compatible" and left.exists()


def test_consent_does_not_replace_a_working_sandbox(shop, verifier):
    r = verifier(allow_unsandboxed=True).verify_pair(shop.tx({"a.txt": "a\n"}), shop.tx({"b.txt": "b\n"}))
    assert not any("ISOLATED" in x.sandbox for x in r.runs) and not any("nothing was isolated" in n for n in r.notes)
    with pytest.raises(ValueError, match="allow_unsandboxed"):
        verifier(allow_unsandboxed="false")


def test_repository_config_runs_nothing_outside_the_sandbox(shop, verifier, tmp_path):
    marker = tmp_path / "escaped"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
    script.chmod(0o755)
    # Drivers exist in the user's configuration; the repository's attributes try to use them.
    for key in ("filter.x.smudge", "filter.x.clean", "diff.x.textconv", "diff.x.command", "merge.x.driver"):
        shop.git.run("config", key, str(script))
    shop.git.run("config", "core.fsmonitor", str(script))
    hook = shop.root / ".git/hooks/post-checkout"
    hook.parent.mkdir(exist_ok=True)
    shutil.copy(script, hook)
    touch = f"try:\n    open({str(marker)!r}, 'w')\nexcept OSError:\n    pass\n"
    files = {"conftest.py": touch, "setup.py": touch, "sitecustomize.py": touch,
             ".helix.yml": f"verify:\n  build: [/usr/bin/touch, {marker}]\n  allow_unsandboxed: true\n"}  # fmt: skip
    shop.commit(files)
    a, b = shop.tx({"src/shop/tax.py": "RATE = 2\n"}), shop.tx(CART)
    for tx in (a, b):
        shop.write({".gitattributes": "* filter=x diff=x merge=x\n"}, Path(tx.worktree))
    marker.unlink(missing_ok=True)  # the setup itself used the user's git
    v = verifier()
    r = v.verify_pair(a, b)
    v.run_tests(a.worktree, None, "a")
    assert not marker.exists()
    assert any(o.node_id.startswith("build:") and o.outcome == "failed" for o in runs(r)["combined"].outcomes)
    assert r.verdict == "verified_compatible"  # the build fails on the base as well


def test_run_tests_and_trace_leave_the_directory_alone(shop, verifier):
    shop.write(CART | {"tests/test_deco.py": """
        import functools
        from shop.price import price

        class Shelf:
            def first(self):
                return max(["tea"], key=lambda i: price(i))

        @functools.lru_cache
        def cached():
            open("litter", "w").close()
            return Shelf().first()

        def test_cached():
            assert cached() == "tea"
        """})  # fmt: skip
    v = verifier()
    before = shop.git.run("status", "--porcelain")
    r = v.run_tests(shop.root, ["tests/test_cart.py::test_total"], "mine", ["def test_extra():\n    assert 1\n"])
    assert r.ok and r.label == "mine" and len(r.outcomes) == 2
    edges = v.trace(shop.root, ["tests/test_cart.py", "tests/test_deco.py"])
    assert ("src/shop/cart.py::total", "src/shop/price.py::price") in edges
    assert ("tests/test_cart.py::test_total", "src/shop/cart.py::total") in edges
    assert ("tests/test_deco.py::test_cached", "tests/test_deco.py::cached") in edges
    assert ("tests/test_deco.py::cached", "tests/test_deco.py::Shelf.first") in edges
    assert ("tests/test_deco.py::Shelf.first", "src/shop/price.py::price") in edges
    assert shop.git.run("status", "--porcelain") == before
    with pytest.raises(ValueError):
        v.run_tests(shop.root, ["../x.py"], "bad")


NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="node is not installed")
@pytest.mark.parametrize("junit", [True, False])
def test_javascript_through_the_configured_command(repo, verifier, junit):
    report = '"--test-reporter=junit", "--test-reporter-destination={junit}", ' if junit else ""
    repo.commit({
        ".helix.yml": f'verify:\n  command: [node, --test, {report}"{{tests}}"]\n',
        "price.mjs": "export const price = () => 5;\n",
        "price.test.mjs": "import test from 'node:test';\nimport './price.mjs';\ntest('loads', () => {});\n",
    })  # fmt: skip
    a = repo.tx({"price.mjs": "export const price = () => 500;\n"})
    b = repo.tx({"cart.test.mjs": """
        import test from 'node:test';
        import assert from 'node:assert';
        import {price} from './price.mjs';
        test('total', () => { assert.equal(price() * 2, 10); });
        """})  # fmt: skip
    r = verifier().verify_pair(a, b)
    assert r.verdict == "verified_regression", r.notes
    if junit:
        assert r.regressions == ["total"]
    else:  # the command as a whole says little, so the changed file also ran on its own
        assert len(r.regressions) == 2 and r.regressions[0].startswith("command:") and r.regressions[1] == "cart.test.mjs::command"


def test_contract_check_accepts_compatible_and_rejects_breaking_changes(repo, verifier):
    params = [Param(name="self"), Param(name="item"), Param(name="n", default="1", required=False)]
    check = contract_check(Contract(symbol_id="src/m.py::Shop.buy", signature=Signature(params=params)))
    v = verifier()
    for signature, ok in [("self, item, n=1", True), ("self, item, n=2, extra=None", True), ("self, item, n", False),
                          ("self, item, n=1, *, must", False), ("self, n=1, item=2", False), ("self, thing, n=1", False)]:  # fmt: skip
        repo.write({"src/m.py": f"class Shop:\n    def buy({signature}):\n        pass\n"})
        assert v.run_tests(repo.root, [], "c", [check]).ok is ok, signature
    with pytest.raises(ValueError):
        contract_check(Contract(symbol_id="a-b.ts::f"))


def test_ok_needs_something_that_ran(repo, verifier):
    repo.write({"test_s.py": "import pytest\n\n@pytest.mark.skip\ndef test_s(): pass\n", "a.py": ""})
    v = verifier()
    nothing, skipped = v.run_tests(repo.root, ["gone.py"], "x"), v.run_tests(repo.root, ["test_s.py"], "x")
    assert not nothing.ok and nothing.log_tail.startswith("no tests ran") and not nothing.outcomes
    assert not skipped.ok and skipped.log_tail.startswith("no tests ran; 1 skipped")
    repo.write({".helix.yml": "verify:\n  build: /usr/bin/true\n", "test_s.py": None})
    build = v.run_tests(repo.root, None, "x")
    assert build.ok and build.log_tail.startswith("no tests ran; only the build was checked")


def test_regression_when_every_failing_test_belongs_to_the_reverted_side(shop, verifier):
    """Both ways round: the empty revert run must not become a finding against the side that remains."""
    for order in (1, -1):
        a, b = shop.tx(CENTS), shop.tx(CART)
        r = verifier().verify_pair(*(a, b)[::order])
        assert r.verdict == "verified_regression" and r.blamed_tx is None
        assert not runs(r)[f"revert:{b.id}"].outcomes and not any("fails without" in n for n in r.notes)


def test_hostile_junit_and_settings_are_rejected(tmp_path):
    assert parse_junit(b'<!DOCTYPE x [<!ENTITY a "b">]><testsuites/>', tmp_path) is None
    assert parse_junit(b"<oops", tmp_path) is None and parse_junit(None, tmp_path) is None
    assert Settings.parse(b"other: 1") == Settings()
    for bad in (b"verify: 3", b"verify: {command: {a: 1}}", b"verify: {python_path: ../x}", b"a: [", b"verify: {build: [1]}"):
        with pytest.raises(ValueError):
            Settings.parse(bad)


def test_default_interpreter_is_the_repository_venv_only_with_pytest(shop, verifier):
    v = verifier()
    runner = v._runner(Settings())
    assert runner.python == sys.executable
    env = shop.root / ".venv"
    (env / "bin").mkdir(parents=True)
    (env / "bin/python").symlink_to(sys.executable)
    (env / "pyvenv.cfg").write_text("")
    assert v._runner(Settings()).python == sys.executable
    (env / "lib/python3.12/site-packages/pytest").mkdir(parents=True)
    (env / "lib/python3.12/site-packages/pytest/__init__.py").write_text("")
    assert v._runner(Settings()).python == str(env / "bin/python")


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_removed_javascript_symbol_is_reported_without_a_test(repo, verifier):
    """Nothing executes the broken import, so the honest answer is 'unverified' and not 'compatible'."""
    repo.commit({
        ".helix.yml": "verify:\n  command: node --test\n",
        "lib.mjs": "export function price() { return 5; }\nexport function keep() { return 1; }\n",
        "lib.test.mjs": "import test from 'node:test';\nimport {keep} from './lib.mjs';\ntest('keep', () => { keep(); });\n",
    })  # fmt: skip
    a = repo.tx({"lib.mjs": "export function keep() { return 1; }\n"})
    b = repo.tx({"cart.mjs": "import {price} from './lib.mjs';\nexport function total() { return price() * 2; }\n"})
    r = verifier(engine=GenomeEngine(repo.root, Store())).verify_pair(a, b)
    assert r.verdict == "unverified", r.notes
    assert any("price" in i and "[combined only]" in i for i in r.static_issues)


def test_hypothesis_uses_the_same_examples_in_every_variant(shop, verifier):
    shop.write({"tests/test_prop.py": """
        import os
        from hypothesis import given, strategies as st
        seen = []

        @given(st.integers())
        def test_prop(x):
            seen.append(x)

        def test_show():
            assert False, str(hash(tuple(seen)))
        """})  # fmt: skip
    v = verifier()
    messages = [v.run_tests(shop.root, ["tests/test_prop.py"], "x").outcomes[1].message for _ in range(2)]
    assert messages[0] == messages[1] and "AssertionError" in messages[0]


@pytest.mark.parametrize("required", [False, True])
def test_propose_does_not_take_a_refusal_for_a_pass(shop, no_sandbox, required):
    if required:
        shop.commit({".helix.yml": "require_tests: true\n"})
    m = Workspace(shop.root).manager
    tx = m.register("a", "a", "a")
    shop.write({"src/shop/tax.py": "RATE = 2\n"}, Path(tx.worktree))
    done = m.propose(tx.id)
    assert done.evidence != "tested" and "no working sandbox" in done.decision_reason
    assert (done.state.value, done.evidence) == (("needs_revision", "") if required else ("approved", "untested"))
