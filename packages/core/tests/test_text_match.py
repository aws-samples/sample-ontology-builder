"""A text's containment is read whatever its letters' case, a term contained as a word
of the text, on every path; where some values hold the term only inside a longer word,
the question is asked back with a count for each reading (Synthea: '%Diabetes%' must find
"... type 2 diabetes mellitus", and '%diabetes%' alone counts "Prediabetes" too)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.direct import answer_directly
from core.query.spec import Condition, Measure, QuerySpec
from core.query.text_match import insensitive_like
from core.query.words import is_word_of

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel
from test_query_semantics import _ran, column, loaded, snapshot, table

EDGE = r"[^\p{L}\p{N}]|[ᄀ-ᇿ぀-ヿ㄰-㆏㐀-鿿가-힯]"
WORD = f"'(^|{EDGE})diabetes({EDGE}|$)'"


@pytest.mark.parametrize(
    ("sql", "read"),
    [
        ("SELECT count(*) FROM t WHERE d LIKE '%Diabetes%'", f"REGEXP_LIKE(LOWER(d), {WORD})"),
        # One side in UPPER, the other lowered, must still match.
        ("SELECT 1 FROM t WHERE UPPER(d) LIKE '%DIABETES%'", f"REGEXP_LIKE(LOWER(d), {WORD})"),
        ("SELECT 1 FROM t WHERE NOT d LIKE '%당뇨%'", "NOT LOWER(d) LIKE LOWER('%당뇨%')"),
        ("SELECT 1 FROM t WHERE d LIKE 'E11%'", "LOWER(d) LIKE LOWER('E11%')"),
        ("SELECT 1 FROM t WHERE strpos(upper(d), 'X') > 0", "STRPOS(LOWER(d), LOWER('X'))"),
        # A NOT written before the LIKE is kept, the term a word or not.
        ("SELECT 1 FROM t WHERE d NOT LIKE '%Diabetes%'", f"NOT REGEXP_LIKE(LOWER(d), {WORD})"),
        ("SELECT 1 FROM t WHERE d NOT LIKE '%당뇨%'", "LOWER(d) NOT LIKE LOWER('%당뇨%')"),
        ("SELECT 1 FROM t WHERE d NOT LIKE 'E11%'", "LOWER(d) NOT LIKE LOWER('E11%')"),
        # What is asked of the comparison is asked of all of it.
        (
            "SELECT 1 FROM t WHERE (d NOT LIKE '%Diabetes%') = b",
            f"(NOT REGEXP_LIKE(LOWER(d), {WORD})) = b",
        ),
        (
            "SELECT 1 FROM t WHERE d NOT LIKE '%Diabetes%' IS NULL",
            f"(NOT REGEXP_LIKE(LOWER(d), {WORD})) IS NULL",
        ),
        # An ESCAPE belongs to a LIKE: no word is matched under it.
        (
            "SELECT 1 FROM t WHERE d LIKE '%Diabetes%' ESCAPE '\\'",
            "LOWER(d) LIKE LOWER('%Diabetes%') ESCAPE '\\'",
        ),
        (
            "SELECT 1 FROM t WHERE d NOT LIKE '%10\\%%' ESCAPE '\\'",
            "LOWER(d) NOT LIKE LOWER('%10\\%%') ESCAPE '\\'",
        ),
    ],
)
def test_sql_a_model_wrote_reads_a_containment_whatever_the_case(sql, read):
    assert read in insensitive_like(sql)


@pytest.mark.parametrize(
    "pattern", ["%diabetes%", "%DIABETES%", "Diabet%", "%(disorder)", "%당뇨%", "%type_2%"]
)
@pytest.mark.parametrize("where", ["{}", "customer = 'A' AND {}", "customer = 'B' OR {}"])
def test_what_a_text_does_not_contain_is_every_row_it_does_not_match(pattern, where):
    """The rows a NOT LIKE keeps, and those the LIKE keeps, are the table's between them, as the
    SQL that ran counts them: a NOT lost on the way counted one for the other."""
    db = loaded(CONDITIONS, ROWS)

    def counted(condition: str) -> set[str]:
        sql = f"SELECT patient FROM dw.conditions WHERE {condition}"
        return {str(r[0]) for r in _ran(db, insensitive_like(sql))}

    everyone = {r[0] for r in ROWS["dw.conditions"]}
    of_b = {r[0] for r in ROWS["dw.conditions"] if r[1] == "B"}
    matched = counted(f"description LIKE '{pattern}'")
    assert matched and matched < everyone
    for written in (f"description NOT LIKE '{pattern}'", f"NOT description LIKE '{pattern}'"):
        other = everyone - matched
        expected = {"{}": other, "customer = 'A' AND {}": other - of_b}.get(where, other | of_b)
        assert counted(where.format(written)) == expected, written


def test_an_exact_value_and_a_lowered_containment_are_left_as_written():
    exact = "SELECT 1 FROM t WHERE code = 'E11' AND d IN ('A', 'b')"
    assert insensitive_like(exact) == exact
    lowered = "SELECT 1 FROM t WHERE LOWER(d) LIKE LOWER('E%')"
    assert insensitive_like(lowered) == lowered


@pytest.mark.parametrize(
    ("term", "text", "word"),
    [
        ("diabetes", "Diabetes mellitus type 2 (disorder)", True),
        ("diabetes", "Neuropathy due to type 2 diabetes mellitus", True),
        ("diabetes", "Prediabetes (finding)", False),
        ("diabetes", "Diabetic retinopathy", False),
        ("당뇨", "제2형 당뇨병", True),  # a script without spaces: contained
        # Beside its letters a number or a word of another script stands by itself.
        ("2", "동측 2호", True),
        ("2", "제2공장", True),
        ("2", "第2工場", True),
        ("2", "2号", True),
        ("2", "동측 12호", False),
        ("2", "동측 20호", False),
        ("2", "T2", False),
        ("2", "2nd", False),
        ("2", "동측 12호와 2호", True),
        ("led", "LED조명", True),
        ("led", "고급LED", True),
        ("led", "OLED조명", False),
        ("led", "LED2조명", False),
        ("2호", "동측 2호", True),
        ("2호", "동측 12호", False),
        ("제2", "제20공장", False),
        ("제2", "제2공장", True),
        ("a동", "A동", True),
        ("2 호", "동측 2 호", True),
    ],
)
def test_a_term_is_a_word_at_a_boundary_of_any_script(term, text, word):
    import duckdb

    assert is_word_of(term, text) is word
    # And as SQL reads it, on whichever path it was written.
    sql = insensitive_like(f"SELECT 1 FROM t WHERE d LIKE '%{term}%'").partition("WHERE ")[2]
    said = _said_in_duckdb(sql)
    assert duckdb.execute(f"SELECT {said} FROM (SELECT ? AS d)", [text]).fetchone() == (word,)


def _said_in_duckdb(condition: str) -> str:
    import sqlglot

    return sqlglot.transpile(condition, read="trino", write="duckdb")[0]


def test_the_sql_path_runs_its_containment_as_a_word_whatever_the_case():
    written = "SELECT COUNT(*) AS n FROM dw.sales WHERE country_cd LIKE '%Kr%'"
    model = FakeModel({"answerable": True, "sql": written, "reason": "r"})
    ran: list[str] = []

    def run(table, sql, *checked):
        ran.append(sql)
        return QueryResult(["n"], [["3"]], 0)

    answer_directly(
        "한국 매출 건수", SNAPSHOT, client=model, model_id="m", run_sql=run,
        today=date(2026, 9, 30),
    )  # fmt: skip
    assert ran and "REGEXP_LIKE(LOWER(country_cd)" in ran[0]


CONDITIONS = snapshot(
    [
        table(
            "dw.conditions",
            [
                column("patient", "string", "identifier"),
                column("customer", "string", "code"),
                column("description", "string", "attribute"),
            ],
        )
    ]
)
ROWS = {
    "dw.conditions": [
        ("p1", "A", "Diabetes mellitus type 2 (disorder)"),
        ("p2", "A", "Neuropathy due to type 2 diabetes mellitus (disorder)"),
        ("p3", "A", "Prediabetes (finding)"),
        ("p4", "A", "Prediabetes (finding)"),
        ("p5", "A", "Diabetic retinopathy (disorder)"),
        ("p6", "A", "Hyperglycemia (disorder)"),
        ("p7", "B", "Prediabetes (finding)"),
        ("p8", "A", "제2형 당뇨병"),
    ]
}


def _asked(
    question: str, pattern: str, customer: str | None = None, chosen=(), response_language=None
):
    db = loaded(CONDITIONS, ROWS)
    filters = [Condition(table="dw.conditions", column="description", op="like", value=pattern)]
    if customer:
        filters.append(Condition(table="dw.conditions", column="customer", op="=", value=customer))
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.conditions", column="patient", aggregation="count_distinct",
                    label="환자 수")
        ],
        filters=filters,
    )  # fmt: skip
    ran: list[str] = []

    def run(_t, sql, *c):
        ran.append(sql)
        return QueryResult(
            ["m0"], [[None if v is None else str(v) for v in r] for r in _ran(db, sql)], 0
        )

    found = answer(
        question, CONDITIONS, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=run, today=date(2026, 10, 22), chosen=chosen, response_language=response_language,
    )  # fmt: skip
    return found, ran


@pytest.mark.parametrize(("language", "opening"), [("en", "Some values"), ("ja", "「diabetes」")])
def test_match_choices_localize_the_host_words_and_keep_the_values_and_meanings(language, opening):
    original, _ = _asked("당뇨병 환자 수", "%diabetes%")
    localized, _ = _asked("당뇨병 환자 수", "%diabetes%", response_language=language)
    assert localized.clarification.question.startswith(opening)
    for before, after in zip(
        original.clarification.options, localized.clarification.options, strict=True
    ):
        assert after.meaning == before.meaning
        assert after.refers == before.refers
        assert after.description == before.description
        assert after.label != before.label


def test_values_holding_the_term_only_inside_a_longer_word_are_asked_with_each_count():
    found, _ = _asked("당뇨병 환자 수", "%diabetes%")
    assert found.status == "needs_clarification" and found.rows == []
    words, held = found.clarification.options
    assert "(2)" in words.label and words.refers[0].values == [
        "Diabetes mellitus type 2 (disorder)",
        "Neuropathy due to type 2 diabetes mellitus (disorder)",
    ]
    # Over every customer's rows: p3, p4 and p7 hold prediabetes.
    assert "(5:" in held.label and "Prediabetes (finding)" in held.label
    assert "Prediabetes (finding)" in held.refers[0].values
    assert "Diabetic retinopathy (disorder)" not in held.refers[0].values  # no "diabetes"


def test_the_values_are_read_over_the_answer_s_own_rows():
    """The probe does not keep the like alone, saying customer B's prediabetes of customer
    A's answer. Customer B alone holds none as a word: no option of
    words, the reading of the rows asked is the one held."""
    found, ran = _asked("고객 A 당뇨병 환자 수", "%diabetes%", customer="A")
    words, held = found.clarification.options
    assert "(2)" in words.label and "(4:" in held.label
    assert all("customer" in sql for sql in ran)


def test_a_term_no_value_holds_inside_a_longer_word_is_answered_and_its_values_said():
    found, _ = _asked("고혈당 환자 수", "%hyperglycemia%")
    assert found.status == "answered" and found.rows == [["1"]]
    [said] = [n for n in found.notes if n.code == "filter.matched_values"]
    assert said.params["n"] == "1" and "Hyperglycemia (disorder)" in said.text


def test_a_term_of_a_script_without_spaces_is_contained():
    found, _ = _asked("당뇨병 환자 수", "%당뇨%")
    assert found.status == "answered" and found.rows == [["1"]]


def test_a_reading_picked_is_counted_as_its_exact_values():
    from core.query.matched_values import chosen_marker
    from core.query.spec import TermRef

    picked = TermRef(
        table="dw.conditions", column="description",
        values=["Diabetes mellitus type 2 (disorder)",
                "Neuropathy due to type 2 diabetes mellitus (disorder)"],
    )  # fmt: skip
    marker = chosen_marker(picked, "diabetes")
    found, _ = _asked("당뇨병 환자 수", "%diabetes%", chosen=(marker,))
    assert found.status == "answered" and found.rows == [["2"]]
    assert "filter.matched_picked" in {n.code for n in found.notes}
    # A later question of another term on the same column is its own, never the reading
    # picked for "diabetes".
    other, _ = _asked("고혈당 환자 수", "%hyperglycemia%", chosen=(marker,))
    assert other.status == "answered" and other.rows == [["1"]]
    assert "filter.matched_picked" not in {n.code for n in other.notes}


class Readings(FakeModel):
    """Writes each spec in turn (the last one again after them)."""

    def __init__(self, *specs: QuerySpec):
        super().__init__(specs[0].model_dump(mode="json"))
        self.specs = [s.model_dump(mode="json") for s in specs]

    def converse(self, **request):
        self.spec = self.specs[min(len(self.calls), len(self.specs) - 1)]
        return super().converse(**request)


def test_a_containment_matching_several_values_is_read_again_with_them_by_group():
    """The question "2형 당뇨 환자의 성별 분포" written as '%type 2%' over descriptions the
    catalog lists none of would also count another type-2 condition. The values it matched
    are sent back once; the reading picks the exact value."""
    from core.knowledge.model import JoinKnowledge
    from core.query.spec import Dimension

    known = snapshot(
        [
            table(
                "dw.conditions",
                [
                    column("patient", "string", "identifier"),
                    column("description", "string", "attribute"),
                ],
            ),
            table(
                "dw.patients",
                [column("id", "string", "identifier"), column("gender", "string", "code")],
                key_columns=["id"],
                key_verified=True,
            ),
        ]
    ).model_copy(
        update={
            "joins": [
                JoinKnowledge(
                    id="j", child_table="dw.conditions", parent_table="dw.patients",
                    pairs=[("patient", "id")], cardinality="N:1", inner_safe=True,
                )
            ]
        }
    )  # fmt: skip
    rows = {
        "dw.conditions": [
            ("p1", "Diabetes mellitus type 2 (disorder)"),
            ("p2", "Diabetes mellitus type 2 (disorder)"),
            ("p3", "Neuropathy due to type 2 diabetes mellitus (disorder)"),
            ("p4", "Mucopolysaccharidosis type 2 (disorder)"),
        ],
        "dw.patients": [("p1", "F"), ("p2", "M"), ("p3", "F"), ("p4", "M")],
    }
    db = loaded(known, rows)

    def asked(condition: Condition) -> QuerySpec:
        return QuerySpec(
            answerable=True,
            measures=[
                Measure(table="dw.conditions", column="patient", aggregation="count_distinct",
                        label="환자 수")
            ],
            dimensions=[Dimension(table="dw.patients", column="gender", label="성별")],
            filters=[condition],
        )  # fmt: skip

    guessed = asked(
        Condition(table="dw.conditions", column="description", op="like", value="%type 2%")
    )
    exact = asked(
        Condition(
            table="dw.conditions", column="description", op="in",
            value=["Diabetes mellitus type 2 (disorder)",
                   "Neuropathy due to type 2 diabetes mellitus (disorder)"],
        )
    )  # fmt: skip
    model = Readings(guessed, exact)
    found = answer(
        "2형 당뇨 환자의 성별 분포는?", known, client=model, model_id="m",
        run_sql=lambda _t, sql, *c: QueryResult(
            ["d0", "m0"], [[None if v is None else str(v) for v in r] for r in _ran(db, sql)], 0
        ),
        today=date(2026, 10, 22),
    )  # fmt: skip
    assert len(model.calls) == 2
    sent = str(model.calls[1]["messages"])
    assert "Mucopolysaccharidosis type 2 (disorder)" in sent and "op in" in sent
    assert found.status == "answered" and sorted(found.rows) == [["F", "2"], ["M", "1"]]
    assert "answer.retried_matched_values" in {n.code for n in found.notes}


TANKS = {
    "dw.depot": [("F1", "동측"), ("F2", "서측")],
    "dw.bay": [
        ("N1", "동측 1호", "F1"),
        ("N2", "동측 2호", "F1"),
        ("N12", "동측 12호", "F1"),
        ("M2", "서측 2호", "F2"),
    ],
    # Fish moved: from, to, how many.
    "dw.moved": [
        ("N1", "N2", 900),
        ("N12", "N2", 53),
        ("N2", "N12", 70),
        ("N2", "M2", 20),
        ("N1", "N12", 6),
    ],
}


def _moved(term: str, *, at_the_figure: bool = False):
    """How many boxes were moved to the bays of 동측 whose name says `term`: a bay is read by
    the relationship of the move's end, one of two."""
    from core.knowledge.model import JoinKnowledge

    def to(child: str, parent: str, column_of: str, id: str) -> JoinKnowledge:
        return JoinKnowledge(
            id=id, child_table=child, parent_table=parent, pairs=[(column_of, "id")],
            cardinality="N:1", inner_safe=True,
        )  # fmt: skip

    named = [column("id", "string", "identifier"), column("name", "string", "attribute")]
    depot = [*named, column("depot", "string", "identifier")]
    move = [column(c, "string", "identifier") for c in ("bay_from", "bay_to")]
    key = {"key_columns": ["id"], "key_verified": True}
    known = snapshot(
        [
            table("dw.depot", named, **key),
            table("dw.bay", depot, **key),
            table("dw.moved", [*move, column("boxes", "bigint", "measure")]),
        ]
    ).model_copy(
        update={
            "joins": [
                to("dw.moved", "dw.bay", "bay_from", "from"),
                to("dw.moved", "dw.bay", "bay_to", "to"),
                to("dw.bay", "dw.depot", "depot", "of"),
            ]
        }
    )
    bay = Condition(table="dw.bay", column="name", via=["to"], op="like", value=f"%{term}%")
    figure = Measure(
        table="dw.moved", column="boxes", aggregation="sum", label="boxes",
        filters=[bay] if at_the_figure else [],
    )  # fmt: skip
    of_the_depot = Condition(
        table="dw.depot", column="name", via=["to", "of"], op="=", value="동측"
    )
    spec = QuerySpec(
        answerable=True,
        measures=[figure],
        filters=[of_the_depot] if at_the_figure else [of_the_depot, bay],
    )
    db = loaded(known, TANKS)
    return answer(
        "동측의 그 칸으로 옮긴 상자는?", known, client=FakeModel(spec.model_dump(mode="json")),
        model_id="m", today=date(2026, 12, 30),
        run_sql=lambda _t, sql, *c: QueryResult(
            ["m0"], [[None if v is None else str(v) for v in r] for r in _ran(db, sql)], 0
        ),
    )  # fmt: skip


