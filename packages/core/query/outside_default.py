"""Rows a person's default filter left out of an answer: counted, and asked back.

A person's default filter (default_filter.py) holds a question naming no customer to the asker's own
("우리 회사"). An answer that held it may say nothing only because what it looks for is another
customer's (a device's serial hash the person typed may belong to another customer: the answer held
to the asker's customer comes back empty, and would say only that no path answered within the
default). So an answer that held such a default and came back empty, or that looks one entity up by
a value naming it (a column of role identifier held to a value the question itself writes: an id, a
hash, a serial), has the same query counted once without that default (the answer path counts it:
the same runner, firewall, row rules, scan caps and billing). Rows there beyond the answer's are
asked back, as scope_choice asks: the default's reading against every one of its kind, each with its
count. None there: the answer as it is.

The pick is the conversation's: answering makes the asked word (the value looked up,
else the question itself) a term of the conversation meaning one of the two readings
written here (query/terms.term_from_option), so the question asked again with it reads
as picked (`picks`). "All" lifts that one default for the question, on every path
(`lifted`); what the person may read is never widened by it: the knowledge they read
with (their data access), the rows their rules leave out, and every other default stay.
Never asked when the question says the default's own word: the person named the scope.

Who the person said they are in the conversation ("I am <user>", "저는 <user>": query/asker.py) is
asked of the same way, whatever the answer holds: the user named may not be the default's (asked,
never widened silently; a self-declared identity grants nothing). Their words are the asked word
when no value is looked up, and the pick of them holds for the conversation's later questions
(`picks`), the agent's calculation leaving the words out or not.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot, TermKnowledge, TermRef
from core.query.asked_words import asked as asked_sentence
from core.query.asker import asker
from core.query.default_filter import _conditions, default_filters
from core.query.default_reading import (
    Decision,
    Reading,
    applying,
    approved,
    current_scope,
    decision,
    default_kinds,
    scope_kind,
    word_said,
)
from core.query.default_reading import meanings as default_meanings
from core.query.notes import Note, note
from core.query.spec import Clarification, Option, OutsideAsk, QuerySpec

# Why an answer was asked back instead (its fall-through's kind).
OUTSIDE = "scope.default_filter_outside"
# The shortest value read as naming one entity: a shorter one is a word, not an id.
_SHORTEST = 4
# The longest question kept as the asked word, when no value is looked up.
_WORD = 200


@dataclass(frozen=True)
class Outside:
    """An answer's default that rows may lie outside of: the term, the refer its query
    held, the word of its column's kind ("고객사"), the value looked up as the question
    writes it ("" when none is), and how the same query without it is counted (a row
    count, or the one figure of a query of one row; None: not counted)."""

    term: TermKnowledge
    ref: TermRef
    kind: str
    lookup: str
    count: Callable[[], int | str | None]
    # The same lookup in each other copy of the looked-up table (copies_of), within the
    # default: where it finds the value (`Copy`); none: no copy, or not a lookup.
    copies: Callable[[], list[Copy]] = lambda: []


@dataclass(frozen=True)
class Copy:
    """Another copy of a looked-up table (a family member: one region's table of the
    same columns) and how many rows of the value the lookup finds there within the
    default; `read`: the lookup's rows there, as an answer is updated with them (its
    sql, columns, column_types, rows), None when they cannot be read."""

    table: str
    found: int
    read: Callable[[], dict[str, Any] | None]


def copies_of(snapshot: KnowledgeSnapshot, table: str, term: TermKnowledge) -> list[str]:
    """The other copies of `table` the lookup reads within the default too: the members
    of its family (labels.table_families: tables alike in their columns) that `term`
    refers to (its default holds on each)."""
    from core.knowledge.labels import table_families

    held = {r.table for r in term.refers if r.table and r.column and r.values}
    for family in table_families(snapshot.tables):
        ids = [t.id for t in family]
        if table in ids:
            return [i for i in ids if i != table and i in held]
    return []


def scope_defaults(
    snapshot: KnowledgeSnapshot, held: list[tuple[TermKnowledge, TermRef]]
) -> list[tuple[TermKnowledge, TermRef, str]]:
    """Of the defaults an answer held, those holding whose rows they are, with their kind."""
    found = []
    for term, ref in held:
        kind = scope_kind(snapshot, ref)
        if kind is not None:
            found.append((term, ref, kind))
    return found


def _values(term: TermKnowledge) -> str:
    return ", ".join(sorted({v for r in term.refers for v in r.values}))


def meanings(word: str, term: TermKnowledge, kind: str) -> dict[Reading, str]:
    """What each reading makes the asked word mean, as the conversation keeps it."""
    return default_meanings(word, term, kind, "rows")


def outside_asked(clarification: Clarification | dict[str, Any] | None) -> tuple[str, list[str]]:
    """The asked word and the default's values of a question back this module wrote
    (asked_back: its `outside`, read as carried, a result's view too); ("", []) when it
    is not one."""
    if isinstance(clarification, Clarification):
        clarification = clarification.model_dump(mode="json")
    if not isinstance(clarification, dict):
        return "", []
    try:
        outside = OutsideAsk.model_validate(clarification.get("outside"))
    except ValueError:
        return "", []
    word = clarification.get("term")
    return (word, list(outside.values)) if isinstance(word, str) and word else ("", [])


def read_values(sql: str) -> set[str]:
    """The text values SQL compares a column with (=, IN, LIKE without its %)."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        return set()
    return {
        literal.this.strip("%")
        for predicate in tree.find_all(exp.EQ, exp.In, exp.Like, exp.ILike)
        for literal in predicate.find_all(exp.Literal)
        if literal.is_string and len(literal.this.strip("%")) >= _SHORTEST
    }


def selections(snapshot: KnowledgeSnapshot, question: str) -> dict[str, Decision]:
    """Saved decisions of this question's word or exact asked identity, by current default."""
    found: dict[str, Decision] = {}
    defaults = default_kinds(snapshot)
    for taught in snapshot.terms:
        if not taught.source.startswith("conversation:") or not word_said(
            taught.term, question, asker()
        ):
            continue
        for term, kind in defaults:
            chosen = decision(snapshot, taught, term, kind, "rows", question=question)
            if chosen is not None:
                found[term.term] = chosen
    return found


def picks(snapshot: KnowledgeSnapshot, question: str) -> dict[str, Reading]:
    """The selected reading of each default, independent of which host path asked it."""
    return {name: chosen.choice for name, chosen in selections(snapshot, question).items()}


def _lifted(
    snapshot: KnowledgeSnapshot, choices: dict[str, Decision]
) -> tuple[KnowledgeSnapshot, list[Note]]:
    """Lift only explicitly selected defaults, retaining every other rule and scope."""
    every = {name: chosen for name, chosen in choices.items() if chosen.choice == "all"}
    if not every:
        return snapshot, []
    terms = [
        t.model_copy(update={"default_filter": False}) if t.term in every else t
        for t in snapshot.terms
    ]
    said = [
        note(
            "scope.default_filter_picked_all"
            if every[t.term].form == "criteria"
            else "scope.default_filter_chosen_all",
            term=t.term,
            values=_values(t),
            **({"asked_as": every[t.term].word} if every[t.term].form == "criteria" else {}),
        )
        for t in snapshot.terms
        if t.term in every
    ]
    return snapshot.model_copy(update={"terms": terms}), said


def lifted(snapshot: KnowledgeSnapshot, question: str) -> tuple[KnowledgeSnapshot, list[Note]]:
    """The current question's selected view, without changing execution context."""
    return _lifted(snapshot, selections(snapshot, question))


@contextmanager
def lifting(
    snapshot: KnowledgeSnapshot, question: str
) -> Iterator[tuple[KnowledgeSnapshot, list[Note]]]:
    """Use the selected view while preserving the original order of default decisions."""
    choices = selections(snapshot, question)
    with applying(snapshot, question, choices):
        yield _lifted(snapshot, choices)


def without_term(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> KnowledgeSnapshot:
    """The knowledge with `term` no longer a default: what the same query is counted
    with outside it."""
    return snapshot.model_copy(
        update={
            "terms": [
                t.model_copy(update={"default_filter": False}) if t.term == term.term else t
                for t in snapshot.terms
            ]
        }
    )


def said_value(value: str, question: str) -> str:
    """The value as the question writes it ("AbC42xyz" of 'AbC42xyz%' for a question
    writing "AbC42xyz…"), "" when it does not, or is too short to name one thing."""
    bare = value.strip().strip("%").strip()
    bare = bare.rstrip("…").rstrip(".").strip()
    if len(bare) < _SHORTEST or "%" in bare:
        return ""
    at = question.casefold().find(bare.casefold())
    return question[at : at + len(bare)] if at >= 0 else ""


def _id_shaped(value: str) -> bool:
    """Whether a value written alone names one thing whatever its column's role: one
    word of six characters or more holding a digit beside letters or separators
    ("license-name-0002", "SN-0042"), never a word, a number or a short code."""
    return (
        len(value) >= 6
        and not any(ch.isspace() for ch in value)
        and any(ch.isdigit() for ch in value)
        and not value.replace(".", "").replace(",", "").isdigit()
    )


def _lookup_columns(snapshot: KnowledgeSnapshot, tables: set[str]) -> dict[tuple[str, str], bool]:
    """The columns of `tables` no default filter holds, each with whether it is an
    identifier (any value of it names one thing) or not (only an id-shaped one does)."""
    defaults = {(r.table, r.column) for _, r in default_filters(snapshot)}
    return {
        (t.id, c.name): c.role == "identifier"
        for t in snapshot.tables
        if t.id in tables
        for c in t.columns
        if (t.id, c.name) not in defaults
    }


def _looked_up(value: str, question: str, identifier: bool) -> str:
    said = said_value(value, question)
    return said if said and (identifier or _id_shaped(said)) else ""


def spec_lookup(snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str) -> str:
    """The value a spec looks one entity up by, as the question writes it: a condition
    holding a column (not a default's) to it, an identifier's or a value naming one
    thing by its shape (license-name-0002 of a name column); "" when none does."""
    return spec_lookup_at(snapshot, spec, question)[0]


def spec_lookup_at(snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str) -> tuple[str, str]:
    """The value a spec looks one entity up by (spec_lookup) and the table it reads it
    in; ("", "") when none."""
    columns = _lookup_columns(snapshot, {c.table for c in _conditions(spec)})
    for c in _conditions(spec):
        if (c.table, c.column) not in columns or c.op not in ("=", "in", "like"):
            continue
        for value in c.value if isinstance(c.value, list) else [c.value]:
            if said := _looked_up(str(value), question, columns[(c.table, c.column)]):
                return said, c.table
    return "", ""


def sql_lookup(snapshot: KnowledgeSnapshot, sql: str, tables: set[str], question: str) -> str:
    """The value SQL a path wrote looks one entity up by, as the question writes it: an
    equality, IN or LIKE of a column of a table it reads (not a default's) with it, as
    spec_lookup reads one; "" when none does."""
    columns: dict[str, bool] = {}
    for (_, name), identifier in _lookup_columns(snapshot, tables).items():
        columns[name.lower()] = columns.get(name.lower(), False) or identifier
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        return ""
    for predicate in tree.find_all(exp.EQ, exp.In, exp.Like, exp.ILike):
        read = [c.name.lower() for c in predicate.find_all(exp.Column) if c.name.lower() in columns]
        if not read:
            continue
        identifier = any(columns[name] for name in read)
        for literal in predicate.find_all(exp.Literal):
            if literal.is_string and (said := _looked_up(literal.this, question, identifier)):
                return said
    return ""


def moved_sql(sql: str, old: str, new: str) -> str | None:
    """`sql` reading table `new` ("database.name") wherever it read `old`, every other
    part as written; None when it reads no `old`, or is not one query."""
    if not old or not new or "." not in new:
        return None
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        return None
    database, name = new.split(".", 1)
    moved = False
    for table in tree.find_all(exp.Table):
        if f"{table.db}.{table.name}".lower() == old.lower():
            table.set("db", exp.to_identifier(database))
            table.set("this", exp.to_identifier(name))
            moved = True
    return tree.sql(dialect="trino") if moved else None


def one_figure(sql: str) -> bool:
    """Whether `sql` returns one row of figures: a SELECT aggregating with no GROUP BY."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        return False
    if not isinstance(tree, exp.Select) or tree.args.get("group") is not None:
        return False
    return any(
        agg.find_ancestor(exp.Select) is tree
        for projection in tree.expressions
        for agg in projection.find_all(exp.AggFunc)
    )


def asks(snapshot: KnowledgeSnapshot, outside: Outside, question: str) -> bool:
    """Whether the answer may be asked back of rows outside its default at all: not when
    the question says the default's own word or value (its customer's id: whose rows
    they are is said), nor once the person picked a reading."""
    if current_scope(snapshot, outside.term, question) == "own":
        return False
    if approved(snapshot, outside.term, outside.ref, outside.kind, question):
        return False
    return outside.term.term not in picks(snapshot, question)


def _shown(found: int | str | None, language: str) -> str:
    if isinstance(found, int):
        return asked_sentence("rows", options="", count=f"{found:,}", language=language)
    if found in (None, ""):
        return asked_sentence("no_rows", options="", language=language)
    return str(found)


def asked_back(
    outside: Outside, question: str, inside: int | str | None, every: int | str | None
) -> Clarification:
    """The question back: the default's reading against every one of its kind, each with
    what it counts (scope_choice's labels), meaning one of `meanings`."""
    from core.query.asked_words import READER

    word = outside.lookup or asker() or " ".join(question.split())[:_WORD]
    language = READER.get()
    values = _values(outside.term)
    labels: dict[Reading, str] = {
        "ours": asked_sentence(
            "default_scope_option", options="", word=outside.term.term, values=values
        ),
        "all": asked_sentence("all_scope_option", options="", word=outside.kind).replace("  ", " "),
    }
    counts: dict[Reading, str] = {"ours": _shown(inside, language), "all": _shown(every, language)}
    kept = meanings(word, outside.term, outside.kind)
    options = [
        Option(label=labels[r], description=f"{labels[r]}: {counts[r]}", meaning=kept[r])
        for r in ("ours", "all")
    ]
    return Clarification(
        kind="choice",
        term=word,
        outside=OutsideAsk(
            values=sorted({v for r in outside.term.refers for v in r.values}), language=language
        ),
        question=asked_sentence(
            "default_scope",
            options=", ".join(o.label for o in options),
            term=outside.term.term,
            values=values,
            whose=outside.kind,
            ours=counts["ours"],
            every=counts["all"],
        ),
        options=options,
    )
