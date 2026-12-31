"""A code its writer names in saying how it read a question, and reads nowhere (query/
codes_said.py): parcels sent back are in no count of deliveries, says a document, and the writer
that counted them says so too, after. It is told once, and what it writes then is computed. Made-up
tables only."""

import sys
from pathlib import Path

import pytest

from core.knowledge.model import Filter, MetricKnowledge
from core.query.codes_said import Unread, repair, unread
from core.query.spec import QuerySpec
from core.query.spec_reads import reads

sys.path.insert(0, str(Path(__file__).parent))
from test_left_empty_told import Writes, by_spec, codes
from test_query_semantics import column, join, on_duck, snapshot, table

STATES = ["RT", "OK", "LATE-2"]
PARCELS = table(
    "d.parcels",
    [
        column("id", "string", "identifier", label="Parcel"),
        column("state", "string", "code", label="State", values=STATES),
        column("van", "string", "code", label="Van", values=["OWN", "HIRED"]),
        column("size", "string", "attribute", label="Size", values=["it", "High", "3"]),
        column("hub_id", "string", "identifier", label="Sent from"),
        column("came", "date", "time", label="Arrived on"),
        # Two columns that hold one code, one of them told by its meaning alone.
        column("way_out", "string", "code", label="Way out", values=["GATE1", "GATE2"]),
        column(
            "way_in",
            "string",
            "code",
            label="Way in",
            value_labels={"GATE1": {"meaning": "the north gate"}, "GATE3": {"meaning": "the east"}},
        ),
        column("fee", "int", "measure", label="Fee"),
    ],
    key_columns=["id"], key_verified=True, label="Parcels",
)  # fmt: skip
HUBS = table(
    "d.hubs",
    [
        column("hub", "string", "identifier", label="Hub"),
        column("kind", "string", "code", label="Kind", values=["SEA", "AIR"]),
    ],
    key_columns=["hub"], key_verified=True, label="Hubs",
)  # fmt: skip
KEPT = MetricKnowledge(
    id="metric_kept", name="kept", label="Kept parcels", table=PARCELS.id, aggregation="count",
    target_column=None, time_column="came",
    filters=[Filter(column="state", op="!=", value="RT")],
)  # fmt: skip
SHARE = MetricKnowledge(
    id="metric_share", name="share", label="Share kept", table=PARCELS.id, aggregation="count",
    target_column=None, time_column="came", divide_by=KEPT.id,
)  # fmt: skip
STATES_SEEN = MetricKnowledge(
    id="metric_states", name="states", label="States seen", table=PARCELS.id,
    aggregation="count_distinct", target_column="state", time_column="came",
)  # fmt: skip
KNOWN = snapshot(
    [PARCELS, HUBS],
    [join("d.parcels", "d.hubs", ("hub_id", "hub"))],
    [KEPT, SHARE, STATES_SEEN],
)
ROWS = {
    PARCELS.id: [
        ("1", "OK", "OWN", "High", "a", "2026-05-01", None, None, 3),
        ("2", "OK", "HIRED", "it", "a", "2026-05-02", None, None, 4),
        ("3", "RT", "OWN", "it", "b", "2026-05-03", None, None, 5),
    ],
    HUBS.id: [("a", "SEA"), ("b", "AIR")],
}
ASKED = "How many parcels were delivered?"
SAYS = "Counts every parcel. Parcels sent back (RT) are not to be counted; no condition does it."
STATE = {"table": PARCELS.id, "column": "state"}
COUNT = {"table": PARCELS.id, "aggregation": "count", "label": "Parcels"}
OF_SIZE = {"table": PARCELS.id, "column": "size"}
WITHOUT = {**COUNT, "filters": [STATE | {"op": "!=", "value": "RT"}]}


def counted(*measures, reason: str = SAYS, **fields) -> dict:
    return {"answerable": True, "reason": reason, "measures": [*measures] or [COUNT]} | fields


def spec(*measures, **fields) -> QuerySpec:
    return QuerySpec.model_validate(counted(*measures, **fields))


def asked(engine, **options):
    return by_spec(engine, known=KNOWN, run=on_duck(KNOWN, ROWS), asked=ASKED, **options)


def test_its_writer_is_told_of_it_and_what_it_writes_then_is_computed():
    engine = Writes(counted(), counted(WITHOUT))
    found = asked(engine)
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["2"]])
    [told] = engine.told
    assert "어디에서도 읽지 않습니다: RT(d.parcels.state State)." in told
    assert codes(found) == ["answer.retried_sent_back"]


def test_it_is_told_once_and_what_it_leaves_goes_on():
    engine = Writes(counted(), counted())
    found = asked(engine)
    assert (found.rows, len(engine.asked)) == ([["3"]], 2)


def test_a_rule_it_then_says_it_does_not_hold_is_passed_on():
    engine = Writes(counted(), counted(rules_unheld=["parcels sent back are not counted"]))
    found = asked(engine)
    assert found.status == "not_answerable"
    assert found.fallthrough[0].code == "document.rule_unheld"


