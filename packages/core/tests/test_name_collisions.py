"""A word naming several metrics of one subject defined apart: found at publish
(knowledge/name_collisions.py) and asked back when a question says it
(query/metric_choice.py). Synthetic tables only."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge, TermKnowledge
from core.knowledge.name_collisions import (
    figure_names,
    name_collisions,
    with_name_collisions,
)
from core.knowledge.publication import requires_review
from core.query.metric_choice import metric_asked, metric_choice, namesake_choice
from core.query.spec import (
    Condition,
    Dimension,
    InnerQuery,
    Measure,
    QuerySpec,
    RelativePeriod,
    Stated,
    Top,
    TopPerGroup,
)

REGISTRY = table(
    "d.gadget",
    [
        column("gadget_id", "string", "identifier"),
        column("state", "string", "code", values=["on", "off"]),
    ],
    role="dimension",
    grain_columns=["gadget_id"],
)
LOG = table(
    "d.signup",
    [column("dt", "string", "time"), column("gadget_id", "string", "identifier")],
)


def metric(table_id, name, label, *, synonyms=(), filters=(), aggregation="count_distinct"):
    return MetricKnowledge(
        id=f"{table_id}.{name}",
        name=name,
        label=label,
        synonyms=list(synonyms),
        table=table_id,
        aggregation=aggregation,
        target_column="gadget_id",
        filters=list(filters),
        time_column=None,
    )


ON = metric(
    "d.gadget",
    "on_gadgets",
    "켜진 기기 수",
    synonyms=["등록 기기"],
    filters=[Filter(column="state", op="=", value="on")],
)
ALL = metric("d.gadget", "gadgets", "등록 기기 수", synonyms=["등록 기기"])
SIGNED = metric("d.signup", "signed", "가입 기기 수", synonyms=["등록 기기"])


def known(*metrics, **extra):
    return with_name_collisions(
        snapshot(
            [REGISTRY, LOG],
            joins=[join("d.signup", "d.gadget", ("gadget_id", "gadget_id"))],
            metrics=list(metrics),
            **extra,
        )
    )


def test_a_word_naming_metrics_of_one_subject_defined_apart_collides():
    [collision] = name_collisions(known(ON, ALL))
    assert collision.word == "등록 기기"
    assert collision.metrics == sorted([ON.id, ALL.id])
    # Across tables, of one entity (joined), with other conditions: it collides too.
    [across] = name_collisions(known(ON, SIGNED))
    assert across.metrics == sorted([ON.id, SIGNED.id])


def test_no_collision_for_one_definition_written_twice_or_another_subject():
    # Two plain counts of one entity on two tables: two definitions of one figure
    # (definitions.py), not a collision.
    assert name_collisions(known(ALL, SIGNED)) == []
    # Not of one subject: no join, no concept.
    apart = snapshot([REGISTRY, LOG], metrics=[ON, SIGNED])
    assert name_collisions(apart) == []
    # An invalid metric names nothing.
    broken = ALL.model_copy(update={"status": "invalid"})
    assert name_collisions(known(ON, broken)) == []


def asked(metric_id):
    return QuerySpec(answerable=True, measures=[Measure(metric=metric_id, label="기기 수")])


def test_a_question_saying_the_word_is_asked_which_metric_it_means():
    knowledge = known(ON, ALL)
    _, asking = metric_choice(knowledge, asked(ALL.id), "지난주 등록 기기 몇 대야?")
    assert asking is not None and asking.kind == "choice" and asking.term == "등록 기기"
    assert [o.label.split(" (")[0] for o in asking.options] == ["등록 기기 수", "켜진 기기 수"]
    on = next(o for o in asking.options if o.label.startswith("켜진"))
    assert [(r.table, r.column, r.values) for r in on.refers] == [("d.gadget", "state", ["on"])]


def test_no_ask_when_the_question_tells_them_apart_or_a_term_defines_the_word():
    knowledge = known(ON, ALL)
    # Another word: not this one.
    assert metric_choice(knowledge, asked(ALL.id), "기기 몇 대야?")[1] is None
    # Its own label, which the other does not have.
    assert metric_choice(knowledge, asked(ALL.id), "등록 기기 수 알려줘")[1] is None
    # Both asked.
    both = QuerySpec(
        answerable=True,
        measures=[Measure(metric=ALL.id, label="a"), Measure(metric=ON.id, label="b")],
    )
    assert metric_choice(knowledge, both, "등록 기기 둘 다")[1] is None
    # A person's term for the word (an earlier answer to the question).
    term = TermKnowledge(
        term="등록 기기",
        meaning="켜진 기기",
        source="conversation:c",
        added_by="u",
        added_at=datetime.now(UTC),
    )
    defined = knowledge.model_copy(update={"terms": [term]})
    assert metric_choice(defined, asked(ALL.id), "등록 기기 몇 대야?")[1] is None


def test_a_person_kept_from_one_of_them_is_not_asked():
    from core.query.firewall import DataScope, visible

    knowledge = known(ON, SIGNED)
    assert knowledge.name_collisions
    # The signup log kept from them: one metric left, no choice to ask about.
    seen = visible(knowledge, DataScope(tables=frozenset({"d.gadget"})))
    assert seen.name_collisions == []
    whole = visible(knowledge, DataScope(denied_columns=frozenset({"d.signup.dt"})))
    assert [c.metrics for c in whole.name_collisions] == [sorted([ON.id, SIGNED.id])]
    # Of three, it is a choice between the two they see, and the third is not named.
    of_three = known(ON, ALL, SIGNED)
    [every] = of_three.name_collisions
    [choice] = visible(of_three, DataScope(tables=frozenset({"d.gadget"}))).name_collisions
    assert set(every.metrics) == {ON.id, ALL.id, SIGNED.id}
    assert set(choice.metrics) == {ON.id, ALL.id}


def test_found_collisions_alone_never_hold_a_publish_for_review():
    before = snapshot([REGISTRY, LOG], metrics=[ON, ALL])
    assert not requires_review(before, with_name_collisions(before))


def test_every_publication_finds_them_on_the_metrics_as_they_now_are():
    from application.knowledge.knowledge_store import prepare_snapshot

    plain = snapshot(
        [REGISTRY, LOG],
        joins=[join("d.signup", "d.gadget", ("gadget_id", "gadget_id"))],
        metrics=[ON, ALL],
    )
    assert [c.word for c in prepare_snapshot(plain).name_collisions] == ["등록 기기"]
    # A person's edit taking the synonym away: none any more.
    edited = plain.model_copy(update={"metrics": [ON.model_copy(update={"synonyms": []}), ALL]})
    stale = edited.model_copy(update={"name_collisions": prepare_snapshot(plain).name_collisions})
    assert prepare_snapshot(stale).name_collisions == []


def _pairwise(snapshot):
    """The definition, pair by pair: a word's metrics of one subject (one table; a
    concept holding both ends; a one-pair join meeting one end on the other) defined
    apart (other conditions; on one table, another computation)."""
    from collections import defaultdict
    from itertools import combinations

    from core.knowledge.name_collisions import _conditions, names_of

    def one_subject(a, b):
        if a.table == b.table:
            return True
        if a.target_column is None or b.target_column is None:
            return False
        ends = {f"{a.table}.{a.target_column}", f"{b.table}.{b.target_column}"}
        if any(ends <= set(c.identifiers) for c in snapshot.concepts):
            return True
        return any(
            len(j.pairs) == 1
            and {f"{j.child_table}.{j.pairs[0][0]}", f"{j.parent_table}.{j.pairs[0][1]}"} == ends
            for j in snapshot.joins
        )

    def apart(a, b):
        if _conditions(a) != _conditions(b):
            return True
        return a.table == b.table and (a.aggregation, a.target_column, a.divide_by) != (
            b.aggregation,
            b.target_column,
            b.divide_by,
        )

    by_word = defaultdict(list)
    for m in sorted((m for m in snapshot.metrics if m.status == "valid"), key=lambda m: m.id):
        for w in names_of(m):
            by_word[w].append(m)
    found = []
    for w, named in sorted(by_word.items()):
        clash = {
            x.id
            for a, b in combinations(named, 2)
            if one_subject(a, b) and apart(a, b)
            for x in (a, b)
        }
        if len(clash) > 1:
            found.append((w, sorted(clash)))
    return found


def test_found_by_group_as_the_pairwise_definition_finds_them():
    import random

    from core.knowledge.model import Concept

    tables = [
        table(f"d.t{i}", [column("id", "string", "identifier"), column("v", "double", "measure")])
        for i in range(6)
    ]
    rng = random.Random(7)
    seen = 0
    for trial in range(60):
        metrics = [
            MetricKnowledge(
                id=f"d.t{rng.randrange(6)}.m{k}",
                name=f"m{k}",
                label=rng.choice(["가", "나", "다"]),
                synonyms=rng.sample(["라", "마", "가"], rng.randrange(2)),
                table=(t := f"d.t{rng.randrange(6)}"),
                aggregation=rng.choice(["count_distinct", "sum"]),
                target_column=rng.choice(["id", "v", None]),
                filters=[Filter(column="v", op="=", value=rng.choice(["1", "2"]))]
                if rng.random() < 0.4
                else [],
                time_column=None,
            ).model_copy(update={"id": f"{t}.m{k}"})
            for k in range(rng.randrange(2, 14))
        ]
        concepts = [
            Concept(
                name="c", label="c", identifiers=rng.sample([f"d.t{i}.id" for i in range(6)], 3)
            )
        ]
        joins = [
            join(
                f"d.t{rng.randrange(6)}", f"d.t{rng.randrange(6)}", ("id", rng.choice(["id", "v"]))
            )
            for _ in range(3)
        ]
        joins = [j.model_copy(update={"id": f"j{i}"}) for i, j in enumerate(joins)]
        known = snapshot(tables, joins=joins, metrics=metrics).model_copy(
            update={"concepts": concepts}
        )
        expected = _pairwise(known)
        seen += bool(expected)
        assert [(c.word, c.metrics) for c in name_collisions(known)] == expected, trial
    assert seen > 20  # most trials have collisions to find


def test_thousands_of_metrics_named_alike_are_found_in_seconds():
    import time

    tables = [
        table(f"d.t{i}", [column("id", "string", "identifier"), column("v", "double", "measure")])
        for i in range(233)
    ]
    metrics = [
        MetricKnowledge(
            id=f"d.t{i % 233}.m{i}",
            name=f"m{i}",
            label="일간 활성 유저",
            table=f"d.t{i % 233}",
            aggregation="count_distinct",
            target_column="id",
            filters=[Filter(column="v", op="=", value=str(i % 3))],
            time_column=None,
        )
        for i in range(6000)
    ]
    from core.knowledge.model import Concept

    concepts = [Concept(name="user", label="유저", identifiers=[f"d.t{i}.id" for i in range(233)])]
    start = time.perf_counter()
    [collision] = name_collisions(
        snapshot(tables, metrics=metrics).model_copy(update={"concepts": concepts})
    )
    assert len(collision.metrics) == 6000
    assert time.perf_counter() - start < 5  # pair by pair: 18 million pairs


def test_one_condition_spelled_as_an_equality_or_a_list_of_one_is_no_collision():
    """`= 'on'` and `in ['on']` are one definition."""
    listed = metric(
        "d.gadget",
        "on_gadgets_2",
        "켜진 기기 수",
        synonyms=["등록 기기"],
        filters=[Filter(column="state", op="in", value=["on"])],
    )
    assert name_collisions(known(ON, listed)) == []


def test_numbers_close_together_are_two_conditions():
    """Conditions compare exact values, never a float's formatting."""
    over = metric(
        "d.gadget",
        "big_gadgets",
        "큰 기기 수",
        synonyms=["등록 기기"],
        filters=[Filter(column="size", op=">=", value="1000001")],
    )
    other = metric(
        "d.gadget",
        "big_gadgets_2",
        "큰 기기 수",
        synonyms=["등록 기기"],
        filters=[Filter(column="size", op=">=", value="1000002")],
    )
    assert [c.metrics for c in name_collisions(known(over, other))] != []


