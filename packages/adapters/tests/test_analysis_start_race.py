"""Two analyses of one source started at the same moment are one and a refusal: before,
both read "none running" and both wrote a run, and two pipelines analysed the source and
published over each other. The source is now held for its run (a lock the run's end lets
go, and its deadline too); the second start is AlreadyRunning."""

import threading
from datetime import UTC, datetime

import pytest

from application.analysis.analysis import AlreadyRunning, start_run
from application.analysis.analysis_store import InMemoryAnalysisRepository
from application.projects.source_store import CaptureSummary, Source
from core.sources.athena_glue import AthenaGlueConfig

NOW = datetime.now(UTC)
SOURCE = Source(
    id="source-1",
    project_id="p",
    kind="athena_glue",
    name="dw",
    config=AthenaGlueConfig(
        role_arn="arn:aws:iam::123456789012:role/R",
        region="ap-northeast-2",
        databases=["dw"],
        output_location="s3://r/",
    ),
    created_at=NOW,
    updated_at=NOW,
    capture=CaptureSummary(captured_at=NOW, table_count=1, catalog_key="c.json"),
)


class Waits:
    def start(self, run):
        pass


def race(runs):
    """Both starts past their check before either writes its run."""
    both_listed = threading.Barrier(2)
    listed = runs.list

    def list_then_wait(*args):
        found = listed(*args)
        both_listed.wait(5)
        return found

    runs.list = list_then_wait
    outcomes: list[object] = []

    def start():
        try:
            outcomes.append(start_run(runs, Waits(), SOURCE, 10**9))
        except AlreadyRunning as refused:
            outcomes.append(refused)

    threads = [threading.Thread(target=start) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    runs.list = listed
    return outcomes


def test_two_starts_at_once_are_one_run_and_a_refusal():
    runs = InMemoryAnalysisRepository()
    outcomes = race(runs)

    assert sorted(type(o).__name__ for o in outcomes) == ["AlreadyRunning", "AnalysisRun"]
    assert len(runs.list("p", "source-1")) == 1


def test_a_run_that_ended_lets_the_source_be_analysed_again():
    runs = InMemoryAnalysisRepository()
    run = start_run(runs, Waits(), SOURCE, 10**9)
    runs.put(run.model_copy(update={"status": "succeeded"}))

    assert start_run(runs, Waits(), SOURCE, 10**9).id != run.id


def test_a_source_is_held_as_long_as_its_run_could_live():
    from application.analysis.analysis_store import SOURCE_HELD_FOR
    from application.analysis.deadlines import PIPELINE_DEADLINE

    assert SOURCE_HELD_FOR == PIPELINE_DEADLINE


@pytest.fixture
def dynamo_runs(monkeypatch):
    import boto3
    from moto import mock_aws

    from adapters.persistence.analysis_store import DynamoAnalysisRepository
    from application.artifacts import InMemoryArtifactStore

    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="t",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield DynamoAnalysisRepository("t", InMemoryArtifactStore())


def test_in_the_table_a_source_held_for_a_run_is_held_for_no_other_until_it_ends(
    dynamo_runs, monkeypatch
):
    from application.analysis import analysis_store
    from application.analysis.analysis_store import SourceBusy

    first = start_run(dynamo_runs, Waits(), SOURCE, 10**9)
    other = first.model_copy(update={"id": "analysis-other"})
    with pytest.raises(SourceBusy):
        dynamo_runs.hold_source(other)
    dynamo_runs.put(first.model_copy(update={"status": "failed"}))  # its end lets it go
    # One whose end never comes is held no longer than it could live (here: not at all).
    monkeypatch.setattr(analysis_store, "SOURCE_HELD_FOR", analysis_store.timedelta(0))
    dynamo_runs.hold_source(other)
    dynamo_runs.hold_source(other.model_copy(update={"id": "analysis-third"}))
