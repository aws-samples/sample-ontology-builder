"""A project's default filter (the asker's scope): its people ask as members of one
customer, and a question naming none means theirs.

A person marks a term as one (TermKnowledge.default_filter, edit.py checks it): each of
its refers a table, a column and the values meant ("우리 회사": each table's customer
column, one value). Opt-in, never inferred: a project may rather ask back when a
question names no game, and nothing here reads a term not so marked.

A spec reading a table a default filter refers to, of a question naming no value of that column, is
counted with the column held to those values (the definition table's scope.default_filter): the
condition is added where the rows of that table are counted (the spec's conditions, the inner
query's under `over`, those of rows elsewhere, of a during or of what the counted rows are near, for
the other table they read), or where rows with no column of its own to say whose they are are asked
by the row of that table each names (the lines of the orders of June), and the plan compiles it as
any condition (_places); the spec keeps the term (QuerySpec.defaulted), which a note says
(scope.default_filter). The question names a value when it has a condition on the column holding it
to another value (one holding it to the default's own values is the asker's scope said again: the
default still holds), a term or a value of the column its words say or its spec used, a breakdown by
the column (or by the table the column joins to), or asks for all of them ("전체 고객", "every
customer"). Then nothing is added: it asked for another scope, and the answer says the default was
lifted (scope.default_filter_lifted), never silently. A breakdown is a level that counts (its
measures) grouped by the column; a list of rows showing the column is no breakdown. All of another
kind ("전체 지역", alike_tables.all_scopes: every member of a family of tables) is not all of the
column's: the default still holds. Figures of several such tables aggregated apart (a family's
members, each with its own column) are each held to their own table's share
(plan/resolve._part_spec); a spec the plan refuses only with the default is never answered without
it (answer.py: a later path, or a refusal that says so, scope.default_filter_unreached). A table
read only for a number of each counted row (a price) is held where nothing else says whose those
rows are, and no figure of other rows is read against theirs (_numbered).

A path writing its own SQL (Ontop, the model's SQL) is not rewritten here: SQL leaving a
column the default holds unconditioned (unapplied_defaults; held to its values only
under an OR, a CASE or an outer join's ON holds some rows only, so it is unconditioned)
is written again with the condition required (direct.py), or passed to the next path
(answer.py). An answer with a missing condition is never kept as a fallback, even when
no later path finds scoped rows.
Both SQL-writing paths reject a missing default before execution.
"""

import json
import re
from collections import Counter
from collections.abc import Collection
from typing import Any

import sqlglot
from pydantic import BaseModel, TypeAdapter
from sqlglot import exp

from core.knowledge.identifiers import physical_ids
from core.knowledge.labels import note_names
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge, TermRef
from core.query.alike_tables import _mentioned, _read, named_values
from core.query.notes import Note, note
from core.query.spec import (
    Condition,
    ConditionTree,
    InnerQuery,
    Measure,
    MeasureCompare,
    QuerySpec,
    comes_to,
    condition_columns,
    condition_leaves,
    required,
)
from core.query.stated_scopes import every_of, kind_said, kind_words, left_out, stated

# A test of the column's nulls holds no value and names none other (F11): the default
# neither lifted nor held by it, as SQL reading it so is read (_sql_held).
_NULL_TESTS = frozenset({"is null", "is not null"})

# Shared by pre-execution checks and the final answer gate.
DEFAULT_UNAPPLIED = "scope.default_filter_unapplied"


def default_filters(snapshot: KnowledgeSnapshot) -> list[tuple[TermKnowledge, TermRef]]:
    """Each refer of a term marked as a default filter that names a table, a column of it
    and values (one the knowledge no longer holds is skipped: edit.py refuses it when set)."""
    tables = {t.id: t for t in snapshot.tables}
    found = []
    from core.knowledge.concept_definitions import said_by_refers

    for term in snapshot.terms:
        if not term.default_filter:
            continue
        # A defined concept its refers say only in part (marked before edit.py refused it,
        # review N11): read whole it is not, so it is no default filter.
        if term.structure is not None and not said_by_refers(term.structure):
            continue
        for ref in term.refers:
            table = tables.get(ref.table or "")
            if table is None or not ref.values:
                continue
            if any(c.name == ref.column for c in table.columns):
                found.append((term, ref))
    return found


