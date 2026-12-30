"""Which of the metrics one word names a question means (knowledge/name_collisions.py).

A word naming several metrics of one subject defined apart ("registered gadgets": those
of one status, or every gadget of the registry) leaves the figure open: the spec engine
picks one of them, and another run picks the other. When the spec's figure is one of
them and its question says the word, it is asked back with each as an option, as a
family's member (alike_tables.family_choice) or a code set (code_set_choice) is: never
one picked silently. Not asked when the question tells them apart (it says a name only
one of them has), asks several of them, or a person's term defines the word (an earlier
answer to this very question becomes one, query/terms.term_from_option). Where the
word names no figure outside them, whichever one a spec reads is one of them: asked
before any spec is written (metric_asked, no model call).

Metrics one per service (service_choice.table_service) differ by their service: asked
which service, after the spec, among those whose table holds the columns the spec breaks
the figure down or keeps rows by; one alone left is answered.
"""

import re
from collections import Counter
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from core.knowledge.labels import labelled, table_label
from core.knowledge.model import (
    KnowledgeSnapshot,
    MetricKnowledge,
    NameCollision,
    TableKnowledge,
    TermRef,
)
from core.knowledge.name_collisions import figure_names, names_of, unit_in_label
from core.knowledge.semantics import _norm
from core.query.asked_words import asked, listed
from core.query.choices import decision_key
from core.query.kept_units import as_written
from core.query.spec import (
    ROWS_SHOWN,
    Clarification,
    Measure,
    Option,
    QuerySpec,
    column_leaves,
    condition_columns,
    required,
)


def metric_choice(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str | None = None,
    chosen: Sequence[str] = (),
) -> tuple[QuerySpec, Clarification | None]:
    """The spec as it is, and the question to ask back when its figure is one of the
    metrics a word of the question names apart (module docstring). A service the question
    names or the person picked (`chosen`, latest first) keeps its members alone."""
    if not snapshot.name_collisions or not question:
        return spec, None
    said = _norm(question)
    defined = {_norm(w) for t in snapshot.terms for w in [t.term, *t.synonyms] if w.strip()}
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    measured = {m.metric for m in spec.measures if m.metric}
    tables = {t.id: t for t in snapshot.tables}
    shown = _rows_shown(spec, said)
    for collision in snapshot.name_collisions:
        if not _occurrences(collision.word, said) or collision.word in defined:
            continue
        members = _named_so(collision, valid, tables)
        read = [m for m in members if m.id in measured]
        if len(members) < 2 or len(read) != 1:
            continue
        [spec_s] = read
        if _told_apart(spec_s, members, collision, said, tables, shown) or _condition_said(
            snapshot, spec_s, members, said
        ):
            continue  # the question says the name, or the condition, only it has
        members = _carrying(snapshot, spec, spec_s, members)
        members = _one_per_copy(snapshot, _within_picked(snapshot, members, question, chosen))
        members = _one_per_computation(snapshot, members, spec_s)
        if len(members) < 2:
            continue  # no other can give the figure as the spec breaks it down
        return spec, _ask(snapshot, collision, members)
    return spec, None


def _named_so(
    collision: NameCollision,
    valid: Mapping[str, MetricKnowledge],
    tables: Mapping[str, TableKnowledge],
) -> list[MetricKnowledge]:
    """The metrics a word was found to name, but those it is only the unit of: knowledge
    published before a unit was told from a name (name_collisions.figure_names) has some."""
    members = [valid[i] for i in collision.metrics if i in valid]
    return [
        m
        for m in members
        if collision.word in figure_names(m, tables) or collision.word not in names_of(m)
    ]


def _one_per_computation(
    snapshot: KnowledgeSnapshot, members: list[MetricKnowledge], spec_s: MetricKnowledge
) -> list[MetricKnowledge]:
    """The members with those that compute the same figure made one (the same table,
    aggregation, conditions and denominator under other names): asked to choose between
    them, a person picks between two names of one number. The spec's own stands for its
    computation; any other, the first listed."""
    from core.knowledge.namesakes import _computes

    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    tables = {t.id: t for t in snapshot.tables}
    mine = _computes(spec_s, valid, tables)
    kept: dict[tuple, MetricKnowledge] = {}
    for m in members:
        key = _computes(m, valid, tables)
        if key == mine:
            kept[key] = spec_s
        else:
            kept.setdefault(key, m)
    return [m for m in members if any(m is k for k in kept.values())]


def _carrying(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    chosen: MetricKnowledge,
    members: list[MetricKnowledge],
) -> list[MetricKnowledge]:
    """The members whose table holds every column the spec breaks the figure down or keeps
    rows by on the chosen one's table (service_choice._carries), the chosen one first."""
    from core.query.service_choice import _carries

    columns = _kept_by(spec, chosen)
    return [chosen] + [
        m
        for m in members
        if m.id != chosen.id and all(_carries(snapshot, chosen.table, c, m.table) for c in columns)
    ]


def _kept_by(spec: QuerySpec, chosen: MetricKnowledge) -> set[str]:
    """The columns of the chosen one's table the spec breaks the figure down or keeps its rows
    by: each one a tree or a breakdown by labels reads, its numbers' too, and those the chosen
    one's own rows are kept by."""
    conditions = [
        *spec.filters,
        *(f for m in spec.measures if m.metric == chosen.id for f in m.filters),
        *(b.when for d in spec.dimensions if d.labels for b in d.labels.branches),
    ]
    return {d.column for d in spec.dimensions if d.table == chosen.table and d.column} | {
        column for f in conditions for t, column in condition_columns(f) if t == chosen.table
    }


def _answering(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    chosen: MetricKnowledge,
    others: list[MetricKnowledge],
) -> list[MetricKnowledge]:
    """Those of `others`, each of another table, that can be read as the spec asks the chosen
    one: whose table holds what its rows are kept or broken down by (_carrying), or whose rows
    are many to one of its table's ("the spring batch's rate" is of the batch's gadgets as of
    the batch: a summary's every column is each of its rows'). A column the two tables are
    joined by is one, and what dates the chosen one's rows is the date of the other's own,
    whatever each table calls it."""
    from core.query.service_choice import _carries

    columns = _kept_by(spec, chosen)
    shared: dict[str, set[str]] = {o.table: set() for o in others}
    many: set[str] = set()
    for j in snapshot.joins:
        if j.parent_table == chosen.table and j.child_table in shared:
            shared[j.child_table] |= {parent for _, parent in j.pairs}
            many |= {j.child_table} if j.cardinality != "1:1" else set()
        elif j.child_table == chosen.table and j.parent_table in shared:
            shared[j.parent_table] |= {child for child, _ in j.pairs}

    def holds(o: MetricKnowledge, column: str) -> bool:
        return (
            column in shared[o.table]
            or (column == chosen.time_column and o.time_column is not None)
            or _carries(snapshot, chosen.table, column, o.table)
        )

    return [o for o in others if o.table in many or all(holds(o, c) for c in columns)]


def _within_picked(
    snapshot: KnowledgeSnapshot,
    members: list[MetricKnowledge],
    question: str,
    chosen: Sequence[str],
) -> list[MetricKnowledge]:
    """The members on the service the question names (or,
    for a part asked apart, the person did), else on the one the latest pick of the
    conversation (`chosen`) is a table of: a service picked is asked no more, its own
    figures are."""
    from core.query.requested_service import requested_service

    scope = requested_service(snapshot, question, chosen)
    if scope is not None:
        return [m for m in members if _copy_ids(snapshot, m.table) & scope.tables]
    return members


def _copy_ids(snapshot: KnowledgeSnapshot, table_id: str) -> set[str]:
    """The table and its region copies: its family's members of its own service."""
    from core.query.service_choice import _copies, table_service

    service = table_service(snapshot, table_id)
    return {table_id} | {
        t.id for t in _copies(snapshot, table_id) if table_service(snapshot, t.id) == service
    }


