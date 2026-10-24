import json
import threading

import pytest

from helix.core.models import Provenance, Transaction
from helix.core.store import Store
from helix.verify.sandbox import IsolationUnavailable, Sandbox
from helix.witness import Change, Prices, ProviderError, Reply, Usage, WitnessChecker, WitnessConfig, review
from helix.witness.report import WitnessCall

from .conftest import FREE, Scripted, a_test


def states(w):
    return {k: o.state for k, o in w.outcomes.items()}


# ---------------------------------------------------------------------------------- the result


def test_a_conflict_gives_a_witness_with_everything_needed_to_look_at_it(project, pair):
    c = project.checker([a_test(FREE, reason="free() compares cents with 50 dollars.")])
    r = c.check("main", pair)
    assert r.status == "done" and not r.dropped, r
    (w,) = r.witnesses
    assert w.pair == ("cents", "shipping") and w.failing == ["test_1"] and w.test == FREE
    assert w.reason == "free() compares cents with 50 dollars."
    assert states(w) == {"cents": "cannot_run", "shipping": "passes", "combined": "fails"}
    assert w.one_sided and w.provenance is Provenance.LLM
    assert w.outcomes["combined"].error.startswith("AssertionError") and w.outcomes["combined"].line == 5
    assert w.summary == ("a generated test fails on the combination of 'Keep prices in cents' and 'Free shipping'; it passes with "
                         "'Free shipping' alone and cannot run with 'Keep prices in cents' alone")
    assert project.store.get(type(r), r.id) == r


def test_a_harmless_pair_is_never_called_compatible(project, pair):
    r = project.checker([]).check("main", pair)
    assert r.status == "done" and not r.witnesses and r.asked_pairs == [("cents", "shipping")]
    assert "does not show that the changes are compatible" in r.summary


def test_no_text_speaks_of_proof(project, pair):
    r = project.checker([a_test(FREE)]).check("main", pair)
    assert "prove" not in (r.summary + r.witnesses[0].summary) and "proof" not in (r.summary + r.witnesses[0].summary)


def test_a_worktree_counts_with_its_untracked_files(project, pair):
    tree = project.top / "work"
    project.git.worktree_add(tree, "main")
    project.write({"shop/shipping.py": "from .price import price\n\n\ndef free(item):\n    return price(item) >= 50\n"}, tree)
    r = project.checker([a_test(FREE)]).check("main", [pair[0], Change("open", worktree=str(tree))])
    assert [w.pair for w in r.witnesses] == [("cents", "open")]
    assert project.git.run("status", "--porcelain", cwd=tree) == "?? shop/shipping.py\n"  # untouched


def test_one_prompt_serves_many_changes_and_each_test_runs_on_its_pair(project, pair):
    third = project.change("extra", {"shop/extra.py": "def extra():\n    return 1\n"})
    c = project.checker([a_test(FREE, 3, 1), a_test("from shop.extra import extra\ndef test_1():\n    assert extra() == 1\n", 1, 2)])
    r = c.check("main", [pair[0], third, pair[1]])
    assert [w.pair for w in r.witnesses] == [("cents", "shipping")] and len(c.provider.prompts) == 1
    assert [(d.pair, d.why) for d in r.dropped] == [(("cents", "extra"), "it passes on the combination")]
    assert len(r.asked_pairs) == 3


def test_changes_that_git_cannot_merge_are_named_and_the_rest_is_checked(project, pair):
    other = project.change("other", {"shop/price.py": "def price(item):\n    return 7\n"})
    r = project.checker([a_test(FREE, 1, 2), a_test(FREE, 1, 3)]).check("main", [*pair, other])
    assert [w.pair for w in r.witnesses] == [("cents", "shipping")]
    assert any("cents and other are not a pair to test" in n for n in r.notes)
    assert r.dropped[0].why == "it names no pair of changes that can be tested"


# ------------------------------------------------------------------------- off, and no isolation


def test_off_by_default_and_says_why(project, pair):
    provider = Scripted([a_test(FREE)])
    r = WitnessChecker(project.root, project.store, provider=provider).check("main", pair)
    assert r.status == "not_checked" and "sends source code to a model provider" in r.summary and not provider.prompts
    assert "OFF BY DEFAULT" in WitnessConfig.__doc__ and WitnessConfig().enabled is False
    with pytest.raises(ValueError):
        WitnessConfig(enabled="false")


def test_nothing_is_sent_if_nothing_could_be_run(project, pair, monkeypatch):
    def none(*a, **k):
        assert k.get("require_isolation") is True
        raise IsolationUnavailable("no sandbox on this machine")

    monkeypatch.setattr(Sandbox, "select", none)
    c = project.checker([a_test(FREE)])
    r = c.check("main", pair)
    assert r.status == "not_checked" and "no sandbox" in r.summary and not c.provider.prompts


