"""knoria_ops json-fields: the JSON fields the active knowledge never profiled (knowledge
from before field profiles), each profiled as an analysis now profiles it through the
deployed worker's source_query, without a re-analysis. A dry run prints what would
change; --prepare makes it a candidate version for a person to promote, and a run again
reads nothing. Knowledge from before paths stepped beyond keys has its JSON columns'
objects read again for a tuple's positions and a text holding JSON, each one found
profiled too. Synthetic: accounts, each row's `attrs` a JSON object of its billing.

Run as an operator runs it: no KNORIA_ variable set and no Settings stubbed; the deployed
API function's configuration is where they come from, and the worker's answers come back
through knoria_ops.invoke, each query first held to the firewall the worker holds it to.
"""

import io
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).parents[2] / "packages" / "core" / "tests"))
import knoria_ops
from test_query_semantics import column, snapshot, table

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    load_snapshot,
    promote_version,
    publish_version,
)
from core.analysis.json_text import JSON_VALUES_PER_COLUMN, json_fields, keys_only
from core.analysis.profile import FEW_VALUES, MAX_VALUE_LENGTH, ROWS_KEY, SAMPLE_ROWS
from core.query.firewall import guard_sql, source_columns

TABLE, BUCKET = "knoria-test", "knoria-artifacts-test"
DAY = "2026-07-01"


def _attrs(i: int) -> dict:
    # `autopay` Maybe is on one row past the sample: only a read of the whole partition
    # sees it. `qty` is numbers written as text; `memo` free text; `tags` a list of no one
    # length; `point` a tuple (two positions); `channel` a JSON object written as text.
    return {
        "autopay": "Maybe" if i == SAMPLE_ROWS + 500 else ("Yes" if i % 3 else "No"),
        "plan": {"tier": "High" if i % 2 else "Low", "fee": i / 2},
        "qty": str(i % 7 + 1),
        "memo": f"call back about invoice {i:05d} before the end of the month",
        "tags": ["a"] if i % 2 else ["a", "b"],
        "point": [i % 4, "north" if i % 2 else "south"],
        "channel": json.dumps({"via": "web" if i % 3 else "app"}),
    }


ROWS = [json.dumps(_attrs(i)) for i in range(SAMPLE_ROWS + 1000)]
# As knowledge from before paths stepped beyond keys knows them: keys only.
FIELDS = [f for f in json_fields(4, 4, ROWS[:4]) if keys_only(f.path)]
KNOWN = snapshot(
    [
        table(
            "dw.accounts",
            [
                column("day", "string", "time", partition_key=True),
                column("account_id", "string", "identifier"),
                column("attrs", "string", "attribute", json_fields=FIELDS),
            ],
            latest_partition={"day": DAY},
        )
    ]
)


def _scalar(text: str, path: list) -> str | None:
    """json_extract_scalar of `path` (as written: a position a number, a text read as JSON
    a mapping): a scalar's text, None for an object or a list."""
    value = json.loads(text)
    for step in path:
        if isinstance(step, dict):
            value = json.loads(value) if isinstance(value, str) else None
        elif isinstance(step, int):
            value = value[step] if isinstance(value, list) and step < len(value) else None
        else:
            value = value.get(step) if isinstance(value, dict) else None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    return json.dumps(value) if isinstance(value, int | float) else None


def _keys(sql: str) -> list[str]:
    keys = re.search(r"MAP\(ARRAY\[(.*?)\], ARRAY", sql).group(1)
    return [k.strip("'") for k in keys.split(", ")]


def _counted(rows: list[str], key: str) -> Counter:
    path = json.loads(key)[1:]
    values = (_scalar(r, path) for r in rows)
    return Counter(v for v in values if v is not None and 1 <= len(v) <= MAX_VALUE_LENGTH)


def _packed(counts) -> str:
    return "\x01".join(f"{v}\x02{c}" for v, c in counts)


def answer(sql: str) -> dict:
    """What the worker's source_query answers, over ROWS (the pinned partition): the
    count, a profile of the sample (its first SAMPLE_ROWS rows), or a read of the whole."""
    assert f"\"day\" = '{DAY}'" in sql  # the partition the version was analysed on
    if sql.startswith("SELECT count(*)"):
        return {"columns": ["_col0"], "rows": [[str(len(ROWS))]], "scanned_bytes": 10}
    if "count_if(substr(ltrim(v), 1, 1) = '{')" in sql:  # json_sample_sql: objects whole
        sample = [["attrs", str(SAMPLE_ROWS), str(SAMPLE_ROWS), v] for v in ROWS[:40]]
        assert len(sample) <= JSON_VALUES_PER_COLUMN
        return {"columns": ["k", "n", "o", "v"], "rows": sample, "scanned_bytes": 3000}
    if f" LIMIT {SAMPLE_ROWS})" in sql:  # reads_profile_sql: a sample
        sample = ROWS[:SAMPLE_ROWS]
        rows = [[ROWS_KEY, "1", str(len(sample)), f"1\x02{len(sample)}", ""]]
        for key in _keys(sql)[1:]:
            if counts := _counted(sample, key):
                listed = sorted(counts.items())[:250]
                frequent = counts.most_common(5)
                rows.append(
                    [
                        key,
                        str(len(counts)),
                        str(sum(counts.values())),
                        _packed(listed),
                        _packed(frequent),
                    ]
                )
        return {"columns": ["k", "d", "n", "vals", "frequent"], "rows": rows, "scanned_bytes": 4000}
    rows = [
        [key, value, str(count)]
        for key in _keys(sql)
        if len(counts := _counted(ROWS, key)) <= FEW_VALUES
        for value, count in counts.items()
    ]
    return {"columns": ["k", "v", "c"], "rows": rows, "scanned_bytes": 6000}


