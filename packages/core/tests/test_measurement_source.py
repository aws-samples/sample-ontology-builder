"""The source of an ad hoc average follows a specific observation, including on a reply."""

import json

import pytest
from test_held_answer import NoModel, Writes
from test_query_semantics import TODAY, column, on_duck, snapshot, table

from core.analysis.json_text import JsonField
from core.knowledge.json_columns import with_field_columns
from core.query.answer import answer
from core.query.firewall import DataScope, visible
from core.query.measurement_source import bind, review
from core.query.spec import QuerySpec
from core.query.terms import with_words
from core.query.told_parts import reply_of, told_with

RATINGS = ["passed", "held", "failed"]
SCALE = "passed = 3, held = 1, failed = 0."
BATCH = table(
    "plant.batches",
    [
        column("id", "bigint", "identifier"),
        column(
            "sheet",
            "string",
            "attribute",
            json_fields=[
                JsonField(path=["grade"], kind="text", seen=3, values=RATINGS, values_complete=True)
            ],
        ),
    ],
    label="Fabrication batches",
    grain="One row per fabricated batch",
    key_columns=["id"],
)
CHECK = table(
    "plant.inspections",
    [column("id", "bigint", "identifier"), column("grade", "string", "dimension", values=RATINGS)],
    label="Receiving inspections",
    grain="One row per inspection",
    key_columns=["id"],
)
PROJECT = snapshot([BATCH, CHECK], base_language="en")
ROWS = {
    BATCH.id: [(1, '{"grade":"passed"}'), (2, '{"grade":"passed"}'), (3, '{"grade":"failed"}')],
    CHECK.id: [(4, "held"), (5, "held"), (6, "held"), (7, "failed")],
}
WRITTEN = {
    "aggregation": "avg",
    "label": "Quality Index",
    "table": CHECK.id,
    "expression": {
        "mapped": {
            "table": CHECK.id,
            "column": "grade",
            "numbers": [{"value": v, "number": n} for v, n in zip(RATINGS, (3, 1, 0), strict=True)],
        }
    },
}


class Reviewer:
    def __init__(self, quote, selected="batches.sheet.grade", *, ambiguous=False):
        self.quote, self.selected, self.ambiguous = quote, selected, ambiguous
        self.requests = []

    def converse(self, **request):
        payload = json.loads(request["messages"][0]["content"][0]["text"])
        self.requests.append(payload)
        decisions = []
        for operand in payload["operands"]:
            options = [s["path"] for s in operand["choices"]]
            decisions.append(
                {
                    "operand": operand["operand"],
                    "choice": None if self.ambiguous else options.index(self.selected),
                    "ambiguous": self.ambiguous,
                    "quote": self.quote,
                }
            )
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "name": "choose_measurement_source",
                                "input": {"decisions": decisions},
                            }
                        }
                    ]
                }
            },
            "usage": {"inputTokens": 12, "outputTokens": 4},
        }


def normal(question, *, reply="", client=None):
    spec = {"answerable": True, "measures": [WRITTEN]}
    answered = (
        [{"term": "Quality Index", "meaning": with_words("A receiving metric.", reply)}]
        if reply
        else []
    )
    engine = Writes([spec])
    return answer(
        question,
        PROJECT,
        client=client or NoModel(),
        model_id="test",
        engine=engine,
        run_sql=on_duck(PROJECT, ROWS),
        today=TODAY,
        answered=answered,
        check=False,
        later=(),
    )


def test_unambiguous_qualified_reply_rebases_the_row_and_only_its_mapped_operand():
    result = normal(
        "Calculate Quality Index. " + SCALE, reply="For the Quality Index, use batches.sheet.grade."
    )
    assert result.status == "answered" and result.engine == "queryspec"
    assert float(result.rows[0][0]) == 2
    assert result.spec.measures[0].table == BATCH.id
    assert result.written.measures[0].expression.mapped.column == "sheet.grade"
    assert (
        result.spec.measures[0].expression.mapped.numbers
        == QuerySpec.model_validate({"answerable": True, "measures": [WRITTEN]})
        .measures[0]
        .expression.mapped.numbers
    )


def test_review_compares_the_original_words_and_renders_the_selected_owner():
    clause = "Use the average grade from fabrication batches"
    client = Reviewer("grade from fabrication batches")
    result = normal("Calculate Quality Index. " + SCALE, reply=clause, client=client)
    assert result.status == "answered" and float(result.rows[0][0]) == 2
    assert len(client.requests) == 1
    assert client.requests[0]["question_and_replies"] == [
        "Calculate Quality Index. " + SCALE,
        clause,
    ]
    assert result.tokens["input"] == 12


