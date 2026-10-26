import sys

import tabulate


def _run(tmp_path, monkeypatch, text, *options):
    source, target = tmp_path / "in.txt", tmp_path / "out.txt"
    source.write_text(text)
    argv = ["tabulate", "-f", "plain", "-o", str(target), *options, str(source)]
    monkeypatch.setattr(sys, "argv", argv)
    tabulate._main()
    return target.read_text().splitlines()


def test_separator_with_special_meaning(tmp_path, monkeypatch):
    for sep in ["|", ".", "||"]:
        lines = _run(tmp_path, monkeypatch, f"a b{sep}c\n", "-s", sep)
        assert lines == ["a b  c"]


def test_default_is_whitespace(tmp_path, monkeypatch):
    assert _run(tmp_path, monkeypatch, "a   b\tc\n") == ["a  b  c"]


def test_simple_separator(tmp_path, monkeypatch):
    assert _run(tmp_path, monkeypatch, "a,b\n", "--sep", ",") == ["a  b"]