def test_an_abbreviation_in_parentheses_is_a_name_a_qualifier_is_not():
    from core.knowledge.name_collisions import names_of

    arppu = metric("dw.pay", "arppu", "결제자당 평균 결제 금액(ARPPU)", synonyms=[])
    assert "arppu" in names_of(arppu)
    per_case = metric("dw.flights", "dep", "평균 출발 지연(건당)", synonyms=[])
    over = metric("dw.flights", "late", "출발 지연 편수(15분 초과)", synonyms=[])
    # A question saying "건당" or "15분 초과" names no figure apart by it.
    assert names_of(per_case) == {"평균 출발 지연(건당)"}
    assert names_of(over) == {"출발 지연 편수(15분 초과)"}


def _amounts(unit: str = "cents") -> tuple:
    """A ledger kept in one unit and two amounts of it, each labelled with that unit."""
    ledger = table(
        "d.ledger",
        [
            column("line_id", "string", "identifier"),
            column("state", "string", "code", values=["posted", "draft"]),
            column("amount", "bigint", "measure", unit=unit),
        ],
    )

    def amount(name: str, label: str, synonyms=(), filters=()) -> MetricKnowledge:
        return metric(
            "d.ledger", name, label, synonyms=synonyms, filters=filters, aggregation="sum"
        ).model_copy(update={"target_column": "amount"})

    posted = [Filter(column="state", op="=", value="posted")]
    both = [
        amount("posted", "Posted amount (cents)", ["net posted"], posted),
        amount("total", "Total amount (cents)", ["net of all lines"]),
    ]
    return ledger, both


