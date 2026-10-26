import sys

from .alarms import exceeded
from .readings import read


def overview(path):
    rows = read(path)
    alarms = exceeded(rows)
    return f"{len(rows)} readings, {len(alarms)} above the limit"


if __name__ == "__main__":
    print(overview(sys.argv[1]))
