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

from core.knowledge.labels import labelled, table_label
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, NameCollision, TermRef
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm
from core.query.spec import Clarification, Option, QuerySpec


def metric_choice(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> tuple[QuerySpec, Clarification | None]:
    """The spec as it is, and the question to ask back when its figure is one of the
    metrics a word of the question names apart (module docstring)."""
    if not snapshot.name_collisions or not question:
        return spec, None
    said = _norm(question)
    defined = {_norm(w) for t in snapshot.terms for w in [t.term, *t.synonyms] if w.strip()}
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    measured = {m.metric for m in spec.measures if m.metric}
    for collision in snapshot.name_collisions:
        if not _occurrences(collision.word, said) or collision.word in defined:
            continue
        members = [valid[i] for i in collision.metrics if i in valid]
        read = [m for m in members if m.id in measured]
        if len(members) < 2 or len(read) != 1:
            continue
        [chosen] = read
        if _told_apart(chosen, members, collision, said):
            continue  # the question says the name only it has
        members = _carrying(snapshot, spec, chosen, members)
        if len(members) < 2:
            continue  # no other can give the figure as the spec breaks it down
        return spec, _ask(snapshot, collision, members)
    return spec, None


def _carrying(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    chosen: MetricKnowledge,
    members: list[MetricKnowledge],
) -> list[MetricKnowledge]:
    """The members whose table holds every column the spec breaks the figure down or keeps
    rows by on the chosen one's table (service_choice._carries), the chosen one first."""
    from core.query.service_choice import _carries

    columns = {d.column for d in spec.dimensions if d.table == chosen.table and d.column} | {
        f.column for f in spec.filters if f.table == chosen.table
    }
    return [chosen] + [
        m
        for m in members
        if m.id != chosen.id and all(_carries(snapshot, chosen.table, c, m.table) for c in columns)
    ]


def _services(snapshot: KnowledgeSnapshot, members: list[MetricKnowledge]) -> list[str] | None:
    """Each member's service, when the members differ by service alone: one each, all
    apart. None otherwise."""
    from core.query.service_choice import table_service

    found = [table_service(snapshot, m.table) for m in members]
    if any(s is None for s in found) or len(set(found)) != len(found):
        return None
    return [s for s in found if s is not None]


def _told_apart(
    m: MetricKnowledge, members: list[MetricKnowledge], collision: NameCollision, said: str
) -> bool:
    """Whether the question (`said`, normalised) says a name only `m` of `members` has,
    longer than the word they share."""
    others = set().union(*(names_of(o) for o in members if o.id != m.id))
    return any(n in said for n in names_of(m) - others if len(n) > len(collision.word))


# Endings of a word that breaks a figure down or relates it, not a word qualifying it.
_ENDINGS = (
    "별",
    "의",
    "에서",
    "에",
    "중",
    "은",
    "는",
    "이",
    "가",
    "을",
    "를",
    "과",
    "와",
    "도",
    "로",
)


def _occurrences(word: str, said: str) -> list[int]:
    """Where the word is said as whole words (normalised text): its starts."""
    pattern = rf"(?<![0-9a-z가-힣]){re.escape(word)}(?![0-9a-z])"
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
    said: str, start: int, words: set[str], scopes: dict[str, set[str]], vocabulary: set[str]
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
    if word in words or word.endswith(_ENDINGS) or any(ch.isdigit() for ch in word):
        return False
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
    from core.query.service_choice import named_scopes, person_words

    found = []
    # The services the question or, for a part asked apart, the person named.
    scopes = named_scopes(snapshot, question) or named_scopes(snapshot, person_words() or "")
    held = set().union(*scopes.values()) if scopes else set()
    vocabulary = _vocabulary(snapshot)
    for collision in snapshot.name_collisions:
        at = _occurrences(collision.word, said)
        if not at or collision.word in defined:
            continue
        members = [valid[i] for i in collision.metrics if i in valid]
        named = {m.id for m in valid.values() if collision.word in names_of(m)}
        if len(members) < 2 or named - {m.id for m in members}:
            continue
        if any(_told_apart(m, members, collision, said) for m in members):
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
            if len(members) < 2:
                continue  # the service named leaves one, or none: the spec decides
        if _services(snapshot, members) is not None:
            # One per service: the spec's service and breakdown decide (metric_choice).
            continue
        found.append((collision, members))
    if len(found) != 1:
        return None
    return _ask(snapshot, *found[0])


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
            question=f"어느 서비스 기준으로 볼까요? {', '.join(services)}",
            options=options,
        )
    return Clarification(
        kind="choice",
        term=word,
        question=f"'{word}'은(는) 어느 지표로 볼까요? " + ", ".join(o.label for o in options),
        options=options,
    )


def namesake_choice(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> tuple[QuerySpec, Clarification | None, str | None]:
    """A spec's metric that has alternatives on its own table the question's words name
    too (2026-10-22 N review, No 6: runs read 89.7% or 87.96% by the model's pick among
    one table's "구성 성공률"): the one a decided definition pair or a person's term picks,
    else the question asked back, an option per distinct definition. Each alternative is
    a valid metric of the table computing otherwise, of a name collision or a definition
    pair with the spec's, a word of whose names the question says ("성공률" of "구성
    성공률"); one the question tells
    apart (a name only the spec's has) is none. metric_choice decides first where the
    question says a collision's own word.

    The spec, edited when a pick was made; the question to ask back; the label of the
    metric picked, if one was (its note). Asked back, the spec says it as its own
    question (answerable false, its clarify the question): the readings are then compared
    by edits alone and answered when they give one figure (answer._options_agree)."""
    if not question:
        return spec, None, None
    from core.knowledge.namesakes import _computes

    said = _norm(question)
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    for index, measure in enumerate(spec.measures):
        chosen = valid.get(measure.metric or "")
        if chosen is None:
            continue
        related = {
            i for c in snapshot.name_collisions if chosen.id in c.metrics for i in c.metrics
        } | {i for p in snapshot.definition_pairs if chosen.id in p.metrics for i in p.metrics}
        mine = _computes(chosen, valid)
        alternatives: dict[tuple, MetricKnowledge] = {}
        for i in sorted(related - {chosen.id}):
            m = valid.get(i)
            if m is None or m.table != chosen.table or _computes(m, valid) == mine:
                continue
            if _words(said) & set().union(*(_words(n) for n in names_of(m))):
                alternatives.setdefault(_computes(m, valid), m)
        if not alternatives:
            continue
        others = set().union(*(names_of(m) for m in alternatives.values()))
        if any(n in said for n in names_of(chosen) - others if n):
            continue  # the question says a name only the spec's has
        members = [chosen, *alternatives.values()]
        picked = _decided(snapshot, members) or _by_term(snapshot, members, said)
        if picked is not None:
            if picked.id == chosen.id:
                continue
            measures = list(spec.measures)
            measures[index] = measure.model_copy(update={"metric": picked.id})
            return spec.model_copy(update={"measures": measures}), None, picked.label
        word = next((n for n in names_of(chosen) & others if n in said), chosen.label)
        options = [metric_option(snapshot, word, m) for m in members]
        asking = Clarification(
            kind="choice",
            term=word,
            question=f"'{word}'은(는) 어느 지표로 볼까요? " + ", ".join(o.label for o in options),
            options=options,
        )
        return spec.model_copy(update={"answerable": False, "clarify": asking}), asking, None
    return spec, None, None


def _words(text: str) -> set[str]:
    """A normalised text's words of two letters or more."""
    return {w for w in re.findall(r"[0-9a-z가-힣]+", text) if len(w) > 1}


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
