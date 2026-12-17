"""A current request to format two fields from a single authorized source row."""

import pytest
from test_held_answer import NoModel, Writes
from test_query_semantics import TODAY, column, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.firewall import DataScope, visible
from core.query.row_text import _asked_pair
from core.query.spec import QuerySpec
from core.query.told_parts import told_with

STAGES = table(
    "lab.handoffs",
    [
        column("stage_id", "bigint", "identifier"),
        column("sending", "string", "dimension", label="Sender"),
        column("receiving", "string", "dimension", label="Receiver"),
        column("seconds", "bigint", "measure"),
    ],
)
SNAP = snapshot([STAGES])
TASK = "List each handoff and show its Link Label and duration."
REPLY = 'Link Label means these two fields, shown as "Sender -> Receiver".'
SPEC = dict(
    answerable=True,
    dimensions=[
        dict(table=STAGES.id, column="stage_id", label="Handoff"),
        dict(table=STAGES.id, column="sending", label="Sender"),
        dict(table=STAGES.id, column="receiving", label="Receiver"),
    ],
    measures=[dict(table=STAGES.id, column="seconds", aggregation="max", label="Duration")],
    outputs=[
        dict(asked="handoff", column="Handoff"),
        dict(asked="Link Label", column=""),
        dict(asked="duration", column="Duration"),
    ],
    sort=dict(measure=0),
)
DATA = [(1, "Warehouse", "Shop", 35), (2, "Hub", "Shop", 45), (3, "Hub", "Hub", 16)]


def run(rows, reply=REPLY):
    db = loaded(SNAP, {STAGES.id: rows})

    def sql(_, query, *checks):
        r = db.execute(to_duckdb(query))
        return QueryResult(
            [x[0] for x in r.description],
            [[None if v is None else str(v) for v in one] for one in r.fetchall()],
            0,
            types=tuple(str(x[1]) for x in r.description),
        )

    result = answer(
        TASK,
        SNAP,
        client=NoModel(),
        model_id="held",
        engine=Writes([SPEC]),
        run_sql=sql,
        today=TODAY,
        answered=[dict(term="Link Label", meaning=reply)],
        check=False,
    )
    return result, db


def test_order_and_sql_round_trip_in_an_unrelated_project():
    got, db = run(DATA)
    assert got.status == "answered" and got.engine == "queryspec"
    assert got.columns == ["Handoff", "Link Label", "Duration"]
    assert got.rows == [
        ["2", "Hub -> Shop", "45"],
        ["1", "Warehouse -> Shop", "35"],
        ["3", "Hub -> Hub", "16"],
    ]
    assert got.spec is None and got.written is None
    assert [[str(v) for v in row] for row in db.execute(to_duckdb(got.sql)).fetchall()] == got.rows
    assert got.column_schema.columns[1].role == "unknown"


@pytest.mark.parametrize(
    "reply",
    [
        'For example, Link Label means "Sender -> Receiver".',
        REPLY + " Use the reverse direction.",
        REPLY + " That was the retired format; please preserve my original columns.",
        'Link Label means these two fields, shown as "start: Sender -> Receiver".',
        'Link Label means these two fields, shown as "Sender -> Receiver (approved)".',
        "Another team writes their own instructions like this. " + REPLY,
        REPLY + " Use X instead.",
        REPLY + " Show Sender separately.",
        REPLY + " 이전 경로는 쓰지 마세요.",
        REPLY + " それではなく逆順に。",
        REPLY + " Not the earlier path.",
        'Link Label means "Sender -> Receiver" or "Receiver -> Sender".',
        'Link Label means "unrelated -> another".',
        "The previous draft said “Link Label means Sender -> Receiver.”",
    ],
)
def test_ambiguous_or_superseded_format_remains_in_the_existing_path(reply):
    with told_with([dict(term="Link Label", meaning=reply)]):
        assert _asked_pair(QuerySpec.model_validate(SPEC), SNAP, TASK) is None


