from jobforge import tasks
from jobforge.worker import Worker


def test_job_succeeds_at_the_third_try(ctx, monkeypatch):
    def flaky(ctx):
        ctx["n"] = ctx.get("n", 0) + 1
        if ctx["n"] < 3:
            raise OSError("busy")
    monkeypatch.setattr(tasks, "flaky", flaky, raising=False)
    worker = Worker(ctx)
    worker.put("jobforge.tasks:flaky")
    worker.run_all()
    assert ctx["n"] == 3 and worker.failed == []


def test_gives_up(ctx):
    worker = Worker(ctx, max_tries=2)
    worker.put("jobforge.tasks:heartbeat", bogus=1)
    assert [worker.run_once() for _ in range(3)] == [True, True, False]
    assert len(worker.failed) == 1