class Lambdas:
    """The deployed functions: the API's configuration, and the worker invoked."""

    def __init__(self, store):
        self.store, self.asked, self.answer = store, [], answer

    def get_function_configuration(self, FunctionName):
        assert FunctionName == "fn-ApiFunction"
        variables = {
            "KNORIA_TABLE_NAME": TABLE,
            "KNORIA_ARTIFACT_BUCKET": BUCKET,
            "KNORIA_COGNITO_REGION": "ap-northeast-2",
            "KNORIA_COGNITO_USER_POOL_ID": "ap-northeast-2_test",
            "KNORIA_COGNITO_CLIENT_ID": "client",
        }
        return {"Environment": {"Variables": variables}}

    def invoke(self, FunctionName, Payload):
        assert FunctionName == "fn-OperatorWorker"
        event = json.loads(Payload)
        assert event["action"] == "source_query" and event["source_id"] == "s"
        # The worker's own check: one source's tables, only the columns its knowledge holds.
        active = load_snapshot(self.store.artifacts, self.store.knowledge.active("p"))
        guard_sql(event["sql"], source_columns(active, "s"))
        self.asked.append(event)
        return {"Payload": io.BytesIO(json.dumps(self.answer(event["sql"])).encode())}


@pytest.fixture
def deployed(monkeypatch):
    from application.settings import get_settings

    for name in [n for n in os.environ if n.startswith("KNORIA_")]:
        monkeypatch.delenv(name)
    get_settings.cache_clear()
    store = type("Store", (), {})()
    store.knowledge, store.artifacts = InMemoryKnowledgeRepository(), InMemoryArtifactStore()
    publish_version(
        store.artifacts,
        store.knowledge,
        KNOWN,
        origin="analysis",
        applied="automatic",
        replaces=None,
    )
    lambdas = Lambdas(store)
    store.lambdas = lambdas

    def opened(service, **_):
        assert service == "lambda"
        return lambdas

    monkeypatch.setattr(knoria_ops.boto3, "client", opened)
    monkeypatch.setattr(knoria_ops, "deployed_function", lambda prefix: f"fn-{prefix}")

    def repository(name):
        assert name == TABLE  # as the deployed API's configuration names it
        return store.knowledge

    def artifacts(bucket):
        assert bucket == BUCKET
        return store.artifacts

    monkeypatch.setattr(
        "adapters.persistence.knowledge_store.DynamoKnowledgeRepository", repository
    )
    monkeypatch.setattr("adapters.persistence.artifacts.S3ArtifactStore", artifacts)
    yield store
    for name in [n for n in os.environ if n.startswith("KNORIA_")]:
        del os.environ[name]  # load_deployed_settings set them
    get_settings.cache_clear()


def _run(monkeypatch, *argv: str) -> None:
    monkeypatch.setattr(sys, "argv", ["knoria_ops.py", "json-fields", "p", *argv])
    knoria_ops.main()


def _fields(store, version: int) -> dict:
    found = next(v for v in store.knowledge.list("p") if v.version == version)
    [attrs] = [c for c in load_snapshot(store.artifacts, found).tables[0].columns if c.json_fields]
    return {f.name: f for f in attrs.json_fields}


def test_a_dry_run_profiles_each_field_through_the_worker_and_writes_nothing(
    deployed, monkeypatch, capsys
):
    _run(monkeypatch)
    said = capsys.readouterr().out
    asked = deployed.lambdas.asked
    # The count, the objects read whole again, one profile of the sample, and the
    # few-valued fields read whole.
    assert len(asked) == 4 and all(a["max_scanned_bytes"] <= 2 * 1024**3 for a in asked)
    assert not any('"tags"' in a["sql"] for a in asked)  # a list is no value
    assert "v1: 9 field(s) change, 0 not read" in said
    assert "dw.accounts attrs: its objects read for lists' positions" in said
    assert "attrs.autopay: every value listed, 3 (Yes, No, Maybe)" in said
    assert "attrs.qty: every value listed, 7" in said and "numbers written as text" in said
    assert "attrs.plan.fee: not every value listed" in said
    assert "attrs.memo: not every value listed" in said
    # Beyond keys: a tuple's two positions and a text holding JSON, each profiled; a list
    # of no one length has none.
    assert "attrs.point[0]: every value listed, 4 (0, 1, 2, 3) (new: a number field" in said
    assert "attrs.point[1]: every value listed, 2 (north, south) (new: a text field" in said
    assert "attrs.channel->via: every value listed, 2 (web, app) (new: a text field" in said
    assert "tags[" not in said
    assert "dry run: nothing written" in said
    assert [v.version for v in deployed.knowledge.list("p")] == [1]


