"""Each test is a pair of changes that Git would merge, judged by the detector over real snapshots."""

import textwrap

import pytest

from helix.conflict.coverage import interactions
from helix.conflict.detector import DetectorConfig, _Graph
from helix.core.models import (
    Assumption,
    AssumptionKind,
    ChangeKind,
    ConflictKind,
    ConflictStatus,
    ReadEntry,
    Source,
    TxState,
    WriteEntry,
)
from helix.history.architecture import ArchitectureRules, Layer

DET, SUS = ConflictStatus.DETECTED, ConflictStatus.SUSPECTED

BASE = {
    "shop/__init__.py": "",
    "shop/pricing.py": """
        from dataclasses import dataclass

        TAX = 0.2
        LIMIT = 100


        @dataclass
        class Quote:
            net: float
            gross: float


        def total(net, qty=1):
            return net * qty * (1 + TAX)


        def quote(net):
            return Quote(net, total(net))


        def helper(x):
            return x + 1
        """,
    "shop/orders.py": """
        def place(items):
            return len(items)
        """,
    "shop/stock.py": """
        def count(sku):
            return len(sku)
        """,
    "shop/app.py": """
        from shop.orders import place
        from shop.stock import count


        def main(items):
            return place(items) + count("x")
        """,
    "tests/test_app.py": """
        from shop.app import main


        def test_main():
            assert main([1]) == 2
        """,
}
PRICING = "shop/pricing.py"


def pricing(old, new):
    assert old in BASE[PRICING]
    return {PRICING: BASE[PRICING].replace(old, new)}


ORDERS_USE_TOTAL = {"shop/orders.py": """
    from shop.pricing import total


    def place(items):
        return total(len(items), 2)
    """}


def names(c):
    return {s.name for s in c.signals}


def test_required_parameter_against_a_new_call(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("def total(net, qty=1):", "def total(net, currency, qty=1, *, strict):"))
    b = w.tx("b", ORDERS_USE_TOTAL)
    [c] = w.detect(a, b)
    assert (c.status, c.kind, c.tx_a, c.tx_b) == (DET, ConflictKind.INTERFACE, "tx_a", "tx_b")
    assert f"{PRICING}::total" in c.symbols and "shop/orders.py::place" in c.symbols
    assert "strict" in c.explanation and "total(len(items), 2)" in c.explanation and c.risk > 0.9
    # the argument order of the call does not matter
    assert [x.id for x in w.detect(b, a)] == [c.id]


def test_optional_parameter_is_silent(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("def total(net, qty=1):", "def total(net, qty=1, currency='EUR'):"))
    assert w.detect(a, w.tx("b", ORDERS_USE_TOTAL)) == []


def test_additions_are_silent(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("def helper(x):", "def extra(x):\n            return x\n\n\n        def helper(x):"))
    b = w.tx("b", {"shop/stock.py": BASE["shop/stock.py"] + "\n        def more():\n            return 1\n"})
    assert w.detect(a, b) == []


def test_breaking_change_nobody_uses_is_silent(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("def helper(x):", "def helper(x, y):"))
    assert w.detect(a, w.tx("b", ORDERS_USE_TOTAL)) == []


def test_removed_and_renamed(lab):
    w = lab(BASE)
    b = w.tx("b", ORDERS_USE_TOTAL)
    gone = w.tx("a", pricing("def total(net, qty=1):\n            return net * qty * (1 + TAX)", "").copy() | {
        PRICING: BASE[PRICING].replace("def total(net, qty=1):\n            return net * qty * (1 + TAX)\n", "")
        .replace("total(net)", "net")})
    [c] = w.detect(gone, b)
    assert (c.status, c.kind) == (DET, ConflictKind.REMOVED_OR_RENAMED)
    renamed = w.tx("r", {PRICING: BASE[PRICING].replace("def total(", "def grand_total(").replace(
        "Quote(net, total(net))", "Quote(net, grand_total(net))")})
    [c] = w.detect(renamed, b)
    assert c.status == DET and "grand_total" in c.suggested_action


def test_changed_constant_and_default(lab):
    w = lab(BASE)
    b = w.tx("b", {"shop/orders.py": """
        from shop.pricing import LIMIT, total


        def place(items):
            return min(LIMIT, total(len(items)))
        """})
    [c] = w.detect(w.tx("a", pricing("LIMIT = 100", "LIMIT = 5")), b)
    assert c.status == SUS and "value_changed" in names(c) and "from 100 to 5" in c.explanation
    [c] = w.detect(w.tx("d", pricing("qty=1", "qty=2")), b)
    assert "default_changed" in names(c) and "qty: 1 -> 2" in c.explanation
    # the call that passes the argument does not care about its default
    assert "default_changed" not in {n for c in w.detect(w.tx("e", pricing("qty=1", "qty=2")),
                                                         w.tx("f", ORDERS_USE_TOTAL)) for n in names(c)}


def test_swapped_parameters(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("def total(net, qty=1):", "def total(qty, net=1):"))
    [c] = w.detect(a, w.tx("b", ORDERS_USE_TOTAL))
    assert "argument_meaning_changed" in names(c)


