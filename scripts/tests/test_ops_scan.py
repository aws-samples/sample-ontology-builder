"""knoria_ops reads a DynamoDB scan to its last page: one call reads one page, and the
sources listing missed a project's source past the first (2026-10-04)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    from knoria_ops import scan_all
finally:
    sys.path.pop(0)


class TwoPages:
    def __init__(self):
        self.asked = []

    def scan(self, **scan):
        self.asked.append(scan)
        if "ExclusiveStartKey" not in scan:
            return {"Items": [{"PK": "PROJECT#a"}], "LastEvaluatedKey": {"PK": "PROJECT#a"}}
        return {"Items": [{"PK": "PROJECT#b"}]}


def test_every_page_of_a_scan_is_read_with_the_same_filter():
    table = TwoPages()
    assert scan_all(table, FilterExpression="f") == [{"PK": "PROJECT#a"}, {"PK": "PROJECT#b"}]
    assert table.asked == [
        {"FilterExpression": "f"},
        {"FilterExpression": "f", "ExclusiveStartKey": {"PK": "PROJECT#a"}},
    ]
