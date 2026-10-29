"""Rows a person's default filter left out of an answer: counted, and asked back.

A person's default filter (default_filter.py) holds a question naming no customer to the
asker's own ("우리 회사"). An answer that held it may say nothing only because what it
looks for is another customer's (2026-10-28: a device's serial hash the person typed
belonged to one other customer; the answer held to the asker's customer came back
empty, and said only that no path answered within the default). So an answer that held
such a default and came back empty, or that looks one entity up by a value naming it
(a column of role identifier held to a value the question itself writes: an id, a hash,
a serial), has the same query counted once without that default (the answer path
counts it: the same runner, firewall, row rules, scan caps and billing). Rows there
beyond the answer's are asked back, as scope_choice asks: the default's reading against
every one of its kind, each with its count. None there: the answer as it is.

The pick is the conversation's: answering makes the asked word (the value looked up,
else the question itself) a term of the conversation meaning one of the two readings
written here (query/terms.term_from_option), so the question asked again with it reads
as picked (`picks`). "All" lifts that one default for the question, on every path
(`lifted`); what the person may read is never widened by it: the knowledge they read
with (their data access), the rows their rules leave out, and every other default stay.
Never asked when the question says the default's own word: the person named the scope.

Who the person said they are in the conversation ("I am <user>", "저는 <user>":
query/asker.py) is asked of the same way, whatever the answer holds: the user named may
not be the default's (ruling No 16: asked, never widened silently; a self-declared
identity grants nothing). Their words are the asked word when no value is looked up,
and the pick of them holds for the conversation's later questions (`picks`), the agent's
calculation leaving the words out or not.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import sqlglot
from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot, TermKnowledge, TermRef
from core.knowledge.semantics import _norm
from core.query.asked_words import asked as asked_sentence
from core.query.asker import asker
from core.query.default_filter import _conditions, _kinds, _said, default_filters, own_value_said
from core.query.notes import Note, note
from core.query.spec import Clarification, Option, QuerySpec

Reading = Literal["ours", "all"]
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


def scope_kind(snapshot: KnowledgeSnapshot, ref: TermRef) -> str | None:
    """The word of the column's kind when the default holds whose rows they are (an
    identifier column, or one bound to a concept: a customer id), else None: a default
    of another kind (a state read by default) is no asker's scope."""
    table = next((t for t in snapshot.tables if t.id == ref.table), None)
    column = next((c for c in table.columns if c.name == ref.column), None) if table else None
    if column is None:
        return None
    bound = any(
        b.table == ref.table and ref.column in b.columns
        for k in snapshot.concepts
        for b in k.bindings
    )
    if column.role != "identifier" and not bound:
        return None
    kinds = _kinds(snapshot, ref)
    return kinds[0] if kinds else ""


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
    values = _values(term)
    return {
        "ours": f"'{word}'은(는) 기본 필터 '{term.term}'({values})의 행에서 찾음",
        "all": (
            f"'{word}'은(는) 기본 필터 '{term.term}'를 걸지 않고 볼 수 있는 전체 {kind}의 "
            "행에서 찾음"
        ).replace("  ", " "),
    }


_OURS_MEANING = re.compile(
    r"^'(?P<word>.+)'은\(는\) 기본 필터 '(?P<term>.+)'\((?P<values>.*)\)의 행에서 찾음$"
)


def outside_word(options: list[str]) -> str:
    """The asked word of a question back this module wrote, read from its options'
    meanings (the default's reading first, as `asked_back` lists them); "" when the
    question back is not one of this module's."""
    return outside_asked(options)[0]


def outside_asked(options: list[str]) -> tuple[str, list[str]]:
    """The asked word and the default's values of a question back this module wrote
    (`outside_word`); ("", []) when it is not one."""
    found = _OURS_MEANING.match(options[0].strip()) if len(options) == 2 else None
    if not found:
        return "", []
    return found.group("word"), [v.strip() for v in found.group("values").split(",")]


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


def picks(snapshot: KnowledgeSnapshot, question: str) -> dict[str, Reading]:
    """Each default the conversation picked a reading of for this question: a term of the
    conversation whose word the question says (or who the person said they are: asker),
    meaning one of this module's readings."""
    asked = _norm(question)
    who = _norm(asker())
    found: dict[str, Reading] = {}
    defaults = [
        (term, kind)
        for term, ref in default_filters(snapshot)
        if (kind := scope_kind(snapshot, ref)) is not None
    ]
    for t in snapshot.terms:
        word = _norm(t.term)
        if not t.source.startswith("conversation:") or not word:
            continue
        if word not in asked and word != who:
            continue
        for term, kind in defaults:
            for reading, meaning in meanings(t.term, term, kind).items():
                if t.meaning.strip() == meaning:
                    found[term.term] = reading
    return found


def lifted(snapshot: KnowledgeSnapshot, question: str) -> tuple[KnowledgeSnapshot, list[Note]]:
    """The knowledge the question is read with on every path, each default the
    conversation picked every one of its kind for no longer a default (a term still),
    and what the answer says of it. Only that default: the person's knowledge (what they
    may read), their row rules and every other default are as they were."""
    every = {t for t, reading in picks(snapshot, question).items() if reading == "all"}
    if not every:
        return snapshot, []
    terms = [
        t.model_copy(update={"default_filter": False}) if t.term in every else t
        for t in snapshot.terms
    ]
    said = [
        note("scope.default_filter_chosen_all", term=t.term, values=_values(t))
        for t in snapshot.terms
        if t.term in every
    ]
    return snapshot.model_copy(update={"terms": terms}), said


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
    """The value as the question writes it ("B2taPjWC" of 'B2taPjWC%' for a question
    writing "B2taPjWC…"), "" when it does not, or is too short to name one thing."""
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
    if _said(outside.term, question.lower(), question) or own_value_said(outside.term, question):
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
        "ours": f"{outside.term.term}({values}) 기준",
        "all": f"전체 {outside.kind} 기준".replace("  ", " "),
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
