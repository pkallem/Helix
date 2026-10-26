from jobforge.cron import enqueue_due, entries
from jobforge.worker import resolve


def test_every_line_of_the_crontab_can_run():
    assert all(callable(resolve(task)) for _, task in entries())


def test_a_day_leaves_the_outbox_empty(worker, ctx):
    for hour in range(24):
        enqueue_due(worker, hour)
    worker.run_all()
    assert ctx["outbox"] == [] and worker.failed == []
