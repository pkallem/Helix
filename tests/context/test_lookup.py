import os
import subprocess
import sys

import pytest

from helix.context.engine import ContextEngine
from helix.memory.store import MemoryBank
from helix.workspace import ClientConfig

FILES = {
    "shop/__init__.py": "",
    "shop/price.py": '''
        def order_total(amount: float, region: str) -> float:
            """Gross order total."""
            return amount * 2


        class Repo:
            def save(self, x):
                return x

            def settle_invoice(self, x):
                return x
    ''',
    "shop/cart.py": "class Cart:\n    def save(self, x):\n        return x\n",
    "api.py": '''
        from shop.price import order_total


        def show(amount):
            return order_total(amount, "uk")


        def close(store):
            store.save(1)
            return store.settle_invoice(2)
    ''',
    "tests/test_price.py": "from shop.price import order_total\n\n\ndef test_total():\n    assert order_total(1, 'uk') == 2\n",
}


@pytest.fixture
def ctx(repo):
    repo.commit("base", FILES)
    engine = repo.engine()
    return ContextEngine(repo.store, engine, MemoryBank(repo.store, engine))


def test_id_and_unique_name_give_the_same_card(ctx):
    card = ctx.lookup("order_total")
    assert card == ctx.lookup("shop/price.py::order_total") == ctx.lookup(" `./shop/price.py::order_total` ")
    assert card.splitlines() == [
        "shop/price.py:1-3 function order_total(amount: float, region: str) -> float | Gross order total.",
        "used by: api.py:4 show", "tests: tests/test_price.py::test_total"]


def test_uncertain_links_are_marked(ctx):
    guess = ctx.lookup("settle_invoice")
    assert "used by: api.py:8 close?" in guess and "tests: none known" in guess
    assert "no known code (+1 unresolved call to this name)" in ctx.lookup("Cart.save")
    assert "?" not in ctx.lookup("order_total")


def test_ambiguous_and_unknown_names(ctx, repo):
    lines = ctx.lookup("save").splitlines()
    assert [x.split()[0] for x in lines] == ["shop/cart.py:2", "shop/price.py:7"]
    assert ctx.lookup("zzqqxx") == "nothing found"
    assert ctx.lookup("order_totals").startswith("no exact match; similar:\nshop/price.py:1 ")
    repo.commit("many", {f"m{i}.py": "def handle(x):\n    return x\n" for i in range(8)})
    many = ctx.lookup("handle").splitlines()
    assert len(many) == 6 and many[-1] == "3 more; be more specific"
    for bad in ({"what": " "}, {"what": "x", "limit": 0}):
        with pytest.raises(ValueError):
            ctx.lookup(**bad)


def test_reads_the_given_worktree_and_not_head(ctx, repo, tmp_path_factory):
    tree = tmp_path_factory.mktemp("wt") / "agent"
    repo.git.worktree_add(tree, "HEAD")
    (tree / "shop/price.py").write_text("def order_total(cart):\n    return 0\n")
    (tree / "new.py").write_text("def fresh_symbol():\n    return 1\n")  # untracked
    assert "order_total(cart)" in ctx.lookup("order_total", tree, "tx_1")
    assert "new.py:1-2" in ctx.lookup("fresh_symbol", tree, "tx_1")
    assert "amount: float" in ctx.lookup("order_total") and "new.py" not in ctx.lookup("fresh_symbol")
    (repo.root / "shop/price.py").write_text("def order_total(main):\n    return 0\n")
    assert "order_total(main)" in ctx.lookup("order_total")


def test_the_limit_always_holds(ctx, repo):
    params = ", ".join(f"parameter_{i}: dict[str, list[int]]" for i in range(30))
    repo.commit("wide", {
        "wide.py": f"def wide({params}):\n    return 1\n",
        "users.py": "from wide import wide\n" + "".join(f"\n\ndef caller_number_{i}():\n    return wide()\n" for i in range(30)),
        "tests/test_wide.py": "from wide import wide\n" + "".join(f"\n\ndef test_number_{i}():\n    wide()\n" for i in range(30)),
        **{f"same{i}.py": f"def same({params}):\n    return 1\n" for i in range(9)}})
    for what in ("wide", "same", "wide.py", "caller number", "zzqqxx", "shop"):
        for limit in (1, 10, 25, 60, 120, 300, 700):
            text = ctx.lookup(what, limit=limit)
            assert 0 < len(text) <= limit, (what, limit)
    card = ctx.lookup("wide")
    assert "24 more" in card and "27 more" in card and card.count("\n") == 2


def test_the_client_sets_the_default_limit(ctx, repo):
    small = ContextEngine(repo.store, ctx.engine, ctx.memory, client=ClientConfig(lookup_chars=100))
    assert ctx.lookup_chars == 700 and small.lookup_chars == 100
    assert len(small.lookup("order_total")) <= 100 < len(ctx.lookup("order_total"))
    assert small.lookup("order_total", limit=700) == ctx.lookup("order_total")


def test_empty_repository(repo):
    engine = repo.engine()
    assert ContextEngine(repo.store, engine, MemoryBank(repo.store, engine)).lookup("x") == "nothing found"


def test_same_answer_under_any_hash_seed(ctx, repo):
    code = ("import sys; from helix.core.store import Store; from helix.genome.engine import GenomeEngine; "
            "from helix.context.engine import ContextEngine; s = Store(); "
            "c = ContextEngine(s, GenomeEngine(sys.argv[1], s), None); "
            "print([c.lookup(w) for w in ('order_total', 'save', 'settle_invoice', 'order price', 'Repo', 'api.py')])")
    out = {subprocess.run([sys.executable, "-c", code, str(repo.root)], env={**os.environ, "PYTHONHASHSEED": seed},
                          capture_output=True, text=True, check=True).stdout for seed in ("0", "1", "77")}
    assert len(out) == 1 and "order_total" in out.pop()
