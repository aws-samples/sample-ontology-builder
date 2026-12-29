"""A relationship can be selected and executed without guessing from coverage. One is asked for
once: of every column the question reads of that table and names none for, and in the question
after it, not of the person before its writer is told how the answer it edits read that table."""

from datetime import UTC, date, datetime

import pytest
from test_left_empty_told import Reviews, Writes
from test_query_semantics import column, join, on_duck, snapshot, table

from core.knowledge.model import MetricKnowledge, TermKnowledge, TermRef
from core.query.answer import answer
from core.query.engines import ReplayEngine
from core.query.held import HeldDefinition
from core.query.join_choice import apply, nothing_to_choose, offer, placed_as_chosen, references
from core.query.path import Path, PathAnswer
from core.query.plan import compile_plan
from core.query.plan.resolve_tables import candidate_paths, nearest
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import Dimension, Measure, QuerySpec
from core.query.spec_edit import SpecChange, SpecEdit


def world():
    flights = table(
        "d.flights",
        [
            column("id", "string", "identifier"),
            column("origin", "string", "identifier", label="출발 공항"),
            column("destination", "string", "identifier", label="도착 공항"),
        ],
        key_columns=["id"],
        key_verified=True,
    )
    airports = table(
        "d.airports",
        [column("id", "string", "identifier"), column("state", "string", "attribute")],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
    )
    origin = join(flights.id, airports.id, ("origin", "id")).model_copy(
        update={"id": "origin", "coverage": 0.9991}
    )
    destination = join(flights.id, airports.id, ("destination", "id")).model_copy(
        update={"id": "destination", "coverage": 0.9993}
    )
    known = snapshot([flights, airports], [origin, destination])
    rows = {
        flights.id: [("1", "A", "B"), ("2", "A", "C"), ("3", "B", "C")],
        airports.id: [("A", "CA"), ("B", "NY"), ("C", "WA")],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=flights.id, aggregation="count", label="항공편")],
        dimensions=[Dimension(table=airports.id, column="state", label="주")],
    )
    return known, spec, rows


def ask(known, spec, run_sql):
    return answer(
        "주별 항공편 수",
        known,
        client=None,
        model_id="unused",
        engine=ReplayEngine(spec),
        run_sql=run_sql,
        today=date(2026, 11, 5),
        check=False,
        later=[Path("direct", lambda *_: pytest.fail("ambiguous paths must not fall back"))],
    )


def offered():
    known, spec, rows = world()
    result = ask(known, spec, lambda *_: pytest.fail("do not run before choosing a role"))
    assert result.status == "needs_clarification"
    assert result.clarification is not None
    assert not result.rows and not result.sql
    assert {tuple(o.join_path.via) for o in result.clarification.options} == {
        ("origin",),
        ("destination",),
    }
    return known, spec, rows, result


@pytest.mark.parametrize(
    "route,expected",
    [("origin", {"CA": 2, "NY": 1}), ("destination", {"NY": 1, "WA": 2})],
)
def test_role_choice_changes_only_the_offered_reference_and_returns_the_right_rows(route, expected):
    known, spec, rows, result = offered()
    choice = next(o.join_path for o in result.clarification.options if o.join_path.via == [route])
    chosen = apply(known, result.spec, choice)
    assert chosen.dimensions[0].via == [route]
    assert not spec.dimensions[0].via
    completed = ask(known, chosen, on_duck(known, rows))
    assert completed.status == "answered"
    assert {row[0]: int(row[1]) for row in completed.rows} == expected
    [said] = [n for n in completed.notes if n.code == "join.selected"]
    picked = next(o for o in result.clarification.options if o.join_path == choice)
    assert said.params["relationship"] == picked.label
    assert said.params["reference"] == "주"


@pytest.mark.parametrize("ways", [["origin"], ["origin", "destination"]])
def test_a_table_joined_with_itself_is_no_other_way_to_another(ways):
    """A flight that names the one it was moved from, and an airport the one it is a field of:
    nothing more is asked of how the flights are read by their airports, nor otherwise."""
    known, spec, _ = world()
    joins = [j for j in known.joins if j.id in ways]
    own = [
        join("d.flights", "d.flights", ("moved_from", "id")),
        join("d.airports", "d.airports", ("field_of", "id")),
    ]
    plain, more = (known.model_copy(update={"joins": of}) for of in (joins, [*joins, *own]))
    asked = {"start": "d.flights", "goal": "d.airports", "field": "dimensions.0"}
    said = offer(plain, spec, asked)
    assert offer(more, spec, asked) == said
    assert len(said.options if said else [ways]) == len(ways)
    assert sorted(candidate_paths(more, "d.flights", "d.airports")) == sorted((w,) for w in ways)
    assert candidate_paths(more, "d.flights", "d.flights") == ((),)
    assert (nearest(more)["d.flights"], nothing_to_choose(more)) == (
        nearest(plain)["d.flights"],
        {},
    )
    if not said:
        assert compile_plan(more, spec).sql == compile_plan(plain, spec).sql


