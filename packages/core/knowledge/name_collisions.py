"""Words several metrics of one subject, defined apart, are named by (NameCollision).

An analysis names each table's metrics on its own, and people add synonyms: one word
then names two figures ("registered gadgets": the gadgets of the registered status on
one table, every gadget of the registry on another). A question saying that word is
answered from whichever the model happens to pick. Found here at publish, on the
knowledge as published (people's labels and synonyms name most of them), so a question
saying the word is asked which figure it means (query/metric_choice.py).

A word collides when it is a name (semantics._heads: a label or its alias; or a synonym)
of two valid metrics that count one subject and are defined apart: other conditions, or
another aggregation or counted column on the same table. Two plain counts of one entity
on two tables (no condition either) are not this: they are two definitions of one
figure, measured and decided as such (definitions.py), and a period one does not cover
reads the other (query/settle.py). Nor is the unit a label writes after its name
("Posted amount (cents)", "Total amount (cents)"), in full or shorter ("(s)", of seconds):
every amount kept in cents has it (figure_names).
"""

import re
from collections import defaultdict
from collections.abc import Callable, Mapping

from core.analysis.interpret import condition_key
from core.knowledge.counted import counts_rows
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, NameCollision, TableKnowledge
from core.knowledge.namesakes import per_row
from core.knowledge.semantics import _heads, _norm


def names_of(m: MetricKnowledge) -> set[str]:
    """Every word a metric is named by, normalised (semantics._norm)."""
    return _heads(m) | {_norm(s) for s in m.synonyms if s.strip()}


def unit_in_label(m: MetricKnowledge, tables: Mapping[str, TableKnowledge]) -> str:
    """The unit of what a metric computes where its label ends with it in parentheses
    ("Posted amount (cents)", of a column kept in cents), as the label writes it, which may be
    shorter than the column does or longer ("Cycle time (s)", of one kept in seconds);
    normalised; "" otherwise."""
    table = tables.get(m.table)
    column = next((c for c in table.columns if c.name == m.target_column), None) if table else None
    unit = _norm(column.unit or "") if column is not None else ""
    label = _norm(m.label)
    if not unit or not label.endswith(")"):
        return ""
    if label.endswith(f"({unit})"):
        return unit
    name, _, written = (part.strip() for part in label[:-1].rpartition("("))
    shorter = _shortens(written, unit) or _shortens(unit, written)
    return written if shorter and not _initials(written, name) else ""


_WORD = re.compile(r"[^\W\d_]+")


def _shortens(short: str, unit: str) -> bool:
    """Whether `short` is `unit` written shorter: its letters are the unit's, in order, from
    where one of its words starts ("s" of seconds, "min" of minutes, "kph" of kilometers per
    hour, "m3" of cubic meters)."""
    letters = [c for c in short if c.isalpha()]

    def in_order(at: int) -> bool:
        rest = iter(unit[at + 1 :])
        return unit[at] == letters[0] and all(c in rest for c in letters[1:])

    return bool(letters) and any(in_order(w.start()) for w in _WORD.finditer(unit))


def _initials(short: str, name: str) -> bool:
    """Whether `short` is what words of `name` start with, in order: an abbreviation of the
    figure ("Cost per order (CPO)"), whatever its unit is called. One letter is of no name."""
    return len(short) > 1 and short in "".join(w[0][0] for w in _WORD.finditer(name))


def figure_names(m: MetricKnowledge, tables: Mapping[str, TableKnowledge]) -> set[str]:
    """Every word a metric is named by (names_of), but its unit: a question of "net settled
    cents" was asked which of two amounts "cents" means (2026-12-23). A synonym is a name
    whatever it says."""
    return names_of(m) - ({unit_in_label(m, tables)} - {_norm(s) for s in m.synonyms})


def _conditions(m: MetricKnowledge) -> frozenset[tuple[str, str, tuple[str, ...]]]:
    """Its conditions however spelled (`=` or `in` of one value: interpret.condition_key)."""
    return frozenset(condition_key(f) for f in m.filters)


