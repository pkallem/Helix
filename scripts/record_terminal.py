#!/usr/bin/env python3
"""Record docs/assets/clash.gif: real commands in a real terminal, on the sample shop from examples/clash.

    pip install pyte pillow
    ANTHROPIC_API_KEY=... python scripts/record_terminal.py        # one model request, well under 0.01 USD

What the programs print is recorded as it is. Only the typing is animated, and waiting is cut to MAX_WAIT.
The session is kept in docs/assets/clash.json; `--render` makes the picture from it again without running anything.
Set HELIX to use another way of starting the program.
"""

import json
import os
import pty
import select
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pyte
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "assets"
COLS, MAX_WAIT = 96, 1.2
SAY = [
    ("# two agents, two branches. Git merges them, and every test passes:", None),
    ("git switch -qc try && git merge -q agent-1 && git merge -q agent-2 -m both && pytest -q", None),
    ("# so, is it safe?", None),
    ("helix clash agent-1 agent-2 --ai", "clash"),
]
SIZE, PAD, BAR = 26, 36, 52
FONTS = [("/System/Library/Fonts/Menlo.ttc", 0, 1), ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 0, 0)]
BACK, TEXT, DIM = "#0d1117", "#e6edf3", "#7d8590"
COLORS = {"red": "#ff7b72", "green": "#3fb950", "brown": "#d29922", "yellow": "#d29922", "blue": "#79c0ff", "magenta": "#d2a8ff", "cyan": "#56d4dd",
          "white": TEXT, "black": "#484f58", "brightblack": DIM, "brightred": "#ff7b72", "brightgreen": "#56d364", "brightbrown": "#e3b341",
          "brightblue": "#79c0ff", "brightmagenta": "#d2a8ff", "brightcyan": "#56d4dd", "default": TEXT}  # fmt: skip


class Screen(pyte.Screen):
    """pyte does not know the attribute "dim", which the program uses for what matters less."""

    faint = False

    def select_graphic_rendition(self, *attrs, **kw):
        for a in attrs or (0,):
            self.faint = a == 2 or (self.faint and a not in (0, 22))
        super().select_graphic_rendition(*[a for a in attrs if a != 2] or ([0] if not attrs else []), **kw)
        self.cursor.attrs = self.cursor.attrs._replace(strikethrough=self.faint)  # carried in a field that is not otherwise used


def record() -> list:
    start = shlex.split(os.environ.get("HELIX", "helix"))
    with tempfile.TemporaryDirectory() as t:
        shop = Path(t).resolve() / "shop"
        subprocess.run([sys.executable, ROOT / "examples/clash/setup.py", shop], check=True, stdout=subprocess.DEVNULL)
        env = {**os.environ, "TERM": "xterm-256color", "COLUMNS": str(COLS), "LINES": "40", "PYTHONDONTWRITEBYTECODE": "1", "GIT_AUTHOR_NAME": "demo",
               "GIT_AUTHOR_EMAIL": "demo@example.com", "GIT_COMMITTER_NAME": "demo", "GIT_COMMITTER_EMAIL": "demo@example.com",
               "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"}  # fmt: skip
        session = []
        for words, kind in SAY:
            events = []
            if not words.startswith("#"):
                argv = [*start, *shlex.split(words)[1:]] if kind else ["/bin/sh", "-c", words]
                events = run(argv, shop, env)
            session.append([words, events])
    return session


def run(argv, cwd, env) -> list:
    import fcntl
    import struct
    import termios

    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, COLS, 0, 0))
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=slave, stdout=slave, stderr=slave, close_fds=True)
    os.close(slave)
    events, t0 = [], time.monotonic()
    while True:
        if select.select([master], [], [], 0.1)[0]:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            events.append([round(time.monotonic() - t0, 3), data.decode(errors="replace")])
        elif p.poll() is not None:
            break
    p.wait()
    return events


def fonts():
    for path, plain, bold in FONTS:
        if Path(path).exists():
            return ImageFont.truetype(path, SIZE, index=plain), ImageFont.truetype(path, SIZE, index=bold)
    raise SystemExit("no monospaced font found; add one to FONTS")


def draw(screen, rows: int, face, cursor: bool) -> Image.Image:
    plain, bold = face
    w, h = plain.getlength("M"), int(SIZE * 1.42)
    im = Image.new("RGB", (int(COLS * w) + 2 * PAD, rows * h + 2 * PAD + BAR), BACK)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, im.width, BAR), fill="#161b22")
    for i, c in enumerate(("#ff5f57", "#febc2e", "#28c840")):
        d.ellipse((PAD + i * 34, BAR / 2 - 9, PAD + i * 34 + 18, BAR / 2 + 9), fill=c)
    top = max(0, screen.cursor.y + 1 - rows)
    for y in range(rows):
        line = screen.buffer[y + top]
        for x in range(COLS):
            c = line[x]
            if c.data.strip():
                color = DIM if c.strikethrough else COLORS.get(c.fg, f"#{c.fg}" if len(c.fg) == 6 else TEXT)
                d.text((PAD + x * w, BAR + PAD + y * h), c.data, font=bold if c.bold else plain, fill=color)
    if cursor:
        x, y = PAD + screen.cursor.x * w, BAR + PAD + (screen.cursor.y - top) * h
        d.rectangle((x, y + 2, x + w, y + h - 6), fill=TEXT)
    return im


def render(session: list) -> None:
    screen, face, frames, times = Screen(COLS, 60), fonts(), [], []
    stream = pyte.Stream(screen)

    def shot(seconds: float, cursor=False):
        frames.append(draw(screen, rows, face, cursor))
        times.append(int(seconds * 1000))

    probe = pyte.Stream(end := Screen(COLS, 60))
    for words, events in session:
        probe.feed(f"$ {words}\r\n" + "".join(e[1] for e in events) + "\r\n")
    rows = max(y for y in range(60) if any(end.buffer[y][x].data.strip() for x in range(COLS))) + 1

    for words, events in session:
        stream.feed("\x1b[32m$\x1b[0m " + ("\x1b[90m" if words.startswith("#") else ""))
        shot(0.3, True)
        for i in range(0, len(words), 4):
            stream.feed(words[i : i + 4])
            shot(0.05, True)
        shot(0.4, True)
        stream.feed("\x1b[0m\r\n")
        last = 0.0
        for t, data in events:
            wait = min(t - last, MAX_WAIT)
            if wait > 0.06:
                shot(wait)
            stream.feed(data)
            last = t
        if events:
            stream.feed("\r\n")
            shot(1.6)
    shot(7)
    keep = [0]
    for i in range(1, len(frames)):  # the same picture twice is one that lasts longer
        if frames[i].tobytes() == frames[keep[-1]].tobytes():
            times[keep[-1]] += times[i]
        else:
            keep.append(i)
    palette = frames[-1].quantize(64)
    pics = [frames[i].quantize(palette=palette, dither=Image.Dither.NONE) for i in keep]
    pics[0].save(OUT / "clash.gif", save_all=True, append_images=pics[1:], duration=[times[i] for i in keep], loop=0, optimize=True)
    frames[-1].save(OUT / "clash.png", optimize=True)
    print(f"{OUT / 'clash.gif'}: {len(pics)} frames, {sum(times[i] for i in keep) / 1000:.1f} s, {(OUT / 'clash.gif').stat().st_size >> 10} KB, {pics[0].size}")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    kept = OUT / "clash.json"
    if "--render" not in sys.argv:
        kept.write_text(json.dumps(record(), indent=1) + "\n")
    render(json.loads(kept.read_text()))
