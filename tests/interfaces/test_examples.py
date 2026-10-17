"""The examples run here with a scripted model: no API call is made."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
import yaml

EXAMPLES = Path(__file__).parents[2] / "examples"


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_custom_loop(local, tmp_path):
    loop = load(EXAMPLES / "custom-loop" / "agent_loop.py")
    seen = []

    def use(name, **inp):
        return NS(stop_reason="tool_use", content=[NS(type="tool_use", id=f"t{len(seen)}", name=name, input=inp)])

    def model(messages, system):
        seen.append(messages[-1]["content"])
        step = len(seen)
        if step == 1:  # another agent collides while the model is thinking
            local.register("rival", "same symbol", intended_writes=["a.py::price"], create_worktree=False)
            return use("read_file", path="a.py")
        return {2: lambda: use("write_file", path="../../../../escape.py", content="x"),
                3: lambda: use("write_file", path="a.py", content="def price(): return 1\n"),
                4: lambda: NS(stop_reason="end_turn", content=[NS(type="text", text="done")]),
                5: lambda: use("finish", summary="s")}.get(step, lambda: NS(stop_reason="refusal", content=[]))()

    state = loop.run(local, "change price", ["a.py::price"], model=model)
    assert state == "needs_revision"
    assert "context for change price" in seen[0]
    assert seen[1][0]["content"].startswith("def price") and "rival also writes" in seen[1][1]["text"]
    assert seen[2][0]["is_error"] and "outside the worktree" in seen[2][0]["content"]
    assert len(seen[3]) == 1  # the notification is delivered once
    assert not (local.ws.git.root / "escape.py").exists()
    assert (local.ws.git.root / "a.py").read_text() == "def price(): ...\n"  # only the worktree changed


def test_langgraph_node(local):
    pytest.importorskip("langgraph")
    graph = load(EXAMPLES / "langgraph" / "coordinated_node.py").coordinated
    feedback = []

    def work(state):
        feedback.append(state["feedback"])
        assert Path(state["worktree"]).is_dir() and state["context"]
        if not state["attempts"]:
            local.register("rival", "x", intended_writes=["a.py::price"], create_worktree=False)

    out = graph(local, work, "lg", max_attempts=2).invoke({"task": "t", "writes": ["a.py::price"]})
    assert out["outcome"] == "needs_revision" and len(feedback) == 2 and "rival also writes" in feedback[1]
    out = graph(local, lambda s: None, "lg", integrate=True).invoke({"task": "t", "writes": ["b.py::tax"]})
    assert out["outcome"] == "committed"


def test_config_examples_parse():
    import tomllib

    for f in EXAMPLES.rglob("*.json"):
        json.loads(f.read_text())
    assert tomllib.loads((EXAMPLES / "codex/config.toml").read_text())["mcp_servers"]["helix"]["command"]
    for f in [*(EXAMPLES / "github").glob("*.yml"), *(EXAMPLES.parent / ".github/workflows").glob("*.yml")]:
        assert yaml.safe_load(f.read_text())["jobs"]