def test_dataclass_fields(lab):
    w = lab(BASE)
    b = w.tx("b", {"shop/orders.py": """
        from shop.pricing import Quote


        def place(items):
            q = Quote(1, 2)
            return q.gross
        """})
    grown = w.tx("a", {PRICING: BASE[PRICING].replace("gross: float", "gross: float\n            currency: str")
                       .replace("Quote(net, total(net))", "Quote(net, total(net), 'EUR')")})
    [c] = w.detect(grown, b)
    assert c.status == DET and "currency" in c.explanation
    optional = w.tx("o", pricing("gross: float", "gross: float\n            currency: str = 'EUR'"))
    assert [c for c in w.detect(optional, b) if c.risk > 0.4] == []
    lost = w.tx("l", {PRICING: BASE[PRICING].replace("            gross: float\n", "")
                      .replace("Quote(net, total(net))", "Quote(net)")})
    assert any("removed_field_used" in names(c) for c in w.detect(lost, b))


def test_async_change(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("def helper(x):", "async def helper(x):"))
    b = w.tx("b", {"shop/orders.py": """
        from shop.pricing import helper


        def place(items):
            return helper(3)
        """})
    [c] = w.detect(a, b)
    assert "async_changed" in names(c)


def test_body_change_is_only_a_suspicion_and_transitive_is_weaker(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("(1 + TAX)", "(1 + TAX) + 1"))
    [direct] = w.detect(a, w.tx("b", ORDERS_USE_TOTAL))
    c = w.tx("c", {"shop/orders.py": """
        from shop.pricing import quote


        def place(items):
            return quote(1)
        """})
    # another number of the same kind is too weak a reason at a distance; another kind of value is not
    assert w.detect(a, c) == []
    d = w.tx("d", pricing("return net * qty * (1 + TAX)", "return str(net * qty * (1 + TAX))"))
    [far] = w.detect(d, c)
    assert direct.risk < w.detect(d, w.tx("e", ORDERS_USE_TOTAL))[0].risk
    [direct] = w.detect(d, w.tx("f", ORDERS_USE_TOTAL))
    assert direct.status == far.status == SUS and direct.risk > far.risk > 0
    assert "transitive_dependency" in names(far)


def test_same_edit_and_write_write(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("return x + 1", "return x + 2"))
    same = w.tx("s", pricing("return x + 1", "return x + 2"))
    assert w.detect(a, same) == []
    [c] = w.detect(a, w.tx("b", pricing("return x + 1", "return x + 3")))
    assert (c.kind, c.status) == (ConflictKind.WRITE_WRITE, SUS)
    gone = w.tx("g", {PRICING: BASE[PRICING].replace("def helper(x):\n            return x + 1\n", "")})
    [c] = w.detect(a, gone)
    assert c.status == DET and (c.tx_a, c.tx_b) == ("tx_g", "tx_a")


def test_methods_of_one_class_are_separate(lab):
    base = {"c.py": "class C:\n    def f(self):\n        return 1\n\n    def g(self):\n        return 2\n"}
    w = lab(base)
    a = w.tx("a", {"c.py": base["c.py"].replace("return 1", "return 10")})
    b = w.tx("b", {"c.py": base["c.py"].replace("return 2", "return 20")})
    assert w.detect(a, b) == []


def test_shared_test(lab):
    w = lab(BASE)
    a = w.tx("a", {"shop/orders.py": "def place(items):\n    return len(items) * 2\n"})
    b = w.tx("b", {"shop/stock.py": "def count(sku):\n    return 7\n"})
    [c] = w.detect(a, b)
    assert "shared_test" in names(c) and c.suggested_tests == ["tests/test_app.py::test_main"]
    assert w.detect(a, b, DetectorConfig.without("shared_dependents")) == []


def assumption(kind, symbol, **kw):
    return Assumption(symbol_id=symbol, kind=kind, statement=f"about {symbol}", source=Source.DECLARED, **kw)


def test_declared_assumptions(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("LIMIT = 100", "LIMIT = 5"))
    check = "def test_limit():\n    from shop.pricing import LIMIT\n    assert LIMIT == 100\n"
    b = w.tx("b", assumptions=[assumption(AssumptionKind.VALUE, f"{PRICING}::LIMIT", expected="100", check=check)])
    [c] = w.detect(a, b)
    assert c.status == DET and c.assumption_ids == [b.assumptions[0].id] and c.suggested_tests == [check]
    fine = w.tx("f", assumptions=[assumption(AssumptionKind.VALUE, f"{PRICING}::LIMIT", expected="5")])
    assert w.detect(a, fine) == []

    fields = w.tx("x", assumptions=[assumption(AssumptionKind.FIELDS, f"{PRICING}::Quote", expected="net, gross")])
    more = w.tx("m", pricing("gross: float", "gross: float\n            currency: str = 'EUR'"))
    less = w.tx("l", pricing("            gross: float\n", ""))
    assert w.detect(more, fields) == []
    assert w.detect(less, fields)[0].status == DET


def test_behaviour_assumption_reached_through_a_dependency(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("TAX = 0.2", "TAX = 0.3"))
    b = w.tx("b", assumptions=[assumption(AssumptionKind.INVARIANT, f"{PRICING}::quote")])
    [c] = w.detect(a, b)
    assert c.status == SUS and "assumption_at_risk" in names(c) and f"{PRICING}::TAX" in c.symbols