@pytest.mark.parametrize("route", ["origin", "destination"])
def test_the_real_pre_query_plan_names_the_role_without_changing_answer_notes(route):
    from core.query.spec_running import hearing_plans

    known, _spec, rows, result = offered()
    option = next(o for o in result.clarification.options if o.join_path.via == [route])
    chosen = apply(known, result.spec, option.join_path)
    baseline = ask(known, chosen, on_duck(known, rows))
    events = []
    heard = []
    execute = on_duck(known, rows)

    def planned(spec, notes):
        events.append("plan")
        heard.append([n for n in notes if n.code == "join.selected"])
        assert spec.dimensions[0].via == [route]

    def run(*args, **kwargs):
        # Check at the real execution boundary, not after _found has made the answer.
        assert events == ["plan"]
        [selected] = heard[0]
        assert selected.params == {"reference": "주", "relationship": option.label}
        events.append("query")
        return execute(*args, **kwargs)

    with hearing_plans(planned):
        completed = ask(known, chosen, run)
    assert events == ["plan", "query"]
    assert completed.status == baseline.status == "answered"
    assert completed.sql == baseline.sql
    assert completed.rows == baseline.rows
    assert completed.notes == baseline.notes
    assert len([n for n in completed.notes if n.code == "join.selected"]) == 1


def test_a_relationship_whose_meaning_changed_cannot_be_selected_from_an_old_offer():
    known, _spec, _rows, result = offered()
    choice = result.clarification.options[0].join_path
    changed = known.model_copy(
        update={
            "joins": [
                j.model_copy(update={"parent_conditions": [("state", "CA")]})
                if j.id in choice.via
                else j
                for j in known.joins
            ]
        }
    )
    with pytest.raises(ValueError, match="changed"):
        apply(changed, result.spec, choice)


def test_a_model_authored_invalid_path_is_asked_back_then_replaced_without_guessing():
    from test_query import FakeModel

    known, spec, rows = world()
    invalid = spec.model_copy(
        update={"dimensions": [spec.dimensions[0].model_copy(update={"via": ["missing"]})]}
    )
    model = FakeModel(invalid.model_dump(mode="json"))
    asked = answer(
        "주별 항공편 수",
        known,
        client=model,
        model_id="scripted",
        run_sql=lambda *_: pytest.fail("an invalid path must not execute"),
        today=date(2026, 11, 5),
        later=[Path("direct", lambda *_: pytest.fail("an invalid path must not fall back"))],
    )
    assert asked.status == "needs_clarification"
    assert len(model.calls) == 1
    assert not asked.rows and not asked.sql
    assert len(asked.clarification.options) == 2
    selected = next(
        option for option in asked.clarification.options if option.join_path.via == ["destination"]
    )
    fixed = apply(known, asked.spec, selected.join_path)
    assert fixed.dimensions[0].via == ["destination"]
    assert invalid.dimensions[0].via == ["missing"]
    completed = ask(known, fixed, on_duck(known, rows))
    assert {row[0]: int(row[1]) for row in completed.rows} == {"NY": 1, "WA": 2}
    [said] = [n for n in completed.notes if n.code == "join.selected"]
    assert said.params["relationship"] == selected.label


def test_an_invalid_path_choice_changes_only_the_identified_reference():
    known, spec, _rows = world()
    first = spec.dimensions[0].model_copy(update={"label": "출발", "via": ["origin"]})
    second = spec.dimensions[0].model_copy(update={"label": "도착", "via": ["missing"]})
    invalid = spec.model_copy(update={"dimensions": [first, second]})
    result = ask(known, invalid, lambda *_: pytest.fail("do not run an invalid path"))
    assert result.status == "needs_clarification"
    assert {o.join_path.field for o in result.clarification.options} == {"dimensions.1"}
    choice = result.clarification.options[0].join_path
    fixed = apply(known, result.spec, choice)
    assert fixed.dimensions[0].via == ["origin"]
    assert fixed.dimensions[1].via == choice.via
    assert (
        offer(
            known,
            invalid,
            {"start": "d.flights", "goal": "d.airports", "field": "dimensions.99"},
            replace_invalid=True,
        )
        is None
    )


def test_recovery_never_chooses_the_only_remaining_safe_path_automatically():
    known, spec, _rows = world()
    known = known.model_copy(
        update={
            "joins": [
                j.model_copy(update={"coverage": 0.0}) if j.id == "origin" else j
                for j in known.joins
            ]
        }
    )
    invalid = spec.model_copy(
        update={"dimensions": [spec.dimensions[0].model_copy(update={"via": ["missing"]})]}
    )
    later = []

    def declined(*_args):
        later.append(True)
        return PathAnswer(status="not_answerable", notes=["no answer"])

    result = answer(
        "주별 항공편 수", known, client=None, model_id="unused", engine=ReplayEngine(invalid),
        run_sql=lambda *_: pytest.fail("do not choose the remaining role"),
        today=date(2026, 11, 5), check=False, later=[Path("direct", declined)],
    )  # fmt: skip
    # The plan chooses no role; with no route to ask, the later path reads the question
    # (2026-12-05 ruling), and none answering, the plan's refusal is the answer.
    assert later == [True]
    assert result.status == "not_answerable"
    assert result.refusal.code == "path.invalid"
    assert result.clarification is None
    assert not result.rows and not result.sql


