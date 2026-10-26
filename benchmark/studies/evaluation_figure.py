"""Figure of the scored evaluation, with the merge queue in the first row. Reads summary.json; run after evaluation.py.

    PYTHONPATH=src .venv/bin/python benchmark/studies/evaluation_figure.py
"""

from __future__ import annotations

import json

import matplotlib

from helix.bench import report as rep

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROWS = {"merge_queue": "Merge queue (C8), authors' tests", "merge_queue_existing": "Merge queue, existing tests only", "file_level": "File overlap (C4)",
        "scheduler_c5": "Separated by scheduling (C5)", "graph_only": "Graph only", "contracts_only": "Contracts only", "full_early": "Full, before any code",
        "full": "Full", "full_confirmed": "Full, risk 0.2 or more and confirmed"}


def main() -> None:
    got = json.loads((rep.RESULTS / "summary.json").read_text())["evaluation"]
    plt.rcParams.update({"font.size": 8, "axes.edgecolor": rep.MUTED, "axes.labelcolor": rep.INK, "xtick.color": rep.MUTED, "ytick.color": rep.INK, "text.color": rep.INK,
                         "axes.spines.top": False, "axes.spines.right": False, "pdf.fonttype": 42, "svg.fonttype": "none"})
    fig, axes = plt.subplots(1, 2, figsize=(7, 0.34 * len(ROWS) + 0.9), sharey=True)
    for ax, split in zip(axes, ("blind", "heldout"), strict=True):
        for i, k in enumerate(ROWS):
            for name, color, up in (("recall", rep.ORANGE, 0.14), ("false_alarm", rep.BLUE, -0.14)):
                m, y = got[split]["methods"][k][name], len(ROWS) - 1 - i + up
                ax.plot(m["ci"], [y, y], color=color, lw=1.5, solid_capstyle="round", zorder=2)
                ax.plot(m["value"], y, "o", ms=5.5, color=color, mec="white", mew=1, zorder=3, clip_on=False,
                        label={"recall": "conflicts reported", "false_alarm": "compatible controls reported"}[name] if i == 0 else None)
        full = got[split]["methods"]["full"]
        ax.set_yticks(range(len(ROWS)), list(ROWS.values())[::-1])
        ax.set(xlim=(-0.03, 1.03), ylim=(-0.6, len(ROWS) - 0.4), xlabel=f"share of {'blind' if split == 'blind' else 'held-out'} cases ({full['recall']['n']} conflicts, {full['false_alarm']['n']} controls)")
        ax.tick_params(axis="y", length=0)
        ax.grid(axis="x", color=rep.GRID, lw=0.6)
        ax.set_axisbelow(True)
    axes[0].legend(frameon=False, loc="lower left", bbox_to_anchor=(0, 1.0), ncols=2, handletextpad=0.2)
    fig.tight_layout()
    rep.FIGURES.mkdir(parents=True, exist_ok=True)
    fig.savefig(rep.FIGURES / "evaluation.pdf", bbox_inches="tight", metadata={"CreationDate": None})
    fig.savefig(rep.FIGURES / "evaluation.svg", bbox_inches="tight", metadata={"Date": None})


if __name__ == "__main__":
    main()
