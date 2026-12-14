"""A follow-up's edit of the QuerySpec shown before it, typed (spec_edit.py): the writer's
record of what it removes or replaces, the spec held to the rest of it by structure, sent
back once and said; the previous spec shown with its held definitions as references.
Scripted engines, no model."""

import json
from dataclasses import dataclass, field

from test_held_answer import BY_CUSTOMER, NoModel, by_customer
from test_plan_held import RISK, ROWS, SCORE_WORDS, SOURCE, SWAPPED, avg_of, score, spec
from test_query_semantics import TODAY, on_duck, snapshot

from core.knowledge.model import TermKnowledge
from core.query.answer import answer
from core.query.engines import Authored, SpecRequest
from core.query.held import HeldDefinition
from core.query.intent import to_spec, written
from core.query.plan.held import placed
from core.query.previous_answer import PreviousAnswer, following, payload
from core.query.spec import QuerySpec
from core.query.spec_edit import (
    SpecChange,
    SpecEdit,
    edit_of,
    redefined,
    unkept,
    unkept_message,
)

AUG = {"start": "2026-08-01", "end": "2026-08-31", "quote": "2026년 8월"}
JUL = {"start": "2026-07-01", "end": "2026-07-31", "quote": "2026년 7월"}
SEGMENT_A = {"table": "bank.risk", "column": "segment", "op": "=", "value": "A"}
COUNT = {"table": "bank.risk", "aggregation": "count", "label": "n"}


def held_spec(d: HeldDefinition, **fields) -> QuerySpec:
    """The spec shown before: its definition placed and tagged, as an answer stores it."""
    written_spec = spec(measures=[avg_of({"definition": d.id})], dimensions=BY_CUSTOMER, **fields)
    return placed(written_spec, {d.id: d}).spec


def change(part: str) -> SpecChange:
    return SpecChange(part=part)


# What an edit keeps.


def test_an_edit_adding_a_period_and_a_condition_keeps_everything():
    d = score()
    before = held_spec(d)
    after = held_spec(d, period=AUG, filters=[SEGMENT_A])
    assert unkept(before, after, []) == []
    # Written as the writer reads it (the reference, not the tagged node): the same.
    as_written = spec(measures=[avg_of({"definition": d.id})], dimensions=BY_CUSTOMER)
    assert unkept(before, as_written, []) == []


def test_the_definition_written_otherwise_is_lost_unless_listed():
    d = score()
    before = held_spec(d)
    by_hand = spec(measures=[avg_of(SWAPPED)], dimensions=BY_CUSTOMER)
    lost = unkept(before, by_hand, [], {d.id: d})
    assert "definition 'risk score'" in lost and any(p.startswith("measure") for p in lost)
    assert unkept(before, by_hand, [change("definition"), change("measures")]) == []


def test_a_period_changed_or_dropped_is_lost_its_quote_aside():
    d = score()
    before = held_spec(d, period=JUL)
    assert unkept(before, held_spec(d, period=JUL | {"quote": "7월 2026"}), []) == []
    [moved] = unkept(before, held_spec(d, period=AUG), [])
    assert moved.startswith("period") and "2026-07-01" in moved
    assert unkept(before, held_spec(d), []) != []
    assert unkept(before, held_spec(d, period=AUG), [change("period")]) == []


def test_a_condition_every_row_holds_dropped_or_changed_is_lost():
    d = score()
    before = held_spec(d, filters=[SEGMENT_A])
    other = SEGMENT_A | {"value": "B"}
    assert unkept(before, held_spec(d, filters=[other]), []) == ["condition segment = A"]
    assert unkept(before, held_spec(d), []) == ["condition segment = A"]
    assert unkept(before, held_spec(d, filters=[other]), [change("subject")]) == []


def test_a_dimension_dropped_is_lost_one_added_is_not():
    d = score()
    before = held_spec(d)
    month = {"table": "bank.risk", "column": "month", "time_grain": "month", "label": "m"}
    assert unkept(before, held_spec(d).model_copy(update={"dimensions": []}), []) == [
        "dimension customer_id"
    ]
    wider = spec(measures=[avg_of({"definition": d.id})], dimensions=[*BY_CUSTOMER, month])
    assert unkept(before, wider, []) == []