@pytest.mark.parametrize("at_the_figure", [False, True])
@pytest.mark.parametrize(
    ("term", "boxes", "bays"),
    [("2", "953", "동측 2호"), ("12", "76", "동측 12호"), ("2호", "953", "동측 2호")],
)
def test_a_number_beside_letters_is_found_and_what_it_matched_is_said(
    term, boxes, bays, at_the_figure
):
    """The names are read over the moves counted, by the relationship the condition names: of the
    bays alone there was no such way, and nothing was said of what had matched."""
    found = _moved(term, at_the_figure=at_the_figure)
    assert (found.status, found.rows) == ("answered", [[boxes]])
    [said] = [n for n in found.notes if n.code == "filter.matched_values"]
    assert said.params["values"] == bays


def test_an_option_s_count_is_said_group_by_group():
    from core.query.matched_values import _figure

    assert _figure([["F", "3"], ["M", "3"]]) == "F 3, M 3"
    assert _figure([["7"]]) == "7"


def _gendered():
    from core.knowledge.model import JoinKnowledge

    known = snapshot(
        [
            table(
                "dw.conditions",
                [
                    column("patient", "string", "identifier"),
                    column("description", "string", "attribute"),
                ],
            ),
            table(
                "dw.patients",
                [column("id", "string", "identifier"), column("gender", "string", "code")],
                key_columns=["id"],
                key_verified=True,
            ),
        ]
    ).model_copy(
        update={
            "joins": [
                JoinKnowledge(
                    id="j", child_table="dw.conditions", parent_table="dw.patients",
                    pairs=[("patient", "id")], cardinality="N:1", inner_safe=True,
                )
            ]
        }
    )  # fmt: skip
    rows = {
        "dw.conditions": [
            ("p1", "Diabetes mellitus type 2 (disorder)"),
            ("p2", "Diabetes mellitus type 2 (disorder)"),
            ("p3", "Neuropathy due to type 2 diabetes mellitus (disorder)"),
        ],
        "dw.patients": [("p1", "F"), ("p2", "M"), ("p3", "F")],
    }
    return known, loaded(known, rows)


