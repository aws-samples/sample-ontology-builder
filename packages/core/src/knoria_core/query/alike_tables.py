"""An answer read from a table another table shares its label with says so, and names the
other: whether the model asked which was meant or took one, the reader sees the choice.

Two tables under one label (knowledge/labels.py: a game's user master and its region's)
are both what a question naming the game by itself may mean, and the knowledge does not
say which. A model asked about it asks back at times and takes one at others, as its
sampling goes; an answer it took one for is right of that one and silent about the
other. Here the answer says it (table.alike), decided after the spec is settled, the
same for both compilers, so that it is said every time, never left to the sampling.

The question tells them apart when its words name the table read (its name, or a word
of its name the others' lack) or a term the spec used points at it: then the answer is
of the table asked for, and nothing is said. A question naming the other is answered
from this one all the same, and said.
"""

from knoria_core.knowledge.labels import label_groups, name_words, table_labels
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import QuerySpec


def _read(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    """The tables the answer's figures and groups are read from, in order."""
    metrics = {m.id: m for m in snapshot.metrics}
    tables: list[str] = []
    for measure in spec.measures:
        metric = metrics.get(measure.metric) if measure.metric else None
        tables += [t for t in (metric.table if metric else measure.table,) if t]
        below = measure.divide_by or (metric.divide_by if metric else None)
        if below and below in metrics:
            tables.append(metrics[below].table)
    tables += [d.table for d in spec.dimensions if d.table and d.table != "over"]
    return list(dict.fromkeys(t for t in tables if t != "over"))


def _named(table_id: str, others: list[str], snapshot: KnowledgeSnapshot, words: str) -> bool:
    """Whether the question's words name the table: its name, or a word of it the
    others' names lack."""
    table = snapshot.table(table_id)
    if table.name.lower() in words:
        return True
    theirs = {w for o in others for w in name_words(snapshot.table(o).name)}
    return any(w in words for w in name_words(table.name) if w not in theirs and len(w) > 2)


def alike_tables(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> list[Note]:
    """For each table the answer reads that shares its label with others the question
    does not tell it apart from, a note naming them (table.alike)."""
    groups = {t.id: g for g in label_groups(snapshot.tables) for t in g}
    if not groups:
        return []
    words = (question or "").lower()
    termed = {
        ref.table
        for term in snapshot.terms
        if term.term in spec.used_terms
        for ref in term.refers
        if ref.table
    }
    shown = table_labels(snapshot)
    said: list[Note] = []
    for table_id in _read(snapshot, spec):
        group = groups.get(table_id)
        if group is None:
            continue
        others = [t.id for t in group if t.id != table_id]
        if table_id in termed or _named(table_id, others, snapshot, words):
            continue
        said.append(
            note(
                "table.alike",
                table=shown[table_id],
                others=", ".join(shown[o] for o in others),
            )
        )
    return said
