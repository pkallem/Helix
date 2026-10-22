"""A hand-written tool loop for Claude that works inside a Helix transaction.

Owning the loop has one advantage over MCP: unread notifications can be put in front of the model on
every turn, without waiting for it to call a tool.

    pip install anthropic helix
    ant auth login                       # or set ANTHROPIC_API_KEY
    python agent_loop.py "Return None instead of raising in find_user" app/users.py::find_user
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable

from helix.sdk import HelixError, connect
from helix.sdk.views import QUOTE_NOTE, notice_text, outcome  # "approved, not tested" when no test confirmed the change

MODEL = "claude-opus-5-6"


def _tool(name: str, description: str, **props: str) -> dict[str, Any]:
    return {"name": name, "description": description, "input_schema": {
        "type": "object", "properties": {k: {"type": "string", "description": v} for k, v in props.items()},
        "required": list(props), "additionalProperties": False}}


TOOLS = [
    _tool("read_file", "Read a file in your worktree.", path="Relative path"),
    _tool("write_file", "Replace or create a file in your worktree.", path="Relative path", content="Whole file"),
    _tool("find_symbols", "Search the repository's symbols by name.", query="Name or part of it"),
    _tool("dependents", "List what depends on a symbol. Call before changing its interface or behaviour.",
          symbol_id="e.g. app/users.py::find_user"),
    _tool("finish", "Submit the change for conflict detection and verification.", summary="What you changed"),
]


def claude(messages: list[dict], system: str):
    import anthropic

    with anthropic.Anthropic().beta.messages.stream(
        model=MODEL, max_tokens=64_000, system=system, tools=TOOLS, messages=messages,
        thinking={"type": "adaptive"}, output_config={"effort": "medium"}, cache_control={"type": "ephemeral"},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
    ) as stream:
        return stream.get_final_message()


def run(rg, task: str, writes: list[str], model: Callable = claude, agent_id: str = "custom-loop",
        max_turns: int = 40) -> str:
    """Returns the transaction's final state in words."""
    tx = rg.register(agent_id, task, intended_writes=writes)
    root = Path(tx.worktree).resolve()
    context = rg.context(task, seeds=writes, tx_id=tx.id).rendered

    def inside(path: str) -> Path:
        p = (root / path).resolve()
        if not p.is_relative_to(root) or ".git" in p.relative_to(root).parts:
            raise ValueError(f"{path} is outside the worktree")
        return p

    def call(name: str, a: dict[str, str]) -> str:
        if name == "read_file":
            return inside(a["path"]).read_text()
        if name == "write_file":
            target = inside(a["path"])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(a["content"])
            rg.observe(tx.id)  # what was really edited, not only what was declared
            return "written"
        if name == "find_symbols":
            return json.dumps([n.id for n in rg.symbols(a["query"])])
        if name == "dependents":
            return json.dumps([[i.symbol_id, round(i.confidence, 2)] for i in rg.impact([a["symbol_id"]])])
        if name == "finish":
            t = rg.propose(tx.id)
            return f"{outcome(t)}: {t.decision_reason}"
        raise ValueError(f"unknown tool {name}")

    system = ("You are one of several agents changing this repository at the same time. Edit only through the "
              "tools. Notes marked HELIX report other agents' changes; act on them before finishing. "
              + QUOTE_NOTE)
    messages: list[dict] = [{"role": "user", "content": f"Task: {task}\n\n{context}"}]
    for _ in range(max_turns):
        reply = model(messages, system)
        messages.append({"role": "assistant", "content": reply.content})
        if reply.stop_reason != "tool_use":
            messages.append({"role": "user", "content": "Call finish to submit your change."})
            if reply.stop_reason != "end_turn":  # refusal, or output cut off
                break
            continue
        results: list[dict] = []
        for block in reply.content:
            if block.type != "tool_use":
                continue
            try:
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": call(block.name, block.input)})
            except (OSError, ValueError, KeyError, HelixError) as e:
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": str(e), "is_error": True})
        if rg.transaction(tx.id).transaction.state.value in ("approved", "deferred", "escalated"):
            break
        for n in rg.notifications(tx.id):
            results.append({"type": "text", "text": f"HELIX {notice_text(n)}"})
            rg.acknowledge(n.id)
        messages.append({"role": "user", "content": results})
    return outcome(rg.transaction(tx.id).transaction)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    with connect(".") as client:
        print(run(client, sys.argv[1], sys.argv[2:]))
