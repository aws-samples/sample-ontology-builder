"""Business meanings: items linked as one (Meaning), and the names that find them.

A meaning is linked by a person in review, with its evidence and scope (MeaningLink); a
model or a document only proposes. Its id is minted once, when the change is made
(new_meaning_id, the one mint point): a change replayed over a re-analysis keeps the id it
was made with. Each item keeps its own definition and names the meaning by `meaning_id`;
an item is of one meaning at most, so linking never merges two meanings silently.

The alias index is every approved name of every item and meaning, normalised (NFKC,
case-folded, spaces collapsed), to the items it names. One name may name several items
(other services, other definitions): the index keeps them all, never one global id, and
what is named alike is asked back as before (name_collisions). A name found in a question
is evidence stronger than any similarity: its items are seeds the selection keeps
(core.query.seeds), never dropped to save tokens.
"""

import hashlib
import json
import os
import re
import secrets
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from core.knowledge.model import KnowledgeSnapshot, Meaning

MEANING_ID = re.compile(r"^meaning_[0-9a-f]{16}$")
# Reader first: a change set holding meaning.link or meaning.unlink is read only by a
# release that knows the kinds (the one before reads none of the project's change sets
# with one among them: scripts/rollback_check.py). Such a change set is written only once
# the release a rollback goes to reads it, said by this setting. The snapshot's fields
# (meanings, meaning_id) and its recorded edits are read by any release (kept as they are,
# an unknown edit kind is not replayed).
WRITES = "KNORIA_MEANING_WRITES"
KINDS = ("meaning.link", "meaning.unlink")


def writes_enabled() -> bool:
    return os.environ.get(WRITES) == "1"


Kind = Literal["metric", "term", "concept", "meaning"]


def new_meaning_id() -> str:
    """The one mint point of a meaning's id: random, never derived from a label."""
    return f"meaning_{secrets.token_hex(8)}"


