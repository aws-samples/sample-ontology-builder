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

Tables alike in structure (table_families: one per game of a template, each its own
game's) are told apart the same way where the knowledge is read, whatever their labels.
"""

import re
import threading
from collections import OrderedDict, defaultdict
from collections.abc import Iterable

from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.sources.json_files import SYSTEM

STRUCTURAL = frozenset(c.lower() for c in SYSTEM)


def _key(label: str) -> str:
    return re.sub(r"\s+", "", label.strip().lower())


def label_groups(tables: Iterable[TableKnowledge]) -> list[list[TableKnowledge]]:
    """The groups of two or more tables of one label (by its letters, not its spacing)."""
    groups: dict[str, list[TableKnowledge]] = defaultdict(list)
    for table in tables:
        if table.label:
            groups[_key(table.label)].append(table)
    return [g for g in groups.values() if len(g) > 1]


# Tables of one family: the same role and at least this share of their own (column, type)
# pairs in common (_shape). Measured on both live projects, 0.95 groups what 1.0 does (identical
# tables only), and 0.9 already joins two distinct facts of near structure (0.935): it is
# a tolerance for a column a template adds, not a tuned threshold.
FAMILY_SHARE = 0.95
# And of at least this many columns, its partition keys counted (_shape): a template is a
# whole table's shape, while two small dictionaries of a code and its name are alike in
# structure and nothing else.
FAMILY_COLUMNS = 5
# Of which at least this many its own (no partition key): an array child's one value beside
# however many partition keys is no template.
FAMILY_OWN_COLUMNS = 2


# A table's shape as families read it: its id, its role, how many columns it has and its
# (column, type) pairs. Two lists of tables of one shape each are grouped alike.
_Shape = tuple[str, str, int, frozenset[tuple[str, str]]]
# The families of the lists of tables read most recently, by their shapes: a compile reads
# them several times over one knowledge (2026-10-21: 7 times, 2.7 s of a 3.4 s pair's
# compile on a 233-table project), each the same pairwise comparison of every table. A
# table edited (a column, its type or role) is another shape: computed anew.
_FAMILIES: OrderedDict[tuple[_Shape, ...], tuple[str, ...]] = OrderedDict()
_FAMILIES_KEPT = 8
_FAMILIES_LOCK = threading.Lock()


def _shape(table: TableKnowledge) -> _Shape:
    """Of its own columns only: a partition key or a column a flattened document export
    writes into every array child (json_files.SYSTEM: its row and parent keys, its position)
    is in every table of its kind, not a template's. 2026-10-21: 110 array children of one
    `value` column each, beside their partition keys and _parent_id/_record_id, were one
    "family", and each child's metrics were carried to the 110 others."""
    pairs = frozenset(
        (c.name.lower(), c.type.lower())
        for c in table.columns
        if not c.partition_key and c.name.lower() not in STRUCTURAL
    )
    # Its width, the floor read on (FAMILY_COLUMNS), counts its partition keys: a region's
    # copy of a four-column template and its date is a whole table's shape (2026-10-22
    # review F10). Not the export's own columns: an array child is one column wide.
    keys = sum(1 for c in table.columns if c.partition_key and c.name.lower() not in STRUCTURAL)
    return (table.id, table.role, len(pairs) + keys, pairs)


def _roots(shapes: tuple[_Shape, ...]) -> tuple[str, ...]:
    """Each table's family root, by position: tables alike in structure (FAMILY_SHARE of
    FAMILY_COLUMNS or more, the same role) joined, and those they reach through another."""
    parent = {s[0]: s[0] for s in shapes}

    def root(table_id: str) -> str:
        while parent[table_id] != table_id:
            table_id = parent[table_id]
        return table_id

    for i, (a, a_role, a_width, left) in enumerate(shapes):
        for b, b_role, b_width, right in shapes[i + 1 :]:
            if (
                min(a_width, b_width) < FAMILY_COLUMNS
                or min(len(left), len(right)) < FAMILY_OWN_COLUMNS
                or a_role != b_role
            ):
                continue
            union = left | right
            if union and len(left & right) / len(union) >= FAMILY_SHARE:
                parent[root(a)] = root(b)
    return tuple(root(s[0]) for s in shapes)


def table_families(tables: Iterable[TableKnowledge]) -> list[list[TableKnowledge]]:
    """The groups of two or more tables alike in structure (FAMILY_SHARE of FAMILY_COLUMNS
    or more, the same role), each with the tables it reaches through another: read from
    their columns alone, no name and no label. The tables are the caller's own."""
    listed = sorted(tables, key=lambda t: t.id)
    shapes = tuple(_shape(t) for t in listed)
    with _FAMILIES_LOCK:
        roots = _FAMILIES.get(shapes)
        if roots is not None:
            _FAMILIES.move_to_end(shapes)
    if roots is None:
        roots = _roots(shapes)
        with _FAMILIES_LOCK:
            _FAMILIES[shapes] = roots
            while len(_FAMILIES) > _FAMILIES_KEPT:
                _FAMILIES.popitem(last=False)
    groups: dict[str, list[TableKnowledge]] = defaultdict(list)
    for table, family in zip(listed, roots, strict=True):
        groups[family].append(table)
    return [g for g in groups.values() if len(g) > 1]


def alike_groups(tables: Iterable[TableKnowledge]) -> list[list[TableKnowledge]]:
    """Tables a reader may take for one another: those of one label and those of one
    family, a group reaching another merged with it."""
    listed = list(tables)
    merged: list[dict[str, TableKnowledge]] = []
    for group in [*label_groups(listed), *table_families(listed)]:
        members = {t.id: t for t in group}
        for other in [m for m in merged if members.keys() & m.keys()]:
            members.update(other)
            merged.remove(other)
        merged.append(members)
    return [sorted(m.values(), key=lambda t: t.id) for m in merged]


def table_labels(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Table id -> the label to show: its own, else its name; one several tables share,
    with the table's name after it."""
    shown = {t.id: t.label or t.name for t in snapshot.tables}
    for group in label_groups(snapshot.tables):
        for table in group:
            shown[table.id] = f"{table.label.strip()} ({table.name})"
    if snapshot.identifier_format == "scoped-v1":
        for table in snapshot.tables:
            shown[table.id] += f" · {table.source_name or table.source_id}"
    return shown


# A label that reads as a sentence (an analysis that wrote a table's description as its
# label) names nothing. Measured on 2026-10-02 over the Korean knowledge then kept: the
# tables' names were at most 27 characters, the descriptions written as labels at least
# 50. Re-measured on 2026-10-18 over every project's active knowledge in ko, en and ja
# (11,000 labels): the longest label was 55 characters (a field path named as a term),
# English labels pressed against the old bound of 40 (translations shortened to "Abn."
# to fit it). The bound is a backstop; the sentence is what names nothing.
NAME_LENGTH = 60

# What makes a label a sentence, in any of the knowledge's languages: a final period
# after a word (not an abbreviation's "No."), a full stop, a sentence's period inside
# the text, a Korean or Japanese sentence ending, an English finite verb inside it. A
# dotted field name (jc.type) or an abbreviation (Abn. Latency) is no sentence.
SENTENCE = re.compile(
    r"(?:[가-힣]|[a-z]{4,}|[)\]%])\.\s*$"
    r"|。"
    r"|(?:[가-힣]|[a-z]{5,})\.\s"
    r"|(?:다|です|ます|である)\s*$"
    r"|\s(?:is|are|was|were|has|have|contains|stores|indicates|represents|means|describes"
    r"|identifies)\s"
)


def a_name(label: str) -> bool:
    """Whether `label` names something: not empty, at most NAME_LENGTH characters, no
    sentence (SENTENCE). The one rule an analysis writes labels by (assemble), a person's
    edit is held to (edit.apply_change), a translation is written by (forms) and a note
    names a table by (note_names)."""
    named = label.strip()
    return bool(named) and len(named) <= NAME_LENGTH and not SENTENCE.search(named)


def note_names(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Table id -> how a note or an asked-back option names it: table_labels' form, with
    a label that is no name (a sentence, over NAME_LENGTH) replaced by the table's name."""
    shown = table_labels(snapshot)
    return {t.id: shown[t.id] if a_name(t.label or t.name) else t.name for t in snapshot.tables}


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


def labelled(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str:
    """A column's label, else its name."""
    found = next((c for c in snapshot.table(table_id).columns if c.name == column), None)
    return found.label if found and found.label else column
