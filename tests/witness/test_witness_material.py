"""Programs that do not fit into a prompt. Whatever is left out is named."""

import hashlib
import json
import random

from helix.witness.material import share

from .conftest import FREE, a_test

GOLDEN = "0d38d6b081a6dd1cbe9a8054837537d7046797230364ede0d2b89a54a88465e5"
FILLER = "def pad():\n" + "    x = 'filler'\n" * 400


def test_a_small_program_is_shown_whole_except_for_its_tests(project, pair):
    project.commit({"shop/other.py": "OTHER = 1\n", "tests/test_price.py": "SECRETLY = 1\n"})
    c = project.checker([])
    r = c.check("main", pair)
    p = c.provider.prompts[0]
    assert "OTHER = 1" in p.stable and "def total" in p.text and "SECRETLY" not in c.provider.sent
    assert [(o.path, o.why) for o in r.omitted] == [("tests/test_price.py", "an existing test")]


def test_a_large_program_shows_changed_files_then_direct_users_and_names_the_rest(project, pair):
    project.commit({f"shop/far{i}.py": FILLER for i in range(6)} | {"shop/user.py": "from .price import price\n\n\ndef twice(i):\n    return 2 * price(i)\n"})
    c = project.checker([a_test(FREE)], prompt_chars=12_000)
    r = c.check("main", pair)
    p = c.provider.prompts[0]
    assert "def twice" in p.stable and "def total" in p.text and "filler" not in c.provider.sent
    left = {o.path: o.why for o in r.omitted}
    assert {f"shop/far{i}.py" for i in range(6)} <= left.keys() and set(left.values()) == {"neither changed nor a direct user of changed code"}
    assert "file(s) are not shown. " in p.text and "shop/far0.py" in p.text
    assert any("does not fit into 12000 characters" in n for n in r.notes) and "not shown to the model" in r.summary
    assert len(r.witnesses) == 1


def test_the_prompt_stays_within_its_limit(project, pair):
    project.commit({f"shop/user{i}.py": "from .price import price\n\n\n" + FILLER + "    price(1)\n" for i in range(5)})
    c = project.checker([], prompt_chars=20_000)
    r = c.check("main", pair)
    p = c.provider.prompts[0]
    assert len(p.system + p.stable + p.text) <= 20_000 and any(o.why == "no room left" for o in r.omitted)


def test_a_change_that_cannot_be_shown_is_not_counted_as_examined(project, pair):
    big = project.change("big", {"shop/big.py": FILLER * 3})
    c = project.checker([], prompt_chars=12_000)
    r = c.check("main", [*pair, big])
    assert r.asked_pairs == [("cents", "shipping")]
    assert any(n.startswith("nothing of big was shown") for n in r.notes)
    assert {o.path: o.why for o in r.omitted}["shop/big.py"] == "the patch of big to it does not fit"
    r = c.check("main", [pair[0], big])
    assert r.status == "not_checked" and len(c.provider.prompts) == 1


def test_a_long_changed_file_is_shown_by_its_patch(project, pair):
    base = project.commit({"shop/long.py": FILLER * 2 + "LAST = 1\n"})
    long = project.change("long", {"shop/long.py": FILLER * 2 + "LAST = 2\n"}, base=base)
    c = project.checker([], prompt_chars=15_000, file_chars=5_000)
    r = c.check("main", [pair[0], long])
    assert "+LAST = 2" in c.provider.sent
    assert {o.path: o.why for o in r.omitted}["shop/long.py"] == "longer than 5000 characters"


def test_binary_and_strange_files(project, pair):
    (project.root / "logo.bin").write_bytes(b"\0\1\2")
    (project.root / "we ird*[x].py").write_text("ODD = 1\n")
    project.commit({})
    odd = project.change("odd", {"we ird*[x].py": "ODD = 2\n"})
    c = project.checker([])
    r = c.check("main", [pair[0], odd])
    assert "+ODD = 2" in c.provider.sent and {o.path: o.why for o in r.omitted} == {"logo.bin": "not a text file"}


# ------------------------------------------------------------------ how the changes share the room


def files(n, size, end="py", start="f"):
    return [(f"{start}{k}.{end}", size) for k in range(n)]


def test_everything_is_placed_if_it_fits():
    changes = [files(3, 10), [("a.md", 5), ("z.py", 65)], [], files(1, 0)]
    assert share(changes, 100) == [{p for p, _ in x} for x in changes]


def test_a_large_change_leaves_room_for_a_small_one_wherever_it_stands():
    large, small = files(20, 10), files(2, 15, start="s")
    for changes in ([large, small], [small, large]):
        got = share(changes, 100)
        assert got[changes.index(small)] == {"s0.py", "s1.py"} and len(got[changes.index(large)]) == 7  # all of the other 70


