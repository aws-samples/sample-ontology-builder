"""A question naming no service is never answered from one service's tables picked
silently when another service holds the same thing apart.

The knowledge groups tables by service or group (source_context.terms.group_terms: a
term whose refers are tables alone, "AB", "cd-be"), and says which tables are rows of
one concept (Concept.bindings, identity: a device, a tenant, a licence). Two such tables
no service term holds together are twins: the same concept counted in two separate
populations, and a figure read from one is that service's figure only. Tables alike by
label or structure are alike_tables' (family_choice); these are the concept twins it
does not see: other names, other columns, another service.

The rule, decided after the spec is settled (service_choice) and again for every path's
answer from the tables its SQL read (service_gate):

- The question picks a service when its words name one (the service term, a synonym or
  the table's name), a term it says or its spec used refers to tables of one service
  only, a default term (default_scope, default_filter) does, the person picked one
  earlier in the conversation (`chosen`), or another table the answer read belongs to one
  service only and has no twin elsewhere (a campaign table only one service has).
- An answer reading twins of several services on purpose is left as it asks.
- A registry of every service's rows (every other service's twin joins it one to one,
  all its rows found there: _hub) read for a question naming none is the "every service"
  reading: answered, said (service.registry). It is never an option beside one service's
  own table.
- A question picking the service read is answered from it, nothing said.
- Only a service whose twin holds every column the answer reads of the table (by name,
  label, concept binding, labelled values, or a last name part alike: _carries) can
  answer; one lacking them is no option. When no other service can, the one read is
  answered, said (service.only). A service the question names is always an option.
- Otherwise, on the QuerySpec path, when every service has exactly one twin and the spec
  reads the same columns and metric from each (alike_tables._each_spec: no breakdown,
  condition or ranking on the table), every service's figure is answered side by side,
  labelled, never summed (service.each). Else, and on every other path, it is asked back,
  one option per service (or per service the question named, when it named another than
  the one read).

An agent turn's calculation is read with the person's own words (`person`): a service
the agent wrote into its question and the person never said picks nothing then, and is
said (service.assumed) for the turn's coverage check to ask for the others or ask back.
"""

import os
import re
from collections.abc import Iterator, Mapping, Sequence, Set
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any

from core.knowledge.concept_roles import role_of, scope_terms, service_groups
from core.knowledge.labels import name_words, note_names, table_families
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.knowledge.service_namesakes import registry_of
from core.query.alike_tables import EACH, _each_spec, _mentioned, _read
from core.query.asked_words import asked, listed
from core.query.notes import Note, note
from core.query.spec import (
    Clarification,
    Condition,
    ConditionTree,
    Option,
    QuerySpec,
    condition_columns,
    required,
)
from core.query.stated_scopes import every_service, left_out, read_with, service_named, stated

_person: ContextVar[str | None] = ContextVar("person_words", default=None)


@contextmanager
def asked_by_person(words: str | None) -> Iterator[None]:
    """The person's own words for an agent turn's calculation, while it is answered; None
    or "": the question is the person's own (no agent wrote it)."""
    token = _person.set(words or None)
    try:
        yield
    finally:
        _person.reset(token)


def person_words() -> str | None:
    return _person.get()


_told: ContextVar[tuple[str, ...]] = ContextVar("told_words", default=())


@contextmanager
def told_as(answered: Sequence[Mapping[str, str]] | None) -> Iterator[None]:
    """What the person said of a question's words when they were asked back (`answered`:
    each word with its meaning, as the writer reads them), while the question is answered.
    The question is recorded as first asked: a period they gave in a reply is in these alone
    ("how far back is recently?", "the past year")."""
    token = _told.set(tuple(word.get("meaning", "") for word in answered or ()))
    try:
        yield
    finally:
        _told.reset(token)


def told_words() -> tuple[str, ...]:
    return _told.get()


# A service choice's options are cheap, distinct and grounded (a table each): all are
# offered, up to this many, never cut at the default four.
SERVICE_OPTIONS = 12


@dataclass(frozen=True)
class Service:
    """Tables of one service, named by the term (or terms) grouping them. `termed`: the
    words of `words` that are its own service terms and their synonyms (not a table's name
    or a label's word): what names it surest (_picked)."""

    name: str
    words: tuple[str, ...]
    tables: frozenset[str]
    termed: tuple[str, ...] = ()


def _scope_terms(snapshot: KnowledgeSnapshot) -> list[TermKnowledge]:
    """Terms naming a set of tables and nothing in them: a service or group
    (concept_roles.scope_terms)."""
    return scope_terms(snapshot)


def table_service(snapshot: KnowledgeSnapshot, table_id: str) -> str | None:
    """The service or group term holding the table, the narrowest (fewest tables); None:
    in none."""
    holding = [t for t in _scope_terms(snapshot) if any(r.table == table_id for r in t.refers)]
    return min(holding, key=lambda t: len(t.refers)).term if holding else None


def service_names(snapshot: KnowledgeSnapshot, tables: Sequence[str]) -> list[str] | None:
    """What each table's service is called where tables are told apart by it: the broadest
    service or group term holding it and none of the others' tables, a person's or a
    document's name (JAI, JFM) before a grouping the source alone made (Common, which holds
    JC's and JME's tables both). None where one is of no such term."""
    from core.source_context.terms import GROUP_MEANING

    terms = _scope_terms(snapshot)
    names = []
    for table in tables:
        others = set(tables) - {table}
        holding = [
            t
            for t in terms
            if any(r.table == table for r in t.refers) and not others & {r.table for r in t.refers}
        ]
        if not holding:
            return None
        best = min(holding, key=lambda t: (t.meaning.startswith(GROUP_MEANING), -len(t.refers)))
        # A person's or a document's name holding it and others too says what it is of
        # ("JAI · jdai-be", JAI holding security-center's tables as well).
        broader = [
            t
            for t in terms
            if any(r.table == table for r in t.refers)
            and not t.meaning.startswith(GROUP_MEANING)
            and len(t.refers) > len(best.refers)
        ]
        of = max(broader, key=lambda t: len(t.refers)) if broader else None
        names.append(f"{of.term} · {best.term}" if of else best.term)
    return names


def named_scopes(snapshot: KnowledgeSnapshot, text: str) -> dict[str, set[str]]:
    """The service and group terms the text names as whole words (a term or a synonym),
    each with the tables it holds."""
    words = text.lower()
    return {
        t.term: {r.table for r in t.refers if r.table}
        for t in _scope_terms(snapshot)
        if any(w.strip() and _word_said(w, words, text) for w in [t.term, *t.synonyms])
    }


def _identity(snapshot: KnowledgeSnapshot) -> dict[str, set[str]]:
    """Table -> the concepts its rows are instances of, by a key of its own columns (a
    flattened child's structural _parent_id is its parent's, not its own)."""
    found: dict[str, set[str]] = {}
    for concept in snapshot.concepts:
        for binding in concept.bindings:
            if (
                binding.identity
                and binding.aligned
                and binding.columns
                and not any(c.startswith("_") for c in binding.columns)
            ):
                found.setdefault(binding.table, set()).add(concept.name)
    return found


def _alike(a: TableKnowledge, b: TableKnowledge) -> bool:
    """Alike in structure: two or more columns of one name, half of the smaller table's
    own (structural _ columns aside)."""
    mine = {_plain(c.name) for c in a.columns if not c.name.startswith("_")}
    theirs = {_plain(c.name) for c in b.columns if not c.name.startswith("_")}
    shared = len(mine & theirs)
    return shared >= 2 and shared * 2 >= min(len(mine), len(theirs))


