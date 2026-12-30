"""Whose rows another table's are: the one decision of the counted rows' subject, for the compiler
(the plan's rows_in and point.pick; the same graph-sharing as the rule graph). The subject is the
one the question states, else the one the counted columns name, else the nearest by join path; two
left equally near are not chosen between. Whose the counted table's own rows are, `whose_own`."""

from collections.abc import Callable, Set
from typing import NamedTuple

from core.knowledge.counted import one_per_row
from core.knowledge.labels import table_label
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.query.spec import QuerySpec


class Untied(ValueError):
    """No one subject: the words said, and the subjects left equally near."""

    def __init__(self, message: str, entities: list[str], code: str = "") -> None:
        super().__init__(message)
        self.entities = entities
        # Its code where the compiler refuses it so (rows_in.tie), else "".
        self.code = code


def counted_columns(snapshot: KnowledgeSnapshot, spec: QuerySpec, base_id: str) -> set[str]:
    """The counted table's columns the question counts or breaks down by: what names its
    subject (a distinct count of players: the player)."""
    return figures_columns(snapshot, spec) | breakdown_columns(spec, base_id)


def breakdown_columns(spec: QuerySpec, base_id: str) -> set[str]:
    """The counted table's columns the question breaks down by."""
    return {d.column for d in spec.dimensions if d.table == base_id and d.column}


