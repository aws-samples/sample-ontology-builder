"""What an answer says when the figure it counted has two definitions (knowledge/
definitions.py: two metrics counting one entity on two tables, measured apart): the other
one named, never its value, so no second query and no unmeasured cost; once a person has
decided which is the project's, nothing on that side, and on the other side which one the
project's is. A pair equal on every measured day, or not measured, says nothing.

Decided after the answer, whichever path gave it, from what it read: the QuerySpec's
metrics as its spec names them; for SQL Ontop or a model wrote, an output column that
counts the distinct values of a pair metric's column over that metric's table, with no
condition of its own and no condition on that table besides the period and its rules
(query/ratios.py, the answer's Read). What cannot be told so is said nothing of: a note
is never a guess."""

from knoria_core.knowledge.labels import table_label
from knoria_core.knowledge.model import DefinitionPair, KnowledgeSnapshot, MetricKnowledge
from knoria_core.query.notes import Note, note
from knoria_core.query.ratios import outputs
from knoria_core.query.read import Read
from knoria_core.query.spec import QuerySpec


def _apart(snapshot: KnowledgeSnapshot) -> list[DefinitionPair]:
    return [p for p in snapshot.definition_pairs if p.agree is False]


def metrics_counted(
    snapshot: KnowledgeSnapshot,
    candidates: list[MetricKnowledge],
    *,
    spec: QuerySpec | None,
    sql: str,
    read: Read | None,
    by_spec: bool,
) -> set[str]:
    """The ids of `candidates` the answer counted: the spec's own (`by_spec`), else the
    outputs of its SQL that count one as its definition does."""
    ids = {m.id for m in candidates}
    if by_spec:
        named = {m.metric for m in spec.measures} if spec is not None else set()
        return ids & named
    if read is None:
        return set()
    filtered = {f.table for f in read.filters}
    found = set()
    for counted in outputs(sql):
        for m in candidates:
            if (
                counted.aggregation == "count_distinct"
                and counted.column == f"{m.table}.{m.target_column}"
                and counted.rows_from == m.table
                and not counted.condition
                and m.table not in filtered
            ):
                found.add(m.id)
    return found


def definition_notes(
    snapshot: KnowledgeSnapshot,
    *,
    spec: QuerySpec | None,
    sql: str,
    read: Read | None,
    by_spec: bool,
) -> list[Note]:
    """The notes an answer carries for each pair metric it counted (module docstring)."""
    pairs = _apart(snapshot)
    if not pairs:
        return []
    metrics = {m.id: m for m in snapshot.metrics}
    candidates = [metrics[i] for p in pairs for i in p.metrics if i in metrics]
    counted = metrics_counted(snapshot, candidates, spec=spec, sql=sql, read=read, by_spec=by_spec)
    said: list[Note] = []
    for pair in pairs:
        for mine in [i for i in pair.metrics if i in counted]:
            other = next(i for i in pair.metrics if i != mine)
            if mine not in metrics or other not in metrics or pair.decided == mine:
                continue
            m, o = metrics[mine], metrics[other]
            if pair.decided is None:
                said.append(
                    note(
                        "figure.other_definition",
                        metric=m.label,
                        table=table_label(snapshot, m.table),
                        other=o.label,
                        other_table=table_label(snapshot, o.table),
                    )
                )
            else:
                said.append(
                    note(
                        "figure.project_definition",
                        project=o.label,
                        project_table=table_label(snapshot, o.table),
                        metric=m.label,
                        table=table_label(snapshot, m.table),
                    )
                )
    return said