def uncovered(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> list[TermRef]:
    """The columns a default filter term does not reach: each column of one key bound to a
    concept (Concept.bindings) one of the term's own columns is bound to, on a table none
    of its refers names, with the values of that refer (a customer id in a table the
    person did not list). Never applied from here: default filters are opt-in, so these
    are proposed to a person (application/knowledge/expansion_intake) and said beside an
    answer that read such a table (scope.default_filter_uncovered)."""
    if not term.default_filter:
        return []
    known = {t.id: {c.name: c for c in t.columns} for t in snapshot.tables}
    named = {r.table for r in term.refers if r.table}
    # The column is the term's kind of column: named as its own are by their last part
    # ("customerinformation_customerid" as "customerid"), or listing its value; never a
    # structural one (a flattened child's _parent_id) nor another key of the concept
    # (a tenant id beside the customer id).
    leaves = {_leaf(r.column) for r in term.refers if r.column}

    def alike(table: str, column: str, values: list[str]) -> bool:
        found = known.get(table, {}).get(column)
        if found is None or column.startswith("_"):
            return False
        return _leaf(column) in leaves or bool(set(values) & set(found.values))

    found: dict[tuple[str, str], TermRef] = {}
    for ref in term.refers:
        if not ref.table or not ref.column or not ref.values:
            continue
        for concept in snapshot.concepts:
            if not any(
                b.table == ref.table and b.columns == [ref.column] for b in concept.bindings
            ):
                continue
            for b in concept.bindings:
                if (
                    len(b.columns) != 1
                    or b.table in named
                    or not alike(b.table, b.columns[0], ref.values)
                ):
                    continue
                found.setdefault(
                    (b.table, b.columns[0]),
                    TermRef(table=b.table, column=b.columns[0], values=list(ref.values)),
                )
    # One column a table (an upload's own customer beside its uploader's and its first uploader's;
    # held together, three conditions where one is meant): the one named as the term's own are, else
    # the shortest name of those listing its value.
    best: dict[str, TermRef] = {}
    for table, column in sorted(found):
        ref = found[(table, column)]
        kept = best.get(table)
        rank = (_leaf(column) not in leaves, len(column), column)
        if kept is None or rank < (
            _leaf(kept.column or "") not in leaves,
            len(kept.column or ""),
            kept.column or "",
        ):
            best[table] = ref
    return [best[t] for t in sorted(best)]


def _leaf(name: str) -> str:
    return re.split(r"[_.\[\]]+", name.lower().strip("_.[]"))[-1]


def _conditions(value: Any) -> list[Condition]:
    if isinstance(value, Condition):
        return [value]
    if isinstance(value, BaseModel):
        return [c for _, child in value for c in _conditions(child)]
    if isinstance(value, list):
        return [c for child in value for c in _conditions(child)]
    return []


def _values(condition: Condition) -> list[str]:
    return sorted(condition.value if isinstance(condition.value, list) else [condition.value])


def _own(condition: Condition, ref: TermRef) -> bool:
    """Whether `condition` is the default's own: its column held to its values."""
    return (
        condition.op in ("=", "in")
        and condition.code_set is None
        and _values(condition) == sorted(ref.values)
    )


def _reads(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[str]:
    """The tables an answer of `spec` reads rows of: its figures', its groups' and its conditions'
    (alike_tables._read), and those its rows are counted near (Near.target). Which table that is a
    person's definition says, so it is none a question chooses among a family's."""
    return {*_read(snapshot, spec, scope_refs=True), *(n.target for n in spec.near)}


def _parents(snapshot: KnowledgeSnapshot, ref: TermRef) -> set[str]:
    """The tables the column joins to as their key (a customer column to the customers)."""
    return {
        j.parent_table
        for j in snapshot.joins
        if j.child_table == ref.table and any(child == ref.column for child, _ in j.pairs)
    }


def roles(snapshot: KnowledgeSnapshot, ref: TermRef) -> list[str]:
    """The columns of `ref`'s table bound, one each, to the concept `ref`'s column is bound
    to (an upload's customer, its uploader's, its first uploader's), `ref`'s first."""
    concepts = [
        c
        for c in snapshot.concepts
        if any(b.table == ref.table and b.columns == [ref.column] for b in c.bindings)
    ]
    found = [
        b.columns[0]
        for c in concepts
        for b in c.bindings
        if b.table == ref.table and len(b.columns) == 1 and b.columns[0] != ref.column
    ]
    return list(dict.fromkeys([ref.column or "", *sorted(found)]))


def _role_held(snapshot: KnowledgeSnapshot, spec: QuerySpec, ref: TermRef) -> bool:
    """Whether the spec holds one of `ref`'s roles (roles) to a value."""
    held = set(roles(snapshot, ref))
    return any(
        c.table == ref.table and c.column in held and c.op not in _NULL_TESTS
        for c in _conditions(spec)
    )


def _other_role(snapshot: KnowledgeSnapshot, spec: QuerySpec, ref: TermRef) -> bool:
    """Whether the spec holds another column of the default's table, one bound to the same
    concept as the default's column, to a value: the scope said in another role of that
    table ("우리 회사가 직접 업로드한": the uploader's customer, beside the upload's own
    customer the default holds), not to be held in this one as well."""
    others = set(roles(snapshot, ref)[1:])
    return any(
        c.table == ref.table and c.column in others and c.op not in _NULL_TESTS
        for c in _conditions(spec)
    )


def _metric_named(snapshot: KnowledgeSnapshot, spec: QuerySpec, ref: TermRef) -> bool:
    """Whether a metric the spec counts (or divides by) holds the column to values of its
    own ("iOS 매출"): the figure asked names them."""
    metrics = {m.id: m for m in snapshot.metrics}
    measures = [*spec.measures, *(spec.over.measures if spec.over else [])]
    named = {m.metric for m in measures if m.metric} | {m.divide_by for m in measures}
    named |= {metrics[i].divide_by for i in list(named) if i in metrics}
    return any(
        metrics[i].table == ref.table and any(f.column == ref.column for f in metrics[i].filters)
        for i in named
        if i in metrics
    )


def _broken_down(snapshot: KnowledgeSnapshot, spec: QuerySpec, ref: TermRef) -> bool:
    """Whether the spec breaks figures down by the column, or by the table it joins to: a
    breakdown of a level that counts (its measures, or the inner query's). A list of rows
    (dimensions, no measure) showing the column is no breakdown across its values: the
    rows listed are still the asker's (a device list showing the customer column never
    lists every customer's devices, saying nothing)."""
    parents = _parents(snapshot, ref)
    dimensions = [
        *(spec.dimensions if spec.measures else []),
        *(spec.over.dimensions if spec.over and spec.over.measures else []),
    ]
    return any(
        (d.table == ref.table and d.column == ref.column) or d.table in parents for d in dimensions
    )


def _word_counts(snapshot: KnowledgeSnapshot) -> Counter[str]:
    """Each word -> how many of the catalog's columns (their name, label and synonyms) and
    tables (their label) say it: a word many say ("id", "code", "이름") names no kind of
    thing of its own."""
    counts: Counter[str] = Counter()
    for table in snapshot.tables:
        counts.update(set(kind_words(table.label)))
        for c in table.columns:
            counts.update({w for s in [c.name, c.label, *c.synonyms] for w in kind_words(s)})
    return counts


def _kinds(snapshot: KnowledgeSnapshot, ref: TermRef) -> list[str]:
    """The words the column's kind of thing is said by: of its label's, synonyms', name's,
    and the labels of the tables it joins to as their key, each one's rarest words in the
    catalog ("customer" of "customer_id": every key's name says "id"). Last, those of a single
    letter in a script where one is a word ("国", "팀")."""
    column = next(c for c in snapshot.table(ref.table or "").columns if c.name == ref.column)
    said = [column.label, *column.synonyms, column.name]
    said += [snapshot.table(p).label for p in _parents(snapshot, ref)]
    counts = _word_counts(snapshot)
    kinds: list[str] = []
    for s in said:
        words = [w for w in kind_words(s) if len(w) > 1]
        if words:
            rarest = min(counts[w] for w in words)
            kinds += [w for w in words if counts[w] == rarest]
    kinds += [w for s in said for w in kind_words(s) if len(w) == 1 and not w.isascii()]
    return list(dict.fromkeys(kinds))


def _asks_all(
    snapshot: KnowledgeSnapshot, ref: TermRef, question: str, spec: QuerySpec | None
) -> bool:
    """Whether the question asks of every value of the column ("전체 고객", "고객별", "every
    customer", "per customer", "全顧客"): a scope it states (stated_scopes) of every one of
    the column's kind. Every region or member of a family (all_scopes) is not every customer:
    a question summing the regions' tables is still asked as the customer's (never summed
    unfiltered, saying nothing)."""
    kinds = _kinds(snapshot, ref)
    return any(kind_said(kinds, of) for of in every_of(stated(question, spec)))


def _said_turned(term: TermKnowledge, question: str, spec: QuerySpec | None) -> bool:
    """Whether the question leaves the default's own word out ("우리 회사 제외", "other than
    ours"): a scope it states (stated_scopes)."""
    return left_out([term.term, *term.synonyms], stated(question, spec))


def _said(term: TermKnowledge, words: str, question: str) -> bool:
    return any(
        w.strip() and _mentioned(w.lower(), words, question) for w in [term.term, *term.synonyms]
    )


def own_value_said(term: TermKnowledge, question: str) -> bool:
    """Whether the question writes a value of the default itself ("Acme(c-001)" of a
    default holding c-001): the person named whose rows they are, the default's own."""
    words = question.lower()
    return any(_value_said(v, words, question) for r in term.refers for v in r.values)


def _value_said(value: str, words: str, question: str) -> bool:
    """A value of the column written in the question: one long enough to be told from a
    word (three characters or more; a number of five digits or more)."""
    value = value.strip().lower()
    if len(value) < 3 or (value.isdigit() and len(value) < 5):
        return False
    if value.isascii():
        return re.search(rf"(?<![a-z0-9_]){re.escape(value)}(?![a-z0-9_])", words) is not None
    return _mentioned(value, words, question)


def _named_other(
    snapshot: KnowledgeSnapshot,
    term: TermKnowledge,
    ref: TermRef,
    question: str,
    used_terms: list[str],
    spec: QuerySpec | None = None,
) -> bool:
    """Whether the question's words or the terms its spec used name a value of the
    column other than through the default term itself, or it asks for all of them or
    leaves the default out (the scopes `spec` states, else those of the question being
    answered: stated_scopes)."""
    words = question.lower()
    others = snapshot.model_copy(
        update={"terms": [t for t in snapshot.terms if t.term != term.term]}
    )
    used = QuerySpec(answerable=True, used_terms=[u for u in used_terms if u != term.term])
    if any(
        (t, c) == (ref.table, ref.column) for t, c, _ in named_values(others, words, used, question)
    ):
        return True
    table = snapshot.table(ref.table or "")
    column = next(c for c in table.columns if c.name == ref.column)
    if any(_value_said(v, words, question) for v in column.values if v not in ref.values):
        return True
    if _said_turned(term, question, spec):
        return True  # "우리 회사 제외": the default's own word, turned away
    return _asks_all(snapshot, ref, question, spec)


def _condition(ref: TermRef) -> Condition:
    values = list(ref.values)
    if len(values) == 1:
        return Condition(table=ref.table or "", column=ref.column or "", op="=", value=values[0])
    return Condition(table=ref.table or "", column=ref.column or "", op="in", value=values)


# A written condition: on a column, or a tree of them (spec.ConditionTree).
_WRITTEN: TypeAdapter[Condition | ConditionTree] = TypeAdapter(Condition | ConditionTree)


def _counts(metrics: dict[str, MetricKnowledge], m: Measure) -> tuple[str, str | None]:
    """The table whose rows a measure counts, and the one its denominator does (None: it has
    none)."""
    metric = metrics.get(m.metric or "")
    below = metrics.get(m.divide_by or (metric.divide_by if metric else None) or "")
    return metric.table if metric else m.table or "", below.table if below else None


def _counted_tables(metrics: dict[str, MetricKnowledge], level: QuerySpec | InnerQuery) -> set[str]:
    """The tables whose own rows a query level counts, whatever it reads of the rows those name:
    its figures' and their denominators', its funnel's, or those it lists."""
    found = {table for m in level.measures for table in _counts(metrics, m) if table}
    if isinstance(level, QuerySpec) and level.records_from is not None:
        found.add(level.records_from.table)
    if isinstance(level, QuerySpec) and level.funnel is not None:
        found |= {level.funnel.table, *(s.table for s in level.funnel.steps if s.table)}
    return (found or {d.table for d in level.dimensions}) - {"over"}


def _level_tables(snapshot: KnowledgeSnapshot, level: Any) -> set[str]:
    """The tables whose rows a query level (the spec, or its inner query) counts: its
    figures' (and their denominators'), its breakdowns', its conditions', its funnel's and
    the dates its during and windows read. One read only by the row that each counted one names,
    a date of it or what a label is told by, is none of them (_row_parts), nor is one a figure's
    number of each row alone is read of (_numbered)."""
    found = _counted_tables({m.id: m for m in snapshot.metrics}, level)
    found |= {d.table for d in level.dimensions}
    found |= {table for c in level.filters for table, _ in condition_columns(c)}
    if isinstance(level, QuerySpec):
        if level.during is not None:
            found.add(level.during.column.table)
        found |= {w.column.table for w in level.windows}
    return found - {"", "over"}


def _is_rows_in(written: dict[str, Any]) -> bool:
    """Whether a part of a spec written as JSON is a RowsIn: no other has what its rows come to."""
    return "having" in written


def _asked(written: Any) -> list[dict[str, Any]]:
    """The rows elsewhere a part of a spec written as JSON asks of the thing a row is of (RowsIn),
    none of those that such rows ask of in turn."""
    if isinstance(written, list):
        return [r for child in written for r in _asked(child)]
    if not isinstance(written, dict):
        return []
    return [written] if _is_rows_in(written) else _asked([*written.values()])


def _rows_elsewhere(written: Any) -> list[dict[str, Any]]:
    """Every row elsewhere a spec written as JSON asks of (_asked), wherever it stands: each
    rows_in, of the question, a figure, a breakdown or an inner query, and what a condition asks
    (ConditionTree.thing_rows), alone or among others, of a figure, in a label or a case, of other
    rows elsewhere."""
    return [x for r in _asked(written) for x in [r, *_rows_elsewhere([*r.values()])]]


def _paths_read(number: Any, table: str) -> list[list[str]]:
    """The paths a number computed on each row (an expression written as JSON) reads
    `table`'s columns on, each once: a column's own, a mapped one's, a case's conditions' (none
    of the rows elsewhere one asks of)."""
    if isinstance(number, list):
        found = [path for child in number for path in _paths_read(child, table)]
    elif isinstance(number, dict) and not _is_rows_in(number):
        found = [path for child in number.values() for path in _paths_read(child, table)]
        if number.get("table") == table and number.get("column"):
            found.append(number.get("via") or [])
    else:
        found = []
    return [path for i, path in enumerate(found) if path not in found[:i]]


def _row_of(table: str | None) -> dict[str, Any]:
    """The row of `table` that a counted one names, said by the table alone: any column of it."""
    return {"table": table, "column": "*"}


def _paths_told(parts: Any, table: str) -> list[list[str]]:
    """The paths on which `parts` of a spec written as JSON, asked of each row, read `table`: its
    columns' (_paths_read), and those of the thing whose rows elsewhere they ask of
    (RowsIn.subject) and of the date they are asked from (RowsIn.of)."""
    asked = [[_row_of(r["subject"]), r["of"]] for r in _asked(parts)]
    return _paths_read(parts, table) + _paths_read(asked, table)


def _window_parts(windows: list[dict[str, Any] | None]) -> list[Any]:
    """What windows written as JSON ask of each row: its own date, and the one they are counted
    from, or the thing among whose rows that one is picked (Window.per)."""
    told = [w for w in windows if w is not None]
    return [
        [w["column"], w["anchor"] if w["anchor_pick"] is None else _row_of(w["per"])] for w in told
    ]


def _row_parts(written: dict[str, Any], at: dict[str, Any]) -> list[Any]:
    """What of a spec written as JSON says which rows its level that counts (`at`) counts, and what
    group each is of, by another row than those the level counts (_level_tables): the date its
    period is of, what a window or a during asks of each, what a label is chosen by, the thing whose
    memberships a breakdown is by (Membership.entity), and whose rows elsewhere a breakdown, the
    question or a condition of it asks of."""
    groups = [[d["labels"], d["rows_in"], d.get("membership")] for d in at["dimensions"]]
    lasting = _row_of((written["during"] or {}).get("per"))
    dates = [written["period"], at["period"], _window_parts(at["windows"]), lasting]
    return [dates, groups, at["rows_in"], at["filters"]]


def _named_rows(snapshot: KnowledgeSnapshot, table: str, but: str) -> set[str]:
    """`table`, and the tables one row of it names a row of by the published joins (N:1),
    however far (a line's sale, and the sale's shop), none of them by way of `but`."""
    found: set[str] = set()
    new = {table}
    while new:
        found |= new
        new = {j.parent_table for j in snapshot.joins if j.child_table in new} - found - {but}
    return found


def _kept_by(level: QuerySpec | InnerQuery) -> set[str]:
    """The tables whose rows the rows a query level counts are kept by: rows elsewhere it asks
    that there be, and those of its during."""
    kept = {r.table for r in level.rows_in if r.present}
    if isinstance(level, QuerySpec) and level.during is not None:
        kept.add(level.during.table)
    return kept


def _number(measure: dict[str, Any]) -> list[Any]:
    """What the number a figure written as JSON takes of each row is worked out from: its
    expression, and the two dates it is the time between, or the thing among whose rows one of them
    is picked (DatePoint.per)."""
    dates = [(measure["between"] or {}).get(end) for end in ("start", "end")]
    return [measure["expression"]] + [
        date if date["pick"] is None else _row_of(date["per"]) for date in dates if date
    ]


def _against(level: QuerySpec | InnerQuery) -> list[set[int]]:
    """The measures of `level` it reads one against another: what each figure made of
    others is made of, and what each comparison of figures compares."""
    compared = list(level.compare)
    for m in level.measures:
        for branch in m.labels.branches if m.labels is not None else []:
            compared += [x for x in condition_leaves(branch.when) if isinstance(x, MeasureCompare)]
    made = [i for i, m in enumerate(level.measures) if m.derive is not None]
    beside = [(i,) for i in made] + [(c.measure, c.other) for c in compared]
    return [{*comes_to(level.measures, *places)} for places in beside]


def _numbered(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    at: dict[str, Any],
    term: TermKnowledge,
    ref: TermRef,
) -> list[tuple[dict[str, Any], list[str]]]:
    """Where the default's table is read by the number figures compute on each row and nothing
    else (the price of the product a sale names), with the path it is read on; `at`: the level
    that counts, as JSON. Rows another table of the term says whose they are of are the asker's
    by it, whoever owns what they name (its sale of a shared product): the lines each of a sale,
    whether the sales are read or not, and those a figure's own rows_in keeps for theirs (what
    the level itself says so by, _places looks at). None is left out for the price's. Of
    rows the term says nothing else of, the ones naming a thing of the asker's are counted, alike
    by every figure of those rows (an amount and the count beside it), and by no figure of other
    rows: so not where one is read against theirs (an amount over the number of orders), whose two
    sides would be of two scopes. An inner query's figures are held all alike or none is: what is
    asked over it averages and counts its rows, those of the other figures among them."""
    level: QuerySpec | InnerQuery = spec if spec.over is None else spec.over
    held = {r.table for t, r in default_filters(snapshot) if t.term == term.term}
    metrics = {m.id: m for m in snapshot.metrics}
    sides = {
        i: _counts(metrics, m)
        for i, m in enumerate(level.measures)
        if m.derive is None and m.labels is None
    }
    told = {
        i for i in sides if any(r.present and r.table in held for r in level.measures[i].rows_in)
    }
    read = {
        i: paths
        for i in sides
        if i not in told and (paths := _paths_read(_number(at["measures"][i]), ref.table or ""))
    }
    on: dict[int, list[list[str]]] = {}
    for table in dict.fromkeys(sides[i][0] for i in read):
        if held & _named_rows(snapshot, table, ref.table or ""):
            continue
        own = {i: paths for i, paths in read.items() if sides[i][0] == table}
        first, *others = own.values()
        alike = all(paths == first for paths in others)
        of = [i for i, (t, _) in sides.items() if t == table and i not in told]
        on |= dict.fromkeys(of, first) if alike else own
    together = _against(level)
    while on:
        first = next(iter(on.values()))
        whole = on.keys() == sides.keys() and all(paths == first for paths in on.values())
        if spec.over is not None and not whole:
            return []
        # A denominator is held with the whole level, never by its figure's own conditions.
        tables = {sides[i][0] for i in on} if whole else set[str]()
        lone = {i for i in on if sides[i][1] is not None and sides[i][1] not in tables}
        lone |= {i for places in together if places - on.keys() for i in places & on.keys()}
        if not lone:
            if whole:
                return [(at, path) for path in first]
            return [(at["measures"][i], path) for i, paths in on.items() for path in paths]
        apart = {sides[i][0] for i in lone}
        on = {i: paths for i, paths in on.items() if sides[i][0] not in apart}
    return []


def _places(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    written: dict[str, Any],
    term: TermKnowledge,
    ref: TermRef,
) -> list[tuple[dict[str, Any], list[str]]]:
    """Where in `written` (spec as JSON) the default holds, with the path its condition is on
    there: the level (the spec, or its inner query) that counts rows of its table; each row
    elsewhere asked of a thing (_rows_elsewhere), during of it, and the rows the counted ones are
    near (Near.target). Rows whose own table the term says nothing of are its own by the row of its
    table that each names, wherever that row is read (_paths_told): the level's by what it asks of
    every row (_row_parts), a figure's by its own conditions, rows elsewhere and window or by its
    number of each row (_numbered), rows elsewhere by theirs. The plan holds no condition of such a
    row on rows elsewhere, so that question is left to a later path that does, as any the default
    cannot reach. The one set of places a default is both decided by and placed at (decided on what
    the spec reads and placed on its levels only, a figure's own condition on the table would be
    noted scoped and counted unscoped)."""
    found: list[tuple[dict[str, Any], list[str]]] = []
    table = ref.table or ""
    level: QuerySpec | InnerQuery = spec if spec.over is None else spec.over
    at = written if spec.over is None else written["over"]
    held = {r.table or "" for t, r in default_filters(snapshot) if t.term == term.term}
    parts = _row_parts(written, at)
    metrics = {m.id: m for m in snapshot.metrics}
    if table in (tables := _level_tables(snapshot, level)):
        found.append((at, []))
    elif not _counted_tables(metrics, level) <= held and (paths := _paths_told(parts, table)):
        found += [(at, path) for path in paths]
    else:
        said = held & (tables | _kept_by(level))
        found += [] if said else _numbered(snapshot, spec, at, term, ref)
        if not any(where is at for where, _ in found):
            for own, m in zip(at["measures"], level.measures, strict=True):
                if any(t == table for c in m.filters for t, _ in condition_columns(c)):
                    found.append((own, []))
                elif _counts(metrics, m)[0] not in held:
                    of_it = [own["filters"], own["rows_in"], _window_parts([own["window"]])]
                    found += [(own, path) for path in _paths_told(of_it, table)]
    for r in _rows_elsewhere(written):
        if r["table"] == table:
            found.append((r, []))
        elif r["table"] not in held:
            of_them = [r["filters"], r.get("kept"), r["having"], r["period"]]
            found += [(r, path) for path in _paths_told(of_them, table)]
    if written.get("during") and written["during"].get("table") == ref.table:
        found.append((written["during"], []))
    found += [(n, []) for n in written.get("near") or [] if n["target"] == ref.table]
    return found


def _placed(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    term: TermKnowledge,
    ref: TermRef,
    asked: QuerySpec,
) -> QuerySpec:
    """`spec` with the default's condition at each of its places (_places), each once (one
    holding it already is left as it is). The places are those of the spec as `asked`: another
    default's condition, placed before, makes none and takes none."""
    shown = json.loads(_condition(ref).model_dump_json())
    written = json.loads(spec.model_dump_json())
    for where, path in _places(snapshot, asked, written, term, ref):
        # Held by a condition every row it keeps holds (never one of an alternative).
        held = required(_WRITTEN.validate_python(c) for c in where.get("filters") or [])
        if not any(
            (c.table, c.column) == (ref.table, ref.column)
            and _own(c, ref)
            and (not path or c.via == path)
            for c in held
        ):
            where["filters"] = [*(where.get("filters") or []), {**shown, "via": path}]
    return QuerySpec.model_validate(written)


def _has_place(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, term: TermKnowledge, ref: TermRef
) -> bool:
    return bool(_places(snapshot, spec, json.loads(spec.model_dump_json()), term, ref))


def placed_refs(
    snapshot: KnowledgeSnapshot, spec: QuerySpec
) -> list[tuple[TermKnowledge, TermRef]]:
    """The refers of `spec`'s defaulted terms whose condition it holds somewhere: what it
    was counted with, and so all an answer says it was (default_filter_notes)."""
    held = _conditions(spec)
    return [
        (term, ref)
        for term, ref in default_filters(snapshot)
        if term.term in spec.defaulted
        and any((c.table, c.column) == (ref.table, ref.column) and _own(c, ref) for c in held)
    ]


def _decided(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str, widened: Collection[str] = ()
) -> list[tuple[TermKnowledge, TermRef, bool]]:
    """Each default filter on a table the spec reads, and whether it holds (False: the
    spec or the question asked for another scope, the default lifted). `widened`: the terms the
    answer this question edits was counted without (counted_without). "And by channel?" after the
    sales of all regions is of all regions still, unless it says the default's own word or value:
    a question that edits an answer changes what it says, and says no region."""
    defaults = default_filters(snapshot)
    if not defaults or not spec.answerable:
        return []
    read = _reads(snapshot, spec)
    decided = []
    for term, ref in defaults:
        if ref.table not in read or not _has_place(snapshot, spec, term, ref):
            continue
        held = [
            c
            for c in _conditions(spec)
            if (c.table, c.column) == (ref.table, ref.column) and c.op not in _NULL_TESTS
        ]
        lifted = (
            any(not _own(c, ref) for c in held)
            or _other_role(snapshot, spec, ref)
            or _metric_named(snapshot, spec, ref)
            or _broken_down(snapshot, spec, ref)
            or _named_other(snapshot, term, ref, question, spec.used_terms, spec)
            or (
                term.term in widened
                and not held
                and term.term not in spec.used_terms
                and not _said(term, question.lower(), question)
                and not own_value_said(term, question)
            )
        )
        decided.append((term, ref, not lifted))
    return _per_term(decided)


def counted_without(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> frozenset[str]:
    """The default filters an answer's spec was counted without, on a table it reads: its
    question, or one before it that it edits, asked for another scope."""
    read = _reads(snapshot, spec)
    return frozenset(
        term.term
        for term, ref in default_filters(snapshot)
        if ref.table in read
        and term.term not in spec.defaulted
        and _has_place(snapshot, spec, term, ref)
    )


def left_behind(
    snapshot: KnowledgeSnapshot, edited: QuerySpec, spec: QuerySpec, question: str
) -> list[tuple[TermKnowledge, TermRef]]:
    """The default filters the answer a question edits was counted with that `spec`, its edit, is
    not, though the question lifts none of them: the rows it counts name one of the default's
    table, and it reads that table no more (the orders of our members by country, then "web only,
    in one total"). A default is placed on what a spec reads, so not there."""
    counted = placed_refs(snapshot, edited)
    if not counted:
        return []
    kept = {term.term for term, _ in kept_defaults(snapshot, question, spec)}
    kept -= set(with_default_filters(snapshot, spec, question).defaulted)
    rows = _level_tables(snapshot, spec.over or spec)
    named = {named for table in rows for named in _named_rows(snapshot, table, "")}
    return [(term, ref) for term, ref in counted if term.term in kept and ref.table in named]


def _placed_by_code(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, bare: QuerySpec, term: TermKnowledge
) -> bool:
    """Whether `spec` is what the code makes of `bare`, the same without the term's conditions."""
    placed = bare
    for t, ref in default_filters(snapshot):
        if t.term == term.term:
            placed = _placed(snapshot, placed, t, ref, bare)
    return placed.model_copy(update={"defaulted": spec.defaulted}) == spec


def without_placed(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, but: Collection[str] = ()
) -> QuerySpec:
    """An answer's spec without the conditions of the default filters it was counted with: as its
    writer wrote it, and as the writer of the question after it is shown it. The code places them
    on every question that keeps them. Shown as one of the spec's own, one was copied into "and
    for all regions?", which counted one region and said that it had not. A default whose column
    a figure holds by a condition of its own ("the share of Seoul"), one the code does not place
    there, is left as it is, and so is one on a table that nothing else of the spec reads: its
    writer placed it. `but`: terms left as they are. One the person may not read has no condition
    in it, and is not named (query/withheld_defaults)."""
    from core.query.withheld_defaults import without

    spec = without(spec)
    filters = placed_refs(snapshot, spec)
    for term in {t.term: t for t, _ in filters if t.term not in but}.values():
        bare = without_default(spec, term)
        own = {(r.table, r.column) for r in term.refers}
        figures = [*spec.measures, *(spec.over.measures if spec.over else ())]
        held = any((c.table, c.column) in own for m in figures for c in required(m.filters))
        if held and not _placed_by_code(snapshot, spec, bare, term):
            continue
        read = _reads(snapshot, bare)
        if all(ref.table in read for t, ref in filters if t.term == term.term):
            spec = bare
    return spec


def _per_term(
    decided: list[tuple[TermKnowledge, TermRef, bool]],
) -> list[tuple[TermKnowledge, TermRef, bool]]:
    """A term lifted on any of its columns is lifted on all: the asker named another
    scope of that one term (a breakdown by one table's customer column must not leave
    the other table held to the asker's customer, one row of the breakdown)."""
    lifted = {term.term for term, _, holds in decided if not holds}
    return [(term, ref, holds and term.term not in lifted) for term, ref, holds in decided]


def kept_defaults(
    snapshot: KnowledgeSnapshot,
    question: str,
    spec: QuerySpec | None = None,
    widened: Collection[str] = (),
) -> list[tuple[TermKnowledge, TermRef]]:
    """The default filters a question is still read with: those its words lift on none of
    their columns (another value, all of them, the default turned away) and, of a
    `spec`, that it lifts on none of the tables it reads (_decided: another value in its
    conditions, a breakdown by the column). A default lifted never decides anything for
    the question (which table holds its value)."""
    defaults = default_filters(snapshot)
    used = spec.used_terms if spec is not None else []
    lifted = {
        term.term
        for term, ref in defaults
        if _named_other(snapshot, term, ref, question, used, spec)
    }
    if spec is not None:
        decided = _decided(snapshot, spec, question, widened)
        lifted |= {term.term for term, _, holds in decided if not holds}
    return [(term, ref) for term, ref in defaults if term.term not in lifted]


def with_default_filters(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str | None = None,
    widened: Collection[str] = (),
) -> QuerySpec:
    """`spec` with each default filter's condition added on the tables it refers to that
    the spec reads, for a question naming no value of that column (the module's rule);
    the terms whose condition it holds in `defaulted`. A spec naming none is as it was;
    what it lifted, lifted_notes says. `widened`: _decided. One counted with a default its person
    may not read still is (query/withheld_defaults)."""
    from core.query.withheld_defaults import names

    applied: list[str] = []
    asked = spec
    for term, ref, holds in _decided(snapshot, asked, question or "", widened):
        if holds:
            spec = _placed(snapshot, spec, term, ref, asked)
            applied.append(term.term)
    # Only a term whose condition the spec holds is said to be applied: decided at its
    # places, placed at them, so a term noted is a term placed.
    placed = {
        term.term
        for term, _ in placed_refs(snapshot, spec.model_copy(update={"defaulted": applied}))
    }
    defaulted = [*(t for t in dict.fromkeys(applied) if t in placed), *names(spec)]
    if defaulted == spec.defaulted:
        return spec
    return spec.model_copy(update={"defaulted": defaulted})


def defaulted_by(snapshot: KnowledgeSnapshot, spec: QuerySpec, condition: Condition) -> str | None:
    """The default term whose condition `condition` is (one with_default_filters added:
    a term of spec.defaulted, its refer's column held to its values), else None."""
    for term, ref in default_filters(snapshot):
        if (
            term.term in spec.defaulted
            and (ref.table, ref.column) == (condition.table, condition.column)
            and _own(condition, ref)
        ):
            return term.term
    return None


def _column_named(snapshot: KnowledgeSnapshot, ref: TermRef) -> str:
    table = snapshot.table(ref.table or "")
    column = next((c for c in table.columns if c.name == ref.column), None)
    label = column.label if column and column.label else ref.column or ""
    return f"{note_names(snapshot).get(table.id, table.name)}.{label}"


def default_filter_notes(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, code: str = "scope.default_filter"
) -> list[Note]:
    """What an answer of `spec` says of the default filters it was counted with: each
    term's column and values, on the tables it read (scope.default_filter); `code`
    scope.default_filter_unapplied: of a spec the plan could not count with them, what
    was not applied. Of one the person may not read, only that there is one
    (query/withheld_defaults)."""
    from core.query import withheld_defaults

    if not spec.defaulted:
        return []
    of_theirs = {
        "scope.default_filter": withheld_defaults.APPLIED,
        "scope.default_filter_unreached": withheld_defaults.UNREACHED,
    }.get(code, withheld_defaults.UNAPPLIED)
    return [
        *_noted(snapshot, placed_refs(snapshot, spec), code),
        *withheld_defaults.notes(spec, of_theirs),
    ]


def _noted(
    snapshot: KnowledgeSnapshot, filters: list[tuple[TermKnowledge, TermRef]], code: str
) -> list[Note]:
    said: list[Note] = []
    for term, ref in filters:
        found = note(
            code, term=term.term, column=_column_named(snapshot, ref), values=", ".join(ref.values)
        )
        if found not in said:
            said.append(found)
    return said


def left_behind_notes(
    snapshot: KnowledgeSnapshot, edited: QuerySpec, spec: QuerySpec, question: str
) -> list[Note]:
    """What an answer of `spec` says of each default filter the answer it edits was counted with
    and it is not (left_behind): that it was not applied."""
    return _noted(snapshot, left_behind(snapshot, edited, spec, question), DEFAULT_UNAPPLIED)


def _scope_said(snapshot: KnowledgeSnapshot, term: TermKnowledge, ref: TermRef) -> dict[str, Any]:
    """A default filter as the reviewer is told it: its column by its table's id, as the
    reading writes it, and by the name SQL writes (`in_sql`) where the id is not that name."""
    column = f"{ref.table}.{ref.column}"
    said = {"term": term.term, "column": column, "values": list(ref.values)}
    table = next((t for t in snapshot.tables if t.id == ref.table), None)
    in_sql = column if table is None else f"{table.database}.{table.name}.{ref.column}"
    return said if in_sql.casefold() == column.casefold() else said | {"in_sql": in_sql}


def spec_scope(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[dict[str, Any]]:
    """The default filters `spec` was counted with (its defaulted terms, on the tables it
    reads), as the reviewer is told them: the asker's scope, not a condition it added."""
    return [_scope_said(snapshot, term, ref) for term, ref in placed_refs(snapshot, spec)]


def sql_scope(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: set[str],
    sql: str,
    used_terms: list[str] | None = None,
) -> list[dict[str, Any]]:
    """The default filters SQL a path wrote holds (unapplied_notes' held), as spec_scope."""
    return [
        _scope_said(snapshot, term, ref)
        for term, ref, read in _judged(snapshot, question, tables, sql, used_terms)
        if read == "held"
    ]


def uncovered_reads(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str | None,
    widened: Collection[str] = (),
) -> list[tuple[TermKnowledge, TermRef]]:
    """Each default filter the question keeps that does not reach a table the spec reads,
    though the table holds the term's kind of column (uncovered), the spec holding none of
    that table's roles of it: the asker's scope unknown there. Asked before anything is
    counted (scope_choice.uncovered_choice), never counted over every customer instead
    (the uploads' figures every customer's, said beside them)."""
    defaults = kept_defaults(snapshot, question or "", spec, widened)
    kept = {term.term: term for term, _ in defaults}
    read = _reads(snapshot, spec)
    return [
        (term, r)
        for term in kept.values()
        for r in uncovered(snapshot, term)
        if r.table in read
        and not _held_to(snapshot, spec, term, r)
        and not _role_held(snapshot, spec, r)
    ]


def uncovered_tables(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: set[str],
    used_terms: list[str] | None = None,
) -> list[tuple[TermKnowledge, TermRef]]:
    """uncovered_reads of SQL a path wrote: the tables it reads that a default filter the
    question keeps does not reach, though they hold its kind of column (an SQL path counts
    them unscoped, so its answer is not kept: answer.py)."""
    used = QuerySpec(answerable=True, used_terms=list(used_terms or []))
    kept = {term.term: term for term, _ in kept_defaults(snapshot, question, used)}
    return [
        (term, r) for term in kept.values() for r in uncovered(snapshot, term) if r.table in tables
    ]


def uncovered_reason(
    snapshot: KnowledgeSnapshot, unreached: list[tuple[TermKnowledge, TermRef]]
) -> str:
    """Why an answer reading `unreached` (uncovered_tables) is not kept, in the reader's words."""
    shown = note_names(snapshot)
    term = unreached[0][0]
    tables = ", ".join(dict.fromkeys(shown.get(r.table or "", r.table or "") for _, r in unreached))
    return (
        f"기본 범위 '{term.term}'을(를) {tables}에 어느 컬럼으로 적용할지 정해지지 않아, "
        "전체 행으로 센 답은 쓰지 않았습니다."
    )


def _held_to(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, term: TermKnowledge, ref: TermRef
) -> bool:
    """Whether `spec` already counts `ref`'s table held to the term's values (R review side
    finding 1): a condition of its own on that column, or on a column of the term's kind
    (one it names, or another it does not reach) of a table the table is joined to, holding
    the column to some of the term's values and no other."""
    from core.query.kept_conditions import _reaches

    values = set(ref.values)
    kinds = {(r.table, r.column) for r in [*term.refers, *uncovered(snapshot, term)]}
    for c in _conditions(spec):
        if c.op not in ("=", "in") or not set(_values(c)) or not set(_values(c)) <= values:
            continue
        if (c.table, c.column) == (ref.table, ref.column):
            return True
        if (c.table, c.column) in kinds and _reaches(snapshot, ref.table or "", c.table):
            return True
    return False


def lifted_notes(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str | None,
    widened: Collection[str] = (),
) -> list[Note]:
    """What an answer of `spec` (as the model wrote it, before with_default_filters) says
    of each default filter on a table it reads that it was not counted with: the question
    named another value or all of them, or broke the figures down by the column
    (scope.default_filter_lifted). A lift is never silent."""
    decided = _decided(snapshot, spec, question or "", widened)
    lifted = [(term, ref) for term, ref, holds in decided if not holds]
    return _noted(snapshot, lifted, "scope.default_filter_lifted")


def _aggregates(select: exp.Expression | None) -> bool:
    """Whether a SELECT computes figures (an aggregate among its own columns)."""
    if not isinstance(select, exp.Select):
        return False
    return any(
        agg.find_ancestor(exp.Select) is select
        for projection in select.expressions
        for agg in projection.find_all(exp.AggFunc)
    )


def _sql_held(
    sql: str, column: str, tables: set[str]
) -> tuple[set[tuple[str, ...]], list[list[str]], bool]:
    """How the SQL reads a column of that name: the value lists every row it reads of
    `tables` (physical database.table names, lower case) passes a condition holding the
    column to (_every_row), the value lists it is held to anywhere (= or IN of literals,
    never turned by a NOT), and whether it reads the column any other way in a condition
    or a grouping (a value turned by a NOT, a range, a breakdown; a join on it, a test of
    its nulls, or a count of the rows that have one holds no value and reads none other)."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        return set(), [], True  # not read: nothing said of it
    named: list[list[str]] = []
    other = False
    for found in tree.find_all(exp.Column):
        if found.name != column:
            continue
        if (group := found.find_ancestor(exp.Group)) is not None:
            # A grouping that computes figures breaks them down by the column; one that
            # only lists rows (no aggregate) shows it, as a column selected.
            other = other or _aggregates(group.parent)
            continue
        predicate = _compared(found)
        if predicate is None:
            continue  # only shown or counted, never conditioned on
        if isinstance(predicate, exp.Is) or _not_blank(predicate):
            continue  # null or not: no value held, none other read
        if _matches_rows(predicate, found):
            continue  # a join's keys: the rows of every value still counted
        held = _value_list(predicate)
        if held is not None and not _turned(predicate):
            named.append(held)
        else:
            other = True
    return _every_row(tree, column, tables), named, other


def _compared(column: exp.Column) -> exp.Expr | None:
    """The comparison a column's values decide, the nearest above it; None where they decide
    none. EXISTS asks whether there is a row, whatever its SELECT shows, and a COUNT how many
    have a value, whichever it is: read as the asker's choice of a value, each let the rows a
    default leaves out be counted, unsaid to who may not read it (2026-12-30). A number of
    different values is of the values. What a table in FROM shows is compared where it is
    named there; what a subquery gives, by what the subquery stands beside."""
    at: exp.Expr = column
    nearest: exp.Expr | None = None
    while (above := at.parent) is not None:
        if isinstance(above, exp.Select | exp.SetOperation):
            shown = at.arg_key == "expressions" or isinstance(above, exp.SetOperation)
            if shown and isinstance(above.parent, exp.Exists):
                return None
            if nearest is not None or not shown:
                return nearest
        elif nearest is None:
            if isinstance(above, exp.From | exp.Join | exp.CTE | exp.Order):
                return None
            if isinstance(above, exp.Count | exp.ArraySize) and not _of_different(column):
                return None
            if isinstance(above, exp.Predicate) and not isinstance(above, exp.SubqueryPredicate):
                nearest = above
        at = above
    return nearest


def _of_different(column: exp.Column) -> bool:
    """Whether what a column stands in counts its different values, not the rows that have one."""
    return isinstance(column.find_ancestor(exp.Distinct, exp.Query), exp.Distinct)


def _not_blank(predicate: exp.Expr) -> bool:
    """Whether a comparison asks only that a text is not the empty one, as IS NOT NULL asks."""
    return isinstance(predicate, exp.NEQ) and set(_own_literals(predicate)) == {""}


def _matches_rows(predicate: exp.Expr, column: exp.Column) -> bool:
    """Whether a comparison only matches the rows of two tables by a value of each, as the keys
    of a join do: a column to another, or to what a subquery gives. A subquery with a condition
    of its own, not of the rows it is read beside alone, chooses among this column's values
    (the regions a manager has): matched to it, or to none it gives, the column is read another
    way. The one the subquery gives is not: its rows are matched, whichever they are."""
    if isinstance(predicate, exp.In):
        sides = [predicate.this, predicate.args.get("query")]
    elif isinstance(predicate, exp.EQ | exp.NullSafeEQ):
        sides = [predicate.left, predicate.right]
    else:
        return False
    if any(side is None or side.find(exp.Column) is None for side in sides):
        return False
    if any(_own_literals(predicate)):
        return False
    if column.parent_select is not predicate.parent_select:
        return True
    asked = [part for side in sides for kept in side.find_all(exp.Where, exp.Having)
             for part in _conjuncts(kept.this)]  # fmt: skip
    return not _turned(predicate) and all(
        isinstance(part, exp.EQ)
        and isinstance(part.left, exp.Column)
        and isinstance(part.right, exp.Column)
        for part in asked
    )


def _own_literals(predicate: exp.Expr) -> list[str]:
    """The literals a comparison itself writes, none of a subquery in it."""
    within = predicate.parent_select
    return [lit.this for lit in predicate.find_all(exp.Literal) if lit.parent_select is within]


def _value_list(predicate: exp.Expr) -> list[str] | None:
    """The values (sorted) an = or IN of literals holds its column to, else None."""
    if not isinstance(predicate, exp.EQ | exp.In):
        return None
    return sorted(_own_literals(predicate)) or None


def _turned(predicate: exp.Expr) -> bool:
    """Whether a NOT turns the predicate, however far above it within its condition."""
    turned = predicate.find_ancestor(exp.Not, exp.Query)
    return isinstance(turned, exp.Not)


def _conjuncts(condition: exp.Expr | None) -> list[exp.Expr]:
    """The parts of a condition every row it passes passes: its top-level ANDs only (a part
    under an OR, a NOT or a CASE holds only some rows)."""
    if condition is None:
        return []
    if isinstance(condition, exp.Paren):
        return _conjuncts(condition.this)
    if isinstance(condition, exp.And):
        return [*_conjuncts(condition.left), *_conjuncts(condition.right)]
    return [condition]


def _holds_of(condition: exp.Expr | None, column: str) -> set[tuple[str, ...]]:
    """The value lists a condition holds every row it passes to, on a column of that name."""
    held = set()
    for part in _conjuncts(condition):
        if not isinstance(part, exp.EQ | exp.In):
            continue
        sides = [part.this] if isinstance(part, exp.In) else [part.left, part.right]
        if not any(isinstance(s, exp.Column) and s.name == column for s in sides):
            continue
        if (values := _value_list(part)) is not None:
            held.add(tuple(values))
    return held


def _every_row(tree: exp.Expr, column: str, tables: set[str]) -> set[tuple[str, ...]]:
    """The value lists (sorted) every row the SQL reads of `tables` passes a condition holding the
    column to (an equality inside an OR would count another customer's rows as held). A condition
    holds every row only as a top-level AND of the WHERE of the scope reading the table or of a
    scope its rows reach the answer through (a derived table, a CTE it names, a UNION branch: each
    branch held), or of an inner join's ON there; never an outer join's ON, nor a scope reading it
    apart (a subquery in a condition or a column holds only its own rows). Each read of the table is
    held so, by the same values; with no read of `tables` found, each read of a table."""
    ctes = {cte.alias_or_name.lower(): cte.this for cte in tree.find_all(exp.CTE)}
    reads: list[set[tuple[str, ...]]] = []
    every: list[set[tuple[str, ...]]] = []

    def visit(node: exp.Expr, inherited: set[tuple[str, ...]], depth: int) -> None:
        if depth > 32:  # a CTE naming itself: read no further
            return
        if isinstance(node, exp.Subquery):
            visit(node.this, inherited, depth + 1)
            return
        if isinstance(node, exp.SetOperation):
            visit(node.left, inherited, depth + 1)
            visit(node.right, inherited, depth + 1)
            return
        if not isinstance(node, exp.Select):
            return
        where = node.args.get("where")
        own = set(inherited) | _holds_of(where.this if where else None, column)
        joins = node.args.get("joins") or []
        for join in joins:
            if not join.args.get("side"):  # inner or cross: its ON holds every row
                own |= _holds_of(join.args.get("on"), column)
        start = node.args.get("from_")
        sources = [start.this] if start else []
        sources += [join.this for join in joins]
        for source in sources:
            if isinstance(source, exp.Table) and not source.db and source.name.lower() in ctes:
                visit(ctes[source.name.lower()], own, depth + 1)
                continue
            if isinstance(source, exp.Table):
                every.append(own)
                if f"{source.db}.{source.name}".lower() in tables:
                    reads.append(own)
                continue
            visit(source, own, depth + 1)
        # A scope reading rows apart (a subquery in a column, a condition, an ORDER BY):
        # its rows are held by its own conditions only.
        for key, value in node.args.items():
            if key in ("from_", "joins", "with_"):
                continue
            for child in value if isinstance(value, list) else [value]:
                if not isinstance(child, exp.Expr):
                    continue
                for inner in child.find_all(exp.Query):
                    if _query_parent(inner) is node:
                        visit(inner, set(), depth + 1)

    visit(tree, set(), 0)
    counted = reads or every
    return set.intersection(*counted) if counted else set()


def _query_parent(query: exp.Expr) -> exp.Expr | None:
    """The query a query stands in (the nearest Select or set operation above it)."""
    above = query.parent
    while above is not None and not isinstance(above, exp.Query):
        above = above.parent
    return above


def _judged(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: set[str],
    sql: str,
    used_terms: list[str] | None,
) -> list[tuple[TermKnowledge, TermRef, str]]:
    """Each default filter on a table `tables` holds, and how `sql` read its column:
    "held" to its values, "unapplied" (never conditioned, for a question naming no value
    of it), or "lifted" (the question named another value or all of them, or the SQL
    reads the column some other way: another value, a breakdown, a NOT)."""
    judged = []
    physical: dict[str, set[str]] = {}
    for name, logical in physical_ids(snapshot).items():
        physical.setdefault(logical, set()).add(name)
    for term, ref in default_filters(snapshot):
        if ref.table not in tables:
            continue
        if _named_other(snapshot, term, ref, question or "", list(used_terms or [])):
            judged.append((term, ref, "lifted"))
            continue
        held, named, other = _sql_held(sql, ref.column or "", physical.get(ref.table or "", set()))
        values = sorted(ref.values)
        if tuple(values) in held:
            judged.append((term, ref, "held"))
        elif not other and all(found == values for found in named):
            # Never conditioned, or held to its values only under an OR, a CASE or an
            # outer join's ON (some rows only): the default was not applied.
            judged.append((term, ref, "unapplied"))
        else:
            judged.append((term, ref, "lifted"))
    # A term lifted on one of its columns is lifted on all (_per_term).
    lifted = {term.term for term, _, read in judged if read == "lifted"}
    return [(t, r, "lifted" if t.term in lifted else read) for t, r, read in judged]


def unapplied_defaults(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: set[str],
    sql: str,
    used_terms: list[str] | None = None,
) -> list[tuple[TermKnowledge, TermRef]]:
    """The default filters SQL a path wrote leaves out (unapplied_notes' unapplied): on a
    table it reads, for a question naming no value, its column never conditioned."""
    return [
        (t, r)
        for t, r, read in _judged(snapshot, question, tables, sql, used_terms)
        if read == "unapplied"
    ]


def held_defaults(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: set[str],
    sql: str,
    used_terms: list[str] | None = None,
) -> list[tuple[TermKnowledge, TermRef]]:
    """The default filters SQL a path wrote holds (sql_scope's), each with its refer."""
    return [
        (t, r)
        for t, r, read in _judged(snapshot, question, tables, sql, used_terms)
        if read == "held"
    ]


def without_default(spec: QuerySpec, term: TermKnowledge) -> QuerySpec:
    """`spec` without the conditions holding a column of `term` to its values, wherever
    with_default_filters placed them (the spec's, its figures', its inner query's, those of rows
    elsewhere, of a during or of what its rows are near): the spec as its question reads with that
    default lifted."""
    refs = [r for r in term.refers if r.table and r.column and r.values]

    def own(condition: dict[str, Any]) -> bool:
        # A default is placed as a condition of its own, never inside a tree.
        found = _WRITTEN.validate_python(condition)
        if not isinstance(found, Condition):
            return False
        return any(
            (found.table, found.column) == (r.table, r.column) and _own(found, r) for r in refs
        )

    def strip(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                k: [strip(c) for c in v if not own(c)]
                if k == "filters" and isinstance(v, list)
                else strip(v)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [strip(v) for v in value]
        return value

    written = strip(json.loads(spec.model_dump_json()))
    written["defaulted"] = [t for t in spec.defaulted if t != term.term]
    return QuerySpec.model_validate(written)


def sql_without_defaults(sql: str, held: list[tuple[TermKnowledge, TermRef]]) -> str | None:
    """`sql` with each condition holding a column of `held` to its values taken off where
    it holds every row (a top-level AND of a WHERE or of an inner join's ON: what
    _every_row reads as held), each replaced by TRUE; every other condition as written.
    None: not one query, or no such condition found."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        return None
    lifted = False
    for select in list(tree.find_all(exp.Select)):
        where = select.args.get("where")
        held_by = [where.this] if where is not None else []
        held_by += [
            j.args.get("on") for j in select.args.get("joins") or [] if not j.args.get("side")
        ]
        for condition in held_by:
            for part in _conjuncts(condition):
                if not isinstance(part, exp.EQ | exp.In) or (values := _value_list(part)) is None:
                    continue
                sides = [part.this] if isinstance(part, exp.In) else [part.left, part.right]
                if any(
                    isinstance(side, exp.Column)
                    and side.name == ref.column
                    and values == sorted(ref.values)
                    for side in sides
                    for _, ref in held
                ):
                    part.replace(exp.true())
                    lifted = True
    return tree.sql(dialect="trino") if lifted else None


def required_conditions(
    snapshot: KnowledgeSnapshot, missed: list[tuple[TermKnowledge, TermRef]]
) -> str:
    """What SQL leaving out `missed` must add, said to the model writing it again: each
    table's column held to the default's values, by the names its SQL reads."""
    physical = {logical: name for name, logical in physical_ids(snapshot).items()}
    said = []
    for term, ref in missed:
        values = ", ".join("'" + v.replace("'", "''") + "'" for v in ref.values)
        held = f"= {values}" if len(ref.values) == 1 else f"IN ({values})"
        said.append(
            f"{physical.get(ref.table or '', ref.table)}.{ref.column} {held} ('{term.term}')"
        )
    return (
        "[scope.default_filter] 질문이 이 값을 말하지 않아, 기본 필터로 정해 둔 조건을 그 "
        "테이블의 행을 세는 곳마다 걸어야 합니다: " + "; ".join(dict.fromkeys(said))
    )


def unapplied_notes(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: set[str],
    sql: str,
    used_terms: list[str] | None = None,
) -> list[Note]:
    """For an answer a path wrote its own SQL for (not rewritten here): on each table it
    read that a default filter refers to, for a question naming no value of the column,
    that the default held (scope.default_filter) when the SQL holds the column to its
    values, else that it was not applied (scope.default_filter_unapplied); of a question
    naming a value or all, or SQL reading the column some other way, that it was lifted
    (scope.default_filter_lifted), as the spec path says it (lifted_notes)."""
    codes = {
        "held": "scope.default_filter",
        "unapplied": "scope.default_filter_unapplied",
        "lifted": "scope.default_filter_lifted",
    }
    said: list[Note] = []
    for term, ref, read in _judged(snapshot, question, tables, sql, used_terms):
        found = note(
            codes[read],
            term=term.term,
            column=_column_named(snapshot, ref),
            values=", ".join(ref.values),
        )
        if found not in said:
            said.append(found)
    return said
