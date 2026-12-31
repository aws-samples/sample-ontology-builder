"""What the SPARQL writer is sent back, and how it ends: once for each kind of wrong, then
refused by its code with what was wrong, never asked a third time; an answer cut off at
the output limit is never asked again. A text-date partition bounded with typed dates is
the common first wrong, now and then twice."""

import hashlib
import json
from datetime import date

import pytest
from test_query_semantics import column, snapshot, table

from core.knowledge.rdf import column_property, table_class
from core.prompts import text
from core.query import intent, sparql
from core.query.sparql import (
    CONTRADICTORY,
    CUT_OFF,
    EMPTY_ANSWER,
    REPAIR_FAILED,
    SparqlAnswer,
    to_sparql,
)

EVENTS = table(
    "dw.events",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("amount", "bigint", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
)
SNAPSHOT = snapshot([EVENTS])
DAY = f"<{column_property(SNAPSHOT, 'dw.events', 'base_dt')}>"
AMOUNT = f"<{column_property(SNAPSHOT, 'dw.events', 'amount')}>"


def _july(low: str, high: str) -> str:
    return (
        f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r a <{table_class(SNAPSHOT, 'dw.events')}> . "
        f"?r {DAY} ?d . ?r {AMOUNT} ?a . FILTER(?d >= {low} && ?d < {high}) }}"
    )


TYPED = _july(
    '"2026-07-01"^^<http://www.w3.org/2001/XMLSchema#date>',
    '"2026-08-01"^^<http://www.w3.org/2001/XMLSchema#date>',
)
PLAIN = _july('"2026-07-01"', '"2026-08-01"')


class Model:
    """Answers in turn as given: a tool input, or "cut" for an answer cut off."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def converse(self, **request):
        self.sent.append(request["messages"])
        answer = self.answers.pop(0)
        if answer == "cut":
            return {"stopReason": "max_tokens", "output": {"message": {"content": []}}, "usage": {}}
        return {
            "stopReason": "tool_use",
            "output": {"message": {"content": [{"toolUse": {"input": answer}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def _ask(model: Model):
    written, _ = to_sparql("7월 매출", SNAPSHOT, model, "m", date(2026, 7, 30))
    return written


def test_a_text_date_bounded_with_typed_dates_goes_back_once_and_is_taken_fixed():
    model = Model({"answerable": True, "sparql": TYPED}, {"answerable": True, "sparql": PLAIN})
    written = _ask(model)
    assert written.answerable and written.sparql == PLAIN
    assert "문자로 쓰인 날짜" in model.sent[1][-1]["content"][0]["text"]


def test_an_answer_with_a_not_exists_list_is_checked_and_taken_at_once():
    """rdflib keeps a FILTER (NOT) EXISTS's pattern as parsed: one subject's `;` list is one
    run of its terms (s p1 o1 s p2 o2). Each check reads it as its triples, and an answer
    with nothing wrong is taken at once; read as one triple, it raised in the first check
    and ended the path (BIRD-Interact robot_7 and cybermarket_7, flb1, 2026-12-12)."""
    listed = (
        f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {DAY} ?d ; {AMOUNT} ?a . "
        f'FILTER(?d >= "2026-07-01" && ?d < "2026-08-01") '
        f'FILTER NOT EXISTS {{ ?r {DAY} "2026-07-04" ; {AMOUNT} ?z }} }}'
    )
    model = Model({"answerable": True, "sparql": listed})
    written = _ask(model)
    assert written.answerable and written.sparql == listed and len(model.sent) == 1


def test_the_same_wrong_twice_is_refused_by_its_code_with_what_was_wrong():
    model = Model({"answerable": True, "sparql": TYPED}, {"answerable": True, "sparql": TYPED})
    written = _ask(model)
    assert not written.answerable
    assert written.reason.startswith(f"[{REPAIR_FAILED}]")
    # Coded: the path fails on it and passes on, never said as a refusal (paths.py).
    assert written._failure == REPAIR_FAILED
    assert "base_dt" in written.reason and "문자로 쓰인 날짜" in written.reason
    assert len(model.sent) == 2


def test_an_answer_said_answerable_with_no_sparql_is_asked_once_as_such_then_refused():
    empty = {"answerable": True, "reason": "7월은 29일까지만 있습니다", "sparql": ""}
    model = Model(empty, dict(empty))
    written = _ask(model)
    assert len(model.sent) == 2
    assert "answerable이 true인데 sparql이 비어 있습니다" in model.sent[1][-1]["content"][0]["text"]
    assert written.reason.startswith(f"[{EMPTY_ANSWER}]") and written._failure == EMPTY_ANSWER
    assert "29일까지만" in written.reason


def test_an_answer_cut_off_at_the_output_limit_is_never_asked_again():
    model = Model("cut")
    written = _ask(model)
    assert not written.answerable and written.reason.startswith(f"[{CUT_OFF}]")
    assert written._failure == CUT_OFF
    assert len(model.sent) == 1


def test_the_sparql_writer_answers_the_part_held_and_the_queryspec_writer_writes_the_asked():
    # The SPARQL writer writes its own query, so it narrows a period to the part the data
    # holds (COVERED); the QuerySpec writer writes the period asked and code says the part
    # held (COVERED would have it write "7월" as 07-01..07-29). Its prompt is byte for byte
    # as pinned (with the terse-join contract, relative periods and "A / B", the code set
    # rule, the lifecycle rule (STICKY), the time breakdown asked only when the question
    # asks one, a population picked first, the top percents of subjects, the question's
    # calendar reference day instead of the data clock, an ask-back option saying the
    # words it leaves unread, words saying who asks setting no condition and written in
    # asked_as, a defined calendar read from the data, explicit record-list sources,
    # explicit denominator populations and the concepts a person defined, named in
    # used_terms or excluded_terms, never written as conditions, and the concepts a key
    # column is or names with each join's cardinality (concepts.md, sent with them only;
    # prompt-ab intent OK 2026-11-28); checked live on a synthetic catalog, 7 of 7).
    # What the question says of whole kinds is written in scopes, quoted (stated_scopes:
    # the default filter's "all customers", every service, a service left out), for the
    # code to read instead of lists of words (hardcoding audit A20-A23; no live prompt-ab),
    # and a number compared with a metric's column listed once in stated (kind number, its
    # op and of), its measure holding its place there (Measure.stated; A32 with A31).
    # A word asked back is said with what it reads as (`reads_as`: a computed figure asked
    # its formula, never which column; asked once more when answered without it, refused
    # when asked so already; computed_terms, 2026-12-04, prompt-ab intent OK on the fixture).
    # Repinned 2026-12-04 at its merge with stated's numbered conditions.
    # Repinned 2026-12-04 for the order a question asks: top.measure and sort name the
    # figure ranked or sorted by, the measures kept in the question's column order; again
    # at its merge with main's output shape and refusal fall-through units.
    # The reference-level join-ID rule is covered by test_intent_join_catalog's synthetic
    # prompt/schema checks; it has no live-model prompt-ab run.
    # Every rule written (system_all); knowledge showing no dynamics and no code set is
    # sent it without those two (test_prompt_rules_shown).
    # Repinned 2026-12-03 (audit A25/A28): periods listed in stated, a two-digit year in
    # year_said; no word list reads them.
    # Repinned 2026-12-04 (audit A26/A27/A29/A30/A31/B24): a period's length, a month's last
    # week, a defined calendar, ages and numbers are written as fields and listed in stated;
    # no word list reads them.
    covered = text("query/semantics/covered")
    assert covered in sparql.system() and covered not in intent.system()
    assert "Write the period the question asks" in intent.system()
    assert (
        hashlib.sha256(intent.system_all().encode()).hexdigest()
        # Repinned 2026-12-03: the rule that a reason's claims are said in `said`, quoted
        # (query/semantics/said.md), so the code holds them to the SQL, the measured days
        # and the rows without reading the words for them (hardcoding audit B18-B23).
        # Repinned 2026-12-04 at the merge with intent's stated scopes and quantities
        # (hardcoding audit A20-A23, A32, A33, A36). Repinned 2026-12-04: the measure's
        # threshold numbers folded into stated's numbered conditions (one list, not two).
        # Repinned 2026-12-04 at its merge with the order a question asks (top.measure,
        # sort), the measures kept in the question's column order. Repinned 2026-12-04:
        # `restricting`, the question's words narrowing its rows, held to the spec's
        # conditions (query/restricting_words.py), a word nothing defines asked back.
        # Repinned 2026-12-05: a refusal for want of data names each missing value in
        # `lacks`, looked up by the code (query/catalog_lacks.py). Repinned 2026-12-05:
        # `outputs`, what the question asks to be shown, its result held to it
        # (query/asked_outputs.py), one no field shows recorded and passed on.
        # Repinned 2026-12-05: the first or last of an order asked with no n, none given
        # earlier, is asked back (how many), never shown whole.
        # Repinned 2026-12-05: a number computed on each row from a given formula is a
        # measure's `expression`, written whole (plan/expression.py). Repinned 2026-12-05: an
        # inner query of its own (compare, top, figures of two) and a measure's `overall`.
        # Repinned 2026-12-05: a number for each value of a column is never assumed
        # (query/semantics/mappings.md). Repinned 2026-12-06: a figure is left out only after
        # its formula or mapping was asked in this conversation and not given.
        # Repinned 2026-12-05: condition trees, an expression's `case`, and `labels` of rows
        # and of groups (plan/conditions.py), a label or a line the question's own.
        # Repinned 2026-12-06: every word the answer still needs asked in one question back.
        # Repinned 2026-12-06: rows picked by a table's key, ties broken by it (top.rows).
        # Repinned 2026-12-06: a definition given in this conversation is referenced by its
        # id and placed by the code (plan/held.py).
        # Repinned 2026-12-06: a group's place among the others by a figure is a place
        # `derive` (rank, dense_rank, percent_rank, cume_dist, ntile), counted before compare.
        # Repinned 2026-12-07: an identifier the question asks shown, the catalog holding
        # more than one column its words could mean and nothing singling one out, is asked
        # back offering those columns, never picked.
        # Repinned 2026-12-08: a term shown with a definition id may be a formula a document
        # writes, minted by code (core.query.document_held), not only the person's; the rule
        # is sent only where one is held.
        # Repinned 2026-12-10: values asked joined into one text are `joined`, the separator
        # the person names in `separator` as written between values, shown by a list
        # measure by that separator; `list` is an array or a JSON array asked (asked_outputs,
        # joined_text).
        # Repinned 2026-12-10: the separator said in the passage the three paths share
        # (query/semantics/separator): the characters between values and whether the
        # person fixed them (`separator_exact`), the list measure's the same characters.
        # Repinned 2026-12-23: a term whose definition reads measures is one of `measures`
        # by its id, its group the question's (query/intent/held-measures); the rule is sent
        # only where one is held, so no request without one changed.
        # Repinned 2026-12-24: what the documents state of the tables read (`document_rules`)
        # is every writer's, a document's statements in its order and read together
        # (query/semantics/document-rules.md); no live prompt-ab, measured on the synthetic
        # businesses, 15 of 30 before and 23 with every statement given.
        # Repinned 2026-12-24: a document's rule says which of its figures it decides
        # (`bears_on`, core.documents.bearings), and what is asked may be said in other words
        # than the document's.
        # Repinned 2026-12-24: `fill` on a breakdown by a registered thing shows every one of
        # them (roster.every), and a document's grouping of a figure is of an answer broken
        # down so, never of the one figure over all (measured on the synthetic businesses:
        # two totals of 30 turns were broken down by grower with every statement given).
        # Repinned 2026-12-24: a figure a document calls unknown while one of its values is
        # missing is `when_missing` (measure.when_missing).
        # Repinned 2026-12-24: a word a document defines is settled by it and never asked
        # back, two documents defining it apart are (also_defined_in), and those tied with
        # the last place are shown where the document says so; how a spec writes what they
        # give is its writer's alone (query/intent/document-figures). Measured on six
        # businesses read for the first time: 7 of 36 turns were asked back, 4 of them a word
        # their documents define.
        # Repinned 2026-12-24: that word in another language, spelling or form is that word.
        # Of the 7 asked back, two were answered right by the spec that was not run: "end of
        # May" of a guide's month-end, "utilisation" of one written in Korean.
        # Repinned 2026-12-25: a term whose definition puts each row in one of the classes a
        # document names divides an answer by its id, and one class's own id keeps its rows
        # (query/intent/held-classes); sent only where one is held, so no request without
        # one changed.
        # Repinned 2026-12-25: a word is assumed only when the question says it and no label
        # says it in any language or form (`assumed_terms`).
        # Repinned 2026-12-25: rows of another table within days of this row's own date are
        # `rows_in` with `start_days` and `end_days`; and what a document says of the figure
        # and the spec does not hold is `rules_unheld`, so another path answers (said in
        # `reason` alone before, and the figure answered without it).
        # Repinned 2026-12-25: how long it is from one moment of a row to another is a number
        # of that row, the expression `elapsed` (query/intent/times): a limit of hours was
        # written as the same day, or left to a path that writes its own SQL. Sent only where
        # a row of the catalog has two dates or times, so no request without them changed.
        # Of twelve turns on four businesses that need one, in three languages: 8 right and
        # none of them by a spec before, 10 right and all of them by a spec with it.
        # Repinned 2026-12-26: a term whose definition keeps things by the rows each has, and
        # one whose number is made of each thing's own, are written by their ids alone
        # (query/intent/held-things); sent only where one is held, so no request without one
        # changed.
        # Repinned 2026-12-25: `sort` orders the rows by several things in turn, a breakdown
        # or a figure each, and those tied for the last place of `top` by what follows it.
        # Repinned 2026-12-25: what a document says of the figure asked is part of it, though
        # the question does not repeat it (query/semantics/document-rules). One sentence told
        # the writer never to add a document's condition the question does not ask for, and
        # the other to hold every one of them: "the question names no cancelled or own
        # account" left out the two its document takes off.
        # Repinned 2026-12-25: of each word read by a guess the writer says whether someone
        # has to set what counts and what else of the catalog it could be (assumed_words): a
        # name that could be nothing else is read and said with the answer, never asked.
        # Repinned 2026-12-25: what the question says of one figure is no condition of the
        # others (semantics/one-figure), told to all three writers.
        # Repinned 2026-12-26: a number brought to a unit on each row before the rows are added
        # up is the expression `rounded`, which a document that says so was left to another
        # path for (`rules_unheld`).
        # Repinned 2026-12-28: a rule the documents state of a term and its definition does not
        # compute is written, asked or left out by what the question says of it
        # (query/intent/held-rules); sent only where one is shown, so no request without one
        # changed.
        == "bbd1d06ae101d860e3147843114402773d0de1f86b89bd629e65c164a156b9e1"
    )


def test_the_sparql_writer_is_told_a_text_date_is_a_plain_string():
    assert "never typed with ^^xsd:date" in sparql.system()


def test_sparql_written_under_answerable_false_is_asked_once_then_taken_or_refused():
    """The reason went on to answer, the verdict did not: asked once which it is."""
    torn = {"answerable": False, "reason": "7/29까지로 답합니다", "sparql": PLAIN}
    model = Model(dict(torn), {"answerable": True, "sparql": PLAIN})
    assert _ask(model).sparql == PLAIN
    assert "answerable이 false인데 sparql을 썼습니다" in model.sent[1][-1]["content"][0]["text"]
    model = Model(dict(torn), dict(torn))
    written = _ask(model)
    assert written.reason.startswith(f"[{CONTRADICTORY}]") and "7/29까지로" in written.reason
    assert written._failure == CONTRADICTORY
    # The model's own refusal is no failure of the loop: said as the model wrote it.
    assert _ask(Model({"answerable": False, "reason": "7월 자료가 없습니다"}))._failure == ""


def test_a_plain_refusal_is_taken_at_once():
    model = Model({"answerable": False, "reason": "매핑에 없는 테이블입니다", "sparql": ""})
    assert _ask(model).reason == "매핑에 없는 테이블입니다" and len(model.sent) == 1


RULE = "A sale of a staff member is no sale."


def _with_a_rule():
    known = SNAPSHOT.model_copy(deep=True)
    known._document_rules = [{"kind": "rule", "about": "Sales", "says": RULE}]
    return known


def test_what_the_sparql_does_not_hold_is_asked_only_where_a_document_says_something():
    """2026-12-25: of 7 answers of this path on three businesses read for the first time, 4
    were wrong, three of them without what a document says of the figure."""

    def schema(known):
        return sparql.tool_spec(known)["toolSpec"]["inputSchema"]["json"]

    assert schema(None) == schema(SNAPSHOT)
    assert "rules_unheld" not in json.dumps(schema(SNAPSHOT))
    shown = schema(_with_a_rule())
    assert "rules_unheld" in shown["required"]
    shown["properties"].pop("rules_unheld")
    shown["required"].remove("rules_unheld")
    assert shown == schema(SNAPSHOT)


@pytest.mark.parametrize(
    ("said", "read"), [([RULE], [RULE]), (RULE, [RULE]), ("", []), (" ", []), ([], [])]
)
def test_sparql_without_a_document_s_rule_is_never_repaired(said, read):
    """It is another figure whatever its other faults: SPARQL holding every rule is."""
    model = Model(
        {"answerable": True, "sparql": TYPED, "rules_unheld": said},
        {"answerable": True, "sparql": PLAIN, "rules_unheld": []},
    )
    written, _ = to_sparql("7월 매출", _with_a_rule(), model, "m", date(2026, 7, 30))
    assert written.answerable and written.rules_unheld == read
    assert (len(model.sent), written.sparql) == ((1, TYPED) if read else (2, PLAIN))


def test_the_reason_is_asked_before_the_verdict():
    # What the question asks the result to show is recorded before the SPARQL showing it
    # (query/asked_outputs.py), and the words narrowing its rows before the SPARQL keeping
    # them (query/restricting_words.py).
    assert list(SparqlAnswer.model_json_schema()["properties"]) == [
        "reason",
        "answerable",
        "outputs",
        "restricting",
        "sparql",
        "headings",
        # What a document says of the figure that the SPARQL does not hold: once written.
        "rules_unheld",
        "undefined",
        "time_axis",
        # What the reason claims, quoted (said.py): after the verdict, which stays the
        # reason's next field.
        "said",
    ]


LINES = table(
    "dw.lines",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("order_id", "string", "identifier"),
        column("line_no", "bigint", "identifier"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
    key_columns=["base_dt", "order_id", "line_no"],
    key_verified=True,
)


def _orders(*metrics):
    from core.knowledge.model import MetricKnowledge

    return snapshot(
        [LINES],
        [],
        [
            MetricKnowledge(
                id=f"dw.lines.{name}",
                name=name,
                label=name,
                table="dw.lines",
                aggregation="count_distinct",
                target_column=target,
                time_column="base_dt",
            )
            for name, target in metrics
        ],
    )


def _count(snap, counted: str) -> str:
    order = f"<{column_property(snap, 'dw.lines', 'order_id')}>"
    return f"SELECT (COUNT({counted}) AS ?n) WHERE {{ ?r {order} ?o }}"


def test_rows_counted_where_a_row_is_not_one_of_what_a_metric_counts_go_back_once():
    """An order of several lines counted by its rows (15 wrong Ontop answers counting a
    payment's lines): sent back naming the metric that counts orders, then taken."""
    known = _orders(("orders", "order_id"))
    rows, ids = _count(known, "DISTINCT ?r"), _count(known, "DISTINCT ?o")
    model = Model({"answerable": True, "sparql": rows}, {"answerable": True, "sparql": ids})
    written, _ = to_sparql("주문 수", known, model, "m", date(2026, 7, 30))
    assert written.sparql == ids
    said = model.sent[1][-1]["content"][0]["text"]
    assert "order_id" in said and "orders" in said


def test_rows_counted_again_after_it_is_said_are_taken_the_question_may_count_rows():
    known = _orders(("orders", "order_id"))
    rows = _count(known, "?r")
    model = Model({"answerable": True, "sparql": rows}, {"answerable": True, "sparql": rows})
    written, _ = to_sparql("행 수", known, model, "m", date(2026, 7, 30))
    assert written.answerable and written.sparql == rows and len(model.sent) == 2


def test_rows_of_a_table_whose_metrics_count_its_whole_key_are_not_sent_back():
    one = LINES.model_copy(update={"key_columns": ["base_dt", "order_id"]})
    known = _orders(("orders", "order_id")).model_copy(update={"tables": [one]})
    model = Model({"answerable": True, "sparql": _count(known, "DISTINCT ?r")})
    written, _ = to_sparql("주문 수", known, model, "m", date(2026, 7, 30))
    assert written.answerable and len(model.sent) == 1


def test_the_sparql_writer_alone_is_told_a_repeated_thing_is_counted_by_its_id():
    """Direct is not: told it, it joined the code dictionary for a code's name (measured)."""
    from core.query import direct

    assert text("query/sparql/counted") in sparql.system() and "COUNT(?row)" in sparql.system()
    assert "rows repeat" not in direct.system()


def test_words_saying_who_asks_set_no_condition_and_are_not_asked_back():
    """The words "(관리자 계정 기준)" are not asked back as a term. Who asks is the
    session's to say; the rule says such words set no row condition."""
    assert "Words saying who is asking or as whom" in intent.system()
    assert "never asked\n  back" in intent.system()