def test_declared_read(lab):
    w = lab(BASE)
    b = w.tx("b", read_set=[ReadEntry(symbol_id=f"{PRICING}::total", source=Source.DECLARED)])
    [c] = w.detect(w.tx("a", pricing("def total(net, qty=1):", "def total(net, qty):")), b)
    assert c.status == SUS and "interface_changed" in names(c)
    assert w.detect(w.tx("d", pricing("return x + 1", "return x + 2")), b) == []


def test_prediction_from_intentions(lab):
    w = lab(BASE)
    a = w.tx("a", intended_writes=[WriteEntry(symbol_id=f"{PRICING}::TAX")])
    b = w.tx("b", intended_writes=[WriteEntry(symbol_id=f"{PRICING}::total")])
    [c] = w.detect(a, b)
    assert c.status == SUS and "intended_overlap" in names(c) and c.tx_a == "tx_a"
    new = w.tx("n", intended_writes=[WriteEntry(symbol_id=f"{PRICING}::brand_new", change=ChangeKind.ADDED)])
    assert w.detect(new, b) == []
    # once a transaction has proposed, plans it did not carry out no longer count
    done = w.tx("p", {"shop/stock.py": "def count(sku):\n    return 0\n"}, intended_writes=a.intended_writes,
                state=TxState.APPROVED)
    assert w.detect(done, b) == []


def test_import_cycle_needs_both(lab):
    w = lab({"a.py": "X = 1\n", "b.py": "Y = 1\n"})
    a = w.tx("a", {"a.py": "import b\n\nX = 1\n"})
    b = w.tx("b", {"b.py": "import a\n\nY = 1\n"})
    [c] = w.detect(a, b)
    assert c.kind == ConflictKind.ARCHITECTURE and {"a.py", "b.py"} <= set(c.symbols)


def test_config_keys(lab):
    w = lab({"conf.py": "import os\n\nURL = os.environ['DB_URL']\n", "x.py": "Z = 1\n", ".env.example": "DB_URL=x\n"})
    a = w.tx("a", {"conf.py": "import os\n\nURL = os.environ['DATABASE']\n", ".env.example": "DATABASE=x\n"})
    b = w.tx("b", {"x.py": "import os\n\nZ = 1\n\n\ndef f():\n    return os.environ['DB_URL']\n"})
    assert any("config:DB_URL" in c.symbols for c in w.detect(a, b))


# ---------------------------------------------------------------- against the trunk


def test_trunk_breaks_a_transaction_and_the_reverse(lab):
    w = lab(BASE)
    new = w.commit(pricing("def total(net, qty=1):", "def total(net, qty, currency):"), w.base)
    tx = w.tx("b", ORDERS_USE_TOTAL)
    c = w.trunk(tx, w.base, new)[0]
    assert (c.tx_a, c.tx_b, c.status) == ("main", "tx_b", DET)

    trunk = w.commit(ORDERS_USE_TOTAL, w.base)
    breaker = w.tx("a", {PRICING: BASE[PRICING].replace("def total(net, qty=1):", "def total(net, qty, currency):")
                         .replace("total(net))", "total(net, 1, 'EUR'))")})
    [c] = w.trunk(breaker, w.base, trunk)
    assert (c.tx_a, c.tx_b, c.status) == ("tx_a", "main", DET) and "shop/orders.py::place" in c.symbols
    # it adapted every caller it could see, so before that commit nothing was wrong
    assert w.trunk(breaker, w.base, w.base) == []


def test_caller_left_behind_in_the_trunk(lab):
    w = lab(BASE)
    tx = w.tx("a", pricing("def total(net, qty=1):", "def total(net, qty):"))
    [c] = w.trunk(tx, w.base, w.base)
    assert c.status == DET and f"{PRICING}::quote" in c.symbols


def test_unrelated_trunk_movement_is_silent(lab):
    w = lab(BASE)
    new = w.commit(pricing("return x + 1", "return x + 2"), w.base)
    assert w.trunk(w.tx("b", ORDERS_USE_TOTAL), w.base, new) == []


@pytest.mark.parametrize("edit,signal", [
    (("def total(net, qty=1):", "def total(net, qty, currency):"), "call_incompatible"),
    (("def total(", "def grand_total("), "removed_symbol_used"),
])
def test_rebased_but_not_adapted(lab, edit, signal):
    w = lab(BASE)
    new = w.commit({PRICING: BASE[PRICING].replace(*edit)}, w.base)
    stale = w.tx("b", ORDERS_USE_TOTAL, base=new)
    assert signal in {n for c in w.trunk(stale, new, new, anchor=w.base) for n in names(c)}
    fixed = w.tx("c", {"shop/orders.py": """
        from shop.pricing import helper


        def place(items):
            return helper(2)
        """}, base=new)
    assert w.trunk(fixed, new, new, anchor=w.base) == []


def test_architecture_rule(lab):
    rules = ArchitectureRules([Layer(name="stock", paths=["shop/stock.py"]), Layer(name="p", paths=[PRICING])])
    w = lab(BASE)
    tx = w.tx("a", {"shop/stock.py": """
        from shop.pricing import helper


        def count(sku):
            return helper(1)
        """})
    [c] = w.trunk(tx, w.base, w.base, rules=rules)
    assert (c.kind, c.tx_b) == (ConflictKind.ARCHITECTURE, "main")


