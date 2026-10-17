"""Claude Code hook handler: reads the hook's JSON on stdin and answers on stdout.

PostToolUse records what the edit touched and passes new conflict notifications to the agent.
Stop reports critical ones still open, and keeps the agent working only with ``--block-stop``.
"""

from __future__ import annotations

import hashlib
from typing import Any

from ..core.models import Notification
from ..sdk.local import LocalClient
from ..sdk.views import QUOTE_NOTE, notice_text


def _text(notes: list[Notification]) -> str:
    return f"Helix notifications for this transaction. {QUOTE_NOTE}\n" + "\n".join(map(notice_text, notes))


def _version(n: Notification) -> str:
    """An unread notice can be rewritten in place; the new text is news."""
    return n.id + hashlib.sha256(f"{n.severity}{n.message}{n.action}".encode()).hexdigest()[:12]


def handle(rg: LocalClient, event: dict[str, Any], block_stop: bool = False) -> dict[str, Any] | None:
    tx = rg.transaction_for(event.get("cwd") or ".")
    if tx is None:
        return None
    rg.observe(tx.id)
    notes = [n for n in rg.notifications(tx.id) if n.severity in ("warning", "critical")]

    if event.get("hook_event_name") == "Stop":
        critical = [n for n in notes if n.severity == "critical"]
        if not critical:
            return None
        text = _text(critical) + f"\nAcknowledge with: helix notifications --tx {tx.id} --ack ID"
        # stop_hook_active means we already sent it back once; asking again could loop.
        if block_stop and not event.get("stop_hook_active"):
            return {"decision": "block", "reason": text}
        return {"systemMessage": text}

    # Each notification reaches a session once here. Stop and the MCP tools repeat unread critical ones.
    session, store = str(event.get("session_id", "")), rg.ws.store
    fresh = [n for n in notes if store.cache_get("agent-hook", f"{session}:{_version(n)}") is None]
    if not fresh:
        return None
    for n in fresh:
        store.cache_put("agent-hook", f"{session}:{_version(n)}", b"1")
    return {"hookSpecificOutput": {"hookEventName": event.get("hook_event_name", "PostToolUse"),
                                   "additionalContext": _text(fresh)}}