def test_the_unit_a_label_ends_with_is_no_name_of_its_figure():
    ledger, [posted, total] = _amounts()
    data = snapshot([ledger], metrics=[posted, total])
    assert name_collisions(data) == []
    # Knowledge published before the unit was told from a name holds the two under it.
    from core.knowledge.model import NameCollision

    stored = data.model_copy(
        update={"name_collisions": [NameCollision(word="cents", metrics=[posted.id, total.id])]}
    )
    question = "Net settled cents in April"
    spec = QuerySpec(answerable=True, measures=[Measure(metric=posted.id, label="Net settled")])
    assert metric_asked(stored, question) is None
    assert metric_choice(stored, spec, question) == (spec, None)
    assert namesake_choice(stored, spec, question) == (spec, None, None)


@pytest.mark.parametrize(
    "written, unit",
    [
        ("s", "seconds"),
        ("min", "minutes"),
        ("ly", "light-years"),
        ("deg", "degrees"),
        ("C", "Celsius"),
        ("m3", "cubic meters"),
        ("kph", "kilometers per hour"),
        ("tons", "tons per day"),
        # And the column's unit the shorter of the two.
        ("seconds", "s"),
        ("kg", "Kg"),
    ],
)
def test_the_unit_a_label_writes_shorter_or_longer_than_its_column_is_no_name(written, unit):
    from core.knowledge.model import NameCollision

    ledger, both = _amounts(unit)
    labels = (f"Longest wait ({written})", f"Average wait ({written})")
    named = [m.model_copy(update={"label": label}) for m, label in zip(both, labels, strict=True)]
    data = snapshot([ledger], metrics=named)
    assert name_collisions(data) == []
    # Knowledge published before it was told so is read by the same rule.
    word = written.casefold()
    found = [NameCollision(word=word, metrics=sorted(m.id for m in named))]
    stored = data.model_copy(update={"name_collisions": found})
    question = f"What is the wait in {written} by state?"
    spec = QuerySpec(answerable=True, measures=[Measure(metric=named[0].id, label="Wait")])
    assert metric_asked(stored, question) is None
    assert metric_choice(stored, spec, question) == (spec, None)