def test_one_dependency_is_reported_and_scored_once(lab):
    """The file imports the symbol and a function in it uses it: one piece of evidence."""
    w = lab(BASE)
    b = w.tx("b", {"shop/orders.py": """
        from shop.pricing import LIMIT, total


        def place(items):
            return min(LIMIT, total(len(items), 2))
        """})
    [c] = w.detect(w.tx("a", pricing("LIMIT = 100", "LIMIT = 5")), b)
    assert c.symbols == [f"{PRICING}::LIMIT", "shop/orders.py::place"]
    assert c.explanation.count("LIMIT` from 100") == 1 and "`shop/orders.py`" not in c.explanation
    [s] = c.signals
    assert c.risk == pytest.approx(s.weight * s.value)

    [c] = w.detect(w.tx("d", pricing("def total(net, qty=1):", "def total(net, currency, qty=1, *, strict):")), b)
    assert names(c) == {"call_incompatible"} and "shop/orders.py" not in c.symbols

    # module level code that makes its own call is not redundant
    twice = w.tx("t", {"shop/orders.py": ORDERS_USE_TOTAL["shop/orders.py"] + "\n    FIRST = total(1, 1)\n"})
    [c] = w.detect(w.tx("e", pricing("def total(net, qty=1):", "def total(net, qty, currency):")), twice)
    assert c.explanation.count("passes") + c.explanation.count("does not pass") >= 2


def test_lost_field_is_one_conflict(lab):
    w = lab(BASE)
    b = w.tx("b", {"shop/orders.py": """
        from shop.pricing import Quote


        def place(q: Quote):
            return q.gross
        """})
    a = w.tx("a", {PRICING: BASE[PRICING].replace("            gross: float\n", "")
                   .replace("Quote(net, total(net))", "Quote(net)")})
    assert len(w.detect(a, b)) == 1


def test_every_signal_can_be_switched_off(lab):
    w = lab(BASE)
    a = w.tx("a", pricing("def total(net, qty=1):", "def total(net, currency, qty=1):"))
    b = w.tx("b", ORDERS_USE_TOTAL)
    [c] = w.detect(a, b, DetectorConfig.without("call_compat"))
    assert c.status == SUS and names(c) == {"interface_changed"}
    assert w.detect(a, b, DetectorConfig.without("call_compat", "read_write")) == []
    with pytest.raises(ValueError):
        DetectorConfig.without("min_risk")


def test_typescript_call(lab):
    w = lab({"src/a.ts": "export function area(w: number, h: number): number {\n  return w * h;\n}\n",
             "src/b.ts": "export const Z = 1;\n"})
    a = w.tx("a", {"src/a.ts": "export function area(w: number, h: number, unit: string): number {\n  return w * h;\n}\n"})
    b = w.tx("b", {"src/b.ts": "import { area } from './a';\n\nexport function room(): number {\n  return area(2, 3);\n}\n"})
    [c] = w.detect(a, b)
    assert "call_incompatible" in names(c) and "unit" in c.explanation


# ---------------------------------------------------------------- compatible twins of a conflict

CLINIC = {
    "clinic/__init__.py": "",
    "clinic/schema.py": '''
        SCHEMA = """
        CREATE TABLE pets (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            colour TEXT
        );
        """
        ''',
    "clinic/pets.py": '''
        from dataclasses import dataclass


        @dataclass
        class Visit:
            pet: str
            length: int


        def weight(pet) -> float:
            return pet.grams / 1000


        def visits(rows):
            return [Visit(r[0], r[1]) for r in rows]


        def lookup(pets, name):
            for p in pets:
                if p.name == name:
                    return p
            return None


        def report(pets):
            return [weight(p) for p in pets]
        ''',
}
PETS = "clinic/pets.py"


def clinic(*pairs, path=PETS):
    text = textwrap.dedent(CLINIC[path])
    for old, new in pairs:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return {path: text}


def feature(body, name="feature"):
    head = "from clinic.pets import lookup, visits, weight\n\n\n"
    return {f"clinic/{name}.py": head + body}


def risk(found):
    return max((c.risk for c in found), default=0)


def test_changed_return_type_counts_by_what_is_done_with_the_result(lab):
    w = lab(CLINIC)
    a = w.tx("a", clinic(("-> float", "-> int"), ("pet.grams / 1000", "round(pet.grams)")))
    dropped = w.detect(a, w.tx("b", feature("def warm(p):\n    weight(p)\n")))
    [used] = w.detect(a, w.tx("c", feature("def heavy(p):\n    return weight(p) > 30.0\n")))
    assert dropped == [] and names(used) == {"return_changed"} and "compare" in used.explanation


def test_none_replaced_by_an_exception(lab):
    w = lab(CLINIC)
    a = w.tx("a", clinic(("    return None", "    raise KeyError(name)")))
    [waits] = w.detect(a, w.tx("b", feature("def known(ps, n):\n    return lookup(ps, n) is not None\n")))
    ready = w.detect(a, w.tx("c", feature(
        "def known(ps, n):\n    try:\n        lookup(ps, n)\n    except KeyError:\n        return False\n    return True\n")))
    assert "KeyError" in waits.explanation and waits.risk > risk(ready)