def test_the_order_and_the_top_kept_by_the_measure_they_rank_by():
    d = score()
    top = {"n": 2}
    before = held_spec(d, top=top)
    # A measure added before it: the top still ranks by the same measure, read by what it is.
    moved = spec(
        measures=[COUNT, avg_of({"definition": d.id})],
        dimensions=BY_CUSTOMER,
        top={"n": 2, "measure": 1},
    )
    assert unkept(before, moved, []) == []
    assert unkept(before, held_spec(d, top={"n": 2, "lowest": True}), []) == ["order"]
    assert unkept(before, held_spec(d, top={"n": 3}), []) == ["top 2"]
    assert unkept(before, held_spec(d, top={"n": 3}), [change("limit")]) == []
    assert unkept(before, held_spec(d), []) == ["order", "top 2"]


def _listing(separator: str) -> QuerySpec:
    listed = {
        "table": "bank.risk",
        "aggregation": "list",
        "column": "customer_id",
        "separator": separator,
        "label": "customers",
    }
    return spec(measures=[listed])


def test_a_list_measure_keeps_the_characters_it_joined_by_unless_listed():
    # The characters the person saw between the values, whether they fixed them or named
    # the mark alone (the 2026-12-10 decision after lf1/lf2): part of what it computes.
    for shown in (", ", ",", "\t", ""):
        assert unkept(_listing(shown), _listing(shown), []) == []
    before = _listing(", ")
    for other in (",", " , ", "; ", "\t", ""):
        assert unkept(before, _listing(other), []) == ["measure list(customer_id)"]
    assert unkept(_listing(","), before, []) == ["measure list(customer_id)"]
    assert unkept(before, _listing(","), [change("measures")]) == []


def test_a_record_is_read_leniently():
    assert edit_of(None) is None
    found = edit_of(
        {"edits_previous": True, "changed": [{"part": "period"}, "x", {"part": 3}, {"part": "?"}]}
    )
    assert found == SpecEdit(edits_previous=True, changed=[change("period"), change("?")])
    # A part named otherwise lists nothing the check reads.
    d = score()
    assert unkept(held_spec(d, period=JUL), held_spec(d), [change("?")]) != []
    assert "[edit.unkept]" in unkept_message(["top 2"])


# What the writer is shown and asked.


