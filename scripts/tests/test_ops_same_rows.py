"""knoria_ops same-rows: which of the relationships between two tables of the active
knowledge reach one row from every row (core/knowledge/same_rows.py), read through the
deployed worker's source_query, without a re-analysis. A dry run prints how each two tables
ended; --apply makes the knowledge so read a candidate version and has the worker promote it.
Synthetic: invoices, their buyers who also pay them, and the customers' regions.

Run as an operator runs it: no KNORIA_ variable set and no Settings stubbed; the deployed
API function's configuration is where they come from, and the worker's answers come back
through knoria_ops.invoke, each query first held to the firewall the worker holds it to.
"""

import io
import json
import os
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).parents[2] / "packages" / "core" / "tests"))
import knoria_ops
from test_same_rows import (
    CUSTOMER,
    INVOICE,
    PARCEL,
    PAYER,
    by,
    held_by_files,
    joined,
    measured,
    parcels,
    refused,
    rows_of,
    world,
)

import application.knowledge.same_rows_refresh as refresh
from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import (
    DecisionRefused,
    InMemoryKnowledgeRepository,
    load_snapshot,
    promote_version,
    publish_version,
)
from core.knowledge.model import NameCollision
from core.knowledge.same_rows import VERSION, never_read
from core.query.firewall import guard_sql, source_columns
from core.query.plan import compile_plan

TABLE, BUCKET = "knoria-test", "knoria-artifacts-test"
SAME = f"{INVOICE} -> {CUSTOMER}: 2 relationships, same (60 rows)"


class Lambdas:
    """The deployed functions: the API's configuration, and the worker invoked."""

    def __init__(self, store, rows):
        self.store, self.rows, self.asked, self.refuses = store, rows, [], ""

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
        self.asked.append(event)
        answer = {"source_query": self.query, "promote_version": self.promote}[event["action"]]
        return {"Payload": io.BytesIO(json.dumps(answer(event)).encode())}

    def query(self, event):
        # The worker's own check: one source's tables, only the columns its knowledge holds.
        active = load_snapshot(self.store.artifacts, self.store.knowledge.active("p"))
        assert event["source_id"] == "s" and event["max_scanned_bytes"] <= 2 * 1024**3
        guard_sql(event["sql"], source_columns(active, "s"))
        columns, rows = rows_of(active, self.rows, event["sql"])
        return {"columns": columns, "rows": rows, "scanned_bytes": 10, "truncated": False}

    def promote(self, event):
        if self.refuses:
            return {"refused": self.refuses}
        made = promote_version(
            self.store.artifacts, self.store.knowledge, "p", event["version"],
            by=event["by"], reason=event["reason"],
        )  # fmt: skip
        return {"version": made.version}

    @property
    def queries(self):
        return [e for e in self.asked if e["action"] == "source_query"]


@pytest.fixture
def deployed(monkeypatch):
    from application.settings import get_settings

    for name in [n for n in os.environ if n.startswith("KNORIA_")]:
        monkeypatch.delenv(name)
    get_settings.cache_clear()
    store = type("Store", (), {})()
    store.knowledge, store.artifacts = InMemoryKnowledgeRepository(), InMemoryArtifactStore()
    known, rows = world()
    publish_version(
        store.artifacts, store.knowledge, held_by_files(known),
        origin="analysis", applied="automatic", replaces=None,
    )  # fmt: skip
    store.lambdas = Lambdas(store, rows)
    store.active = lambda: load_snapshot(store.artifacts, store.knowledge.active("p"))
    monkeypatch.setattr(knoria_ops.boto3, "client", lambda service, **_: store.lambdas)
    monkeypatch.setattr(knoria_ops, "deployed_function", lambda prefix: f"fn-{prefix}")
    monkeypatch.setattr(
        "adapters.persistence.knowledge_store.DynamoKnowledgeRepository",
        {TABLE: store.knowledge}.__getitem__,
    )
    monkeypatch.setattr(
        "adapters.persistence.artifacts.S3ArtifactStore", {BUCKET: store.artifacts}.__getitem__
    )
    yield store
    for name in [n for n in os.environ if n.startswith("KNORIA_")]:
        del os.environ[name]  # load_deployed_settings set them
    get_settings.cache_clear()


