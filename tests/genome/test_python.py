from genome_kit import edge, edges, prov

SHOP = {
    "src/shop/__init__.py": "from .models import Order\nfrom .pricing import total as order_total\n",
    "src/shop/models.py": '''
        from dataclasses import dataclass, field
        from enum import Enum
        from pydantic import BaseModel

        TAX_RATE = 0.2
        LIMITS = {"max": 10, "min": 1}
        API_KEY = "sk-abcdefghijklmnopqrstuv"

        class Status(str, Enum):
            OPEN = "open"
            PAID = "paid"

        @dataclass
        class Order:
            """An order."""
            id: int
            lines: list["Line"] = field(default_factory=list)
            status: Status = Status.OPEN

            def subtotal(self) -> float:
                return sum(x.amount() for x in self.lines)

            @property
            def paid(self) -> bool:
                return self.status == Status.PAID

        class Line(BaseModel):
            price: float
            qty: int = 1

            def amount(self) -> float:
                return self.price * self.qty
        ''',
    "src/shop/pricing.py": '''
        from . import models
        from .models import Order, TAX_RATE as RATE
        import requests

        class PricingError(ValueError): ...

        def total(order: Order, *, discount: float = 0.0) -> float:
            """Total."""
            # comment
            if order.paid:
                raise PricingError("paid")
            return order.subtotal() * (1 + RATE) - discount

        def make():
            return Order(1)

        def go(thing):
            o = make()
            thing.recalculate_everything()
            return o.subtotal(), models.TAX_RATE
        ''',
    "src/shop/service.py": '''
        from shop import Order, order_total

        class Base:
            def audit_log(self): pass
            def hook(self): raise NotImplementedError

        class Service(Base):
            def __init__(self, repo: "Repo", rate=1):
                self.repo = repo
                self.cache = Cache(3)

            def run(self, oid: int):
                self.audit_log()
                o = self.repo.load(oid)
                self.cache.put_order(o)
                with self.repo as r:
                    r.load(1)
                return order_total(o, discount=1.0)

        class Repo:
            def load(self, oid) -> Order: ...
            def __enter__(self): return self
            def recalculate_everything(self): ...

        class Cache:
            def __init__(self, size): self.size = size
            def put_order(self, o): ...
        ''',
}


def test_symbols(repo):
    s = repo.commit(SHOP)
    assert not s.errors
    m = "src/shop/models.py::"
    assert s.nodes[m + "TAX_RATE"].value == "0.2" and s.nodes[m + "TAX_RATE"].kind.value == "variable"
    assert s.nodes[m + "API_KEY"].value == "<redacted>"
    order = s.nodes[m + "Order"]
    assert order.fields == {"id": "int", "lines": 'list["Line"]', "status": "Status"} and order.doc == "An order."
    assert order.attrs["defaults"]["status"] == "Status.OPEN"
    assert s.nodes[m + "Status"].kind.value == "type" and s.nodes[m + "Status"].fields["PAID"] == '"paid"'
    t = s.nodes["src/shop/pricing.py::total"]
    assert t.signature.raises == ["PricingError"] and t.signature.returns == "float" and t.doc == "Total."
    assert [(p.name, p.kind, p.required, p.default) for p in t.signature.params] == [
        ("order", "positional", True, None), ("discount", "keyword", False, "0.0")]  # fmt: skip
    assert s.nodes["src/shop/service.py::Cache"].fields == {"size": ""}
    assert s.nodes["src"].kind.value == "directory"
    edge(s, m + "Order", m + "Order.subtotal", "contains")


def test_resolution(repo):
    s = repo.commit(SHOP)
    P, M, V = "src/shop/pricing.py::", "src/shop/models.py::", "src/shop/service.py::"
    for src, dst, kind in [
        (P + "total", M + "Order.subtotal", "calls"),  # annotated parameter
        (P + "total", M + "Order.paid", "calls"),  # property
        (P + "total", M + "TAX_RATE", "references"),  # aliased import
        (P + "total", M + "Order", "uses_type"),
        (P + "go", M + "Order.subtotal", "calls"),  # inferred return type of make()
        (P + "go", M + "TAX_RATE", "references"),  # through a module
        (M + "Order.subtotal", M + "Line.amount", "calls"),  # element type of a list field
        (V + "Service.run", V + "Base.audit_log", "calls"),  # inherited
        (V + "Service.run", V + "Repo.load", "calls"),  # self.repo typed by the constructor parameter
        (V + "Service.run", V + "Cache.put_order", "calls"),  # self.cache = Cache(...)
        (V + "Service.run", P + "total", "calls"),  # aliased re-export through __init__
        (V + "Service", V + "Base", "inherits"),
        ("src/shop/service.py", M + "Order", "imports"),
        ("src/shop/__init__.py", M + "Order", "exports"),
        ("src/shop/pricing.py", "src/shop/models.py", "imports"),
        (V + "Service.__init__", V + "Cache.__init__", "calls"),
    ]:
        e = edge(s, src, dst, kind)
        assert e.provenance.value == "resolver", (src, dst, e)
    e = edge(s, P + "total", M + "Order.subtotal", "calls")
    line = int(e.evidence.split(":")[1])
    assert "order.subtotal()" in (repo.root / "src/shop/pricing.py").read_text().split("\n")[line - 1]
    call = edge(s, V + "Service.run", P + "total", "calls").attrs["calls"][0]
    assert (call["args"], call["kwargs"]) == (1, ["discount"])
    guess = edge(s, P + "go", V + "Repo.recalculate_everything", "calls")
    assert guess.provenance.value == "heuristic" and guess.confidence < 0.6
    edge(s, "src/shop/pricing.py", "package:requests", "imports")
    assert "members" in edge(s, P + "total", M + "Order", "uses_type").attrs or edges(s, "references", M + "Order.paid", M + "Order")


