"""Project funnel: PyPI metadata, clones and one wheel-only environment per project (protocol 1.2 and 1.4)."""

from __future__ import annotations

import configparser
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
from pathlib import Path

from helix.core.gitio import Git, GitError

from .common import CACHE, HERE, MIN_MERGES, SINCE, permissive

MAX_CLONE_MB, MAX_CLONE_SECONDS, MAX_ENV_MB = 300, 600, 600
TEST_GROUP = re.compile(r"^(unit[-_]?)?(tests?|testing|dev|develop|development|pytest|ci|check|tests?[-_]?(deps?|min|base|core|requirements?))$", re.I)
TOOLS = re.compile(
    r"^(mypy|mypy[-_].*|ruff|black|flake8.*|pep8.*|pylint.*|isort|pre[-_]commit.*|sphinx.*|furo|mkdocs.*|tox.*|nox.*|twine|build|codecov|"
    r"coveralls|pyright|types[-_].*|.*[-_]stubs|bandit|commitizen|hatch|wheel|setuptools[-_]scm|bump.*|towncrier|check[-_]manifest|autoflake|"
    r"pyupgrade|docutils|myst.*|readme.*|ty|zizmor|jupyterlab|notebook|ipdb|pytest[-_](randomly|mypy.*|ruff|black|flake8|enabler|checkdocs|xdist|codspeed|perf))$", re.I)  # fmt: skip


def _name(req: str) -> str:
    m = re.match(r"\s*([A-Za-z0-9][\w.-]*)(\[[^\]]*\])?", req)
    return m[1].rstrip(".-").lower().replace("_", "-") if m else ""


def git(*args: str, cwd: Path | None = None, timeout: float = 600) -> str:
    env = {"PATH": os.environ["PATH"], "HOME": str(CACHE), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}  # fmt: skip
    p = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd, env=env, capture_output=True, timeout=timeout)
    if p.returncode:
        raise GitError(p.stderr.decode(errors="replace").strip()[-400:])
    return p.stdout.decode(errors="replace")


def megabytes(path: Path) -> float:
    return sum(f.lstat().st_size for f in path.rglob("*") if not f.is_dir()) / 1e6


# ---------------------------------------------------------------------------- metadata


def frame() -> list[str]:
    return json.loads((HERE / "frame.json").read_text())["projects"]


def pypi(name: str, version: str | None = None) -> dict:
    """The metadata of the latest release, or of the pinned one. Cached on disk."""
    path = CACHE / "pypi" / f"{name}.json"
    if not path.exists():
        tail = f"{name}/{version}" if version else name
        with urllib.request.urlopen(f"https://pypi.org/pypi/{tail}/json", timeout=60) as r:
            data = json.load(r)
        data.pop("releases", None)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
    return json.loads(path.read_text())


def repository(info: dict) -> str | None:
    """github.com/owner/name, preferring links that are labelled as source."""
    urls = {k.lower(): v for k, v in (info.get("project_urls") or {}).items() if v}
    order = sorted(urls, key=lambda k: (not re.search(r"source|code|repo|github", k), k))
    for url in [*(urls[k] for k in order), info.get("home_page") or ""]:
        m = re.match(r"(?:git\+)?https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)", url)
        if m and m[1].lower() not in ("sponsors", "orgs"):
            return f"https://github.com/{m[1]}/{m[2].removesuffix('.git')}".lower()
    return None


def screen(name: str, seen: set[str]) -> dict:
    """Rules 1 to 4. Returns a row with either ``drop`` or what is needed to go on."""
    try:
        data = pypi(name)
    except OSError as e:
        return {"drop": "metadata", "detail": f"no PyPI record: {e}"}
    info = data["info"]
    url = repository(info)
    row = {"url": url, "version": info["version"], "license": (info.get("license_expression") or info.get("license") or
           "; ".join(c.split(" :: ")[-1] for c in info.get("classifiers") or [] if c.startswith("License")))[:60]}  # fmt: skip
    if not url or url in seen:
        return {**row, "drop": "metadata", "detail": "repository already seen" if url else "no GitHub repository"}
    if not permissive(info):
        return {**row, "drop": "license"}
    if not any(re.search(r"-(py2\.)?py3-none-any\.whl$", f["filename"]) for f in data["urls"]):
        return {**row, "drop": "pure"}
    with tempfile.TemporaryDirectory(dir=CACHE) as t:
        try:
            git("clone", "-q", "--bare", "--single-branch", "--no-tags", "--filter=tree:0", f"--shallow-since={SINCE}", url, f"{t}/r", timeout=300)
            count = len(git("rev-list", "--min-parents=2", "--max-parents=2", f"--since={SINCE}", "HEAD", cwd=Path(t) / "r").split())
        except (GitError, subprocess.TimeoutExpired) as e:
            if "shallow" in str(e) or "no commits" in str(e).lower() or "upload-pack" in str(e):
                return {**row, "merges": 0, "drop": "merges", "detail": "no commit since the start date"}
            return {**row, "drop": "metadata", "detail": f"clone failed: {e}"}
    row["merges"] = count
    return row if count >= MIN_MERGES else {**row, "drop": "merges"}


