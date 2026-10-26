from jobforge.cron import enqueue_due, entries
from jobforge.mail import purge_outbox, send_digest


def test_mail_jobs(ctx):
    send_digest(ctx, to="me@example.com")
    assert ctx["outbox"][0]["to"] == "me@example.com"
    purge_outbox(ctx)
    assert ctx["outbox"] == []


def test_crontab_uses_the_new_module(worker, ctx):
    assert (6, "jobforge.mail:send_digest") in entries()
    enqueue_due(worker, 6)
    worker.run_all()
    assert len(ctx["outbox"]) == 1
