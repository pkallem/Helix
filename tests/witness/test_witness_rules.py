"""What counts as a witness, on small programs that show one situation each."""

import pytest

from helix.witness import AnthropicProvider, Prompt, ProviderError
from helix.witness.material import SCHEMA

from .conftest import a_test


@pytest.fixture
def run(project):
    def go(a, b, code, **kw):
        project.commit({"m.py": "def f():\n    return 1\n\n\ndef g():\n    return 1\n", "n.py": "from m import f\n\n\ndef h():\n    return f() + 1\n"})
        changes = [project.change("a", a), project.change("b", b)]
        return project.checker([a_test(code)], repair=False, **kw).check("main", changes)

    return go


A = {"m.py": "def f():\n    return 2\n\n\ndef g():\n    return 1\n"}  # f changes


def test_passes_on_both_sides_and_fails_together(run):
    r = run(A, {"n.py": "from m import f\n\n\ndef h():\n    return f() * f()\n"}, "from n import h\ndef test_1():\n    assert h() in (1, 3)\n")
    (w,) = r.witnesses
    assert {k: o.state for k, o in w.outcomes.items()} == {"a": "passes", "b": "passes", "combined": "fails"} and not w.one_sided
    assert w.summary.endswith("it passes with each of them alone")


def test_a_failed_assertion_on_one_side_disqualifies(run):
    r = run(A, {"k.py": "x = 1\n"}, "from m import f\ndef test_1():\n    assert f() == 1\n")
    assert not r.witnesses and "it fails with the first change alone, line 3: AssertionError" in r.dropped[0].why


def test_a_missing_name_inside_the_program_is_a_failure_and_not_an_excuse(run):
    broken = {"n.py": "from m import nothing\n\n\ndef h():\n    return 1\n"}
    r = run(broken, {"k.py": "x = 1\n"}, "from n import h\ndef test_1():\n    assert h() == 2\n")
    assert not r.witnesses and "it fails with the first change alone, line 1: ImportError" in r.dropped[0].why


def test_a_test_that_can_run_on_neither_side_does_not_count(run):
    r = run({"p.py": "x = 1\n"}, {"q.py": "y = 2\n"}, "def test_1():\n    from p import x\n    from q import y\n    assert x == y\n")
    assert not r.witnesses and "it can run with neither change alone" in r.dropped[0].why


def test_a_function_removed_on_purpose_is_not_blamed_on_the_combination(run):
    """The test needs something new from b and calls g, which a removed."""
    code = "def test_1():\n    from k import x\n    import m\n    assert m.g() == x\n"
    r = run({"m.py": "def f():\n    return 1\n"}, {"k.py": "x = 1\n"}, code)
    assert not r.witnesses and "on the combination the test itself breaks, line 4: AttributeError" in r.dropped[0].why


def test_a_new_parameter_counts_as_missing_on_the_other_side(run):
    b = {"n.py": "from m import f\n\n\ndef h(extra=0):\n    return f() + extra\n"}
    r = run(A, b, "from n import h\ndef test_1():\n    assert h(extra=1) == 2\n")
    assert r.witnesses[0].outcomes["a"].state == "cannot_run"


def test_a_file_that_only_the_other_change_adds_counts_as_missing(run):
    a = {"m.py": "def f():\n    return open('data/x.txt').read()\n"}  # the program reads it, not the test
    r = run(a, {"data/x.txt": "5"}, "from m import f\ndef test_1():\n    assert f() in (1, '4')\n")
    assert {k: o.state for k, o in r.witnesses[0].outcomes.items()} == {"a": "cannot_run", "b": "passes", "combined": "fails"}


def test_a_file_that_nobody_has_does_not(run):
    a = {"m.py": "def f():\n    return open('data/x.txt').read()\n"}
    r = run(a, {"k.py": "x = 1\n"}, "from m import f\ndef test_1():\n    assert f() == 1\n")
    assert not r.witnesses and "it fails with the first change alone, line 3: FileNotFoundError" in r.dropped[0].why


def test_an_error_in_the_program_is_as_good_as_an_assertion(run):
    b = {"n.py": "from m import f\n\n\ndef h():\n    return [10, 20][f()]\n\n\ndef new():\n    return h()\n"}
    r = run(A, b, "from n import new\ndef test_1():\n    assert new() == 20\n")
    assert r.witnesses[0].outcomes["combined"].error.startswith("IndexError")


