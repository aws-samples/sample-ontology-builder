"""A QuerySpec refusal for want of data that names what the catalog or this conversation
holds is read once more, told where each is (catalog_lacks.found, answer._spec_path).

BIRD-Interact s2o: turns whose definitions were complete were refused as "data not
available", naming columns and JSON fields the catalog held. Here: a refusal naming a
column, a JSON field path, or a figure the person defined earlier in the conversation
is sent back once and answered; one naming nothing held stands, one model call; a second
refusal stands, never a third call. Made-up tables only."""

from datetime import UTC, date, datetime

from test_query import told
from test_query_semantics import column, snapshot, table

from core.analysis.athena import QueryResult
from core.analysis.json_text import JsonField
from core.knowledge.model import TermKnowledge
from core.query.answer import SPEC_NARROW, answer
from core.query.catalog_lacks import Found, found, held, lacks_all

QUESTION = "How many shipments did each depot send?"
SHIPMENTS = table(
    "ops.shipments",
    [
        column("shipment_id", "string", "identifier"),
        column("depot", "string", "dimension", label="Depot name"),
        column("weight_kg", "double", "measure"),
    ],
)
FLAT = snapshot([SHIPMENTS])
# The same table with a JSON column whose profile lists a nested field.
PACKED = snapshot(
    [
        SHIPMENTS.model_copy(
            update={
                "columns": [
                    *SHIPMENTS.columns,
                    column(
                        "manifest",
                        "string",
                        "attribute",
                        json_fields=[
                            JsonField(path=["crate", "count"], kind="number", seen=5, values=["2"])
                        ],
                    ),
                ]
            }
        )
    ]
)
# A figure the person defined earlier in this conversation (question_terms).
HEAVY = TermKnowledge(
    term="heavy shipment",
    meaning="A shipment whose weight_kg is above 500.",
    source="conversation:c1",
    added_by="u",
    added_at=datetime(2026, 12, 1, tzinfo=UTC),
)
TOLD = FLAT.model_copy(update={"terms": [HEAVY]})


def _refused(*lacks: str) -> dict:
    return {
        "answerable": False,
        "reason": "The data does not hold it.",
        "refused_for": "data",
        "lacks": list(lacks),
    }


ANSWERED = {
    "answerable": True,
    "measures": [{"table": "ops.shipments", "aggregation": "count", "label": "shipments"}],
    "dimensions": [{"table": "ops.shipments", "column": "depot", "label": "depot"}],
}
# Read with the definition: its number held by a condition (told_parts.spec_unheld).
HEAVY_ANSWERED = {
    **ANSWERED,
    "filters": [{"table": "ops.shipments", "column": "weight_kg", "op": ">", "value": "500"}],
}