@pytest.mark.parametrize(
    "label, unit",
    [
        # An abbreviation of the figure, whose letters its unit happens to hold in order.
        ("Cost per order (CPO)", "cents per box or bag"),
        ("Posted cost per order (CPO)", "cents per box or bag"),
        # Letters the unit does not hold so, or holds from no start of a word.
        ("Posted value (PV)", "points"),
        ("Posted wait (nds)", "seconds"),
        ("Posted wait (sm)", "seconds"),
        # No unit known.
        ("Posted wait (s)", ""),
    ],
)
def test_a_word_in_parentheses_that_is_no_unit_of_the_column_is_a_name(label, unit):
    ledger, both = _amounts(unit)
    labels = (label, f"Whole {label}")
    named = [m.model_copy(update={"label": x}) for m, x in zip(both, labels, strict=True)]
    word = label.rpartition("(")[2][:-1].casefold()
    assert all(word in figure_names(m, {ledger.id: ledger}) for m in named)
    assert [c.word for c in name_collisions(snapshot([ledger], metrics=named))] == [word]


def test_the_end_of_a_word_after_an_apostrophe_says_no_figure():
    """BIRD-Interact m1 robot_7: "each robot's cycle time" was asked which figure "s" means."""
    ledger, both = _amounts("points")
    named = [
        m.model_copy(update={"label": label})
        for m, label in zip(both, ("Posted size (S)", "Whole size (S)"), strict=True)
    ]
    data = with_name_collisions(snapshot([ledger], metrics=named))
    assert [c.word for c in data.name_collisions] == ["s"]
    for said in ("each ledger's lines", "each ledger\u2019s lines", "in 2026's lines"):
        assert metric_asked(data, f"How many are {said}?") is None
    # Said as a word, or quoted by itself: asked still.
    for said in ("What is S by state?", "What is 'S' by state?", "상태별 'S'는?"):
        asking = metric_asked(data, said)
        assert asking is not None and asking.term.casefold() == "s", said