def test_many_small_changes_and_a_huge_one():
    got = share([files(50, 10), *([files(1, 5)] * 12)], 100)
    assert all(x == {"f0.py"} for x in got[1:]) and len(got[0]) == 4


def test_huge_changes_share_equally():
    assert [len(x) for x in share([files(50, 10)] * 3, 300)] == [10, 10, 10]


def test_huge_patches_that_exceed_their_share_are_not_all_lost():
    # nobody's half of 80 is enough for 50; one of them is still shown, and then what fits beside it
    assert share([files(1, 50), [("g.py", 50), ("h.md", 45), ("i.md", 30)]], 80) == [{"f0.py"}, {"i.md"}]
    assert share([files(1, 200), files(1, 300)], 100) == [set(), set()]


def test_source_comes_before_other_files_but_a_change_without_source_is_seen():
    assert share([[("a.json", 60), ("b.py", 60)]], 100) == [{"b.py"}]
    assert share([[("a.json", 60), ("b.py", 60)], [("c.toml", 20)]], 100) == [{"b.py"}, {"c.toml"}]
    assert share([[("a.py", 90), ("b.py", 90)], [("c.toml", 60), ("d.toml", 60)]], 100)[1]


def test_nothing_is_placed_without_room():
    assert share([files(2, 10), files(1, 1)], -5) == [set(), set()]


def test_the_shares_never_exceed_the_room():
    rng = random.Random(1)
    for _ in range(500):
        changes = [[(f"{i}-{k}.{rng.choice(['py', 'md'])}", rng.randint(0, 60)) for k in range(rng.randint(0, 8))] for i in range(rng.randint(1, 6))]
        room = rng.randint(0, 300)
        got = share(changes, room)
        used = sum(size for x, files_ in zip(got, changes, strict=True) for p, size in files_ if p in x)
        assert used <= room
        for x, files_ in zip(got, changes, strict=True):
            assert all(size > room - used for p, size in files_ if p not in x)  # nothing that would still fit is left out
            assert sum(s for _, s in files_) > room // len(changes) or x == {p for p, _ in files_}  # small ones are whole


def big_first(project, pair, **more):
    big = project.change("big", {f"shop/big{i}.py": FILLER for i in range(4)} | more)
    small = project.change("small", {"settings.toml": "currency = 'cents'\n", "notes.md": "Prices are in cents now.\n"})
    c = project.checker([], prompt_chars=22_000)
    return c, c.check("main", [big, pair[0], small])


def test_the_prompt_shows_small_changes_after_a_huge_one_in_the_given_order(project, pair):
    c, r = big_first(project, pair)
    text = c.provider.prompts[0].text
    assert len(r.asked_pairs) == 3 and "+    return 500" in text and "+currency = 'cents'" in text and "+Prices are in cents now." in text
    assert text.index("b/shop/big0.py") < text.index("Title: Keep prices") < text.index("b/notes.md") < text.index("b/settings.toml")
    left = {o.path: o.why for o in r.omitted}
    assert left["shop/big3.py"] == "the patch of big to it does not fit" and "shop/big0.py" not in {p for p, why in left.items() if "patch" in why}
    p = c.provider.prompts[0]
    assert "shop/big3.py" in text.split("file(s) are not shown.")[1] and len(p.system + p.stable + p.text) <= 22_000


def test_a_withheld_file_takes_no_room_and_is_not_named(project, pair):
    key = "KEY = 'AKIA" + "ABCDEFGH23456789" + "'\n"
    c, r = big_first(project, pair, **{"shop/aaa.py": key + FILLER * 9})
    assert "AKIA" not in c.provider.sent and "shop/aaa.py" not in c.provider.sent
    assert sum(f"+++ b/shop/big{i}.py" in c.provider.prompts[0].text for i in range(4)) == 2  # as without it
    assert "shop/aaa.py" in {o.path for o in r.omitted}


def test_a_prompt_in_which_everything_fits_is_the_same_as_in_study_w3(project, pair):
    """The hash was taken with the version of W3. If it changes, the measured recall no longer describes the product."""
    project.commit({"README.md": "A shop.\n", "tests/test_price.py": "x = 1\n"})
    mixed = project.change("mixed", {"zeta.md": "Zeta.\n", "shop/alpha.py": "A = 1\n", "conf.toml": "a = 1\n"}, task="Add three files.")
    c = project.checker([])
    c.check("main", [mixed, *pair])
    p = c.provider.prompts[0]
    assert hashlib.sha256("\0".join((p.system, p.stable, p.text, json.dumps(p.schema, sort_keys=True))).encode()).hexdigest() == GOLDEN
