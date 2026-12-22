"""Whether the SQL writer is told what the analysis found of what its catalog names
(settings.sql_findings), through the runner: when the deployment says so, always when that writer
may look at the data, and only what the person asking may read."""

import json
import sys
from pathlib import Path

import pytest

from application.settings import Settings
from core.analysis.athena import QueryResult
from core.query.explore import Limits

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_explore_runner import Writer
from test_query import SHAPE, FakeModel
from test_spend_on_any_exit import world

from core.query.findings import rules


def sent(**fields):
    """What the SQL writer was asked with."""

    def factory(source, consume, max_scanned_bytes=None, *, stop=None, **options):
        return lambda sql: QueryResult(["n"], [["7"]], 0, types=("bigint",))

    runner, _, question = world(factory)
    writer, spec = Writer(), FakeModel(SHAPE)
    runner.model_client = lambda: spec
    for name, value in fields.items():
        setattr(runner, name, value)
    if fields.get("explore") is not None:
        runner.patient_client = lambda: writer
    runner.run({"project_id": "p", "question_id": question.id})
    return writer.sent[0] if writer.sent else spec.calls[-1]


def test_it_is_told_when_the_deployment_says_so_and_always_when_it_may_look():
    plain, told, looking = sent(), sent(sql_findings=True), sent(explore=Limits())
    assert rules() not in plain["system"][0]["text"]
    assert rules() in told["system"][0]["text"] and rules() in looking["system"][0]["text"]
    # Told alone, it writes as it did: the same tool, forced.
    assert told["toolConfig"] == plain["toolConfig"]
    assert told["messages"] == plain["messages"]


def test_the_setting_is_off_unless_the_deployment_turns_it_on(monkeypatch):
    monkeypatch.delenv("KNORIA_SQL_FINDINGS", raising=False)
    assert Settings(auth_mode="dev").sql_findings is False
    monkeypatch.setenv("KNORIA_SQL_FINDINGS", "1")
    assert Settings(auth_mode="dev").sql_findings is True


@pytest.mark.parametrize("hidden", [False, True])
def test_a_column_the_person_may_not_read_is_not_described(hidden):
    from test_explore import column, knowing, table

    from core.query.direct import catalog
    from core.query.firewall import DataScope, visible

    known = knowing(
        tables=[
            table(
                "orders",
                [
                    column("order_no", "bigint"),
                    column("card", description="The card the order was paid with."),
                ],
            )
        ]
    )
    scope = DataScope(denied_columns=["shop.orders.card"] if hidden else [])
    said = json.dumps(catalog(visible(known, scope), findings=True))
    assert ("The card the order was paid with." in said) is not hidden