def test_optional_parameter_with_a_changed_body(lab):
    w = lab(CLINIC)
    b = w.tx("b", feature("def heavy(p):\n    return weight(p) > 30\n"))
    same = w.tx("a", clinic(("weight(pet)", "weight(pet, tare=0)"),
                            ("    return pet.grams / 1000", "    if tare:\n        return (pet.grams - tare) / 1000\n    return pet.grams / 1000")))
    other = w.tx("c", clinic(("weight(pet)", "weight(pet, tare=5)"), ("pet.grams / 1000", "(pet.grams - tare) / 1000")))
    assert w.detect(same, b) == [] and risk(w.detect(other, b)) > 0


def test_list_becomes_generator(lab):
    w = lab(CLINIC)
    b = w.tx("b", feature("def last(rows):\n    return visits(rows)[-1]\n"))
    line = "return [Visit(r[0], r[1]) for r in rows]"
    lazy = w.tx("a", clinic((line, "return (Visit(r[0], r[1]) for r in rows)")))
    fewer = w.tx("c", clinic((line, "return [Visit(r[0], r[1]) for r in rows if r[1]]")))
    [c] = w.detect(lazy, b)
    assert "generator instead of list" in c.explanation and c.risk > risk(w.detect(fewer, b))


def test_member_of_an_object_whose_type_is_unknown(lab):
    w = lab(CLINIC)
    b = w.tx("b", {"clinic/bill.py": "def price(items):\n    return sum(i.length * 2 for i in items)\n"})
    [c] = w.detect(w.tx("a", clinic(("length: int", "length: str"))), b)
    assert c.status == SUS and "matched by name" in c.explanation
    assert w.detect(w.tx("n", clinic(("length: int", "length: int\n    vet: str = ''"))), b) == []


def test_frozen_class(lab):
    w = lab(CLINIC)
    b = w.tx("b", {"clinic/fix.py": "def extend(v):\n    v.length = v.length + 5\n"})
    [c] = w.detect(w.tx("a", clinic(("@dataclass\n", "@dataclass(frozen=True)\n"))), b)
    assert "immutable" in c.explanation and "clinic/fix.py:2" in c.explanation
    assert w.detect(w.tx("s", clinic(("@dataclass\n", "@dataclass(slots=True)\n"))), b) == []


def test_dropped_column_and_its_harmless_twins(lab):
    w = lab(CLINIC)
    sql = 'def f(db):\n    return db.execute("{}").fetchall()\n'
    colours, all_names, star, put = (w.tx(n, {"clinic/q.py": sql.format(q)}) for n, q in (
        ("b1", "SELECT p.colour FROM pets p"), ("b2", "SELECT name FROM pets"), ("b3", "SELECT * FROM pets"),
        ("b4", "INSERT INTO pets (name) VALUES ('x')")))
    line = "    colour TEXT\n"
    path = "clinic/schema.py"
    gone = w.tx("a", clinic((line, "    coat TEXT\n"), path=path))
    more = w.tx("c", clinic((line, "    colour TEXT,\n    vet TEXT\n"), path=path))
    must = w.tx("d", clinic((line, "    colour TEXT,\n    vet TEXT NOT NULL\n"), path=path))
    [hit] = [c for c in w.detect(gone, colours) if "removed_field_used" in names(c)]
    assert hit.kind == ConflictKind.DB_SCHEMA and "`colour` of table `pets`" in hit.explanation
    assert w.detect(gone, all_names) == []
    assert all(w.detect(more, t) == [] for t in (colours, all_names, star, put))
    assert "does not set it" in " ".join(c.explanation for c in w.detect(must, put))


def test_independent_edits_of_one_function(lab):
    base = {"m.py": """
        def load(env):
            values = {}
            if "HOST" in env:
                values["host"] = env["HOST"]

            if "PORT" in env:
                values["port"] = int(env["PORT"])

            return values
        """}
    w = lab(base)

    def with_(old, new):
        return {"m.py": base["m.py"].replace(old, new)}

    a = w.tx("a", with_('= env["HOST"]\n', '= env["HOST"]\n            if "USER" in env:\n                values["user"] = env["USER"]\n'))
    b = w.tx("b", with_('int(env["PORT"])\n', 'int(env["PORT"])\n            if "TLS" in env:\n                values["tls"] = True\n'))
    c = w.tx("c", with_("return values", 'return {**values, "host": values.get("host", "").lower()}'))
    d = w.tx("d", with_('= env["HOST"]', '= env["HOST"].split(",")'))
    assert w.detect(a, b) == []
    [met] = w.detect(c, d)
    assert names(met) == {"write_write"} and "values['host']" in met.explanation


def test_reads_inferred_from_the_objective(lab):
    w = lab(CLINIC)
    a = w.tx("a", intended_writes=[WriteEntry(symbol_id=f"{PETS}::weight")])
    b = w.tx("b", objective="Warn when `weight` exceeds the limit", intended_writes=[WriteEntry(symbol_id="clinic/warn.py::warn")])
    vague = w.tx("c", objective="Mind the weight of the parcels")
    on = DetectorConfig(inferred_reads=True)
    [c] = w.detect(a, b, on)
    assert c.status == SUS and "inferred: its description names `weight`" in c.explanation
    assert w.detect(a, vague, on) == [] and w.detect(a, b) == []  # off by default


def test_edit_effects_can_be_switched_off(lab):
    w = lab(CLINIC)
    a = w.tx("a", clinic(("-> float", "-> int"), ("pet.grams / 1000", "round(pet.grams)")))
    b = w.tx("b", feature("def warm(p):\n    weight(p)\n"))
    assert w.detect(a, b) == [] and w.detect(a, b, DetectorConfig.without("edit_effects"))


