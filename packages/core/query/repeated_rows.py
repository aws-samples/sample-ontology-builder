"""The rows a document says are one thing written again, counted once by code wherever a question
counts them.

"Two sheets of one number are one answer" was read with its document, held to the catalog and
measured on the data (core.query.document_repeats): the table, what its rows are alike in, and
that they are alike in everything else besides. Whether a question's figure is touched by it is
then told by what the figure counts, never by its words: its spec is compiled with the condition
that one row is taken of each thing (spec.OneRow, definition table cond.one_row) wherever the
rows of that table are counted, and says which rule it was counted by (QuerySpec.counted_once).

Where they are counted (`_Places`):

- the rows of the table itself, in the question or in its inner query: with the conditions of
  that query where nothing else is counted beside them, else with those of each figure of them;
- the rows of another table that were written again with them (rows_alike.Hung: `along`), by the
  relation that names the row they belong to. Rows of their own tied to one of the two are each
  counted, and of rows neither is known of the question is handed on;
- what each thing's rows of the table come to, where a question keeps things by it (RowsIn.
  having). Whether a thing has any row there is the same whichever are taken.

A table read for a name or a condition of the rows counted counts nothing. A row that says no
value of what tells the things apart is no thing's, and stays. What one row holds that a question
names by its own key is what that row holds, the first of its thing or not.

A question about the rows themselves ("how many sheets were read in twice") is not answered by
counting each once: so says its writer, which lists the rule among what it leaves out
(QuerySpec.excluded_terms), and so says a count of the rows by the very thing they are alike in.

What is not certain is not answered here (`Unheld`): a figure that reads a column in which the
rows of one thing were measured to differ, for nothing says which of them holds; a place no
condition can be put; a plan that has no such query. A later path, which writes its own query and
is given the rule's words, answers it as before.
"""

import json
from collections.abc import Iterable, Sequence
from functools import cached_property
from typing import Any, NamedTuple

import sqlglot
from pydantic import BaseModel
from sqlglot import exp

from core.knowledge.labels import note_names
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from core.knowledge.proposal_identity import fingerprint
from core.query.default_filter import _counts, _rows_ins
from core.query.document_names import letters
from core.query.document_repeats import Repeats
from core.query.held import held_in
from core.query.notes import Note, note
from core.query.plan.errors import PlanRefusal
from core.query.plan.held import placed as definitions_placed
from core.query.rules_unheld import KEPT_ID
from core.query.same_figures import conditions_alike, dates_of
from core.query.spec import (
    Condition,
    ConditionTree,
    InnerQuery,
    Measure,
    OneRow,
    QuerySpec,
    RowOrder,
    condition_columns,
    one_rows,
)

# A rule's id holds no digit: a spec's numbers are read out of all it writes (condition_coverage).
_LETTERS = str.maketrans("0123456789", "ghijklmnop")
# What a plan says of a condition it holds.
_OF_CONDITIONS = frozenset({"filter.tree", "filter.tree_null"})


class Upheld(BaseModel):
    """A rule of a document, as a question is given it (documents.evidence.GivenRule.repeats)."""

    document_id: str
    document: str
    repeats: Repeats

    @cached_property
    def id(self) -> str:
        """What it goes by in a spec, the same in every question."""
        said = fingerprint([self.document_id, self.repeats.statements[0]])
        return KEPT_ID + said[:8].translate(_LETTERS)

    @property
    def table(self) -> str:
        return self.repeats.table


class Unheld(Exception):
    """A rule touches the question's figure and is not certain to be held: `rule`."""

    def __init__(self, rule: Upheld, why: str):
        super().__init__(why)
        self.rule, self.why = rule, why


class Once(NamedTuple):
    """A spec with the rules' conditions where they are counted (`with_once`): itself, the rules
    placed, and those its question sets aside."""

    spec: QuerySpec
    placed: tuple[Upheld, ...] = ()
    aside: tuple[Upheld, ...] = ()