def test_a_fragment_cut_out_of_a_word_is_read_as_contained_never_asked():
    """'%iabetes mellitus type 2%' (the first letter dropped to dodge its case) is held as
    a word nowhere, and is not asked back with one option. A term a word
    of none of the values holding it is read as those values, said."""
    from core.query.spec import Dimension

    known, db = _gendered()
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.conditions", column="patient", aggregation="count_distinct",
                    label="환자 수")
        ],
        dimensions=[Dimension(table="dw.patients", column="gender", label="성별")],
        filters=[Condition(table="dw.conditions", column="description", op="like",
                           value="%iabetes mellitus type 2%")],
    )  # fmt: skip
    model = FakeModel(spec.model_dump(mode="json"))
    found = answer(
        "2형 당뇨 환자의 성별 분포는?", known, client=model, model_id="m",
        run_sql=lambda _t, sql, *c: QueryResult(
            ["d0", "m0"], [[None if v is None else str(v) for v in r] for r in _ran(db, sql)], 0
        ),
        today=date(2026, 10, 23),
    )  # fmt: skip
    assert found.status == "answered" and sorted(found.rows) == [["F", "1"], ["M", "1"]]
    [said] = [n for n in found.notes if n.code == "filter.matched_values"]
    assert said.params["values"] == "Diabetes mellitus type 2 (disorder)"
    assert len(model.calls) == 1  # one value: nothing to read again