@pytest.mark.parametrize(
    ("question", "reply", "quote"),
    [
        (
            "Do not use grade from fabrication batches. Use grade from receiving inspections.",
            "",
            "grade from fabrication batches",
        ),
        (
            "The Display Index uses grade from fabrication batches. "
            "Quality Index uses grade from receiving inspections.",
            "",
            "grade from fabrication batches",
        ),
        (
            "Now use grade from receiving inspections for the Quality Index.",
            "The Quality Index uses grade from fabrication batches.",
            "grade from fabrication batches",
        ),
        (
            "Use grade from receiving inspections; fabrication batches have other outputs.",
            "",
            "grade from receiving inspections; fabrication batches",
        ),
        ("Only give average grade.", "", "fabrication batches"),
    ],
)
def test_a_reviewer_cannot_move_an_operand_using_an_unrelated_or_unquoted_clause(
    question, reply, quote
):
    result = normal(question + " " + SCALE, reply=reply, client=Reviewer(quote))
    assert result.status == "answered" and float(result.rows[0][0]) == 0.75
    assert result.spec.measures[0].table == CHECK.id


def test_ambiguous_observations_offer_visible_paths_then_apply_the_selected_path_without_a_call():
    result = normal(
        "What is the average grade? " + SCALE, client=Reviewer("average grade", ambiguous=True)
    )
    assert result.status == "needs_clarification" and not result.sql
    [option] = [o for o in result.clarification.options if o.refers[0].table == BATCH.id]
    assert option.meaning == "batches.sheet.grade"
    resumed = normal("What is the average grade? " + SCALE, reply=option.meaning)
    assert resumed.status == "answered" and float(resumed.rows[0][0]) == 2


def test_filter_held_field_and_another_source_or_unit_are_never_substitutes():
    spec = QuerySpec.model_validate({"answerable": True, "measures": [WRITTEN]})
    words = "Calculate average grade in fabrication batches. " + SCALE
    view = with_field_columns(
        visible(PROJECT, DataScope(denied_columns=frozenset({BATCH.id + ".sheet"})))
    )
    assert review(view, spec, words) == ()
    with_filter = spec.model_copy(
        update={"measures": [spec.measures[0].model_copy(update={"used_terms": ["pass"]})]}
    )
    assert review(with_field_columns(PROJECT), with_filter, words) == ()
    switched = PROJECT.model_copy(
        update={"tables": [BATCH.model_copy(update={"source_id": "external"}), CHECK]}
    )
    assert review(with_field_columns(switched), spec, words) == ()
    conflicting = CHECK.model_copy(
        update={
            "columns": [CHECK.columns[0], CHECK.columns[1].model_copy(update={"unit": "percent"})]
        }
    )
    other_units = PROJECT.model_copy(update={"tables": [BATCH, conflicting]})
    assert review(with_field_columns(other_units), spec, words) == ()


def test_reviewer_transport_failure_and_malformed_output_preserve_the_author_reading():
    class Transport:
        def converse(self, **_):
            raise TimeoutError

    class Malformed:
        def converse(self, **_):
            return {
                "output": {"message": {"content": [{"toolUse": {"name": "unknown", "input": {}}}]}}
            }

    spec = QuerySpec.model_validate({"answerable": True, "measures": [WRITTEN]})
    with told_with([]):
        cases = review(with_field_columns(PROJECT), spec, "Use the grade from fabrication batches")
        assert len(cases) == 1
        for client in (Transport(), Malformed()):
            got, asking, _ = bind(spec, cases, client, "test")
            assert got is spec and asking is None


def test_a_model_paraphrase_containing_the_user_text_has_its_own_boundary():
    own = "From the original register."
    assert reply_of(with_words("Use the other register. " + own, own)) == own


@pytest.mark.parametrize("reply", ["batches.sheet.grade", "Use batches.sheet.grade."])
def test_a_same_turn_explicit_correction_supersedes_the_original_source_but_an_older_one_does_not(
    reply,
):
    spec = QuerySpec.model_validate({"answerable": True, "measures": [WRITTEN]})
    current = "For Quality Index use inspections.grade."
    given = [{"term": "Quality Index", "meaning": reply}]
    view = with_field_columns(PROJECT)
    for earlier, expected in (([], BATCH.id), (["Quality Index"], CHECK.id)):
        with told_with(given, [current], earlier=earlier):
            cases = review(view, spec, current)
            got, _, _ = bind(spec, cases, None, "m")
            assert got.measures[0].table == expected