def test_results_that_change_between_runs_do_not_count(run):
    code = "import os\ndef test_1():\n    if os.getpid() % 2 or int.from_bytes(os.urandom(8), 'big') % 10**9:\n        raise [ValueError, KeyError, OSError, EOFError, IndexError, MemoryError, OverflowError, LookupError][os.urandom(1)[0] % 8]\n"
    found = [run(A, {"k.py": f"x = {n}\n"}, code) for n in range(1)]
    assert not any(r.witnesses for r in found)


def test_only_the_functions_that_count_are_named(run):
    b = {"n.py": "from m import f\n\n\ndef h():\n    return f() * f()\n"}
    r = run(A, b, "from n import h\ndef test_1():\n    assert h() < 9\ndef test_2():\n    assert h() in (1, 3)\ndef test_3():\n    assert h() == 0\n")
    assert r.witnesses[0].failing == ["test_2"]


@pytest.mark.parametrize("code", ["def test_1(:\n", "x = 1\n", "\x00"])
def test_what_is_not_a_test_is_not_run(run, code):
    assert "not a Python file" in run(A, {"k.py": "x = 1\n"}, code).dropped[0].why


def test_source_directory_and_settings_of_the_repository(project):
    project.commit({"src/lib.py": "V = 1\n", "back/other.py": "W = 1\n", ".helix.yml": "verify:\n  python_path: [back]\n"})
    pair = [project.change("a", {"src/lib.py": "V = 2\n"}), project.change("b", {"back/other.py": "W = 2\n"})]
    r = project.checker([a_test("from lib import V\nfrom other import W\ndef test_1():\n    assert V + W < 4\n")]).check("main", pair)
    assert len(r.witnesses) == 1 and not r.witnesses[0].one_sided


# ---------------------------------------------------------------------------------- the provider


class Client:
    def __init__(self, result):
        self.result, self.seen, self.messages = result, [], self

    def create(self, **params):
        self.seen.append(params)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def reply(stop="end_turn"):
    types = pytest.importorskip("anthropic").types
    return types.Message(id="m", type="message", role="assistant", model="x", stop_reason=stop, stop_sequence=None, content=[
        types.ThinkingBlock(type="thinking", thinking="", signature="s"), types.TextBlock(type="text", text='{"tests": []}')],
        usage=types.Usage(input_tokens=10, output_tokens=5, cache_creation_input_tokens=7, cache_read_input_tokens=None))  # fmt: skip


PROMPT = Prompt("rules", "stable", "new", SCHEMA, 100)


def test_request_to_claude_marks_the_stable_part_and_reads_the_usage():
    client = Client(reply())
    r = AnthropicProvider("claude-haiku-5-5", "low", client=client).complete(PROMPT)
    assert r.text == '{"tests": []}' and not r.problem
    assert (r.usage.input, r.usage.output, r.usage.cache_write, r.usage.cache_read) == (10, 5, 7, 0)
    (p,) = client.seen
    marked = [b["text"] for b in [*p["system"], *p["messages"][0]["content"]] if "cache_control" in b]
    assert marked == ["rules", "stable"] and p["output_config"]["format"]["schema"] is SCHEMA
    AnthropicProvider("x", client=client).complete(Prompt("rules", "", "new", SCHEMA, 100))
    assert len(client.seen[1]["messages"][0]["content"]) == 1  # an empty block would be refused


def test_an_answer_that_was_cut_off_is_a_problem():
    assert "max_tokens" in AnthropicProvider("x", client=Client(reply("max_tokens"))).complete(PROMPT).problem


@pytest.mark.parametrize("status, billed, retry", [(429, False, True), (529, False, True), (400, False, False), (None, True, True)])
def test_errors_say_whether_they_may_have_been_charged(status, billed, retry):
    anthropic = pytest.importorskip("anthropic")
    http = pytest.importorskip("httpx2") if int(anthropic.__version__.split(".")[0]) else pytest.importorskip("httpx")
    request = http.Request("POST", "https://example.com")
    e = anthropic.APIStatusError("private text", response=http.Response(status, request=request), body=None) if status else anthropic.APIConnectionError(request=request)
    with pytest.raises(ProviderError) as got:
        AnthropicProvider("x", client=Client(e)).complete(PROMPT)
    assert (got.value.billed, got.value.retry) == (billed, retry) and "private" not in str(got.value)