def _twins(
    snapshot: KnowledgeSnapshot,
    table_id: str,
    terms: list[TermKnowledge],
    identity: dict[str, set[str]],
) -> dict[str, list[str]] | None:
    """For a table of a service with twins in others: service name -> its tables of the
    concept (the read table's own service first). None: no twin, or no service. A twin
    has the same role, shares no service term, and holds the same concept as rows; a
    table whose rows are no concept (an event log) has twins alike in structure (_alike)."""
    held = {t.term: {r.table for r in t.refers} for t in terms}
    if not any(table_id in tables for tables in held.values()):
        return None
    concepts = identity.get(table_id)
    table = snapshot.table(table_id)
    others = [
        t.id
        for t in snapshot.tables
        if t.id != table_id
        and t.role == table.role
        and (
            bool(identity.get(t.id, set()) & concepts)
            if concepts
            else not identity.get(t.id) and _alike(table, t)
        )
        and any(t.id in tables for tables in held.values())
        and not any(table_id in tables and t.id in tables for tables in held.values())
    ]
    if not others:
        return None

    def of(table: str) -> set[str]:
        return {n for n, tables in held.items() if table in tables}

    # Twins sharing a service term are one service (a region's two copies of it).
    groups: list[list[str]] = []
    for other in others:
        joined = [g for g in groups if any(of(other) & of(x) for x in g)]
        groups = [g for g in groups if g not in joined] + [[other, *(x for g in joined for x in g)]]

    def named(tables: list[str]) -> str:
        common = [n for n, ts in held.items() if all(t in ts for t in tables)]
        pool = common or [n for n, ts in held.items() if tables[0] in ts]
        return min(pool, key=lambda n: (len(held[n]), list(held).index(n)))

    found = {named([table_id]): [table_id]}
    for group in groups:
        found.setdefault(named(sorted(group)), []).extend(sorted(group))
    return found if len(found) > 1 else None


def _services(
    snapshot: KnowledgeSnapshot, twins: dict[str, list[str]], terms: list[TermKnowledge]
) -> list[Service]:
    """Each twin service with the words a question names it by: every service term that
    holds its tables and no other service's twin."""
    every = {t for tables in twins.values() for t in tables}
    found = []
    for name, tables in twins.items():
        termed = [
            w
            for term in terms
            if (refs := {r.table for r in term.refers}) & set(tables)
            and not refs & (every - set(tables))
            for w in [term.term, *term.synonyms]
            if w.strip()
        ]
        words = [*termed, *(snapshot.table(t).name for t in tables)]
        # A Latin word of its tables' labels no other service's table label has ("AX" of
        # "AX 단말 현황"): its twins', and every table of a service holding none of its
        # own (the read table's region copy is no twin of it, but "EU" in its label names
        # no other service: a part over one service's EU and US copies is not asked
        # between it and the twin service whose labels say "EU" too).
        outside = {
            r.table
            for term in terms
            if not {r.table for r in term.refers} & set(tables)
            for r in term.refers
            if r.table
        }
        known = {t.id for t in snapshot.tables}
        others = {
            w
            for o in ((every | outside) - set(tables)) & known
            for w in name_words(snapshot.table(o).label)
        }
        words += [
            w
            for t in tables
            for w in _label_words(snapshot.table(t).label)
            if len(w) > 1 and re.search(r"[a-zA-Z]", w) and w.lower() not in others
        ]
        found.append(
            Service(
                name,
                tuple(dict.fromkeys(words)),
                frozenset(tables),
                tuple(dict.fromkeys(termed)),
            )
        )
    return found


def _named(service: Service, words: str, original: str) -> bool:
    """Whether the words name the service: a term grouping it, a synonym, a table's name or
    a label's word of its own, as a whole word ("AB의" names AB, "ABC" does not)."""
    return any(_word_said(w, words, original) for w in service.words)


def _label_words(label: str) -> list[str]:
    """The words of a label as it is written (name_words lowers them): whether one is a
    name or a word of prose is told by its case (_word_said)."""
    return [t for t in re.split(r"[^0-9a-zA-Z가-힣]+", label) if t]


# Text in Hangul or Japanese: a Latin word in it is a name, not a word of the sentence.
_CJK = r"[가-힣ぁ-んァ-ン一-龥]"


def _word_said(word: str, words: str, original: str) -> bool:
    """Whether the text (`words` lowered, `original` as written) says the service word
    `word`, as the knowledge writes it, as a whole word. A two-letter Latin word is an
    abbreviation or an English word (alike_tables._mentioned). A longer one that is a
    word of prose too ("Shared", "Fleet": one Latin word written with a capital first and
    no other) names the service only where the text writes it as a name: in its own case,
    not where a sentence starts; read as a service named (a scope the intent read of the
    text, stated_scopes: "Shared service"); or in a sentence in Hangul or Japanese. "the
    shared device ledger" names no service "Shared". Abbreviations ("ABC", "X-OTA"),
    names in lower case (a table's) and other words: in any case."""
    lowered = word.lower()
    if len(word) == 2 and word.isascii():
        return _mentioned(lowered, words, original)  # an abbreviation or an English word
    bounded = rf"(?<![a-z0-9_]){re.escape(lowered)}(?![a-z0-9_])"
    if not re.search(bounded, words):
        return False
    if not _prose_word(word):
        return True
    if service_named(word, stated(original)):
        return True
    for match in re.finditer(bounded, original, re.IGNORECASE):
        # The line it is in (a conversation's words are a line a turn).
        start = original.rfind("\n", 0, match.start()) + 1
        end = original.find("\n", match.end())
        line = original[start : end if end >= 0 else len(original)]
        if re.search(_CJK, line):
            return True
        if line.upper() == line:
            continue  # a line all in capitals says nothing by its case
        if match.group() == word and not _sentence_start(original[: match.start()]):
            return True
    return False


def _prose_word(word: str) -> bool:
    """A service word that is also a word of prose: one word of three or more Latin
    letters, a capital first and no other ("Shared"; not "ABC", "FleetGuard", "devices")."""
    return len(word) > 2 and word.isascii() and word.isalpha() and word.istitle()


def _sentence_start(before: str) -> bool:
    """Whether a word after `before` starts a sentence (its capital says nothing)."""
    rest = before.rstrip(" \t\"'([\u201c\u2018")
    return not rest or rest[-1] in ".!?:\n"


def _said(service: Service, words: str, original: str) -> list[str]:
    return [w.lower() for w in service.words if _word_said(w, words, original)]


def _named_services(services: list[Service], words: str, original: str) -> list[Service]:
    """The services the words name, the longest name winning: "Acme Manage" names that
    service, not also the one called "Acme" its first word is."""
    said = {s.name: _said(s, words, original) for s in services}
    longer = [w for ws in said.values() for w in ws]
    return [
        s
        for s in services
        if said[s.name]
        and not all(
            any(w != x and w in x for x in longer if x not in said[s.name]) for w in said[s.name]
        )
    ]