@pytest.fixture
def run(monkeypatch, capsys):
    def ran(*argv: str) -> str:
        monkeypatch.setattr(sys, "argv", ["knoria_ops.py", "same-rows", "p", *argv])
        knoria_ops.main()
        return capsys.readouterr().out

    return ran


def test_a_dry_run_reads_them_through_the_worker_and_writes_nothing(deployed, run):
    said = run()
    assert SAME in said and "dry run: nothing written" in said
    assert "v1: 1 pair(s) of tables" in said
    assert len(deployed.lambdas.asked) == len(deployed.lambdas.queries) == 1
    assert [v.version for v in deployed.knowledge.list("p")] == [1]


def test_applied_the_version_knows_them_and_a_run_again_changes_nothing(deployed, run):
    before = deployed.active()
    assert refused(before, by()) == "path.ambiguous" and never_read(before)
    said = run("--apply", "--by", "someone")
    assert SAME in said and "candidate v2 made from v1" in said
    active, after = deployed.knowledge.active("p"), deployed.active()
    assert (active.version, active.base_version, active.decisions[-1].by) == (2, 1, "someone")
    assert active.origin.startswith("same-rows:")
    [fact] = after.same_rows
    # The files an analysis listed may have changed since: the next one reads them again.
    assert (fact.table, fact.other_table, fact.rows, fact.held) == (INVOICE, CUSTOMER, 60, "")
    assert (after.same_rows_read, never_read(after)) == ({"s": VERSION}, {})
    assert "join.same_rows" in {n.code for n in compile_plan(after, by()).notes}
    changed = {"version", "created_at", "same_rows", "same_rows_read"}
    assert before.model_dump(exclude=changed) == after.model_dump(exclude=changed)
    assert "nothing to apply" in run("--apply")
    assert deployed.knowledge.active("p").version == 2


def held_as(deployed, **fields):
    """The active version as an earlier release published it: `fields` as it derived them."""
    version = deployed.knowledge.active("p")
    known = deployed.active().model_copy(update=fields)
    deployed.artifacts.put_json(version.snapshot_key, known.model_dump_json())
    return known


def test_what_a_publish_derives_by_the_rules_of_today_is_not_held_against_it(deployed, run):
    """The words several metrics are named by follow from the metrics, and are found again for
    every version: one published by earlier rules held a word that names one figure now, and the
    relationships of its tables were left unread for it."""
    held_as(deployed, name_collisions=[NameCollision(word="total", metrics=["m1", "m2"])])
    said = run()
    assert "name_collisions: 1 held, 0 derived from it now, as by any publish" in said
    assert "dry run: nothing written" in said
    assert "candidate v2 made from v1" in run("--apply")
    after = deployed.active()
    assert (after.version, len(after.same_rows), after.name_collisions) == (2, 1, [])
    # Derived as they are now, there is nothing of the sort to say.
    deployed.lambdas.rows[INVOICE][7] = ("i7", "c7", "c8", "k7", 7)
    assert "derived from it now" not in run()


@pytest.mark.parametrize("whose", ["the reading", "the publish"])
def test_anything_else_that_would_change_is_refused_and_nothing_is_written(
    deployed, run, monkeypatch, whose
):
    if whose == "the reading":
        measure = refresh.measure

        def more(snapshot, *rest):
            read, made = measure(snapshot, *rest)
            return read.model_copy(update={"language": "ja"}), made

        monkeypatch.setattr(refresh, "measure", more)
    else:
        publish_it = refresh.prepare_snapshot
        monkeypatch.setattr(
            refresh,
            "prepare_snapshot",
            lambda s, was: publish_it(s, was).model_copy(update={"language": "ja"}),
        )
    with pytest.raises(DecisionRefused, match=r"changes more than they are: language\."):
        run("--apply")
    assert [v.version for v in deployed.knowledge.list("p")] == [1]


def test_relationships_that_part_are_asked_about_still_and_known_to_have_been_read(deployed, run):
    deployed.lambdas.rows[INVOICE][7] = ("i7", "c7", "c8", "k7", 7)
    said = run("--apply")
    assert f"{INVOICE} -> {CUSTOMER}: 2 relationships, apart (60 rows)" in said
    assert (deployed.active().same_rows, never_read(deployed.active())) == ([], {})
    assert refused(deployed.active(), by()) == "path.ambiguous"