def _one_per_copy(
    snapshot: KnowledgeSnapshot, members: list[MetricKnowledge]
) -> list[MetricKnowledge]:
    """The members with those on a region's copy of another's table (_copy_ids), or on
    its own table, defined as it is (but for the table) made one, the first kept: one
    figure split by region is one option, never one per copy; one figure written twice
    (a sum over the rows holding it and their average, namesakes.per_row, stored as a
    collision otherwise) is one too."""
    from core.knowledge.namesakes import _computes

    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    # A copy's count of its rows by another key is the same figure (namesakes.py).
    tables = {t.id: t for t in snapshot.tables}

    def definition(m: MetricKnowledge) -> tuple:
        own, over = _computes(m, valid, tables)
        return (own[1:], over[1:] if isinstance(over, tuple) else over)

    kept: list[MetricKnowledge] = []
    for m in members:
        if not any(
            (k.table == m.table or m.table in _copy_ids(snapshot, k.table))
            and definition(k) == definition(m)
            for k in kept
        ):
            kept.append(m)
    return kept


def _by_service(
    snapshot: KnowledgeSnapshot, members: list[MetricKnowledge]
) -> dict[str, list[MetricKnowledge]] | None:
    """The members by their table's service, in their order, each service called as a
    service question calls it (service_choice.service_names, its own term where none tells
    the services apart); None when one is of none."""
    from core.query.service_choice import service_names, table_service

    found: dict[str, list[MetricKnowledge]] = {}
    for m in members:
        service = table_service(snapshot, m.table)
        if service is None:
            return None
        found.setdefault(service, []).append(m)
    named = service_names(snapshot, [group[0].table for group in found.values()])
    if named is None or len(set(named)) != len(named):
        return found
    return dict(zip(named, found.values(), strict=True))


def _services(snapshot: KnowledgeSnapshot, members: list[MetricKnowledge]) -> list[str] | None:
    """Each member's service as a service question names it (service_choice.service_names),
    when the members differ by service alone: one each, all apart. None otherwise."""
    from core.query.service_choice import service_names

    found = service_names(snapshot, [m.table for m in members])
    if found is None or len(set(found)) != len(found):
        return None
    return found


def _told_apart(
    m: MetricKnowledge,
    members: list[MetricKnowledge],
    collision: NameCollision,
    said: str,
    tables: Mapping[str, TableKnowledge],
    shown: Container[int] = (),
) -> bool:
    """Whether the question (`said`, normalised) says a name only `m` of `members` has,
    longer than the word they share, or the unit only it is in (`shown`: _units_said)."""
    rest = [o for o in members if o.id != m.id]
    own = figure_names(m, tables) - set().union(*(figure_names(o, tables) for o in rest))
    return any(n in said for n in own if len(n) > len(collision.word)) or _unit_said(
        m, rest, said, tables, shown
    )


# An amount right before a unit ("30 minutes", "1,000 usd", "3-5 days"): it measures something
# of the question's own. A year is none ("2026 usd revenue").
_AMOUNT = re.compile(r"(?<![a-z0-9_.,])(?!(?:19|20)\d\d\s*$)\d[\d.,]*\+?\s*$")


def _units_said(
    members: Sequence[MetricKnowledge],
    said: str,
    tables: Mapping[str, TableKnowledge],
    shown: Container[int] = (),
) -> set[str]:
    """Those of `members` whose unit the question (`said`, normalised) says: the one its label
    ends with, by which none of the others is called ("USD revenue" of the revenue in USD and
    the one in KRW). An amount's unit is the amount's ("shows under 30 minutes", "the last 7
    days"), whatever the figure is in; a number of `shown` is no amount, but how many rows are
    asked for ("the top 10 USD revenue stores": _rows_shown)."""

    def of_figure(at: int) -> bool:
        amount = _AMOUNT.search(said[:at])
        number = amount[0].strip() if amount else ""
        return amount is None or (number.isdigit() and int(number) in shown)

    found = set()
    for m in members:
        others = set().union(*(names_of(o) for o in members if o.id != m.id))
        for unit in names_of(m) - figure_names(m, tables) - others:
            if any(of_figure(at) for at in _occurrences(unit, said)):
                found.add(m.id)
    return found


def _rows_shown(spec: QuerySpec, said: str) -> set[int]:
    """The numbers of the question (`said`, normalised) that are how many rows `spec` shows
    (the first n, of all or of each group) and nothing else: said once, and neither read by
    another field of it (a condition, a period) nor in the words it quotes for what bounds the
    rows counted (stated)."""
    ranked = [spec.top, spec.top_per_group, spec.over.top if spec.over else None]
    counts = {r.n for r in ranked if r is not None}
    if not counts:
        return set()

    def read(value: Any) -> list[str]:
        if isinstance(value, dict):
            return [x for v in value.values() for x in read(v)]
        if isinstance(value, list):
            return [x for v in value for x in read(v)]
        return [f"{value:g}" if isinstance(value, float) else str(value)]

    n = {"n": True}
    leave = {"top": n, "top_per_group": n, "over": {"top": n}}
    held = read(as_written(spec).model_dump(exclude=leave))  # (what turns a unit is no count)
    held += [number for s in spec.stated for number in re.findall(r"\d+", s.quote)]
    return {
        c
        for c in counts
        if str(c) not in held and len(re.findall(rf"(?<![\d.,]){c}(?![.,]?\d)", said)) == 1
    }


def _unit_said(
    m: MetricKnowledge,
    others: Iterable[MetricKnowledge],
    said: str,
    tables: Mapping[str, TableKnowledge],
    shown: Container[int] = (),
) -> bool:
    """Whether the question says `m`'s unit and none of `others`' (_units_said). A unit names
    no figure (name_collisions.figure_names), so it is never the word asked about; beside one,
    it says which. Two of them said leave it open ("in KRW, not USD")."""
    return _units_said([m, *others], said, tables, shown) == {m.id}


def _condition_said(
    snapshot: KnowledgeSnapshot, m: MetricKnowledge, members: list[MetricKnowledge], said: str
) -> bool:
    """Whether the question (`said`, normalised) names a condition only `m` of `members`
    has: the column of one of its conditions (its label or its name) and one of that
    condition's values, where no other member has a condition on that table's column (a
    part saying "단말 상태(state)" and its value is not asked which of three tables'
    "등록 단말 수" it means)."""
    for f in m.filters:
        if any(
            any(g.column == f.column for g in o.filters) and o.table == m.table
            for o in members
            if o.id != m.id
        ):
            continue
        names = {_norm(f.column), _norm(labelled(snapshot, m.table, f.column))} - {""}
        values = f.value if isinstance(f.value, list) else [f.value]
        if any(_occurrences(n, said) for n in names) and any(
            v.strip() and _occurrences(_norm(v), said) for v in values
        ):
            return True
    return False


def _occurrences(word: str, said: str) -> list[int]:
    """Where the word is said as whole words (normalised text): its starts. What follows a
    letter and an apostrophe ends the word before it (BIRD-Interact m1 robot_7: "each robot's
    cycle time" was asked which figure "s" means)."""
    pattern = rf"(?<![0-9a-z가-힣])(?<![0-9a-z]['\u2019]){re.escape(word)}(?![0-9a-z])"
    return [m.start() for m in re.finditer(pattern, said)]


def _vocabulary(snapshot: KnowledgeSnapshot) -> set[str]:
    """The words the knowledge names its figures and fields by: metrics' names, tables'
    and columns' labels and synonyms (normalised, word by word)."""
    found = [w for m in snapshot.metrics for w in [m.label, *m.synonyms]]
    for t in snapshot.tables:
        found.append(t.label)
        found += [w for c in t.columns for w in [c.label, *c.synonyms]]
    return {word for w in found if w.strip() for word in _norm(w).split()}


