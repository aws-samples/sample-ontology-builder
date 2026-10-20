"""A word naming several metrics of one subject defined apart: found at publish
(knowledge/name_collisions.py) and asked back when a question says it
(query/metric_choice.py). Synthetic tables only."""

import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge, TermKnowledge
from core.knowledge.name_collisions import name_collisions, with_name_collisions
from core.knowledge.publication import requires_review
from core.query.metric_choice import metric_choice
from core.query.spec import Measure, QuerySpec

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