def figures_columns(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[str]:
    """The columns the question's figures count."""
    metrics = {m.id: m for m in snapshot.metrics}
    found: set[str] = set()
    for measure in spec.measures:
        metric = metrics.get(measure.metric or "")
        column = (
            measure.column if measure.metric is None else (metric.target_column if metric else None)
        )
        if column:
            found.add(column)
    return found


def _identifiers(table: TableKnowledge) -> set[str]:
    return {c.name for c in table.columns if c.role == "identifier" and not c.partition_key}


def same_subject(snapshot: KnowledgeSnapshot, base_id: str, other_id: str) -> set[tuple[str, str]]:
    """(base column, other column) pairs measured to hold the same subject: both joining
    one parent key, or holding the same values with no join between them. A table's rows
    elsewhere in itself (the same players a month later) hold it in the same column."""
    if base_id == other_id:
        return {(c, c) for c in _identifiers(snapshot.table(base_id))}

    def keys(table_id: str) -> dict[tuple[str, str], str]:
        return {
            (j.parent_table, j.pairs[0][1]): j.pairs[0][0]
            for j in snapshot.joins
            if j.child_table == table_id and len(j.pairs) == 1 and not j.parent_conditions
        }

    mine, theirs = keys(base_id), keys(other_id)
    found = {(mine[k], theirs[k]) for k in mine.keys() & theirs.keys()}
    for d in snapshot.shared_domains:
        if (d.table, d.other_table) == (base_id, other_id):
            found.add((d.column, d.other_column))
        elif (d.table, d.other_table) == (other_id, base_id):
            found.add((d.other_column, d.column))
    return found


def named_apart(
    snapshot: KnowledgeSnapshot, one: tuple[str, str], other: tuple[str, str]
) -> tuple[str, str, str] | None:
    """(a parent, the column of it that `one` holds, the one that `other` does), of two
    (table, column)s each known to name that parent's rows and never by the same column: one
    holds a customer's code and the other its id, never one value whoever they are of. None
    where they name some parent by one column, or were measured to hold the same values; and
    where of either no parent is known, or no one of both, which says nothing of them."""

    def named(table_id: str, column: str) -> set[tuple[str, str]]:
        return {
            (j.parent_table, j.pairs[0][1])
            for j in snapshot.joins
            if j.child_table == table_id
            and [child for child, _ in j.pairs] == [column]
            and not j.parent_conditions
        }

    mine, theirs = named(*one), named(*other)
    if mine & theirs or (one[1], other[1]) in same_subject(snapshot, one[0], other[0]):
        return None
    apart = [(parent, key, its) for parent, key in mine for p, its in theirs if p == parent]
    return min(apart, default=None)


def untied_hint(snapshot: KnowledgeSnapshot, base_id: str, other_id: str) -> str:
    """What a refusal of no tie between the counted rows and another table's says more
    ("" when nothing): the pairs of shared values the analysis left unconfirmed between
    the two, by their code (why they tie nothing until the steward confirms one), and the
    tables of the same source the other table is tied to (by a join, or by values
    measured to be the same subject's), for the question to be read again from one."""
    held = sorted(
        {
            p.reason
            for p in snapshot.unconfirmed_pairs
            if {p.table, p.other_table} == {base_id, other_id}
        }
    )
    said = (
        " 두 테이블의 같은 값은 각자의 행 번호일 수 있어 같은 대상으로 보지 않았습니다"
        f" ({', '.join(held)}). 같은 대상이면 지식에서 확인해 주세요."
        if held
        else ""
    )
    other = snapshot.table(other_id)
    ties = []
    for table in snapshot.tables:
        if table.id == other_id or table.source_id != other.source_id:
            continue
        same = sorted(mine for mine, _ in same_subject(snapshot, table.id, other_id))
        joined = any(
            {j.child_table, j.parent_table} == {table.id, other_id} for j in snapshot.joins
        )
        if same or joined:
            ties.append(f"{table.id}({', '.join(same) or '조인'})")
    return said + (f" 이을 수 있는 테이블: {', '.join(ties[:6])}." if ties else "")


class Tie(NamedTuple):
    """How rows of another table belong to the counted rows' subject: the other table's
    column equals `table`.`column` of the counted rows, their own column wherever they
    hold one (a row whose parent is missing keeps its key); `entity`: the subject, as
    it is named to the reader."""

    other: str
    table: str
    column: str
    entity: str


def own_key(table: TableKnowledge) -> str | None:
    """A table's own subject when it has no parent to be counted by: its verified key less
    its dated partition key, when one column is left (a daily snapshot of members keyed by
    its day and its member). None: no such key."""
    left = [k for k in table.key_columns if k not in table.temporal_partition_keys]
    return left[0] if table.key_verified and len(left) == 1 else None


def names_one_row(table: TableKnowledge) -> frozenset[str]:
    """The columns each value of which names one row of a table, so that nobody they name has
    another there: counted to be one over the whole table (counted.one_per_row); or, of a table
    read by its newest partition, whose key was counted in that one alone, an event's own number:
    that key less its day, where the analysis says a row is told by it and by nothing else."""
    if not (table.temporal_partition_keys or table.latest_partition):
        return one_per_row(table)
    key = own_key(table)
    if key is None or table.role != "event" or table.grain_columns != [key]:
        return frozenset()
    return frozenset({key})


class Own(NamedTuple):
    """Whose the rows of a table are among its own: the subject (`entity`, the table itself where
    no table of them is known), and the columns of a row that name them, none where its
    relation with the entity says by which."""

    entity: str
    columns: tuple[str, ...] = ()


def whose_own(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    counted: Set[str],
    broken_down_by: Set[str],
    *,
    stated: bool = False,
) -> Own | None:
    """Whose rows of the counted table itself a question asks of (definition table rows_in.own):
    someone who can have several there, never the row alone. A column that names one row each
    (names_one_row) names nobody with a row a month later, or with two: asked by it, every table
    answered 0. So it is whom the identifiers of the row name that the question counts (`counted`)
    or breaks down by, but for those columns: each by its value whether or not a table of them is
    known, and by all the columns of a relation it is only a part of. Where the question names
    nobody so, the only one the rows are known to be of: the one parent an identifier of theirs
    refers to (by a code they hold, a region's, it would be every row of that region), or whom the
    key of a daily snapshot, less its day, names. The table itself `stated` as the subject is whom
    that key names, else whom an identifier counted does, else one broken down by.

    None where nobody is told: refused, as two are (Untied), never chosen between."""
    alone, own = names_one_row(table), own_key(table)
    daily = own if own is not None and own not in alone else None
    if stated and daily is not None:
        return Own(table.id, (daily,))
    relations = [j for j in snapshot.joins if j.child_table == table.id and not j.parent_conditions]
    ids = _identifiers(table)
    figures, breakdowns = (x & ids - alone for x in (counted, broken_down_by))
    whose: dict[tuple[str, ...], str] = {}
    for column in sorted(figures or breakdowns if stated else figures | breakdowns):
        refers = [j for j in relations if column in dict(j.pairs)]
        by_itself = [j for j in refers if len(j.pairs) == 1]
        for j in by_itself or refers:
            whose.setdefault(tuple(sorted(c for c, _ in j.pairs)), j.parent_table)
        if not refers:
            whose[(column,)] = table.id
    if len(whose) == 1:
        [(columns, entity)] = whose.items()
        return Own(table.id if stated else entity, columns)
    subjects = {*whose.values()}
    if not whose and not stated:
        # A relation of the table to itself tells nobody whose a row is: which other row it
        # names (names_another), and beside whom the rows are of it takes nothing away.
        others = [j for j in relations if j.parent_table != table.id]
        known = [j for j in others if not ids or any(c in ids for c, _ in j.pairs)]
        subjects = {j.parent_table for j in known}
        if daily is not None and not any([c for c, _ in j.pairs] == [daily] for j in known):
            subjects.add(table.id)
        if len(subjects) == 1:
            [entity] = subjects
            return Own(entity, (daily,)) if entity == table.id and daily else Own(entity)
    if len(subjects) < 2 or stated:
        return None
    raise Untied(
        f"{table_label(snapshot, table.id)}의 행이 누구의 것인지 여럿입니다("
        + ", ".join(table_label(snapshot, e) for e in sorted(subjects))
        + "). 어느 대상 기준인지 정해 주세요.",
        sorted(subjects),
    )


def names_another(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> tuple[str, str] | None:
    """(the column of a row that names another row of its own table, the key it is named by), where
    one relation of the table with itself is all that says so: the slip a slip takes the place of,
    whom somebody reports to. None where no relation does; where two do (the slip it replaces, the
    slip it was copied from), for which of them is meant is not told; and where the key does not
    name one row (names_one_row): the rows of a day taken again each day bear one key many times."""
    alone = names_one_row(table)
    found = {
        (child, key)
        for j in snapshot.joins
        if j.child_table == j.parent_table == table.id and not j.parent_conditions
        for child, key in (j.pairs if len(j.pairs) == 1 else [("", "")])
    }
    return next(((c, k) for c, k in found if k in alone), None) if len(found) == 1 else None


def own_rows_ask_nothing(counted: str, other: str, subject: str, dated: bool) -> bool:
    """Rows in the counted table itself, of its own subject, with no date to read them by:
    every counted row is one of them, so whether it has any asks nothing (D8). Dated, it
    asks the subject's rows of a later period: a retention, answered."""
    return counted == other == subject and not dated


def tie(
    snapshot: KnowledgeSnapshot,
    base_id: str,
    other_id: str,
    subject: str | None,
    counted: set[str],
    purpose: str,
    distance: Callable[[str, str], int | None],
    code: str = "rows_in.tie",
) -> Tie | None:
    """`_tie`'s decision, never one through another subject's column: a count of an
    identifier (members) tied through a code or a date both tables hold (a region both
    join, a day of the same values) counts every member of that region or day, a silent
    wrong number (a grouped query). Whoever asks it (rows elsewhere, a date picked
    per subject, periods of a subject: every caller ties here): refused, coded as the
    plan's own tie refuses it (`code`, its caller's: point.tie for a date picked, else
    rows_in.tie; never read from the purpose's words); a tie through an identifier
    stays."""
    found = _tie(snapshot, base_id, other_id, subject, counted, purpose, distance)
    if found is None:
        return found
    # Whom the rows elsewhere are about: their own subject, named by their identifier. A
    # population of it ("those whose first payment was yesterday") is tied through it;
    # through anything else (a code both tables hold, a dictionary, a dimension) it would
    # be every row sharing that attribute, never the population asked (a grouped query:
    # tied by country, 32 rows for 20). Unless the question names the subject; a table of
    # no identifier measured is tied as before.
    theirs = _identifiers(snapshot.table(other_id))
    if not subject and theirs and found.other not in theirs:
        raise Untied(
            f"{table_label(snapshot, other_id)}의 행은 {', '.join(sorted(theirs))}의 대상인데, "
            f"{found.other}(으)로 이으면 같은 {found.other}의 모든 행이 세어집니다. 어느 "
            "대상으로 이을지 정해 주세요.",
            [found.entity],
            code=code,
        )
    if found.table != base_id:
        return found
    ids = _identifiers(snapshot.table(base_id))
    if counted & ids and found.column not in ids:
        named = ", ".join(sorted(counted & ids))
        raise Untied(
            f"{table_label(snapshot, other_id)}의 행을 세는 대상({named})"
            f"과 이을 키가 없습니다: {found.column}은(는) 대상의 키가 아니라, 그것으로 이으면 같은"
            f" {found.column}의 모든 대상이 세어집니다.",
            [found.entity],
            code=code,
        )
    return found


def _tie(
    snapshot: KnowledgeSnapshot,
    base_id: str,
    other_id: str,
    subject: str | None,
    counted: set[str],
    purpose: str,
    distance: Callable[[str, str], int | None],
) -> Tie | None:
    """How rows of another table belong to the counted rows' subject: (the other
    table's column, the subject table, its column). None when nothing ties them.

    The subject is the one asked for, else the one the counted columns name (a count of
    distinct players: the player), else the nearest. Two left equally near (a player and
    a game both tie the two tables) are not chosen between: it says so. Only what was
    measured ties two tables: a join, or values found to be the same subject's.
    """
    base = snapshot.table(base_id)
    same = same_subject(snapshot, base_id, other_id)
    # The counted rows' own subject, held by the other table too (a player's id in both):
    # tied on it directly, whatever else the two join through.
    direct = sorted((mine, theirs) for mine, theirs in same if mine in counted)
    if not subject and len(direct) == 1:
        [(column, theirs)] = direct
        # Named, when the knowledge knows its entity, as that entity (the players).
        entity = next(
            (
                (j.parent_table, dict(j.pairs)[column])
                for j in snapshot.joins
                if j.child_table == base_id and len(j.pairs) == 1 and column in dict(j.pairs)
            ),
            (base_id, column),
        )
        return Tie(theirs, base_id, column, entity[0])
    named = {
        join.parent_table
        for join in snapshot.joins
        if join.child_table == base_id and any(c in counted for c, _ in join.pairs)
    }
    if set(base.key_columns) & counted:
        named.add(base_id)
    candidates = []
    for join in snapshot.joins:
        if join.child_table != other_id or len(join.pairs) != 1 or join.parent_conditions:
            continue
        if subject and join.parent_table != subject:
            continue
        child, parent = join.pairs[0]
        if join.parent_table == base_id:
            candidates.append((0, child, join.parent_table, parent))
            continue
        far = distance(base_id, join.parent_table)
        if far is None:
            continue
        candidates.append((far, child, join.parent_table, parent))
    if not subject and named:
        candidates = [c for c in candidates if c[2] in named] or candidates
    if not candidates:
        # No join from the other table: values measured to be the same subject's.
        keyed = {c for j in snapshot.joins if j.child_table == base_id for c, _ in j.pairs}
        pairs = sorted(same)
        preferred = (
            [p for p in pairs if p[0] in counted] or [p for p in pairs if p[0] in keyed] or pairs
        )
        if subject or not preferred:
            return None
        if len(preferred) > 1:
            raise Untied(
                f"{table_label(snapshot, other_id)}와(과) 이을 식별자가 여럿입니다("
                + ", ".join(mine for mine, _ in preferred)
                + "). 세는 컬럼이나 나누는 기준으로 어느 대상인지 정해 주세요.",
                [base_id],
            )
        [(mine, theirs)] = preferred
        return Tie(theirs, base_id, mine, base_id)
    nearest = min(c[0] for c in candidates)
    entities = sorted({c[2] for c in candidates if c[0] == nearest})
    if len(entities) > 1:
        raise Untied(
            f"{table_label(snapshot, other_id)}의 {purpose} 대상이 여럿입니다("
            + ", ".join(table_label(snapshot, e) for e in entities)
            + "). 어느 대상 기준인지 정해 주세요.",
            entities,
        )
    near = [c for c in candidates if c[0] == nearest]
    # Of two ways to the one subject, the one to its own key: another (a member's highest
    # character) points at an attribute of it, not at who it is (D8).
    keyed = [c for c in near if c[3] == own_key(snapshot.table(c[2]))]
    _, child, parent_table, parent = min(keyed or near)
    if parent_table == base_id:
        return Tie(child, base_id, parent, base_id)
    # One join from the counted rows to the subject: its key is their own column.
    own = next(
        (
            j.pairs[0][0]
            for j in snapshot.joins
            if j.child_table == base_id
            and j.parent_table == parent_table
            and len(j.pairs) == 1
            and j.pairs[0][1] == parent
            and not j.parent_conditions
        ),
        None,
    )
    if own is not None:
        return Tie(child, base_id, own, parent_table)
    return Tie(child, parent_table, parent, parent_table)
