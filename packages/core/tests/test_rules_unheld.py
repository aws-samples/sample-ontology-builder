"""What the documents say of the figure asked is held whole, or another path answers: a spec
whose writer says a document's rule is not in it (QuerySpec.rules_unheld) is never computed
(answer._spec_path), and rows of another table within days of a row's own date, which most such
rules are, are the writer's to say (RowsIn.start_days, end_days). Synthetic."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_rows_in import KNOWN, week
from test_query import FakeModel

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.condition_coverage import dropped
from core.query.engines import ReplayEngine
from core.query.intent import tool_spec
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer
from core.query.spec import Measure, QuerySpec, Stated
from core.query.told_parts import spec_unheld, told_with

RULE = "A visit in the first seven days does not count."
ASKED = "How many subjects have a visit?"
COUNTED = "SELECT COUNT(DISTINCT subject_id) AS subjects FROM x.visits"


def given(*rules: str):
    known = KNOWN.model_copy(deep=True)
    known._document_rules = [{"kind": "rule", "about": "Visits", "says": says} for says in rules]
    return known


def written(**extra) -> dict:
    counted = Measure(table="x.subjects", aggregation="count", label="subjects")
    spec = QuerySpec(answerable=True, measures=[counted], rows_in=[week()])
    return spec.model_dump(mode="json") | extra


def asked(spec: dict, known, *, later=(), language="en"):
    ran: list[str] = []

    def run_sql(_table, sql, *_):
        ran.append(sql)
        return QueryResult(["m0"], [["3"]], 0)

    model = FakeModel(spec)
    found = answer(
        ASKED, known, client=model, model_id="m", run_sql=run_sql, today=date(2026, 9, 27),
        later=list(later), response_language=language,
    )  # fmt: skip
    return found, ran, model


@pytest.mark.parametrize("membership", [False, True])
def test_the_list_is_asked_only_where_a_document_s_statements_are_given(membership):
    def schema(known):
        return tool_spec(known, membership=membership)["toolSpec"]["inputSchema"]["json"]

    for known in (None, given()):
        assert "rules_unheld" not in json.dumps(schema(known))
    shown = schema(given(RULE))
    assert "rules_unheld" in shown["properties"] and "rules_unheld" in shown["required"]
    # Nothing else of the schema turns on it.
    shown["properties"].pop("rules_unheld")
    shown["required"].remove("rules_unheld")
    assert shown == schema(given())


def test_the_days_after_a_row_s_own_date_are_the_writer_s_to_say():
    for membership in (False, True):
        schema = tool_spec(membership=membership)["toolSpec"]["inputSchema"]["json"]
        fields = schema["$defs"]["RowsIn"]["properties"]
        assert all(fields[days]["description"] for days in ("start_days", "end_days"))


def test_a_spec_that_leaves_a_document_s_rule_out_is_not_computed():
    found, ran, model = asked(written(rules_unheld=[RULE]), given(RULE))
    assert ran == [] and len(model.calls) == 1
    assert found.status == "not_answerable" and RULE in found.message
    [fell] = found.fallthrough
    # Counted by its code and its shape; the document's words are the reader's alone.
    assert (fell.kind, fell.code) == ("shape", "document.rule_unheld")
    assert fell.shape == "a document's rule"
    assert found.spec is not None and found.spec.rules_unheld == [RULE]


def test_a_spec_that_answers_nothing_says_why_whatever_rule_it_leaves_out():
    why = {"answerable": False, "unsupported": "x", "reason": "No visit has a time."}
    found, ran, _ = asked(written(rules_unheld=[RULE], **why), given(RULE))
    assert ran == [] and (found.status, found.message) == ("not_answerable", why["reason"])
    assert [(f.code, f.shape) for f in found.fallthrough] == [("", "x")]


def test_a_spec_given_again_is_computed_as_it_was_kept():
    """Its answer rested on it once (a report's, a choice resumed): its rules were its writer's
    to say then, and the plan reads nothing of them."""
    ran: list[str] = []

    def run_sql(_table, sql, *_):
        ran.append(sql)
        return QueryResult(["m0"], [["3"]], 0)

    kept = QuerySpec.model_validate(written(rules_unheld=[RULE]))
    found = answer(
        ASKED, given(RULE), client=None, model_id="m", run_sql=run_sql, today=date(2026, 9, 27),
        engine=ReplayEngine(kept),
    )  # fmt: skip
    assert (found.status, found.rows, len(ran)) == ("answered", [["3"]], 1)


def test_a_later_path_that_can_hold_the_rule_answers():
    def direct(question, seen, periods):
        return PathAnswer(status="answered", sql=COUNTED, columns=["subjects"], rows=[["2"]])

    path = LaterPath("direct", direct)
    found, ran, _ = asked(written(rules_unheld=[RULE]), given(RULE), later=[path])
    assert ran == [] and (found.status, found.engine, found.rows) == ("answered", "direct", [["2"]])
    assert [f.code for f in found.fallthrough] == ["document.rule_unheld"]


def test_a_spec_holding_every_rule_is_computed():
    found, ran, _ = asked(written(rules_unheld=[]), given(RULE))
    assert len(ran) == 1 and (found.status, found.engine) == ("answered", "queryspec")
    assert found.spec is not None and "rules_unheld" not in found.spec.model_dump(mode="json")


@pytest.mark.parametrize("empty", ["rules_unheld", "assumed_terms", "filters"])
def test_an_empty_text_for_a_list_is_none_of_it(empty):
    found, ran, model = asked(written() | {empty: ""}, given(RULE))
    assert len(ran) == len(model.calls) == 1 and found.status == "answered"


def test_one_rule_written_alone_is_the_list_of_it():
    found, ran, model = asked(written(rules_unheld=RULE), given(RULE))
    assert ran == [] and len(model.calls) == 1
    assert [f.code for f in found.fallthrough] == ["document.rule_unheld"]


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_the_refusal_is_said_in_the_reader_s_language(language):
    found, _, _ = asked(written(rules_unheld=[RULE]), given(RULE), language=language)
    apart = {
        asked(written(rules_unheld=[RULE]), given(RULE), language=other)[0].message
        for other in {"ko", "en", "ja"} - {language}
    }
    assert RULE in found.message and found.message not in apart


def test_a_number_only_the_rule_left_out_says_is_one_the_spec_holds_nowhere():
    asked = "How many subjects have at least 7 visits?"
    stated = [Stated(kind="number", quote="at least 7 visits", value=7)]
    counted = Measure(table="x.subjects", aggregation="count", label="subjects")
    left_out = ["A visit in the first 7 days does not count."]
    spec = QuerySpec(answerable=True, measures=[counted], stated=stated, rules_unheld=left_out)
    assert dropped(asked, spec) == ["at least 7 visits"]
    # Nor does it hold a number of the person's own definition.
    with told_with([{"term": "a regular", "meaning": "A regular has at least 7 visits."}]):
        assert [u.missing for u in spec_unheld(given(*left_out), spec)] == ["7"]
