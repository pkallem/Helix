import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import fakes  # noqa: E402

from helix.sdk import HttpClient, LocalClient  # noqa: E402
from helix.server.app import create_app  # noqa: E402


@pytest.fixture
def repo(tmp_path):
    return fakes.make_repo(tmp_path / "repo", {"a.py": "def price(): ...\n", "b.py": "x = 1\n"})


@pytest.fixture
def local(repo):
    with LocalClient(workspace=fakes.workspace(repo)) as c:
        yield c


@pytest.fixture
def live(local):
    """The real server on a real port: SSE and header checks behave differently in a test client."""
    import uvicorn

    app = create_app(client=local, poll=0.05, max_body=20_000)
    sock = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=2))
    t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    app.state.closing.set()
    server.should_exit = True
    t.join(5)
    assert not t.is_alive(), "server did not shut down with a stream open"


@pytest.fixture
def http(live):
    with HttpClient(live) as c:
        yield c