def test_retries_preserve_only_the_same_reviewed_operand_and_context():
    from core.query.measurement_source import SourceReview

    spec = QuerySpec.model_validate({"answerable": True, "measures": [WRITTEN]})
    words = "The Quality Index uses the average grade from fabrication batches."
    client = Reviewer("grade from fabrication batches")
    review_state = SourceReview()
    view = with_field_columns(PROJECT)

    def run(candidate, question=words):
        cases = review(view, candidate, question)
        return review_state.bind(candidate, cases, client, "m")[0]

    assert run(spec).measures[0].table == BATCH.id
    assert run(spec.model_copy(update={"limit": 23})).measures[0].table == BATCH.id
    different = spec.model_copy(
        update={"measures": [spec.measures[0].model_copy(update={"aggregation": "sum"})]}
    )
    assert run(different) is different
    assert run(spec, "Use the grade from receiving inspections.") is spec
    assert len(client.requests) == 1


def test_colliding_physical_paths_or_duplicate_output_labels_do_not_bind_to_an_arbitrary_owner():
    spec = QuerySpec.model_validate({"answerable": True, "measures": [WRITTEN]})
    clone = BATCH.model_copy(update={"database": "other", "id": "other.batches"})
    shot = snapshot([BATCH, CHECK, clone], base_language="en")
    words = "For the Quality Index use batches.sheet.grade."
    assert review(with_field_columns(shot), spec, words) == ()
    many = spec.model_copy(update={"measures": spec.measures * 2})
    assert review(with_field_columns(PROJECT), many, words) == ()


def test_source_bound_on_first_reading_survives_a_retry_for_a_stated_number():
    spec = {"answerable": True, "measures": [WRITTEN]}
    first = {
        **spec,
        "stated": [{"kind": "number", "quote": "at most 17 rows", "value": 17, "op": "<="}],
    }
    spec = {**spec, "limit": 17}
    engine = Writes([first, spec])
    chosen = Reviewer("grade from fabrication batches")
    found = answer(
        "The Quality Index uses the average grade from fabrication batches; at most 17 rows. "
        + SCALE,
        PROJECT,
        client=chosen,
        model_id="m",
        engine=engine,
        run_sql=on_duck(PROJECT, ROWS),
        today=TODAY,
        check=False,
        later=(),
    )
    assert len(engine.asked) == 2 and len(chosen.requests) == 1
    assert found.status == "answered" and float(found.rows[0][0]) == 2


@pytest.mark.parametrize(
    ("words", "quote", "selected"),
    [
        (
            "The Quality Index uses grade from fabrication batches.",
            "grade from fabrication batches.",
            True,
        ),
        (
            "The Quality Index uses grade from fabrication batches; "
            "ignore the grade in inspections.",
            "grade from fabrication batches;",
            True,
        ),
        (
            "The Quality Index uses grade from fabrication batches, once per batch.",
            "grade from fabrication batches.",
            False,
        ),
        (
            "The Quality Index uses grade from fabrication batches. "
            "The next step uses a distinct grade.",
            "grade from fabrication batches. The next step",
            False,
        ),
        (
            "The Quality Index uses grade\nfrom fabrication batches.",
            "grade from fabrication batches.",
            False,
        ),
        (
            "Use grade from inspections. Do not use grade from fabrication batches.",
            "grade from fabrication batches.",
            False,
        ),
        (
            "The Display Index uses grade from fabrication batches. "
            "The Quality Index uses grade from receiving inspections.",
            "grade from fabrication batches.",
            False,
        ),
        (
            "The Quality Index uses grade from fabrication batches. "
            "The Display Index uses grade from receiving inspections.",
            "grade from fabrication batches.",
            True,
        ),
    ],
)
def test_a_citation_reaches_its_own_sentence_end_and_never_alters_or_splices_the_source(
    words, quote, selected
):
    client = Reviewer(quote)
    result = normal(words + " " + SCALE, client=client)
    assert result.status == "answered"
    assert result.spec.measures[0].table == (BATCH.id if selected else CHECK.id)
