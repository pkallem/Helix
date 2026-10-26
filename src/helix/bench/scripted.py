"""An agent without a model: it applies a case's reference patch, and the reference reconciliation when asked to rework.

It drives the same harness as a live agent, for tests and for the offline demonstration. Its runs say
whether the machinery works. They say nothing about how well agents do, and are never put into a results table.
"""

from __future__ import annotations

from collections.abc import Callable

from .agent import Agent
from .cases import Case, git


def scripted(case: Case, say: Callable[[str], None] = lambda text: None, tests: bool = True) -> Callable[..., Agent]:
    """``tests``: the agent also submits the reference tests, as a careful agent would submit its own."""
    class ScriptedAgent(Agent):
        def work(self) -> None:
            side = self.name.rsplit(":", 1)[-1]
            first = not self.log
            self.log.append({"tool": "scripted", "first": first})
            if first:
                patch = case.patch(side)
                files = [line[6:] for line in patch.decode().splitlines() if line.startswith("+++ b/")]
                if "declare_plan" in self.extra_tools:
                    self.extra_tools["declare_plan"][1]({"writes": files, "reads": []})
                for f in files:
                    if self.before_edit(f):  # refused once, because the trunk was merged in first
                        break
                git(self.tree, "apply", "--3way", "-", input=patch)
                if tests:
                    test = self.tree / case.test_path(side)
                    test.parent.mkdir(exist_ok=True)
                    test.write_text(case.test_source(side))
                say(f"agent {side} finished: {case.title_a if side == 'a' else case.title_b}")
            else:
                git(self.tree, "apply", "-", input=case.patch("reconcile"))
                say(f"agent {side} revised its work")
            news = self.news()
            if news:
                self.log.append({"news": news})
                say(f"agent {side} was told: {news}")

    return ScriptedAgent