def _subjects(snapshot: KnowledgeSnapshot) -> Callable[[MetricKnowledge], set[tuple[str, str]]]:
    """Each metric's subject keys: two metrics are of one subject exactly
    when they share one (a table; a concept holding both ends; a one-pair join meeting
    one end on the other). Its table; and for one counting a column, each concept whose
    identifiers hold that column, each one-pair join meeting it at either end. Indexed
    once, so a word naming thousands of metrics is not compared pair by pair."""
    concepts: dict[str, set[str]] = defaultdict(set)
    for c in snapshot.concepts:
        for identifier in c.identifiers:
            concepts[identifier].add(c.name)
    joins: dict[str, set[str]] = defaultdict(set)
    for j in snapshot.joins:
        if len(j.pairs) == 1:
            joins[f"{j.child_table}.{j.pairs[0][0]}"].add(j.id)
            joins[f"{j.parent_table}.{j.pairs[0][1]}"].add(j.id)

    def keys(m: MetricKnowledge) -> set[tuple[str, str]]:
        found = {("table", m.table)}
        if m.target_column is not None:
            end = f"{m.table}.{m.target_column}"
            found |= {("concept", c) for c in concepts.get(end, ())}
            found |= {("join", j) for j in joins.get(end, ())}
        return found

    return keys


def _apart(
    group: list[MetricKnowledge],
    tables: dict[str, TableKnowledge],
    by_id: dict[str, MetricKnowledge] | None = None,
) -> set[str]:
    """The metrics of one subject group each defined apart from another of it (other
    conditions, or on one table another aggregation, column or ratio): every one, when
    the group holds two conditions; else those of a table holding two computations. A
    count of a table's rows is one computation whichever key it names (counts_rows)."""
    if len({_conditions(m) for m in group}) > 1:
        return {m.id for m in group}
    by_table: dict[str, set[tuple[str, str | None, str | None]]] = defaultdict(set)
    for m in group:
        table = tables.get(m.table)
        rows = table is not None and counts_rows(table, m)
        if rows:
            key: tuple[str, str | None, str | None] = ("rows", None, m.divide_by)
        elif per_row(m, by_id or {}, tables):
            key = ("avg", m.target_column, None)  # their average (namesakes.per_row)
        else:
            key = (m.aggregation, m.target_column, m.divide_by)
        by_table[m.table].add(key)
    return {m.id for m in group if len(by_table[m.table]) > 1}


def name_collisions(snapshot: KnowledgeSnapshot) -> list[NameCollision]:
    """Each word naming two or more valid metrics of one subject defined apart, with
    every such metric it names, by word: those of a pair of one subject (sharing a
    subject key, _subjects) defined apart (_apart), found by group, not by pair."""
    valid = sorted((m for m in snapshot.metrics if m.status == "valid"), key=lambda m: m.id)
    by_id = {m.id: m for m in snapshot.metrics}
    tables = {t.id: t for t in snapshot.tables}
    by_word: dict[str, list[MetricKnowledge]] = defaultdict(list)
    for m in valid:
        for word in figure_names(m, tables):
            by_word[word].append(m)
    keys = _subjects(snapshot)
    found = []
    for word, named in sorted(by_word.items()):
        if len(named) < 2:
            continue
        groups: dict[tuple[str, str], list[MetricKnowledge]] = defaultdict(list)
        for m in named:
            for key in keys(m):
                groups[key].append(m)
        clash = set().union(*(_apart(g, tables, by_id) for g in groups.values() if len(g) > 1))
        if len(clash) > 1:
            found.append(NameCollision(word=word, metrics=sorted(clash)))
    return found


def with_name_collisions(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The snapshot with its name collisions found again (any it held before replaced)."""
    return snapshot.model_copy(update={"name_collisions": name_collisions(snapshot)})