def carried_out(snapshot: KnowledgeSnapshot) -> list[Upheld]:
    """The rules code holds for a question read on `snapshot`, each once: those of its documents'
    statements given with it, whose every column the knowledge shown has. Which row is taken of a
    thing is held where nothing else is said of its table's rows: another rule may leave it out."""
    found: dict[str, Upheld] = {}
    for rule in snapshot._document_rules:
        for one in getattr(rule, "repeats", ()):
            if _whole(snapshot, one):
                found.setdefault(one.id, one)
    of = [x.table for x in found.values()]
    return [x for x in found.values() if x.repeats.row is None or of.count(x.table) == 1]


def held_statements(snapshot: KnowledgeSnapshot) -> set[tuple[str, str]]:
    """The statements code holds: each one's document and its id."""
    return {(x.document_id, s) for x in carried_out(snapshot) for s in x.repeats.statements}


def _whole(snapshot: KnowledgeSnapshot, rule: Upheld) -> bool:
    """Whether code carries the rule out on the knowledge a person is shown: that the data bears
    it out, that no order of a document's says which row is taken (what such rows hold is not
    alike, and a question may be of each of them), and that every column of it is there."""
    repeats = rule.repeats
    if not repeats.upheld or (repeats.row is not None and repeats.row.by is not None):
        return False
    table = next((t for t in snapshot.tables if t.id == rule.table), None)
    if table is None:
        return False
    if repeats.row is not None:
        read = [(table.id, name) for name in repeats.row.each]
        read += [x for c in repeats.row.among for x in condition_columns(c)]
        if not (table.key_verified and table.key_columns):
            return False
    else:
        assert repeats.left_out is not None
        read = condition_columns(repeats.left_out)
    known = {(table.id, c.name) for c in table.columns}
    return {*read, *((table.id, k) for k in table.key_columns if repeats.row)} <= known


# ---- what is put where ------------------------------------------------------------------


def _row_taken(table: TableKnowledge, row: OneRow, via: Sequence[str]) -> ConditionTree:
    """The condition that a row is the one taken of its thing, or of no thing at all: by the
    table's key, for the rows are alike in the rest."""
    first, *then = table.key_columns
    one = row.model_copy(
        update={
            "via": list(via),
            "by": first,
            "earliest": True,
            "then": [RowOrder(column=c, earliest=True) for c in then],
        }
    )
    none = [
        Condition(table=row.table, column=c, op="is null", value="", via=list(via))
        for c in row.each
    ]
    return ConditionTree(any_of=[ConditionTree(one_row=one), *none])


def _tree(snapshot: KnowledgeSnapshot, rule: Upheld, via: Sequence[str] = ()) -> ConditionTree:
    if rule.repeats.row is not None:
        return _row_taken(snapshot.table(rule.table), rule.repeats.row, via)
    assert rule.repeats.left_out is not None
    return ConditionTree(none_of=[rule.repeats.left_out])


def _way(
    snapshot: KnowledgeSnapshot, rule: Upheld, table: str, seen: frozenset[str] = frozenset()
) -> list[str] | None:
    """The relation by which the rows of `table` were written again with those of the rule's: []
    for its own, None for rows it says nothing of. Raises Unheld where that is not known."""
    if table == rule.table:
        return []
    row, data = rule.repeats.row, rule.repeats.data
    if row is None or data is None:
        # Of a row left out: the repair of a fault that was reported twice is a repair.
        return None
    hung = {h.join: h.how for h in data.hung}
    how: dict[str, str | None] = {}
    for j in snapshot.joins:
        if j.child_table != table or j.parent_table != rule.table:
            continue
        # One that names the thing by what its rows are alike in names none of them.
        if not {parent for _, parent in j.pairs} <= {*row.each}:
            how[j.id] = hung.get(j.id)
    if [*how.values()] == ["along"]:
        return [*how]
    if any(h not in ("own", "none") for h in how.values()):
        raise Unheld(rule, "rows tied to rows written again")
    # Rows of rows that were: of a line's own marks nothing is known.
    seen |= {table}
    for t in {j.parent_table for j in snapshot.joins if j.child_table == table} - seen:
        if t != rule.table and _way(snapshot, rule, t, seen) is not None:
            raise Unheld(rule, "rows of rows written again")
    return None


