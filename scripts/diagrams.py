#!/usr/bin/env python3
"""Write the diagrams in docs/assets, each in a light and a dark version. Needs nothing but Python."""

import math
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "docs" / "assets"
THEMES = {
    "light": dict(text="#1f2328", dim="#59636e", line="#d1d9e0", box="#f6f8fa", a="#0969da", b="#8250df", good="#1a7f37", bad="#cf222e", ai="#9a6700", badbox="#ffebe9", goodbox="#dafbe1", aibox="#fff8c5"),
    "dark": dict(text="#f0f6fc", dim="#9198a1", line="#3d444d", box="#151b23", a="#4493f8", b="#ab7df8", good="#3fb950", bad="#f85149", ai="#d29922", badbox="#2d1517", goodbox="#12261e", aibox="#272115"),
}  # fmt: skip
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,'SF Mono',Menlo,Consolas,monospace"


class Svg:
    def __init__(self, w: int, h: int, title: str, t: dict):
        self.t, self.w, self.h = t, w, h
        self.parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{escape(title)}">',
                      f"<title>{escape(title)}</title>"]  # fmt: skip

    def text(self, x, y, words, size=15, color="text", bold=False, mono=False, mid=False):
        more = (' font-weight="600"' if bold else "") + (' text-anchor="middle"' if mid else "")
        family = MONO if mono else SANS
        self.parts.append(f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" fill="{self.t[color]}"{more}>{escape(words)}</text>')

    def box(self, x, y, w, h, stroke="line", fill="box", width=1.5):
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{self.t[fill]}" stroke="{self.t[stroke]}" stroke-width="{width}"/>')

    def path(self, d, color="line", width=3, dash=""):
        more = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(f'<path d="{d}" fill="none" stroke="{self.t[color]}" stroke-width="{width}" stroke-linecap="round"{more}/>')

    def dot(self, x, y, color, r=8):
        self.parts.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{self.t[color]}"/>')

    def arrow(self, x1, y1, x2, y2, color="dim"):
        self.path(f"M{x1} {y1}L{x2} {y2}", color, 2)
        dx, dy = (6, 0) if x2 > x1 else (0, 6)
        self.path(f"M{x2 - dx - dy} {y2 - dy - dx}L{x2} {y2}L{x2 - dx + dy} {y2 - dy + dx}", color, 2)

    def done(self) -> str:
        return "\n".join([*self.parts, "</svg>\n"])


def problem(t):
    s = Svg(920, 330, "Two branches that pass alone and fail together", t)
    s.path("M50 165H870")
    s.path("M170 165C230 165 230 75 290 75H560C640 75 640 165 700 165", "a")
    s.path("M170 165C230 165 230 255 290 255H560C640 255 640 165 700 165", "b")
    s.dot(100, 165, "dim")
    s.dot(170, 165, "dim")
    s.text(70, 200, "main", 14, "dim", mono=True)
    for y, color, who, what, code in ((75, "a", "agent-1", "Store prices in cents", 'total(["pen"])  →  250'),
                                      (255, "b", "agent-2", "Free shipping from $50", "free if total(items) >= 50")):  # fmt: skip
        s.dot(425, y, color)
        top = y - 58 if y < 165 else y + 28
        s.text(425, top + 12, f"{who}: {what}", 16, color, bold=True, mid=True)
        s.text(425, y + 32 if y < 165 else y - 22, code, 14, "text", mono=True, mid=True)
        s.text(590, y - 14 if y < 165 else y + 26, "✓ tests pass", 14, "good", bold=True)
    s.dot(700, 165, "bad", 11)
    s.box(718, 184, 184, 96, "bad", "badbox")
    s.text(810, 210, "Git: no conflict", 14, "text", mid=True)
    s.text(810, 233, "Tests: all pass", 14, "text", mid=True)
    s.text(810, 261, "Every order ships free", 15, "bad", bold=True, mid=True)
    return s.done()


def pipeline(t):
    s = Svg(920, 372, "How helix clash works", t)
    steps = [("1", "Merge in private", ["Every pair of branches,", "in a throwaway repository.", "Yours is not touched."], "line", "box", "Git cannot merge them"),
             ("2", "Run your tests", ["On each branch, and on", "the two together, in a", "sandbox. Free and local."], "line", "box", "They fail only together"),
             ("3", "Write the missing test", ["With --ai, a model reads", "both changes and writes a", "test for what looks wrong."], "ai", "aibox", "It fails only together")]  # fmt: skip
    for i, (n, title, lines, stroke, fill, found) in enumerate(steps):
        x = 20 + i * 306
        s.box(x, 20, 268, 150, stroke, fill)
        s.text(x + 20, 52, n, 17, "ai" if stroke == "ai" else "a", bold=True)
        s.text(x + 42, 52, title, 17, bold=True)
        for k, words in enumerate(lines):
            s.text(x + 20, 84 + k * 23, words, 15, "dim")
        if i < 2:
            s.arrow(x + 274, 95, x + 300, 95)
        s.arrow(x + 134, 176, x + 134, 214, "bad")
        s.text(x + 148, 200, found, 13, "bad")
    s.box(20, 220, 880, 132, "bad", "badbox")
    s.text(44, 252, "✗ These branches clash", 17, "bad", bold=True)
    s.text(44, 281, "After steps 2 and 3 you get the failing test, and how it did on each side:", 15)
    for i, (who, what, color) in enumerate((("agent-1", "✓ passes", "good"), ("agent-2", "✓ passes", "good"), ("both together", "✗ fails", "bad"))):
        x = 44 + i * 290
        s.text(x, 324, who, 15, mono=True)
        s.text(x + len(who) * 9.1 + 16, 324, what, 15, color, bold=True)
    return s.done()


def banner(t):
    """Two strands, one per branch, twisting into a helix; the red knot is where they break each other."""
    s = Svg(1280, 360, "Helix: both branches pass, together they break", t)
    s.parts.append(f'<rect width="1280" height="360" rx="18" fill="{t["box"]}" stroke="{t["line"]}"/>')
    x0, step, mid, amp = 690, 5, 180, 92

    def y(x, phase):
        return mid + amp * math.sin((x - x0) / 70 + phase)

    for k in range(19):  # rungs: what one side reads of the other
        x = x0 + 14 + k * 29
        s.path(f"M{x} {y(x, 0):.1f}L{x} {y(x, math.pi):.1f}", "line", 3)
    for phase, color in ((0, "a"), (math.pi, "b")):
        pts = [f"{x} {y(x, phase):.1f}" for x in range(x0, 1231, step)]
        s.path("M" + "L".join(pts), color, 7)
    knot = x0 + 70 * math.pi * 2
    s.dot(f"{knot:.1f}", mid, "bad", 17)
    s.path(f"M{knot - 7:.1f} {mid - 7}l14 14M{knot + 7:.1f} {mid - 7}l-14 14", "box", 4)
    s.text(70, 168, "Helix", 92, bold=True)
    s.text(74, 222, "Both branches pass. Together they break.", 27)
    s.text(74, 262, "Find out before you merge.", 27, "bad", bold=True)
    s.text(74, 310, "semantic conflict detection for parallel coding agents", 16, "dim", mono=True)
    return s.done()


def bars(s, x, y, rows, total, width=520):
    """One row per (label, value, color, note); the track is the whole set."""
    for i, (label, value, color, note) in enumerate(rows):
        top = y + i * 46
        s.text(x, top + 19, label, 15)
        s.box(x + 270, top, width, 28, "line", "box", 1)
        if value:
            s.parts.append(f'<rect x="{x + 270}" y="{top}" width="{max(6, width * value / total):.1f}" height="28" rx="6" fill="{s.t[color]}"/>')
        s.text(x + 270 + width + 14, top + 19, note, 15, bold=True)


def detection(t):
    s = Svg(920, 224, "Conflicts found in small made-up repositories, out of 36", t)
    s.text(20, 30, "Conflicts found when the revealing tests are taken away (36 in total)", 17, bold=True)
    bars(s, 20, 56, (("Model asked, no test run", 35, "dim", "35 · 3 false alarms"),
                     ("Helix --ai", 32, "a", "32 · 2 false alarms"),
                     ("Older tests alone", 2, "dim", "2")), 36, 430)  # fmt: skip
    s.text(20, 212, "Constructed cases. Running the test gives you proof to read; it was not shown to find more.", 13, "dim")
    return s.done()


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, make in (("banner", banner), ("problem", problem), ("how-it-works", pipeline), ("detection", detection)):
        for theme, colors in THEMES.items():
            (OUT / f"{name}-{theme}.svg").write_text(make(colors), encoding="utf-8")
