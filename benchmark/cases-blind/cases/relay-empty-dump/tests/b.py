import json

from relay import Bus
from relay.dump import dump


def test_dump(tmp_path):
    bus = Bus()
    bus.publish("order", {"n": 1}, id="a")
    bus.publish("order", {"n": 2}, id="b")
    assert dump(bus.queue, tmp_path / "left.jsonl") == 2
    assert len(bus.queue) == 0
    lines = (tmp_path / "left.jsonl").read_text().splitlines()
    assert [json.loads(line)["id"] for line in lines] == ["a", "b"]