class Model:
    def __init__(self, *inputs):
        self.inputs = iter(inputs)
        self.calls: list[dict] = []

    def converse(self, **request):
        self.calls.append(request)
        return {
            "output": {"message": {"content": [{"toolUse": {"input": next(self.inputs)}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def _held_snapshot(d: HeldDefinition):
    term = TermKnowledge(
        term="risk score",
        meaning=SCORE_WORDS,
        source=SOURCE,
        added_by="u",
        added_at=TODAY,
        held=d.model_dump(mode="json"),
    )
    return snapshot([RISK]).model_copy(update={"terms": [term]})


def test_the_previous_spec_is_shown_with_its_definition_as_the_reference():
    d = score()
    before = held_spec(d)
    assert before.measures[0].expression.held == d.tag()
    with following(PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=before)):
        shown = payload("spec")["previous_answer"]["spec"]
    assert shown["measures"][0]["expression"] == {"definition": d.id}
    assert "held" not in json.dumps(shown) and "0.6" not in json.dumps(shown)


def test_the_writer_records_its_edit_beside_the_spec_it_writes():
    d = score()
    before = held_spec(d)
    edited = by_customer({"definition": d.id}) | {
        "period": AUG,
        "edits_previous": True,
        "changed": [{"part": "period", "previous": "", "now": "2026-08"}],
    }
    model = Model(edited)
    previous = PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=before)
    with following(previous):
        found, _, edit = written("and in August 2026?", _held_snapshot(d), model, "m", TODAY)
    assert found.period is not None and found.measures[0].expression.definition == d.id
    assert edit == SpecEdit(edits_previous=True, changed=[SpecChange(part="period", now="2026-08")])
    tool = model.calls[0]["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert {"edits_previous", "changed"} <= set(tool["properties"])
    # SQL another path wrote: edits_previous alone, as before; none before: neither.
    sql = PreviousAnswer(question="q", engine="direct", sql="SELECT 1")
    for given in (sql, None):
        model = Model(by_customer({"definition": d.id}))
        with following(given):
            to_spec("average risk score", _held_snapshot(d), model, "m", TODAY)
        tool = model.calls[0]["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
        assert "changed" not in tool["properties"]
        assert ("edits_previous" in tool["properties"]) == (given is not None)


# On the answer path.


@dataclass
class Edits:
    """An engine writing the specs given in turn (the last again), each a follow-up's edit
    with its record."""

    specs: list[tuple[dict, list[SpecChange]]]
    name: str = "scripted"
    asked: list[SpecRequest] = field(default_factory=list)

    def author(self, request: SpecRequest) -> Authored:
        self.asked.append(request)
        given, changed = self.specs[min(len(self.asked), len(self.specs)) - 1]
        edit = SpecEdit(edits_previous=True, changed=changed)
        return Authored(QuerySpec.model_validate(given), {}, edit=edit)


def _followed(engine: Edits, d: HeldDefinition, before: QuerySpec, question: str):
    snap = _held_snapshot(d)
    previous = PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=before)
    with following(previous):
        return answer(
            question,
            snap,
            client=NoModel(),
            model_id="m",
            engine=engine,
            run_sql=on_duck(snap, ROWS),
            today=TODAY,
            answered=[{"term": "risk score", "meaning": SCORE_WORDS, "asked": "formula"}],
            later=(),
            check=False,
        )


def test_an_edit_dropping_the_definition_is_sent_back_once_and_said():
    d = score()
    before = held_spec(d)
    dropped = {"answerable": True, "measures": [COUNT], "dimensions": BY_CUSTOMER}
    kept = {
        "answerable": True,
        "measures": [avg_of({"definition": d.id}), COUNT],
        "dimensions": BY_CUSTOMER,
    }
    engine = Edits([(dropped, []), (kept, [])])
    found = _followed(engine, d, before, "and how many rows each?")
    assert found.status == "answered" and len(engine.asked) == 2
    sent = str(engine.asked[1].failed[1])
    assert "[edit.unkept]" in sent and "risk score" in sent
    assert "sent_back.unkept" in [n.code for n in found.notes]
    assert found.spec.measures[0].expression.held == d.tag()


def test_a_follow_up_asking_back_is_asked_on_its_first_reading_never_held_as_an_edit():
    # A question back keeps no part of the spec before it: it asks. Read as an edit
    # dropping every part, it was sent back to keep them and never asked (BIRD-Interact
    # 2026-12-06/07: 15 follow-ups over five full runs ended "records.source_required").
    d = score()
    asking = {
        "answerable": False,
        "clarify": {
            "kind": "term",
            "term": "CSR",
            "question": "How is CSR calculated?",
            "reads_as": "computed",
        },
    }
    engine = Edits([(asking, [])])
    found = _followed(engine, d, held_spec(d), "and their CSR?")
    assert found.status == "needs_clarification" and len(engine.asked) == 1
    assert found.clarification is not None and found.clarification.term == "CSR"
    assert "sent_back.unkept" not in [n.code for n in found.notes]


def test_an_edit_keeping_the_definition_is_answered_on_the_first_reading():
    d = score()
    kept = {
        "answerable": True,
        "measures": [avg_of({"definition": d.id}), COUNT],
        "dimensions": BY_CUSTOMER,
    }
    engine = Edits([(kept, [])])
    found = _followed(engine, d, held_spec(d), "and how many rows each?")
    assert found.status == "answered" and len(engine.asked) == 1
    assert "sent_back.unkept" not in [n.code for n in found.notes]


# A definition redefined since the answer before.

REDEFINED = "risk score = 0.4 x behaviour + 0.6 x relation"


def test_a_definition_redefined_since_the_answer_before_is_named():
    old, new = score(), score(REDEFINED, SWAPPED)
    assert old.id == new.id and old.digest() != new.digest()
    before, now = held_spec(old), held_spec(new)
    assert redefined(before, now, {new.id: new}) == ["risk score"]
    assert redefined(before, held_spec(old), {old.id: old}) == []
    # Not referred to any more: nothing it applies is redefined.
    assert redefined(before, spec(measures=[COUNT]), {new.id: new}) == []
    assert unkept(before, now, []) == []


def test_a_follow_up_applying_a_redefined_definition_says_so():
    old, new = score(), score(REDEFINED, SWAPPED)
    kept = {
        "answerable": True,
        "measures": [avg_of({"definition": new.id})],
        "dimensions": BY_CUSTOMER,
    }
    snap = _held_snapshot(new)
    previous = PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=held_spec(old))
    with following(previous):
        found = answer(
            "and again, as I just defined it",
            snap,
            client=NoModel(),
            model_id="m",
            engine=Edits([(kept, [])]),
            run_sql=on_duck(snap, ROWS),
            today=TODAY,
            answered=[{"term": "risk score", "meaning": REDEFINED, "asked": "formula"}],
            later=(),
            check=False,
        )
    assert found.status == "answered"
    assert [n.params for n in found.notes if n.code == "held.changed"] == [{"term": "risk score"}]
    assert found.spec.measures[0].expression.held == new.tag()