# -------------------------------------------------------------------------------------- repair


def test_a_faulty_test_goes_back_once_without_output_of_the_sandbox(project, pair):
    faulty = "from shop.price import price\ndef test_1():\n    raise ValueError('content ' + open('shop/cart.py').read())\n"
    c = project.checker([a_test(faulty)], [a_test(FREE)])
    r = c.check("main", pair)
    assert len(r.witnesses) == 1 and len(r.calls) == 2
    first, second = c.provider.prompts
    assert (first.system, first.stable) == (second.system, second.stable) and second.text.startswith(first.text)  # can be cached
    added = second.text[len(first.text):]
    assert "it fails with the first change alone, line 3: ValueError" in added
    assert "def total" not in added and "content from" not in added
    assert [d.why.split(":")[0] for d in r.dropped] == ["sent back once"]


def test_the_name_of_an_error_can_carry_nothing_out(project, pair):
    sly = "def test_1():\n    raise type(open('shop/cart.py').read()[:20].replace(' ', '_'), (Exception,), {})('x')\n"
    c = project.checker([a_test(sly)], [])
    c.check("main", pair)
    assert "another error" in c.provider.prompts[1].text and "from_.price" not in c.provider.prompts[1].text


# --------------------------------------------------------------------------------------- money


PRICES = Prices(1.0, 10.0, 2.0, 0.1)


def test_tokens_and_cost_of_every_call(project, pair):
    c = project.checker([], usage=Usage(1000, 100, 2000, 5000), prices=PRICES, check_usd=1.0)
    r = c.check("main", pair)
    (call,) = r.calls
    assert call.settled and r.tokens == 8100
    assert r.usd == pytest.approx((1000 * 1 + 100 * 10 + 2000 * 2 + 5000 * 0.1) / 1e6) == pytest.approx(c.spent())


def test_a_request_whose_worst_case_does_not_fit_is_not_sent(project, pair):
    c = project.checker([], prices=PRICES)
    assert "are left for this check" in c.check("main", pair, budget_usd=0.01).summary
    c = project.checker([], prices=PRICES, check_usd=9.0, total_usd=0.05)
    assert "are left for this repository" in c.check("main", pair).summary
    assert not c.provider.prompts and c.spent() == 0


def test_the_default_size_fits_the_default_budget(project, pair):
    project.commit({f"shop/far{i}.py": "def pad():\n" + "    x = 'filler'\n" * 1200 for i in range(4)})
    c = project.checker([])
    assert c.check("main", pair).status == "done"
    p = c.provider.prompts[0]
    assert len(p.system + p.stable + p.text) > 80_000


def test_a_budget_cannot_raise_the_limit(project, pair):
    c = project.checker([], prices=PRICES, check_usd=0.01)
    assert c.check("main", pair, budget_usd=100).status == "not_checked" and not c.provider.prompts


def test_the_total_holds_across_restarts(project, pair, tmp_path):
    path = tmp_path / "state.db"
    settings = {"prices": PRICES, "check_usd": 1.0, "total_usd": 0.5, "usage": Usage(1000, 40_000)}  # 0.401 USD a call
    first = project.checker([], store=Store(path), **settings)
    assert first.check("main", pair).status == "done"
    third = project.change("extra", {"shop/extra.py": "x = 1\n"})
    second = project.checker([], store=Store(path), **settings)
    assert second.spent() == pytest.approx(0.401)
    r = second.check("main", [*pair, third])
    assert r.status == "not_checked" and "for this repository" in r.summary and not second.provider.prompts


def test_an_answer_that_may_have_been_charged_stays_charged(project, pair):
    c = project.checker(ProviderError("lost", billed=True, retry=True), ProviderError("down", billed=False), prices=PRICES, check_usd=1.0)
    r = c.check("main", pair)
    assert r.status == "not_checked" and "down" in r.summary
    assert [(x.settled, x.usd > 0) for x in r.calls] == [(False, True), (True, False)]
    assert c.spent() == r.usd > 0


def test_a_provider_that_does_not_count_is_charged_the_worst_case(project, pair):
    r = project.checker([], usage=Usage(), prices=PRICES, check_usd=1.0).check("main", pair)
    assert r.usd > 0.16 and not r.calls[0].settled


def test_a_model_without_prices_is_refused(project, pair):
    r = project.checker([], model="some-model").check("main", pair)
    assert r.status == "not_checked" and "no prices" in r.summary