def clone(name: str, url: str, head: str | None = None) -> Path | None:
    """Full bare clone, or None when it is larger or slower than the limits. With ``head`` the recorded commit is used."""
    dest = CACHE / "repos" / f"{name}.git"
    if not dest.exists():
        tmp = dest.with_suffix(".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.parent.mkdir(parents=True, exist_ok=True)
        p = subprocess.Popen(["git", "clone", "-q", "--bare", "--single-branch", "--no-tags", url, str(tmp)], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env={"PATH": os.environ["PATH"], "HOME": str(CACHE), "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_GLOBAL": os.devnull})  # fmt: skip
        start = time.monotonic()
        while p.poll() is None:
            time.sleep(0.5)
            try:
                large = time.monotonic() - start > MAX_CLONE_SECONDS or (tmp.exists() and megabytes(tmp) > MAX_CLONE_MB)
            except OSError:  # git renamed a file while we were counting
                large = False
            if large:
                p.kill()
                p.wait()
                shutil.rmtree(tmp, ignore_errors=True)
                return None
        if p.returncode:
            raise GitError(f"clone of {url} failed")
        if head:
            git("update-ref", "--no-deref", "HEAD", head, cwd=tmp)
        tmp.rename(dest)
    return dest


# ------------------------------------------------------------------------- environment


def _toml(repo: Git, path: str) -> dict:
    try:
        return tomllib.loads(repo.show("HEAD", path).decode())
    except (GitError, ValueError):
        return {}


def test_requirements(repo: Git) -> list[str]:
    """What the default branch head says its tests need."""
    files = set(repo.ls_tree("HEAD"))
    py, found = _toml(repo, "pyproject.toml"), []
    groups = py.get("dependency-groups", {})

    def group(name: str, depth: int = 0) -> None:
        for item in groups.get(name, []):
            if isinstance(item, str):
                found.append(item)
            elif isinstance(item, dict) and depth < 5:
                group(item.get("include-group", ""), depth + 1)

    for g in groups:
        if TEST_GROUP.match(g):
            group(g)
    tool = py.get("tool", {})
    for g, reqs in (*py.get("project", {}).get("optional-dependencies", {}).items(),
                    *tool.get("pdm", {}).get("dev-dependencies", {}).items()):  # fmt: skip
        if TEST_GROUP.match(g):
            found += reqs
    poetry = tool.get("poetry", {})
    for g, deps in (("dev", poetry.get("dev-dependencies", {})),
                    *((g, v.get("dependencies", {})) for g, v in poetry.get("group", {}).items())):  # fmt: skip
        if TEST_GROUP.match(g):
            found += [d for d in deps if d != "python"]
    for g, env in tool.get("hatch", {}).get("envs", {}).items():
        if re.search("test", g) or g == "default":
            found += [*env.get("dependencies", []), *env.get("extra-dependencies", [])]

    def requirement_file(path: str, depth: int = 0) -> None:
        if path not in files or depth > 4:
            return
        for line in repo.show("HEAD", path).decode(errors="replace").splitlines():
            line = re.split(r"\s#|\s--hash|\\$", line)[0].strip()
            if m := re.match(r"(?:-r|--requirement)[ =]*(\S+)", line):
                requirement_file(os.path.normpath(os.path.join(os.path.dirname(path), m[1])), depth + 1)
            elif re.match(r"[A-Za-z0-9]", line) and "://" not in line:
                found.append(line)

    for f in sorted(files):
        if re.fullmatch(r"(.*/)?(requirements?/)?((requirements?[-_.]?)?(tests?|testing|dev)([-_.]?requirements?)?)\.(txt|in)", f) and f.count("/") <= 2:
            requirement_file(f)
    for f in ("tox.ini", "setup.cfg"):
        if f in files:
            cfg = configparser.RawConfigParser(strict=False)
            try:
                cfg.read_string(repo.show("HEAD", f).decode(errors="replace"))
            except configparser.Error:
                continue
            lines = cfg.get("testenv", "deps", fallback="").splitlines() if f == "tox.ini" else []
            if f == "setup.cfg" and cfg.has_section("options.extras_require"):
                lines = [x for k, v in cfg.items("options.extras_require") if TEST_GROUP.match(k) for x in re.split(r"[\n;](?!\s*\w+_)", v)]
            for line in lines:
                line = re.sub(r"^[\w{},!.-]+:\s+", "", line.strip())
                if m := re.match(r"-r\s*(\S+)", line):
                    requirement_file(os.path.normpath(m[1].replace("{toxinidir}/", "")))
                elif re.match(r"[A-Za-z0-9]", line) and "://" not in line and "{" not in line:
                    found.append(line)
    return list(dict.fromkeys(r.strip() for r in found if _name(r) and not TOOLS.match(_name(r))))


def _pip(args: list[str], timeout: float = 420) -> tuple[bool, str]:
    """Our own pip, run from outside the target environment: .pth files in wheels would run inside it."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(CACHE), "PIP_CONFIG_FILE": os.devnull, "PIP_CACHE_DIR": str(CACHE / "pip"),
           "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1"}  # fmt: skip
    try:
        p = subprocess.run([sys.executable, "-I", "-m", "pip", "install", "-q", "--only-binary=:all:", *args], env=env, cwd=CACHE,
                           capture_output=True, timeout=timeout)  # fmt: skip
    except subprocess.TimeoutExpired:
        return False, "pip timed out"
    return p.returncode == 0, p.stderr.decode(errors="replace")[-1500:]


def build_env(name: str, version: str, repo: Git) -> dict:
    """Returns {python, versions, dropped, generated} or {error}."""
    top = CACHE / "envs" / name
    record = top / "record.json"
    if record.exists():
        return json.loads(record.read_text())
    shutil.rmtree(top, ignore_errors=True)
    top.mkdir(parents=True)
    subprocess.run([getattr(sys, "_base_executable", sys.executable), "-I", "-m", "venv", "--without-pip", str(top / "venv")], check=True, capture_output=True)
    site = next((top / "venv/lib").glob("python3*")) / "site-packages"
    extras = [e for e in pypi(name)["info"].get("provides_extra") or [] if TEST_GROUP.match(e)]
    own = f"{name}[{','.join(extras)}]=={version}" if extras else f"{name}=={version}"
    wanted = [r for r in test_requirements(repo) if _name(r) != _name(name)]
    names = list(dict.fromkeys(re.match(r"\s*[\w.-]+(\[[^\]]*\])?", r)[0].strip() + (";" + r.split(";", 1)[1] if ";" in r else "") for r in wanted))
    dropped: list[str] = []

    def attempt(reqs: list[str]) -> tuple[bool, str]:
        shutil.rmtree(site, ignore_errors=True)
        site.mkdir()
        return _pip(["--target", str(site), "pytest", *reqs])

    ok, log = attempt([own, *wanted])
    if not ok:
        ok, log = attempt([own, *names])
    if not ok:
        if not _pip(["--dry-run", "--target", str(top / "none"), own])[0]:
            own = f"{name}=={version}"
        keep = []
        for r in names:
            (keep if _pip(["--dry-run", "--target", str(top / "none"), r], 120)[0] else dropped).append(r)
        ok, log = attempt([own, *keep])
        if not ok:
            dropped, keep = names, []
            ok, log = attempt([own])
    if not ok:
        return {"error": log[-400:]}
    if megabytes(site) > MAX_ENV_MB:
        return {"error": f"environment larger than {MAX_ENV_MB} MB"}
    out = {"python": str(top / "venv/bin/python"), "dropped": dropped, "versions": sorted(p.name[:-10] for p in site.glob("*.dist-info")),
           "generated": _remove_own_code(name, version, site, repo)}  # fmt: skip
    record.write_text(json.dumps(out))
    return out


def _remove_own_code(name: str, version: str, site: Path, repo: Git) -> dict[str, str]:
    """Delete the released code so that only the checked-out tree can provide it. Returns version files that the
    release has and the tree lacks, by their path in the tree."""
    norm = lambda s: re.sub(r"[-_.]+", "-", s).lower()  # noqa: E731
    info = next(p for p in site.glob("*.dist-info") if norm(p.name[:-10].rsplit("-", 1)[0]) == norm(name))
    tree, generated = set(repo.ls_tree("HEAD")), {}
    dirs = {os.path.dirname(f) for f in tree}
    for line in (info / "RECORD").read_text().splitlines():
        rel = line.rsplit(",", 2)[0].strip('"')
        path = site / rel
        if ".dist-info/" in rel or rel.startswith("..") or not path.is_file() or not path.resolve().is_relative_to(site.resolve()):
            continue
        if re.search(r"(^|/)_*(git_?)?version(_info|_tuple)?_*\.py$", rel):
            for root in ("src/", "lib/", ""):
                if root + rel not in tree and os.path.dirname(root + rel) in dirs - {""}:
                    generated[root + rel] = path.read_text()
                    break
        path.unlink()
        pyc = path.parent / "__pycache__"
        for c in pyc.glob(path.stem + ".*.pyc") if path.suffix == ".py" else ():
            c.unlink()
    for d in sorted((p for p in site.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
        if not any(d.iterdir()):
            d.rmdir()  # an empty directory would act as a namespace package
    return generated


def forget(name: str) -> None:
    """Free the disk space of a project that was dropped."""
    shutil.rmtree(CACHE / "envs" / name, ignore_errors=True)
    shutil.rmtree(CACHE / "repos" / f"{name}.git", ignore_errors=True)