def test_prepared_the_fields_wait_as_a_candidate_and_a_run_again_reads_nothing(
    deployed, monkeypatch, capsys
):
    _run(monkeypatch, "--prepare")
    said = capsys.readouterr().out
    assert "candidate v2 made from v1, not active" in said
    assert "knoria_ops promote p 2 --reason" in said
    [_, candidate] = sorted(deployed.knowledge.list("p"), key=lambda v: v.version)
    assert candidate.status == "candidate" and candidate.base_version == 1
    assert candidate.origin.startswith("json-fields:")
    assert deployed.knowledge.active("p").version == 1
    fields = _fields(deployed, 2)
    assert fields["autopay"].values_complete and fields["autopay"].values == ["Yes", "No", "Maybe"]
    assert fields["qty"].numeric_text and fields["qty"].reads_number
    assert fields["plan.tier"].values_complete and set(fields["plan.tier"].values) == {
        "High",
        "Low",
    }
    assert fields["plan.fee"].values_complete is False and not fields["plan.fee"].numeric_text
    assert fields["tags"] == _fields(deployed, 1)["tags"]
    assert fields["point[0]"].path == ["point", 0] and fields["point[0]"].values_complete
    assert fields["channel->via"].values == ["web", "app"]
    # Every sampled row holds a value of each field; a list is none, and is not measured.
    assert {n: f.empty_share for n, f in fields.items()} == {
        n: None if f.kind == "array" else 0.0 for n, f in fields.items()
    }
    [attrs] = [
        c
        for v in deployed.knowledge.list("p")
        if v.version == 2
        for c in load_snapshot(deployed.artifacts, v).tables[0].columns
        if c.json_fields
    ]
    assert attrs.json_beyond_keys_read
    # Only the JSON fields changed: the rest of the knowledge is the active version's.
    before, after = (
        load_snapshot(deployed.artifacts, v)
        for v in sorted(deployed.knowledge.list("p"), key=lambda v: v.version)
    )
    strip = {"version": True, "created_at": True}
    assert before.model_dump(mode="json", exclude=strip | {"tables": True}) == after.model_dump(
        mode="json", exclude=strip | {"tables": True}
    )
    # Again while it waits: the same candidate, nothing read, nothing made.
    deployed.lambdas.asked.clear()
    _run(monkeypatch, "--prepare")
    said = capsys.readouterr().out
    assert "candidate v2 made from v1 waits; nothing read" in said
    assert "attrs.autopay: every value listed, 3" in said
    assert deployed.lambdas.asked == [] and len(deployed.knowledge.list("p")) == 2
    # Promoted, every field is profiled: a run again has nothing to measure.
    promote_version(deployed.artifacts, deployed.knowledge, "p", 2, by="d5", reason="fields")
    _run(monkeypatch, "--prepare")
    assert "v2: every JSON field is profiled; nothing to measure" in capsys.readouterr().out
    assert deployed.lambdas.asked == [] and len(deployed.knowledge.list("p")) == 2


def test_past_the_budget_no_field_is_read_and_nothing_is_prepared(deployed, monkeypatch, capsys):
    _run(monkeypatch, "--prepare", "--budget-gib", "0.000000001")  # about one byte
    said = capsys.readouterr().out
    # The count spent it: no profile query was sent.
    assert len(deployed.lambdas.asked) == 1 and "0 field(s) change, 7 not read" in said
    assert "not read: dw.accounts attrs.autopay" in said
    assert "not read: dw.accounts attrs: its objects not read again" in said
    assert len(deployed.knowledge.list("p")) == 1


def test_a_result_the_worker_cut_short_leaves_its_fields_unread(deployed, monkeypatch, capsys):
    deployed.lambdas.answer = lambda sql: {**answer(sql), "truncated": " LIMIT " in sql}
    _run(monkeypatch)
    said = capsys.readouterr().out
    assert "0 field(s) change, 7 not read" in said and "dry run" in said


def test_a_refresh_that_changes_more_than_json_fields_is_refused():
    from application.knowledge.json_field_refresh import measure, prepare, unexpected
    from application.knowledge.knowledge_store import DecisionRefused
    from core.analysis.profile import TableProfile

    def nothing(found, pin, columns, sought):
        return TableProfile(database=found.database, table=found.name, status="profiled")

    relabelled = KNOWN.model_copy(
        update={"tables": [KNOWN.tables[0].model_copy(update={"label": "other"})]}
    )
    assert unexpected(KNOWN, relabelled) == ["tables"]
    assert unexpected(KNOWN, KNOWN) == []
    refresh = measure(KNOWN, nothing, source_revision=0)
    assert refresh.changes == [] and refresh.sought == [] and len(refresh.unread) == 7
    store, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    with pytest.raises(DecisionRefused, match="nothing to prepare"):
        prepare(store, versions, refresh)
    refresh.unexpected = ["tables"]
    with pytest.raises(DecisionRefused, match="more than JSON fields: tables"):
        prepare(store, versions, refresh)
