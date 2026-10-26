import pytest

from jobforge.worker import Worker


@pytest.fixture
def ctx():
    return {"log": [], "outbox": []}


@pytest.fixture
def worker(ctx):
    return Worker(ctx)