PLUGINS = {
    "app/__init__.py": "REG = {}\n\n\ndef register(name):\n    def wrap(fn):\n        REG[name] = fn\n        return fn\n    return wrap\n",
    "app/sql/0001-users.sql": "CREATE TABLE users (id INTEGER);\n",
    "app/sql/0002-roles.sql": "CREATE TABLE roles (id INTEGER);\n",
    "docs/01-intro.md": "Hello\n",
}


def plugin(module, name, by="@register"):
    return {f"app/{module}.py": f'from app import register\nfrom click import option\n\n\n{by}("{name}")\ndef {module}_fn(v):\n    return v\n'}


def test_two_entries_under_one_name(lab):
    w = lab(PLUGINS)
    a = w.tx("a", plugin("upper", "case"))
    [c] = w.detect(a, w.tx("b", plugin("title", "case")))
    assert names(c) == {"duplicate_key"} and "'case'" in c.explanation and c.status == SUS
    assert [(i.changed_symbol, i.reader_symbol) for i in interactions(c)] == [
        ("app/upper.py::upper_fn", "app/title.py::title_fn")]
    assert w.detect(a, w.tx("c", plugin("title", "other"))) == []
    # a decorator of a library: `--all` on two commands is nothing shared
    x, y = w.tx("d", plugin("one", "--all", "@option")), w.tx("e", plugin("two", "--all", "@option"))
    assert w.detect(x, y) == []


def test_two_files_with_one_number(lab):
    w = lab(PLUGINS)
    a = w.tx("a", {"app/sql/0003-posts.sql": "CREATE TABLE posts (id INTEGER);\n"})
    [c] = w.detect(a, w.tx("b", {"app/sql/0003-tags.sql": "CREATE TABLE tags (id INTEGER);\n"}))
    assert names(c) == {"duplicate_key"} and "next free number" in c.suggested_action
    assert w.detect(a, w.tx("c", {"app/sql/0004-tags.sql": "CREATE TABLE tags (id INTEGER);\n"})) == []
    assert w.detect(a, w.tx("d", {"app/views/0003-tags.sql": "CREATE VIEW tags AS SELECT 1;\n"})) == []


def test_every_suspicion_names_the_code_to_execute(lab):
    w = lab(CLINIC)
    a = w.tx("a", clinic(("return pet.grams / 1000", "return str(pet.grams)")))
    direct = w.tx("b", feature("def heavy(p):\n    return weight(p) > 30\n"))
    far = w.tx("c", {"clinic/all.py": "from clinic.pets import report\n\n\ndef first(ps):\n    return report(ps)[0]\n"})
    same = w.tx("d", clinic(("return pet.grams / 1000", "return pet.grams / 453")))
    told = w.tx("e", feature("def heavy(p):\n    return weight(p) > 30\n", "told"), assumptions=[Assumption(
        symbol_id=f"{PETS}::weight", kind=AssumptionKind.BEHAVIOR, statement="kilograms", source=Source.DECLARED)])
    for other, reader in ((direct, "clinic/feature.py::heavy"), (far, "clinic/all.py::first"),
                          (same, f"{PETS}::weight"), (told, "clinic/told.py::heavy")):
        [c] = w.detect(a, other)
        assert [(i.changed_symbol, i.reader_symbol, i.covered) for i in interactions(c)] == [
            (f"{PETS}::weight", reader, None)], reader
        assert (c.tx_a, c.tx_b) == ("tx_a", other.id)


@pytest.mark.parametrize("edit, signal", [("lamp: int", "call_incompatible"), ("lamp: int = 5", "default_changed")])
def test_changed_default_of_a_field(lab, edit, signal):
    room = "from dataclasses import dataclass\n\n\n@dataclass\nclass Room:\n    width: int\n    lamp: int = 1\n"
    w = lab({"room.py": room})
    b = w.tx("b", {"hall.py": "from room import Room\n\n\ndef hall():\n    return Room(3).width\n"})
    [c] = w.detect(w.tx("a", {"room.py": room.replace("lamp: int = 1", edit)}), b)
    assert signal in names(c) and (c.status == DET) == (signal == "call_incompatible")


def test_without_contracts_another_signature_is_only_another_version(lab):
    w = lab(CLINIC)
    b = w.tx("b", feature("def heavy(p):\n    return weight(p) > 30\n"))
    [c] = w.detect(w.tx("a", clinic(("weight(pet)", "weight(pet, unit)"))), b, DetectorConfig.without("contracts"))
    assert names(c) == {"read_version_mismatch"}


def test_reader_is_the_code_and_not_the_test_that_runs_it(lab):
    w = lab(CLINIC)
    a = w.tx("a", clinic(("return pet.grams / 1000", "return str(pet.grams)")))
    code = "from clinic.pets import report\n\n\ndef first(ps):\n    return report(ps)[0]\n"
    test = "from clinic.first import first\nfrom clinic.pets import weight\n\n\ndef test_first():\n    assert {} == 2\n"
    both = w.tx("b", {"clinic/first.py": code, "tests/test_first.py": test.format("first([1]) == weight(1)")})
    apart = w.tx("c", {"clinic/first.py": code, "tests/test_first.py": test.format("weight(1)").replace(
        "from clinic.first import first\n", "")})
    for other, readers in ((both, ["clinic/first.py::first"]), (apart, ["tests/test_first.py::test_first"])):
        [c] = w.detect(a, other)
        assert [i.reader_symbol for i in interactions(c)] == readers


