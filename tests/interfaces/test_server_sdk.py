import inspect
import json
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import httpx
import pytest

from helix.core.models import Evidence, MemoryEntry, TxState
from helix.sdk import HttpClient, LocalClient, HelixError
from helix.server.app import create_app


def test_clients_share_one_interface():
    def api(cls):
        return {n: str(inspect.signature(f)) for n, f in vars(cls).items() if callable(f) and n[0] != "_"}

    local, http = api(LocalClient), api(HttpClient)
    for only_local in ("last_seq", "transaction_for", "use_test_policy", "record_coverage", "snapshot",
                       "witness_terms", "check_witnesses"):
        local.pop(only_local)
    assert local == http


def test_every_contract_route_exists(local):
    text = (__import__("pathlib").Path(__file__).parents[2] / "docs" / "CONTRACTS.md").read_text()
    paths = {p.replace("{tx_id}", "{id}").replace("{conflict_id}", "{id}").replace("{memory_id}", "{id}")
             .replace("{notification_id}", "{id}") for p in create_app(client=local).openapi()["paths"]}
    rows = [r.split("|")[1] for r in text.split("## REST")[1].split("##")[0].splitlines() if r.startswith("| GET")
            or r.startswith("| POST")]
    assert len(rows) > 20
    for row in rows:
        base = ""
        for word in row.replace(",", " ").split():
            if word.startswith("/"):
                base = base or word
                assert any(f"/api{w}" in paths for w in (word, base.rsplit("/", 1)[0] + word)), word


@pytest.mark.parametrize("kind", ["local", "http"])
def test_same_behaviour_in_process_and_over_http(kind, request, repo):
    c = request.getfixturevalue(kind)
    assert c.health().root == str(repo) and len(c.health().head) == 40
    assert c.repo().nodes["function"] == 3

    g = c.graph()
    assert {n.id for n in g.nodes} == {"a.py", "b.py", "package:requests"}
    calls = next(e for e in g.edges if e.kind.value == "calls")
    assert (calls.src, calls.dst, calls.attrs["count"], calls.confidence) == ("b.py", "a.py", 2, 0.9)
    assert c.graph(level="symbol", focus="a.py::price", limit=2).truncated
    assert c.symbol("a.py::price").tests and [i.symbol_id for i in c.impact(["a.py::price"])]

    a = c.register("alice", "one", intended_writes=["a.py::price"], create_worktree=False)
    b = c.register("bob", "two", intended_writes=["a.py::price"], depends_on=[a.id], create_worktree=False)
    d = c.transaction(a.id)
    assert d.conflicts[0].tx_a == b.id and d.notifications[0].severity == "critical"
    assert c.conflict(d.conflicts[0].id).risk == 0.8
    assert c.acknowledge(d.notifications[0].id).status == "acknowledged"
    assert c.acknowledge("ntf_withdrawn").status == "already_resolved"
    assert c.notifications(a.id) == [] and len(c.notifications(unacknowledged_only=False)) == 1
    assert c.propose(a.id).state.value == "needs_revision"
    assert c.verify([a.id, b.id]).regressions == ["t::x"] and len(c.reports()) == 1
    assert c.lookup("price", tx_id=a.id) == c.lookup("price", limit=100) == "price in HEAD"  # a has no worktree
    assert c.waiting_for(a.id) == [t.id for t in c.transactions(active_only=True) if t.id != a.id] != []
    assert c.digest(a.id, sync=False) == c.digest(a.id)
    for call in (lambda: c.lookup("x", tx_id="tx_no"), lambda: c.digest("tx_no")):
        with pytest.raises(HelixError) as e:
            call()
        assert e.value.status == 404
    assert request.getfixturevalue("local").ws.manager.digested == [(a.id, False), (a.id, True)]

    plan, manager = c.schedule(), request.getfixturevalue("local").ws.manager
    assert len(plan.tasks) == 2 and not hasattr(manager, "adopted")  # advice changes nothing
    plan.tasks[1].wait_for = [plan.tasks[0].tx_id]
    assert c.adopt_schedule(plan) == plan == manager.adopted
    waits = {o.tx_id: (o.wait_for, o.adopted_at) for o in c.adopted_schedule().orders}
    assert waits == {plan.tasks[0].tx_id: ([], None), plan.tasks[1].tx_id: ([plan.tasks[0].tx_id], None)}
    circular = plan.model_copy(deep=True)
    circular.tasks[0].wait_for = [plan.tasks[1].tx_id]
    for bad, status in ((circular, 400), ({"tasks": []}, 400), ({"tasks": [plan.tasks[0]] * 2}, 400),
                        ({"tasks": [{"tx_id": "tx_no", "wave": 0, "mode": "optimistic"}]}, 404)):
        with pytest.raises(HelixError) as e:
            c.adopt_schedule(bad)
        assert e.value.status == status
    assert c.abort(b.id, "no").decision_reason == "no" and len(c.transactions(active_only=True)) == 1

    with pytest.raises(HelixError) as e:
        c.adopt_schedule(plan)
    assert e.value.status == 409  # b was aborted since the plan was made

    # the trunk moved under an approval: the request succeeds, the commit does not happen
    manager.commit = lambda tx_id, branch=None: manager._set(tx_id, state=TxState.NEEDS_REVISION, decision_reason="trunk moved")
    r = c.commit(a.id)
    del manager.commit
    assert not r.committed and r.message == "not committed: needs_revision. trunk moved"

    m = c.add_memory(MemoryEntry(kind="fix", title="t", body="b", evidence=[Evidence(kind="commit", ref="c0")]))
    assert c.memory()[0].id == m.id
    c.retire_memory(m.id, "old")
    assert c.memory() == [] and c.context("do it").rendered == "context for do it"

    for call, status in (
        (lambda: c.symbol("nope"), 404), (lambda: c.transaction("tx_no"), 404), (lambda: c.diff("--output=x"), 400),
        (lambda: c.commit(a.id), 400), (lambda: c.acknowledge("no"), 404), (lambda: c.diff("nosuchref"), 400),
        (lambda: c.register("x", "y", depends_on=["tx_no"]), 404), (lambda: c.conflicts("tx_no"), 404),
        (lambda: c.add_memory(dict(kind="fix", title="t", body="b", evidence=[])), 400),
    ):
        with pytest.raises(HelixError) as e:
            call()
        assert e.value.status == status, e.value.detail


