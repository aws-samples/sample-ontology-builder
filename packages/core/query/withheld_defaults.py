"""A project's default filter (default_filter.py) that the person asking may not read, held all
the same.

A default filter is how a project counts: a person set it for everyone who asks. What it says can
be a document's, one that person may not read, or of a column kept from them. Its words and its
values are then none of theirs (firewall.visible); which rows the project counts is not theirs to
widen. Left out with the rest, their question was counted over every row, and nothing said so.

Their view keeps it here (KnowledgeSnapshot._withheld_defaults), for the code alone: the table, the
column and the values, under a name that says nothing (`name_of`). No prompt, no note and no answer
is made of it. A spec counted with one says that name (QuerySpec.defaulted), so the question after
it is still counted so, and nothing else of it.

- The QuerySpec: decided as any default is (default_filter._decided), and compiled twice
  (plan.compile_plan): with its condition, which is what runs, and without, which is what is shown
  (PlanCompiled.checked_sql, as a row rule the person may not see). A spec it cannot be placed on is
  refused in words that say nothing of it.
- SQL another path wrote (Ontop, the model's): the condition is added as it runs, to every read of
  the table (`held_sql`). SQL that would still count rows whoever's they are does not run (every
  sale kept beside the store it names, where the default says whose the stores are), nor does any
  where the column itself is kept from the person. The writer is told neither the column nor its
  values: which tables, and how to read them so that it can be added (`to_writer`).
- What is counted beside an answer (rows a sum leaves out, those cut) is counted on the SQL that
  ran, never on the one shown (Answer._ran, PathAnswer._ran).

Whether it holds is decided on what the person sees alone: the words of a default kept from them,
the name and the values of a column that is, decide nothing (`_to_decide`), or an answer would tell
which words those are.

The answer says that the project's own condition was applied, and that what it says is not theirs to
read (scope.default_withheld). Where the question asks for other rows (another value of the column,
all of them, a breakdown by it), the default does not hold for anyone, and nothing is said: what is
counted is what was asked. Where only the answer it edits did, or its rows
are of that table no more, that is said (scope.default_withheld_unapplied).
"""

import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import TYPE_CHECKING

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import Scope, traverse_scope

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TermKnowledge, TermRef
from core.query.notes import Note, note
from core.query.spec import QuerySpec

if TYPE_CHECKING:
    from core.query.plan import PlanCompiled

# What a spec counted with one says of it (QuerySpec.defaulted): this, and a digest.
_PREFIX = "withheld-default:"
# A spec one of them does not reach where it should (default_filter.uncovered): never compiled.
_UNREACHED = _PREFIX + "unreached"

APPLIED = "scope.default_withheld"
UNAPPLIED = "scope.default_withheld_unapplied"
UNREACHED = "scope.default_withheld_unreached"


@dataclass(frozen=True)
class Withheld:
    """One such default: the term by a name that says nothing (its other words, those the person
    sees it by), its refers on their tables; `unseen`: those of them that are not in their view;
    `columns`: those of its columns that are kept from them; `beside`: the name of the term as
    they see it, where they see something of it; `uncovered`: the columns of its kind on tables
    they read that it does not reach (default_filter.uncovered), theirs to read or not."""

    term: TermKnowledge
    unseen: frozenset[tuple[str, str]]
    columns: tuple[tuple[str, ColumnKnowledge], ...] = ()
    beside: str = ""
    uncovered: tuple[TermRef, ...] = ()


def is_name(term: str) -> bool:
    return term.startswith(_PREFIX)


def name_of(project: str, term: TermKnowledge) -> str:
    """A name for the default that is the same in every version that holds it as it is, and says
    nothing of it: a digest of all of it, the documents it is of among them, which only one who
    knows it whole could make again."""
    from core.knowledge.document_definitions import documents_in

    whole = [project, term.term, term.source, *documents_in(term)]
    whole += sorted(json.dumps([r.table, r.column, sorted(r.values)]) for r in term.refers)
    return _PREFIX + sha256(json.dumps(whole).encode()).hexdigest()[:16]