def normalised(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


@dataclass(frozen=True)
class Named:
    """An item a name names: its kind and id, the meaning it is one of, the name itself."""

    kind: Kind
    id: str
    meaning_id: str | None
    name: str


def _forms(i18n: dict) -> Iterable[str]:
    for form in i18n.values():
        if form.label:
            yield form.label
        yield from form.synonyms


def names(snapshot: KnowledgeSnapshot) -> list[Named]:
    """Every approved name of every item and meaning (valid metrics only)."""
    found: list[Named] = []
    for m in snapshot.metrics:
        if m.status != "valid":
            continue
        for name in (m.label, m.name, *m.synonyms, *_forms(m.i18n)):
            found.append(Named("metric", m.id, m.meaning_id, name))
    for t in snapshot.terms:
        for name in (t.term, *t.synonyms, *_forms(t.i18n)):
            found.append(Named("term", t.term, t.meaning_id, name))
    for c in snapshot.concepts:
        for name in (c.label, c.name, *c.synonyms, *_forms(c.i18n)):
            found.append(Named("concept", c.name, c.meaning_id, name))
    for meaning in snapshot.meanings:
        words = [*meaning.labels.values(), *(a for v in meaning.alt_labels.values() for a in v)]
        for name in words:
            found.append(Named("meaning", meaning.id, meaning.id, name))
    return [n for n in found if n.name and n.name.strip()]


def alias_index(snapshot: KnowledgeSnapshot) -> dict[str, list[Named]]:
    """Each normalised name -> every item it names (several: other services, definitions)."""
    index: dict[str, list[Named]] = {}
    for named in names(snapshot):
        key = normalised(named.name)
        if named not in index.setdefault(key, []):
            index[key].append(named)
    return index


def _said(name: str, question: str) -> bool:
    """A short Latin name (an abbreviation) only as a word of its own; any other as written."""
    if name.isascii() and len(name) <= 3:
        return re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", question) is not None
    return name in question


def named_in(snapshot: KnowledgeSnapshot, question: str) -> list[Named]:
    """The items whose approved names the question says, longest name first (a name
    inside a longer one found is not counted again: 재방문 inside 재방문율)."""
    asked = normalised(question)
    index = alias_index(snapshot)
    found: list[Named] = []
    covered: list[str] = []
    for name in sorted(index, key=len, reverse=True):
        if len(name) < 2 or not _said(name, asked):
            continue
        if any(name in longer for longer in covered):
            continue
        covered.append(name)
        found += [n for n in index[name] if n not in found]
    return found


def members(snapshot: KnowledgeSnapshot, meaning_id: str) -> list[Named]:
    """The items linked into a meaning."""
    linked: list[Named] = []
    linked += [
        Named("metric", m.id, m.meaning_id, m.label)
        for m in snapshot.metrics
        if m.meaning_id == meaning_id
    ]
    linked += [
        Named("term", t.term, t.meaning_id, t.term)
        for t in snapshot.terms
        if t.meaning_id == meaning_id
    ]
    linked += [
        Named("concept", c.name, c.meaning_id, c.label)
        for c in snapshot.concepts
        if c.meaning_id == meaning_id
    ]
    return linked


def definition(
    snapshot: KnowledgeSnapshot, kind: str, item_id: str, _within: frozenset[str] = frozenset()
) -> str | None:
    """What an item means, as a digest: a metric's computation (its table, aggregation,
    columns, conditions, the rows its table's rules leave out of every figure, and its
    denominator's own digest), a term's meaning and what it refers to, a concept's
    identifiers. Its names are not in it: renaming an item keeps its meaning.

    A metric's figure is what it counts after its table's row rules (an excluded-user flag,
    its own or an ancestor's) and, a ratio, what its denominator counts: either changing
    changes what it means, so a meaning decided on it is reviewed again (2026-11-30
    review: a rule changed under two linked metrics kept them one meaning). A term defined
    in words holds its structure and the digests of the definitions it is made of."""
    said: object
    if kind == "metric":
        metric = next((m for m in snapshot.metrics if m.id == item_id), None)
        if metric is None:
            return None
        said = [
            metric.table,
            metric.aggregation,
            metric.target_column,
            metric.time_column,
            metric.divide_by,
            sorted(f.model_dump_json() for f in metric.filters),
            _row_rules(snapshot, metric.table),
            definition(snapshot, "metric", metric.divide_by, _within | {metric.id})
            if metric.divide_by and metric.divide_by not in _within | {metric.id}
            else None,
        ]
    elif kind == "term":
        term = next((t for t in snapshot.terms if t.term == item_id), None)
        if term is None:
            return None
        within = _within | {f"term:{item_id}"}
        said = [
            term.meaning,
            sorted(r.model_dump_json() for r in term.refers),
            # Defined in words, it is what its structure reads (its conditions, rows
            # required, relations) and what the definitions it is made of are now: one
            # of those changed (120 이상 -> 150 이상) changes it (2026-12-01 review).
            term.structure.model_dump(mode="json") if term.structure is not None else None,
            [
                definition(snapshot, "term", used, within) if f"term:{used}" not in within else used
                for used in sorted(term.structure.uses if term.structure is not None else [])
            ],
        ]
    elif kind == "concept":
        concept = next((c for c in snapshot.concepts if c.name == item_id), None)
        if concept is None:
            return None
        said = sorted(concept.identifiers)
    else:
        return None
    return hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest()[:16]


def _row_rules(snapshot: KnowledgeSnapshot, table_id: str) -> object:
    """The rows no figure of the table counts, as what decides them: its own marking
    columns (the value, and whom it is about) and the ancestors' it inherits (the joins it
    reaches them along, and their marking columns)."""
    from core.knowledge.sql import row_rules, rule_scope

    table = next((t for t in snapshot.tables if t.id == table_id), None)
    if table is None:
        return None
    rules = row_rules(snapshot, table)
    return [
        sorted((c.name, c.excludes_rows_when, rule_scope(table, c)) for c, _ in rules.own),
        sorted(
            (
                [j.id for j in rule.joins],
                sorted(j.id for j in rule.partners),
                sorted(
                    (t.id, c.name, c.excludes_rows_when)
                    for t in rule.marks
                    for c in t.columns
                    if c.excludes_rows_when is not None
                ),
            )
            for rule in rules.inherited
        ),
    ]


def stale(snapshot: KnowledgeSnapshot) -> list[tuple[str, str]]:
    """The members whose definition changed since their meaning was decided on: (meaning
    id, "kind:id") each. Such a member keeps its link for a person to review (unlink, or
    link again on the new definition) but is not taken as the meaning meanwhile."""
    found = []
    for meaning in snapshot.meanings:
        decided = meaning.decision.definitions
        for named in members(snapshot, meaning.id):
            key = f"{named.kind}:{named.id}"
            if key in decided and decided[key] != definition(snapshot, named.kind, named.id):
                found.append((meaning.id, key))
    return found


def expanded(snapshot: KnowledgeSnapshot, found: Iterable[Named]) -> list[Named]:
    """The items found and every item of the meanings they are of (청솔지표 -> its meaning
    -> 재방문율's metric), each once, in the order met; a member whose definition changed
    since the meaning was decided on (stale) is not taken as it."""
    out: list[Named] = []
    changed = {(m, key) for m, key in stale(snapshot)}
    for named in found:
        # A stale item found by its own name is itself only: it may mean another thing now.
        linked = named.meaning_id and (named.meaning_id, f"{named.kind}:{named.id}") not in changed
        group = [named] + [
            m
            for m in (members(snapshot, named.meaning_id) if linked and named.meaning_id else [])
            if (named.meaning_id, f"{m.kind}:{m.id}") not in changed
        ]
        for item in group:
            key = (item.kind, item.id)
            if item.kind != "meaning" and key not in {(o.kind, o.id) for o in out}:
                out.append(item)
    return out


def check(snapshot: KnowledgeSnapshot) -> None:
    """Every meaning id well formed, unique, and named by its items only if it exists; a
    broader meaning exists and is no cycle."""
    ids = [m.id for m in snapshot.meanings]
    if len(ids) != len(set(ids)) or any(not MEANING_ID.match(i) for i in ids):
        raise ValueError("Meaning ids are unique and minted by new_meaning_id")
    known = set(ids)
    used = {
        *(m.meaning_id for m in snapshot.metrics),
        *(t.meaning_id for t in snapshot.terms),
        *(c.meaning_id for c in snapshot.concepts),
    } - {None}
    if not used <= known:
        raise ValueError(f"Items name unknown meanings: {sorted(used - known)}")
    by_id: dict[str, Meaning] = {m.id: m for m in snapshot.meanings}
    for meaning in snapshot.meanings:
        seen = {meaning.id}
        at = meaning.broader
        while at is not None:
            if at not in by_id or at in seen:
                raise ValueError(f"{meaning.id}: its broader meaning is unknown or a cycle")
            seen.add(at)
            at = by_id[at].broader
