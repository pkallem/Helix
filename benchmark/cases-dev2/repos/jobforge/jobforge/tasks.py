"""The jobs. Each takes the context dictionary, plus the arguments it was queued with."""


def rotate_log(ctx):
    ctx["old_log"] = ctx["log"][:]
    ctx["log"].clear()


def heartbeat(ctx):
    ctx["beats"] = ctx.get("beats", 0) + 1


# mail

def send_digest(ctx, to="team@example.com"):
    ctx["outbox"].append({"to": to, "subject": "Digest", "sent": True})


def purge_outbox(ctx):
    ctx["outbox"][:] = [m for m in ctx["outbox"] if not m["sent"]]
