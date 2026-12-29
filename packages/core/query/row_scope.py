"""What rows of the data one person may read (a member's row scope, beside the tables and
columns of their DataScope).

A rule is of a concept ("store = 3": the rows of every table holding the store's key alike
are those of store 3) or of one table by its own column ("rentals whose staff_id is 1").
Read where the person's knowledge is cut (firewall.visible) and where their SQL runs
(scoped_sql): every table a rule is of is read as the rows it keeps, whatever wrote the SQL
(the plan, Ontop, a model). A table whose rows refer to those, by a chain of N:1 joins (a
rental of a store's copy, a payment of its staff), is read as its rows each of those joins
keeps: a rental is store 3's when its copy is and its staff is, every path held at once,
so no reading of whose it is reads more than another would. A join that holds of some of the
parent's rows alone (its parent_conditions: the sites of one zone) says whose a row is where
the row meets such a parent, and nothing of a row that meets none: that one is theirs by its
other joins, or no one's where none of them gives it a parent. One such table a join of more
than one column, or a loop of joins, reaches is out of the person's view (fenced): what it
keeps the rule does not say. A join of a table with itself (a rental that takes the place of
an earlier one) says which row another goes back to, and nothing of whose either is: the
table's rows are those its other joins keep, wherever the SQL reads them, the earlier row's
as well. The tables the rows refer to (a film, a genre) are read whole: they say what things
are, not whose rows they are.

A rule is held as the whole knowledge says it, whatever of that the person sees (RowView):
a rental's copy says whose it is to one who may read rentals alone (rule_reads). One of
nothing the knowledge holds any more leaves them no row to read (unheld), rather than every
row it kept them from.

The engine's own wall (the session policy, scope_policy) holds tables, not rows: a row scope
is held by the query side alone, and said so where it is set.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property

from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot
from core.query.names_said import Names, names_said
from core.sqltree import read_instead, render


@dataclass(frozen=True)
class RowScope:
    """One rule: of a concept (`concept`, its key's `values`) or of one table's own column
    (`table`, `column`, `values`)."""

    values: frozenset[str]
    concept: str = ""
    table: str = ""
    column: str = ""

    def __post_init__(self) -> None:
        if bool(self.concept) == bool(self.table):
            raise ValueError("A row rule is of a concept or of a table, one of them")
        if self.table and not self.column:
            raise ValueError("A table's row rule names its column")
        if not self.values:
            raise ValueError("A row rule keeps some values")


def _now_named(snapshot: KnowledgeSnapshot, concept: str) -> str:
    """The name of what a rule's concept is now: its own while the knowledge holds it, else
    that of the one the recorded merges put it in (edit.ConceptMerge), one after another. One
    added again by its name is another than the one merged away before: those merges say
    nothing of it."""
    if any(c.name == concept for c in snapshot.concepts):
        return concept
    now = concept
    for edit in snapshot.edits:
        if edit.get("kind") == "concept.merge" and edit.get("concept") == now:
            now = str(edit.get("into"))
        elif edit.get("kind") == "concept.add" and edit.get("name") == concept:
            now = concept
    return now


def _places(snapshot: KnowledgeSnapshot, rule: RowScope) -> list[tuple[str, str]]:
    """The (table, column) each a rule is held on: a concept's on every table holding its
    key alike (an aligned binding of one column), a table's on that table's own column."""
    if rule.table:
        table = next((t for t in snapshot.tables if t.id == rule.table), None)
        # As the knowledge writes it: what it holds of the column is found by its name.
        columns = {c.name.lower(): c.name for c in table.columns} if table else {}
        column = columns.get(rule.column.lower())
        return [(rule.table, column)] if column is not None else []
    name = _now_named(snapshot, rule.concept)
    concept = next((c for c in snapshot.concepts if c.name == name), None)
    known = {t.id for t in snapshot.tables}
    return [
        (b.table, b.columns[0])
        for b in (concept.bindings if concept else ())
        if b.aligned and len(b.columns) == 1 and b.table in known
    ]


def ruled_tables(
    snapshot: KnowledgeSnapshot, rows: Sequence[RowScope]
) -> dict[str, list[tuple[str, frozenset[str]]]]:
    """table id -> (column, values kept) of each rule over it (_places)."""
    found: dict[str, list[tuple[str, frozenset[str]]]] = defaultdict(list)
    for rule in rows:
        for table, column in _places(snapshot, rule):
            found[table].append((column, rule.values))
    return dict(found)


def unheld(whole: KnowledgeSnapshot, rows: Sequence[RowScope]) -> tuple[RowScope, ...]:
    """Of the rules, those of nothing the whole knowledge holds now: a concept removed or
    of no key left, a table or a column gone. What such a rule kept a person from is not
    known (the tables referring to it, for one), so while they have one they read no row
    (restrictions); their owner is told of it where the rules are shown."""
    return tuple(rule for rule in rows if not _places(whole, rule))


@dataclass(frozen=True)
class Restriction:
    """The rows of one table a person may read: those whose `own` columns hold the values
    kept (each rule held), and whose `via` keys are among those of the parent's rows they
    may read (child column, parent table, parent column, the join's parent conditions). A
    key of no parent under a join's conditions is held to its other joins, one of which must
    give the row a parent of theirs."""

    own: tuple[tuple[str, frozenset[str]], ...] = ()
    via: tuple[tuple[str, str, str, tuple[tuple[str, str], ...]], ...] = ()


@dataclass(frozen=True)
class RowNames:
    """What a person's rules keep and keep from them, as the whole knowledge names it: read
    by what it says to them (row_values)."""

    # (table, column) -> the values they may see of each column a rule is of (kept_values),
    # and of each referring to one of those: its values are the same ones.
    kept: Mapping[tuple[str, str], frozenset[str]]
    # The other columns whose values are rows of a restricted table themselves: its key, and
    # those referring to it. Which of them the person may read is not known.
    naming: frozenset[tuple[str, str]]
    # The concepts a rule is of, by their names now.
    concepts: frozenset[str]
    # Those of the things the values a rule is of name, whichever way it is said (_things).
    of_rows: frozenset[str] = frozenset()
    # What people call the values kept, and those kept from them: the names a code list, a
    # dictionary or a document gives them, in small letters (said in any: names_said).
    mine: frozenset[str] = frozenset()
    others: frozenset[str] = frozenset()
    # The values themselves, as stored: a short one is said only as it is written ("IN" is a
    # country, "in" is not).
    my_codes: frozenset[str] = frozenset()
    codes: frozenset[str] = frozenset()
    # The columns that hold those values, or what they are called: their other words may be
    # some of those names.
    holding: frozenset[tuple[str, str]] = frozenset()
    # What the tables, columns and metrics the person sees are called (row_values.knowing),
    # and the terms and definitions they may read (row_values.terms_kept).
    known: frozenset[str] = frozenset()
    defined: frozenset[str] = frozenset()

    @cached_property
    def of_others(self) -> Names:
        return names_said(self.others, self.codes)

    @cached_property
    def longer(self) -> frozenset[str]:
        """The names that hold another's within them: a text that says one there says no
        other's ("영업이익", an amount, says nothing of the 영업 department; one's own
        "제주공항점", nothing of "제주"). One of a table, a column or a metric is, as long as
        it or longer; one of a term or a definition where the other's name is written onto
        more letters, for as a word of its own it may be just that ("the West region")."""
        others = self.of_others
        defined = {x for x in others.said_in(self.defined) if others.joined(x)}
        return others.said_in({*self.known, *self.mine, *self.my_codes}) | defined

    @cached_property
    def all_mine(self) -> frozenset[str]:
        """All that the values kept go by, in small letters: a thing's whole name is one of
        them however it is written."""
        return self.mine | {c.lower() for c in self.my_codes}

    @cached_property
    def all_others(self) -> frozenset[str]:
        return self.others | {c.lower() for c in self.codes}

    def calling(self, values: Iterable[tuple[bool, str, Iterable[str]]]) -> RowNames:
        """These with more values of the columns the rules are of: (whether the person may
        see it, the value, what it is called)."""
        names = {True: set(self.mine), False: set(self.others)}
        codes = {True: set(self.my_codes), False: set(self.codes)}
        for theirs, value, called in values:
            value = value.strip()
            if a_name(value):
                codes[theirs].add(value)
            # A code called by itself has no name.
            said = {x.strip() for x in called if a_name(x)} - {value}
            names[theirs] |= {x.lower() for x in said}
        # What one they may see goes by is no name of another's.
        mine = names[True] | {c.lower() for c in codes[True]}
        return replace(
            self,
            mine=frozenset(names[True]),
            others=frozenset(names[False] - mine),
            my_codes=frozenset(codes[True]),
            codes=frozenset(c for c in codes[False] if c.lower() not in mine),
        )


@dataclass(frozen=True)
class RowView:
    """The restrictions of a person's rules as the whole knowledge holds them, kept on the
    view they see of it (KnowledgeSnapshot._row_view, firewall.visible): a concept, a column
    or a table a rule is of may be left out of their view, and the rule holds all the same."""

    rows: tuple[RowScope, ...]
    # The whole knowledge's names of tables known by others before: a view holds its own.
    aliases: Mapping[str, str]
    found: Mapping[str, Restriction]
    fenced: frozenset[str]
    # Of each restricted table, seen or not: (its source, database, name).
    places: Mapping[str, tuple[str, str, str]]
    names: RowNames

    def of(self, rows: Sequence[RowScope]) -> bool:
        """Whether `rows` are the rules this was worked out for."""
        named = (
            replace(r, table=self.aliases.get(r.table, r.table)) if r.table else r for r in rows
        )
        return tuple(named) == self.rows


def row_view(whole: KnowledgeSnapshot, rows: tuple[RowScope, ...]) -> RowView | None:
    """What a view of `whole` keeps of its person's rules; None: they have none."""
    if not rows:
        return None
    kept: RowView | None = whole._row_view
    if kept is not None and kept.of(rows):
        return kept  # a view seen again as the same person sees it
    found, fenced = restrictions(whole, rows)
    places = {t.id: (t.source_id, t.database, t.name) for t in whole.tables if t.id in found}
    names = _names(whole, rows, found)
    return RowView(rows, dict(whole.table_aliases), found, frozenset(fenced), places, names)


def a_name(said: str) -> bool:
    """Whether a value or a label can be told in a text: two characters or more, one of them
    a letter ("2" is in any)."""
    return len(said.strip()) > 1 and any(c.isalpha() for c in said)


def _things(whole: KnowledgeSnapshot, places: Iterable[tuple[str, str]]) -> frozenset[str]:
    """The concepts of the things the values of these columns name: those a column is the key
    of (a sale's store_id), or, of none (a store's city), those of its table's own rows."""
    keyed: dict[tuple[str, str], set[str]] = defaultdict(set)
    own: dict[str, set[str]] = defaultdict(set)
    for concept in whole.concepts:
        for b in concept.bindings:
            if b.aligned and len(b.columns) == 1:
                keyed[(b.table, b.columns[0])].add(concept.name)
            if b.identity:
                own[b.table].add(concept.name)
    return frozenset(
        name for place in places for name in (keyed.get(place) or own.get(place[0], ()))
    )


def _names(
    whole: KnowledgeSnapshot, rows: Sequence[RowScope], found: Mapping[str, Restriction]
) -> RowNames:
    kept = kept_values(whole, rows)
    refers = [
        ((j.child_table, j.pairs[0][0]), (j.parent_table, j.pairs[0][1]))
        for j in whole.joins
        if len(j.pairs) == 1 and j.child_table in found
    ]
    ruled = set(kept)
    while new := {(c, p) for c, p in refers if p in kept and c not in kept}:
        for child, parent in new:
            kept[child] = kept.get(child, kept[parent]) & kept[parent]
    naming: set[tuple[str, str]] = set()
    for j in whole.joins:
        if j.parent_table in found and len(j.pairs) == 1:
            [(column, key)] = j.pairs
            naming |= {(j.child_table, column), (j.parent_table, key)}
    lists = {d.id: d.values for d in whole.code_domains}
    of_rows = {d.id for d in whole.code_domains if d.table in found}
    naming |= {(t.id, c.name) for t in whole.tables for c in t.columns if c.code_domain in of_rows}
    # What the values are called is said beside them, or beside the key they refer to.
    named = {parent: kept[child] for child, parent in refers if child in ruled} | kept
    holding = set(named)
    called: list[tuple[bool, str, Iterable[str]]] = []
    for t in whole.tables:
        # A daily copy's rows are named by its key beside the day.
        own = [c for c in t.key_columns if c not in t.temporal_partition_keys]
        if t.id in found and len(own) == 1:
            naming.add((t.id, own[0]))
        # A name in a column of its own (a store's, beside its key) is of a row the knowledge
        # does not say: each may be another's.
        apart = {name for key, name in t.names.items() if (t.id, key) in named}
        holding |= {(t.id, name) for name in apart}
        called += [(False, "", c.values) for c in t.columns if c.name in apart]
        for c in t.columns:
            if (values := named.get((t.id, c.name))) is None:
                continue
            listed = lists.get(c.code_domain or "", {})
            for value in {*values, *c.values, *c.value_labels, *listed}:
                label = c.value_labels.get(value)
                names = [label.meaning, label.display] if label else []
                called.append((value in values, value, [listed.get(value, ""), *names]))
    return RowNames(
        kept,
        frozenset(naming - set(kept)),
        frozenset(_now_named(whole, r.concept) for r in rows if r.concept),
        of_rows=_things(whole, ruled),
        holding=frozenset(holding | naming),
    ).calling(called)


def rule_reads(
    snapshot: KnowledgeSnapshot, rows: Sequence[RowScope]
) -> dict[str, tuple[str, str, str]]:
    """table -> (source, database, name) of each table out of a person's view that says
    whose the rows of one in it are: read for the rule alone (restricted_sql), never by SQL
    written for them (the firewall holds that to their view)."""
    view: RowView | None = snapshot._row_view
    if view is None or not view.of(rows):
        return {}
    seen = {t.id for t in snapshot.tables}
    reads: dict[str, tuple[str, str, str]] = {}
    todo = [t for t in view.found if t in seen]
    while todo:
        for _, parent, _, _ in view.found[todo.pop()].via:
            if parent not in seen and parent not in reads:
                reads[parent] = view.places[parent]
                todo.append(parent)
    return reads


def restrictions(
    snapshot: KnowledgeSnapshot, rows: Sequence[RowScope]
) -> tuple[dict[str, Restriction], set[str]]:
    """(table -> the rows of it the person may read, the tables out of their view): each
    table a rule is of by its rules; each whose rows refer to one by a chain of N:1 joins
    by every such join; fenced, one of those a join of other than one column or a loop
    reaches, and every table whose rows refer to a fenced one. A join of a table with itself
    is none of these.

    Every table is fenced where a rule is of nothing the knowledge holds (unheld). On the
    view a person sees, what the whole knowledge said of their rules (RowView); of any
    other rules a view says nothing, and every table is fenced."""
    if not rows:
        return {}, set()
    every = {t.id for t in snapshot.tables}
    view: RowView | None = snapshot._row_view
    if view is not None and view.of(rows):
        return dict(view.found), set(view.fenced)
    if view is not None or snapshot._scoped or unheld(snapshot, rows):
        return {}, every
    ruled = ruled_tables(snapshot, rows)
    found = {t: Restriction(own=tuple(rules)) for t, rules in ruled.items()}
    refers = [j for j in snapshot.joins if j.child_table != j.parent_table]
    children: dict[str, set[str]] = defaultdict(set)
    for j in refers:
        children[j.parent_table].add(j.child_table)
    reached: set[str] = set()
    todo = list(ruled)
    while todo:
        for child in children.get(todo.pop(), ()):
            if child not in ruled and child not in reached:
                reached.add(child)
                todo.append(child)
    held = set(ruled) | reached
    parents = {
        t: [j for j in refers if j.child_table == t and j.parent_table in held] for t in reached
    }
    fenced: set[str] = set()
    undecided = set(reached)
    while undecided:
        ready = [
            t for t in sorted(undecided) if all(j.parent_table not in undecided for j in parents[t])
        ]
        if not ready:
            # A loop: none of it is said whose by a table outside it.
            fenced |= undecided
            break
        for t in ready:
            undecided.discard(t)
            if any(len(j.pairs) != 1 or j.parent_table in fenced for j in parents[t]):
                fenced.add(t)
                continue
            found[t] = Restriction(
                via=tuple(
                    (j.pairs[0][0], j.parent_table, j.pairs[0][1], tuple(j.parent_conditions))
                    for j in sorted(parents[t], key=lambda j: j.id)
                )
            )
    return found, fenced


def fenced_tables(snapshot: KnowledgeSnapshot, rows: Sequence[RowScope]) -> set[str]:
    """The tables out of the person's view for their row rules (restrictions)."""
    return restrictions(snapshot, rows)[1]


def kept_values(
    snapshot: KnowledgeSnapshot, rows: Sequence[RowScope]
) -> dict[tuple[str, str], frozenset[str]]:
    """(table, column) -> the values the person may see of it (every rule over it held)."""
    kept: dict[tuple[str, str], frozenset[str]] = {}
    for table, rules in ruled_tables(snapshot, rows).items():
        for column, values in rules:
            place = (table, column)
            kept[place] = kept[place] & values if place in kept else values
    return kept


def _as_text(column: exp.Expression) -> exp.Expression:
    return exp.cast(column, "VARCHAR")


def _keys(rows: exp.Select, column: str, conditions: Iterable[tuple[str, str]]) -> exp.Select:
    """The keys of these rows of a parent, a join's conditions on it held."""
    keys = exp.select(exp.column(column, table="p", quoted=True)).from_(rows.subquery("p"))
    for c, value in conditions:
        named = _as_text(exp.column(c, table="p", quoted=True))
        keys = keys.where(exp.EQ(this=named, expression=exp.Literal.string(value)))
    return keys


def restricted_sql(
    sql: str,
    locations: Mapping[str, tuple[str, str]],
    restricted: Mapping[str, Restriction],
) -> str:
    """`sql` with every reading of a restricted table (`locations`: table id -> (database,
    name)) read as the rows it may be read as (restrictions): the table in place of a
    subquery of them, under the name the SQL reads it by. CTEs and subqueries of the SQL
    are read through as they are: what they read of such a table is the kept rows. A rule's
    values compare as text, whatever the column's type; a join's keys as they are."""
    from core.query.firewall import _parse

    tree = _parse(sql)
    by_name = {
        (db.lower(), name.lower()): table
        for table, (db, name) in locations.items()
        if table in restricted
    }
    if not by_name:
        return sql
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}

    def every_row(table: str) -> exp.Select:
        db, name = locations[table]
        return exp.select("*").from_(exp.table_(name, db=db, quoted=True))

    def kept_rows(table: str) -> exp.Select:
        rule = restricted[table]
        inner = every_row(table)
        for column, values in rule.own:
            inner = inner.where(
                exp.In(
                    this=_as_text(exp.column(column, quoted=True)),
                    expressions=[exp.Literal.string(v) for v in sorted(values)],
                )
            )
        met = []
        for column, parent, parent_column, conditions in rule.via:
            if parent not in locations:
                raise ValueError(f"{parent} is read through another source")
            key = exp.column(column, quoted=True)
            theirs = key.isin(query=_keys(kept_rows(parent), parent_column, conditions))
            # Held of every row of the parent, or the one join to say whose a row is.
            if not conditions or len(rule.via) == 1:
                inner = inner.where(theirs)
                continue
            # Of a row that meets no such parent, whoever's, this join says nothing.
            named = exp.column(parent_column, table="p", quoted=True).is_(exp.null()).not_()
            whoever_s = _keys(every_row(parent), parent_column, conditions).where(named)
            meets = key.isin(query=whoever_s)
            inner = inner.where(exp.or_(theirs, key.is_(exp.null()), meets.not_()))
            met.append(meets)
        if met and len(met) == len(rule.via):
            inner = inner.where(exp.or_(*met))
        return inner

    # Every table the SQL names, one joined inside another's join too; what a rule's own
    # subquery reads is put in after they are found, and is not one of them.
    for node in list(tree.find_all(exp.Table)):
        if not node.db and node.name.lower() in ctes:
            continue
        table = by_name.get((node.db.lower(), node.name.lower()))
        if table is not None:
            read_instead(kept_rows(table), node)
    return render(tree)


def rows_stored(rows: Sequence[RowScope]) -> list[dict[str, object]]:
    """The rules as a member's item and a question's pinned scope keep them."""
    return [
        {
            **({"concept": r.concept} if r.concept else {"table": r.table, "column": r.column}),
            "values": sorted(r.values),
        }
        for r in rows
    ]


def rows_read(stored: object) -> tuple[RowScope, ...]:
    """The rules as stored (rows_stored); none stored, none."""
    if not stored:
        return ()
    found = []
    for item in stored:  # type: ignore[attr-defined]
        found.append(
            RowScope(
                values=frozenset(str(v) for v in item["values"]),
                concept=str(item.get("concept", "")),
                table=str(item.get("table", "")),
                column=str(item.get("column", "")),
            )
        )
    return tuple(found)