def _qualified(
    said: str, start: int, words: set[str], scopes: Iterable[str], vocabulary: set[str]
) -> bool:
    """Whether the word said at `start` follows a word of its own phrase that names none
    of the metrics (`words`) nor a service but is a word the knowledge names fields by:
    "보고 대기 단말 수" is another figure than "대기 단말 수" ("지난주" qualifies none)."""
    before = said[:start]
    if not before.endswith(" "):
        return False
    tokens = before.split()
    if not tokens:
        return False
    word = tokens[-1]
    if word in words or any(ch.isdigit() for ch in word):
        return False
    # Only a word the knowledge itself names a field by qualifies ("보고"): one carrying an
    # ending ("단말별", "지역의") is none of the knowledge's words, whatever ending it is.
    return word in vocabulary and not any(word == _norm(s) for s in scopes)


def metric_asked(snapshot: KnowledgeSnapshot, question: str) -> Clarification | None:
    """Before any spec is written, the question metric_choice would ask back, where the
    knowledge alone decides it: the question says one collision's word, which no term
    defines and no valid metric outside the collision is named by (so whichever figure
    of that word a spec reads is one of them), and no name only one of them has. None
    otherwise, or when it says more than one such word (a spec decides then, and
    metric_choice after it, as before)."""
    if not snapshot.name_collisions or not question:
        return None
    said = _norm(question)
    defined = {_norm(w) for t in snapshot.terms for w in [t.term, *t.synonyms] if w.strip()}
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    from core.query.requested_service import requested_service

    found = []
    # Match the catalog and post-authoring guard: a part can narrow the original scope.
    selected = requested_service(snapshot, question)
    scopes = selected.names if selected is not None else ()
    held = selected.tables if selected is not None else frozenset()
    vocabulary = _vocabulary(snapshot)
    tables = {t.id: t for t in snapshot.tables}
    for collision in snapshot.name_collisions:
        at = _occurrences(collision.word, said)
        if not at or collision.word in defined:
            continue
        members = _named_so(collision, valid, tables)
        named = {m.id for m in valid.values() if collision.word in figure_names(m, tables)}
        if len(members) < 2 or named - {m.id for m in members}:
            continue
        if any(
            _told_apart(m, members, collision, said, tables)
            or _condition_said(snapshot, m, members, said)
            for m in members
        ):
            continue
        if _units_said(members, said, tables, range(1, ROWS_SHOWN + 1)):
            # Two of them: both may be asked for, or one and not the other. One right after a
            # number: an amount's, or how many rows are asked for. The spec reads which.
            continue
        if any(
            len(n) > len(collision.word) and collision.word in n and _occurrences(n, said)
            for m in valid.values()
            for n in names_of(m)
        ):
            continue  # a longer phrase said names a metric of its own
        words = {w for m in members for n in names_of(m) for w in n.split()}
        if any(_qualified(said, start, words, scopes, vocabulary) for start in at):
            continue  # said with a word naming none of them: the spec reads what it means
        if held:
            members = [m for m in members if m.table in held]
        members = _one_per_copy(snapshot, members)
        if len(members) < 2:
            continue  # the service named leaves one, or none: the spec decides
        if (
            _services(snapshot, members) is not None
            or len(_by_service(snapshot, members) or {}) > 1
        ):
            # Of several services: the spec's service and breakdown decide (service_choice,
            # metric_choice).
            continue
        if not held and _role_elsewhere(snapshot, members):
            # The figures one service's, of a role other services hold too (concept_roles):
            # whether every service is asked for is the spec's reading (stated_scopes), not
            # known before one is written. Which service decides first (service_choice), the
            # definitions after it, among that service's.
            continue
        found.append((collision, members))
    if len(found) != 1:
        return None
    return _ask(snapshot, *found[0])


def _role_elsewhere(snapshot: KnowledgeSnapshot, members: list[MetricKnowledge]) -> bool:
    """Whether a column the metrics are defined by is a role binding whose role another
    service's table holds too (concept_roles)."""
    from core.knowledge.concept_roles import role_of, service_groups

    groups = service_groups(snapshot)
    for m in members:
        own = groups.get(m.table)
        for column in {m.target_column, *(f.column for f in m.filters)} - {None}:
            concept = role_of(snapshot, m.table, column or "")
            if concept is not None and any(
                b.table in groups and groups[b.table] != own for b in concept.role_bindings
            ):
                return True
    return False


def _word(collision: NameCollision, members: list[MetricKnowledge]) -> str:
    """The word as a metric writes it (its label or a synonym), not normalised."""
    for m in members:
        for written in [m.label, *m.synonyms]:
            if _norm(written) == collision.word:
                return written.strip()
    return collision.word


def metric_conditions(snapshot: KnowledgeSnapshot, m: MetricKnowledge) -> str:
    def value(v: str | list[str]) -> str:
        return ", ".join(v) if isinstance(v, list) else v

    return ", ".join(
        f"{labelled(snapshot, m.table, f.column)} {f.op} {value(f.value)}" for f in m.filters
    )


def metric_option(snapshot: KnowledgeSnapshot, word: str, m: MetricKnowledge) -> Option:
    where = table_label(snapshot, m.table)
    conditions = metric_conditions(snapshot, m)
    label = f"{m.label} ({where})"
    refers = [
        TermRef(
            table=m.table,
            column=f.column,
            values=f.value if isinstance(f.value, list) else [f.value],
        )
        for f in m.filters
        if f.op in ("=", "in")
    ] or [TermRef(table=m.table, column=m.target_column)]
    return Option(
        label=label,
        description=m.description or (f"{where}: {conditions}" if conditions else where),
        meaning=f"'{word}'은(는) {where}의 {m.label}({m.id})"
        + (f", 조건 {conditions}" if conditions else ", 조건 없음"),
        refers=refers,
    )


def _ask(
    snapshot: KnowledgeSnapshot, collision: NameCollision, members: list[MetricKnowledge]
) -> Clarification:
    word = _word(collision, members)
    options = [metric_option(snapshot, word, m) for m in members]
    services = _services(snapshot, members)
    if services is not None:
        # Metrics apart by their service alone: which service, as service_choice asks.
        options = [
            o.model_copy(update={"label": s}) for o, s in zip(options, services, strict=True)
        ]
        return Clarification(
            kind="choice",
            term=word,
            question=asked("service", options=", ".join(services)),
            options=options,
        )
    spread = _by_service(snapshot, members)
    if spread is not None and len(spread) > 1:
        # Of several services, some with more than one: the service first (one option
        # each, its tables), its own metrics asked after it is picked (_within_picked).
        return _service_asked(snapshot, word, spread)
    return Clarification(
        kind="choice",
        term=word,
        question=asked("metric", word=word, options=", ".join(o.label for o in options)),
        options=options,
    )


def _service_asked(
    snapshot: KnowledgeSnapshot, word: str, spread: dict[str, list[MetricKnowledge]]
) -> Clarification:
    """Which service, among those the metrics of the word are of: an option a service,
    referring to its members' tables (a region's copies one: _one_per_copy's first)."""
    options = []
    for service, members in spread.items():
        tables = list(dict.fromkeys(m.table for m in members))
        shown = listed([table_label(snapshot, t) for t in tables])
        options.append(
            Option(
                label=service,
                description=asked("service_rows", options="", word=service, tables=shown),
                refers=[TermRef(table=t) for t in tables],
            )
        )
    return Clarification(
        kind="choice",
        term=word,
        question=asked("service", options=", ".join(spread)),
        options=options,
    )


def asks_service(asking: Clarification) -> bool:
    """Whether a question back asks which service (its options refer to tables alone)."""
    refs = [r for o in asking.options for r in o.refers]
    return bool(refs) and all(r.table and not r.column and not r.values for r in refs)


# The option picked on the immediately preceding question. It can resolve only the
# same choice, issued again from the current visible knowledge below.
metric_reply: ContextVar[tuple[Clarification, Option] | None] = ContextVar(
    "metric_reply", default=None
)


