"""What an empty value means, as the interpretation wrote it: a figure of its own.

An interpretation says in its words what a column's empty value stands for: "취소된
항공편(dep_time 없음)", "cancelled flights (dep_time missing)". Said only in a metric's
caveat, the answering model reads it one time and asks the next (2026-10-24 flights:
"2013년에 취소된 항공편은 몇 편이야?" answered 8255 by dep_time IS NULL on every run, then
asked "취소된 항공편을 어떻게 판단할까요?" with the same knowledge).

Here, at publish, each such phrase the knowledge's own words write beside a column of the
table they describe (a metric's unknowns and description, a column's description; of
this analysis and of the active version it keeps) becomes a count of the table's rows
where that column is empty, named by the phrase: one reading, the knowledge's, for every
run. Never a domain's convention written here: only what the words say, of a column the
table holds.
"""

import re

from core.analysis.interpret import Filter
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm

# A phrase, then in parentheses a column and words saying it is empty.
_SAID = re.compile(
    r"([0-9A-Za-z가-힣][0-9A-Za-z가-힣 ·]{1,30}?)\s*[(\uff08]\s*([A-Za-z_][A-Za-z0-9_]*)\s*"
    r"(?:값이\s*|이\s*|가\s*|is\s+)?"
    r"(?:없음|없는\s*경우|없는|비어\s*있음|비어\s*있는|비어\s*있으면|결측|null|missing|empty|blank)"
    r"\s*[)\uff09]",
    re.IGNORECASE,
)
# Words that deny or doubt what a sentence says (review 4b350ef47 No 1: "취소된 운행(left_at
# 없음)으로 간주하면 안 된다" was made a cancellation count, 3 for 1).
_DENIED = re.compile(
    r"않|아니|안\s*(?:된|되|됨)|말아야|말\s*것|금지|불확실|모르|미확인|추정|가정|"
    r"\b(?:not|never|no|unknown|unconfirmed|uncertain|unclear|cannot|can't|doesn't|isn't|"
    r"assumed|presumably|maybe|might)\b",
    re.IGNORECASE,
)
# What a sentence may doubt of the phrase without doubting what it is: whether those rows
# are in another figure ("…(dep_time 없음)이 포함되는지는 확인되지 않았다").
_ONLY_INCLUSION = re.compile(
    r"^\s*(?:이|가|은|는|을|를|도)?\s*(?:포함|들어가|빠지|제외|included|counted)\w*\s*"
    r"(?:되는지|하는지|여부|or\s+not|\b)",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"[^.!?。\n]+")


def _affirmed(text: str, found: re.Match[str]) -> bool:
    """Whether the sentence holding `found` says its phrase is what the empty value means:
    no word denying or doubting it, or one that doubts only whether those rows are counted
    in another figure, after it, with none before it."""
    sentence = next(
        (s for s in _SENTENCE.finditer(text) if s.start() <= found.start() < s.end()), None
    )
    if sentence is None:
        return False
    # The phrase as matched may hold its own denial ("This is not a cancelled trip").
    before = text[sentence.start() : found.start()] + " " + found.group(1)
    after = text[found.end() : sentence.end()]
    if not _DENIED.search(before) and not _DENIED.search(after):
        return True
    return not _DENIED.search(before) and bool(_ONLY_INCLUSION.match(after))


_COUNTED = re.compile(r"(?:수|건수|개수|편수|count)$", re.IGNORECASE)


def _texts(metric: MetricKnowledge) -> list[str]:
    return [metric.description, *metric.unknowns]


def with_null_readings(
    snapshot: KnowledgeSnapshot, published: KnowledgeSnapshot | None = None
) -> KnowledgeSnapshot:
    """`snapshot` with a count of rows where a column is empty for each phrase its words
    (and `published`'s of the same tables) say that empty value means (module docstring),
    unless a metric of that count, or of that name, is there already."""
    tables = {t.id: t for t in snapshot.tables}
    here = {(t.database, t.name): t.id for t in snapshot.tables}
    texts: list[tuple[str, str]] = [
        (m.table, t) for m in snapshot.metrics for t in _texts(m) if m.table in tables
    ]
    texts += [(t.id, c.description) for t in snapshot.tables for c in t.columns]
    if published is not None:
        moved = {
            t.id: here[(t.database, t.name)]
            for t in published.tables
            if (t.database, t.name) in here
        }
        texts += [
            (moved[m.table], t) for m in published.metrics if m.table in moved for t in _texts(m)
        ]
    names = {(m.table, m.name) for m in snapshot.metrics}
    if published is not None:
        names |= {(moved[m.table], m.name) for m in published.metrics if m.table in moved}
    counted = {
        (m.table, f.column)
        for m in snapshot.metrics
        if m.aggregation == "count"
        and m.target_column is None
        and len(m.filters) == 1
        and (f := m.filters[0]).op == "is null"
    }
    # Every reading the words give each column, affirmed or not: a column one of whose
    # readings is denied or doubted gets none (both said: a person's to decide).
    readings: dict[tuple[str, str], list[tuple[str, re.Match[str], bool]]] = {}
    for table_id, text in texts:
        columns = {c.name for c in tables[table_id].columns}
        for found in _SAID.finditer(text or ""):
            if found.group(2) in columns:
                readings.setdefault((table_id, found.group(2)), []).append(
                    (found.group(1).strip(), found, _affirmed(text or "", found))
                )
    added: list[MetricKnowledge] = []
    for (table_id, column), said in readings.items():
        if not all(ok for _, _, ok in said):
            continue
        for phrase, found, _ in said[:1]:
            if (table_id, column) in counted:
                continue
            name = f"{column}_empty_rows"
            if (table_id, name) in names or any(
                _norm(phrase) in names_of(m) for m in snapshot.metrics if m.table == table_id
            ):
                continue  # a figure of that name is there: the phrase names it, not this
            label = phrase if _COUNTED.search(phrase) else f"{phrase} 수"
            added.append(
                MetricKnowledge(
                    id=f"{table_id}.{name}",
                    name=name,
                    label=label,
                    synonyms=[phrase],
                    description=(
                        f"{column}이(가) 비어 있는 행의 수: 해석이 '{found.group(0)}'(으)로 쓴 뜻"
                    ),
                    table=table_id,
                    aggregation="count",
                    target_column=None,
                    filters=[Filter(column=column, op="is null", value="")],
                    time_column=next(
                        (
                            m.time_column
                            for m in snapshot.metrics
                            if m.table == table_id and m.time_column
                        ),
                        None,
                    ),
                )
            )
            counted.add((table_id, column))
            names.add((table_id, name))
    if not added:
        return snapshot
    return snapshot.model_copy(update={"metrics": [*snapshot.metrics, *added]})