def test_no_question_back_is_asked_with_fewer_than_two_readings():
    from core.query.matched_values import match_check

    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.conditions", aggregation="count", label="n")],
        filters=[Condition(table="dw.conditions", column="description", op="like",
                           value="%iabetes%")],
    )  # fmt: skip
    rows = [["Diabetes mellitus type 2 (disorder)", "2"], ["Prediabetes (finding)", "1"]]
    notes, asking = match_check(spec, lambda s: rows)
    assert asking is None
    assert [n.code for n in notes] == ["filter.matched_values"]


def _by_gender(condition: Condition) -> QuerySpec:
    from core.query.spec import Dimension

    return QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.conditions", column="patient", aggregation="count_distinct",
                    label="환자 수")
        ],
        dimensions=[Dimension(table="dw.patients", column="gender", label="성별")],
        filters=[condition],
    )  # fmt: skip


def _gendered_more():
    known, _ = _gendered()
    rows = {
        "dw.conditions": [
            ("p1", "Diabetes mellitus type 2 (disorder)"),
            ("p2", "Diabetes mellitus type 2 (disorder)"),
            ("p3", "Neuropathy due to type 2 diabetes mellitus (disorder)"),
            ("p4", "Mucopolysaccharidosis type 2 (disorder)"),
        ],
        "dw.patients": [("p1", "F"), ("p2", "M"), ("p3", "F"), ("p4", "M")],
    }
    return known, loaded(known, rows)


