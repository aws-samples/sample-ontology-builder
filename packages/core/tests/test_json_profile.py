"""A profile of a table knows the fields of a text column holding JSON objects: read from
a sample of its values whole (profile.json_sample_sql), after its own profile, and left as
text when that read fails (test_json_fields reads the fields themselves)."""

import json
import re

from test_profile import JSON_SAMPLE, SALES, TARGET, FakeAthena, budget_of, session  # noqa: F401

from adapters.warehouse.profile import profile_table
from core.analysis.athena import QueryFailed, QueryResult

VALUES = [
    json.dumps({"autopay": "Yes", "plan": {"tier": "High", "fee": 12.5}}),
    json.dumps({"autopay": "No", "plan": {"tier": "Low", "fee": 3}}),
]


class JsonAthena(FakeAthena):
    """FakeAthena whose `memo` holds JSON objects past the profile's value length."""

    def __init__(self, fail=False):
        super().__init__()
        self.fail = fail
        self.json_reads: list[str] = []

    def __call__(self, session, target, sql):  # noqa: F811
        if JSON_SAMPLE in sql:
            self.json_reads.append(sql)
            if self.fail:
                raise QueryFailed("HIVE_BAD_DATA", scanned_bytes=7)
            asked = re.search(r"MAP\(ARRAY\[(.*?)\], ARRAY", sql).group(1)
            # `guid`'s values were listed for every sampled row, none an object: not asked.
            assert [k.strip("'") for k in asked.split(", ")] == ["memo"]
            rows = [["memo", "4", "4", v] for v in VALUES]
            return QueryResult(["k", "n", "o", "v"], rows, 50)
        return super().__call__(session, target, sql)


def plain_scan(session):  # noqa: F811
    return profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=FakeAthena())


def test_a_profile_knows_the_fields_of_a_json_column(session):  # noqa: F811
    athena = JsonAthena()
    meter, left = budget_of(10**9)
    profile = profile_table(session, TARGET, SALES, meter, query=athena)
    by_name = {c.name: c for c in profile.columns}
    assert len(athena.json_reads) == 1
    assert [f.name for f in by_name["memo"].json_fields][:3] == ["autopay", "plan.tier", "plan.fee"]
    assert by_name["guid"].json_fields == []
    without = plain_scan(session)
    assert profile.scanned_bytes == without.scanned_bytes + 50
    assert left[0] == 10**9 - profile.scanned_bytes


def test_a_failed_json_sample_leaves_the_columns_text_and_counts_its_scan(session):  # noqa: F811
    athena = JsonAthena(fail=True)
    profile = profile_table(session, TARGET, SALES, budget_of(10**9)[0], query=athena)
    assert athena.json_reads and all(not c.json_fields for c in profile.columns)
    without = plain_scan(session)
    assert profile.status == without.status  # `broken`'s (FakeAthena's), not the JSON read
    assert profile.scanned_bytes == without.scanned_bytes + 7


# --- the catalog, the SQL it reads, the firewall ---------------------------------------