def test_none_where_there_was_none_before(lab):
    w = lab(CLINIC)
    a = w.tx("a", clinic(("    return pet.grams / 1000", "    if not pet.grams:\n        return None\n    return pet.grams / 1000")))
    [adds] = w.detect(a, w.tx("b", feature("def heavy(p):\n    return weight(p) + 1\n")))
    asks = w.detect(a, w.tx("c", feature("def known(p):\n    return weight(p) is not None\n")))
    assert "can now return None (arithmetic)" in adds.explanation and adds.risk > risk(asks)


@pytest.mark.parametrize("text", ["def size(x):\n    return x\n\n\ndef other(x:\n    return ((\n", "def size(x):\n    return 1\x00\n"])
def test_a_file_that_became_unreadable_is_neither_removed_nor_harmless(lab, text):
    good = "def size(x):\n    return x\n\n\ndef other(x):\n    return x\n"
    w = lab({"lib.py": good, "app.py": "A = 1\n", "b.py": "B = 1\n"})
    a = w.tx("a", {"lib.py": text})
    for name in ("size", "other"):
        [c] = w.detect(a, w.tx(name, {"app.py": f"from lib import {name}\n\n\ndef f():\n    return {name}(1) + 2\n"}))
        assert c.status == SUS and names(c) == {"read_version_mismatch"} and "unreadable" in c.explanation
        assert [(i.changed_symbol, i.reader_symbol) for i in interactions(c)] == [(f"lib.py::{name}", "app.py::f")]
    assert w.detect(a, w.tx("n", {"b.py": "B = 2\n"})) == []
    # the repair of a file that was unreadable before is no reason to worry
    assert w.trunk(w.tx("r", {"app.py": "A = 2\n"}, base=a.head_commit), a.head_commit, w.base) == []


def test_equally_good_paths_do_not_depend_on_the_order_of_a_set(lab):
    users = "abcdefgh"
    w = lab({"lib.py": "def low():\n    return 1\n\n\n" + "\n\n".join(f"def {u}():\n    return low()\n" for u in users)})
    graph = _Graph(w.engine.snapshot(w.base), runtime=False)
    for roots in ({f"lib.py::{u}" for u in users}, [f"lib.py::{u}" for u in reversed(users)]):
        assert graph.reach(roots, 2, reverse=False)["lib.py::low"][1] == ["lib.py::a", "lib.py::low"]


# --------------------------------------------------------------------- uses that reach other code

TARIFF = """\
class Tariff:
    def fee(self, weight):
        return weight * 2

    def quote(self, weight):
        return self.fee(weight) + 1


class Express(Tariff):
    label = "x"


class Bulk(Tariff):
    label = "b"
"""
FEE = "    label = \"x\"\n\n    def fee(self, weight):\n        return weight * 5\n"
SHOP = "from tariff import Bulk, Express, Tariff\n\n\n"


def with_fee(text):
    return TARIFF.replace("    label = \"x\"\n", text)


@pytest.mark.parametrize("code", [
    "def price(w):\n    return Express().fee(w) + 3\n",
    "def price(t: Tariff, w):\n    return t.fee(w) + 3\n",
    "class Night(Express):\n    def fee(self, weight):\n        return super().fee(weight) + 3\n",
])
@pytest.mark.parametrize("added", [True, False])
def test_override_that_comes_or_goes_is_suspected(lab, code, added):
    before, after = (TARIFF, with_fee(FEE))[:: 1 if added else -1]
    w = lab({"tariff.py": before, "shop.py": "A = 1\n"})
    a, b = w.tx("a", {"tariff.py": after}), w.tx("b", {"shop.py": SHOP + code})
    [c] = w.detect(a, b, DetectorConfig(min_risk=0))
    # Through the base type two methods were possible before the removal, so the genome is only half sure of either.
    assert bool(w.detect(a, b)) == (added or "t: Tariff" not in code)
    assert c.status == SUS and names(c) == {"read_version_mismatch"}
    assert ("added" if added else "removed") + " `tariff.py::Express.fee`" in c.explanation
    # the pair names what the combined code runs
    ran = "tariff.py::Express.fee" if added else "tariff.py::Tariff.fee"
    assert [i.changed_symbol for i in interactions(c)] == [ran]


@pytest.mark.parametrize("body", [
    "return weight * 2",
    "return super().fee(weight)",
    "\"\"\"Same.\"\"\"\n        print(weight)\n        return super().fee(weight)",
])
@pytest.mark.parametrize("added", [True, False])
def test_equivalent_override_is_no_finding(lab, body, added):
    other = with_fee(f"    label = \"x\"\n\n    def fee(self, weight):\n        {body}\n")
    before, after = (TARIFF, other)[:: 1 if added else -1]
    w = lab({"tariff.py": before, "shop.py": "A = 1\n"})
    b = w.tx("b", {"shop.py": SHOP + "def price(w):\n    return Express().fee(w) + 3\n"})
    assert w.detect(w.tx("a", {"tariff.py": after}), b) == []