FRAGMENT = Condition(table="dw.conditions", column="description", op="like", value="%ype 2%")
EXACT = Condition(
    table="dw.conditions", column="description", op="in",
    value=["Diabetes mellitus type 2 (disorder)"],
)  # fmt: skip


def _ask(model: FakeModel):
    known, db = _gendered_more()
    return answer(
        "2형 당뇨 환자의 성별 분포는?", known, client=model, model_id="m",
        run_sql=lambda _t, sql, *c: QueryResult(
            ["d0", "m0"], [[None if v is None else str(v) for v in r] for r in _ran(db, sql)], 0
        ),
        today=date(2026, 10, 23),
    )  # fmt: skip


def test_a_fragment_holding_several_values_is_read_again_with_them_never_taken_whole():
    """'%ype 2%' is not read as every value holding it, type-2 complications and another
    type-2 condition among them. Its values are sent back; the
    reading names those the question means."""
    model = Readings(_by_gender(FRAGMENT), _by_gender(EXACT))
    found = _ask(model)
    assert len(model.calls) == 2
    sent = str(model.calls[1]["messages"])
    assert "Mucopolysaccharidosis type 2 (disorder)" in sent
    assert found.status == "answered" and sorted(found.rows) == [["F", "1"], ["M", "1"]]


def test_the_values_are_read_again_even_after_a_compile_retry_one_reading_more():
    """The second reading spent on a compile failure: the values are still read again,
    in one reading more (three model calls, the third only for the values)."""
    broken = _by_gender(
        Condition(table="dw.conditions", column="no_such_column", op="=", value="x")
    )
    model = Readings(broken, _by_gender(FRAGMENT), _by_gender(EXACT))
    found = _ask(model)
    assert len(model.calls) == 3
    assert found.status == "answered" and sorted(found.rows) == [["F", "1"], ["M", "1"]]


