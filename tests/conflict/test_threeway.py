"""What one side adds must never look like something the other side removed."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from helix.conflict.threeway import apply_delta
from helix.core.models import Assumption, AssumptionKind, Node, NodeKind, Param, Signature, Source

BAD = {"removed_symbol_used", "removed_field_used", "call_incompatible", "interface_changed", "assumption_violated",
       "argument_meaning_changed", "value_changed", "return_changed", "async_changed", "default_changed"}


def signals(conflicts):
    return {s.name for c in conflicts for s in c.signals}


# file, base text, side a, side b: both extend the same thing and use only their own addition
EXTENSIONS = {
    "dataclass field": ("""
        from dataclasses import dataclass


        @dataclass
        class Room:
            width: int
        {a_member}{b_member}

        {user}
        """, "            lamp: str = 'on'\n", "            door: str = 'oak'\n",
        "def light(r: Room):\n            return Room(1, lamp='off').lamp + r.lamp\n",
        "def enter(r: Room):\n            return Room(1, door='pine').door + r.door\n"),
    "enum member": ("""
        from enum import Enum


        class Colour(Enum):
            RED = 1
        {a_member}{b_member}

        {user}
        """, "            BLUE = 2\n", "            GREEN = 3\n", "def sky():\n            return Colour.BLUE\n",
        "def grass():\n            return Colour.GREEN\n"),
    "keyword parameter": ("""
        def draw(shape{a_param}{b_param}):
            return shape

        {user}
        """, ", fill=None", ", border=0", "def filled():\n            return draw('box', fill='red')\n",
        "def framed():\n            return draw('box', border=2)\n"),
    "module constant": ("""
        SIZE = 1
        {a_top}{b_top}

        {user}
        """, "LEFT = 2\n", "RIGHT = 3\n", "def go_left():\n            return LEFT + SIZE\n",
        "def go_right():\n            return RIGHT + SIZE\n"),
    "exception": ("""
        class Oops(Exception):
            pass

        {a_top}{b_top}

        def work(x):
            return x

        {user}
        """, "class TooBig(Oops):\n            pass\n", "class TooSmall(Oops):\n            pass\n",
        "def grow(x):\n            raise TooBig(x)\n", "def shrink(x):\n            raise TooSmall(x)\n"),
}


def sides(template, a, b, use_a, use_b):
    def fill(x, y, user):
        out = template
        for k in ("member", "param", "top"):
            out = out.replace("{a_%s}" % k, x).replace("{b_%s}" % k, y)
        return {"lib.py": out.replace("{user}", user)}

    return fill("", "", ""), fill(a, "", use_a), fill("", b, use_b)


@pytest.mark.parametrize("name", EXTENSIONS)
def test_two_extensions_of_one_thing(lab, name):
    base, a, b = sides(*EXTENSIONS[name])
    w = lab(base)
    assert signals(w.detect(w.tx("a", a), w.tx("b", b))) & BAD == set()
    # the same against a trunk on which the other one landed, before and after a rebase
    landed = w.commit(a, w.base)
    assert signals(w.trunk(w.tx("c", b), w.base, landed)) & BAD == set()


def test_rebased_extension_is_not_unadapted(lab):
    text = "from dataclasses import dataclass\n\n\n@dataclass\nclass Room:\n    width: int\n"
    w = lab({"lib.py": text})
    landed = w.commit({"lib.py": text + "    lamp: str = 'on'\n"}, w.base)
    tx = w.tx("b", {"lib.py": text + "    lamp: str = 'on'\n    door: str = 'oak'\n\n\ndef enter():\n    return Room(1, door='x').door\n"},
              base=landed)
    assert w.trunk(tx, landed, landed, anchor=w.base) == []


def test_config_keys_and_columns(lab):
    base = {"env.py": "import os\n\nURL = os.environ['BASE_URL']\n", ".env.example": "BASE_URL=x\n",
            "db.py": 'SCHEMA = """\nCREATE TABLE pets (\n    id INTEGER PRIMARY KEY\n);\n"""\n'}
    w = lab(base)

    def side(key, column):
        return {".env.example": f"BASE_URL=x\n{key}=1\n",
                "db.py": base["db.py"].replace("KEY\n", f"KEY,\n    {column} TEXT\n"),
                f"{column}.py": f"import os\n\n\ndef f(conn):\n    os.environ['{key}']\n    return conn.execute('SELECT {column} FROM pets')\n"}

    assert signals(w.detect(w.tx("a", side("A_KEY", "colour")), w.tx("b", side("B_KEY", "name")))) & BAD == set()


def test_a_real_removal_is_still_found_when_both_edit(lab):
    base = "from dataclasses import dataclass\n\n\n@dataclass\nclass Room:\n    width: int\n    lamp: str = 'on'\n"
    w = lab({"lib.py": base})
    a = w.tx("a", {"lib.py": base.replace("    lamp: str = 'on'\n", "")})
    b = w.tx("b", {"lib.py": base + "    door: str = 'oak'\n\n\ndef f(r: Room):\n    return r.lamp + r.door\n"})
    found = w.detect(a, b)
    assert "removed_field_used" in signals(found)
    text = " ".join(c.explanation for c in found)
    assert "'lamp' was removed" in text and "'door' was removed" not in text


def test_required_parameter_of_one_side_and_option_of_the_other(lab):
    base = "def send(to):\n    return to\n"
    w = lab({"lib.py": base})
    a = w.tx("a", {"lib.py": base.replace("(to)", "(to, *, key)")})
    b = w.tx("b", {"lib.py": base.replace("(to)", "(to, retries=1)") + "\n\ndef f():\n    return send('x', retries=2)\n"})
    text = " ".join(c.explanation for c in w.detect(a, b))
    assert "does not pass required 'key'" in text and "unknown keyword" not in text


def test_assumption_about_ones_own_addition(lab):
    base = "from dataclasses import dataclass\n\n\n@dataclass\nclass Room:\n    width: int\n"
    w = lab({"lib.py": base})
    a = w.tx("a", {"lib.py": base + "    lamp: str = 'on'\n"})
    b = w.tx("b", {"lib.py": base + "    door: str = 'oak'\n"}, assumptions=[Assumption(
        symbol_id="lib.py::Room", kind=AssumptionKind.FIELDS, statement="has a door", expected="width, door", source=Source.DECLARED)])
    planned = w.tx("p", assumptions=b.assumptions)
    assert w.detect(a, b) == []
    assert "assumption_violated" not in signals(w.detect(a, planned))


# ------------------------------------------------------------------ the merge itself

names = st.lists(st.sampled_from("abcdef"), unique=True, max_size=5)


def node(fields, sig):
    return Node(id="m.py::S", kind=NodeKind.CLASS, name="S", fields=dict.fromkeys(fields, "int"), sig_hash=repr(fields),
                signature=Signature(params=[Param(name=n) for n in sig]))


@given(names, names, names)
def test_laws(base, head, onto):
    b, h, o = node(base, base), node(head, head), node(onto, onto)
    assert apply_delta(b, h, b) == h  # an untouched reader gets the writer's version
    assert apply_delta(b, b, o) == o  # no edit, no change
    m = apply_delta(b, h, o)
    want = (set(onto) - (set(base) - set(head))) | (set(head) - set(base))
    assert set(m.fields) == want == {p.name for p in m.signature.params}
    assert apply_delta(b, h, m).fields == m.fields  # applying it twice changes nothing
