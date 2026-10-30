#!/usr/bin/env python
"""Records docs/assets/dashboard.gif, dashboard-graph.png and dashboard-conflict.png from the running dashboard.

    .venv/bin/python scripts/record_dashboard.py [--out DIR] [--port 8941]

Needs git, Node 18+, Google Chrome, Pillow, numpy, `npm ci` in ui/ and a built ui/dist (`npm run build` in ui/).
No model, no key, no network: four scripted agents commit prepared patches (benchmark/cases) to a copy of the
sample shop (benchmark/repos/shopkit) in a temporary directory. Everything on screen is what the server found and ran.
Two things are not as they happened: waiting is cut, and the mouse pointer is drawn in, since headless Chrome has none.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "benchmark" / "cases"
AGENTS = [  # test: the name under which the agent adds the tests of its side; the rest is what it says when it registers
    dict(agent="agent-1", title="Raise for unknown customers", case="shop-customer-lookup", side="a", test="test_lookup.py",
         writes=["shopkit/customers.py::find_customer", "shopkit/api.py::get_customer", "shopkit/api.py::post_order",
                 "shopkit/sessions.py::SessionStore.login"]),
    dict(agent="agent-2", title="Low stock threshold", case="shop-two-settings", side="a", test="test_low_stock.py",
         writes=["shopkit/reports.py::low_stock"]),
    dict(agent="agent-3", title="Free shipping", case="shop-cents", side="b", test="test_shipping.py"),
    dict(agent="agent-4", title="Guest checkout", case="shop-customer-lookup", side="b", test="test_checkout.py",
         assume=["shopkit/customers.py::find_customer=find_customer returns None for an unknown email"]),
]
SIZE, SCALE = (1200, 700), 1
GIF_LIMIT, PNG_LIMIT = 4_000_000, 600_000


class Shop:
    """The sample repository, its server and the scripted agents."""

    def __init__(self, tmp: Path, port: int):
        self.root, self.url = tmp / "shop", f"http://127.0.0.1:{port}"
        # Neither the user's Git configuration nor their name may reach the recording.
        who = {f"GIT_{r}_{k}": v for r in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "shop"), ("EMAIL", "shop@example.invalid"))}
        keep = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "HOME")}
        self.env = keep | who | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "TMPDIR": str(tmp), "PYTHONDONTWRITEBYTECODE": "1"}
        shutil.copytree(ROOT / "benchmark" / "repos" / "shopkit", self.root, ignore=shutil.ignore_patterns("__pycache__"))
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-qm", "The shop")
        self.rg("init")
        self.rg("scan")
        self.log = (tmp / "server.log").open("w")
        self.server = subprocess.Popen([*self.cli, "serve", "--port", str(port)], cwd=self.root, env=self.env, stdout=self.log, stderr=self.log)
        for _ in range(100):
            if self.server.poll() is not None:
                raise SystemExit((tmp / "server.log").read_text())
            try:
                self.get("/health")
                return
            except OSError:
                time.sleep(0.1)
        raise SystemExit("the server did not start")

    cli = [str(Path(sys.executable).with_name("helix"))]

    def run(self, *cmd: str, cwd: Path | None = None, ok: tuple[int, ...] = (0,)) -> str:
        r = subprocess.run(cmd, cwd=cwd or self.root, env=self.env, capture_output=True, text=True, timeout=300)
        if r.returncode not in ok:
            raise SystemExit(f"{' '.join(cmd)}\n{r.stdout}{r.stderr}")
        return r.stdout

    def git(self, *a: str, cwd: Path | None = None) -> str:
        return self.run("git", *a, cwd=cwd)

    def rg(self, *a: str, ok: tuple[int, ...] = (0,)) -> str:
        return self.run(*self.cli, *a, ok=ok)

    def get(self, path: str):
        with urllib.request.urlopen(f"{self.url}/api{path}", timeout=10) as r:
            return json.load(r)

    def register(self, agent: dict) -> str:
        said = [x for flag, key in (("--write", "writes"), ("--assume", "assume")) for v in agent.get(key, ()) for x in (flag, v)]
        return json.loads(self.rg("tx", "register", agent["title"], "--agent", agent["agent"], "--json", *said))["id"]

    def work(self, tx: str, agent: dict) -> None:
        """The agent writes its code and its tests, commits them, and Helix reads the worktree."""
        tree, case = Path(next(t for t in self.get("/transactions") if t["id"] == tx)["worktree"]), CASES / agent["case"]
        self.git("apply", str(case / f"{agent['side']}.patch"), cwd=tree)
        shutil.copy(case / "tests" / f"{agent['side']}.py", tree / "tests" / agent["test"])
        self.git("add", "-A", cwd=tree)
        self.git("commit", "-qm", "work", cwd=tree)
        self.rg("tx", "observe", tx)

    def propose(self, tx: str) -> None:
        self.rg("tx", "propose", tx, ok=(0, 1, 3))  # 1 and 3 are answers too: sent back, or approved without tests

    def close(self) -> None:
        self.server.terminate()
        self.server.wait(10)
        self.log.close()


class Browser:
    def __init__(self, size: tuple[int, int], scale: float):
        cmd = ["node", str(Path(__file__).with_suffix(".mjs")), *map(str, (*size, scale))]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def __call__(self, do: str, **args):
        self.p.stdin.write(json.dumps({"do": do, **args}) + "\n")
        self.p.stdin.flush()
        out = json.loads(self.p.stdout.readline() or '{"error": "the browser ended"}')
        if "error" in out:
            raise SystemExit(f"{do} {args}: {out['error']}")
        return out["ok"]

    def close(self) -> None:
        if problems := self("problems"):
            print("the page reported:", *problems, sep="\n  ")
        self.p.stdin.close()
        self.p.wait(20)


class Film:
    """Frames with their durations. The pointer is drawn on top of what the browser shows."""

    def __init__(self, browser: Browser, tmp: Path):
        self.b, self.tmp, self.at, self.frames = browser, tmp / "frame.png", (440.0, 470.0), []

    def hold(self, ms: int, press: bool = False) -> None:
        self.b("shot", path=str(self.tmp))
        im = Image.open(self.tmp).convert("RGB")
        self.frames.append((_pointer(im, self.at, press), ms))

    def go(self, steps: int = 5, **target) -> None:
        x1, y1 = self.b("where", **target)
        x0, y0 = self.at
        for i in range(1, steps + 1):
            t = i / steps
            t = t * t * (3 - 2 * t)
            self.at = (x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
            self.b("move", x=self.at[0], y=self.at[1])
            self.hold(60)
        self.hold(140, press=True)
        self.b("click", x=x1, y=y1)

    def save(self, path: Path) -> None:
        # One palette for all frames, so that nothing flickers; frames without a change only extend the one before.
        merged: list[list] = []
        for im, ms in self.frames:
            if merged and ImageChops.difference(im, merged[-1][0]).getbbox() is None:
                merged[-1][1] += ms
            else:
                merged.append([im, ms])
        w, h = merged[0][0].size
        sheet = Image.new("RGB", (w, h * len(merged)))
        for i, (im, _) in enumerate(merged):
            sheet.paste(im, (0, h * i))
        palette = _palette(sheet)
        out = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im, _ in merged]
        out[0].save(path, save_all=True, append_images=out[1:], duration=[ms for _, ms in merged], loop=0, optimize=False, disposal=1)
        print(f"{path}: {len(out)} frames, {sum(ms for _, ms in merged) / 1000:.1f} s, {path.stat().st_size / 1e6:.2f} MB")


def _palette(sheet: Image.Image) -> Image.Image:
    """Half of the colours for the small coloured marks. They are few pixels, and would otherwise end up grey."""
    strong = sheet.convert("HSV").getchannel("S").point(lambda s: 255 if s > 95 else 0)
    bright = sheet.convert("L").point(lambda v: 255 if v > 60 else 0)
    px = np.asarray(sheet)[np.asarray(ImageChops.multiply(strong, bright)) > 0]
    marks = Image.fromarray(px[: len(px) // 64 * 64].reshape(-1, 64, 3))
    parts = [im.quantize(128 - i, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).getpalette()[: 3 * (128 - i)]
             for i, im in enumerate((sheet, marks))]
    out = Image.new("P", (1, 1))
    out.putpalette(parts[0] + parts[1])
    return out


def _pointer(im: Image.Image, at: tuple[float, float], press: bool) -> Image.Image:
    n = 4  # drawn larger and scaled down, for smooth edges
    x, y = (v * SCALE for v in at)
    layer = Image.new("RGBA", (40 * n, 40 * n))
    d = ImageDraw.Draw(layer)
    if press:
        d.ellipse([1 * n, 1 * n, 23 * n, 23 * n], outline=(255, 255, 255, 230), width=2 * n)
    arrow = [(12, 12), (12, 29), (16, 25.4), (18.8, 31.4), (21.6, 30.2), (18.8, 24.4), (24.2, 24.2)]
    d.polygon([(px * n, py * n) for px, py in arrow], fill=(255, 255, 255, 255), outline=(10, 14, 18, 255), width=int(1.2 * n))
    layer = layer.resize((40, 40), Image.Resampling.LANCZOS)
    im.paste(layer, (round(x) - 12, round(y) - 12), layer)
    return im


def png(browser: Browser, path: Path) -> None:
    browser("shot", path=str(path))
    im = Image.open(path).convert("RGB")
    im.save(path, optimize=True)
    if path.stat().st_size > PNG_LIMIT:
        im.quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(path, optimize=True)
    print(f"{path}: {im.width}x{im.height}, {path.stat().st_size / 1000:.0f} KB")


def film(shop: Shop, out: Path, tmp: Path) -> str:
    """The clip. Returns the id of the conflict."""
    b = Browser(SIZE, SCALE)
    f = Film(b, tmp)
    try:
        ids = [shop.register(AGENTS[0])]
        b("goto", url=f"{shop.url}/#/transactions/{ids[0]}")
        b("see", text=AGENTS[0]["title"])
        b("wait", ms=600)
        f.hold(500)
        for a in AGENTS[1:]:
            ids.append(shop.register(a))
            b("see", text=a["title"])  # the last one relies on what the first one changes: suspected before any code is written
            b("wait", ms=400)
            f.hold(1100 if a is AGENTS[-1] else 400)
        for i in (1, 2, 3):
            shop.work(ids[i], AGENTS[i])
        b("wait", ms=900)
        f.hold(700)
        shop.work(ids[0], AGENTS[0])
        conflict = next(c for c in shop.get("/conflicts") if {c["tx_a"], c["tx_b"]} == {ids[0], ids[-1]})
        b("wait", ms=900)
        f.hold(900)
        f.go(css="nav a[href='#/conflicts']")
        b("see", text="Suggested action")
        b("wait", ms=500)
        f.hold(1700)
        shop.propose(ids[0])  # runs the tests on each side and on both together
        b("see", text="Regression confirmed")
        b("wait", ms=900)
        f.hold(2200)
        f.go(name="^Report vr_")
        b("see", text="Test matrix")
        b("wait", ms=600)
        b("scroll", to="Test matrix")
        b("wait", ms=200)
        f.hold(2800)
        f.save(out / "dashboard.gif")
        return conflict["id"]
    finally:
        b.close()


def stills(shop: Shop, out: Path, conflict: str) -> None:
    b = Browser((1280, 760), 2)
    try:
        b("goto", url=f"{shop.url}/#/conflicts/{conflict}")
        b("see", text="Suggested action")
        b("wait", ms=900)
        png(b, out / "dashboard-conflict.png")
        b("goto", url=f"{shop.url}/#/architecture")
        x, y = b("where", css="text=By dependency")
        b("click", x=x, y=y)
        b("wait", ms=3000)
        png(b, out / "dashboard-graph.png")
    finally:
        b.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "assets")
    ap.add_argument("--port", type=int, default=8941)
    ap.add_argument("--frames", type=Path, help="also save every frame of the clip here, to look at them")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="shop-") as t:
        tmp = Path(t).resolve()
        shop = Shop(tmp, args.port)
        try:
            conflict = film(shop, args.out, tmp)
            stills(shop, args.out, conflict)
        finally:
            shop.close()
    gif = args.out / "dashboard.gif"
    if gif.stat().st_size > GIF_LIMIT:
        raise SystemExit(f"{gif} is larger than {GIF_LIMIT / 1e6:.0f} MB")
    if args.frames:
        args.frames.mkdir(parents=True, exist_ok=True)
        with Image.open(gif) as im:
            for i in range(im.n_frames):
                im.seek(i)
                im.convert("RGB").save(args.frames / f"{i:02}-{im.info['duration']}ms.png")


if __name__ == "__main__":
    main()