def test_the_like_field_tells_the_writer_to_write_whole_words():
    from core.query.spec import Condition as C

    said = C.model_fields["value"].description or ""
    assert "대소문자를 가리지 않고" in said and "낱말마다 조건" in said


def test_the_values_are_read_again_before_any_question_back():
    """'%diabetes%' written for "2형 당뇨" (the catalog listing no descriptions) does not
    ask whether to count Prediabetes, leaving "2형" unapplied. The values are
    read again first, said as the column's measured values; the exact type-2 reading is
    answered and nothing is asked."""
    known, _ = _gendered()
    rows = {
        "dw.conditions": [
            ("p1", "Diabetes mellitus type 2 (disorder)"),
            ("p2", "Diabetes mellitus type 2 (disorder)"),
            ("p3", "Neuropathy due to type 2 diabetes mellitus (disorder)"),
            ("p4", "Diabetes mellitus type 1 (disorder)"),
            ("p5", "Prediabetes (finding)"),
            ("p6", "Prediabetes (finding)"),
        ],
        "dw.patients": [("p1", "F"), ("p2", "M"), ("p3", "F"), ("p4", "M"), ("p5", "F"),
                        ("p6", "M")],
    }  # fmt: skip
    db = loaded(known, rows)
    whole = Condition(table="dw.conditions", column="description", op="like", value="%diabetes%")
    exact = Condition(
        table="dw.conditions", column="description", op="in",
        value=["Diabetes mellitus type 2 (disorder)",
               "Neuropathy due to type 2 diabetes mellitus (disorder)"],
    )  # fmt: skip
    model = Readings(_by_gender(whole), _by_gender(exact))
    found = answer(
        "2형 당뇨 환자의 성별 분포는?", known, client=model, model_id="m",
        run_sql=lambda _t, sql, *c: QueryResult(
            ["d0", "m0"], [[None if v is None else str(v) for v in r] for r in _ran(db, sql)], 0
        ),
        today=date(2026, 10, 23),
    )  # fmt: skip
    assert len(model.calls) == 2
    sent = str(model.calls[1]["messages"])
    assert "측정한 값" in sent and "Prediabetes (finding)" in sent
    assert "Diabetes mellitus type 1 (disorder)" in sent
    assert found.status == "answered" and found.clarification is None
    assert sorted(found.rows) == [["F", "2"], ["M", "1"]]