def test_rejects_foreign_hosts_and_origins(live):
    host = urlsplit(live).netloc
    body = {"agent_id": "a", "title": "t", "create_worktree": False}

    def status(method="GET", path="/api/health", **headers):
        return httpx.request(method, live + path, headers=headers, json=body if method == "POST" else None).status_code

    assert status() == 200 and status(Host="localhost:1") == 200
    for bad in ("evil.example", "127.0.0.1.evil.example", "localhost@evil.example", ""):
        assert status(Host=bad) == 403, bad
    post = ("POST", "/api/transactions")
    assert status(*post) == 201 and status(*post, Origin=f"http://{host}") == 201
    for origin in ("https://evil.example", "null", "http://127.0.0.1:1", f"https://{host}"):
        assert status(*post, Origin=origin) == 403, origin
    assert status(*post, **{"Sec-Fetch-Site": "cross-site"}) == 403
    assert status(**{"Sec-Fetch-Site": "cross-site"}) == 403
    r = httpx.get(live + "/api/health")
    assert "access-control-allow-origin" not in r.headers and "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_body_limits_and_validation(live):
    url = live + "/api/transactions"
    assert httpx.post(url, content=b"x" * 30_000).status_code == 413

    def chunks():
        for _ in range(30):
            yield b"x" * 1000

    assert httpx.post(url, content=chunks()).status_code == 413
    assert httpx.post(url, json={"agent_id": "a", "title": "t", "write": ["typo"]}).status_code == 422
    assert httpx.get(live + "/api/impact").status_code == 422
    assert httpx.get(live + "/api/nope").json() == {"detail": "no such API route: /api/nope"}


def test_slow_verification_does_not_block_reads(local, live, monkeypatch):
    monkeypatch.setattr(type(local.ws.verifier), "delay", 0.8)
    tx = local.register("a", "t", create_worktree=False)
    with ThreadPoolExecutor(8) as pool, HttpClient(live) as c:
        jobs = [pool.submit(c.verify, [tx.id]) for _ in range(4)]
        time.sleep(0.1)
        t0 = time.monotonic()
        for _ in range(5):
            c.health()
        assert time.monotonic() - t0 < 0.5 and not jobs[0].done()
        assert {j.result().verdict for j in jobs} == {"verified_compatible"}


def test_event_stream_replays_follows_and_resumes(local, live, http):
    local.ws.store.emit("tx.state", "one")
    got, first = [], threading.Event()

    def follow():
        for e in http.stream(stop=lambda: len(got) >= 2):
            got.append(e.ref)
            first.set()

    t = threading.Thread(target=follow, daemon=True)
    t.start()
    assert first.wait(3)
    local.ws.store.emit("tx.state", "two")
    deadline = time.monotonic() + 3
    while len(got) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert got == ["one", "two"]
    local.ws.store.emit("tx.state", "three")
    t.join(3)

    with httpx.stream("GET", live + "/api/events/stream", headers={"Last-Event-ID": "2"}) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        data = next(line for line in r.iter_lines() if line.startswith("data:"))
    assert json.loads(data[5:])["ref"] == "three"
    with httpx.stream("GET", live + "/api/events/stream?after=-1") as r:
        lines = r.iter_lines()
        assert next(x for x in lines if x.startswith("id:")) == "id: 3"


def test_shuts_down_with_a_stream_open(live):
    s = socket.create_connection((urlsplit(live).hostname, urlsplit(live).port))
    s.sendall(b"GET /api/events/stream HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    assert b"200 OK" in s.recv(4096)  # the fixture asserts that shutdown completes


def test_ui_fallback_and_traversal(local, tmp_path):
    from starlette.testclient import TestClient

    ui = tmp_path / "dist"
    (ui / "assets").mkdir(parents=True)
    (ui / "index.html").write_text("<html>app</html>")
    (ui / "assets" / "x.js").write_text("js")
    (tmp_path / "secret").write_text("secret")
    (ui / "link").symlink_to(tmp_path / "secret")
    page = {"accept": "text/html,*/*"}
    with TestClient(create_app(client=local, ui_dir=ui), base_url="http://127.0.0.1") as c:
        assert "app" in c.get("/").text and "app" in c.get("/symbol/src/a.py", headers=page).text
        assert c.get("/assets/x.js").text == "js" and "immutable" in c.get("/assets/x.js").headers["cache-control"]
        assert c.get("/assets/gone.js").status_code == 404
        for path in ("/%2e%2e/secret", "/..%2fsecret", "/link", "//etc/passwd", "/a%00b"):
            assert "secret" not in c.get(path, headers=page).text and "root:" not in c.get(path, headers=page).text
        assert c.get("/api/benchmark").status_code == 200


def test_unreachable_server_is_a_clear_error():
    with pytest.raises(HelixError) as e:
        HttpClient("http://127.0.0.1:9").health()
    assert e.value.status == 503