class _Readings:
    """A spec writer answering each reading in turn (the last again after)."""

    def __init__(self, *specs: dict):
        self.specs, self.calls = list(specs), []

    def converse(self, **request):
        self.calls.append(request)
        spec = self.specs[min(len(self.calls), len(self.specs)) - 1]
        return {
            "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def _answer(knowledge, model, **options):
    return answer(
        QUESTION,
        knowledge,
        client=model,
        model_id="m",
        run_sql=lambda *_: QueryResult(["d0", "m0"], [["North", "3"]], 0),
        today=date(2026, 12, 6),
        **options,
    )


def _sent(result) -> list[tuple[str, dict]]:
    return [(n.code, n.params) for n in result.notes if n.code.startswith("sent_back.")]


def test_a_refusal_naming_a_column_the_catalog_holds_is_read_again_and_answered():
    model = _Readings(_refused("ops.shipments.depot"), ANSWERED)
    result = _answer(FLAT, model)
    assert result.status == "answered", result.message
    assert len(model.calls) == 2
    # Told where it is, as the catalog names it (its label beside).
    assert "- ops.shipments.depot: ops.shipments.depot (Depot name)" in told(model.calls[1])
    assert _sent(result) == [("sent_back.missing_found", {"names": "ops.shipments.depot"})]
    assert "answer.retried_missing_found" in [n.code for n in result.notes]


def test_a_refusal_naming_a_json_field_path_that_exists_is_read_again():
    model = _Readings(_refused("ops.shipments.manifest.crate.count"), ANSWERED)
    result = _answer(PACKED, model)
    assert result.status == "answered", result.message
    assert len(model.calls) == 2
    # The field as the spec names it: a column of its table (json_columns.field_name).
    said = "- ops.shipments.manifest.crate.count: ops.shipments.manifest.crate.count ("
    assert said in told(model.calls[1])


def test_a_refusal_naming_a_figure_defined_earlier_in_the_conversation_is_read_again():
    for knowledge, options in (
        (TOLD, {}),  # a term this conversation taught
        (FLAT, {"answered": [{"term": "heavy shipment", "meaning": "weight_kg above 500"}]}),
    ):
        model = _Readings(_refused("Heavy Shipment"), HEAVY_ANSWERED)
        result = _answer(knowledge, model, **options)
        assert result.status == "answered", result.message
        assert len(model.calls) == 2
        assert "heavy shipment" in told(model.calls[1])


def test_a_refusal_naming_nothing_held_stands_after_one_call():
    for refused in (_refused("ops.shipments.customs_code"), _refused("customs code")):
        model = _Readings(refused, ANSWERED)
        result = _answer(FLAT, model)
        assert result.status == "not_answerable"
        assert len(model.calls) == 1
        assert _sent(result) == []


def test_a_refusal_read_again_into_a_refusal_stands_never_a_third_call():
    model = _Readings(_refused("ops.shipments.depot"))
    result = _answer(FLAT, model)
    assert result.status == "not_answerable"
    assert len(model.calls) == 2
    # The record says what the refusal named, and that it was sent back.
    assert result.spec is not None and result.spec.lacks == ["ops.shipments.depot"]
    assert _sent(result) == [("sent_back.missing_found", {"names": "ops.shipments.depot"})]
    # Over a catalog holding a JSON column, the second refusal goes on as it did before.
    model = _Readings(_refused("ops.shipments.manifest.crate.count"))
    result = _answer(PACKED, model)
    assert len(model.calls) == 2
    assert [f.code for f in result.fallthrough][:1] == [SPEC_NARROW]


# "depot name" in full-width letters, as an input method may write it.
WIDE = "\uff44\uff45\uff50\uff4f\uff54 \uff4e\uff41\uff4d\uff45"


def test_what_holds_a_name_is_found_by_the_catalog_s_own_names():
    # By its table's id or name, its label, in another case or width; each name once.
    assert found(FLAT, ["OPS.SHIPMENTS.DEPOT", "shipments.weight_kg", WIDE]) == [
        Found("OPS.SHIPMENTS.DEPOT", ("ops.shipments.depot (Depot name)",)),
        Found("shipments.weight_kg", ("ops.shipments.weight_kg",)),
        Found(WIDE, ("ops.shipments.depot (Depot name)",)),
    ]
    # A JSON field by its path or its last key; a path into the column itself.
    assert found(PACKED, ["count"]) == [Found("count", ("ops.shipments.manifest.crate.count",))]
    assert found(PACKED, ["manifest.lid.colour"]) == [
        Found("manifest.lid.colour", ("ops.shipments.manifest 안의 경로 lid.colour",))
    ]
    # A term of this conversation, and a word the person defined (answered).
    assert found(TOLD, ["heavy shipment"])[0].where == (
        "용어 'heavy shipment' (이 대화에서 정의함)",
    )
    given = [{"term": "Light shipment", "meaning": "under 10 kg"}]
    assert found(FLAT, ["light shipment"], given)[0].where == (
        "'Light shipment' (이 대화에서 사람이 정의함)",
    )
    # Nothing held: none found, and the absence still proven as before.
    assert found(FLAT, ["ops.shipments.customs_code", "customs code", " "]) == []
    assert lacks_all(FLAT, ["ops.shipments.customs_code"])
    assert held(FLAT, "Depot Name") and not held(FLAT, "customs code")