# Parcels, each of a client who sent it and of one it went to: which is meant, none of what
# follows says.
SAID = {
    "ko": ("고객", "나라", "등급", "골드 고객의 나라별 소포 수는?"),
    "en": ("Clients", "Country", "Grade", "How many parcels of gold clients, by country?"),
    "ja": ("顧客", "国", "等級", "ゴールド顧客の国別の荷物数は？"),  # noqa: RUF001
}
WHICH = {
    "ko": "'나라, 고객 · 등급'을(를) 어떤 관계를 기준으로 계산할까요?",
    "en": "Which relationship should be used to calculate 'Country, Clients · Grade'?",
    "ja": "「国, 顧客 · 等級」はどの関係を基準に計算しますか?",
}
CLIENTS, PARCELS = "post.clients", "post.parcels"
POSTED = {
    CLIENTS: [
        ("a", "KR", "gold", "2025-03-01"),
        ("b", "US", "silver", "2025-07-01"),
        ("c", "US", "gold", "2024-05-01"),
        ("d", "JP", "gold", "2025-11-01"),
    ],
    PARCELS: [
        ("1", "a", "b", "2026-02-01", 4),
        ("2", "a", "c", "2026-02-02", 1),
        ("3", "b", "c", "2026-03-01", 7),
        ("4", "c", "d", "2026-03-02", 2),
        ("5", "b", "d", "2026-04-01", 9),
        ("6", "d", "a", "2026-04-02", 3),
    ],
}


def post(language="en", **more):
    whose, country, grade, _ = SAID[language]
    clients = table(
        CLIENTS,
        [
            column("id", "string", "identifier"),
            column("country", "string", "attribute", label=country),
            column("grade", "string", "code", label=grade, values=["gold", "silver"]),
            column("joined", "date", "time", label="Joined"),
        ],
        role="dimension", key_columns=["id"], key_verified=True, label=whose,
    )  # fmt: skip
    parcels = table(
        PARCELS,
        [
            column("id", "string", "identifier"),
            column("sender", "string", "identifier", label="Sender"),
            column("receiver", "string", "identifier", label="Receiver"),
            column("sent_on", "date", "time", label="Sent"),
            column("kilos", "bigint", "measure", label="Weight"),
        ],
        key_columns=["id"], key_verified=True, label="Parcels",
    )  # fmt: skip
    ways = [
        join(PARCELS, CLIENTS, (way, "id")).model_copy(update={"id": way, "coverage": 1.0})
        for way in ("sender", "receiver")
    ]
    return snapshot([clients, parcels], ways, **more)


def client(name, way=None, **more):
    return {"table": CLIENTS, "column": name, "via": [way] if way else [], **more}


COUNTED = {"table": PARCELS, "aggregation": "count", "label": "Parcels"}


def graded(way=None, grade="gold"):
    return client("grade", way, op="=", value=grade)


def of_gold(way=None, country="Country", **fields):
    """The parcels of gold clients by country, both read by `way`."""
    return {
        "answerable": True,
        "measures": [COUNTED],
        "dimensions": [client("country", way, label=country)],
        "filters": [graded(way)],
    } | fields


def answered(spec, language="en", known=None, engine=None, asked=None, **options):
    known = known or post(language)
    return answer(
        asked or SAID[language][3],
        known,
        model_id="unused",
        engine=engine or ReplayEngine(QuerySpec.model_validate(spec)),
        run_sql=on_duck(known, POSTED),
        today=date(2026, 11, 5),
        later=(),
        **({"client": None, "check": False} | options),
    )


def choose(known, asked, way):
    [option] = [o for o in asked.clarification.options if o.join_path.via == [way]]
    return apply(known, asked.spec, option.join_path)


@pytest.mark.parametrize("way", ["sender", "receiver"])
@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_a_relationship_is_asked_for_once_of_every_column_of_its_table(language, way):
    known, country = post(language), SAID[language][1]
    asked = answered(of_gold(country=country), language)
    assert asked.status == "needs_clarification"
    assert asked.clarification.question == WHICH[language]
    found = answered(choose(known, asked, way), language)
    by_hand = answered(of_gold(way, country=country), language)
    assert found.status == by_hand.status == "answered"
    assert found.rows == by_hand.rows and found.sql == by_hand.sql
    # The answer names the columns the person was asked of, by what was chosen.
    [said] = [n for n in found.notes if n.code == "join.selected"]
    assert said.params["reference"] == f"{country}, {SAID[language][0]} · {SAID[language][2]}"


def since(way, day, op=">="):
    return client("joined", way, op=op, value=day)


def figure(label, way, grade):
    return COUNTED | {"label": label, "filters": [graded(way, grade)]}


def points(way):
    return {
        "table": PARCELS,
        "aggregation": "sum",
        "label": "Points",
        "expression": {
            "mapped": client(
                "grade", way,
                numbers=[{"value": "gold", "number": 3}, {"value": "silver", "number": 1}],
            )
        },
    }  # fmt: skip


def classed(way):
    labels = {
        "branches": [{"when": graded(way), "label": "gold"}],
        "otherwise": "other",
    }
    return {"table": PARCELS, "label": "Kind", "labels": labels}


def by_country(*ways, by=(), **more):
    names = ("Country", "Other country")
    each = [client("country", way, label=label) for way, label in zip(ways, names, strict=False)]
    return of_gold(dimensions=[*each, *by], **{"filters": []} | more)


def offered_at(known, spec, field="dimensions.0"):
    """What the person is asked where the plan stops at `field`."""
    params = {"start": PARCELS, "goal": CLIENTS, "field": field}
    return offer(known, QuerySpec.model_validate(spec), params)


IN_2025 = {"start": "2025-01-01", "end": "2025-12-31"}


