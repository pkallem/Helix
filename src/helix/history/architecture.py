"""Architecture rules declared in ``.helix.yml`` and simple structural metrics.

    architecture:
      layers:                       # first matching layer wins; unmatched files are unconstrained
        - name: api
          paths: ["app/api/**"]
          may_depend_on: [services] # a layer may always depend on itself
        - name: services
          paths: ["app/services/**"]
          may_depend_on: []
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from ..core.models import EdgeKind, NodeKind, Snapshot

CONFIG_FILE = ".helix.yml"

# Code-level dependencies only. An HTTP request or a test is not a layering dependency.
DEPENDENCY_KINDS = frozenset({
    EdgeKind.IMPORTS, EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.REFERENCES,
    EdgeKind.USES_TYPE, EdgeKind.USES_MODEL, EdgeKind.DEPENDS_ON,
})


class Layer(BaseModel):
    name: str
    paths: list[str]
    may_depend_on: list[str] = Field(default_factory=list)


class Violation(BaseModel):
    """One file depending on another across a boundary that the rules do not allow."""

    src_path: str
    dst_path: str
    src_layer: str
    dst_layer: str
    edges: list[str] = Field(default_factory=list)  # "src -kind-> dst (evidence)", at most 10
    confidence: float = 1.0  # the strongest edge; below 1 the dependency itself is an inference
    message: str = ""

    @property
    def key(self) -> str:
        return f"{self.src_path} -> {self.dst_path}"


def _glob(pattern: str) -> re.Pattern[str]:
    """Path glob where ``**`` crosses directories and ``*`` does not. A bare directory means its contents."""
    pattern = pattern.strip().removeprefix("./")
    if pattern.endswith("/"):
        pattern += "**"
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(f"(?:{out})(?:/.*)?" if not re.search(r"[*?]", pattern) else out)


def file_dependencies(snap: Snapshot) -> dict[tuple[str, str], list]:
    """Cross-file dependency edges grouped by (importing file, imported file)."""
    out: dict[tuple[str, str], list] = {}
    for e in snap.edges:
        if e.kind not in DEPENDENCY_KINDS:
            continue
        a, b = snap.nodes.get(e.src), snap.nodes.get(e.dst)
        if a and b and a.path and b.path and a.path != b.path:
            out.setdefault((a.path, b.path), []).append(e)
    return out


def structure_metrics(snap: Snapshot) -> dict:
    """coupling = distinct cross-file dependencies per source file (mean fan-out).
    cross_module_ratio = share of those that also cross a directory."""
    deps = file_dependencies(snap)
    files = {n.path for n in snap.nodes.values() if n.kind in (NodeKind.FUNCTION, NodeKind.METHOD, NodeKind.CLASS,
                                                               NodeKind.VARIABLE, NodeKind.TYPE, NodeKind.TEST,
                                                               NodeKind.DB_MODEL) and n.path}
    files |= {p for pair in deps for p in pair}
    crossing = sum(a.rpartition("/")[0] != b.rpartition("/")[0] for a, b in deps)
    funcs = [n.complexity for n in snap.nodes.values()
             if n.kind in (NodeKind.FUNCTION, NodeKind.METHOD) and n.complexity]
    return {
        "source_files": len(files),
        "file_dependencies": len(deps),
        "coupling": round(len(deps) / len(files), 4) if files else 0.0,
        "cross_module_ratio": round(crossing / len(deps), 4) if deps else 0.0,
        "complexity": sum(funcs),
        "mean_complexity": round(sum(funcs) / len(funcs), 3) if funcs else 0.0,
    }


class ArchitectureRules:
    def __init__(self, layers: list[Layer] | None = None):
        self.layers = layers or []
        names = [x.name for x in self.layers]
        if len(set(names)) != len(names):
            raise ValueError(f"{CONFIG_FILE}: duplicate layer names")
        for layer in self.layers:
            unknown = set(layer.may_depend_on) - set(names)
            if unknown:
                raise ValueError(f"{CONFIG_FILE}: layer {layer.name!r} allows unknown layers {sorted(unknown)}")
        self._match = [(x, [_glob(p) for p in x.paths]) for x in self.layers]

    def __bool__(self) -> bool:
        return bool(self.layers)

    @classmethod
    def load(cls, root: str | Path) -> ArchitectureRules:
        """No file or no ``architecture`` section means no rules. A malformed one raises ValueError:
        silently ignoring it would look like a clean architecture."""
        f = Path(root) / CONFIG_FILE
        if not f.is_file():
            return cls()
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            section = data.get("architecture") or {}
            raw = section.get("layers") or []
            if isinstance(raw, dict):  # {name: {paths, may_depend_on}} is accepted too
                raw = [{"name": k, **v} for k, v in raw.items()]
            return cls([Layer.model_validate(x) for x in raw])
        except (yaml.YAMLError, AttributeError, TypeError, UnicodeDecodeError) as e:
            raise ValueError(f"{CONFIG_FILE}: {e}") from e

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256("\n".join(x.model_dump_json() for x in self.layers).encode()).hexdigest()[:16]

    def layer_of(self, path: str) -> Layer | None:
        return next((x for x, pats in self._match if any(p.fullmatch(path) for p in pats)), None)

    def describe(self, layer: Layer) -> str:
        return f"layer '{layer.name}' may depend only on: {', '.join(layer.may_depend_on) or 'nothing outside itself'}"

    def check(self, snap: Snapshot) -> list[Violation]:
        if not self.layers:
            return []
        out = []
        for (a, b), edges in sorted(file_dependencies(snap).items()):
            la, lb = self.layer_of(a), self.layer_of(b)
            if la is None or lb is None or la is lb or lb.name in la.may_depend_on:
                continue
            out.append(Violation(
                src_path=a, dst_path=b, src_layer=la.name, dst_layer=lb.name,
                confidence=max(e.confidence for e in edges),
                edges=[f"{e.src} -{e.kind.value}-> {e.dst}" + (f" ({e.evidence})" if e.evidence else "")
                       for e in edges[:10]],
                message=f"{a} ({la.name}) depends on {b} ({lb.name}); {self.describe(la)}",
            ))
        return out