def test_an_abbreviation_or_a_synonym_that_is_a_unit_s_word_is_still_a_name():
    # "(CLV)" abbreviates its figure: no unit of the column. The unit itself, where someone
    # wrote it as a synonym, is what they call the figure.
    ledger, [posted, total] = _amounts("points")
    named = [
        m.model_copy(update={"label": label})
        for m, label in ((posted, "Posted value (CLV)"), (total, "Whole value (CLV)"))
    ]
    assert [c.word for c in name_collisions(snapshot([ledger], metrics=named))] == ["clv"]
    ledger, [posted, total] = _amounts()
    called = [m.model_copy(update={"synonyms": ["cents"]}) for m in (posted, total)]
    assert [c.word for c in name_collisions(snapshot([ledger], metrics=called))] == ["cents"]


def test_a_word_beside_the_unit_still_asks_which_figure_it_names():
    ledger, [posted, total] = _amounts()
    named = [m.model_copy(update={"synonyms": ["ledger amount"]}) for m in (posted, total)]
    data = with_name_collisions(snapshot([ledger], metrics=named))
    assert [c.word for c in data.name_collisions] == ["ledger amount"]
    asking = metric_asked(data, "What is the ledger amount in cents?")
    assert asking is not None and asking.term == "ledger amount"


def _sold(word: str, *units: str) -> tuple:
    """A sale's amount kept in each of `units`, each its own metric, both called `word`."""
    sales = table(
        "d.sales",
        [
            column("sale_id", "string", "identifier"),
            *(column(f"amount_{i}", "double", "measure", unit=u) for i, u in enumerate(units)),
        ],
    )
    metrics = [
        metric("d.sales", f"m{i}", f"Whole {word} ({u})", synonyms=[word], aggregation="sum")
        for i, u in enumerate(units)
    ]
    metrics = [m.model_copy(update={"target_column": f"amount_{i}"}) for i, m in enumerate(metrics)]
    return with_name_collisions(snapshot([sales], metrics=metrics)), metrics


@pytest.mark.parametrize(
    "units, word, question",
    [
        # Shorter than the word, before it, and longer than it, after it.
        (("USD", "KRW"), "매출", "지난달 USD 매출은?"),
        (("USD", "KRW"), "revenue", "What was the revenue in USD last month?"),
        (("minutes", "hours"), "use", "Total use in minutes last month?"),
    ],
)
def test_the_unit_a_question_says_picks_the_figure_in_it(units, word, question):
    data, [mine, other] = _sold(word, *units)
    assert [c.word for c in data.name_collisions] == [word]

    def read(m: MetricKnowledge) -> QuerySpec:
        return QuerySpec(answerable=True, measures=[Measure(metric=m.id, label=word)])

    assert metric_asked(data, question) is None
    assert metric_choice(data, read(mine), question) == (read(mine), None)
    assert namesake_choice(data, read(mine), question) == (read(mine), None, None)
    # The one in another unit was not asked for: which is meant is asked.
    assert metric_choice(data, read(other), question)[1] is not None
    assert namesake_choice(data, read(other), question)[1] is not None
    # Neither unit said, or one inside another word, tells nothing.
    for said in (question.replace(units[0], ""), question.replace(units[0], f"{units[0]}x")):
        asking = metric_asked(data, said)
        assert asking is not None and asking.term == word
        assert metric_choice(data, read(mine), said)[1] is not None
        assert namesake_choice(data, read(mine), said)[1] is not None