@pytest.mark.parametrize("code", [
    "def price(w):\n    return Bulk().fee(w) + 3\n",  # a sibling
    "def price(w):\n    return Tariff().fee(w) + 3\n",  # exactly the base class
    "class Night(Bulk):\n    def fee(self, weight):\n        return super().fee(weight) + 3\n",
    "def price(w):\n    Express().fee(w)\n",  # the result is not used
])
def test_override_that_does_not_reach_the_use(lab, code):
    w = lab({"tariff.py": TARIFF, "shop.py": "A = 1\n"})
    assert w.detect(w.tx("a", {"tariff.py": with_fee(FEE)}), w.tx("b", {"shop.py": SHOP + code})) == []


def test_override_with_another_signature_is_suspected_only(lab):
    w = lab({"tariff.py": TARIFF, "shop.py": "A = 1\n"})
    a = w.tx("a", {"tariff.py": with_fee(FEE.replace("weight)", "weight, zone)", 1))})
    b = w.tx("b", {"shop.py": SHOP + "def price(w):\n    return Express().fee(w) + 3\n"})
    [c] = w.detect(a, b)
    assert c.status == SUS and "call_incompatible" in names(c)


def test_override_breaks_calls_the_writer_left_alone(lab):
    shop = SHOP + "def price(w):\n    return Express().fee(w) + 3\n"
    w = lab({"tariff.py": TARIFF, "shop.py": shop})
    [c] = w.trunk(w.tx("a", {"tariff.py": with_fee(FEE.replace("weight)", "weight, zone)", 1))}), w.base, w.base)
    assert c.status == SUS and names(c) == {"call_incompatible"}
    assert w.trunk(w.tx("n", {"tariff.py": with_fee(FEE)}), w.base, w.base) == []


def test_method_pulled_up_into_the_base_class_is_no_finding(lab):
    base = "class Tariff:\n    label = 1\n\n\nclass Express(Tariff):\n    def fee(self, w):\n        return w * 5\n"
    up = "class Tariff:\n    label = 1\n\n    def fee(self, w):\n        return w * 5\n\n\nclass Express(Tariff):\n    pass\n"
    w = lab({"tariff.py": base, "shop.py": "A = 1\n"})
    b = w.tx("b", {"shop.py": "from tariff import Express\n\n\ndef price(w):\n    return Express().fee(w) + 3\n"})
    assert w.detect(w.tx("a", {"tariff.py": up}), b) == []


CLEAN = "def clean(s):\n    return s.strip()\n"
LOUD = "\n\ndef clean(s):\n    return s.strip().upper()\n"


@pytest.mark.parametrize("hub, use", [
    ("from text import clean\n", "from hub import clean\n\n\ndef tag(s):\n    return clean(s) + '!'\n"),
    ("from text import *\n", "from hub import *\n\n\ndef tag(s):\n    return clean(s) + '!'\n"),
    ("from text import clean\n", "from hub import clean as c\n\n\ndef tag(s):\n    return c(s) + '!'\n"),
    ("from text import clean\n", "import hub\n\n\ndef tag(s):\n    return hub.clean(s) + '!'\n"),
    ("from text import clean\n", "def tag(s):\n    from hub import clean\n\n    return clean(s) + '!'\n"),
    ("A = 1\n", "from text import *\nfrom hub import *\n\n\ndef tag(s):\n    return clean(s) + '!'\n"),
])
def test_new_definition_that_hides_an_import(lab, hub, use):
    w = lab({"text.py": CLEAN, "hub.py": hub, "app.py": "B = 1\n"})
    b = w.tx("b", {"app.py": use})
    [c] = w.detect(w.tx("a", {"hub.py": hub + LOUD}), b)
    assert c.status == SUS and names(c) == {"read_version_mismatch"} and "`hub.py::clean`, which hides" in c.explanation
    assert [(i.changed_symbol, i.reader_symbol) for i in interactions(c)] == [("hub.py::clean", "app.py::tag")]
    for harmless in (hub + "\n\n" + CLEAN, "import text\n" + hub + "\n\ndef clean(s):\n    return text.clean(s)\n",
                     hub + LOUD.replace("clean", "other")):
        assert w.detect(w.tx("n", {"hub.py": harmless}), b) == []


@pytest.mark.parametrize("use", [
    "from text import clean\nfrom hub import A\n\n\ndef tag(s):\n    return clean(s) + '!' * A\n",  # not through the hub
    "from hub import *\nfrom text import *\n\n\ndef tag(s):\n    return clean(s) + '!'\n",  # the later import wins
    "from hub import *\nfrom text import *\n\n\ndef tag(clean):\n    return clean + '!'\n",  # a parameter
])
def test_new_definition_that_does_not_reach_the_use(lab, use):
    w = lab({"text.py": CLEAN, "hub.py": "A = 1\n", "app.py": "B = 1\n"})
    assert w.detect(w.tx("a", {"hub.py": "A = 1\n" + LOUD}), w.tx("b", {"app.py": use})) == []


def test_rebinding_can_be_switched_off(lab):
    w = lab({"tariff.py": TARIFF, "shop.py": "A = 1\n"})
    a, b = w.tx("a", {"tariff.py": with_fee(FEE)}), w.tx(
        "b", {"shop.py": SHOP + "def price(w):\n    return Express().fee(w) + 3\n"})
    assert w.detect(a, b, DetectorConfig.without("rebinding")) == []
