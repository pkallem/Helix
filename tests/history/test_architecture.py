import pytest

from helix.core.models import Edge, EdgeKind, Node, NodeKind, Snapshot
from helix.history.architecture import ArchitectureRules, structure_metrics

RULES = """
architecture:
  layers:
    - {name: api, paths: ["app/api/**"], may_depend_on: [core]}
    - {name: core, paths: [app/core], may_depend_on: []}
"""


def snap(*edges):
    paths = {"app/api/r.py", "app/core/m.py", "app/core/n.py", "lib/x.py"}
    nodes = {p: Node(id=p, kind=NodeKind.FILE, name=p, path=p) for p in paths}
    return Snapshot(ref="x", nodes=nodes, edges=[Edge(src=a, dst=b, kind=k) for a, b, k in edges])


def test_violations_respect_layers_and_direction(tmp_path):
    (tmp_path / ".helix.yml").write_text(RULES)
    rules = ArchitectureRules.load(tmp_path)
    found = rules.check(snap(
        ("app/api/r.py", "app/core/m.py", EdgeKind.IMPORTS),  # allowed
        ("app/core/m.py", "app/core/n.py", EdgeKind.IMPORTS),  # same layer
        ("app/core/m.py", "lib/x.py", EdgeKind.IMPORTS),  # unlayered target
        ("app/core/m.py", "app/api/r.py", EdgeKind.CO_CHANGES),  # not a dependency
        ("app/core/n.py", "app/api/r.py", EdgeKind.IMPORTS),
        ("app/core/n.py", "app/api/r.py", EdgeKind.CALLS),
    ))
    assert [v.key for v in found] == ["app/core/n.py -> app/api/r.py"]
    assert len(found[0].edges) == 2 and "core" in found[0].message


def test_no_rules_and_bad_rules(tmp_path):
    assert not ArchitectureRules.load(tmp_path)
    f = tmp_path / ".helix.yml"
    for bad in ("architecture: [", "architecture: {layers: [{name: a}]}", "architecture: hello",
                "architecture: {layers: [{name: a, paths: [x], may_depend_on: [typo]}]}"):
        f.write_text(bad)
        with pytest.raises(ValueError):
            ArchitectureRules.load(tmp_path)


def test_metrics_count_each_file_pair_once():
    m = structure_metrics(snap(("app/api/r.py", "app/core/m.py", EdgeKind.IMPORTS),
                               ("app/api/r.py", "app/core/m.py", EdgeKind.CALLS),
                               ("app/core/m.py", "app/core/n.py", EdgeKind.IMPORTS)))
    assert m["file_dependencies"] == 2 and m["cross_module_ratio"] == 0.5
    assert structure_metrics(Snapshot(ref="e"))["coupling"] == 0