@pytest.mark.parametrize("missing", [None, "", "  "])
def test_missing_endpoint_has_no_default_display_policy(missing):
    got, _ = run([*DATA, (4, "Hub", missing, 45)])
    assert got.status != "answered"


def test_format_cannot_use_a_hidden_column_or_a_previous_turns_words():
    sp = QuerySpec.model_validate(SPEC)
    with told_with([dict(term="Link Label", meaning=REPLY)], earlier=["Link Label"]):
        assert _asked_pair(sp, SNAP, TASK) is None
    scope = DataScope(denied_columns=frozenset({f"{STAGES.id}.receiving"}))
    with told_with([dict(term="Link Label", meaning=REPLY)]):
        assert _asked_pair(sp, visible(SNAP, scope), TASK) is None


def test_new_display_does_not_approve_a_compound_output_replacement():
    from core.query.row_text import _replacing_outputs

    assert _replacing_outputs("Instead of showing QW and duration, show the Link Label.")
    assert not _replacing_outputs("Also show the link label for each handoff.")
    assert not _replacing_outputs("For those same handoffs, show the Link Label.")


@pytest.mark.parametrize(
    ("declaration", "values"),
    [
        (
            'The Link Label is the Sender and the Receiver written as "sending -> receiving".',
            ["Hub -> Shop", "Warehouse -> Shop", "Hub -> Hub"],
        ),
        (
            'The Link Label is the Receiver and the Sender written as "receiving -> sending".',
            ["Shop -> Hub", "Shop -> Warehouse", "Hub -> Hub"],
        ),
    ],
)
def test_named_format_orders_operands_independently_of_the_writer(declaration, values):
    got, db = run(DATA, declaration)
    assert got.status == "answered"
    assert got.columns == ["Handoff", "Link Label", "Duration"]
    assert [row[1] for row in got.rows] == values
    assert [[str(v) for v in row] for row in db.execute(to_duckdb(got.sql)).fetchall()] == got.rows


@pytest.mark.parametrize(
    "reply",
    [
        'The Link Label is the Sender and the Receiver written as "receiving -> sending".',
        'The Link Label is the Sender and the Receiver written as "sending -> receiving". '
        "Actually, keep the source layout.",
    ],
)
def test_conflicting_or_withdrawn_declarations_are_not_applied(reply):
    with told_with([dict(term="Link Label", meaning=reply)]):
        assert _asked_pair(QuerySpec.model_validate(SPEC), SNAP, TASK) is None


def test_confirmed_pair_resolves_only_a_formatting_gap():
    declaration = (
        "The Link Label is the sending desk and the receiving desk "
        'written as "sending -> receiving".'
    )
    confirmation = (
        'It is the sending desk and the receiving desk joined together as "sending -> receiving". '
        'For example, "Dock -> Office".'
    )
    needs = (
        "The label must be written as one 'sending -> receiving' string, which this spec "
        "cannot build; sending and receiving desks are shown as separate columns."
    )
    src = QuerySpec.model_validate(SPEC)
    request = src.outputs[1].model_copy(update={"needs": needs})
    spec = src.model_copy(update={"outputs": [src.outputs[0], request, src.outputs[2]]})
    replies = [
        {"term": "handoff", "meaning": declaration},
        {"term": "Link Label", "meaning": confirmation},
    ]
    with told_with(replies):
        pair = _asked_pair(spec, SNAP, TASK)
        assert pair and (pair.first, pair.second, pair.separator) == ("Sender", "Receiver", " -> ")
    for changes in (
        [{"term": "Link Label", "meaning": confirmation}],
        [replies[0], {"term": "another label", "meaning": confirmation}],
        [replies[0], {"term": "Link Label", "meaning": confirmation + " Actually, use a slash."}],
        [
            replies[0],
            {
                "term": "Link Label",
                "meaning": confirmation.replace("Dock -> Office", "Dock / Office"),
            },
        ],
        [
            dict(
                replies[0],
                meaning=declaration.replace("sending -> receiving", "receiving -> sending"),
            ),
            replies[1],
        ],
    ):
        with told_with(changes):
            assert _asked_pair(spec, SNAP, TASK) is None
    unknown = request.model_copy(
        update={"needs": needs + " The timezone still needs clarification."}
    )
    with told_with(replies):
        assert _asked_pair(src.model_copy(update={"outputs": [unknown]}), SNAP, TASK) is None


