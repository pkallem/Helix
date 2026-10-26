import sys

import tabulate


def _run(tmp_path, monkeypatch, text, *options):
    source, target = tmp_path / "in.txt", tmp_path / "out.txt"
    source.write_text(text)
    argv = ["tabulate", "-f", "plain", "-o", str(target), *options, str(source)]
    monkeypatch.setattr(sys, "argv", argv)
    tabulate._main()
    return target.read_text().splitlines()


def test_tabs_keep_spaces_in_cells(tmp_path, monkeypatch):
    text = "New York\t8\nLos Angeles \t 4\n"
    for option in ["-t", "--tabs"]:
        lines = _run(tmp_path, monkeypatch, text, option)
        assert lines == ["New York     8", "Los Angeles  4"]


def test_tabs_with_header(tmp_path, monkeypatch):
    lines = _run(tmp_path, monkeypatch, "a b\tc\n1 2\t3\n", "-1", "-t")
    assert lines == ["a b      c", "1 2      3"]