def answered_namesake(snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str) -> QuerySpec:
    """A writer can repeat the stored choice itself, before the host visits its metric gate. Not
    of a reply in words: what else it asks for a writer that asks again has not written."""
    from core.query.told_parts import took_in_words

    picked = metric_reply.get()
    if (
        picked is None
        or spec.answerable
        or spec.clarify is None
        or not _same_metric_choice(picked[0], spec.clarify)
        or spec.parts
        or spec.unsupported
        or spec.refused_for
        or spec.lacks
        or spec.chat
        or took_in_words()
    ):
        return spec
    proposed = spec.model_copy(update={"answerable": True, "clarify": None})
    # Rebuild the host's decision without consuming the reply. A model can repeat
    # the old question verbatim even after the underlying alternatives have changed.
    with metric_reply.set(None):
        _, asking, _ = namesake_choice(snapshot, proposed, question)
    return proposed if asking is not None and _picked_measure(snapshot, proposed, asking) else spec


def _same_metric_choice(first: Clarification, current: Clarification) -> bool:
    # Keep the identity of the question as well as its possible calculations.
    return (
        first.kind == current.kind == "choice"
        and first.term == current.term
        and first.reads_as == current.reads_as
        and not (
            first.also
            or current.also
            or first.unit
            or current.unit
            or first.outside
            or current.outside
        )
        and (key := decision_key(first)) is not None
        and key == decision_key(current)
    )


def _picked_measure(snapshot: KnowledgeSnapshot, spec: QuerySpec, asking: Clarification) -> bool:
    reply = metric_reply.get()
    if reply is None or len(spec.measures) != 1 or not _same_metric_choice(reply[0], asking):
        return False
    measure = spec.measures[0]
    if asking.reads_as != "stored" or spec.over is not None:
        return False
    if not measure.metric or measure.model_dump(
        exclude_defaults=True, exclude={"metric", "label", "decimals", "given_in"}
    ):
        return False
    # The writer must already be computing the metric the user picked. Its word or
    # its target column alone cannot distinguish an average from a maximum.
    metric = next(
        (m for m in snapshot.metrics if m.id == measure.metric and m.status == "valid"), None
    )
    if metric is None or metric.filters or metric.divide_by or not metric.target_column:
        return False
    selected = reply[1]
    expected = metric_option(snapshot, asking.term, metric)
    return (
        selected in asking.options
        and selected == expected
        and bool(selected.refers)
        and all(
            ref.table == metric.table and ref.column == metric.target_column and not ref.values
            for ref in selected.refers
        )
    )