def _plain(
    project: str, term: TermKnowledge, refers: list[TermRef], seen: TermKnowledge | None = None
) -> TermKnowledge:
    """The term as the code reads it here: its name, and where it holds. None of its words but
    those of it the person sees (`seen`), which say it to them as they do to anyone."""
    return TermKnowledge(
        term=name_of(project, term),
        meaning="",
        synonyms=[seen.term, *seen.synonyms] if seen is not None else [],
        refers=[r.model_copy() for r in refers],
        default_filter=True,
        source="",
        added_by="",
        added_at=term.added_at,
    )


def withheld(whole: KnowledgeSnapshot, view: KnowledgeSnapshot) -> tuple[Withheld, ...]:
    """The default filters of `whole` that are not wholly in `view`, a person's view of it, on the
    tables they read: a refer of one, or that it does not reach another of those tables (they are
    asked nothing of it then, and told nothing). A table kept from them they ask nothing of."""
    from core.query.default_filter import default_filters, uncovered

    if not (defaults := default_filters(whole)):
        return ()
    seen = {(t.term, _where(r)) for t, r in default_filters(view)}
    told = {t.term: t for t in view.terms}
    tables = {t.id: {c.name for c in t.columns} for t in view.tables}
    columns = {t.id: {c.name: c for c in t.columns} for t in whole.tables}
    by_term: dict[str, tuple[TermKnowledge, list[TermRef]]] = {}
    for term, ref in defaults:
        if ref.table in tables:
            by_term.setdefault(term.term, (term, []))[1].append(ref)
    found = []
    for term, refers in by_term.values():
        unseen = [r for r in refers if (term.term, _where(r)) not in seen]
        missed = tuple(r for r in uncovered(whole, term) if r.table in tables)
        theirs = uncovered(view, told[term.term]) if term.term in told else []
        if not unseen and {*map(_where, missed)} <= {*map(_where, theirs)}:
            continue
        kept_from = tuple(
            (r.table or "", columns[r.table or ""][r.column or ""])
            for r in refers
            if r.column not in tables[r.table or ""]
        )
        found.append(
            Withheld(
                term=_plain(whole.project_id, term, refers, told.get(term.term)),
                unseen=frozenset((r.table or "", r.column or "") for r in unseen),
                columns=kept_from,
                beside=term.term if term.term in told else "",
                uncovered=missed,
            )
        )
    return tuple(found)


def _where(ref: TermRef) -> tuple[str | None, str | None, tuple[str, ...]]:
    return ref.table, ref.column, tuple(sorted(ref.values))


def _to_decide(held: Iterable[Withheld]) -> list[Withheld]:
    """`held` as it is decided whether a question is counted with them: a column kept from the
    person by a name no word of a question can say, and with nothing told of it."""
    nameless = []
    for w in held:
        named = {(t, c.name): "?" * (i + 1) for i, (t, c) in enumerate(w.columns)}
        refers = [
            r.model_copy(update={"column": named.get((r.table or "", r.column or ""), r.column)})
            for r in w.term.refers
        ]
        nameless.append(
            replace(
                w,
                term=w.term.model_copy(update={"refers": refers}),
                unseen=frozenset((t, named.get((t, c), c)) for t, c in w.unseen),
                columns=tuple(
                    (t, ColumnKnowledge(name=named[(t, c.name)], type=c.type)) for t, c in w.columns
                ),
            )
        )
    return nameless


