"""An answer of Ontop whose SQL tests nowhere a condition the QuerySpec path read in the question
is passed on, and never given (query/unread_conditions.py)."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path as FilePath

import pytest

from core.analysis.json_text import JsonField
from core.knowledge.model import TermKnowledge
from core.knowledge.rdf import column_property
from core.query.intent import IntentError
from core.query.path import Fallthrough, Path, PathAnswer, Undefined
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import QuerySpec
from core.query.unread_conditions import CONDITION_UNREAD, UNREAD_SAID, unread
from core.query.untold_values import given

sys.path.insert(0, str(FilePath(__file__).parent))
from test_left_empty_told import Writes, by_spec
from test_query_semantics import column, join, on_duck, snapshot, table

# What a library lends, each loan of one of its branches.
LOANS = table(
    "lib.loans",
    [
        column("id", "string", "identifier", label="Loan"),
        column("branch_cd", "string", "code", label="Branch"),
        column("kind", "string", "code", label="Kind", values=["book", "film"]),
        column("late", "boolean", "code", label="Late"),
        column("days", "bigint", "measure", label="Days"),
        column("lent_on", "date", "time", label="Lent on"),
        column("dt", "string", "time", label="Day", partition_key=True),
    ],
    key_columns=["id"], key_verified=True, label="Loans",
)  # fmt: skip
BRANCHES = table(
    "lib.branches",
    [
        column("code", "string", "identifier", label="Branch"),
        column("name", "string", "attribute", label="Branch name"),
        column("kind", "string", "code", label="Branch kind"),
    ],
    role="dimension", key_columns=["code"], key_verified=True, label="Branches",
)  # fmt: skip
OF = join(LOANS.id, BRANCHES.id, ("branch_cd", "code")).model_copy(update={"id": "of"})
KNOWN = snapshot([LOANS, BRANCHES], [OF])
ROWS = {
    LOANS.id: [
        ("1", "n", "film", True, 30, "2026-06-01", "20260601"),
        ("2", "n", "book", False, 4, "2026-06-02", "20260602"),
        ("3", "s", "film", False, 7, "2026-06-03", "20260603"),
    ],
    BRANCHES.id: [("n", "North", "city"), ("s", "South", "town")],
}
ASKED = "How many films did the North branch lend for over 5 days?"


def of(name, op, value, table_id=LOANS.id, **more):
    return {"table": table_id, "column": name, "op": op, "value": value, **more}


FILMS, LONG = of("kind", "=", "film"), of("days", ">", "5")
NORTH = of("name", "=", "North", BRANCHES.id, via=["of"])
# No table holds `fines`: the plan refuses it, and the question is passed on.
FINES = {"table": LOANS.id, "aggregation": "sum", "column": "fines", "label": "Fines"}
COUNT = {"table": LOANS.id, "aggregation": "count", "label": "Loans"}


def draft(*filters, **fields) -> dict:
    return {"answerable": True, "measures": [FINES], "filters": [*filters]} | fields


def ontop_sql(where: str, columns='t0."kind" AS "kind1m2", t0."days" AS "days"') -> str:
    """An SQL as Ontop writes one: its columns renamed at a step of their own."""
    return (
        'SELECT "ontop"."v1" AS "n" FROM (SELECT COUNT(*) AS "v1" FROM (SELECT t0."id" AS '
        f'"id1m1", t0."branch_cd" AS "branch_cd", {columns} FROM "lib"."loans" AS t0) AS r1, '
        '(SELECT t1."code" AS "code", t1."name" AS "name" FROM "lib"."branches" AS t1) AS r2 '
        f'WHERE (r1."branch_cd" = r2."code" AND NOT r1."id1m1" IS NULL AND {where})) AS ontop'
    )


EVERY = ontop_sql('r1."kind1m2" = \'film\' AND r1."days" > 5 AND r2."name" = \'North\'')
NO_BRANCH = ontop_sql('r1."kind1m2" = \'film\' AND r1."days" > 5 AND NOT r2."name" IS NULL')


class Later:
    """A path that gives `answer` and counts how often it was asked."""

    def __init__(self, given: PathAnswer):
        self.given, self.asked = given, 0

    def __call__(self, *_asked) -> PathAnswer:
        self.asked += 1
        return self.given


def answered(sql: str, **fields) -> PathAnswer:
    run = on_duck(KNOWN, ROWS)
    return PathAnswer(status="answered", sql=sql, columns=["n"], rows=run("", sql).rows, **fields)


DIRECT = answered(
    "SELECT count(*) AS n FROM lib.loans l JOIN lib.branches b ON l.branch_cd = b.code "
    "WHERE l.kind = 'film' AND l.days > 5 AND b.name = 'North'"
)


def asked(ontop: str | PathAnswer, *specs, direct: PathAnswer | None = DIRECT, **options):
    first = answered(ontop) if isinstance(ontop, str) else ontop
    later = [Path("ontop", Later(first))]
    later += [Path("direct", Later(direct))] if direct is not None else []
    return by_spec(
        Writes(*(specs or [draft(FILMS, LONG, NORTH)])),
        known=KNOWN, run=on_duck(KNOWN, ROWS), asked=ASKED, later=later, **options,
    )  # fmt: skip


def passed(found) -> list[tuple[str, str]]:
    return [(fell.engine, fell.kind) for fell in found.fallthrough]


def test_an_sql_that_reads_every_condition_of_the_spec_is_the_answer():
    found = asked(EVERY)
    assert (found.status, found.engine, found.rows) == ("answered", "ontop", [["1"]])
    assert passed(found) == [("queryspec", "compile")]


def test_one_that_reads_a_condition_nowhere_is_passed_on_to_the_next_path():
    assert answered(NO_BRANCH).rows == [["2"]]  # the South branch's film counted too
    found = asked(NO_BRANCH)
    assert (found.status, found.engine, found.rows) == ("answered", "direct", [["1"]])
    assert passed(found) == [("queryspec", "compile"), ("ontop", CONDITION_UNREAD)]
    [_, fell] = found.fallthrough
    # What is kept of it is what a release before could read, and never says which condition.
    assert fell.model_dump(exclude_defaults=True) == {
        "engine": "ontop", "kind": CONDITION_UNREAD, "code": CONDITION_UNREAD,
        "reason": UNREAD_SAID, "sql": NO_BRANCH,
    }  # fmt: skip
    assert not any(word in UNREAD_SAID for word in ("name", "North", "Branch"))


def test_an_sql_the_model_writes_itself_is_not_held_to_it():
    """The check is of Ontop's SQL alone: what the model's own leaves out is told to its writer."""
    no_branch = "SELECT count(*) AS n FROM lib.loans WHERE kind = 'film' AND days > 5"
    found = asked(NO_BRANCH, direct=answered(no_branch))
    assert (found.status, found.engine, found.rows) == ("answered", "direct", [["2"]])


WANTS = Undefined(term="lend", question="What counts as lent?")


@pytest.mark.parametrize(
    ("direct", "status", "said"),
    [
        (PathAnswer(status="not_answerable", message="No table says it."), "not_answerable", None),
        (PathAnswer(status="failed", message="It did not run."), "failed", None),
        (
            PathAnswer(status="not_answerable", message="Not defined.", undefined=[WANTS]),
            "needs_clarification",
            "What counts as lent?",
        ),
        (None, "failed", None),
    ],
    ids=["refused", "failed", "asked back", "no path after it"],
)
def test_it_is_never_the_answer_for_want_of_another(direct, status, said):
    found = asked(NO_BRANCH, direct=direct)
    assert (found.status, found.rows) == (status, [])
    assert ("ontop", CONDITION_UNREAD) in passed(found)
    assert said is None or found.message == said
    assert UNREAD_SAID not in found.message


def test_what_the_next_path_says_the_data_lacks_is_said():
    shape = {"answerable": False, "unsupported": "other", "reason": "No form of it."}
    wants = shape | {"filters": [FILMS, LONG, NORTH]}
    lacks = PathAnswer(status="not_answerable", message="No table says how long.")
    assert asked(NO_BRANCH, wants, direct=lacks).message == "No table says how long."


@pytest.mark.parametrize(
    "options", [{"spec": IntentError("no spec")}, {"spec_aside": True}], ids=["none", "not asked"]
)
def test_where_no_spec_was_written_the_answer_is_as_it_was(options):
    specs = [options.pop("spec")] if "spec" in options else []
    found = asked(NO_BRANCH, *specs, **options)
    assert (found.status, found.engine, found.rows) == ("answered", "ontop", [["2"]])


def test_a_condition_out_of_the_person_s_view_is_not_held_to_and_nothing_is_said_of_it():
    """Written of a column the knowledge read does not hold, whatever its writer knew of it."""
    hidden = of("reader_name", "=", "Ann")
    found = asked(EVERY, draft(FILMS, LONG, NORTH, hidden))
    assert (found.engine, passed(found)) == ("ontop", [("queryspec", "compile")])
    assert "reader_name" not in json.dumps([f.model_dump() for f in found.fallthrough[1:]])


def test_only_the_last_spec_written_is_held_to():
    """What its writer took out as it mended its spec is no condition of the question."""
    late = of("late", "=", "true")
    found = asked(EVERY, draft(FILMS, LONG, NORTH, late), draft(FILMS, LONG, NORTH))
    assert (found.status, found.engine) == ("answered", "ontop")
    # And what it wrote last is, though it had not written it at first.
    found = asked(EVERY, draft(FILMS, LONG, NORTH), draft(FILMS, LONG, NORTH, late))
    assert (found.status, found.engine) == ("answered", "direct")


class Doubts:
    """A review that doubts each answer the plan compiled, whose figures it names m0, m1, and none
    of the ones after: a condition on `column` that no one asked for."""

    def __init__(self, column: str):
        self.column = column

    def converse(self, **request):
        [tool] = request["toolConfig"]["tools"]
        assert tool["toolSpec"]["name"] == "record_review"
        extra = {"kind": "condition_extra", "problem": "Not asked.", "column": self.column}
        doubted = "m0" in json.dumps(request["messages"])
        given = {"answers": not doubted} | (extra if doubted else {})
        call = {"toolUseId": "r", "name": "record_review", "input": given}
        return {
            "stopReason": "tool_use",
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


@pytest.mark.parametrize(
    ("column", "engine"), [("lib.loans.kind", "ontop"), ("lib.loans.days", "direct")]
)
def test_a_condition_the_review_doubts_is_no_reason_to_pass_the_next_answer_on(column, engine):
    counted = draft(FILMS, measures=[COUNT])
    long = "SELECT COUNT(*) AS n FROM lib.loans WHERE days > 5"
    found = asked(long, counted, client=Doubts(column), check=True)
    assert (found.status, found.engine) == ("answered", engine)
    assert found.fallthrough[0].kind == "doubted"


# ---- What reads a condition


def fell(**fields) -> Fallthrough:
    return Fallthrough(engine="queryspec", kind="compile", reason="", **fields)


def lost(sql, *filters, known=KNOWN, source="", why=None, question=ASKED, **fields) -> list[str]:
    spec = QuerySpec.model_validate(draft(*filters, **fields))
    return unread(known, spec, why or fell(), lambda: given(known, question), sql, source)


@pytest.mark.parametrize(
    "where",
    [
        "r1.\"kind1m2\" = 'film'",
        "r1.\"kind1m2\" <> 'book'",
        "r1.\"kind1m2\" LIKE 'f%'",
        "(r1.\"days\" > 5 OR LOWER(r1.\"kind1m2\") IN ('film', 'dvd'))",
    ],
    ids=["its value", "another value", "a pattern", "one of several"],
)
def test_a_condition_is_read_wherever_a_column_of_its_name_is_tested(where):
    assert lost(ontop_sql(where), FILMS) == []
    of_another = (
        "SELECT COUNT(*) FROM lib.loans l JOIN lib.branches b ON l.branch_cd = b.code WHERE "
        "b.kind = 'city'"
    )
    assert lost(of_another, FILMS) == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT SUM(CASE WHEN kind = 'film' THEN days ELSE 0 END) FROM lib.loans",
        "SELECT SUM(IF(kind = 'film', days)) FROM lib.loans",
        "SELECT COUNT(*) FILTER (WHERE kind = 'film') FROM lib.loans",
        "SELECT branch_cd FROM lib.loans GROUP BY branch_cd HAVING MAX(kind) = 'film'",
        "SELECT COUNT(*) FROM lib.branches b LEFT JOIN lib.loans l "
        "ON l.branch_cd = b.code AND l.kind = 'film'",
        "SELECT kind = 'film' AS a_film, COUNT(*) FROM lib.loans GROUP BY 1",
        "SELECT COUNT(*) FROM (SELECT s.k2 FROM (SELECT kind AS k1 FROM lib.loans) AS q "
        "CROSS JOIN LATERAL (SELECT q.k1 AS k2) AS s) AS r WHERE r.k2 = 'film'",
        "WITH of_film AS (SELECT id, UPPER(kind) AS k FROM lib.loans) "
        "SELECT COUNT(*) FROM of_film WHERE k = 'FILM'",
    ],
    ids=["CASE", "IF", "FILTER", "HAVING", "ON", "a figure", "two steps", "a CTE"],
)
def test_and_at_whichever_step_and_in_whatever_form(sql):
    assert lost(sql, FILMS) == []


@pytest.mark.parametrize(
    "sql",
    [
        ontop_sql('NOT r1."kind1m2" IS NULL'),
        "SELECT kind, COUNT(*) FROM lib.loans GROUP BY kind ORDER BY kind",
        "SELECT COUNT(*) FROM lib.loans a JOIN lib.loans b ON a.kind = b.kind",
        "SELECT COUNT(*) FROM lib.loans a JOIN lib.loans b ON a.kind IS NOT DISTINCT FROM "
        "CAST(b.kind AS VARCHAR)",
    ],
    ids=["a test for NULL", "only shown", "a join's key", "a join's key, NULL or not"],
)
def test_it_is_not_read_where_no_value_is_kept(sql):
    assert lost(sql, FILMS) == ["loans.kind"]


@pytest.mark.parametrize(
    ("sql", "found"),
    [
        ("SELECT COUNT(*) FROM lib.loans WHERE late", []),
        ("SELECT COUNT(*) FROM lib.loans WHERE NOT late", []),
        ("SELECT SUM(IF(late, 1, 0)) FROM lib.loans", []),
        ("SELECT kind FROM lib.loans GROUP BY kind HAVING BOOL_OR(late)", []),
        ("SELECT COUNT(*) FROM lib.branches b JOIN lib.loans l ON l.branch_cd = b.code AND l.late",
         []),
        ("SELECT COUNT(*) FROM lib.loans WHERE days > 5", ["loans.late"]),
        ("SELECT late, COUNT(*) FROM lib.loans GROUP BY late", ["loans.late"]),
    ],
)  # fmt: skip
def test_a_condition_that_is_a_column_alone_is_read_as_one(sql, found):
    assert lost(sql, of("late", "=", "true")) == found


def test_a_condition_on_a_field_of_a_json_text_is_read_by_the_column_that_holds_it():
    noted = column("note", "string", "attribute", label="Note",
                   json_fields=[JsonField(path=["shelf"], kind="text", seen=3)])  # fmt: skip
    loans = LOANS.model_copy(update={"columns": [*LOANS.columns, noted]})
    known = KNOWN.model_copy(update={"tables": [loans, BRANCHES]})
    shelf = of("note.shelf", "=", "A")
    kept = "SELECT COUNT(*) FROM lib.loans WHERE "
    assert lost(kept + "json_extract_scalar(note, '$.shelf') = 'A'", shelf, known=known) == []
    assert lost(kept + "REGEXP_LIKE(note, 'shelf.*A')", shelf, known=known) == []
    assert lost(kept + "days > 5", shelf, known=known) == ["loans.note.shelf"]


def test_rows_kept_by_the_key_of_the_table_a_condition_names_are_kept_by_it():
    """The North branch, by its code, on the loans: `branches` is not read at all."""
    assert lost("SELECT COUNT(*) FROM lib.loans WHERE branch_cd = 'n'", NORTH) == []
    assert lost("SELECT COUNT(*) FROM lib.loans WHERE days > 5", NORTH) == ["branches.name"]


@pytest.mark.parametrize(
    ("where", "found"),
    [
        ("l.branch_cd = 'n' AND l.shelf_no = 4", []),
        ("s.branch_cd = 'n' AND l.shelf_no = 4", []),
        # The fourth shelf of each branch, and each shelf of one, whose key alone is no shelf's.
        ("l.shelf_no = 4", ["shelves.topic"]),
        ("s.branch_cd = 'n'", ["shelves.topic"]),
        ("l.branch_cd = 'n'", ["shelves.topic"]),
    ],
)
def test_a_key_of_two_columns_keeps_the_rows_where_both_are_tested(where, found):
    """The shelf of maps, by its number: each branch numbers its own shelves."""
    shelves = table(
        "lib.shelves",
        [
            column("branch_cd", "string", "identifier", label="Branch"),
            column("no", "bigint", "identifier", label="Shelf"),
            column("topic", "string", "attribute", label="Topic"),
        ],
        role="dimension", key_columns=["branch_cd", "no"], key_verified=True, label="Shelves",
    )  # fmt: skip
    of_shelf = column("shelf_no", "bigint", "identifier", label="Shelf")
    loans = LOANS.model_copy(update={"columns": [*LOANS.columns, of_shelf]})
    on = join(loans.id, shelves.id, ("branch_cd", "branch_cd"), ("shelf_no", "no"))
    joined = (
        "SELECT COUNT(*) FROM lib.loans l JOIN lib.shelves s ON l.branch_cd = s.branch_cd "
        f"AND l.shelf_no = s.no WHERE {where}"
    )
    maps = of("topic", "=", "Maps", shelves.id)
    assert lost(joined, maps, known=snapshot([loans, shelves, BRANCHES], [on, OF])) == found
    # A relationship said to be by no column is no key.
    keyless = on.model_copy(update={"pairs": []})
    known = snapshot([loans, shelves], [keyless])
    assert lost(joined, maps, known=known) == ["shelves.topic"]


def test_a_condition_the_sparql_says_is_read_though_the_sql_no_longer_writes_it():
    kind = column_property(KNOWN, LOANS.id, "kind")
    days = column_property(KNOWN, LOANS.id, "days")
    said = f'SELECT (COUNT(?l) AS ?n) WHERE {{ ?l <{kind}> "film" }}'
    unsaid = f"SELECT (COUNT(?l) AS ?n) WHERE {{ ?l <{kind}> ?k ; <{days}> ?d }}"
    whole = "SELECT COUNT(*) FROM lib.loans"
    assert lost(whole, FILMS, source=said) == []
    assert lost(whole, FILMS, source=unsaid) == ["loans.kind"]


def test_each_condition_is_held_to_wherever_the_spec_writes_it():
    whole = "SELECT COUNT(*) FROM lib.loans"
    films = COUNT | {"filters": [FILMS]}
    assert lost(whole, measures=[films, FINES]) == ["loans.kind"]
    assert lost(whole, {"any_of": [FILMS, LONG]}) == ["loans.kind", "loans.days"]
    # Not a time by its partitions, nor a test for NULL: neither narrows by what was asked.
    assert lost(whole, of("dt", ">=", "20260601"), of("kind", "is not null", "")) == []
    assert lost(whole, of("lent_on", ">=", "2026-06-02")) == ["loans.lent_on"]
    # What a group comes to is no column the rows are kept by.
    kept_long = {"table": LOANS.id, "aggregation": "sum", "column": "days", "label": "Days"}
    assert lost(whole, measures=[kept_long], compare=[{"measure": 0, "op": ">", "value": 9}]) == []


def test_an_sql_that_cannot_be_read_says_nothing():
    assert lost("SELECT COUNT(* FROM lib.loans WHERE", FILMS) == []
    deep = "SELECT COUNT(*) FROM lib.loans WHERE " + "(" * 5000 + "days > 5" + ")" * 5000
    assert lost(deep, FILMS) == []


# ---- A condition no one asked for


@pytest.mark.parametrize(
    ("column", "still"),
    [
        ("lib.loans.kind", ["branches.name"]),
        ("kind", ["branches.name"]),
        ("lib.loans.days", ["loans.kind", "branches.name"]),
        ("", []),
    ],
)
def test_a_condition_the_review_found_no_one_asked_for_is_not_held_to(column, still):
    whole = "SELECT COUNT(*) FROM lib.loans"
    why = fell(difference="condition_extra", column=column)
    assert lost(whole, FILMS, NORTH, why=why) == still
    # One it found missing says nothing against those the spec holds.
    why = fell(difference="condition_missing", column=column)
    assert lost(whole, FILMS, NORTH, why=why) == ["loans.kind", "branches.name"]


# ---- The words of a spec that cannot say the question

WORDS = "How many of the overdue films were lent, against the month before?"
WHOLE = "SELECT COUNT(*) FROM lib.loans WHERE days > 5"


def words(*by, said="overdue films", sql=WHOLE, known=KNOWN, **fields) -> list[str]:
    records = [{"words": said, "by": [*by]}]
    wants = {"answerable": False, "unsupported": "other", "reason": "No form.", "measures": []}
    return lost(sql, known=known, question=WORDS, restricting=records, **(wants | fields))


def test_a_word_the_spec_cannot_say_is_held_to_by_the_column_it_was_recorded_by():
    assert words("lib.loans.kind") == ["loans.kind"] == words("kind", "no.such")
    assert words("lib.branches.kind") == ["branches.kind"]  # that table's, not another's
    assert words("lib.loans.kind", "lib.loans.days") == []  # by either
    assert words("lib.loans.kind", sql="SELECT COUNT(*) FROM lib.loans WHERE kind = 'film'") == []


def test_but_not_one_of_no_column_nor_one_the_question_does_not_say():
    assert words() == words("Overdue") == []
    assert words("lib.loans.kind", said="rare maps") == []
    meant = TermKnowledge(
        term="Overdue", meaning="kept for over 30 days", source="user:u", added_by="a person",
        added_at=datetime.now(UTC),
    )  # fmt: skip
    known = KNOWN.model_copy(update={"terms": [meant]})
    assert words("Overdue", known=known) == []


def test_nor_one_of_the_answer_a_follow_up_edits_which_it_may_take_out():
    before = QuerySpec.model_validate(
        draft(FILMS, restricting=[{"words": "overdue films", "by": ["lib.loans.kind"]}])
    )
    shown = PreviousAnswer(question="And before?", engine="queryspec", sql=WHOLE, spec=before)
    with following(shown):
        assert words("lib.loans.kind") == []
        assert words("lib.loans.kind", said="lent") == ["loans.kind"]
        # A condition of the spec itself is what its writer still holds.
        assert lost(WHOLE, FILMS) == ["loans.kind"]


def test_a_spec_that_can_say_the_question_holds_its_words_by_its_conditions():
    records = [{"words": "films", "by": ["lib.loans.kind"]}]
    assert lost(WHOLE, LONG, restricting=records) == []


def test_what_its_writer_was_given_is_read_only_where_a_word_is_held_to():
    spec = QuerySpec.model_validate(draft(FILMS))
    assert unread(KNOWN, spec, fell(), lambda: pytest.fail("not needed"), WHOLE) == ["loans.kind"]