@pytest.mark.parametrize("way", ["sender", "receiver"])
@pytest.mark.parametrize(
    "said",
    [
        # Anywhere in a condition, a breakdown or a figure; the days it is of; a list of records.
        lambda way: {"filters": [{"none_of": [graded(way, "silver")]}]},
        lambda way: by_country(way, by=[classed(way)]),
        lambda way: {"filters": [], "measures": [COUNTED, figure("Gold", way, "gold")]},
        lambda way: {"filters": [], "measures": [points(way)]},
        lambda way: {"filters": [], "period": IN_2025 | {"column": client("joined", way)}},
        lambda way: {"measures": [], "records_from": {"table": PARCELS}},
        # One client all the same: two bounds of a day, by the year it is in; two figures, each
        # of clients of its own; one of two countries, by country.
        lambda way: {"filters": [since(way, "2024-06-01"), since(way, "2025-09-01", "<")]},
        lambda way: {
            "dimensions": [client("joined", way, time_grain="year", label="Year")],
            "filters": [since(way, "2024-06-01"), graded(way)],
        },
        lambda way: {
            "filters": [],
            "measures": [figure("Gold", way, "gold"), figure("Silver", way, "silver")],
        },
        lambda way: {"filters": [client("country", way, op="in", value=["KR", "US"])]},
    ],
)  # fmt: skip
def test_wherever_the_question_reads_the_table_one_choice_is_of_it(said, way):
    known, spec = post(), QuerySpec.model_validate(of_gold(**said(None)))
    [option] = [o for o in offered_at(known, spec).options if o.join_path.via == [way]]
    chosen = apply(known, spec, option.join_path)
    assert chosen == QuerySpec.model_validate(of_gold(way, **said(way)))
    found = answered(chosen)
    assert found.status == "answered" and found.rows


SCANS = "post.scans"
SCANNED = {"table": SCANS, "aggregation": "count", "label": "Scans"}
POSTED[SCANS] = [
    (f"s{n}", parcel, keeper)
    for n, (parcel, keeper) in enumerate(zip("112344456", "abcdabcda", strict=True))
]


def scanned(*own):
    """`post()`, each parcel scanned on its way: with `own`, by a client the scan names itself."""
    known = post()
    names = [column(c, "string", "identifier") for c in ("id", "parcel", "keeper")]
    scans = table(SCANS, names, key_columns=["id"], key_verified=True, label="Scans")
    ways = [join(SCANS, PARCELS, ("parcel", "id")).model_copy(update={"id": "scanned"})]
    ways += [join(SCANS, CLIENTS, ("keeper", "id")).model_copy(update={"id": w}) for w in own]
    return known.model_copy(
        update={"tables": [*known.tables, scans], "joins": [*known.joins, *ways]}
    )


@pytest.mark.parametrize("own", [(), ("kept",)], ids=["of a parcel alone", "of a client too"])
@pytest.mark.parametrize(
    ("way", "rows"),
    [
        ("sender", [["US", "3", "5"], ["KR", "2", "3"], ["JP", "1", "1"]]),
        ("receiver", [["US", "3", "4"], ["JP", "2", "4"], ["KR", "1", "1"]]),
    ],
)
def test_the_client_chosen_for_a_parcel_is_that_of_its_scans(way, rows, own):
    """Parcels and their scans by country: whose country is asked once, of the parcels, and a scan
    is by that client of its parcel. The one it names itself is not what was chosen."""
    known = scanned(*own)
    asked = answered(by_country(None, measures=[COUNTED, SCANNED]), known=known)
    assert (asked.status, asked.clarification.term) == ("needs_clarification", "Country")
    found = answered(choose(known, asked, way), known=known)
    assert (found.status, found.rows) == ("answered", rows)
    [said] = [n for n in found.notes if n.code == "join.selected"]
    assert said.params == {
        "reference": "Country",
        "relationship": f"Parcels · {way.title()} → Clients",
    }
    # Asked of the scans first, where they name no client themselves, it is of the parcels too.
    if not own:
        asked = answered(by_country(None, measures=[SCANNED, COUNTED]), known=known)
        [option] = [o for o in asked.clarification.options if o.join_path.via == ["scanned", way]]
        found = answered(apply(known, asked.spec, option.join_path), known=known)
        turned = sorted([country, scans, parcels] for country, parcels, scans in rows)
        assert (found.status, sorted(found.rows)) == ("answered", turned)


def test_an_answer_says_every_relationship_its_figures_are_read_by():
    known = scanned("kept")
    ways = [j for j in known.joins if j.id != "receiver"]
    known = known.model_copy(update={"joins": ways})
    found = answered(by_country("sender", measures=[COUNTED, SCANNED]), known=known)
    assert found.rows == [["US", "3", "4"], ["KR", "2", "3"], ["JP", "1", "2"]]
    assert [n.params["relationship"] for n in found.notes if n.code == "join.selected"] == [
        "Parcels · Sender → Clients",
        "Scans · keeper → Clients",
    ]


def told_apart(one, other):
    return {
        "columns": {
            "column": client("country", one), "op": "=", "other": client("country", other),
        }
    }  # fmt: skip


def in_country(way, op, value):
    return client("country", way, op=op, value=value)