def _reading(*metrics: MetricKnowledge) -> QuerySpec:
    measures = [Measure(metric=m.id, label=m.label) for m in metrics]
    return QuerySpec(answerable=True, measures=measures)


@pytest.mark.parametrize(
    "units, word, question, early",
    [
        # What the question keeps, or how far back it looks, is no unit of the figure's. A number
        # that might be how many rows are asked for is the spec's to read first.
        (
            ("minutes", "hours"),
            "watch time",
            "How long is watch time for shows under 30 minutes?",
            False,
        ),
        (("days", "hours"), "use", "What was the use in the last 7 days?", False),
        (("minutes", "hours"), "시청 시간", "30 minutes 이내인 영상의 시청 시간은?", False),
        (("minutes", "hours"), "시청 시간", "30분 이내인 영상의 시청 시간은?", True),
        (("USD", "KRW"), "매출", "1,000USD 이상인 주문의 지난달 매출은?", True),
        (("minutes", "hours"), "視聴時間", "30 minutes 以内の動画の視聴時間は？", False),  # noqa: RUF001
        (("minutes", "hours"), "視聴時間", "30分以内の動画の視聴時間は？", True),  # noqa: RUF001
        (("minutes", "hours"), "視聴時間", "長さが30 minutes以内の動画の視聴時間は？", False),  # noqa: RUF001
        (("USD", "JPY"), "売上", "1,000 USD 以上の注文の先月の売上は？", True),  # noqa: RUF001
    ],
)
def test_the_unit_of_an_amount_the_question_says_picks_no_figure(units, word, question, early):
    data, members = _sold(word, *units)
    assert (metric_asked(data, question) is not None) is early
    for m in members:
        assert metric_choice(data, _reading(m), question)[1] is not None
        assert namesake_choice(data, _reading(m), question)[1] is not None


STORE = Dimension(table="d.sales", column="sale_id", label="store")


@pytest.mark.parametrize(
    "word, question, rows",
    [
        ("revenue", "What are the top 10 USD revenue stores?", {"top": Top(n=10)}),
        ("매출", "상위 5 USD 매출 매장은?", {"top": Top(n=5)}),
        ("売上", "上位 5 USD 売上の店は？", {"top": Top(n=5)}),  # noqa: RUF001
        (
            "revenue",
            "The top 3 USD revenue stores of each region?",
            {"top_per_group": TopPerGroup(dimension=0, n=3)},
        ),
        (
            "revenue",
            "How many regions hold the top 10 USD revenue stores?",
            {"over": InnerQuery(measures=[], dimensions=[STORE], top=Top(n=10))},
        ),
    ],
)
def test_a_unit_after_how_many_rows_are_asked_for_picks_the_figure_in_it(word, question, rows):
    data, [mine, other] = _sold(word, "USD", "KRW")

    def read(m: MetricKnowledge, **fields) -> QuerySpec:
        return _reading(m).model_copy(update=fields)

    assert metric_asked(data, question) is None
    assert metric_choice(data, read(mine, **rows), question) == (read(mine, **rows), None)
    assert namesake_choice(data, read(mine, **rows), question)[1] is None
    # The figure in another unit was not asked for, nor is the number one the spec reads so.
    for spec in (read(other, **rows), read(mine)):
        assert metric_choice(data, spec, question)[1] is not None
        assert namesake_choice(data, spec, question)[1] is not None