def test_only_implicit_keys_and_a_duplicate_sort_measure_may_be_hidden():
    from core.query.row_text import Projection, _internal_columns

    spec = QuerySpec.model_validate(
        {
            **SPEC,
            "outputs": [
                {"asked": "handoff", "column": "Handoff", "identifier": True},
                {"asked": "Link Label"},
            ],
            "measures": [
                {
                    "table": STAGES.id,
                    "column": "stage_id",
                    "aggregation": "min",
                    "label": "Handoff sort key",
                }
            ],
        }
    )
    pair = Projection("Link Label", "Sender", "Receiver", " -> ", (1,))
    extras = ("Dispatch reference",)
    question = "List each handoff and the Link Label."
    assert _internal_columns(question, spec, pair, extras, SNAP) == {*extras, "Handoff sort key"}
    assert (
        _internal_columns(question + " Also show the other IDs.", spec, pair, extras, SNAP) == set()
    )
    assert _internal_columns("List the Link Label.", spec, pair, extras, SNAP) == set()
    with told_with([{"term": "output", "meaning": "Show Dispatch reference."}]):
        assert _internal_columns(question, spec, pair, extras, SNAP) == {"Handoff sort key"}
    with told_with(
        [
            {
                "term": "limit",
                "meaning": (
                    "I also only want the top 10 records, sorted by handoff from lowest to highest."
                ),
            }
        ]
    ):
        assert _internal_columns(question, spec, pair, extras, SNAP) == {
            *extras,
            "Handoff sort key",
        }
    with told_with(
        [
            {
                "term": "limit",
                "meaning": "I also only want the top 10 records. Also show Dispatch reference.",
            }
        ]
    ):
        assert _internal_columns(question, spec, pair, extras, SNAP) == set()


def test_named_pair_allows_one_concrete_example_after_the_declaration():
    declaration = (
        'Link Label is the Sender and the Receiver joined together as "sending -> receiving". '
        'For example, "Warehouse -> Shop".'
    )
    got, db = run(DATA, declaration)
    assert got.columns == ["Handoff", "Link Label", "Duration"]
    assert got.rows[0] == ["2", "Hub -> Shop", "45"]
    assert [[str(v) for v in row] for row in db.execute(to_duckdb(got.sql)).fetchall()] == got.rows
    for reply in (
        declaration + " Actually, show them separately.",
        declaration.replace("Warehouse -> Shop", "Warehouse / Shop"),
    ):
        with told_with([dict(term="Link Label", meaning=reply)]):
            assert _asked_pair(QuerySpec.model_validate(SPEC), SNAP, TASK) is None


ORDERED_DESKS = 'Show the Link Label as one value: Sender, then " -> ", then Receiver.'


@pytest.mark.parametrize(
    "example,expected",
    [
        ("sending -> receiving", True),
        ("receiving -> sending", False),
        ("sending / receiving", False),
    ],
)
def test_ordered_pair_and_physical_example_must_agree(example, expected):
    reply = f'{ORDERED_DESKS} For example, "{example}".'
    with told_with([dict(term="handoff", meaning=reply)]):
        pair = _asked_pair(QuerySpec.model_validate(SPEC), SNAP, TASK)
    assert bool(pair) == expected


@pytest.mark.parametrize(
    "revision", ["Never mind.", "Scratch that.", "Actually, keep them apart.", "Use two columns."]
)
def test_withdrawing_an_explicit_ordered_pair_restores_the_original_columns(revision):
    reply = f'{ORDERED_DESKS} For example, "sending -> receiving".'
    with told_with([dict(term="handoff", meaning=f"{reply} {revision}")]):
        assert _asked_pair(QuerySpec.model_validate(SPEC), SNAP, TASK) is None
