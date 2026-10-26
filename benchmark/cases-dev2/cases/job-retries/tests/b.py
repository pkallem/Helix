from jobforge.worker import Worker


def test_deadline(ctx):
    now = [10]
    worker = Worker(ctx, clock=lambda: now[0])
    worker.put_until(10, "jobforge.tasks:heartbeat")
    worker.put_until(9, "jobforge.tasks:heartbeat")
    worker.put("jobforge.tasks:heartbeat")
    worker.run_all()
    assert ctx["beats"] == 2 and worker.dropped == ["jobforge.tasks:heartbeat"]