def _picked(
    snapshot: KnowledgeSnapshot,
    services: list[Service],
    mine: Service,
    words: str,
    original: str,
    used: Sequence[str],
    chosen: Sequence[str],
    beside: list[str],
) -> list[Service]:
    """The services the question picks (the module's rule): the ones it names; else the
    ones the terms it says or used refer to, every one of them (two: a conflict, asked);
    else the one read, when a default term refers to it; else the latest earlier pick;
    else the one read, when a table read beside it (`beside`) belongs to it alone and no
    other service has a table of that role. A service its own term names outranks one a
    word of a table's label names: a part scoped to one service (a split's, "Delta 단말(EU와
    US 모두)") is that service's, whatever region word another's labels share."""
    by_term = _named_services(
        [replace(s, words=s.termed) for s in services if s.termed], words, original
    )
    if by_term:
        return [s for s in services if s.name in {b.name for b in by_term}]
    named = _named_services(services, words, original)
    if named:
        return named

    def hits(tables: set[str]) -> list[Service]:
        return [s for s in services if s.tables & tables]

    termed: list[Service] = []
    for term in snapshot.terms:
        if term.default_scope or term.default_filter:
            continue  # the asker's own scope, said or not: below, never a pick of services
        said = term.term in used or any(
            w.strip() and _mentioned(w.lower(), words, original)
            for w in [term.term, *term.synonyms]
        )
        if said:
            termed += [
                s for s in hits({r.table for r in term.refers if r.table}) if s not in termed
            ]
    if termed:
        return termed
    for term in snapshot.terms:
        # A default is the asker's own scope on the table read: it confirms that service,
        # never moves a question to another.
        if (term.default_scope or term.default_filter) and hits(
            {r.table for r in term.refers if r.table}
        ) == [mine]:
            return [mine]
    for pick in reversed(chosen):
        picked = set(pick.removeprefix(EACH).split(",")) if pick.startswith(EACH) else {pick}
        if len(hit := hits(picked)) == 1:
            return hit
    terms = _scope_terms(snapshot)
    for table in beside:
        holders = {t.term for t in terms if any(r.table == table for r in t.refers)}
        if not holders or not holders <= set(mine.words):
            continue
        role = snapshot.table(table).role
        elsewhere = {
            r.table
            for t in terms
            if t.term not in holders
            for r in t.refers
            if r.table and r.table not in mine.tables
        }
        if not any(t.role == role for t in snapshot.tables if t.id in elsewhere):
            return [mine]
    return []


def _called(snapshot: KnowledgeSnapshot, services: list[Service]) -> list[Service]:
    """The services as a question back calls them (service_names: JAI, not one table's
    jdai-be), each still matched by its own words; as they are where those names do not
    tell them apart."""
    names = service_names(snapshot, [min(s.tables) for s in services])
    if names is None or len(set(names)) != len(names):
        return services
    return [
        Service(n, tuple(dict.fromkeys((n, *s.words))), s.tables, s.termed)
        for n, s in zip(names, services, strict=True)
    ]


def _ask(
    concept: str, services: list[Service], shown: dict[str, str], snapshot: KnowledgeSnapshot
) -> Clarification:
    services = _called(snapshot, services)
    options = [
        Option(
            label=s.name,
            description=asked(
                "service_rows",
                options="",
                word=s.name,
                tables=listed([shown[t] for t in sorted(s.tables)]),
            ),
            refers=[TermRef(table=t) for t in sorted(s.tables)],
        )
        for s in services
    ]
    return Clarification(
        kind="choice",
        term=concept,
        question=asked("service", options=", ".join(s.name for s in services)),
        options=options,
    )


@dataclass(frozen=True)
class Unpicked:
    """A table read that is one service's of several, the question picking none of them
    (`options`: every service) or others (`options`: the ones it named)."""

    table: str
    services: list[Service]
    options: list[Service]
    named: bool
    # Asked for a role's bindings (concept_roles), not for twins: each service's tables of
    # the role, never one figure each read alike.
    role: bool = False


def _all_asked(words: str) -> bool:
    """Whether the words ask for every service at once (a scope the intent read of them)."""
    return every_service(stated(words))