def test_local_names_do_not_resolve_to_module_symbols(repo):
    s = repo.commit({"a.py": """
        def helper(): ...
        def node(): ...
        def f(helper):
            return helper()
        def g(xs):
            return [node.x for node in xs], (lambda helper: helper())(1)
        def h():
            for helper in range(3):
                helper()
    """})  # fmt: skip
    assert not [e for e in s.edges if e.kind.value in ("calls", "references")]


def test_ambiguity_is_never_resolved(repo):
    s = repo.commit({
        "a.py": "def f(): ...\n", "b.py": "def f(): ...\n",
        "c.py": "try:\n    from a import f\nexcept ImportError:\n    from b import f\n\ndef g():\n    f()\n",
        "d.py": "from a import f\nclass A:\n    def m(self): ...\nclass B:\n    def m(self): ...\ndef g(x):\n    v = A() if x else B()\n    w = A()\n    if x:\n        w = B()\n    w.m()\n",
    })  # fmt: skip
    for dst in ("a.py::f", "b.py::f"):
        e = edge(s, "c.py::g", dst, "calls")
        assert e.provenance.value == "heuristic" and e.confidence < 0.6
    assert {prov(s, "d.py::g", f"d.py::{c}.m", "calls") for c in "AB"} == {"heuristic"}


def test_star_import_all_relative_and_cycles(repo):
    s = repo.commit({
        "p/__init__.py": "from .x import *\nfrom .y import *\n",
        "p/x.py": "from p import y\n__all__ = ['one']\ndef one(): return y.two()\ndef hidden(): ...\n",
        "p/y.py": "from . import x\nfrom .. import nothing\ndef two(): return x.one()\n",
        "p/q/__init__.py": "", "p/q/z.py": "from ..x import one\nfrom ...p import two\ndef go():\n    one(); two()\n",
        "main.py": "from p import one, two\nimport p.q.z as zz, p.y\ndef main():\n    one(); two(); zz.go(); p.y.two()\n",
        "rec.py": "class N:\n    def __init__(self): self.n = self.n.n\n    def f(self): return self.n.n.f()\n",
    })  # fmt: skip
    for dst in ("p/x.py::one", "p/y.py::two", "p/q/z.py::go"):
        assert prov(s, "main.py::main", dst, "calls") == "resolver"
    assert prov(s, "p/q/z.py::go", "p/y.py::two", "calls") == "resolver"
    assert prov(s, "p/x.py::one", "p/y.py::two", "calls") == "resolver"


def test_missing_import_is_reported(repo):
    s = repo.commit({"a.py": "def f(): ...\n", "b.py": "from a import f, gone\nfrom .nope import x\n", "c.py": "import numpy\nfrom a import f\n"})
    assert s.nodes["b.py"].attrs["unresolved_imports"] == [["a", "gone", 1], [".nope", "x", 2]]
    assert "unresolved_imports" not in s.nodes["c.py"].attrs


def test_config_reads(repo):
    s = repo.commit({"a.py": """
        import os
        from os import environ as env, getenv
        from pydantic_settings import BaseSettings
        URL = os.environ["DATABASE_URL"]
        class Settings(BaseSettings):
            model_config = {"env_prefix": "APP_"}
            debug: bool = False
        settings = Settings()
        def f():
            return os.getenv("PORT", "80"), os.environ.get("HOST"), env["X_KEY"], getenv("Y"), settings.debug
    """})  # fmt: skip
    got = {e.dst for e in edges(s, "reads_config", "a.py::f")}
    assert got == {"config:PORT", "config:HOST", "config:X_KEY", "config:Y", "config:APP_DEBUG"}
    edge(s, "a.py::URL", "config:DATABASE_URL", "reads_config")
    assert s.nodes["config:DATABASE_URL"].attrs["required"] and s.nodes["config:PORT"].value == '"80"'


