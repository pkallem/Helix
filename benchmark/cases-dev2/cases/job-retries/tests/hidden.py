from itertools import count

from jobforge.worker import Worker


def test_retries_end_at_the_deadline(ctx):
    worker = Worker(ctx, clock=count(1).__next__, max_tries=5)
    worker.put_until(2, "jobforge.tasks:heartbeat", bogus=1)
    worker.run_all()
    assert worker.dropped == ["jobforge.tasks:heartbeat"] and worker.failed == []


def test_retries_before_the_deadline(ctx):
    worker = Worker(ctx, clock=lambda: 1, max_tries=2)
    worker.put_until(2, "jobforge.tasks:heartbeat", bogus=1)
    worker.run_all()
    assert worker.dropped == [] and len(worker.failed) == 1