def _plain(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def spec_columns(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> dict[str, set[str]]:
    """Table -> the columns the spec reads of it: its measures', filters', breakdowns' and
    orderings' (any part naming a table and a column), and its metrics' target, time and
    filter columns."""
    found: dict[str, set[str]] = {}
    metrics = {m.id: m for m in snapshot.metrics}

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            table = value.get("table")
            if isinstance(table, str) and table:
                for key in ("column", "by", "time_column", "target_column"):
                    if isinstance(value.get(key), str) and value[key]:
                        found.setdefault(table, set()).add(value[key])
            metric = metrics.get(value.get("metric") or "")
            if metric is not None:
                # Its live definition only: never a pending proposal's (a proposed
                # count_distinct id is no column of the figure).
                found.setdefault(metric.table, set()).update(
                    c for c in (metric.target_column, metric.time_column) if c
                )
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(spec.model_dump(mode="json"))
    return found


def _carried(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> dict[str, set[str]]:
    """The columns another service's table must hold to answer as the spec reads its own:
    spec_columns less the keys its figures count (counted_keys) and nothing else reads."""
    keys = counted_keys(snapshot, spec)
    # Only as what is counted: a key the spec also filters or breaks down by is a column
    # the other service must hold.
    held: dict[str, set[str]] = {}
    metrics = {m.id: m for m in snapshot.metrics}
    for f in [*spec.filters, *(f for m in spec.measures for f in m.filters)]:
        for table, column in condition_columns(f):  # each column a tree reads, too
            held.setdefault(table, set()).add(column)
    for d in spec.dimensions:
        if d.labels is not None:  # a breakdown by labels reads its conditions' columns
            for table, column in (x for b in d.labels.branches for x in condition_columns(b.when)):
                held.setdefault(table, set()).add(column)
        else:
            held.setdefault(d.table, set()).add(d.column)
    for measure in spec.measures:
        if (m := metrics.get(measure.metric or "")) is not None:
            held.setdefault(m.table, set()).update(f.column for f in m.filters)
    return {
        t: cs - (keys.get(t, set()) - held.get(t, set()))
        for t, cs in spec_columns(snapshot, spec).items()
    }


def counted_keys(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> dict[str, set[str]]:
    """Table -> the identifiers the spec's figures count (their distinct values, or their
    values: a key is never empty) on it: each service's own rows are counted by its own
    key, never a column another must carry. A count of a JAI error log's `id` read as a
    column JFM's log must hold answered a question naming no service from JAI's alone,
    0 rows, its error codes in JFM's too (2026-11-30)."""
    found: dict[str, set[str]] = {}
    metrics = {m.id: m for m in snapshot.metrics}
    for measure in spec.measures:
        m = metrics.get(measure.metric or "")
        table, column, aggregation = (
            (m.table, m.target_column, m.aggregation)
            if m is not None
            else (measure.table, measure.column, measure.aggregation)
        )
        if aggregation not in {"count", "count_distinct"} or not table or not column:
            continue
        held = next((t for t in snapshot.tables if t.id == table), None)
        role = next((c.role for c in held.columns if c.name == column), None) if held else None
        if role == "identifier" or (held is not None and column in held.key_columns):
            found.setdefault(table, set()).add(column)
    return found


def figure_columns(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> dict[str, set[str]]:
    """Table -> the columns the spec's figures are defined by: its measures' own and their
    metrics' (target, time, conditions, a ratio's denominator's), not a breakdown's or a
    condition's of the whole spec."""
    found: dict[str, set[str]] = {}
    metrics = {m.id: m for m in snapshot.metrics}

    def metric(metric_id: str | None, seen: set[str]) -> None:
        m = metrics.get(metric_id or "")
        if m is None or m.id in seen:
            return
        seen.add(m.id)
        held = found.setdefault(m.table, set())
        held |= {c for c in (m.target_column, m.time_column) if c}
        held |= {f.column for f in m.filters}
        metric(m.divide_by, seen)

    for measure in spec.measures:
        if measure.table and measure.column:
            found.setdefault(measure.table, set()).add(measure.column)
        for table, column in (x for f in measure.filters for x in condition_columns(f)):
            found.setdefault(table, set()).add(column)
        metric(measure.metric, set())
    return found


def _kind(column_type: str) -> str:
    """A column's type as a field compares: a date and a timestamp are one instant kind."""
    lowered = column_type.lower()
    return "instant" if lowered.startswith(("date", "timestamp", "time")) else lowered


def _names(column: ColumnKnowledge) -> list[str]:
    return [w for w in [column.label, *column.synonyms] if w.strip()]


def _copies(snapshot: KnowledgeSnapshot, table_id: str) -> list[TableKnowledge]:
    """The table and the other members of its family (labels.table_families)."""
    for family in table_families(snapshot.tables):
        if any(t.id == table_id for t in family):
            return family
    return [snapshot.table(table_id)]


def service_twins(snapshot: KnowledgeSnapshot, tables: Set[str]) -> set[str]:
    """The other services' twins of `tables` (_twins: the same concept held apart by
    another service). A question naming no service may mean any of them, and the answer
    is asked which (service_choice) only when its spec reads one of them: a lean prompt
    showing one service's table alone would be answered from it."""
    terms, identity = _scope_terms(snapshot), _identity(snapshot)
    known = {t.id for t in snapshot.tables}
    found: set[str] = set()
    for table in sorted(tables & known):
        twins = _twins(snapshot, table, terms, identity)
        if twins:
            found.update(t for group in twins.values() for t in group)
    return found - tables


def region_copies(snapshot: KnowledgeSnapshot, tables: set[str]) -> set[str]:
    """The tables' copies of their own service (one per region: their family's members
    the same service holds, labels.table_families), and of a child of such a table (a
    list flattened out of its rows, too few columns to be a family of its own) each
    copy's child of the same columns named as it is after its parent ("x_us_tags" of
    "x_us": "x_eu_tags" of "x_eu"). A question over a service reads all its
    copies, so linking sends them together (a device's records looked for in every
    service would otherwise leave its EU copies out of the prompt, never read)."""
    known = {t.id for t in snapshot.tables}
    columns = {t.id: frozenset(c.name for c in t.columns) for t in snapshot.tables}
    names = {t.id: t.name for t in snapshot.tables}
    children: dict[str, set[str]] = {}
    parents: dict[str, set[str]] = {}
    for join in snapshot.joins:
        children.setdefault(join.parent_table, set()).add(join.child_table)
        parents.setdefault(join.child_table, set()).add(join.parent_table)
    families = {t.id: f for f in table_families(snapshot.tables) for t in f}

    def copies(table: str) -> set[str]:
        family = families.get(table)
        if family is None:
            return set()
        service = table_service(snapshot, table)
        if service is None:
            return set()
        return {t.id for t in family if t.id != table and table_service(snapshot, t.id) == service}

    found: set[str] = set()
    for table in tables & known:
        found |= copies(table)
        for parent in parents.get(table, set()):
            if not names[table].startswith(names.get(parent, "\0")):
                continue
            rest = names[table][len(names[parent]) :]
            for other in copies(parent):
                found |= {
                    c
                    for c in children.get(other, set())
                    if names.get(c) == names[other] + rest and columns.get(c) == columns[table]
                }
    return found - tables


def _carries(snapshot: KnowledgeSnapshot, source: str, column: str, target: str) -> bool:
    """Whether table `target` holds what `source`'s `column` is: a column of the same name;
    one of the same kind whose label or a synonym is one of the column's (or holds its
    words, or theirs are in it); one bound to the same concept; one labelling the same
    values; or one whose last name part is alike (below)."""
    # A family's copies (one per region) are one table here: their names read together
    # on both sides, as a combined read reads them.
    copies = _copies(snapshot, source)
    alike = [c for t in copies for c in t.columns if c.name == column]
    wanted = alike[0] if alike else None
    theirs = [c for t in _copies(snapshot, target) for c in t.columns]
    if any(_plain(c.name) == _plain(column) for c in theirs):
        return True
    if wanted is None:
        return False
    kind = _kind(wanted.type)
    mine = [set(name_words(w)) for c in alike for w in _names(c)]
    for c in theirs:
        if _kind(c.type) != kind:
            continue
        for other in (set(name_words(w)) for w in _names(c)):
            # One said with more words beside it ("모델명", "단말 모델명") is the same.
            if other and any(m and (m <= other or other <= m) for m in mine):
                return True
    bound = {
        concept.name
        for concept in snapshot.concepts
        for b in concept.bindings
        if b.table in {t.id for t in copies} and column in b.columns
    }
    targets = {t.id for t in _copies(snapshot, target)}
    if bound and any(
        b.table in targets
        for concept in snapshot.concepts
        if concept.name in bound
        for b in concept.bindings
    ):
        return True
    values = {v for c in alike for v in c.value_labels}
    if values and any(len(values & set(c.value_labels)) >= min(2, len(values)) for c in theirs):
        return True
    # A flattened field named another way by the other service's schema (a
    # securitypatchlevel beside a securitypatchdate): the last part of the name starting
    # with the same STEM letters or more, of the same kind; or one last part is the
    # other's start ("model", "modelname"), SHORTEST letters long.
    leaf = _leaf(column)
    return any(
        _kind(c.type) == kind
        and (
            len(common := os.path.commonprefix([leaf, _leaf(c.name)])) >= STEM
            or (len(common) >= SHORTEST and common in (leaf, _leaf(c.name)))
        )
        for c in theirs
    )


def _matching(
    snapshot: KnowledgeSnapshot, source: str, column: str, target: str
) -> list[list[str]]:
    """`target`'s columns that are what `source`'s `column` is, each rule's in turn (the
    surest first): the same name; the same kind with its label or a synonym one of the
    column's (or holding its words, or theirs in it); bound to the same concept with it;
    labelling the same values; a last name part alike (below)."""
    wanted = next((c for c in snapshot.table(source).columns if c.name == column), None)
    theirs = snapshot.table(target).columns
    found = [[c.name for c in theirs if _plain(c.name) == _plain(column)]]
    if wanted is None:
        return [f for f in found if f]
    kind = _kind(wanted.type)
    mine = [set(name_words(w)) for w in _names(wanted)]
    found.append(
        [
            c.name
            for c in theirs
            if _kind(c.type) == kind
            # One said with more words beside it ("모델명", "단말 모델명") is the same.
            and any(
                other and any(m and (m <= other or other <= m) for m in mine)
                for other in (set(name_words(w)) for w in _names(c))
            )
        ]
    )
    bound = {
        concept.name
        for concept in snapshot.concepts
        for b in concept.bindings
        if b.table == source and column in b.columns
    }
    found.append(
        [
            name
            for concept in snapshot.concepts
            if concept.name in bound
            for b in concept.bindings
            if b.table == target
            for name in b.columns
        ]
    )
    values = set(wanted.value_labels)
    found.append(
        [
            c.name
            for c in theirs
            if values and len(values & set(c.value_labels)) >= min(2, len(values))
        ]
    )
    # A flattened field named another way by the other service's schema (a
    # securitypatchlevel beside a securitypatchdate): the last part of the name starting
    # with the same STEM letters or more, of the same kind; or one last part is the
    # other's start ("model", "modelname"), SHORTEST letters long.
    leaf = _leaf(column)
    found.append(
        [
            c.name
            for c in theirs
            if _kind(c.type) == kind
            and (
                len(common := os.path.commonprefix([leaf, _leaf(c.name)])) >= STEM
                or (len(common) >= SHORTEST and common in (leaf, _leaf(c.name)))
            )
        ]
    )
    return [list(dict.fromkeys(f)) for f in found if f]


def counterpart(snapshot: KnowledgeSnapshot, source: str, column: str, target: str) -> str | None:
    """The one column of `target` that is what `source`'s `column` is, by the surest rule
    that finds any (_matching); None when none does, or that rule finds several: not
    told, never a guess (one service's profile_name for another's profileinfo_name, by its
    label)."""
    for found in _matching(snapshot, source, column, target):
        if len(found) == 1:
            return found[0]
        # Several (a concept bound to a tenant's id and a customer's id): the one whose
        # last name part is the column's (customerinfo_customerid,
        # customerinformation_customerid), else not told.
        leaf = _leaf(column)
        alike = [name for name in found if _leaf(name) == leaf]
        return alike[0] if len(alike) == 1 else None
    return None


# The letters two columns' last name parts must begin with alike to be one field.
STEM = 8
SHORTEST = 5


def _leaf(name: str) -> str:
    return re.split(r"[_.\[\]]+", name.lower().strip("_.[]"))[-1]


def _able(
    snapshot: KnowledgeSnapshot, service: Service, source: str, columns: set[str]
) -> Service | None:
    """The service held to its tables that carry every column read of `source`; None
    when none does (it has no such data)."""
    tables = frozenset(
        t for t in service.tables if all(_carries(snapshot, source, c, t) for c in columns)
    )
    return replace(service, tables=tables) if tables else None


def _hub(snapshot: KnowledgeSnapshot, service: Service, services: list[Service]) -> bool:
    """Whether `service`'s twin is a registry of every service's rows: every other service
    has a twin whose rows all find theirs in it (service_namesakes.registry_of)."""
    # A column naming services is no sign alone: an uploader's service or a device's
    # registrations name them in one service's own table too.
    return registry_of(snapshot, service.tables, [s.tables for s in services if s is not service])


def _decide(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: set[str],
    used: Sequence[str],
    chosen: Sequence[str],
    person: str | None,
    concept: str,
    columns: dict[str, set[str]] | None = None,
    figures: dict[str, set[str]] | None = None,
    by_service: bool = False,
) -> Unpicked | Note | None:
    """The first table read that is one service's of several and that the question did
    not pick (Unpicked); the note service.assumed when only the calculation's words picked
    it, not the person's (an agent's own pick); None: nothing to decide. A table with no
    twin is one service's of several where it is one binding of a role the question asks
    about (_role_services)."""
    terms = _scope_terms(snapshot)
    if not terms:
        return None
    identity = _identity(snapshot)
    found = {t: _twins(snapshot, t, terms, identity) for t in sorted(tables)}
    every = {x for twins in found.values() if twins for ts in twins.values() for x in ts}
    # Tables read with no twin anywhere.
    beside = [t for t, twins in found.items() if twins is None and t not in every]
    said: list[Note] = []
    # A table no other service's twin can answer for (service.only): its roles read below.
    only: dict[str, Note] = {}
    for table_id, twins in found.items():
        if twins is None:
            continue
        services = _services(snapshot, twins, terms)
        reading = [s for s in services if s.tables & tables]
        if len(reading) > 1:
            continue  # several services read on purpose
        mine = reading[0]
        picked = _picked(snapshot, services, mine, question.lower(), question, used, chosen, beside)
        if not picked and person is not None:
            # The calculation's words dropped what the person said (a part of their
            # question asked apart): their words pick.
            picked = _picked(snapshot, services, mine, person.lower(), person, (), chosen, beside)
        if picked == [mine] and person is not None:
            # The calculation's words picked it; the person's may not have.
            theirs = _picked(snapshot, services, mine, person.lower(), person, (), chosen, beside)
            if theirs != [mine] and not _all_asked(person.lower()):
                said.append(
                    note(
                        "service.assumed",
                        service=mine.name,
                        others=", ".join(s.name for s in services if s is not mine),
                        concept=concept or note_names(snapshot)[table_id],
                    )
                )
        hubs = {s.name for s in services if _hub(snapshot, s, services)}
        if mine.name in hubs and not picked:
            # A registry of every service's rows read for a question naming none: the
            # "every service" reading, said, never a choice.
            said.append(note("service.registry", table=note_names(snapshot)[table_id]))
            continue
        # A registry is an answer, not an option beside one service's own table.
        services = [s for s in services if s.name not in hubs or s is mine]
        if picked == [mine]:
            if (worded := _by_word(snapshot, services, mine, question, person, used)) is not None:
                said.append(worded)
            continue
        if picked:
            # The ones the question named: each a button, whatever it holds; never one
            # alone (the one read beside another named is the choice then).
            options = picked if len(picked) > 1 else [*picked, mine]
            return Unpicked(table_id, services, options, True)
        # Only the services holding every column the answer reads of it can answer.
        read = (columns or {}).get(table_id, set())
        able = [mine] + [
            a for s in services if s is not mine if (a := _able(snapshot, s, table_id, read))
        ]
        if len(able) == 1:
            only[table_id] = note(
                "service.only",
                service=mine.name,
                others=", ".join(s.name for s in services if s is not mine),
            )
            said.append(only[table_id])
            continue
        return Unpicked(table_id, able, able, False)
    # A table no other service's twin can answer for may still be one binding of a role
    # other services hold (an agent's error log beside another service's device log).
    for table_id, twins in found.items():
        if (twins is not None and table_id not in only) or (twins is None and table_id in every):
            continue
        roled = _role_services(
            snapshot, table_id, question, person, (columns or {}), (figures or {})
        )
        if roled is None:
            continue
        services, mine, role_columns, concept_of = roled
        if by_service or _role_read_apart(snapshot, concept_of, tables):
            # Every service's figure read on purpose (one measure a service), or one
            # broken down by service: as it asks.
            continue
        others = [t for t in beside if t != table_id]
        picked = _picked(snapshot, services, mine, question.lower(), question, used, chosen, others)
        if not picked and person is not None:
            picked = _picked(snapshot, services, mine, person.lower(), person, (), chosen, others)
        if picked == [mine] and person is not None:
            theirs = _picked(snapshot, services, mine, person.lower(), person, (), chosen, others)
            if theirs != [mine] and not _all_asked(person.lower()):
                said.append(
                    note(
                        "service.assumed",
                        service=mine.name,
                        others=", ".join(s.name for s in services if s is not mine),
                        concept=concept or note_names(snapshot)[table_id],
                    )
                )
        if picked == [mine]:
            if (worded := _by_word(snapshot, services, mine, question, person, used)) is not None:
                said.append(worded)
            continue
        if picked:
            options = picked if len(picked) > 1 else [*picked, mine]
            return Unpicked(table_id, services, options, True, role=True)
        # The role's column read in another service's table is its own binding there; the
        # period is read on that table's own time. The rest it must hold (_carries).
        table = snapshot.table(table_id)
        times = {c.name for c in table.columns if _kind(c.type) == "instant"}
        read = (columns or {}).get(table_id, set()) - role_columns - times
        able = [mine] + [
            a for s in services if s is not mine if (a := _able(snapshot, s, table_id, read))
        ]
        if len(able) == 1:
            if table_id not in only:
                said.append(
                    note(
                        "service.only",
                        service=mine.name,
                        others=", ".join(s.name for s in services if s is not mine),
                    )
                )
            continue
        return Unpicked(table_id, able, able, False, role=True)
    # Every table read decided before anything is said.
    return said[0] if said else None


def _by_word(
    snapshot: KnowledgeSnapshot,
    services: list[Service],
    mine: Service,
    question: str,
    person: str | None,
    used: Sequence[str],
) -> Note | None:
    """service.by_term when the service read was picked by a word the question says (a
    term referring to its tables alone), the question naming no service: a word a service
    uses in its own sense ("Failed", its state) moved the question to it unsaid."""
    words = [w for w in (question, person) if w]
    termed = [replace(s, words=s.termed) for s in services if s.termed]
    if any(
        _named_services(services, w.lower(), w) or _named_services(termed, w.lower(), w)
        for w in words
    ):
        return None
    scopes = {t.term for t in _scope_terms(snapshot)}
    for term in snapshot.terms:
        if term.default_scope or term.default_filter or term.term in scopes:
            continue
        said = term.term in used or any(
            n.strip() and _mentioned(n.lower(), w.lower(), w)
            for n in [term.term, *term.synonyms]
            for w in words
        )
        tables = {r.table for r in term.refers if r.table}
        if said and tables and tables <= mine.tables:
            return note(
                "service.by_term",
                term=term.term,
                service=mine.name,
                others=", ".join(s.name for s in services if s is not mine),
            )
    return None


def _role_read_apart(snapshot: KnowledgeSnapshot, concept: Concept, tables: set[str]) -> bool:
    """Whether the answer reads the role's bindings of two services or more."""
    groups = service_groups(snapshot)
    return (
        len(
            {groups[b.table].name for b in concept.role_bindings if b.table in tables & set(groups)}
        )
        > 1
    )


def by_service(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> bool:
    """Whether the spec breaks its figures down by service: a dimension whose values are
    the services' own words (labelled by their terms: term_labels)."""
    scopes = {t.term for t in scope_terms(snapshot)}
    for d in spec.dimensions:
        table = next((t for t in snapshot.tables if t.id == d.table), None)
        column = next((c for c in table.columns if c.name == d.column), None) if table else None
        if column is not None and any(
            label.term in scopes for label in column.value_labels.values()
        ):
            return True
    return False


def _says(names: list[str], words: str) -> bool:
    """Whether the words say one of the names of two words or more, its spacing aside."""
    plain = _plain(words)
    return any(
        len(name_words(n)) >= 2 and _plain(n) and _plain(n) in plain for n in names if n.strip()
    )


def role_names(snapshot: KnowledgeSnapshot, concept_name: str) -> list[str]:
    """What a question may call a role by: its concept's label and synonyms, and its
    bound columns' labels and synonyms."""
    concept = next(c for c in snapshot.concepts if c.name == concept_name)
    columns = {(t.id, c.name): c for t in snapshot.tables for c in t.columns}
    found = [concept.label, *concept.synonyms]
    for b in concept.role_bindings:
        column = columns.get((b.table, b.column))
        if column is not None:
            found += [column.label, *column.synonyms]
    return list(dict.fromkeys(n for n in found if n.strip()))


def _role_services(
    snapshot: KnowledgeSnapshot,
    table_id: str,
    question: str,
    person: str | None,
    columns: dict[str, set[str]],
    figures: dict[str, set[str]],
) -> tuple[list[Service], Service, set[str], Concept] | None:
    """For a table with no twin, a column of which the answer reads as one binding of a
    role spanning services (concept_roles): the services holding the role, each held to
    its tables of it (those of the read table's role, where it has any), the read table's
    first, the role's columns read, and its concept. Only a role the question asks about:
    one it names (a name of two words or more of the concept or of a column bound to it),
    or a result status a figure is defined by (a success rate's state column). None
    otherwise."""
    groups = service_groups(snapshot)
    if table_id not in groups:
        return None
    table = snapshot.table(table_id)
    words = " ".join(w for w in (question, person or "") if w)
    read = columns.get(table_id, set()) | figures.get(table_id, set())
    for column in sorted(read):
        concept = role_of(snapshot, table_id, column)
        if concept is None:
            continue
        binding = next(
            b for b in concept.role_bindings if b.table == table_id and b.column == column
        )
        result = column in figures.get(table_id, set()) and _is_result(snapshot, binding)
        if not result and not _says(role_names(snapshot, concept.name), words):
            continue
        held: dict[str, list[str]] = {}
        for b in concept.role_bindings:
            if b.table in groups:
                held.setdefault(groups[b.table].name, []).append(b.table)
        mine_group = groups[table_id]
        if len(held) < 2 or mine_group.name not in held:
            continue
        services = []
        for name in [mine_group.name, *(n for n in held if n != mine_group.name)]:
            tables = list(dict.fromkeys(held[name]))
            alike = [t for t in tables if snapshot.table(t).role == table.role]
            kept = [table_id] if name == mine_group.name else (alike or tables)
            group = next(g for t, g in groups.items() if g.name == name and t in tables)
            words_of = [*group.words, *(snapshot.table(t).name for t in kept)]
            services.append(Service(name, tuple(dict.fromkeys(words_of)), frozenset(kept)))
        role_columns = {b.column for b in concept.role_bindings if b.table == table_id} & read
        return services, services[0], role_columns, concept
    return None


def empty_elsewhere(snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str) -> Note | None:
    """For an answer of no rows: the note saying the role it read in one service's table
    is held by other services too (service.elsewhere_empty), so "none" is that service's
    answer, not the question's; None when the spec read no such role (_role_services)."""
    columns, figures = spec_columns(snapshot, spec), figure_columns(snapshot, spec)
    for table_id in sorted({*columns, *figures}):
        roled = _role_services(snapshot, table_id, question, person_words(), columns, figures)
        if roled is None:
            continue
        services, mine, _, concept = roled
        if _role_read_apart(snapshot, concept, {*columns, *figures}):
            continue
        return note(
            "service.elsewhere_empty",
            service=mine.name,
            table=note_names(snapshot)[table_id],
            concept=concept.label,
            others=", ".join(s.name for s in services if s is not mine),
        )
    return None


def _is_result(snapshot: KnowledgeSnapshot, binding: Any) -> bool:
    """Whether a role binding is a result status: values marking success and failure."""
    from core.knowledge.concept_roles import marks_outcomes

    column = next(
        (c for c in snapshot.table(binding.table).columns if c.name == binding.column), None
    )
    return column is not None and marks_outcomes(column)


def _held_per_figure(spec: QuerySpec, table_id: str) -> QuerySpec:
    """`spec` with its conditions on `table_id` moved into each figure of it (a figure's
    own conditions count the same rows), so the figure can be read of a twin. A tree is
    moved when every column it reads is the table's, else left as it is."""

    def on_table(f: Condition | ConditionTree) -> bool:
        return {t for t, _ in condition_columns(f)} == {table_id}

    moved = [f for f in spec.filters if on_table(f)]
    if not moved:
        return spec
    return spec.model_copy(
        update={
            "filters": [f for f in spec.filters if not on_table(f)],
            "measures": [
                m.model_copy(update={"filters": [*m.filters, *moved]}) for m in spec.measures
            ],
        }
    )


def service_choice(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str | None,
    chosen: Sequence[str] = (),
    person: str | None = None,
) -> tuple[QuerySpec, Clarification | None, Note | None]:
    """The spec as the rule leaves it before it is compiled, with what it says: the same
    spec; every service's figure side by side (service.each); the question to ask back;
    or the same spec with service.assumed. The question's words are read with the scopes
    the spec states (stated_scopes)."""
    with read_with(spec):
        return _service_choice(snapshot, spec, question, chosen, person)


def _service_choice(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str | None,
    chosen: Sequence[str],
    person: str | None,
) -> tuple[QuerySpec, Clarification | None, Note | None]:
    concept = next((m.label for m in spec.measures if m.label), "")
    tables = set(_read(snapshot, spec, scope_refs=True))
    decided = _decide(
        snapshot,
        question or "",
        tables,
        spec.used_terms,
        chosen,
        person,
        concept,
        _carried(snapshot, spec),
        figure_columns(snapshot, spec),
        by_service(snapshot, spec),
    )
    if decided is None or isinstance(decided, Note):
        return spec, None, decided
    shown = note_names(snapshot)
    own = {
        r.table
        for t in _scope_terms(snapshot)
        if decided.table in {r.table for r in t.refers}
        for r in t.refers
    }
    if (
        not decided.named
        and not decided.role
        and all(len(s.tables) == 1 for s in decided.services)
        # Nothing else of its service read beside it: another service's figure would be
        # read with this one's table.
        and not (tables - {decided.table}) & own
    ):
        names = {t: s.name for s in decided.services for t in s.tables}
        apart = _each_spec(snapshot, spec, decided.table, list(names), names)
        if apart is None and _all_asked((question or "").lower()):
            # Every service asked for: the conditions on the table read are each
            # service's figure's own, so each counts its own rows by them.
            apart = _each_spec(
                snapshot, _held_per_figure(spec, decided.table), decided.table, list(names), names
            )
        if apart is not None:
            each = ", ".join(s.name for s in decided.services)
            return apart, None, note("service.each", services=each)
    return spec, _ask(concept or shown[decided.table], decided.options, shown, snapshot), None


def service_gate(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: set[str],
    used: Sequence[str] = (),
    chosen: Sequence[str] = (),
    person: str | None = None,
    columns: dict[str, set[str]] | None = None,
) -> tuple[Clarification | None, Note | None]:
    """For an answer any path gave, from the tables its SQL read (and `columns`, those it
    is known to read of them): the question to ask back when it read one service's twin
    the question did not pick; or service.assumed, or service.only."""
    decided = _decide(snapshot, question, tables, used, chosen, person, "", columns)
    if decided is None or isinstance(decided, Note):
        return None, decided
    shown = note_names(snapshot)
    return _ask(shown[decided.table], decided.options, shown, snapshot), None


def service_split(
    snapshot: KnowledgeSnapshot,
    question: str,
    parts: Sequence[str],
    chosen: Sequence[str] = (),
) -> Clarification | None:
    """For a question naming no service (nor the person, nor an earlier pick) that its spec splits
    in one part a service, each part naming one service of twins of one concept: the service asked
    back once, every service holding the concept an option (a registry of every service's rows
    aside, as _decide leaves it), never the parts answered. A split is the model's own pick of
    services: one it left out is a figure the question asked for and the answer would not have (a
    breakdown four services' device lists hold, answered for three, their twin parts each asking
    between two). Asked as service_choice asks a spec reading one service's twin (which service is
    asked back). None: the question names a service or asks for each, or the parts are no split by
    service."""
    from core.query.requested_service import requested_service

    person = person_words()
    if len(parts) < 2 or requested_service(snapshot, question, chosen) is not None:
        return None
    if _all_asked(question.lower()) or (person is not None and _all_asked(person.lower())):
        return None  # every service asked for: each part as it asks
    terms = _scope_terms(snapshot)
    if not terms:
        return None
    scoped: list[set[str]] = []
    for part in parts:
        named = {n: ts for n, ts in named_scopes(snapshot, part).items() if not _excluded(n, part)}
        if not named:
            return None  # a part over no one service: no split by service
        scoped.append(set().union(*named.values()))
    identity = _identity(snapshot)
    found: list[tuple[int, str, list[Service]]] = []
    for table_id in sorted(set().union(*scoped)):
        twins = _twins(snapshot, table_id, terms, identity)
        if twins is None:
            continue
        services = _services(snapshot, twins, terms)
        hits = [[s for s in services if s.tables & scope] for scope in scoped]
        if any(len(hit) != 1 for hit in hits) or len({h[0].name for h in hits}) != len(parts):
            continue  # a part over two services, or two parts over one
        named = {h[0].name for h in hits}
        hubs = {s.name for s in services if _hub(snapshot, s, services)}
        options = [
            replace(s, tables=_with_own(snapshot, s.tables, terms, identity))
            for s in services
            if s.name not in hubs or s.name in named
        ]
        found.append((sum(len(s.tables) for s in options), table_id, options))
    if not found:
        return None
    # The concept's tables the fewest (a service's own device list, not every table of it
    # alike to another's).
    _, table_id, options = min(found, key=lambda f: (f[0], f[1]))
    shown = note_names(snapshot)
    return _ask(shown[table_id], options, shown, snapshot)


def _with_own(
    snapshot: KnowledgeSnapshot,
    tables: frozenset[str],
    terms: list[TermKnowledge],
    identity: dict[str, set[str]],
) -> frozenset[str]:
    """A service's tables of a concept and the rest its terms hold of it (the read
    table's other region copy, no twin of it): the service's figure reads them all."""
    roles = {snapshot.table(t).role for t in tables}
    concepts = set().union(*(identity.get(t, set()) for t in tables))
    held = {
        r.table
        for term in terms
        if {r.table for r in term.refers} & tables
        for r in term.refers
        if r.table
    }
    known = {t.id for t in snapshot.tables}
    same = {
        t
        for t in (held & known) - tables
        if snapshot.table(t).role in roles and identity.get(t, set()) & concepts
    }
    return tables | same | region_copies(snapshot, set(tables))


def held_apart(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str,
    probe: Any = None,
) -> tuple[QuerySpec | None, Clarification | None, Note | None]:
    """For a spec keeping rows by an id the question writes (value_probe.literals) that
    several services' own tables (twins: their device lists) hold, measured: each
    service's figure apart, side by side (service.each), where the spec's shape is a
    count of the table it reads with no breakdown or ranking; else the question back
    among those services. (None, None, None): no such id, or one service at most. The
    question's words are read with the scopes the spec states (stated_scopes)."""
    with read_with(spec):
        return _held_apart(snapshot, spec, question, probe)


def _held_apart(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str,
    probe: Any,
) -> tuple[QuerySpec | None, Clarification | None, Note | None]:
    from core.query.value_probe import literals, options_holding

    # The asker's own scope (a default filter's values) is no id the question asks by.
    defaults = {v for t in snapshot.terms if t.default_filter for r in t.refers for v in r.values}
    said = set(literals(question)) - defaults
    terms = _scope_terms(snapshot)
    if not said or not terms:
        return None, None, None
    identity = _identity(snapshot)
    twins = {t.id for t in snapshot.tables if _twins(snapshot, t.id, terms, identity)}
    read = set(_read(snapshot, spec, scope_refs=True))
    if len({table_service(snapshot, t) for t in read & twins}) > 1:
        return None, None, None  # several services read on purpose: as it asks
    # The services the question or the person named: the id is looked for in theirs only;
    # a spec reading only their tables is theirs, never asked.
    named = {
        name: tables
        for name, tables in (
            named_scopes(snapshot, question) or named_scopes(snapshot, person_words() or "")
        ).items()
        if not _excluded(name, question)
    }
    within = set().union(*named.values()) if named else set()
    if named and read <= within:
        return None, None, None
    # An id every kept row is held to (never one alternative of any_of, nor one none_of
    # leaves out): the rows it scopes are one service's.
    for c in required([*spec.filters, *(f for m in spec.measures for f in m.filters)]):
        values = c.value if isinstance(c.value, list) else [c.value]
        if c.op not in ("=", "in") or not (set(values) & said):
            continue
        if c.table in twins or c.table in within:
            continue  # a service's own table: service_choice decides
        # Every service's tables with a column for the condition's, each of its values
        # measured: all of them (each holder is needed), in parallel and kept across
        # questions (value_probe.options_holding), each service's first table holding one.
        tables: dict[str, list[str]] = {}
        # A service whose tables have no column for the condition's: not checked.
        columnless: set[str] = set()
        for table in sorted(twins - {c.table}):
            service = table_service(snapshot, table)
            if service is None:
                continue
            if counterpart(snapshot, c.table, c.column, table):
                tables.setdefault(service, []).append(table)
            else:
                columnless.add(service)
        columnless -= set(tables)
        where: dict[str, tuple[str, str]] = {}
        ids: dict[str, list[str]] = {}
        # A service holding none of the ids is left out only when each id was measured
        # absent from it; one id not told (a probe failed, past its cap) and it may hold
        # that one as well as any.
        absent = set(tables)
        for value in values:
            found: dict[str, tuple[str, str]] = {}
            held = (
                options_holding(
                    snapshot, tables, c.table, c.column, value, probe, strict=False, where=found
                )
                or {}
            )
            absent &= {s for s, h in held.items() if h is False}
            for service, at in found.items():
                where.setdefault(service, at)
                ids.setdefault(service, []).append(value)
        untold = set(tables) - set(where) - absent
        holders = {
            service: where[service]
            for service in tables
            if service in where
            and (not named or where[service][0] in within)
            and not _excluded(service, question)
        }
        unchecked = sorted(
            service
            for service in columnless | untold
            if not _excluded(service, question)
            and (not named or set(tables.get(service, [])) & within or service in named)
        )
        maybe = [s for s in sorted(untold) if s in unchecked]
        if len(holders) < 2 and not (holders and maybe):
            continue  # never asked with fewer than two, nor with one the question left out
        if maybe:
            # A service that has the id's column but could not be measured may hold it as
            # well: which of them is asked, those it holds and those not told.
            asked = {**holders, **{s: (tables[s][0], "") for s in maybe}}
            services_ = [Service(name, (name,), frozenset({t})) for name, (t, _) in asked.items()]
            concept = next((m.label for m in spec.measures if m.label), "")
            return None, _ask(concept or values[0], services_, note_names(snapshot), snapshot), None
        apart = _apart(snapshot, spec, c, holders)
        if apart is not None:
            services = ", ".join(holders)
            if unchecked:
                # A service with no column for the id is not in the answer: said.
                return (
                    apart,
                    None,
                    note(
                        "service.each_unchecked",
                        services=services,
                        held="; ".join(f"{s}: {', '.join(ids[s])}" for s in holders),
                        unchecked=", ".join(unchecked),
                    ),
                )
            unheld = [v for v in values if not any(v in ids[s] for s in holders)]
            if unheld or any(len(ids[s]) < len(values) for s in holders):
                # Each part keeps every id asked; which ids each service had, and which
                # none had, is said.
                return (
                    apart,
                    None,
                    note(
                        "service.each_ids",
                        services=services,
                        held="; ".join(f"{s}: {', '.join(ids[s])}" for s in holders),
                        unheld=", ".join(unheld) or "-",
                    ),
                )
            return apart, None, note("service.each", services=services)
        services_ = [Service(name, (name,), frozenset({t})) for name, (t, _) in holders.items()]
        concept = next((m.label for m in spec.measures if m.label), "")
        return None, _ask(concept or values[0], services_, note_names(snapshot), snapshot), None
    return None, None, None


def _excluded(service: str, question: str) -> bool:
    """Whether the question leaves the service out ("AB 제외", "CD는 빼고", "EF 말고"): a
    scope the intent read of it (stated_scopes)."""
    return left_out([service], stated(question))


def _apart(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    condition: Condition,
    holders: dict[str, tuple[str, str]],
) -> QuerySpec | None:
    """`spec`'s counts once per holder service, each of its own table held to the ids as
    the condition holds them (its operator and every value, in its own column), labelled
    with the service; None when the spec is no plain count of the condition's table (a
    breakdown, a ranking, another figure or condition on it), or when a part would not be
    counted with every other condition the spec has (one on another table its table
    reaches by no join: kept_conditions.unkept) or as the measure computes (a metric's
    ratio, its time: kept_conditions.lost_shape): never split without it."""
    from core.query.kept_conditions import lost_shape, unkept

    table_id = condition.table
    metrics = {m.id: m for m in snapshot.metrics}
    asked = [*spec.filters, *(f for m in spec.measures for f in m.filters)]
    if any(isinstance(f, ConditionTree) for f in asked):
        return None  # a tree's conditions are not moved apart: asked
    filters = [f for f in spec.filters if isinstance(f, Condition)]
    if (
        spec.dimensions
        or spec.top is not None
        or spec.sort is not None
        or spec.top_per_group is not None
        or spec.funnel is not None
        or spec.over is not None
        or any(f.table == table_id and f != condition for f in filters)
    ):
        return None
    measures = []
    for service, (table, column) in holders.items():
        for m in spec.measures:
            metric = metrics.get(m.metric) if m.metric else None
            own = [f for f in m.filters if isinstance(f, Condition)]
            aggregation = metric.aggregation if metric else m.aggregation
            counted = metric.target_column if metric else m.column
            if (
                (metric.table if metric else m.table) != table_id
                or aggregation not in ("count", "count_distinct")
                or (metric is not None and metric.filters)
                or m.derive is not None
                or m.labels is not None
                or any(f.table == table_id and f != condition for f in own)
            ):
                return None
            mapped = counterpart(snapshot, table_id, counted, table) if counted else None
            if counted and mapped is None:
                return None
            # The id held in the service's own column; every condition on another table
            # (the measure's own and the spec's) kept as it is.
            moved = condition.model_copy(update={"table": table, "column": column})
            others = [f for f in own if f.table != table_id]
            measures.append(
                m.model_copy(
                    update={
                        "metric": None, "table": table, "aggregation": aggregation,
                        "column": mapped, "filters": [moved, *others],
                        "label": f"{m.label} ({service})",
                    }
                )
            )  # fmt: skip
    split = spec.model_copy(
        update={"measures": measures, "filters": [f for f in filters if f.table != table_id]}
    )
    # Each part against the measure it was split from: every condition it had, and the
    # spec's, but the id's own (moved to the service's column), still holds its rows.
    kept = [f for f in filters if f != condition]
    for part, m in zip(split.measures, [m for _ in holders for m in spec.measures], strict=True):
        held = [*(f for f in m.filters if isinstance(f, Condition) and f != condition), *kept]
        if unkept(snapshot, held, split, part) or lost_shape(snapshot, spec, m, part):
            return None  # a part that would count otherwise (a ratio as a sum): asked
    return split


def service_before_definition(
    snapshot: KnowledgeSnapshot,
    clarification: Clarification,
    question: str,
    chosen: Sequence[str] = (),
) -> Clarification | None:
    """A model's cross-service definition choices must ask for the service first.

    Ground services in their table groups, not in the model's option labels. Existing
    twin/role gates may reveal a relevant service the model omitted from its choices.
    A mixed-service calculation or an ungrounded/document choice is left alone.
    """
    from core.query.requested_service import requested_service

    person = person_words()
    if requested_service(snapshot, question, chosen) is not None:
        return None
    groups = service_groups(snapshot)
    selected: dict[str, Service] = {}
    for option in clarification.options:
        refs = [(ref.table, ref.column) for ref in option.refers if ref.table is not None]
        if len(refs) != len(option.refers) or any(table not in groups for table, _ in refs):
            return None
        names = {groups[table].name for table, _ in refs}
        if len(names) != 1:
            return None
        group = groups[refs[0][0]]
        selected.setdefault(group.name, Service(group.name, group.words, group.tables))
    if len(selected) < 2:
        return None
    discovered: dict[str, Service] = {}
    supported_by: dict[str, set[str]] = {}
    # A service choice carries no metric definition. Use the selected services'
    # tables, not only the particular metric columns the model happened to propose.
    tables = sorted({table for service in selected.values() for table in service.tables})
    for table_id in tables:
        asking, _ = service_gate(
            snapshot, question, {table_id}, person=person, columns={table_id: set()}
        )
        if asking is None:
            continue
        for option in asking.options:
            refs = [
                ref.table for ref in option.refers if ref.table is not None and ref.table in groups
            ]
            names = {groups[table].name for table in refs}
            if len(names) == 1:
                group = groups[refs[0]]
                discovered.setdefault(group.name, Service(group.name, group.words, group.tables))
                supported_by.setdefault(group.name, set()).add(groups[table_id].name)
    original = set(selected)
    for name, service in discovered.items():
        # One unrelated table must not add its own alternatives to the question.
        # Require the missing service to be supported by each original service.
        if supported_by[name] >= original:
            selected.setdefault(name, service)
    return _ask(clarification.term, list(selected.values()), note_names(snapshot), snapshot)
