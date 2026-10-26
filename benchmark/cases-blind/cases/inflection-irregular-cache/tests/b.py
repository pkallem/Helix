import re

import inflection


def test_results_are_remembered(monkeypatch):
    assert inflection.pluralize("gizmo") == "gizmos"
    assert inflection.singularize("gizmos") == "gizmo"

    def search(*args):
        raise AssertionError("went through the rules again")

    monkeypatch.setattr(re, "search", search)
    assert inflection.pluralize("gizmo") == "gizmos"
    assert inflection.singularize("gizmos") == "gizmo"
