"""A doubt of a condition the question does not say is no ground to refuse an answer where the
condition is the project's own rule: told by every name the rule's table is written by. The review
writes a column as the SQL does (database.table.column); the knowledge keeps its table by an id,
which is that name in some projects and in others is none of its source's."""

import hashlib
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.identifier_references import remap_references
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.answer import answer
from core.query.firewall import visible
from core.query.spec import Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_scope_rules import KEPT, REVENUE, WHOLE

# Another table with a column of the rule's name, which marks no row of it.
STAFF = TableKnowledge(
    id="dw.staff",
    source_id="s",
    database="dw",
    name="staff",
    label="직원",
    columns=[ColumnKnowledge(name="excl_user_yn", type="string")],
)
BY_NAME = WHOLE.model_copy(update={"tables": [*WHOLE.tables, STAFF]})
IDS = {t.id: "table_" + hashlib.md5(t.id.encode()).hexdigest() for t in BY_NAME.tables}
BY_ID = remap_references(BY_NAME, IDS)
CATALOGS = {"by the source's name": BY_NAME, "by an id": BY_ID}
# The payments of the users a rule of their table leaves out, and those users themselves.
ASKED = {
    "inherited": REVENUE,
    "excluded": QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.daily_users", aggregation="count", label="유저 수")],
    ),
}


class Doubting(FakeModel):
    """Writes one spec, and doubts each answer of a condition on one column."""

    def __init__(self, spec: QuerySpec, column: str):
        super().__init__(spec.model_dump(mode="json"))
        self.column, self.reviews = column, []

    def converse(self, **request):
        if request["toolConfig"]["tools"][0]["toolSpec"]["name"] != "record_review":
            return super().converse(**request)
        self.reviews.append(request)
        doubt = {"answers": False, "problem": "질문에 없는 조건이 있습니다", "stated": "",
                 "kind": "condition_extra", "column": self.column}  # fmt: skip
        return {"output": {"message": {"content": [{"toolUse": {"input": doubt}}]}}}


def doubted(snapshot: KnowledgeSnapshot, how: str, column: str):
    """The answer whose review doubts a condition on `column`, and what the review was told."""
    spec = ASKED[how]
    if snapshot.tables[0].id == BY_ID.tables[0].id:
        spec = remap_references(spec, IDS)
    model = Doubting(spec, column)
    given = answer(
        "매출" if how == "inherited" else "유저 수",
        snapshot,
        client=model,
        model_id="m",
        run_sql=lambda *_: QueryResult(columns=["m0"], rows=[["10"]], scanned_bytes=0),
        today=date(2026, 7, 30),
        check=True,
    )
    assert model.reviews and given.read is not None and given.sql
    return given, json.loads(model.reviews[0]["messages"][0]["content"][0]["text"])


@pytest.mark.parametrize("catalog", list(CATALOGS))
@pytest.mark.parametrize("how", list(ASKED))
def test_a_doubt_of_a_rule_s_own_condition_never_refuses_the_answer(how, catalog):
    for column in (
        "dw.daily_users.excl_user_yn",
        '"dw"."daily_users"."EXCL_USER_YN"',
        "daily_users.excl_user_yn",
        "excl_user_yn",
    ):
        given, _ = doubted(CATALOGS[catalog], how, column)
        assert [r.how for r in given.read.rules] == [how]
        assert (given.status, given.rows) == ("answered", [["10"]]), column
        # Served with the doubt, not in its place.
        assert [f.difference for f in given.fallthrough] == ["condition_extra"], column


def test_a_rule_is_known_by_the_id_of_its_table_too():
    """What the review is told of the reading names the table so."""
    for how in ASKED:
        given, _ = doubted(BY_ID, how, f"{IDS['dw.daily_users']}.excl_user_yn")
        assert given.status == "answered", how


@pytest.mark.parametrize("catalog", list(CATALOGS))
@pytest.mark.parametrize("how", list(ASKED))
def test_a_condition_of_another_column_or_of_another_table_s_like_named_one_is_refused(
    how, catalog
):
    for column in ("dw.staff.excl_user_yn", "staff.excl_user_yn", "dw.daily_users.guid"):
        given, _ = doubted(CATALOGS[catalog], how, column)
        assert (given.status, given.rows) == ("not_answerable", []), column
        assert given.refusal.code == "review.condition_extra"


@pytest.mark.parametrize("kept", list(KEPT))
@pytest.mark.parametrize("catalog", list(CATALOGS))
def test_what_is_doubted_beside_a_rule_the_person_may_not_see_is_never_refused(catalog, kept):
    scope = KEPT[kept]
    if catalog == "by an id":
        scope = scope.translated(IDS)
    given, _ = doubted(visible(CATALOGS[catalog], scope), "inherited", "dw.staff.excl_user_yn")
    assert given.status == "answered"
    assert [r.how for r in given.read.rules] == ["hidden"]
    # And no name of its column is kept with the answer.
    assert given.read.rule_columns() == []


@pytest.mark.parametrize("how, value", [("inherited", "excl_user_yn = Y"), ("excluded", "Y")])
def test_what_is_told_and_stored_is_as_before_the_id_of_a_table_apart(how, value):
    """The names a rule is known by are kept beside an answer, in no request and no record."""
    column = "" if how == "inherited" else "excl_user_yn"
    kept = []
    for snapshot in CATALOGS.values():
        given, told = doubted(snapshot, how, "dw.daily_users.excl_user_yn")
        table = snapshot.tables[BY_NAME.tables.index(WHOLE.table("dw.daily_users"))].id
        assert told["read_as"]["rules_applied"] == [
            {"how": how, "table": table, "column": column, "value": value}
        ]
        stored = given.model_dump_json()
        for name, of in IDS.items():
            stored = stored.replace(of, name)
        read = json.loads(stored)["read"]
        assert "ruled" not in stored and set(read) == set(type(given.read).model_fields) - {
            "population",
            "membership",
        }
        # (Tables are listed in the order of their ids.)
        kept.append(read | {at: sorted(read[at], key=str) for at in ("tables", "periods")})
    assert kept[0] == kept[1]