def test_fastapi_flask_endpoints_and_clients(repo):
    s = repo.commit({
        "app/__init__.py": "",
        "app/users.py": """
            from fastapi import APIRouter
            router = APIRouter(prefix="/users")
            @router.get("/{uid}", response_model=int)
            def get_user(uid: int): ...
            @router.post("")
            def create_user(): ...
        """,
        "app/main.py": """
            from fastapi import FastAPI
            from . import users
            def create_app():
                app = FastAPI()
                app.include_router(users.router, prefix="/api")
                @app.get("/health")
                def health(): return {}
                return app
            app = create_app()
        """,
        "app/fl.py": """
            from flask import Flask, Blueprint
            bp = Blueprint("b", __name__, url_prefix="/bp")
            @bp.route("/i/<int:item_id>", methods=["GET", "DELETE"])
            def item(item_id): ...
            flask_app = Flask(__name__)
            flask_app.register_blueprint(bp)
        """,
        "tests/conftest.py": """
            import pytest
            from fastapi.testclient import TestClient
            from app.main import app
            @pytest.fixture
            def client():
                with TestClient(app) as c:
                    yield c
        """,
        "tests/test_api.py": """
            def test_get(client):
                r = client.get(f"/api/users/{1}")
                assert r.status_code == 200
                assert r.json()
            class TestX:
                def test_create(self, client):
                    assert client.post("/api/users")
        """,
        "script.py": "import requests\ndef call(base): return requests.get(f'{base}/health?x=1')\n",
    })  # fmt: skip
    eps = {i for i in s.nodes if i.startswith("endpoint:")}
    assert eps == {"endpoint:GET /api/users/{uid}", "endpoint:POST /api/users", "endpoint:GET /health",
                   "endpoint:GET /bp/i/{item_id}", "endpoint:DELETE /bp/i/{item_id}"}  # fmt: skip
    edge(s, "app/users.py::get_user", "endpoint:GET /api/users/{uid}", "handles")
    edge(s, "app/main.py::create_app.health", "endpoint:GET /health", "handles")
    assert prov(s, "tests/test_api.py::test_get", "endpoint:GET /api/users/{uid}", "requests") == "resolver"
    assert prov(s, "script.py::call", "endpoint:GET /health", "requests") == "heuristic"
    t = s.nodes["tests/test_api.py::test_get"]
    assert t.kind.value == "test" and t.attrs["assertions"] == 2
    edge(s, "tests/test_api.py::test_get", "tests/conftest.py::client", "calls")
    # a change to the handler reaches the test through the endpoint
    assert repo.engine.tests_for(s, ["app/users.py::create_user"]) == ["tests/test_api.py::TestX::test_create"]


def test_db_models(repo):
    s = repo.commit({
        "m.py": """
            from sqlalchemy import Column, Integer, ForeignKey
            from django.db import models
            class User(Base):
                __tablename__ = "users"
                id = Column(Integer, primary_key=True)
                org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"))
            class Post(models.Model):
                title = models.CharField(max_length=10)
            def f(session):
                session.execute("SELECT id FROM orgs WHERE 1=1")
                return session.query(User), User(id=1)
        """,
        "db/001.sql": "CREATE TABLE IF NOT EXISTS orgs (\n id INT PRIMARY KEY, -- c\n price DECIMAL(10, 2) NOT NULL,\n CONSTRAINT x CHECK (id > 0)\n);\n",
        "db/002.sql": 'ALTER TABLE orgs ADD COLUMN name TEXT, DROP COLUMN price;\nCREATE TABLE "tmp" (a INT); DROP TABLE tmp;',
    })  # fmt: skip
    u = s.nodes["m.py::User"]
    assert u.kind.value == "db_model" and u.attrs["table"] == "users" and set(u.fields) == {"id", "org_id"}
    assert s.nodes["m.py::Post"].fields == {"title": "models.CharField(max_length=10)"}
    assert s.nodes["table:orgs"].fields == {"id": "INT PRIMARY KEY", "name": "TEXT"} and "table:tmp" not in s.nodes
    edge(s, "m.py::f", "m.py::User", "uses_model")
    edge(s, "m.py::User", "table:orgs", "references")
    assert prov(s, "m.py::f", "table:orgs", "uses_model") == "resolver"  # the schema is in the repository


def test_overloads_setters_and_conditional_definitions(repo):
    s = repo.commit({"a.py": """
        from typing import overload
        @overload
        def f(x: int) -> int: ...
        @overload
        def f(x: str) -> str: ...
        def f(x): return x
        class A:
            @property
            def p(self) -> int: return 1
            @p.setter
            def p(self, v): self._p = v
        if True:
            def g(): return 1
        else:
            def g(): return 2
    """})  # fmt: skip
    assert s.nodes["a.py::f"].attrs["definitions"] == 3
    assert s.nodes["a.py::A.p"].attrs["property"] and s.nodes["a.py::A.p"].signature.returns == "int"
    b = repo.work({"a.py": (repo.root / "a.py").read_text().replace("return 1\nelse", "return 3\nelse")})
    assert [(c.kind.value, c.symbol_id) for c in repo.engine.diff(s, b).changes] == [("body", "a.py::g")]


def test_abstract_call_reaches_overrides_as_heuristic(repo):
    s = repo.commit({"a.py": """
        class P:
            def go(self): raise NotImplementedError
        class Q(P):
            def go(self): return 1
        def run(p: P):
            p.go()
    """})  # fmt: skip
    assert prov(s, "a.py::run", "a.py::P.go", "calls") == "heuristic"
    assert prov(s, "a.py::run", "a.py::Q.go", "calls") == "heuristic"