@pytest.mark.parametrize(
    "said",
    [
        # By the country of the one and of the other; those of one country by the other's.
        by_country(None, None),
        by_country(None, filters=[in_country(None, "=", "US")]),
        by_country(None, filters=[in_country(None, "in", ["US"])]),
        by_country(None, measures=[COUNTED | {"filters": [in_country(None, "=", "US")]}]),
        # Those of clients both of one country, all of them or in one figure.
        by_country(filters=[graded(), told_apart(None, None)]),
        by_country(filters=[graded()], measures=[COUNTED | {"filters": [told_apart(None, None)]}]),
    ],
)
def test_what_is_said_of_two_is_asked_of_one_column_at_a_time(said):
    known, spec = post(), QuerySpec.model_validate(said)
    asking = offered_at(known, spec, "dimensions.0" if spec.dimensions else "filters.0")
    assert ", " not in asking.term
    [option] = [o for o in asking.options if o.join_path.via == ["sender"]]
    chosen = apply(known, spec, option.join_path)
    left = [ref.via for _, ref in references(chosen) if ref.table == CLIENTS]
    assert left.count(["sender"]) == 1 and [] in left


def test_two_countries_are_each_asked_of_and_each_read_by_its_own():
    known, spec, asked_of = post(), by_country(None, None), []
    for way in ("sender", "receiver"):
        asked = answered(spec)
        asked_of.append(asked.clarification.term)
        spec = choose(known, asked, way)
    assert asked_of == ["Country", "Other country"]
    assert spec == QuerySpec.model_validate(by_country("sender", "receiver"))
    assert sorted(answered(spec).rows) == [
        ["JP", "KR", "1"],
        ["KR", "US", "2"],
        ["US", "JP", "2"],
        ["US", "US", "1"],
    ]


@pytest.mark.parametrize(
    "said",
    [
        # Beside one the writer named: a figure that is that one's again, and what no client is.
        {"measures": [figure("Gold", "sender", "gold"), figure("Gold ones", None, "gold")]},
        {"measures": [figure("Gold", "receiver", "gold"), figure("Gold ones", None, "gold")]},
        {"filters": [in_country("sender", "=", "KR"), in_country(None, "=", "US")]},
    ],
)
def test_beside_a_client_the_writer_named_another_is_asked_of_alone(said):
    joined = client("joined", time_grain="year", label="Year")
    assert offered_at(post(), by_country(by=[joined], **said)).term == "Year"


def test_a_choice_is_of_no_other_rows_and_of_nothing_said_otherwise():
    """What rows elsewhere are picked by is asked of by itself; a relationship the question names
    stays; the day a client joined is its own where the clients are counted too."""
    known = post()
    among = {"table": PARCELS, "filters": [graded(None, "silver")]}
    asked = answered(of_gold(rows_in=[among]))
    chosen = choose(known, asked, "receiver")
    assert asked.clarification.term == "Country, Clients · Grade"
    assert chosen.rows_in[0].filters[0].via == []

    heavy = {"table": PARCELS, "column": "kilos", "op": ">", "value": "1"}
    said = [graded("sender"), since(None, "2025-01-01"), heavy]
    asked = answered(of_gold(filters=said))
    assert asked.clarification.term == "Country, Clients · Joined"
    chosen = choose(known, asked, "receiver")
    assert [c.via for c in chosen.filters] == [["sender"], ["receiver"], []]

    of_both = [COUNTED, {"table": CLIENTS, "aggregation": "count", "label": "Clients"}]
    period = IN_2025 | {"column": client("joined")}
    spec = QuerySpec.model_validate(of_gold(measures=of_both, period=period))
    choice = offered_at(known, spec).options[0].join_path
    chosen = apply(known, spec, choice)
    assert chosen.filters[0].via == choice.via and chosen.period.column.via == []


def test_what_a_ratio_divides_by_is_counted_too():
    """The parcels are only what the bills are divided by, and are asked of as any counted are."""
    bills = table(
        "post.bills", [column("id", "string", "identifier")],
        key_columns=["id"], key_verified=True, label="Bills",
    )  # fmt: skip
    every = [
        MetricKnowledge(
            id=f"every-{of}", name=of, label=of, table=of, aggregation="count",
            target_column=None, time_column=None,
        )
        for of in (bills.id, PARCELS)
    ]  # fmt: skip
    known = post()
    known = known.model_copy(update={"tables": [*known.tables, bills], "metrics": every})
    each = {"metric": every[0].id, "divide_by": every[1].id, "label": "Bills each"}
    spec = QuerySpec.model_validate(of_gold(measures=[each]))
    asking = offered_at(known, spec)
    assert asking.term == "Country, Clients · Grade"
    chosen = apply(known, spec, asking.options[0].join_path)
    assert chosen == QuerySpec.model_validate(of_gold("receiver", measures=[each]))


def test_columns_named_by_one_path_that_is_none_are_asked_of_together():
    known = post()
    missing = of_gold("no such join")
    asked = answered(missing)
    assert asked.clarification.term == "Country, Clients · Grade"
    chosen = choose(known, asked, "receiver")
    assert chosen == QuerySpec.model_validate(of_gold("receiver"))


THEN = {"ko": "골드 고객 것만", "en": "Only those of gold clients", "ja": "ゴールド顧客のものだけ"}


def follows(before, *specs, language="en", known=None, edits=True, changed=(), **options):
    """The question after `before`, whose answer its writer was shown, and that writer: its specs
    edit that answer (`changed`: the parts of it they say they change), or it says they do not."""
    shown = PreviousAnswer(question="", engine="queryspec", sql=before.sql, spec=before.spec)
    writer = Writes(*specs, edit=SpecEdit(edits_previous=edits, changed=[*changed]))
    with following(shown):
        return answered(None, language, known, writer, asked=THEN[language], **options), writer


