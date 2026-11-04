"""Metrics of one label that count different things in time are given labels of their
own by a person: the analysis proposes one for each namesake that is no event count
("… (누적)", "… (그날 기준)"), through the proposals a person accepts or declines; one
declined is not proposed again. A re-analysis keeps what it measured of a published
metric whose definition it found unchanged."""

from test_query_semantics import column, snapshot, table

from core.knowledge.edit import ProposalAccept, ProposalReject, apply_change
from core.knowledge.merge import merge_source, replace_source
from core.knowledge.model import MetricKnowledge
from core.knowledge.semantics import propose_labels


def metric(id_, semantics, label="활성 유저 수"):
    return MetricKnowledge(
        id=id_,
        name=id_.rsplit(".", 1)[1],
        label=label,
        table=id_.rsplit(".", 1)[0],
        aggregation="count_distinct",
        target_column="user_id",
        time_column="day",
        time_semantics=semantics,
    )


EVENT = metric("dw.visits.users", "event")
STATE = metric("dw.daily.users_that_day", "state")
TOTAL = metric("dw.daily.users_to_date", "cumulative")
OTHER = metric("dw.daily.logins", "state", label="로그인 수")


def labels(known):
    return {
        m.id: (m.label, m.proposed.label if m.proposed else None, m.proposed_by)
        for m in known.metrics
    }


def test_namesakes_that_are_no_event_count_are_proposed_labels_of_their_own():
    proposed = propose_labels(snapshot([], [], [EVENT, STATE, TOTAL, OTHER]), "run-2")
    assert labels(proposed) == {
        EVENT.id: ("활성 유저 수", None, None),  # the reading a question saying none takes
        STATE.id: ("활성 유저 수", "활성 유저 수 (그날 기준)", "run-2"),
        TOTAL.id: ("활성 유저 수", "활성 유저 수 (누적)", "run-2"),
        OTHER.id: ("로그인 수", None, None),
    }


def test_an_accepted_label_ends_the_namesake_and_a_declined_one_is_not_asked_again():
    proposed = propose_labels(snapshot([], [], [EVENT, STATE, TOTAL]), "run-2")
    accepted = apply_change(proposed, ProposalAccept(metric=TOTAL.id))
    settled = apply_change(accepted, ProposalReject(metric=STATE.id))
    assert labels(settled)[TOTAL.id] == ("활성 유저 수 (누적)", None, None)
    assert labels(settled)[STATE.id] == ("활성 유저 수", None, None)
    # The next analysis: the accepted label has no namesake, the declined one stays declined.
    assert labels(propose_labels(settled, "run-3")) == labels(settled)


def test_a_proposal_waiting_is_kept_as_it_is():
    waiting = STATE.model_copy(
        update={"proposed": STATE.model_copy(update={"target_column": "id"}), "proposed_by": "r1"}
    )
    [_, kept] = propose_labels(snapshot([], [], [EVENT, waiting]), "run-2").metrics
    assert (kept.proposed.target_column, kept.proposed_by) == ("id", "r1")


def daily():
    return table(
        "dw.daily",
        [
            column("day", "string", "time", partition_key=True),
            column("user_id", "string", "identifier"),
        ],
        role="snapshot",
        temporal_partition_keys=["day"],
    )


def again(metrics):
    return snapshot([daily()], [], metrics).model_copy(update={"analysis_runs": ["run-2"]})


def test_a_reanalysis_keeps_what_it_measured_of_a_published_metric_it_found_unchanged():
    published = snapshot([daily()], [], [TOTAL.model_copy(update={"time_semantics": None})])
    fresh = again([TOTAL])
    [kept] = replace_source(published, fresh, "s").metrics
    assert (kept.time_semantics, kept.proposed) == ("cumulative", None)
    # Another definition must repeat before it is proposed; its measurement never
    # overwrites what was known of the published computation.
    other = TOTAL.model_copy(update={"target_column": "id", "time_semantics": "state"})
    first = merge_source(published, again([other]), "s")
    assert first.snapshot.metrics[0].time_semantics is None
    assert first.snapshot.metrics[0].proposed is None
    repeated = again([other]).model_copy(update={"analysis_runs": ["run-3"]})
    [proposed] = replace_source(first.snapshot, repeated, "s", readings=first.readings).metrics
    assert (proposed.time_semantics, proposed.proposed.time_semantics) == (None, "state")


def test_a_label_is_proposed_in_its_own_language_and_none_when_that_is_not_known():
    def named(label):
        return [metric(m.id, m.time_semantics, label) for m in (EVENT, STATE, TOTAL)]

    english = propose_labels(snapshot([], [], named("active users")), "run-2")
    assert [m.proposed.label for m in english.metrics if m.proposed] == [
        "active users (as of the day)",
        "active users (to date)",
    ]
    japanese = propose_labels(snapshot([], [], named("アクティブユーザー数")), "run-2")
    assert [m.proposed.label for m in japanese.metrics if m.proposed] == [
        "アクティブユーザー数 (当日時点)",
        "アクティブユーザー数 (累計)",
    ]
    # Ideographs alone may be Japanese or Chinese: no label, the catalog note alone.
    unknown = propose_labels(snapshot([], [], named("活跃用户")), "run-2")
    assert not any(m.proposed for m in unknown.metrics)