def _known(snapshot: KnowledgeSnapshot, held: Iterable[Withheld]) -> KnowledgeSnapshot:
    """The view as the code reads it for these defaults: with them among its terms, each in place
    of what the person sees of it, and the columns of theirs that are kept from the person. Never
    given to a prompt, a note or an answer."""
    held = list(held)
    beside = {w.beside for w in held if w.beside}
    more: dict[str, list[ColumnKnowledge]] = {}
    for w in held:
        for table, column in w.columns:
            more.setdefault(table, []).append(column)
    tables = [
        t
        if t.id not in more
        else t.model_copy(
            update={
                "columns": [
                    *t.columns,
                    *{
                        c.name: c for c in more[t.id] if c.name not in {k.name for k in t.columns}
                    }.values(),
                ]
            }
        )
        for t in snapshot.tables
    ]
    terms = [t for t in snapshot.terms if t.term not in beside]
    return snapshot.model_copy(
        update={"tables": tables, "terms": [*terms, *(w.term for w in held)]}
    )


def names(spec: QuerySpec) -> list[str]:
    """Those `spec` was counted with, by the names that say nothing of them."""
    return [t for t in spec.defaulted if is_name(t)]


def without(spec: QuerySpec) -> QuerySpec:
    """`spec` as anyone but this module reads it: none of these names in it."""
    kept = [t for t in spec.defaulted if not is_name(t)]
    return spec if kept == spec.defaulted else spec.model_copy(update={"defaulted": kept})


def as_decided(
    snapshot: KnowledgeSnapshot,
    asked: QuerySpec,
    spec: QuerySpec,
    question: str,
    edits: QuerySpec | None = None,
) -> tuple[QuerySpec, list[Note]]:
    """`spec` with the name of each withheld default the question is counted with, and what is said
    of those it is not. Decided on it as `asked`, before any default was placed, by the rule of any
    other (default_filter._decided), on what the person sees (_to_decide). `edits`: the spec of the
    answer it edits, counted without one it lifted, as this one is then: said, where nothing else of
    the question lifts it, as is one whose table it reads no more (default_filter.left_behind)."""
    from core.query.default_filter import (
        _decided,
        _held_to,
        _placed,
        _reads,
        _role_held,
        counted_without,
        kept_defaults,
        left_behind,
    )

    spec = without(spec)
    if not snapshot._withheld_defaults or not spec.answerable:
        return spec, []
    held = _to_decide(snapshot._withheld_defaults)
    known, ours = _known(snapshot, held), {w.term.term: w for w in held}
    asked = without(asked)

    def counted(widened: Collection[str]) -> list[str]:
        """Those that hold and add a condition the person is not told of: what they see of a
        default is held and said as any other is."""
        return [
            term.term
            for term, ref, kept in _decided(known, asked, question, widened)
            if kept
            and term.term in ours
            and (ref.table, ref.column) in ours[term.term].unseen
            and _placed(known, asked, term, ref, asked) != asked
        ]

    widened: Collection[str] = ()
    if edits is not None:
        told = {*names(edits)}
        # One it was counted with that is no longer held as it was: nothing says which was lifted.
        widened = counted_without(known, edits) & ours.keys() if told <= ours.keys() else ()
    holds = list(dict.fromkeys(counted(widened)))
    left = bool(widened and set(counted(())) - set(holds))
    if edits is not None and not left and names(edits):
        try:
            of, before = _placed_in(snapshot, edits, _to_decide(_answering(snapshot)))
            behind = {t.term for t, _ in left_behind(of, before, asked, question)}
            left = any(is_name(t) for t in behind)
        except Unreached:
            left = False  # not held as it was: nothing to say of it
    # A table read that one the question keeps does not reach: who reads it all is asked whose
    # its rows are before any is counted (default_filter.uncovered_reads), these cannot be.
    read = _reads(known, asked)
    kept = {term.term for term, _ in kept_defaults(known, question, asked, widened)}
    if any(
        ref.table in read
        and not _held_to(known, asked, ours[t].term, ref)
        and not _role_held(known, asked, ref)
        for t in kept & ours.keys()
        for ref in ours[t].uncovered
    ):
        holds.append(_UNREACHED)
    if holds:
        spec = spec.model_copy(update={"defaulted": [*spec.defaulted, *holds]})
    return spec, [note(UNAPPLIED)] if left else []