@pytest.mark.parametrize(
    "question, fields",
    [
        ("The top 10 stores by use in the last 10 days?", {}),
        # The rows asked for said in a word, the number the period's or a condition's.
        (
            "The top ten stores by use in the last 10 days?",
            {"period_relative": RelativePeriod(relative="last_n_days", n=10)},
        ),
        (
            "The top ten stores by use of 10 days or more?",
            {"filters": [Condition(table="d.sales", column="amount_0", op=">=", value="10")]},
        ),
        (
            "The top ten stores by use in the last 10 days?",
            {"stated": [Stated(kind="period", quote="the last 10 days")]},
        ),
    ],
)
def test_an_amount_the_same_as_the_rows_asked_for_is_still_an_amount(question, fields):
    data, [mine, _] = _sold("use", "days", "hours")
    spec = _reading(mine).model_copy(update={"top": Top(n=10), **fields})
    assert metric_choice(data, spec, question)[1] is not None
    assert namesake_choice(data, spec, question)[1] is not None


@pytest.mark.parametrize(
    "units, word, question",
    [
        (("USD", "KRW"), "revenue", "What was the revenue last month in KRW, not in USD?"),
        (("USD", "KRW"), "매출", "지난달 매출을 USD 말고 KRW로?"),
        (("USD", "JPY"), "売上", "先月の売上を USD ではなく JPY で？"),  # noqa: RUF001
    ],
)
def test_two_units_said_pick_neither_figure(units, word, question):
    data, members = _sold(word, *units)
    # The spec reads which is meant, or both; of one alone, it is asked.
    assert metric_asked(data, question) is None
    for m in members:
        assert metric_choice(data, _reading(m), question)[1] is not None
        assert namesake_choice(data, _reading(m), question)[1] is not None
    assert metric_choice(data, _reading(*members), question)[1] is None
    assert namesake_choice(data, _reading(*members), question)[1] is None


@pytest.mark.parametrize(
    "units, word, question",
    [
        # A date before it is no amount of it, and an amount's unit no other figure's.
        (("USD", "KRW"), "revenue", "What was the 2026 USD revenue?"),
        (("USD", "KRW"), "revenue", "What was the Q3 USD revenue?"),
        (("USD", "KRW"), "매출", "7월 USD 매출은?"),
        (("USD", "JPY"), "売上", "7月の USD 売上は？"),  # noqa: RUF001
        (("minutes", "days"), "use", "Total use in minutes over the last 7 days?"),
        (("minutes", "hours"), "시청 시간", "2 hours 이상인 영상의 시청 시간은 몇 minutes?"),
    ],
)
def test_a_unit_the_question_asks_for_still_picks_the_figure_in_it(units, word, question):
    data, [mine, other] = _sold(word, *units)
    assert metric_asked(data, question) is None
    assert metric_choice(data, _reading(mine), question) == (_reading(mine), None)
    assert namesake_choice(data, _reading(mine), question) == (_reading(mine), None, None)
    assert metric_choice(data, _reading(other), question)[1] is not None


def test_a_unit_both_are_named_by_tells_neither():
    data, [mine, _] = _sold("revenue", "USD", "KRW")
    data.metrics[1].synonyms.append("USD")
    spec = QuerySpec(answerable=True, measures=[Measure(metric=mine.id, label="revenue")])
    question = "What was the revenue in USD last month?"
    assert metric_choice(data, spec, question)[1] is not None
    assert namesake_choice(data, spec, question)[1] is not None


def test_the_unit_said_keeps_the_figure_read_and_never_moves_it_to_another_table_s():
    from core.knowledge.model import DefinitionPair

    ledger, [posted, _] = _amounts()
    branches = table("d.branch", [column("branch_total", "double", "measure", unit="USD")])
    total = metric("d.branch", "total", "Branch total (USD)", aggregation="sum").model_copy(
        update={"target_column": "branch_total"}
    )
    data = snapshot(
        [ledger, branches],
        metrics=[posted, total],
        definition_pairs=[DefinitionPair(metrics=(posted.id, total.id))],
    )
    # The model's own label says a word of the other's name: asked, unless the unit says it.
    spec = QuerySpec(answerable=True, measures=[Measure(metric=posted.id, label="Branch sum")])
    assert namesake_choice(data, spec, "The sum in April?")[1] is not None
    assert namesake_choice(data, spec, "The sum in cents in April?") == (spec, None, None)
    # A unit names no figure: the other one's is no reason to read it in place of this one.
    assert namesake_choice(data, spec, "The sum in USD in April?")[1] is not None
