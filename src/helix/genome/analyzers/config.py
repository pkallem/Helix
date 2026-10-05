"""Manifests, containers, CI, environment templates and SQL schemas.

Environment files contribute key names only. A real ``.env`` is never read, even if it is tracked.
"""

from __future__ import annotations

import json
import re
import tomllib

import yaml

from .base import Facts, digest, redact
from .sql import DDL, read, schema_changes

_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_VAR = re.compile(r"\$\{(\w+)(:?[-?+][^}]*)?\}|\$([A-Z_][A-Z0-9_]*)")


def package_id(name: str) -> str:
    return "package:" + re.sub(r"[-_.]+", "-", name).lower() if not name.startswith("@") else "package:" + name


def variant_of(path: str) -> str | None:
    base = path.rsplit("/", 1)[-1]
    low = base.lower()
    if base == "package.json":
        return "package.json"
    if base == "pyproject.toml":
        return "pyproject"
    if re.fullmatch(r"(.*requirements.*|constraints.*)\.(txt|in)", low) or path.endswith(".txt") and "requirements/" in path:
        return "requirements"
    if low == "dockerfile" or low.startswith("dockerfile.") or low.endswith(".dockerfile"):
        return "dockerfile"
    if re.fullmatch(r"(docker-)?compose([.-][\w.-]+)?\.ya?ml", low):
        return "compose"
    if re.search(r"(^|/)\.github/workflows/[^/]+\.ya?ml$", path):
        return "workflow"
    if re.fullmatch(r"\.env[.\-_](example|sample|template|dist|defaults)|(example|sample)\.env|env\.example", low):
        return "envexample"
    if re.fullmatch(r"[tj]sconfig(\.[\w-]+)?\.json", low):
        return "tsconfig"
    if low.endswith(".sql"):
        return "sql"
    if low.endswith(".prisma"):
        return "prisma"
    return None


class ConfigAnalyzer:
    name = "config"
    version = "2"

    def variant(self, path: str) -> str | None:
        return variant_of(path)

    def analyze(self, data: bytes, variant: str) -> Facts:
        text = data.decode("utf-8", "replace")
        b = _Builder(text, variant)
        try:
            getattr(b, "do_" + variant.replace(".", "_"))()
        except (ValueError, yaml.YAMLError, RecursionError) as e:
            b.f.error = f"cannot parse {variant}: {str(e).splitlines()[0][:160] if str(e) else type(e).__name__}"
        b.f.body_hash = digest(*b.residual) if b.residual else digest(re.sub(r"\s+", " ", text))
        return b.f