def test_a_candidate_not_promoted_waits_and_is_not_read_again(deployed, run):
    deployed.lambdas.refuses = "it changes a confirmed answer"
    with pytest.raises(SystemExit, match="it changes a confirmed answer"):
        run("--apply")
    assert deployed.knowledge.active("p").version == 1
    deployed.lambdas.asked.clear()
    assert "candidate v2 made from v1 waits; nothing read" in run()
    assert deployed.lambdas.asked == []
    deployed.lambdas.refuses = ""
    run("--apply")
    assert deployed.lambdas.queries == []
    assert deployed.knowledge.active("p").version == 2


def test_what_the_budget_does_not_cover_is_said_and_left_as_it_was(deployed, run):
    said = run("--budget-gib", "0", "--apply")
    assert "same_rows.over_budget" in said and "nothing to apply" in said
    assert [v.version for v in deployed.knowledge.list("p")] == [1]


def publish(deployed, snapshot):
    """Another analysis's version over the active one, approved where it waits for a person."""
    was = deployed.knowledge.active("p").version
    made = publish_version(
        deployed.artifacts, deployed.knowledge, snapshot.model_copy(update={"version": was + 1}),
        origin="analysis", applied="automatic", replaces=was,
    )  # fmt: skip
    if made.status == "candidate":
        promote_version(
            deployed.artifacts, deployed.knowledge, "p", made.version, by="owner", reason="seen"
        )


def test_what_this_command_read_is_not_lost_to_a_run_that_reads_less(deployed, run):
    """Nothing says of what files it was read, so a run that cannot read it again cannot tell
    that it stands: a version without it would ask again what this one answers."""
    run("--apply")
    known = deployed.active()
    assert len(known.same_rows) == 1
    for flags in (["--apply"], []):
        said = run("--budget-gib", "0", *flags)
        assert f"{INVOICE} -> {CUSTOMER}: one relationship in v2, not read now" in said
        assert "nothing written" in said and "--budget-gib" in said
        assert "candidate" not in said and "dry run" not in said
    assert [v.version for v in deployed.knowledge.list("p")] == [1, 2]
    assert deployed.active().same_rows == known.same_rows
    # Read, it is as it was known: there is nothing to apply.
    assert "nothing to apply" in run("--apply")


def test_what_an_analysis_read_stands_where_it_is_not_read_now(deployed, run):
    """The version says what files it was read from, and they are those it holds."""
    known = deployed.active()
    known = measured(known, deployed.lambdas.rows, read_on=date(2026, 9, 27))
    publish(deployed, known)
    said = run("--budget-gib", "0", "--apply")
    assert "same_rows.over_budget (0 rows; carried" in said and "nothing to apply" in said
    # Read again on another day and found the same, it stays as the analysis read it: of the
    # files it did, which spares the next analysis the read.
    assert "nothing to apply" in run("--apply")
    assert deployed.active().same_rows == known.same_rows and known.same_rows[0].held


def test_what_is_read_and_what_stands_make_one_version(deployed, run):
    """Two tables the analysis had no time for are read, beside those it had."""
    known, rows = parcels()
    known = held_by_files(known)
    first = measured(known, rows)
    assert [(f.table, f.other_table) for f in first.same_rows] == [(PARCEL, CUSTOMER)]
    payer = joined(PAYER, INVOICE, CUSTOMER, ("payer", "id"))
    known = first.model_copy(update={"joins": [*first.joins, payer]})
    publish(deployed, known)
    deployed.lambdas.rows = rows
    assert SAME in run("--apply")
    facts = {(f.table, f.other_table): f for f in deployed.active().same_rows}
    assert facts.keys() == {(INVOICE, CUSTOMER), (PARCEL, CUSTOMER)}
    # Which of the parcel's was read before is read by its files still, and what was read here
    # is not said to be of any.
    assert facts[INVOICE, CUSTOMER].held == ""
    assert never_read(deployed.active()) == {}


def test_a_project_of_no_knowledge_has_none_to_read(deployed, run):
    deployed.knowledge._active.clear()
    with pytest.raises(SystemExit, match="p has no active knowledge version"):
        run()