def good(value="gold"):
    """Which clients are good ones, as the person said it in this conversation: by whom, not."""
    held = HeldDefinition(
        id="dgood", term="good client", words=f"Good clients are the {value} ones.", whole=True,
        table=CLIENTS, kind="condition", condition=client("grade", op="=", value=value),
    )  # fmt: skip
    said = TermKnowledge(
        term=held.term, meaning=held.words, source="conversation:c1", added_by="u",
        added_at=datetime(2026, 11, 5, tzinfo=UTC), held=held.model_dump(mode="json"),
    )  # fmt: skip
    return post(terms=[said])


def test_what_a_definition_reads_keeps_the_relationship_chosen():
    """It is placed as it was told each time the spec is read: chosen for, and read again, it
    had none; nor in the question after it."""
    known = good()
    spec = of_gold(filters=[{"definition": "dgood"}])
    asked = answered(spec, known=known)
    assert asked.clarification.term == "Country, Clients · Grade"
    found = answered(choose(known, asked, "receiver"), known=known)
    by_hand = answered(of_gold("receiver"), known=known)
    assert found.status == "answered" and found.rows == by_hand.rows

    after = of_gold(
        "receiver",
        filters=[{"definition": "dgood"}, client("country", "receiver", op="!=", value="JP")],
    )
    again, _ = follows(found, after, known=known)
    anew, _ = follows(found, after, known=known, edits=False)
    # The definition told otherwise since is another, of which nothing was chosen.
    otherwise, _ = follows(found, after, known=good("silver"))
    assert again.status == "answered"
    assert again.rows == [row for row in by_hand.rows if row[0] != "JP"]
    # Of either the person says whose it is: the writer can name no relationship for one.
    for asked_again in (anew, otherwise):
        assert asked_again.status == "needs_clarification"
        assert asked_again.clarification.term == "Clients"

    # A relationship chosen for it is one to keep in that question too, doubted.
    alone = {"answerable": True, "measures": [COUNTED], "filters": [{"definition": "dgood"}]}
    doubted, writer = follows(
        found, alone, known=known, changed=[SpecChange(part="grain", previous="Country")],
        client=Reviews(False, False), check=True,
    )  # fmt: skip
    assert (doubted.status, len(writer.asked)) == ("not_answerable", 2)
    assert doubted.refusal.code == "review.figure" and not doubted.rows


def ours(language="en"):
    """A project whose people ask of their own clients: a default filter, placed by the code on
    every question that says no other."""
    own = TermKnowledge(
        term="our clients", meaning="The gold ones.", default_filter=True, source="user",
        added_by="u", added_at=datetime(2026, 11, 5, tzinfo=UTC),
        refers=[TermRef(table=CLIENTS, column="grade", values=["gold"])],
    )  # fmt: skip
    return post(language, terms=[own])


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_which_client_is_the_asker_s_own_is_asked_once_and_not_of_each_question_after(language):
    known = ours(language)
    asked = answered(by_country("receiver"), language, known)
    assert asked.clarification.term == SAID[language][0]
    found = answered(choose(known, asked, "receiver"), language, known)
    assert found.rows == answered(of_gold("receiver"), language).rows
    new = by_country("receiver", filters=[since("receiver", "2025-01-01")])
    after, writer = follows(found, new, language=language, known=known)
    assert (after.status, len(writer.asked)) == ("answered", 1)
    assert after.rows == [row for row in found.rows if row[0] != "US"]
    # A question that edits no answer is of no client chosen before.
    anew, _ = follows(found, new, language=language, known=known, edits=False)
    assert anew.clarification.term == SAID[language][0]


@pytest.mark.parametrize("known", [good(), ours()], ids=["a definition", "a default filter"])
def test_what_was_chosen_is_read_from_the_rows_it_was_chosen_for_and_no_other(known):
    """How many clients those were, asked next: each one's own grade, reached from no parcel."""
    named = [{"definition": "dgood"}] if known.terms[0].held else []
    asked = answered(by_country(None, filters=named), known=known)
    found = answered(choose(known, asked, "receiver"), known=known)
    assert found.status == "answered"
    of_clients = {
        "answerable": True,
        "measures": [{"table": CLIENTS, "aggregation": "count", "label": "Clients"}],
        "filters": named,
    }
    changed = [
        SpecChange(part="measures", previous="Parcels", now="Clients"),
        SpecChange(part="grain", previous="Country"),
    ]
    counted, writer = follows(found, of_clients, known=known, changed=changed)
    assert (counted.status, counted.rows, len(writer.asked)) == ("answered", [["3"]], 1)
    # And after the two were counted beside each other.
    beside = [COUNTED, *of_clients["measures"]]
    asked = answered(by_country("receiver", filters=named, measures=beside), known=known)
    found = answered(choose(known, asked, "receiver"), known=known)
    alone, _ = follows(found, of_clients, known=known, changed=changed)
    assert (alone.status, alone.rows) == ("answered", [["3"]])