def test_a_second_reading_is_not_told_of_it():
    """The first was sent back for a column no table has; the check is of the first alone."""
    broken = counted({**COUNT, "aggregation": "sum", "column": "tolls"}, reason="")
    engine = Writes(broken, counted())
    assert (asked(engine).rows, len(engine.asked)) == ([["3"]], 2)


@pytest.mark.parametrize(
    "written",
    [
        spec(WITHOUT),
        spec(filters=[STATE | {"op": "=", "value": "OK"}]),
        spec(dimensions=[STATE | {"label": "State"}]),
        spec({**COUNT, "aggregation": "count_distinct", "column": "state"}),
        # By what its metric is defined to count, or what that one is divided by.
        spec({"metric": KEPT.id, "label": "Kept"}),
        spec({"metric": STATES_SEEN.id, "label": "States"}),
        spec({"metric": SHARE.id, "label": "Share"}),
        spec({**COUNT, "divide_by": KEPT.id}),
        # By the inner question's rows.
        spec(
            {"table": "over", "aggregation": "sum", "column": "m0", "label": "Parcels"},
            over={"measures": [WITHOUT], "dimensions": [OF_SIZE | {"label": "Size"}]},
        ),
        spec(
            {"table": "over", "aggregation": "sum", "column": "m0", "label": "Parcels"},
            over={
                "measures": [{"metric": KEPT.id, "label": "Kept"}],
                "dimensions": [OF_SIZE | {"label": "Size"}],
            },
        ),
        # Of another column, one that it was not seen to hold.
        spec({**COUNT, "filters": [OF_SIZE | {"op": "=", "value": "RT"}]}),
    ],
)
def test_one_that_is_read_is_not_told_of(written):
    assert unread(KNOWN, written) == []


@pytest.mark.parametrize(
    "reason",
    [
        "",
        # A word of the sentence, a number, a part of a longer code, a code no column holds.
        "High ones and 3 more: it counts them all.",
        "PARTS, RTX and RT_2 are of no parcel here; ZZ is none either.",
        # Of a table that is not read.
        "Hubs by sea (SEA) are left out.",
        # Told apart by none.
        "Own (OWN) and hired (HIRED) vans alike.",
    ],
)
def test_what_is_no_code_of_a_table_it_reads_is_not_told_of(reason):
    assert unread(KNOWN, spec(reason=reason)) == []


@pytest.mark.parametrize(
    "words",
    [
        {"used_terms": ["RT"]},
        {"chat": "RT"},
        {"said": [{"kind": "not_filtered", "value": "RT", "quote": "no condition does it"}]},
        {"clarify": {"term": "RT", "question": "Which parcels are these?"}},
        {"parts": ["RT"]},
        {"assumed_terms": [{"term": "RT", "meaning": "sent back", "refers": [STATE]}]},
        {"period": {"start": "2026-05-01", "end": "2026-05-31", "quote": "May 2026"}},
    ],
)
def test_what_it_says_of_itself_reads_nothing(words):
    assert unread(KNOWN, spec(**words)) == [Unread("RT", (("d.parcels", "state"),))]


@pytest.mark.parametrize("reason", ["반송(RT)은 뺌", "RT은 뺌", "not RT, nor RT.", "“RT”", "RT"])
def test_a_code_is_seen_beside_any_letters_and_marks_and_told_of_once(reason):
    assert unread(KNOWN, spec(reason=reason)) == [Unread("RT", (("d.parcels", "state"),))]


def test_each_is_told_of_in_its_order_with_the_columns_that_hold_it():
    found = unread(KNOWN, spec(reason="LATE-2 and RT are left out, and hired vans (HIRED)."))
    assert [x.code for x in found] == ["LATE-2", "RT", "HIRED"]
    said = repair(KNOWN, found)
    [both] = unread(KNOWN, spec(reason="by GATE1 alone"))
    ways = "d.parcels.way_out Way out, d.parcels.way_in Way in"
    assert f": GATE1({ways})." in repair(KNOWN, [both])
    state = "d.parcels.state State"
    assert f": LATE-2({state}); RT({state}); HIRED(d.parcels.van Van)." in said
    of_hub = {"table": HUBS.id, "column": "hub", "op": "=", "value": "a"}
    joined = spec({**COUNT, "filters": [of_hub]}, reason="SEA alone")
    assert unread(KNOWN, joined) == [Unread("SEA", (("d.hubs", "kind"),))]


def test_what_a_reading_reads_is_told_by_its_tables_and_columns():
    read = reads(KNOWN, spec({"metric": SHARE.id, "label": "Share"}, reason="of d.hubs"))
    assert read.tables == {PARCELS.id}
    assert read.columns == {("d.parcels", "came"), ("d.parcels", "state")}
    assert reads(KNOWN, spec()).tables == {PARCELS.id} and not reads(KNOWN, spec()).columns
