from datetime import datetime, timezone

import pytest

from tidewatch.readings import read, record


def test_naive_time_is_refused(tmp_path):
    path = tmp_path / "gauges.log"
    record(path, "HOOK", 1.0, datetime(2025, 3, 1, tzinfo=timezone.utc))
    with pytest.raises(ValueError):
        record(path, "HOOK", 2.0, datetime(2025, 3, 1))
    assert len(list(read(path))) == 1
