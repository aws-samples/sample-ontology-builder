"""Tables that share a label: told apart where the knowledge is read, and given labels of
their own where an analysis writes them.

Two tables under one label (a game's user master and its region's, each "공통 유저
마스터") are one word to a model choosing between them and to a person reading the
answer's notes: the model asked which was meant, the notes could not say. Where a label
is shown (table_labels), one several tables share is shown with the table's own name
after it, whatever wrote the labels. Where an analysis writes them
(distinct_table_labels), each gets what its name, its database or its role has that the
others' do not; tables nothing structural tells apart are left as they are and named,
for the analysis to say. Never decided by the words of a label.
"""

import re
from collections import defaultdict
from collections.abc import Iterable

from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge


def _key(label: str) -> str:
    return re.sub(r"\s+", "", label.strip().lower())


def label_groups(tables: Iterable[TableKnowledge]) -> list[list[TableKnowledge]]:
    """The groups of two or more tables of one label (by its letters, not its spacing)."""
    groups: dict[str, list[TableKnowledge]] = defaultdict(list)
    for table in tables:
        if table.label:
            groups[_key(table.label)].append(table)
    return [g for g in groups.values() if len(g) > 1]


def table_labels(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Table id -> the label to show: its own, else its name; one several tables share,
    with the table's name after it."""
    shown = {t.id: t.label or t.name for t in snapshot.tables}
    for group in label_groups(snapshot.tables):
        for table in group:
            shown[table.id] = f"{table.label.strip()} ({table.name})"
    return shown


def label_collisions(tables: Iterable[TableKnowledge]) -> list[list[str]]:
    """The ids of each group of tables sharing a label, sorted."""
    return sorted(sorted(t.id for t in group) for group in label_groups(tables))


def name_words(name: str) -> list[str]:
    """The words of a table's name, lowered: what a question may name it by."""
    return [t for t in re.split(r"[^0-9a-zA-Z가-힣]+", name.lower()) if t]


def distinct_table_labels(
    tables: list[TableKnowledge],
) -> tuple[dict[str, str], list[list[str]]]:
    """For each group of tables sharing a label, a label of its own for each that its
    structure tells apart (table id -> label), and the groups nothing structural does.

    A table's mark is what only it of its group has: the words of its name the others'
    lack ("asia" of a region's user master), else its database, else its role; one that
    has none is marked by its name. Every table of the group is marked, none left bare: a
    bare label would read as the one meant, which nothing in the knowledge says (a game's
    user master beside its region's, asked by the game's name alone, is to be asked
    back). Any left alike is named, not guessed."""
    relabelled: dict[str, str] = {}
    unresolved: list[list[str]] = []
    for group in label_groups(tables):
        words = {t.id: name_words(t.name) for t in group}
        common = set.intersection(*(set(w) for w in words.values()))
        marks: dict[str, str] = {}
        for t in group:
            own = [w for w in words[t.id] if w not in common]
            if own:
                marks[t.id] = " ".join(own)
        bare = [t for t in group if t.id not in marks]
        for field in ("database", "role"):
            if len(bare) <= 1:
                break
            values = [getattr(t, field) for t in bare]
            if len(set(values)) == len(values):
                marks.update({t.id: str(getattr(t, field)) for t in bare})
                bare = []
        if len(bare) == 1:
            marks[bare[0].id] = bare[0].name
            bare = []
        labels = {t.id: f"{t.label.strip()} ({marks[t.id]})" for t in group if t.id in marks}
        if len(bare) > 1 or len({_key(v) for v in labels.values()}) < len(labels):
            unresolved.append(sorted(t.id for t in group))
            continue
        relabelled.update(labels)
    return relabelled, sorted(unresolved)


# A label longer than this is a description written as a label: the table's name reads better.
SHORT_LABEL = 24


def table_label(snapshot: KnowledgeSnapshot, table_id: str) -> str:
    """A table's short label, told apart from another's of the same label by its name
    (table_labels); a long one is its name."""
    table = snapshot.table(table_id)
    label = table_labels(snapshot)[table_id] if table.label else ""
    return label if label and len(label) <= SHORT_LABEL else table.name