def test_what_was_chosen_is_of_the_rows_it_was_chosen_for_beside_others():
    """A definition read of the parcels by one of two relationships and of the bills by their only
    one; and what it picks its own rows by."""
    bills = table(
        "post.bills",
        [column("id", "string", "identifier"), column("payer", "string", "identifier")],
        key_columns=["id"], key_verified=True, label="Bills",
    )  # fmt: skip
    pays = join(bills.id, CLIENTS, ("payer", "id")).model_copy(update={"id": "pays"})
    known = post()
    known = known.model_copy(
        update={"tables": [*known.tables, bills], "joins": [*known.joins, pays]}
    )
    tag = "dgood@1a2b"

    def of(way, *others):
        held = [{"all_of": [graded(via)], "held": tag} for via in (way, *others)]
        billed = COUNTED | {"table": bills.id, "label": "Bills"}
        among = {"table": PARCELS, "filters": [graded(way)], "narrowed": {"tag": tag}}
        return QuerySpec.model_validate(
            {
                "answerable": True,
                "measures": [
                    COUNTED | {"filters": [held[0]]},
                    billed | {"filters": [held[-1]]},
                ],
                "rows_in": [among],
            }
        )

    chosen = of("receiver", None)
    assert placed_as_chosen(known, chosen, of(None)) == chosen


def test_a_definition_in_one_told_otherwise_since_keeps_what_was_chosen_for_it():
    def of(way, tag):
        good = {"all_of": [graded(way)], "held": "dgood@1a2b"}
        near = {"all_of": [good, in_country(way, "!=", "JP")], "held": tag}
        return QuerySpec.model_validate(
            {"answerable": True, "measures": [COUNTED], "filters": [near]}
        )

    kept = placed_as_chosen(post(), of("receiver", "dnear@1a2b"), of(None, "dnear@3c4d"))
    assert [ref.via for _, ref in references(kept)] == [["receiver"], []]


def test_two_chosen_for_one_are_each_said_again():
    """A default filter read by the sender in one figure and by the receiver in another."""
    known = ours()
    both = [
        COUNTED
        | {"label": way, "filters": [graded(way), client("country", way, op="=", value="US")]}
        for way in ("sender", "receiver")
    ]
    before, again = (
        QuerySpec.model_validate({"answerable": True, "defaulted": ["our clients"]} | fields)
        for fields in ({"measures": both}, {"measures": [COUNTED], "filters": [graded()]})
    )
    assert placed_as_chosen(known, before, again) == again
    of_one = before.model_copy(update={"measures": before.measures[:1]})
    assert placed_as_chosen(known, of_one, again).filters[0].via == ["sender"]
    # What the writer reads of the same column is its own to say.
    weighed = again.model_copy(update={"measures": [Measure.model_validate(points(None))]})
    kept = placed_as_chosen(known, of_one, weighed)
    assert [ref.via for _, ref in references(kept)] == [["sender"]]
    assert kept.measures == weighed.measures


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_a_follow_up_s_writer_is_told_how_the_answer_before_read_the_table_and_no_one_is_asked(
    language,
):
    """The parcels by the receiver's country, and then only those of gold clients: which clients
    was said in the question before."""
    whose, country, grade, _ = SAID[language]
    before = answered(by_country("receiver"), language)
    found, writer = follows(
        before,
        by_country("receiver", filters=[graded()]),
        by_country("receiver", filters=[graded("receiver")]),
        language=language,
    )
    assert (found.status, len(writer.asked)) == ("answered", 2)
    assert found.rows == answered(of_gold("receiver"), language).rows
    [told] = writer.told
    assert f"{CLIENTS}.grade({grade})에는 via가 없는데" in told
    assert f"앞 답은 같은 표의 {CLIENTS}.country({country})은 via" in told
    assert f'["receiver"](Parcels · Receiver → {whose})로' in told


HALF_SAID = {
    "ko": "받는 고객의 나라별 소포 수를, 골드 고객이 받은 것만 세면?",
    "en": "How many parcels by the receiver's country, of those that gold clients received?",
    "ja": "ゴールド顧客が受け取った荷物の数を、受取人の国別に教えて",
}


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_a_question_that_said_whose_is_not_asked_whose_before_its_writer_is_told(language):
    """The parcels gold clients received, by the receiver's country: the writer names the
    receiver for the country, and no one for the grade."""
    whose, country, grade, _ = SAID[language]
    half = by_country("receiver", filters=[graded()])
    writer = Writes(half, by_country("receiver", filters=[graded("receiver")]))
    found = answered(None, language, engine=writer, asked=HALF_SAID[language])
    assert (found.status, len(writer.asked)) == ("answered", 2)
    assert found.rows == answered(of_gold("receiver"), language).rows
    [told] = writer.told
    assert (
        f"{CLIENTS}.grade({grade})에는 via가 없는데, 그 표로 가는 관계는 여럿입니다. "
        f"같은 표의 {CLIENTS}.country({country})은 via" in told
    )
    assert f'["receiver"](Parcels · Receiver → {whose})로 읽었습니다. 같은 행을 두고' in told
    # Which it does not know is asked, once, of what it left unsaid alone.
    writer = Writes(half)
    asked = answered(None, language, engine=writer, asked=HALF_SAID[language])
    assert (asked.clarification.term, len(writer.asked)) == (whose, 2)
    assert answered(choose(post(language), asked, "receiver"), language).rows == found.rows