class _Places:
    """Where in a spec, written as JSON, the rows a rule is of are counted."""

    def __init__(self, snapshot: KnowledgeSnapshot, rule: Upheld, spec: QuerySpec):
        self.snapshot, self.rule, self.spec = snapshot, rule, spec
        # As its definitions compute it, a figure of theirs counting what they count.
        self.whole = definitions_placed(spec, held_in(snapshot), snapshot=snapshot).spec
        self.metrics: dict[str, MetricKnowledge] = {m.id: m for m in snapshot.metrics}

    def found(self, written: dict[str, Any]) -> list[tuple[dict[str, Any], str, ConditionTree]]:
        """Each place: what holds the conditions there, the field they stand in, the condition."""
        level, at = self._level(written)
        return [*self._counted(level, at), *self._compared(written)]

    def _level(self, written: dict[str, Any]) -> tuple[QuerySpec | InnerQuery, dict[str, Any]]:
        whole = self.whole
        return whole.over or whole, written["over"] if self.spec.over is not None else written

    def _way(self, table: str | None) -> list[str] | None:
        if not table or table == "over":
            return None
        return _way(self.snapshot, self.rule, table)

    def _counted(
        self, level: QuerySpec | InnerQuery, at: dict[str, Any]
    ) -> list[tuple[dict[str, Any], str, ConditionTree]]:
        whole = self.whole
        if whole.during is not None and whole.during.table == self.rule.table:
            raise Unheld(self.rule, "periods read of the rows")
        if any(x.table == self.rule.table for c in level.filters for x in one_rows(c)):
            return []  # a definition of the question's keeps one of each already
        if isinstance(level, QuerySpec) and level.funnel is not None:
            of = {level.funnel.table, *(s.table for s in level.funnel.steps)}
            if self.rule.repeats.row is None and self.rule.table in of:
                raise Unheld(self.rule, "steps of the rows")
            return []  # each step counts its subjects once
        figures = {
            i: _counts(self.metrics, m)
            for i, m in enumerate(level.measures)
            if m.derive is None and m.labels is None
        }
        if not figures:
            if self._named(level.filters):
                return []
            if not isinstance(level, QuerySpec) or level.records_from is None:
                tables = {d.table for d in level.dimensions}
                if tables != {self.rule.table}:
                    if any(self._way(t) is not None for t in tables):
                        raise Unheld(self.rule, "a list of no rows of its own")
                    return []
                source = self.rule.table
            else:
                source = level.records_from.table
            way = self._way(source)
            return [] if way is None else [(at, "filters", self._tree(way))]
        ways = {
            i: tuple(None if t is None else self._way(t) for t in tables)
            for i, tables in figures.items()
        }
        kept = {i for i, m in enumerate(level.measures) if i in figures and self._is_kept(level, m)}
        touched = {i for i, of in ways.items() if any(w is not None for w in of)} - kept
        if not touched:
            return []
        counted = [t for i in figures for t in figures[i] if t is not None]
        if not kept and all(self._way(t) is not None for t in counted):
            of_it = [w for of in ways.values() for w in of if w is not None]
            if all(w == of_it[0] for w in of_it):
                return [(at, "filters", self._tree(of_it[0]))]
            # Rows of the table beside rows written again with them: one condition of the row
            # itself, which each finds by the only relation there is to it.
            return [(at, "filters", self._tree([]))]
        written = at["measures"]
        # The figures as written stand first among those a definition is computed of.
        alike = (whole.over is None) == (self.spec.over is None)
        for i in touched:
            above, below = ways[i]
            if not alike or i >= len(written) or below is not None or above is None:
                raise Unheld(self.rule, "one side of a figure")
        return [(written[i], "filters", self._tree(ways[i][0] or [])) for i in sorted(touched)]

    def _is_kept(self, level: QuerySpec | InnerQuery, m: Measure) -> bool:
        """Whether a figure is of no row twice as it is: it keeps one row of each of the table's
        things by itself, or is of the one row its question names by its key."""
        return any(x.table == self.rule.table for x in one_rows(m)) or self._named(
            [*level.filters, *m.filters]
        )

    def _named(self, conditions: Sequence[Condition | ConditionTree]) -> bool:
        """Whether conditions hold on one row of the table alone, named by its key. Raises
        Unheld where they name several: which of them stand for one thing is theirs to say."""
        rule, keys = self.rule, self.snapshot.table(self.rule.table).key_columns
        if rule.repeats.row is None:
            return False
        said: dict[str, set[str]] = {}
        for c in conditions:
            for own, op in _of_key(self.snapshot, rule.table, c):
                said.setdefault(own, set()).add(op)
        if any("in" in ops for ops in said.values()):
            raise Unheld(rule, "rows named one by one")
        return bool(keys) and all("=" in said.get(k, ()) for k in keys)

    def _compared(self, written: dict[str, Any]) -> list[tuple[dict[str, Any], str, ConditionTree]]:
        """The rows elsewhere a question keeps things by: by what they come to, each once."""
        found = []
        mine = _rows_ins(written)
        first = _rows_ins(json.loads(self.spec.model_dump_json()))
        for r in [*mine, *(r for r in _rows_ins(self._computed) if r not in first)]:
            if not r.get("having") and self.rule.repeats.row is not None:
                continue  # that a thing has a row there is the same whichever is taken
            if any(_taken_of(c, self.rule.table) for c in r.get("kept") or []):
                continue
            way = self._way(r["table"])
            if way is None:
                continue
            if way or not any(r is own for own in mine):
                raise Unheld(self.rule, "what rows written again come to")
            found.append((r, "kept", self._tree([])))
        return found

    @cached_property
    def _computed(self) -> dict[str, Any]:
        """The spec as its definitions compute it, as JSON."""
        computed: dict[str, Any] = json.loads(self.whole.model_dump_json())
        return computed

    def _tree(self, via: Sequence[str]) -> ConditionTree:
        return _tree(self.snapshot, self.rule, via)