class _Builder:
    def __init__(self, text: str, variant: str):
        self.text = text
        self.lines = text.split("\n")
        self.f = Facts(language=variant)
        self.residual: list[str] = []  # what the file fingerprint covers; empty means all of it

    def line(self, needle: str, after: int = 0) -> int:
        for i in range(after, len(self.lines)):
            if needle in self.lines[i]:
                return i + 1
        return 1

    def symbol(self, qual: str, name: str, line: int, value: str | None, attrs: dict, end: int | None = None, body: str | None = None) -> None:
        h = digest(body if body is not None else value or "")
        self.f.symbols.append({
            "kind": "build_target", "name": name, "qualname": qual, "start_line": line, "end_line": end or line, "signature": None,
            "fields": {}, "value": redact(name, value), "doc": None, "sig_hash": digest("target", qual), "body_hash": h,
            "is_public": True, "complexity": 0, "attrs": attrs, "sketch": [],
        })  # fmt: skip

    def link(self, src: str, dst: str, kind: str, line: int, **attrs) -> None:
        self.f.links.append([src, dst, kind, line, attrs])

    def package(self, name: str, spec: str, line: int, src: str = "", **attrs) -> None:
        pid = package_id(name)
        self.f.globals.append({"id": pid, "kind": "package", "name": name, "value": spec or None})
        self.link(src, pid, "depends_on", line, version=spec, **attrs)

    def config(self, key: str, line: int, src: str = "", kind: str = "reads_config", **attrs) -> None:
        if re.fullmatch(r"\w+", key):
            self.link(src, "config:" + key, kind, line, **attrs)

    def variables(self, text: str, line: int, src: str) -> None:
        for m in _VAR.finditer(text):
            self.config(m.group(1) or m.group(3), line, src, required=not (m.group(2) or "").lstrip(":").startswith("-"))

    # ---------------------------------------------------------------- manifests

    def do_package_json(self) -> None:
        d = json.loads(self.text)
        if not isinstance(d, dict):
            raise ValueError("not an object")
        self.f.data["package"] = {k: d[k] for k in ("name", "main", "module", "types", "source") if isinstance(d.get(k), str)}
        for sect in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
            start = self.line(f'"{sect}"') - 1
            for name, spec in (d.get(sect) or {}).items() if isinstance(d.get(sect), dict) else ():
                self.package(name, str(spec), self.line(f'"{name}"', start), group=sect)
        start = self.line('"scripts"') - 1
        for name, cmd in (d.get("scripts") or {}).items() if isinstance(d.get("scripts"), dict) else ():
            ln = self.line(json.dumps(name), start)
            self.symbol(f"scripts.{name}", name, ln, str(cmd), {"form": "npm_script"})
            for dep in re.findall(r"(?:npm run|yarn(?: run)?|pnpm(?: run)?)\s+([\w:.-]+)", str(cmd)):
                if dep in d["scripts"] and dep != name:
                    self.link(f"scripts.{name}", f"::scripts.{dep}", "depends_on", ln)
        self.residual = [json.dumps({k: v for k, v in d.items() if k not in ("scripts", "version") and "ependencies" not in k}, sort_keys=True)]

    def requirement(self, spec: str, line: int, **attrs) -> None:
        m = re.match(r"\s*([A-Za-z0-9][\w.-]*)\s*(\[[^\]]*\])?\s*([^;#]*)", spec)
        if m:
            self.package(m.group(1), m.group(3).strip(), line, **attrs)

    def do_pyproject(self) -> None:
        d = tomllib.loads(self.text)
        proj = d.get("project") or {}
        poetry = (d.get("tool") or {}).get("poetry") or {}
        for spec in proj.get("dependencies") or []:
            self.requirement(spec, self.line(spec), group="dependencies")
        groups = {**(proj.get("optional-dependencies") or {}), **(d.get("dependency-groups") or {})}
        for group, specs in groups.items():
            for spec in specs:
                if isinstance(spec, str):
                    self.requirement(spec, self.line(spec), group=group)
        deps = {"dependencies": poetry.get("dependencies") or {}}
        deps.update({g: (v or {}).get("dependencies") or {} for g, v in (poetry.get("group") or {}).items()})
        for group, specs in deps.items():
            for name, spec in specs.items():
                if name != "python":
                    v = spec if isinstance(spec, str) else str(spec.get("version", "")) if isinstance(spec, dict) else ""
                    self.package(name, v, self.line(name), group=group)
        for name, target in {**(proj.get("scripts") or {}), **(poetry.get("scripts") or {})}.items():
            ln = self.line(str(target))
            self.symbol(f"scripts.{name}", name, ln, str(target), {"form": "entry_point"})
            if isinstance(target, str) and re.fullmatch(r"[\w.]+:[\w.]+", target):
                self.f.data.setdefault("entry_points", []).append([f"scripts.{name}", target, ln])
        self.residual = [json.dumps({k: v for k, v in d.items() if k != "project"}, sort_keys=True, default=str),
                         json.dumps({k: v for k, v in proj.items() if "dependencies" not in k and k not in ("scripts", "version")},
                                    sort_keys=True, default=str)]  # fmt: skip

    def do_requirements(self) -> None:
        for i, raw in enumerate(self.lines):
            s = raw.strip()
            if s and not s.startswith(("#", "-")):
                self.requirement(s, i + 1, group="requirements")
        self.residual = ["requirements"]

    def do_tsconfig(self) -> None:
        # JSON with comments and trailing commas; strings are matched first so "//" in them survives
        clean = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m.group(1) or "", self.text, flags=re.S)
        clean = re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda m: m.group(1) or "", clean)
        opts = (json.loads(clean) or {}).get("compilerOptions") or {}
        self.f.data["tsconfig"] = {"baseUrl": opts.get("baseUrl"), "paths": opts.get("paths") or {}}

    # ---------------------------------------------------------------- containers and CI

    def do_dockerfile(self) -> None:
        text = re.sub(r"\\\r?\n", lambda m: " \0", self.text)  # keep line numbers across continuations
        stage, n, line, buf, start = "", -1, 0, [], 1
        attrs: dict = {}

        def close(end: int) -> None:
            if n >= 0:
                self.symbol(f"stage.{stage}", stage, start, attrs.get("image"), dict(attrs), end, "\n".join(buf))

        self.residual = ["dockerfile"]
        for raw in text.split("\n"):
            line += 1
            here = line
            line += raw.count("\0")
            s = " ".join(raw.replace("\0", " ").split())
            if not s or s.startswith("#"):
                continue
            op, _, rest = s.partition(" ")
            op = op.upper()
            if op == "FROM":
                close(here - 1)
                m = re.match(r"(?:--\S+ )*(\S+)(?: as (\S+))?", rest, re.I)
                image, n = m.group(1) if m else rest, n + 1
                stage, start, buf, attrs = (m.group(2) if m and m.group(2) else str(n)), here, [], {"form": "docker_stage", "image": image}
                src = f"stage.{stage}"
                if any(x["qualname"] == f"stage.{image}" for x in self.f.symbols):
                    self.link(src, f"::stage.{image}", "depends_on", here)
                elif "$" not in image and image != "scratch":
                    name, _, tag = image.partition("@")[0].rpartition(":") if ":" in image.rsplit("/", 1)[-1] else (image, "", "")
                    self.f.globals.append({"id": "package:docker:" + name, "kind": "package", "name": name, "value": tag or None})
                    self.link(src, "package:docker:" + name, "depends_on", here, version=tag)
            buf.append(s)
            src = f"stage.{stage}" if n >= 0 else ""
            if op in ("ENV", "ARG"):
                keys = re.findall(r"(\w+)=", rest) or [rest.split(" ")[0]]
                for k in keys:
                    self.config(k, here, src, declares=True)
                buf[-1] = op + " " + digest(rest)  # a changed value is a changed stage, without storing it
            elif op == "EXPOSE":
                attrs.setdefault("ports", []).extend(rest.split())
            elif op in ("COPY", "ADD") and (m := re.search(r"--from=(\S+)", rest)):
                ref = m.group(1)
                if any(x["qualname"] == f"stage.{ref}" for x in self.f.symbols):
                    self.link(src, f"::stage.{ref}", "depends_on", here)
        close(line)

    def yaml(self) -> dict:
        d = yaml.load(self.text, Loader=_Loader)  # noqa: S506 - _Loader is a safe loader
        if d is not None and not isinstance(d, dict):
            raise ValueError("not a mapping")
        return d or {}

    def block(self, key: str, after: int) -> tuple[int, int]:
        """Lines of the mapping entry ``key:`` found after a line, by indentation."""
        pat = re.compile(rf"^(\s*)['\"]?{re.escape(str(key))}['\"]?\s*:")
        for i in range(after, len(self.lines)):
            if m := pat.match(self.lines[i]):
                j = i + 1
                while j < len(self.lines):
                    s = self.lines[j]
                    if s.strip() and not s.lstrip().startswith("#") and len(s) - len(s.lstrip()) <= len(m.group(1)):
                        break
                    j += 1
                while j > i + 1 and not self.lines[j - 1].strip():
                    j -= 1
                return i + 1, j
        return 1, 1

    def env(self, env, src: str, start: int, **attrs) -> None:
        keys = list(env) if isinstance(env, dict) else [str(e).split("=")[0] for e in env] if isinstance(env, list) else []
        for k in keys:
            self.config(str(k), self.line(str(k), start - 1), src, declares=True, **attrs)

    def do_compose(self) -> None:
        d = self.yaml()
        services = d.get("services") if isinstance(d.get("services"), dict) else {}
        top = self.line("services:")
        self.residual = [str(sorted(k for k in d if k != "services"))]
        for name, svc in services.items():
            svc = svc if isinstance(svc, dict) else {}
            start, end = self.block(name, top)
            q = f"services.{name}"
            text = "\n".join(self.lines[start - 1 : end])
            image = svc.get("image") if isinstance(svc.get("image"), str) else None
            self.symbol(q, str(name), start, image, {"form": "compose_service", "ports": [str(p) for p in svc.get("ports") or []][:20]}, end,
                        digest(re.sub(r"\s+", " ", re.sub(r"(?m)(^|\s)#.*$", "", text))))  # fmt: skip
            dep = svc.get("depends_on")
            for other in dep if isinstance(dep, (list, dict)) else []:
                if other in services:
                    self.link(q, f"::services.{other}", "depends_on", self.line(str(other), start))
            self.env(svc.get("environment"), q, start)
            for i in range(start, end + 1):
                self.variables(self.lines[i - 1], i, q)

    def do_workflow(self) -> None:
        d = self.yaml()
        jobs = d.get("jobs") if isinstance(d.get("jobs"), dict) else {}
        top = self.line("jobs:")
        self.residual = [json.dumps({str(k): v for k, v in d.items() if k != "jobs"}, sort_keys=True, default=str)]
        self.env(d.get("env"), "", 1)
        for name, job in jobs.items():
            job = job if isinstance(job, dict) else {}
            start, end = self.block(name, top)
            q = f"jobs.{name}"
            uses = [s["uses"] for s in job.get("steps") or [] if isinstance(s, dict) and isinstance(s.get("uses"), str)]
            self.symbol(q, str(name), start, None, {"form": "ci_job", "uses": uses[:50]}, end, json.dumps(job, sort_keys=True, default=str))
            needs = job.get("needs")
            for n in [needs] if isinstance(needs, str) else needs or []:
                if n in jobs:
                    self.link(q, f"::jobs.{n}", "depends_on", self.line("needs", start))
            self.env(job.get("env"), q, start)
            for s in job.get("steps") or []:
                if isinstance(s, dict):
                    self.env(s.get("env"), q, start)
            for i in range(start, end + 1):
                for scope, key in re.findall(r"\b(secrets|vars|env)\.(\w+)", self.lines[i - 1]):
                    self.config(key, i, q, source=scope)

    def do_envexample(self) -> None:
        keys = []
        for i, raw in enumerate(self.lines):
            if m := re.match(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=", raw):
                keys.append(m.group(1))
                self.config(m.group(1), i + 1, "", declares=True)
        self.residual = ["env", *sorted(keys)]

    # ---------------------------------------------------------------- schemas

    def do_sql(self) -> None:
        line = lambda at: self.text.count("\n", 0, at) + 1  # noqa: E731
        ops = schema_changes(self.text)
        self.f.data["sql"] = [{**{k: v for k, v in o.items() if k != "to"}, "ln": line(at), "end": line(o.get("to", at))} for at, o in ops]
        # queries kept in files, for example for sqlc
        clean = re.sub(r"--[^\n]*|/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), self.text, flags=re.S)
        at = 0
        for part in clean.split(";") if len(clean) < 200_000 else ():
            if not DDL.match(part) and (q := read(part)) and q["tables"]:
                q["tables"] = {n: [line(at + a), w] for n, (a, w) in q["tables"].items()}
                q["columns"] = [[c, n, how, line(at + a), mode, quoted] for c, n, how, a, mode, quoted in q["columns"]]
                self.f.refs.append(["", "sql", list(q["tables"]), line(at + len(part) - len(part.lstrip())), q, ""])
            at += len(part) + 1
        self.residual = [re.sub(r"\s+", " ", clean)]

    def do_prisma(self) -> None:
        text = re.sub(r"//[^\n]*", lambda m: " " * len(m.group()), self.text)
        for m in re.finditer(r"^\s*(model|enum)\s+(\w+)\s*\{(.*?)^\s*\}", text, re.S | re.M):
            fields: dict[str, str] = {}
            for i, row in enumerate(x.strip() for x in m.group(3).split("\n") if x.strip()):
                if not row.startswith("@@"):
                    n, _, ty = row.partition(" ")
                    fields[n] = " ".join(ty.split()) if m.group(1) == "model" else f"#{i}"
            table = re.search(r'@@map\("(\w+)"\)', m.group(3))
            ln = text.count("\n", 0, m.start(1)) + 1
            is_model = m.group(1) == "model"
            t = table.group(1) if table else m.group(2)
            self.f.symbols.append({
                "kind": "db_model" if is_model else "type", "name": m.group(2), "qualname": m.group(2), "start_line": ln,
                "end_line": text.count("\n", 0, m.end()) + 1, "signature": None, "fields": fields, "value": None, "doc": None,
                "sig_hash": digest("prisma", t, sorted(fields.items())), "body_hash": digest(re.findall(r"@@.*", m.group(3))),
                "is_public": True, "complexity": 0, "attrs": {"table": t, "orm": "prisma"} if is_model else {"enum": True}, "sketch": [],
            })  # fmt: skip
            if is_model:
                self.link(m.group(2), "table:" + t.lower(), "uses_model", ln, via="orm")
        for m in re.finditer(r'env\("(\w+)"\)', text):
            self.config(m.group(1), text.count("\n", 0, m.start()) + 1, "", required=True)
        self.residual = [re.sub(r"^\s*(model|enum)\s+\w+\s*\{.*?^\s*\}", "", text, flags=re.S | re.M)]