@pytest.mark.parametrize("answer", [Reply("no json"), Reply('{"tests": [{"first": "1"}]}'), Reply("[]"), Reply("{}", problem="the model stopped early: refusal"),
                                    RuntimeError("secret-detail")])  # fmt: skip
def test_a_useless_answer_is_not_a_clean_bill(project, pair, answer):
    c = project.checker(answer, [])
    r = c.check("main", pair)
    assert r.status == "not_checked" and not r.asked_pairs and "secret-detail" not in r.summary
    assert c.check("main", pair).status == "done" and len(c.provider.prompts) == 2  # it was not remembered as examined


# ------------------------------------------------------------------------------ nothing is asked twice


def test_the_same_changes_are_asked_once_and_their_witness_runs_again(project, pair):
    c = project.checker([a_test(FREE)])
    c.check("main", pair)
    r = c.check("main", pair[::-1])
    assert len(c.provider.prompts) == 1 and not r.calls and r.usd == 0
    assert len(r.witnesses) == 1 and r.known_pairs == [("shipping", "cents")] and r.status == "done"


def test_only_new_pairs_are_asked(project, pair):
    c = project.checker([a_test(FREE)], [])
    c.check("main", pair)
    third = project.change("extra", {"shop/extra.py": "x = 1\n"})
    r = c.check("main", [*pair, third])
    assert r.asked_pairs == [("cents", "extra"), ("shipping", "extra")]
    assert "leave them out: 1 and 2." in c.provider.prompts[1].text and len(r.witnesses) == 1


def test_a_changed_change_is_asked_again(project, pair):
    c = project.checker([a_test(FREE)], [])
    c.check("main", pair)
    fixed = project.change("cents", {"shop/price.py": "def price(item):\n    return 501\n"})
    c.check("main", [fixed, pair[1]])
    assert len(c.provider.prompts) == 2


def test_two_checks_at_once_ask_once(project, pair):
    provider, out = Scripted([a_test(FREE)]), []
    path = project.top / "s.db"
    checkers = [project.checker(provider, store=Store(path)) for _ in range(2)]
    threads = [threading.Thread(target=lambda c=c: out.append(c.check("main", pair))) for c in checkers]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(provider.prompts) == 1 and [len(r.witnesses) for r in out] == [1, 1]


# ------------------------------------------------------------------------------ for the manager


def tx(change, base, **kw):
    return Transaction(id=change.id, agent_id="x", title=change.title, objective=change.task, base_commit=base, head_commit=change.commit, **kw)


def test_review_at_propose_and_before_landing(project, pair):
    """The integration that the manager needs: ask when the second change is proposed, reuse it when the first has landed."""
    base = project.git.head()
    cents, shipping = (tx(c, base) for c in pair)
    c = project.checker([a_test(FREE)])
    assert review(c, cents, "main") == []  # alone, nothing to ask
    (r,) = review(c, shipping, "main", [cents, shipping])
    assert [w.pair for w in r.witnesses] == [("cents", "shipping")]

    project.git.run("merge", "-q", "--squash", pair[0].commit)
    project.git.run("commit", "-qm", "helix: cents")
    (r,) = review(c, shipping, "main")
    assert [w.pair for w in r.witnesses] == [("main", "shipping")] and not r.calls
    assert len(c.provider.prompts) == 1


def test_review_asks_about_landed_work_it_has_not_seen(project, pair):
    base = project.git.head()
    project.git.run("merge", "-q", "--ff-only", pair[0].commit)
    c = project.checker([a_test(FREE)])
    (r,) = review(c, tx(pair[1], base), "main")
    assert [w.pair for w in r.witnesses] == [("main", "shipping")] and "- cents" in c.provider.prompts[0].text


def test_review_does_nothing_when_off_and_never_raises(project, pair):
    base = project.git.head()
    one, two = (tx(c, base) for c in pair)
    off = WitnessChecker(project.root, project.store)
    assert review(off, one, "main", [two]) == []
    (r,) = review(project.checker(RuntimeError("x")), one, "no-such-branch", [two])
    assert r.status == "not_checked"
    (r,) = review(project.checker(RuntimeError("x")), one, "main", [two])
    assert r.status == "not_checked"
    (r,) = review(project.checker([]), one, "main", [two.model_copy(update={"head_commit": "0" * 40})])
    assert r.status == "not_checked" and not r.calls


def test_calls_are_kept_for_the_record(project, pair):
    project.checker([]).check("main", pair)
    (call,) = project.store.all(WitnessCall)
    assert call.model == "claude-haiku-5-5" and call.input == 1000 and call.settled
    assert json.loads(call.model_dump_json())["output"] == 200