def namesake_choice(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> tuple[QuerySpec, Clarification | None, str | None]:
    """A spec's metric that has alternatives on its own table the question's words name too (runs
    otherwise read one figure or another by the model's pick among one table's "구성 성공률"): the
    one a decided definition pair or a person's term picks, else the question asked back, an option
    per distinct definition. Each alternative is a valid metric of the table computing otherwise, of
    a name collision or a definition pair with the spec's, that the question names (_named_by: a
    name both have, or a word of its names few of the catalog's metrics have, "성공률" of "구성
    성공률"; never a word most figures are named with, "단말" of "단말 성공률"); one the question
    tells apart (a name only the spec's has) is none. metric_choice decides first where the question
    says a collision's own word. Not asked when the question's own words, as the spec wrote them (a
    term it assumed that the question says), state the spec's metric's definition and no
    alternative's (_stated); a model's assumption the question does not say settles nothing.

    The spec, edited when a pick was made; the question to ask back; the label of the
    metric picked, if one was (its note). Asked back, the spec says it as its own
    question (answerable false, its clarify the question): the readings are then compared
    by edits alone and answered when they give one figure (answer._options_agree)."""
    if not question:
        return spec, None, None
    from core.knowledge.namesakes import _computes

    said = _norm(question)
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    spread: Counter[str] | None = None
    tables = {t.id: t for t in snapshot.tables}
    shown = _rows_shown(spec, said)
    for index, measure in enumerate(spec.measures):
        chosen = valid.get(measure.metric or "")
        if chosen is None:
            continue
        related = {
            i for p in snapshot.definition_pairs if chosen.id in p.metrics for i in p.metrics
        }
        for collision in snapshot.name_collisions:
            if chosen in (named := _named_so(collision, valid, tables)):
                related |= {m.id for m in named}
        # A count of the rows by another key is the spec's own figure (namesakes.py).
        mine = _computes(chosen, valid, tables)
        # A namesake the spec reads as another of its measures is read beside this one on
        # purpose, never another reading of it: a sum of three costs the person defined
        # (maintenance, cleaning, replacement) was asked which one of them it meant, again
        # after they said all three (2026-12-04, BIRD-Interact lite), as _across keeps.
        beside = {m.metric for i, m in enumerate(spec.measures) if i != index and m.metric}
        alternatives: dict[tuple, MetricKnowledge] = {}
        for i in sorted(related - {chosen.id} - beside):
            m = valid.get(i)
            if m is None or m.table != chosen.table or _computes(m, valid, tables) == mine:
                continue
            spread = spread if spread is not None else _word_spread(valid.values(), tables)
            common = max(len(related), SPECIFIC_SHARE * len(valid))
            specific = {w for w, n in spread.items() if n <= common}
            if _named_by(said, chosen, m, specific, tables):
                alternatives.setdefault(_computes(m, valid, tables), m)
        if not alternatives:
            across = _across(snapshot, spec, index, chosen, valid, said)
            if across is not None:
                return across
            continue
        others = set().union(*(figure_names(m, tables) for m in alternatives.values()))
        own = figure_names(chosen, tables)
        if any(n in said for n in own - others if n) or _unit_said(
            chosen, alternatives.values(), said, tables, shown
        ):
            continue  # the question says a name, or the unit, only the spec's has
        members = [chosen, *alternatives.values()]
        picked = _decided(snapshot, members) or _by_term(snapshot, members, said)
        if picked is not None:
            if picked.id == chosen.id:
                continue
            measures = list(spec.measures)
            measures[index] = measure.model_copy(update={"metric": picked.id})
            return spec.model_copy(update={"measures": measures}), None, picked.label
        if _stated(snapshot, spec, index, chosen, list(alternatives.values()), valid, said):
            continue  # the spec's own conditions say the spec's metric's definition
        word = next((n for n in own & others if n in said), chosen.label)
        options = [metric_option(snapshot, word, m) for m in members]
        asking = Clarification(
            kind="choice",
            term=word,
            question=asked("metric", word=word, options=", ".join(o.label for o in options)),
            options=options,
        )
        if _picked_measure(snapshot, spec, asking):
            continue
        return spec.model_copy(update={"answerable": False, "clarify": asking}), asking, None
    return spec, None, None


def _across(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    index: int,
    chosen: MetricKnowledge,
    valid: dict[str, MetricKnowledge],
    said: str,
) -> tuple[QuerySpec, Clarification | None, str | None] | None:
    """The spec's metric beside another table's of a definition pair with it (a campaign table's
    "단말 업데이트 성공률" and the devices' "업데이트 완료율", one figure or the other as the model
    picked). The person's words decide: the one the question (`said`, normalised) names, by a whole
    name or its table's label, the spec's own kept when the question names it. The model's label for
    the measure is no one's choice ("요약 테이블 기준" does not move the answer to the rows by a
    label): when the question names neither and the label says a specific word (few of the catalog's
    metrics are named with it: _word_spread) of another's names and none of the spec's, the question
    is asked back, never switched, unless a person ruled on the pair (their ruling read). One that
    cannot be read as the spec asks this one is no other reading of the figure to ask about
    (_answering): "customers whose debt ratio is over 0.5", counted where that ratio is kept, is
    none of the other tables' counts of customers. None: nothing tells them apart."""
    others = [
        valid[i]
        for i in dict.fromkeys(
            i for p in snapshot.definition_pairs if chosen.id in p.metrics for i in p.metrics
        )
        if i != chosen.id and i in valid and valid[i].table != chosen.table
    ]
    measure = spec.measures[index]
    # A partner on a table another of the spec's measures reads (or a region copy of it,
    # _copy_ids) is that measure's own figure, read beside this one on purpose: never
    # another reading of this one (eval V: each service's device count side by side, one's
    # label saying a word of another service's count's names, was asked back).
    read_beside = {
        valid[m.metric].table if m.metric in valid else m.table
        for i, m in enumerate(spec.measures)
        if i != index
    }
    beside = set().union(*(_copy_ids(snapshot, t) for t in read_beside if t))
    others = [o for o in others if o.table not in beside]
    if not others:
        return None

    def switched(picked: MetricKnowledge) -> tuple[QuerySpec, None, str] | None:
        if picked.id == chosen.id:
            return None
        measures = list(spec.measures)
        measures[index] = measure.model_copy(update={"metric": picked.id})
        return spec.model_copy(update={"measures": measures}), None, picked.label

    tables = {t.id: t for t in snapshot.tables}

    def says(m: MetricKnowledge) -> bool:
        table = _norm(table_label(snapshot, m.table))
        return any(n and _occurrences(n, said) for n in [*figure_names(m, tables), table])

    if says(chosen) or _unit_said(chosen, others, said, tables, _rows_shown(spec, said)):
        return None  # the person named the spec's figure, its table or its unit
    saying = [o for o in others if says(o)]
    if len(saying) == 1:
        return switched(saying[0])
    if not measure.label:
        return None
    spread = _word_spread(valid.values(), tables)
    common = max(len(others) + 1, SPECIFIC_SHARE * len(valid))
    specific = {w for w, n in spread.items() if n <= common}
    label_words = _words(_norm(measure.label)) & specific

    mine = _figure_words(chosen, tables)
    named = saying or [o for o in others if label_words & (_figure_words(o, tables) - mine)]
    if not named:
        return None
    # What would be asked a person has ruled on: their ruling.
    picked = _decided(snapshot, [chosen, *named])
    if picked is not None:
        return switched(picked)
    if not saying:
        named = _answering(snapshot, spec, chosen, named)
        if not named:
            return None
    word = measure.label
    options = [metric_option(snapshot, word, m) for m in [chosen, *named]]
    asking = Clarification(
        kind="choice",
        term=word,
        question=asked("metric", word=word, options=", ".join(o.label for o in options)),
        options=options,
    )
    return spec.model_copy(update={"answerable": False, "clarify": asking}), asking, None


@dataclass(frozen=True)
class Quantity:
    """A number the question says as a measure's quantity, the comparison it says with it
    (None: none), and whether it is the share's denominator's."""

    value: float
    op: str | None
    denominator: bool = False


def _written(value: float) -> list[str]:
    """How a number may be written: 15.0 as "15" and "15.0"."""
    whole = f"{value:g}"
    return list(dict.fromkeys([whole, str(value)]))


def said_quantities(question: str, spec: QuerySpec, measure: Measure) -> list[Quantity]:
    """The numbers the question says as the measure's quantity, each with the comparison it
    says with it ("15분 이상": >=, "15분 넘게": >, "at least 15 minutes": >=; None when it
    says none): the stated numbers at the measure's places (Measure.stated) whose quote is
    the question's (condition_coverage.numbers) and whose number the quote writes. A number
    of a date, a period's length or a count of rows is none the model writes; one it wrote
    from other words is none of this question's."""
    from core.query.condition_coverage import numbers

    said = numbers(question, spec)
    found: list[Quantity] = []
    for place in measure.stated:
        q = said.get(place)
        if q is None or q.value is None:
            continue
        quote = re.sub(r"\s+", "", q.quote)
        if not any(
            re.search(rf"(?<![\d.]){re.escape(n)}(?!\.?\d)", quote) for n in _written(q.value)
        ):
            continue
        found.append(Quantity(q.value, q.op, q.of == "denominator"))
    return found


def _implied(chosen_op: str, chosen_value: float, op: str, value: float) -> bool:
    """Whether every row `op value` holds is one `chosen_op chosen_value` holds: the
    question's condition narrows the metric's own (late >= 15 within late > 0)."""
    if chosen_op in (">", ">=") and op in (">", ">="):
        return value > chosen_value or (value == chosen_value and (chosen_op == ">=" or op == ">"))
    if chosen_op in ("<", "<=") and op in ("<", "<="):
        return value < chosen_value or (value == chosen_value and (chosen_op == "<=" or op == "<"))
    return False


def threshold_choice(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str | None = None,
    *,
    reader: str | None = None,
) -> tuple[QuerySpec, Clarification | None]:
    """A spec's metric, or the metric it divides by, read at one threshold of a measure beside its
    other readings (knowledge/thresholds.py, definitions.threshold_pairs: "지연된 항공편 비율" read
    at 0 minutes where 15 reads another share). Readings are values, the person's comparison their
    own ("15분 이상" is >= 15, not "> 15"):

    - a measure whose own conditions already compare that column says the threshold
      itself: as written;
    - a quantity said as the measure's (said_quantities) with the reading's comparison,
      or none: that reading; with another comparison, the metric kept and the question's
      condition written beside it, where it narrows the metric's own (a numerator); else
      asked;
    - none said: the one a person ruled the project's; else asked, one option a reading.

    The metric a measure divides by is read so too, its threshold said apart."""
    from core.knowledge.definitions import threshold_pairs
    from core.knowledge.thresholds import threshold
    from core.query.spec import Condition

    if not question:
        return spec, None
    from core.knowledge.forms import question_language

    # The host-selected response language takes precedence over the question's.
    reader = reader or question_language(question, snapshot.base_language)
    pairs = threshold_pairs(snapshot)
    tables = {t.id: t for t in snapshot.tables}
    by_id = {m.id: m for m in snapshot.metrics}

    def at(m: MetricKnowledge) -> tuple[str, str, float]:
        found = threshold(m, tables[m.table])
        assert found is not None
        f = m.filters[found[0]]
        return f.column, f.op, found[1]

    for index in range(len(spec.measures)):
        for slot in ("metric", "divide_by"):
            measure = spec.measures[index]
            chosen = by_id.get(getattr(measure, slot) or "")
            if chosen is None:
                continue
            if slot == "metric" and measure.divide_by in (None, chosen.divide_by):
                # The spec dividing a rate by the rate's own denominator again reads the
                # rate (the plan divides once, nothing asked).
                unfolded = _as_count_over(snapshot, chosen, pairs, tables)
                if unfolded is not None:
                    # A rate read as its count over its denominator: the count's readings
                    # and sides are the rate's ("출발 지연 비율", of no reading of its own, is
                    # not answered at one reading with nothing asked).
                    measure = measure.model_copy(
                        update={"metric": unfolded.id, "divide_by": chosen.divide_by}
                    )
                    measures = list(spec.measures)
                    measures[index] = measure
                    spec = spec.model_copy(update={"measures": measures})
                    chosen = unfolded
            members = [
                chosen,
                *(b if a.id == chosen.id else a for a, b in pairs if chosen.id in (a.id, b.id)),
            ]
            if slot == "metric" and threshold(chosen, tables[chosen.table]) is not None:
                members = _with_sides(snapshot, chosen, members, tables, at)
            # Each reading divides by its own side's denominator: the measure's, read on that side's
            # column where it reads the chosen one's (never the arrival count over the departures
            # with a delay: [1/3, 1] for [1/3, 1/2]); a side with no such denominator is no option.
            denominators: dict[str, str | None] = {}
            if (
                slot == "metric"
                and measure.divide_by
                and threshold(chosen, tables[chosen.table]) is not None
            ):
                for m in members:
                    denominators[m.id] = _side_denominator(
                        snapshot, measure.divide_by, at(chosen)[0], at(m)[0]
                    )
                members = [m for m in members if denominators[m.id] is not None]
            if len(members) < 2:
                continue
            name, chosen_op, chosen_value = at(chosen)
            # A side the question names ("출발", "도착"): its figures alone.
            sides = {at(m)[0] for m in members}
            if len(sides) > 1:
                said_side = _sides_said(question, tables[chosen.table], sides)
                if said_side is not None:
                    members = [m for m in members if at(m)[0] == said_side]
                    if chosen not in members:
                        chosen = next((m for m in members if at(m)[2] == chosen_value), members[0])
                        name, chosen_op, chosen_value = at(chosen)
                        if len(members) == 1:
                            measures = list(spec.measures)
                            measures[index] = measure.model_copy(
                                update={slot: chosen.id, **_over(denominators, chosen)}
                            )
                            spec = spec.model_copy(update={"measures": measures})
                            continue
            sides = {at(m)[0] for m in members}
            if (
                len(sides) > 1
                and slot == "metric"
                and _both_asked(question, tables[chosen.table], sides, spec)
            ):
                return _both_sides(
                    snapshot, spec, index, measure, chosen, members, tables, at, denominators,
                    said_quantities(question, spec, measure),
                    reader,
                )  # fmt: skip
            if slot == "metric" and any(
                c.column == name and c.table == chosen.table for c in column_leaves(measure.filters)
            ):
                continue  # the spec states its own comparison of the column
            quantities = said_quantities(question, spec, measure)
            # A quantity is the side's it qualifies, never the other's ("15분 초과 … 를 0분
            # 초과 … 로 나눈" read as 15 on both gives 1 for 1/3).
            if measure.divide_by:
                quantities = [q for q in quantities if q.denominator == (slot == "divide_by")]
            elif slot == "divide_by":
                quantities = []
            said = {q.value: q.op for q in quantities}
            if len(said) > 1:
                # Two numbers said of one side: which is meant is asked, never one picked.
                if slot == "metric":
                    return _threshold_asked(
                        snapshot, spec, measure, chosen, members, tables, at, reader, denominators
                    )
                continue
            picked: MetricKnowledge | None = None
            written: Condition | None = None
            for value, op in said.items():
                same = [m for m in members if at(m)[2] == value and (op is None or at(m)[1] == op)]
                if len(same) == 1:
                    picked = same[0]
                elif len(sides) > 1:
                    # The number said, the side not: asked among that number's readings.
                    if slot == "metric" and len(same) > 1:
                        return _threshold_asked(
                            snapshot, spec, measure, chosen, same, tables, at, reader, denominators
                        )
                elif (
                    op is not None
                    and slot == "metric"
                    and _implied(chosen_op, chosen_value, op, value)
                ):
                    picked = chosen
                    written = Condition(
                        table=chosen.table, column=name, op=op, value=str(value).removesuffix(".0")
                    )
                if picked is not None:
                    break
            if picked is None and not said:
                picked = _decided(snapshot, members)
            if picked is None and not said and slot == "divide_by":
                continue  # a denominator no number is said of: as the spec wrote
            if picked is not None:
                update: dict[str, object] = {slot: picked.id, **_over(denominators, picked)}
                if written is not None:
                    update["filters"] = [*measure.filters, written]
                measures = list(spec.measures)
                measures[index] = measure.model_copy(update=update)
                spec = spec.model_copy(update={"measures": measures})
                continue
            if slot == "metric":
                # An option is read as the measure's metric (answer._edited): a
                # denominator's readings, said by no number, are left as the spec wrote.
                # One question: every side and reading, at most four; past that, the sides
                # at the spec's own reading.
                if len(members) > _ASKED_AT_MOST:
                    members = [m for m in members if at(m)[2] == chosen_value] or members
                return _threshold_asked(
                    snapshot,
                    spec,
                    measure,
                    chosen,
                    members[:_ASKED_AT_MOST],
                    tables,
                    at,
                    reader,
                    denominators,
                )
    return spec, None


def _as_count_over(
    snapshot: KnowledgeSnapshot,
    rate: MetricKnowledge,
    pairs: list[tuple[MetricKnowledge, MetricKnowledge]],
    tables: dict[str, TableKnowledge],
) -> MetricKnowledge | None:
    """The count a threshold rate divides, when the rate has no other reading of its own
    and a valid metric of its table counts its numerator exactly (aggregation, column,
    conditions, time column) with readings beside it: the rate is that count over its
    denominator, and is read so. None otherwise."""
    from core.knowledge.thresholds import threshold

    table = tables.get(rate.table)
    if (
        not rate.divide_by
        or table is None
        or threshold(rate, table) is None
        or any(rate.id in (a.id, b.id) for a, b in pairs)
    ):
        return None

    def key(m: MetricKnowledge) -> tuple:
        return (
            m.table,
            m.aggregation,
            m.target_column,
            m.time_column,
            tuple(sorted(f.model_dump_json() for f in m.filters)),
        )

    paired = {i for a, b in pairs for i in (a.id, b.id)}
    found = [
        m
        for m in snapshot.metrics
        if m.status == "valid" and not m.divide_by and m.id in paired and key(m) == key(rate)
    ]
    return found[0] if len(found) == 1 else None


def _side_denominator(
    snapshot: KnowledgeSnapshot, denominator: str, column: str, other: str
) -> str | None:
    """The metric a reading on `other` divides by, where the measure divides by
    `denominator` reading on `column`: it, when it reads not `column`; else the valid
    metric computing it on `other` (thresholds._on_column), if one does. None: none."""
    from core.knowledge.thresholds import _on_column, _same_figure

    base = next((m for m in snapshot.metrics if m.id == denominator), None)
    if base is None or column == other:
        return denominator
    if base.target_column != column and all(f.column != column for f in base.filters):
        return denominator
    wanted = _on_column(base.model_copy(update={"divide_by": None}), column, other, [])
    found = next(
        (
            m
            for m in snapshot.metrics
            if wanted is not None and m.divide_by is None and _same_figure(m, wanted)
        ),
        None,
    )
    return found.id if found is not None else None


def _over(over: dict[str, str | None], m: MetricKnowledge) -> dict[str, object]:
    """The measure's denominator for a reading, when it divides: its side's."""
    return {"divide_by": over[m.id]} if m.id in over else {}


# The options one question back offers at most (grounded_options keeps four).
_ASKED_AT_MOST = 4


def _with_sides(
    snapshot: KnowledgeSnapshot,
    chosen: MetricKnowledge,
    members: list[MetricKnowledge],
    tables: dict[str, TableKnowledge],
    at: Callable[[MetricKnowledge], tuple[str, str, float]],
) -> list[MetricKnowledge]:
    """`members` with the same figures on a parallel column of the chosen one's table
    (thresholds.parallel: "출발 지연", "도착 지연"), each at any threshold: one measure of
    two sides the question's word fits alike ("지연" is not read as the departure's
    without asking)."""
    from core.knowledge.thresholds import parallel, threshold

    table = tables[chosen.table]
    column = at(chosen)[0]

    def shape(m: MetricKnowledge) -> tuple:
        found = threshold(m, table)
        assert found is not None
        rest = sorted(x.model_dump_json() for i, x in enumerate(m.filters) if i != found[0])
        return (m.aggregation, m.target_column, m.time_column, m.divide_by, tuple(rest))

    mine = shape(chosen)
    found = list(members)
    for m in snapshot.metrics:
        if m in found or m.table != chosen.table or m.status != "valid":
            continue
        if threshold(m, table) is None or shape(m) != mine:
            continue
        if parallel(table, column, at(m)[0]):
            found.append(m)
    return found


def _side_text(question: str, table: TableKnowledge, sides: set[str]) -> str:
    """The question with every other column's label it says blanked out: a side word inside one
    names that column, not a side ("출발 공항이 JFK인 … 도착 지연": no departure asked)."""
    said = question.lower()
    for column in table.columns:
        label = (column.label or "").lower().strip()
        if column.name in sides or len(label.split()) < 2:
            continue
        said = re.sub(r"\s*".join(map(re.escape, label.split())), " " * len(label), said)
    return said


def _both_asked(
    question: str, table: TableKnowledge, sides: set[str], spec: QuerySpec | None = None
) -> bool:
    """Whether the question asks every side ("출발·도착 비율을 각각 비교" is not asked to pick one):
    it says each side's own word, or asks for each of them (a scope the intent read of it,
    stated_scopes, of every one of what the sides' labels name: "지연 비율 둘 다")."""
    from core.knowledge.labels import name_words
    from core.knowledge.thresholds import side
    from core.query.stated_scopes import every_of, kind_said, stated

    said = _side_text(question, table, sides)
    words = {c: side(table, c) for c in sides}
    own = {c: w - set().union(*(v for k, v in words.items() if k != c)) for c, w in words.items()}
    if all(any(x in said for x in w) for w in own.values() if w):
        return True
    labels = {c.name: c.label or c.name for c in table.columns}
    kinds = sorted({w for c in sides for w in name_words(labels.get(c, c)) if len(w) > 1})
    return any(kind_said(kinds, of) for of in every_of(stated(question, spec)))


def _both_sides(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    index: int,
    measure: Measure,
    chosen: MetricKnowledge,
    members: list[MetricKnowledge],
    tables: dict[str, TableKnowledge],
    at: Callable[[MetricKnowledge], tuple[str, str, float]],
    over: dict[str, str | None],
    quantities: list[Quantity],
    reader: str = "ko",
) -> tuple[QuerySpec, Clarification | None]:
    """The spec with one measure a side, each at one reading: the question's number, else the spec's
    own; the readings asked when the sides hold several and the question says none, one option a
    reading naming every side's figure (answer._edited reads them in order). A side another measure
    of the spec reads already is not added again ([출발, 도착] stays [출발, 도착], never [출발,
    도착, 도착]); each side divides by its own side's denominator (`over`)."""
    from core.knowledge.thresholds import threshold

    table = tables[chosen.table]
    by_id = {m.id: m for m in snapshot.metrics}

    def kind(m: Measure, metric: MetricKnowledge) -> tuple:
        return (metric.aggregation, bool(m.divide_by or metric.divide_by))

    # A side another measure reads already as the same kind of figure (a rate beside a
    # rate, not a count beside a rate: a count taken for the rate drops the rate).
    covered: set[str] = set()
    for i, other in enumerate(spec.measures):
        held = by_id.get(other.metric or "")
        found = threshold(held, table) if i != index and held is not None else None
        if (
            held is not None
            and found is not None
            and held.table == table.id
            and not other.derive
            and kind(other, held) == kind(measure, chosen)
        ):
            covered.add(held.filters[found[0]].column)
    mine = at(chosen)[0]
    columns = [mine, *sorted({at(m)[0] for m in members} - covered - {mine})]
    said = {q.value: q.op for q in quantities}
    value = next(iter(said)) if len(said) == 1 else at(chosen)[2]
    op = said.get(value)

    def on(column: str, at_value: float) -> MetricKnowledge | None:
        found = [
            m for m in members
            if at(m)[0] == column and at(m)[2] == at_value and (op is None or at(m)[1] == op)
        ]  # fmt: skip
        return found[0] if found else None

    picked = [on(c, value) for c in columns]
    if None in picked:
        return spec, None  # a side not read at that reading: as the spec wrote
    named = {c.name: c.label or c.name for c in table.columns}
    sides = [
        measure.model_copy(
            update={
                "metric": m.id,
                "label": measure.label if covered else f"{measure.label} ({named[c]})",
                **_over(over, m),
            }
        )
        for c, m in zip(columns, picked, strict=True)
        if m is not None
    ]
    # The measure keeps its place (its own side), every other measure its own; the other
    # sides come after them all: what refers to a measure by its place (a derived figure's
    # of and other) still reads it (a difference of two rates is never read as the
    # arrival rate less a count: -1.75 for 0.25).
    measures = list(spec.measures)
    measures[index] = sides[0]
    measures += sides[1:]
    both = spec.model_copy(update={"measures": measures})
    if not _refers_alike(spec, both):
        return spec, None
    values = sorted({at(m)[2] for m in members})
    if said or len(values) == 1 or _decided(snapshot, members) is not None:
        return both, None
    options = []
    for v in values:
        side_figures = [on(c, v) for c in columns]
        if None in side_figures:
            continue
        f = side_figures[0]
        assert f is not None
        options.append(
            Option(
                label=reading_label(
                    snapshot, table, columns, at(f)[1], v, _kind(measure, f), reader
                ),
                description=", ".join(m.label for m in side_figures if m is not None),
                meaning=f"'{measure.label}'은(는) 각각 "
                + ", ".join(f"{m.label}({m.id})" for m in side_figures if m is not None),
                refers=[TermRef(table=table.id, column=c) for c in columns],
            )
        )
    if len(options) < 2:
        return both, None
    word = measure.label or chosen.label
    asking = Clarification(
        kind="choice",
        term=word,
        question=asked(
            "threshold", word=word, options=", ".join(o.label for o in options), language=reader
        ),
        options=options[:_ASKED_AT_MOST],
    )
    return both.model_copy(update={"answerable": False, "clarify": asking}), asking


def _refers_alike(before: QuerySpec, after: QuerySpec) -> bool:
    """Whether every measure a derived figure refers to by its place is, after a rewrite,
    the same kind of figure in the same place (a ratio still, derived or not), and every
    place exists."""
    for m in after.measures:
        if m.derive is None:
            continue
        for at_ in m.derive.reads():
            if at_ >= len(before.measures) or at_ >= len(after.measures):
                return False
            was, now = before.measures[at_], after.measures[at_]
            if (bool(was.divide_by), was.derive) != (bool(now.divide_by), now.derive):
                return False
    return True


def _sides_said(question: str, table: TableKnowledge, sides: set[str]) -> str | None:
    """The one column of `sides` whose own side word the question says ("출발" of "출발
    지연"), no other's; None: none, or several."""
    from core.knowledge.thresholds import side

    said = _side_text(question, table, sides)
    words = {c: side(table, c) for c in sides}
    named = [
        c
        for c, w in words.items()
        if any(x in said for x in w - set().union(*(v for k, v in words.items() if k != c)))
    ]
    return named[0] if len(named) == 1 else None


def _threshold_asked(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    measure: Measure,
    chosen: MetricKnowledge,
    members: list[MetricKnowledge],
    tables: dict[str, TableKnowledge],
    at: Callable[[MetricKnowledge], tuple[str, str, float]],
    reader: str = "ko",
    over: dict[str, str | None] | None = None,
) -> tuple[QuerySpec, Clarification]:
    """The question asked back among a threshold's readings, each option saying its own in
    the reader's language (`reader`), and the denominator it divides by (`over`: "÷ id",
    answer._edited reads it)."""
    over = over or {}
    members = sorted(members, key=lambda m: at(m)[2])
    word = measure.label or chosen.label
    options = []
    for m in members:
        option = metric_option(snapshot, word, m)
        name, op, value = at(m)
        # What the option computes, from its column and comparison: never a sibling
        # metric's own label ("출발 지연 편수(15분 초과) (출발 지연 > 0)").
        label = reading_label(
            snapshot, tables[m.table], [name], op, value, _kind(measure, m), reader
        )
        denominator = over.get(m.id)
        meaning = option.meaning + (f" ÷ {denominator}" if denominator else "")
        options.append(option.model_copy(update={"label": label, "meaning": meaning}))
    asking = Clarification(
        kind="choice",
        term=word,
        question=asked(
            "threshold", word=word, options=", ".join(o.label for o in options), language=reader
        ),
        options=options,
    )
    return spec.model_copy(update={"answerable": False, "clarify": asking}), asking


_OP_WORDS = {
    "ko": {">": "초과", ">=": "이상", "<": "미만", "<=": "이하"},
    "ja": {">": "超", ">=": "以上", "<": "未満", "<=": "以下"},
    "en": {">": "over", ">=": "at least", "<": "under", "<=": "at most"},
}
_KIND_WORDS = {
    "ko": {"ratio": "비율", "count": "수", "avg": "평균", "sum": "합계"},
    "ja": {"ratio": "割合", "count": "件数", "avg": "平均", "sum": "合計"},
    "en": {"ratio": "share", "count": "count", "avg": "average", "sum": "total"},
}


def _kind(measure: Measure, m: MetricKnowledge) -> str:
    """What a measure reading `m` computes: a ratio (it or the measure divides), else its
    aggregation."""
    if measure.divide_by or m.divide_by:
        return "ratio"
    return "count" if m.aggregation in ("count", "count_distinct") else m.aggregation


def reading_label(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    columns: list[str],
    op: str,
    value: float,
    kind: str,
    language: str | None = None,
) -> str:
    """An option's label saying what it computes, in the knowledge's language: the side
    (its columns' labels), the threshold (value, unit, comparison) and the figure's kind:
    "출발 지연 0분 초과 비율", "Departure delay over 15 min share", "出発遅延 15分超の割合"."""
    language = language or snapshot.base_language
    language = language if language in _OP_WORDS else "ko"
    by = {c.name: c for c in table.columns}

    def label_of(name: str) -> str:
        column = by.get(name)
        if column is None:
            return name
        form = column.i18n.get(language)
        return (form.label if form and form.label else column.label) or name

    named = [label_of(c) for c in columns]
    unit = next((by[c].unit for c in columns if c in by and by[c].unit), None) or ""
    if language != "ko" and re.search(r"[가-힣]", unit):
        unit = ""  # a unit written in Korean, said in no other language
    number = f"{value:g}"
    said = _OP_WORDS[language].get(op, op)
    kind_said = _KIND_WORDS[language].get(kind, kind)
    side = "·".join(named)
    if language == "en":
        return f"{side} {said} {number}{(' ' + unit) if unit else ''} {kind_said}"
    if language == "ja":
        return f"{side} {number}{unit}{said}の{kind_said}"
    return f"{side} {number}{unit} {said} {kind_said}"


def _words(text: str) -> set[str]:
    """A normalised text's words of two letters or more."""
    return {w for w in re.findall(r"[0-9a-z가-힣]+", text) if len(w) > 1}


# A word of a metric's names that this share of the catalog's valid metrics or fewer are
# named with is specific: it names a figure ("성공률", 3% of one catalog's metrics), not
# what most figures count ("단말", 24%; "비율", 6%).
SPECIFIC_SHARE = 0.05


def _figure_words(m: MetricKnowledge, tables: Mapping[str, TableKnowledge]) -> set[str]:
    """The words (_words) of a metric's names, the unit its label ends with apart."""
    unit = f"({unit_in_label(m, tables)})"
    return set().union(*(_words(n.removesuffix(unit)) for n in figure_names(m, tables)))


def _word_spread(
    metrics: Iterable[MetricKnowledge], tables: Mapping[str, TableKnowledge]
) -> Counter[str]:
    """Each word by the number of metrics whose names have it (_figure_words)."""
    return Counter(w for m in metrics for w in _figure_words(m, tables))


def _named_by(
    said: str,
    mine: MetricKnowledge,
    other: MetricKnowledge,
    specific: set[str],
    tables: Mapping[str, TableKnowledge],
) -> bool:
    """Whether the question (`said`, normalised) names `other` beside the spec's `mine`:
    it says a name both have as whole words, or a word of `other`'s names that is
    `specific` (rare among the catalog's metrics: _word_spread)."""
    both = figure_names(mine, tables) & figure_names(other, tables)
    if any(_occurrences(n, said) for n in both if n):
        return True
    return bool(_words(said) & specific & _figure_words(other, tables))


def _conditions_of(
    m: MetricKnowledge, valid: dict[str, MetricKnowledge]
) -> set[tuple[str, frozenset[str]]]:
    """A metric's equality conditions (column, values), with those of what it divides by."""
    over = valid.get(m.divide_by) if m.divide_by else None
    return {
        (f.column, frozenset(f.value if isinstance(f.value, list) else [f.value]))
        for x in [m, *([over] if over is not None else [])]
        for f in x.filters
        if f.op in ("=", "in")
    }


def _stated(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    index: int,
    mine: MetricKnowledge,
    others: list[MetricKnowledge],
    valid: dict[str, MetricKnowledge],
    said: str,
) -> bool:
    """Whether the person's words (`said`, the question normalised) state a condition of `mine` no
    alternative has, and none an alternative has that `mine` lacks, as the spec wrote them on
    `mine`'s table: a term it assumed or used, or a condition's values, said in the question by a
    word that tells `mine` apart by itself (_apart_by). What the model assumed and the question does
    not say is its guess, never the person's choice; nor is a word every option is named by,
    whatever meaning the model gave it ("성공률" read as "완료 기기 기준"): the definition is asked
    then."""
    table = mine.table
    words = set(re.findall(r"[0-9a-z가-힣]+", said))
    told = _apart_by(mine, others, valid)

    def says(text: str) -> bool:
        return bool(text.strip()) and bool(_occurrences(_norm(text), said))

    def tells(text: str) -> bool:
        return says(text) and bool(set(re.findall(r"[0-9a-z가-힣]+", _norm(text))) & words & told)

    stated = {
        (c.column, frozenset(values))
        for c in required([*spec.filters, *spec.measures[index].filters])
        if c.table == table and c.op in ("=", "in")
        for values in [c.value if isinstance(c.value, list) else [c.value]]
        if values and all(says(v) for v in values) and any(tells(v) for v in values)
    }
    terms = {t.term: t for t in snapshot.terms}
    refs = [r for a in spec.assumed_terms if tells(a.term) for r in a.refers] + [
        r
        for name in spec.used_terms
        if (t := terms.get(name)) is not None and any(tells(w) for w in [t.term, *t.synonyms])
        for r in t.refers
    ]
    stated |= {
        (r.column, frozenset(r.values)) for r in refs if r.table == table and r.column and r.values
    }
    own = _conditions_of(mine, valid)
    theirs = set().union(*(_conditions_of(o, valid) for o in others))
    return bool(stated & (own - theirs)) and not stated & (theirs - own)


def _apart_by(
    mine: MetricKnowledge, others: list[MetricKnowledge], valid: dict[str, MetricKnowledge]
) -> set[str]:
    """The words of `mine`'s own names and definition (its conditions' values, and those
    of what it divides by) that no other option's names or definition have: the words
    that tell it apart by themselves."""

    def own(m: MetricKnowledge) -> set[str]:
        values = [v for _, vs in _conditions_of(m, valid) for v in vs]
        return {
            w
            for text in [*names_of(m), *values]
            for w in re.findall(r"[0-9a-z가-힣]+", _norm(text))
        }

    return own(mine) - set().union(*(own(o) for o in others))


def _decided(snapshot: KnowledgeSnapshot, members: list[MetricKnowledge]) -> MetricKnowledge | None:
    """The member a person decided as the project's definition of a pair among them."""
    ids = {m.id: m for m in members}
    for pair in snapshot.definition_pairs:
        if pair.decided in ids and set(pair.metrics) <= set(ids):
            return ids[pair.decided]
    return None


def _by_term(
    snapshot: KnowledgeSnapshot, members: list[MetricKnowledge], said: str
) -> MetricKnowledge | None:
    """The member a term the question says defines: its references are that metric's own
    conditions, on its table, and no other member's."""

    def conditions(m: MetricKnowledge) -> set[tuple[str, frozenset[str]]]:
        return {
            (f.column, frozenset(f.value if isinstance(f.value, list) else [f.value]))
            for f in m.filters
            if f.op in ("=", "in")
        }

    picked = None
    for term in snapshot.terms:
        if not any(w.strip() and _norm(w) in said for w in [term.term, *term.synonyms]):
            continue
        refs = {
            (r.column, frozenset(r.values))
            for r in term.refers
            if r.table == members[0].table and r.column and r.values
        }
        if not refs:
            continue
        held = [m for m in members if refs <= conditions(m)]
        if len(held) == 1:
            if picked is not None and picked.id != held[0].id:
                return None
            picked = held[0]
    return picked
