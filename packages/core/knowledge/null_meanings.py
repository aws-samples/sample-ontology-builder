"""What an empty value means, as the interpretation read it: a figure of its own.

The interpreting model says, of a column whose empty value the evidence gives a meaning,
what those rows are ("취소된 항공편" where dep_time is missing: ColumnMeaning.empty_means).
Said only in a metric's caveat, the answering model read it one time and asked the next
("2013년에 취소된 항공편은 몇 편이야?" answered 8255 by dep_time IS NULL, then asked "취소된
항공편을 어떻게 판단할까요?" with the same knowledge).

Here, at publish, each such reading becomes a count of the table's rows where that column
is empty, named as the model named them: one reading, the knowledge's, for every run. A
reading of this analysis is taken, else the one the active version kept for the same
table and column. Never a domain's convention written here: only what the analysis said,
of a column the table holds.
"""

from core.analysis.interpret import EmptyMeaning, Filter
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm


def with_null_readings(
    snapshot: KnowledgeSnapshot, published: KnowledgeSnapshot | None = None
) -> KnowledgeSnapshot:
    """`snapshot` with a count of rows where a column is empty for each reading of what
    that empty value means (module docstring), unless a metric of that count, or of that
    name, is there already."""
    readings: dict[tuple[str, str], EmptyMeaning] = {}
    if published is not None:
        here = {(t.database, t.name): t for t in snapshot.tables}
        for kept in published.tables:
            table = here.get((kept.database, kept.name))
            if table is None:
                continue
            columns = {c.name for c in table.columns}
            for c in kept.columns:
                if c.empty_means is not None and c.name in columns:
                    readings[(table.id, c.name)] = c.empty_means
    for table in snapshot.tables:
        for c in table.columns:
            if c.empty_means is not None:
                readings[(table.id, c.name)] = c.empty_means
    names = {(m.table, m.name) for m in snapshot.metrics}
    counted = {
        (m.table, f.column)
        for m in snapshot.metrics
        if m.aggregation == "count"
        and m.target_column is None
        and len(m.filters) == 1
        and (f := m.filters[0]).op == "is null"
    }
    added: list[MetricKnowledge] = []
    for (table_id, column), said in readings.items():
        phrase = said.rows.strip()
        name = f"{column}_empty_rows"
        if not phrase or (table_id, column) in counted or (table_id, name) in names:
            continue
        if any(_norm(phrase) in names_of(m) for m in snapshot.metrics if m.table == table_id):
            continue  # a figure of that name is there: the phrase names it, not this
        added.append(
            MetricKnowledge(
                id=f"{table_id}.{name}",
                name=name,
                label=said.count_label.strip() or phrase,
                synonyms=[phrase],
                description=f"{column}이(가) 비어 있는 행의 수: 해석이 '{phrase}'(으)로 읽은 뜻",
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
