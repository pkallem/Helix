from pathlib import Path

CRONTAB = Path(__file__).with_name("crontab.txt")


def entries(text=None):
    """(hour, task) for every line of the crontab."""
    out = []
    for line in (CRONTAB.read_text() if text is None else text).splitlines():
        line = line.partition("#")[0].strip()
        if line:
            hour, task = line.split()
            out.append((int(hour), task))
    return out


def enqueue_due(worker, hour):
    for at, task in entries():
        if at == hour:
            worker.put(task)