def test_of_whom_a_follow_up_so_told_is_its_writer_says_and_else_the_person():
    before = answered(by_country("receiver"))
    unsaid = by_country("receiver", filters=[graded()])
    of_senders = by_country("receiver", filters=[graded("sender")])
    found, _ = follows(before, unsaid, of_senders)
    assert found.status == "answered" and found.rows == answered(of_senders).rows
    # Which is what is kept then, as an answer of it doubted is mended.
    again, writer = follows(before, unsaid, of_senders, client=Reviews(False, True), check=True)
    assert (again.status, again.rows, len(writer.asked)) == ("answered", found.rows, 3)
    # Which it does not know is asked, once, of what is new alone.
    asked, writer = follows(before, unsaid)
    assert (asked.clarification.term, len(writer.asked)) == ("Clients", 2)
    chosen = choose(post(), asked, "receiver")
    assert answered(chosen).rows == answered(of_gold("receiver")).rows
    # What it had chosen is not its to change there: another question.
    changed, _ = follows(before, unsaid, by_country("sender", filters=[graded("sender")]))
    assert (changed.status, changed.refusal.code) == (
        "not_answerable",
        "spec.relationship_unkept",
    )
    # A new question is of no client yet.
    anew, writer = follows(before, of_gold(), edits=False)
    assert anew.clarification.term == "Country, Clients · Grade" and len(writer.asked) == 1


def test_a_follow_up_is_told_of_no_condition_its_writer_was_not_shown():
    """A default filter is placed by the code on every question, and shown to no writer."""
    known = ours()
    before = answered(
        choose(known, answered(by_country("receiver"), known=known), "receiver"), known=known
    )
    assert [(c.column, c.via) for c in before.spec.filters] == [("grade", ["receiver"])]
    new, said = (
        by_country("receiver", filters=[since(w, "2025-01-01")]) for w in (None, "receiver")
    )
    found, writer = follows(before, new, said, known=known)
    assert found.status == "answered" and len(writer.asked) == 2
    assert f"앞 답은 같은 표의 {CLIENTS}.country(Country)은 via" in writer.told[0]


def _regional_choices(*states):
    from core.knowledge.twin_joins import distinct_joins

    whole, spec, _ = world()
    join = whole.joins[0]
    whole.joins = distinct_joins(
        [join.model_copy(update={"parent_conditions": [("state", state)]}) for state in states],
        whole.tables,
    )
    return whole, spec


def _keeps_states(whole, *states):
    from core.query.firewall import DataScope, visible
    from core.query.row_scope import RowScope

    rows = RowScope(table="d.airports", column="state", values=frozenset(states))
    return visible(whole, DataScope(rows=(rows,)))


@pytest.mark.parametrize("allowed", [["NorthCounty"], ["OtherCounty"]])
def test_private_join_choices_never_select_a_route_or_change_to_a_later_engine(allowed):
    whole, spec = _regional_choices("NorthCounty", "SouthCounty")
    via = whole.joins[-1].id
    assert "SouthCounty" in via

    def not_chosen(*_):
        pytest.fail("the question has not picked a relationship")

    original = ask(whole, spec, not_chosen)
    assert len(original.clarification.options) == 2
    before = whole.model_dump_json()
    restricted = _keeps_states(whole, *allowed)
    found = ask(restricted, spec, not_chosen)
    assert not found.sql and not found.rows
    if "NorthCounty" in allowed:
        assert found.status == "needs_clarification" and found.fallthrough == []
        assert found.clarification.question == original.clarification.question
        [offered] = found.clarification.options
        assert offered.join_path.via == [whole.joins[0].id]
        chosen = apply(restricted, found.spec, offered.join_path)
        assert chosen.dimensions[0].via == offered.join_path.via
        assert not found.spec.dimensions[0].via
    else:
        assert found.status == "not_answerable" and found.clarification is None
        assert found.spec is None and found.message
        assert [f.code for f in found.fallthrough] == ["access.condition"]
        assert "NorthCounty" not in found.model_dump_json()
    assert "SouthCounty" not in found.model_dump_json()
    assert whole.model_dump_json() == before
    assert len(restricted.joins) == 2
    hidden = next(o for o in original.clarification.options if via in o.join_path.via)
    with pytest.raises(ValueError, match="relationship choice changed"):
        apply(restricted, original.spec, hidden.join_path)


def test_a_third_hidden_relationship_does_not_suppress_two_allowed_choices():
    whole, spec = _regional_choices("NorthCounty", "EastCounty", "SouthCounty")
    shown = _keeps_states(whole, "NorthCounty", "EastCounty")
    result = ask(shown, spec, lambda *_: pytest.fail("no choice made"))
    assert result.status == "needs_clarification"
    assert "SouthCounty" not in result.model_dump_json()
    assert {tuple(o.join_path.via) for o in result.clarification.options} == {
        (join.id,) for join in whole.joins[:2]
    }
    for option in result.clarification.options:
        chosen = apply(shown, result.spec, option.join_path)
        assert chosen.dimensions[0].via == option.join_path.via


def test_a_visible_choice_after_a_private_twin_does_not_name_the_private_route_in_the_read():
    whole, spec = _regional_choices("HiddenState", "VisibleState")
    restricted = _keeps_states(whole, "VisibleState")
    asked = ask(restricted, spec, lambda *_: pytest.fail("no choice made"))
    [visible] = asked.clarification.options
    assert visible.join_path.via == [whole.joins[1].id]
    chosen = apply(restricted, asked.spec, visible.join_path)
    _, _, rows = world()
    rows["d.airports"] = [("A", "VisibleState"), ("B", "HiddenState"), ("C", "HiddenState")]
    result = ask(restricted, chosen, on_duck(restricted, rows))
    assert result.status == "answered" and result.read.joins
    assert "HiddenState" not in result.model_dump_json()
    assert result.spec.dimensions[0].via == visible.join_path.via
    assert all(j.join in ("", whole.joins[1].id) for j in result.read.joins)