def _of_key(
    snapshot: KnowledgeSnapshot, table: str, c: Condition | ConditionTree
) -> list[tuple[str, str]]:
    """What a condition says of a row's own key: each key column of `table` it holds to a value
    or to some, said of the table itself or of the rows that name it, and how (= or in)."""
    if isinstance(c, ConditionTree):
        return [x for child in c.all_of or [] for x in _of_key(snapshot, table, child)]
    if c.op not in ("=", "in"):
        return []
    keys = {*snapshot.table(table).key_columns}
    if c.table == table:
        return [(c.column, c.op)] if c.column in keys else []
    return [
        (parent, c.op)
        for j in snapshot.joins
        if j.child_table == c.table and j.parent_table == table
        for child, parent in j.pairs
        if child == c.column and parent in keys
    ]


def _taken_of(condition: dict[str, Any], table: str) -> bool:
    """Whether a condition written as JSON keeps one row of each of the table's things."""
    return any(x.table == table for x in one_rows(ConditionTree.model_validate(condition)))


# ---- a question about the rows themselves -------------------------------------------------


def _asks_of_them(snapshot: KnowledgeSnapshot, rule: Upheld, places: _Places) -> bool:
    """Whether a spec is of the repeated rows themselves: its writer says so, or it counts the
    rows by the very thing they are alike in, or keeps by what a row says of being a copy."""
    spec = places.spec
    if rule.id in spec.excluded_terms:
        return True
    level = places.whole.over or places.whole
    by = {d.column for d in level.dimensions if d.table == rule.table and not d.via}
    if (row := rule.repeats.row) is not None:
        # One of each number is no answer of how many there are of each.
        figures = [m for m in level.measures if m.derive is None and m.labels is None]
        named = {
            c.column
            for c in level.filters
            if isinstance(c, Condition) and c.op == "=" and c.table == rule.table
        }
        return (
            {*row.each} <= by | named
            and bool(figures)
            and all(
                _counts(places.metrics, m)[0] == rule.table and _counts_rows(places.metrics, m)
                for m in figures
            )
        )
    assert rule.repeats.left_out is not None
    out = rule.repeats.left_out
    own = {name for _, name in condition_columns(out)}
    kept = [
        c
        for holder in (level, *level.measures)
        for c in holder.filters
        if any(t == rule.table and n in own for t, n in condition_columns(c))
    ]
    # A condition no such row meets is of the others, whatever it says of that column.
    never = ConditionTree(all_of=[out, ConditionTree(none_of=[out])])
    dates = dates_of(snapshot, out, *kept)
    return bool(own & by) or any(
        not conditions_alike(ConditionTree(all_of=[c, out]), never, dates) for c in kept
    )


