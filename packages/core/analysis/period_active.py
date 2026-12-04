"""The "active in a period" count of an entity table that keeps each entity's last activity.

A table of one row per entity (a device, an account) holding when each was last seen (a
last heartbeat, ping, login or access) answers "how many were active / connected in
July": the entities whose last activity falls in the period. The model interpreting it
gives each metric one time column, usually the row's creation time, and a count over
that answers "how many were registered in July" instead. A question asking who was
connected then falls on an event table's metric, which a table whose data does not
reach back that far answers with nothing (query/settle.py by_cover).

Proposed here, after the model's answer, from the structure alone: one row per entity
(one grain column, unique in the profile, an identifier of a concept) and a column the
model said is the entity's last activity (ColumnMeaning.time_sense), holding time. The
metric counts the distinct entities on that column's period, named in the project's
language with the words people use for it (active, connected; 활성, 접속; アクティブ, 接続). What it
cannot count is said in its unknowns: an entity active in a past period and again since
has only its latest activity kept, so a past period counts fewer than were active then.
"""

from dataclasses import dataclass

from core.analysis.interpret import (
    Concept,
    InterpretationResult,
    Metric,
    TableInterpretation,
    holds_time,
)
from core.analysis.profile import ColumnProfile, TableProfile
from core.sources.catalog import Table


@dataclass(frozen=True)
class _Words:
    """The metric's words in one language, around the concept's label ({c})."""

    label: str
    description: str
    synonyms: tuple[str, ...]
    unknowns: str


_WORDS = {
    "ko": _Words(
        label="활성 {c} 수",
        description="기간 안에 마지막 활동 시각({column})이 든 {c} 수. 기간에 접속(활동)한 {c}",
        synonyms=("접속 {c} 수", "접속한 {c} 수", "활성 {c}", "통신한 {c} 수", "연결된 {c} 수"),
        unknowns="마지막 활동 시각만 있어, 지난 기간에 활동한 뒤 다시 활동한 {c}는 그 기간에 "
        "세지 않는다(최근 기간일수록 정확)",
    ),
    "en": _Words(
        label="active {c} count",
        description="{c}s whose last activity ({column}) falls in the period: the {c}s "
        "active or connected then",
        synonyms=("connected {c}s", "active {c}s", "{c}s online", "{c}s seen"),
        unknowns="only the last activity is kept: a {c} active in a past period and again "
        "since is not counted in it (exact for recent periods)",
    ),
    "ja": _Words(
        label="アクティブ{c}数",
        description="期間内に最終活動時刻({column})がある{c}の数。期間中に接続(活動)した{c}",
        synonyms=("接続{c}数", "アクティブ{c}", "稼働{c}数", "通信した{c}数"),
        unknowns="最終活動時刻のみのため、過去の期間に活動しその後も活動した{c}はその期間に"
        "数えない(最近の期間ほど正確)",
    ),
}
# One row per entity: the grain column's values as many as its rows, nearly.
UNIQUE_SHARE = 0.99


def _one_per_entity(
    meaning: TableInterpretation, profiles: dict[str, ColumnProfile]
) -> tuple[str, Concept] | None:
    if meaning.role in ("event", "dictionary") or len(meaning.grain_columns) != 1:
        return None
    [key] = meaning.grain_columns
    seen = profiles.get(key)
    if seen is None or not seen.non_null or seen.distinct < UNIQUE_SHARE * seen.non_null:
        return None
    concept = next((c for c in meaning.concepts if key in c.identifier_columns), None)
    return (key, concept) if concept is not None else None


def period_active_metric(
    meaning: TableInterpretation, table: Table, profile: TableProfile, language: str = "ko"
) -> Metric | None:
    """The period-active count the table supports (module docstring), or None: not one
    row per entity, no last-activity column holding time, or the model gave it already."""
    profiles = {c.name: c for c in profile.columns}
    entity = _one_per_entity(meaning, profiles)
    if entity is None:
        return None
    key, concept = entity
    columns = {c.name: c for c in [*table.columns, *table.partition_keys]}
    found = [
        c.column
        for c in meaning.columns
        if c.column != key
        and c.time_sense == "last_activity"
        and c.column in columns
        and holds_time(columns[c.column].type, profiles.get(c.column))
    ]
    if len(found) != 1:
        return None  # none, or several to choose among: not decided here
    [column] = found
    if any(
        m.aggregation == "count_distinct" and m.target_column == key and m.time_column == column
        for m in meaning.metrics
    ):
        return None
    name = f"active_{concept.name}_count"
    if any(m.name == name for m in meaning.metrics):
        return None
    words = _WORDS.get(language, _WORDS["ko"])
    c = concept.label or concept.name
    return Metric(
        name=name,
        label=words.label.format(c=c),
        description=words.description.format(c=c, column=column),
        synonyms=[s.format(c=c) for s in words.synonyms],
        aggregation="count_distinct",
        target_column=key,
        time_column=column,
        unknowns=[words.unknowns.format(c=c)],
    )


def with_period_active(
    result: InterpretationResult, table: Table, profile: TableProfile, language: str = "ko"
) -> InterpretationResult:
    """The interpretation with the period-active count beside the model's metrics, when
    the table supports one."""
    meaning = result.interpretation
    if result.status != "interpreted" or meaning is None:
        return result
    metric = period_active_metric(meaning, table, profile, language)
    if metric is None:
        return result
    extended = meaning.model_copy(update={"metrics": [*meaning.metrics, metric]})
    return result.model_copy(update={"interpretation": extended})
