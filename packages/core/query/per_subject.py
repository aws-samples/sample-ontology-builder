"""A question back offering ways to aggregate a column the answer has one value of for each
subject it shows: no choice, so never asked.

The intent model, reading a question that shows each subject's own value beside a figure
over its child rows (each site's area beside its total cost), at times asks how to
aggregate that value (the largest, the average, the smallest, the total). Each subject has
one value of it, so every such option is the same number per subject: a person asked
spends a turn of the few a question has on nothing, and the words the answer still needs
come too late (2026-12-06, BIRD-Interact s2o/s2p: an ask spent so, the definitions asked
after it ran out of asks).

Decided by structure, never by the options' words: every option refers to the same one
column and nothing else (what tells them apart is words alone), and the column is one value
for each subject the spec breaks down by: the subject's table holds it, or a table its rows
reach one each (an N:1 or 1:1 join from it, as listed). A subject is the table whose rows a
dimension identifies: a column counted to hold one value a row (knowledge.counted.one_per_row),
or a column joined to such a key of a parent (its parent the subject). Where the keys or the
joins are not known, nothing is said and the question back stays.
"""

from core.knowledge.counted import one_per_row
from core.knowledge.model import KnowledgeSnapshot, TermRef
from core.query.settle import _reached
from core.query.spec import Clarification, QuerySpec


def subjects(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[str]:
    """The tables whose rows the spec's breakdown identifies: of each dimension that is a
    plain column (no bins, period grain, labels or rows_in), its own table when the column
    holds one value a row, or the parent its column joins by the parent's key."""
    tables = {t.id: t for t in snapshot.tables}
    found: set[str] = set()
    for d in spec.dimensions:
        if (
            not d.column
            or d.table not in tables
            or d.bins
            or d.time_grain
            or d.labels is not None
            or d.rows_in is not None
        ):
            continue
        if d.column in one_per_row(tables[d.table]):
            found.add(d.table)
            continue
        for j in snapshot.joins:
            if (
                j.child_table == d.table
                and j.cardinality in ("N:1", "1:1")
                and [c for c, _ in j.pairs] == [d.column]
                and j.parent_table in tables
                and not j.parent_conditions
                and (
                    j.parent_unique is True or j.pairs[0][1] in one_per_row(tables[j.parent_table])
                )
            ):
                found.add(j.parent_table)
    return found


def _one_column(asking: Clarification) -> TermRef | None:
    """The one column every option of the question back refers to, and nothing else (no
    value, no other table or column, no relationship or year the code issued). None: two
    options refer to anything apart, or fewer than two options."""
    if len(asking.options) < 2:
        return None
    refs: set[tuple[str, str]] = set()
    for option in asking.options:
        if option.join_path is not None or option.year is not None or option.days is not None:
            return None
        if not option.refers or any(not r.table or not r.column or r.values for r in option.refers):
            return None
        refs |= {(r.table or "", r.column or "") for r in option.refers}
    if len(refs) != 1:
        return None
    [(table, column)] = refs
    return TermRef(table=table, column=column)


def asked_per_subject(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> TermRef | None:
    """The column of the spec's own question back when it is no choice: every option the
    same one column (_one_column), one value for each subject the spec breaks down by
    (module docstring). None otherwise."""
    asking = spec.clarify
    if spec.answerable or asking is None:
        return None
    ref = _one_column(asking)
    if ref is None or ref.table is None:
        return None
    if not any(ref.table in _reached(snapshot, s) for s in subjects(snapshot, spec)):
        return None
    return ref


def not_a_choice(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> str | None:
    """What the writer is told when its question back is no choice (asked_per_subject):
    the column is shown as each subject's own value, beside the figures, and the question
    read again (asking back only what the answer still needs). None: a real choice."""
    ref = asked_per_subject(snapshot, spec)
    if ref is None:
        return None
    return (
        f"The server measured that {ref.table}.{ref.column} holds one value for each row "
        "the question breaks down by (its own table, or a table those rows reach one each): "
        "every option of your question back is that same value, so it is no choice. Do not "
        "ask it. Show it as each row's own value, a dimension beside the figures, never "
        "aggregated over the rows joined to it. Keep the original filters and figures; ask "
        "back only what the answer still needs, every such word in one question."
    )
