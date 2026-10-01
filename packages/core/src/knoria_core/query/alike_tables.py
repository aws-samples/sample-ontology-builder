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

Tables alike in structure (labels.table_families: one per game of a template) are more:
each holds its own game's rows, so reading one the question did not pick is a figure
of another scope. Before such a spec is compiled (family_choice): a question naming one
member is answered from it, whichever the model read; one naming none is answered from
the family's default (a person's term, default_scope), said; with no default it is
asked back, the members its options. Never one picked silently, never all summed: a
spec reading several on purpose is answered as it asks.
"""

import json
from typing import Any

from knoria_core.knowledge.labels import alike_groups, name_words, table_families, table_labels
from knoria_core.knowledge.model import KnowledgeSnapshot, TermRef
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import Clarification, Option, QuerySpec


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


def _termed(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[str]:
    """The tables a term the spec used points at."""
    return {
        ref.table
        for term in snapshot.terms
        if term.term in spec.used_terms
        for ref in term.refers
        if ref.table
    }


def _defaults(snapshot: KnowledgeSnapshot) -> dict[str, tuple[str, str]]:
    """Family member -> (the family's default table, the term that makes it one)."""
    found: dict[str, tuple[str, str]] = {}
    for family in table_families(snapshot.tables):
        ids = {t.id for t in family}
        named = [
            (ref.table, term.term)
            for term in snapshot.terms
            if term.default_scope
            for ref in term.refers
            if ref.table in ids
        ]
        if len(named) == 1:  # more than one is refused where a person sets it (edit.py)
            found.update({i: (named[0][0], named[0][1]) for i in ids})
    return found


def alike_tables(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> list[Note]:
    """For each table the answer reads that shares its label or its structure with others
    the question does not tell it apart from, a note naming them (table.alike); the
    family's default, read for a question naming none, says it is (table.default_scope)."""
    groups = {t.id: g for g in alike_groups(snapshot.tables) for t in g}
    if not groups:
        return []
    words = (question or "").lower()
    termed = _termed(snapshot, spec)
    defaults = _defaults(snapshot)
    shown = table_labels(snapshot)
    said: list[Note] = []
    for table_id in _read(snapshot, spec):
        group = groups.get(table_id)
        if group is None:
            continue
        others = [t.id for t in group if t.id != table_id]
        if table_id in termed or _named(table_id, others, snapshot, words):
            continue
        others_said = ", ".join(shown[o] for o in others)
        if defaults.get(table_id, ("", ""))[0] == table_id:
            term = defaults[table_id][1]
            said.append(
                note("table.default_scope", table=shown[table_id], others=others_said, term=term)
            )
            continue
        said.append(note("table.alike", table=shown[table_id], others=others_said))
    return said


def _retarget(snapshot: KnowledgeSnapshot, spec: QuerySpec, old: str, new: str) -> QuerySpec | None:
    """`spec` reading table `new` where it read `old`, its twin: each reference to the
    table, and each of its metrics as the twin's of the same name. None when the twin
    lacks one of them: then it is not the same question of another scope."""
    metrics = {m.id for m in snapshot.metrics}

    def moved(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: moved(v) for k, v in value.items()}
        if isinstance(value, list):
            return [moved(v) for v in value]
        if value == old:
            return new
        if isinstance(value, str) and value.startswith(old + ".") and value in metrics:
            twin = new + value[len(old) :]
            if twin not in metrics:
                raise LookupError(value)
            return twin
        return value

    try:
        return QuerySpec.model_validate(moved(json.loads(spec.model_dump_json())))
    except LookupError:
        return None


def family_choice(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> tuple[QuerySpec, Clarification | None]:
    """The spec reading the member of each family its question picked (its words, a term
    it used) or, picking none, the family's default; with neither, the question to ask
    back, the members its options. A spec reading several members is left as it asks."""
    families = {t.id: f for f in table_families(snapshot.tables) for t in f}
    if not families:
        return spec, None
    words = (question or "").lower()
    termed = _termed(snapshot, spec)
    defaults = _defaults(snapshot)
    shown = table_labels(snapshot)
    for table_id in _read(snapshot, spec):
        family = families.get(table_id)
        if family is None:
            continue
        ids = [t.id for t in family]
        read = _read(snapshot, spec)
        if sum(i in read for i in ids) > 1:
            continue  # several members on purpose: a figure per member, as asked

        chosen = [
            i for i in ids if i in termed or _named(i, [o for o in ids if o != i], snapshot, words)
        ]
        if table_id in chosen:
            continue
        target = chosen[0] if len(chosen) == 1 else None
        if target is None and not chosen and table_id in defaults:
            target = defaults[table_id][0]
        if target == table_id:
            continue
        moved = _retarget(snapshot, spec, table_id, target) if target else None
        if moved is not None:
            spec = moved
            continue
        options = [
            Option(
                label=shown[i], description=f"{shown[i]}의 행으로 셉니다", refers=[TermRef(table=i)]
            )
            for i in ids
        ]
        asked = Clarification(
            kind="choice",
            term=next((m.label for m in spec.measures if m.label), shown[table_id]),
            question=f"어느 범위로 볼까요? {', '.join(shown[i] for i in ids)}",
            options=options,
        )
        return spec, asked
    return spec, None


def family_gate(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: set[str],
    used_terms: list[str] | None = None,
) -> tuple[Clarification | None, Note | None]:
    """For an answer any path gave (QuerySpec, Ontop, SQL a model wrote), from the tables
    its SQL read: the question to ask back when it read one member of a family that the
    question did not pick (its words, a term it used or names), that the tables it read
    joining it do not decide (each joins it and no other member: one game's own table),
    and that is not the family's default; else the
    default's note when it read the default for a question naming none. The one decision
    every path's answer passes, after its own."""
    families = {t.id: f for f in table_families(snapshot.tables) for t in f}
    words = (question or "").lower()
    used = set(used_terms or [])
    termed = {
        ref.table
        for term in snapshot.terms
        if term.term in used
        or any(w.lower() in words for w in [term.term, *term.synonyms] if w.strip())
        for ref in term.refers
        if ref.table
    }
    defaults = _defaults(snapshot)
    shown = table_labels(snapshot)
    said: Note | None = None
    for table_id in sorted(tables):
        family = families.get(table_id)
        if family is None:
            continue
        ids = [t.id for t in family]
        if sum(i in tables for i in ids) > 1:
            continue  # several members on purpose
        others = [i for i in ids if i != table_id]
        if table_id in termed or _named(table_id, others, snapshot, words):
            continue
        joining = {
            j.child_table
            for j in snapshot.joins
            if j.parent_table == table_id and j.child_table in tables - set(ids)
        }
        if joining and all(
            not any(j.child_table == child and j.parent_table in others for j in snapshot.joins)
            for child in joining
        ):
            # Reached through tables it read that join it and no other member (a game's own
            # character table to that game's user master, for its rules): they decided it.
            # One joining several members (a fact across games) decides nothing.
            continue
        picked_other = any(
            i in termed or _named(i, [o for o in ids if o != i], snapshot, words) for i in others
        )
        if not picked_other and defaults.get(table_id, ("", ""))[0] == table_id:
            said = note(
                "table.default_scope",
                table=shown[table_id],
                others=", ".join(shown[o] for o in others),
                term=defaults[table_id][1],
            )
            continue
        return Clarification(
            kind="choice",
            term=shown[table_id],
            question=f"어느 범위로 볼까요? {', '.join(shown[i] for i in ids)}",
            options=[
                Option(
                    label=shown[i],
                    description=f"{shown[i]}의 행으로 셉니다",
                    refers=[TermRef(table=i)],
                )
                for i in ids
            ],
        ), None
    return None, said
