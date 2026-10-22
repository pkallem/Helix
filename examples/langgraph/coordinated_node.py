"""LangGraph nodes that run a coding step as a Helix transaction.

    register -> work -> settle -+-> done
                 ^              |
                 +-- revise ----+

``work`` is yours: it receives the state, edits files in ``state["worktree"]`` and returns nothing.
Needs langgraph and helix.
"""

from __future__ import annotations

from typing import Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from helix.sdk import HttpClient, LocalClient


class State(TypedDict, total=False):
    task: str
    writes: list[str]  # symbol ids you expect to change
    tx_id: str
    worktree: str
    context: str
    feedback: str  # why the last attempt was sent back
    attempts: int
    outcome: str
    evidence: str  # only "tested" means that a passing test ran the change; else "suite_only" or "untested"


def coordinated(rg: LocalClient | HttpClient, work: Callable[[State], None], agent_id: str,
                max_attempts: int = 3, integrate: bool = False):
    def register(state: State) -> State:
        tx = rg.register(agent_id, state["task"], intended_writes=state.get("writes"))
        ctx = rg.context(state["task"], seeds=state.get("writes"), tx_id=tx.id)
        return {"tx_id": tx.id, "worktree": tx.worktree or "", "context": ctx.rendered, "attempts": 0, "feedback": ""}

    def run(state: State) -> State:
        work(state)
        rg.observe(state["tx_id"])
        return {"attempts": state["attempts"] + 1}

    def settle(state: State) -> State:
        tx = rg.propose(state["tx_id"])
        if tx.state.value == "approved":
            if integrate:
                tx = rg.commit(tx.id)
        if tx.state.value in ("approved", "committed"):
            return {"outcome": tx.state.value, "evidence": tx.evidence or "untested", "feedback": ""}
        # Sent back, possibly by the commit itself because the trunk had moved.
        notes = rg.notifications(tx.id)
        for n in notes:
            rg.acknowledge(n.id)  # they are delivered below
        return {"outcome": tx.state.value,
                "feedback": "\n".join([tx.decision_reason, *(f"{n.message} {n.action}" for n in notes)])}

    def route(state: State) -> str:
        retry = state["outcome"] == "needs_revision" and state["attempts"] < max_attempts
        return "work" if retry else END

    g = StateGraph(State)
    g.add_node("register", register)
    g.add_node("work", run)
    g.add_node("settle", settle)
    g.add_edge(START, "register")
    g.add_edge("register", "work")
    g.add_edge("work", "settle")
    g.add_conditional_edges("settle", route, ["work", END])
    return g.compile()