def beside(count: QuerySpec, spec: QuerySpec) -> QuerySpec:
    """`count`, a question of the code's own beside the answer of `spec`, counted with those that
    is counted with."""
    if not (held := names(spec)):
        return count
    return count.model_copy(update={"defaulted": [*without(count).defaulted, *held]})


def as_seen(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """The spec of an earlier answer as this view reads it: a default it was counted with that its
    person may read by now is called by its own name, as it is for whoever reads it."""
    from core.query.default_filter import default_filters

    if not names(spec):
        return spec
    theirs = {name_of(snapshot.project_id, t): t.term for t, _ in default_filters(snapshot)}
    called = dict.fromkeys(theirs.get(t, t) for t in spec.defaulted)
    return spec.model_copy(update={"defaulted": list(called)})


def carried(spec: QuerySpec, before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> QuerySpec:
    """The spec of an answer counted on `before`, as it is counted on `after`, both the whole
    knowledge: a default it was counted with as that default is there, and none that is a default
    there no more (the effect of a change of knowledge: knowledge/impact)."""
    from core.query.default_filter import default_filters

    if not names(spec):
        return spec
    was = {name_of(before.project_id, t): t.term for t, _ in default_filters(before)}
    now = {t.term: name_of(after.project_id, t) for t, _ in default_filters(after)}
    called = [now.get(was[t], "") if t in was else t for t in spec.defaulted]
    return spec.model_copy(update={"defaulted": [t for t in called if t]})


class Unreached(Exception):
    """A default of the project's that the person may not read cannot be held where it should be.
    `however`: by no SQL that reads the table, whoever writes it."""

    def __init__(self, *, however: bool = False) -> None:
        super().__init__(UNREACHED)
        self.however = however


def with_conditions(
    snapshot: KnowledgeSnapshot, spec: QuerySpec
) -> tuple[KnowledgeSnapshot, QuerySpec] | None:
    """The knowledge and the spec to compile so that the withheld defaults `spec` names hold: None
    where it names none. A name nothing here answers to is one that cannot be held (Unreached).
    A table its person chose a relationship to is read by that one, as for any default."""
    from core.query.chosen_relationship import as_chosen

    if not names(spec):
        return None
    known, placed = _placed_in(snapshot, spec, _answering(snapshot))
    return known, as_chosen(known, placed)


def _placed_in(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, answering: Iterable[Withheld]
) -> tuple[KnowledgeSnapshot, QuerySpec]:
    """The knowledge with those of `answering` that `spec` names, and `spec` with their
    conditions, placed as any default's is (default_filter._placed)."""
    from core.query.default_filter import _placed, default_filters, placed_refs, without_default

    told = names(spec)
    held = {w.term.term: w for w in answering if w.term.term in told}
    if set(told) - set(held):
        raise Unreached
    known = _known(snapshot, held.values())
    asked = without(spec)
    for term in {t.term: t for t, _ in default_filters(snapshot)}.values():
        if term.term in spec.defaulted:
            asked = without_default(asked, term)
    placed = spec
    for term, ref in default_filters(known):
        if term.term in held:
            placed = _placed(known, placed, term, ref, asked)
    if held.keys() - {term.term for term, _ in placed_refs(known, placed)}:
        raise Unreached
    return known, placed


def _answering(snapshot: KnowledgeSnapshot) -> tuple[Withheld, ...]:
    """The defaults a name can be of: those withheld in this view and, for one who reads them, the
    knowledge's own (a case kept of another's question, asked again over all of the data)."""
    from core.query.default_filter import default_filters

    whole: dict[str, tuple[TermKnowledge, list[TermRef]]] = {}
    for term, ref in default_filters(snapshot):
        whole.setdefault(term.term, (term, []))[1].append(ref)
    return (
        *snapshot._withheld_defaults,
        *(
            Withheld(term=_plain(snapshot.project_id, term, refers), unseen=frozenset())
            for term, refers in whole.values()
        ),
    )


# What an answer is laid out by: the same whichever rows are counted.
_LAID_OUT = (
    "labels",
    "carried",
    "compared",
    "lookback_only",
    "newest_kept",
    "base_table",
    "column_schema",
    "code_columns",
    "name_columns",
    "kind_columns",
    "double_digits",
)


def as_run(shown: PlanCompiled, held: PlanCompiled) -> PlanCompiled:
    """`shown`, the spec compiled as its person asked it, run as `held`, the same with the
    conditions of its withheld defaults: everything said of it is `shown`'s. Joined alike, for a
    default chooses no path: it refuses one its rows never meet (resolve_tables.join_path)."""
    alike = all(getattr(shown, name) == getattr(held, name) for name in _LAID_OUT)
    alike = alike and len(shown.taken) == len(held.taken) and len(shown.points) == len(held.points)
    if not alike:
        raise Unreached
    points = tuple(
        replace(p, sql=h.sql, checked_sql=p.checked_sql or p.sql)
        for p, h in zip(shown.points, held.points, strict=True)
    )
    return replace(
        shown,
        sql=held.sql,
        checked_sql=shown.checked_sql or shown.sql,
        reads=held.reads,
        points=points,
    )


def notes(spec: QuerySpec, code: str = APPLIED) -> list[Note]:
    """What an answer of `spec` says of the withheld defaults it was counted with."""
    return [note(code)] if names(spec) else []


# --- SQL another path wrote


def _kept(
    known: KnowledgeSnapshot,
    ours: Mapping[str, Withheld],
    question: str,
    tables: Collection[str],
    sql: str,
    used_terms: list[str],
) -> list[tuple[str, TermRef]]:
    """Where `sql` leaves out one of `ours` that its question keeps, by what they do not see of
    it (what they do is held as any other is). What lifts one is as for any default SQL reads
    (default_filter._judged), but of its own column alone: a column of its name in another table,
    held to a value, lifts nothing. It is left out where a read of its table is not held to its
    values there (_held_where_read): a table read twice and held once counts the rows of the
    other read whoever's they are."""
    from core.query.default_filter import _named_other, _sql_held, default_filters

    left: list[tuple[str, TermRef]] = []
    lifted: set[str] = set()
    for term, ref in default_filters(known):
        unseen = ours[term.term].unseen if term.term in ours else frozenset()
        if not unseen or ref.table not in tables:
            continue
        if _named_other(known, term, ref, question, used_terms):
            lifted.add(term.term)
            continue
        names = _names(known, ref.table or "")
        tree = _own_column_alone(known, sql, ref, names)
        _, named, other = _sql_held(tree.sql(dialect="trino"), ref.column or "", names)
        if other or any(found != sorted(ref.values) for found in named):
            lifted.add(term.term)
        elif (ref.table, ref.column) in unseen and not all(
            _held_where_read(read, ref) for read in _reads_of(tree, names)
        ):
            left.append((term.term, ref))
    # Lifted on one of its columns, a term is lifted on all (default_filter._per_term).
    return [(name, ref) for name, ref in left if name not in lifted]


def _reads_of(tree: exp.Expr, names: Collection[str]) -> list[exp.Table]:
    """Each read of the table of those names."""
    return [t for t in tree.find_all(exp.Table) if f"{t.db}.{t.name}".lower() in names]


def _held_where_read(read: exp.Table, ref: TermRef) -> bool:
    """Whether the WHERE a table is read under holds that read of it to the default's values, in
    SQL whose every column says what it is read of (_own_column_alone)."""
    from core.query.default_filter import _conjuncts, _value_list

    select = read.parent_select
    where = select.args.get("where") if select is not None else None
    for part in _conjuncts(where.this if where is not None else None):
        if _value_list(part) != sorted(ref.values):
            continue  # not held to values, or to others
        sides = [part.this] if isinstance(part, exp.In) else [part.this, part.expression]
        if any(
            isinstance(side, exp.Column)
            and (side.table, side.name) == (read.alias_or_name, ref.column)
            for side in sides
        ):
            return True
    return False


def _names(known: KnowledgeSnapshot, table: str) -> set[str]:
    """The names SQL reads the table by, in small letters."""
    from core.knowledge.identifiers import physical_ids

    return {name for name, logical in physical_ids(known).items() if logical == table}


def _own_column_alone(
    known: KnowledgeSnapshot, sql: str, ref: TermRef, names: Collection[str]
) -> exp.Expr:
    """`sql` with the table's own column called by its name wherever it is read, through what is
    read of the table too, and any other of that name called something else. Unreached where a
    name in it is not told whose it is."""
    from core.query.firewall import Refused
    from core.query.row_policy import _bound_tree

    try:
        tree = _bound_tree(known, sql)
        scopes = list(traverse_scope(tree))
    except (Refused, sqlglot.errors.SqlglotError) as error:
        raise Unreached from error
    name = (ref.column or "").lower()
    # Each is told by the names as they were written: none is called anew until all are.
    called: list[tuple[exp.Column, str]] = []
    for scope in scopes:
        for column in scope.columns:
            if column.table not in scope.sources:
                continue  # of a query around this one: read there, among its own columns
            if _of_it(column, scope, names, name):
                called.append((column, ref.column or ""))
            elif column.name.lower() == name:
                called.append((column, f"{name}__of_another"))
    for column, by in called:
        column.set("this", exp.to_identifier(by, quoted=True))
    return tree


def _of_it(
    column: exp.Column,
    scope: Scope,
    names: Collection[str],
    name: str,
    looked: set[tuple[int, str]] | None = None,
) -> bool:
    """Whether the column is the table's own, read of it or through what is read of it. `looked`:
    the columns of what is read looked through already, for one that reads itself again. Unreached
    where what is read does not say what it is made of (a LATERAL query)."""
    source = scope.sources.get(column.table)
    if isinstance(source, exp.Table):
        return f"{source.db}.{source.name}".lower() in names and column.name.lower() == name
    looked = set() if looked is None else looked
    if not isinstance(source, Scope) or (id(source), column.name) in looked:
        return False
    looked.add((id(source), column.name))
    branches = _branches(source)
    # The branches of a union are read by the names of its first, each by the place it is at.
    called = [shown.alias_or_name for shown in _shown(branches[0])]
    if column.name not in called:
        raise Unreached
    at = called.index(column.name)
    for branch in branches:
        made = _shown(branch)[at].unalias()
        if isinstance(made, exp.Column) and _of_it(made, branch, names, name, looked):
            return True
    return False


def _shown(scope: Scope) -> list[exp.Expr]:
    """The columns of what is read, in order: of a SELECT, or of rows written in the query."""
    return list(getattr(scope.expression, "selects", ()))


def _branches(scope: Scope) -> list[Scope]:
    """The SELECTs a source is made of: itself, or each branch of a union, in order."""
    if not scope.set_operation_scopes:
        return [scope]
    return [b for branch in scope.set_operation_scopes for b in _branches(branch)]


def _left_in(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: Collection[str],
    sql: str,
    used: list[str],
) -> tuple[KnowledgeSnapshot, list[tuple[str, TermRef]]]:
    """Where `sql`, reading `tables`, leaves out a withheld default its question keeps (_kept),
    with the knowledge those are read in. Unreached where a table one of them should reach is read
    and it does not (default_filter.uncovered_tables): whose its rows are is not known."""
    from core.query.default_filter import kept_defaults

    held = _to_decide(snapshot._withheld_defaults)
    known, ours = _known(snapshot, held), {w.term.term: w for w in held}
    asked = QuerySpec(answerable=True, used_terms=used)
    kept = {term.term for term, _ in kept_defaults(known, question, asked)}
    if any(ref.table in tables for t in kept & ours.keys() for ref in ours[t].uncovered):
        raise Unreached(however=True)
    left = _kept(known, ours, question, tables, sql, used)
    if any(not (ref.column or "").strip("?") for _, ref in left):
        # A column kept from them is read by the compiler's SQL alone (scoped_sql._with_rules).
        raise Unreached(however=True)
    return known, left


def unheld_in(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: Collection[str],
    sql: str,
    used_terms: Iterable[str] = (),
) -> bool:
    """Whether SQL that ran counts rows a withheld default of its question leaves out, or may."""
    if not snapshot._withheld_defaults:
        return False
    try:
        return bool(_left_in(snapshot, question, tables, sql, list(used_terms))[1])
    except Unreached:
        return True


def held_sql(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: Collection[str],
    sql: str,
    used_terms: Iterable[str] = (),
) -> str:
    """`sql` as it runs: with the condition of each withheld default its question keeps, on every
    read of the default's table. As it is where none is left out; Unreached where one cannot be
    added so that every row counted is held to it."""
    from core.query.row_policy import protect_row_policies

    if not snapshot._withheld_defaults:
        return sql
    used = list(used_terms)
    known, left = _left_in(snapshot, question, tables, sql, used)
    if not left:
        return sql
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.SqlglotError as error:
        raise Unreached from error
    own = {w.term.term: {r.table or "" for r in w.term.refers} for w in snapshot._withheld_defaults}
    for name, ref in left:
        _hold(tree, known, ref, own[name])
    # A read that is now of a query of its own holds the rules of its rows there.
    runs = protect_row_policies(snapshot, tree.sql(dialect="trino"))
    if _left_in(snapshot, question, tables, runs, used)[1]:
        raise Unreached
    return runs


def to_writer(snapshot: KnowledgeSnapshot, tables: Iterable[str]) -> str:
    """What the writer of SQL a default could not be added to is told: which tables of `tables`
    it is of, by the names its SQL reads, and how to read them. Neither the column nor a value."""
    from core.knowledge.identifiers import physical_ids

    of = {table for w in snapshot._withheld_defaults for table, _ in w.unseen}
    named = {logical: name for name, logical in physical_ids(snapshot).items()}
    read = ", ".join(sorted(named.get(t, t) for t in {*tables} & of))
    return (
        f"[{UNREACHED}] {read}의 행에는 실행할 때 시스템이 프로젝트의 기본 조건을 더합니다. "
        "이 SQL에는 그 조건을 더할 수 없습니다. 이 테이블의 행을 가리키는 테이블과는 INNER "
        "JOIN으로 잇고, 외부 조인의 비어도 되는 쪽에서 읽지 마세요. 조건의 내용은 알 수 없으니 "
        "추측해서 쓰지 마세요."
    )


def _hold(tree: exp.Expr, known: KnowledgeSnapshot, ref: TermRef, own: set[str]) -> None:
    """Every read of the refer's table held to the default's values: by the WHERE it is read
    under, or, on the side of an outer join that may be empty, before it is joined. `own`: the
    tables the default says whose rows are by a column of their own."""
    from core.knowledge.sql import condition

    if not (reads := _reads_of(tree, _names(known, ref.table or ""))):
        raise Unreached
    table = known.table(ref.table or "")

    def held(alias: str) -> exp.Expr:
        column = exp.column(ref.column or "", table=alias, quoted=True)
        return condition(table, ref.column or "", "in", list(ref.values), column)

    for read in reads:
        select = read.parent_select
        plain = not {k for k, v in read.args.items() if v} - {"this", "db", "catalog", "alias"}
        if not isinstance(select, exp.Select) or not plain or _others_kept(known, tree, read, own):
            raise Unreached
        if _every_row_read(select, read):
            select.where(held(read.alias_or_name), copy=False)
            continue
        inner = read.copy()
        inner.set("alias", exp.TableAlias(this=exp.to_identifier("__held")))
        shown = [exp.column(c.name, table="__held", quoted=True) for c in table.columns]
        alias = exp.TableAlias(this=exp.to_identifier(read.alias_or_name, quoted=True))
        rows = exp.select(*shown).from_(inner).where(held("__held"))
        read.replace(exp.Subquery(this=rows, alias=alias))


def _sources(select: exp.Select) -> list[exp.Expr]:
    """What a SELECT reads: its FROM, then each join, in order."""
    start = select.args.get("from_")
    return [*([start.this] if start is not None else []), *(j.this for j in _joins(select))]


def _joins(select: exp.Select) -> list[exp.Join]:
    return select.args.get("joins") or []


def _may_be_empty(select: exp.Select, at: int) -> bool:
    """Whether the source at `at` (_sources) is on the side of an outer join that may be empty."""
    sides = [str(j.args.get("side") or "").upper() for j in _joins(select)]
    own = sides[at - 1] if at else ""
    return own in ("LEFT", "FULL") or any(side in ("RIGHT", "FULL") for side in sides[at:])


def _every_row_read(select: exp.Select, read: exp.Table) -> bool:
    """Whether a condition on `read` in the WHERE of `select` holds its rows and takes no other
    away: read by the FROM or an inner join, never on the side of an outer join that may be empty
    (what has none of its rows would go with those left out), nor in brackets with others."""
    at = next((i for i, source in enumerate(_sources(select)) if source is read), None)
    kinds = [str(j.args.get("kind") or "").upper() for j in _joins(select)]
    return (
        at is not None
        and not _may_be_empty(select, at)
        and not any(kind in ("SEMI", "ANTI") for kind in kinds)
    )


def _others_kept(known: KnowledgeSnapshot, tree: exp.Expr, read: exp.Table, own: set[str]) -> bool:
    """Whether rows that name a row of the table `read` reads are counted whoever's that is: kept
    by an outer join `read`, or a query it is read in, is on the side of that may be empty. (Every
    sale beside the store it names, where the default says whose the stores are; never every
    product beside its sales, where it says whose the sales are.)"""
    from core.knowledge.identifiers import physical_ids
    from core.query.default_filter import _named_rows

    physical = physical_ids(known)
    ctes = {cte.alias_or_name.lower(): cte for cte in tree.find_all(exp.CTE)}
    of = physical.get(f"{read.db}.{read.name}".lower(), "")

    def tables(source: exp.Expr) -> set[str]:
        found, looked, sources = set[str](), set[str](), [source]
        while sources:
            for t in sources.pop().find_all(exp.Table):
                name = t.name.lower()
                if t.db:
                    found.add(f"{t.db.lower()}.{name}")
                elif name in ctes and name not in looked:
                    looked.add(name)
                    sources.append(ctes[name].this)
        return {physical[name] for name in found & physical.keys()}

    left: list[exp.Expr] = [read]
    seen: set[int] = set()
    while left:
        node = left.pop()
        select = node.parent_select
        if id(node) in seen or not isinstance(select, exp.Select):
            continue
        seen.add(id(node))
        sources = _sources(select)
        at = next((i for i, s in enumerate(sources) if any(n is node for n in s.walk())), None)
        if at is None:
            continue  # read apart, in a condition or a column: none of its rows are joined
        if _may_be_empty(select, at):
            beside = {t for i, s in enumerate(sources) if i != at for t in tables(s)}
            if any(of in _named_rows(known, t, "") for t in beside - own):
                return True
        query: exp.Expr = select
        while isinstance(query.parent, exp.SetOperation):
            query = query.parent
        if isinstance(query.parent, exp.CTE):
            name = query.parent.alias_or_name.lower()
            left += [t for t in tree.find_all(exp.Table) if not t.db and t.name.lower() == name]
        elif isinstance(query.parent, exp.Subquery):
            left.append(query.parent)
    return False