def _counts_rows(metrics: dict[str, MetricKnowledge], m: Measure) -> bool:
    """Whether a figure counts the rows, and not the different values of a column."""
    metric = metrics.get(m.metric or "")
    aggregation = metric.aggregation if metric is not None else m.aggregation
    return aggregation == "count"


# ---- placed and taken out -----------------------------------------------------------------


def with_once(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Once:
    """`spec` with each rule's condition where the rows it is of are counted. A spec none of
    them touches is as it was. Raises Unheld where one touches it and is not certain to be
    held."""
    rules = carried_out(snapshot)
    known = {x.id for x in rules}
    if not rules or not spec.answerable or not {*spec.counted_once} <= known:
        return Once(spec)  # one kept from before is as it was, without the rule it was read by
    spec = without_once(snapshot, spec)
    placed: list[Upheld] = []
    aside: list[Upheld] = []
    written = json.loads(spec.model_dump_json())
    for rule in rules:
        try:
            places = _Places(snapshot, rule, spec)
        except PlanRefusal:
            return Once(spec)  # refused as it is: the plan says why
        found = places.found(written)
        if not found:
            continue
        if _asks_of_them(snapshot, rule, places):
            aside.append(rule)
            continue
        for where, field, tree in found:
            has, one = where.get(field) or [], json.loads(tree.model_dump_json())
            where[field] = has if one in has else [*has, one]
        placed.append(rule)
    if not placed:
        return Once(spec, (), tuple(aside))
    written["counted_once"] = [x.id for x in placed]
    return Once(QuerySpec.model_validate(written), tuple(placed), tuple(aside))


def without_once(snapshot: KnowledgeSnapshot | None, spec: QuerySpec) -> QuerySpec:
    """A spec as its writer wrote it, and as the writer of the question after it is shown it:
    without the conditions the code placed on it by the rules it says it was counted by.
    `snapshot`: where those rules are (none: the rows that say themselves that they repeat stay
    left out by a condition like any other)."""
    if not spec.counted_once:
        return spec

    def strip(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                k: [strip(c) for c in v if not _is_placed(c)]
                if k in ("filters", "kept") and isinstance(v, list)
                else strip(v)
                for k, v in value.items()
            }
        return [strip(v) for v in value] if isinstance(value, list) else value

    left_out = [
        x.repeats.left_out
        for x in (carried_out(snapshot) if snapshot is not None else ())
        if x.id in spec.counted_once and x.repeats.left_out is not None
    ]
    trees = [json.loads(ConditionTree(none_of=[c]).model_dump_json()) for c in left_out]

    def _is_placed(c: Any) -> bool:
        if not isinstance(c, dict):
            return False
        # Only code writes one row of each thing, and of a rule's rows as they are taken here.
        first, *rest = c.get("any_of") or [None]
        taken = isinstance(first, dict) and first.get("one_row") is not None
        return c in trees or (taken and all(x.get("op") == "is null" for x in rest))

    written = strip(json.loads(spec.model_dump_json()))
    written["counted_once"] = []
    return QuerySpec.model_validate(written)


def differs_in(rules: Iterable[Upheld], sql: str) -> tuple[Upheld, str] | None:
    """The first of the rules placed one of whose columns `sql`, made of the spec with them,
    reads though rows of one thing were measured to differ in it, and that column: which of the
    rows is taken would decide the figure, and nothing says which."""
    of = {x.id: {*x.repeats.data.apart} for x in rules if x.repeats.data is not None}
    if not any(of.values()):
        return None
    read = {c.name for c in sqlglot.parse_one(sql, dialect="trino").find_all(exp.Column)}
    return next(((x, min(both)) for x in rules if (both := of.get(x.id, set()) & read)), None)


def held_by_code(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """`spec` without what its writer says it does not hold of a rule that code does: the
    clause that says the rows are one thing, or which of them is taken."""
    clauses = [
        letters(said)
        for x in (carried_out(snapshot) if spec.rules_unheld else ())
        for said in (x.repeats.quote, x.repeats.which)
        if letters(said)
    ]
    if not clauses:
        return spec

    def held(entry: str) -> bool:
        said = rest = letters(entry)
        if any(said in clause for clause in clauses):
            return True
        for clause in clauses:
            rest = rest.replace(clause, "")
        return 10 * len(rest) <= len(said)  # what else it says is a rule of its own

    left = [x for x in spec.rules_unheld if letters(x) and not held(x)]
    return spec if left == spec.rules_unheld else spec.model_copy(update={"rules_unheld": left})


# ---- what is told ---------------------------------------------------------------------------


def shown_rules(snapshot: KnowledgeSnapshot) -> list[dict[str, str]]:
    """The documents' statements as the writer of a spec reads them: each one code holds with
    the id it is set aside by."""
    held = {x.id for x in carried_out(snapshot)}
    if not held:
        return snapshot._document_rules
    shown = []
    for rule in snapshot._document_rules:
        ids = [x.id for x in getattr(rule, "repeats", ()) if x.id in held]
        said = {k: v for k, v in rule.items() if k != "says"}
        shown.append({**said, "kept_by_code": ids[0], "says": rule["says"]} if ids else rule)
    return shown


def left_said(notes: Iterable[Note], before: Sequence[Note]) -> list[Note]:
    """What a plan says of a spec with the rules' conditions, but for what it says of those: the
    rules' own notes say it (`once_notes`). `before`: what it said of the spec without them."""
    return [n for n in notes if n.code not in _OF_CONDITIONS or n in before]


def once_notes(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Note]:
    """What an answer says of the rules it was counted by, and of those its question set aside."""
    rules = {x.id: x for x in carried_out(snapshot)}
    placed = [rules[i] for i in spec.counted_once if i in rules]
    return [_noted(snapshot, x) for x in placed]


def aside_notes(snapshot: KnowledgeSnapshot, aside: Iterable[Upheld]) -> list[Note]:
    """What an answer says of the rules its question asks nothing of: every row was counted."""
    return [
        note("document.rows_every", table=_named(snapshot, x), document=x.document) for x in aside
    ]


def _noted(snapshot: KnowledgeSnapshot, rule: Upheld) -> Note:
    said = {"table": _named(snapshot, rule), "document": rule.document}
    if (row := rule.repeats.row) is None:
        return note("document.copies_out", **said)
    labels = {c.name: c.label or c.name for c in snapshot.table(rule.table).columns}
    return note("document.rows_once", each=", ".join(labels[name] for name in row.each), **said)


def _named(snapshot: KnowledgeSnapshot, rule: Upheld) -> str:
    table = snapshot.table(rule.table)
    return note_names(snapshot).get(table.id, table.name)
