"""The documents' definitions an answer was read with, each by its key and the digest of
what it says: what a confirmed case is held to beside the knowledge's version
(application/questions/verified_examples.holds).

A document's definitions are rewritten in place (a structure backfill, its document
analysed again, a person's edit) with the knowledge's version unchanged, and a case's spec
compiling to the same SQL proves nothing of them: "고위험" read as a score of 80 or more,
then of 70, compiles alike from a spec that holds 80. So a case keeps the definitions its
answer was read with, and is shown only while its question and SQL are read with the same
ones now: one changed, gone or new, and it is not shown (fails closed; its trace says
which). Confirming its answer again brings it back to no question: its question is asked
again, read with the definitions as they are now, and that new answer confirmed is a case
of its own. What an answer was read with is recorded as it is answered, never after: one
answered before they were recorded is never given those held now.

Read with (`read_with`), from what the answer carried, never a model's reading:
- each definition of a word its question says (said_at, by every form a text says it by:
  definition_choice.word_forms), or the name of a metric it is held against said exactly:
  the words definition_choice._held_by_word finds, whichever a person's term defines (a
  term is knowledge, of its version);
- each whose code labels name a column of a table its SQL reads, or of a table holding
  that column's concept alike (with_document_labels labels both);
- each route rule of rows its SQL reads, or read through (route_rules.routes);
- each that says what a column of a table its SQL reads is, by the column's name
  (knowledge/columns_told: its writer was shown it): kept for whose words they are, since
  the answer is shown to nobody who may not open that document. A confirmed case is not
  held to it, as it is not to a column's description (`changes`);
- each its spec computes by id: a question changing an answer says no word of the
  definition that answer was computed with (definition_choice.referred);
- each document that what is computed of one of these is taken from, though it may define no
  word (ReadCalculation.told_by): the SQL carries out its rule, or says its value; and each
  whose rule of the word its writers were given beside the definition's sentence
  (rules_beside). Kept as the last is, for whose words they are, and no confirmed case is
  held to it (`changes`);
- each whose word their words say, as deep as a formula's reader is given them
  (definition_choice.FORMULA_DEPTH): a formula built on another, a list's figures, the
  rest of another word;
- and every definition the composition of a formula of these reads (document_held.
  composed_of): each a name of it, or of its parts, is looked up as, to any depth, by the
  very walk that composes the figure the code computes (2026-12-10 review: read three deep
  while the composition went five, a change to the fifth part's multiplier moved the
  figure and no reading).
A reading past what code reads in full (a composition past document_held.MOST_PARTS) is
kept as one entry, UNVERIFIABLE and why, never as the definitions it got to: no case of it
holds (definitions_unverifiable), then or now. The same question, SQL, knowledge and
definitions are read alike when the case is kept and when it is checked: the read is
code's, and both ends read it so.
"""

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from core.knowledge.document_definitions import (
    DocumentDefinition,
    canonical,
    concept_names,
    said_at,
)
from core.knowledge.identifiers import physical_ids
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm
from core.query.definition_choice import FORMULA_DEPTH, said_by_name
from core.query.document_held import composed_of, document_id, document_ids
from core.query.evaluate import read_only_tables
from core.query.rules_beside import rules_given

# What says where a definition was said and how it is shown, never what it says: read
# again (another analysis's citation, its words prepared in another language, another name its
# document gives it, its document renamed, a card's reasons, the case it is registered under), it
# is the same definition.
_SAID_BY = frozenset(
    {"citations", "quotes", "i18n", "also_called", "document_name", "reasons", "case_id"}
)
# What was made of its words, never what they say: how they are computed on the catalog
# (core.query.document_calculation), read again whenever either changes, and what a reading
# of them left out (definition_structure.LeftOut), each reader's own words of it.
_MADE_OF: dict[str, Any] = {"calculation": True, "partial": True, "structure": {"left_out"}}
# The one entry of a reading past what code reads in full, its value why (module doc). No
# key of a definition is it: each has its "#" (definition_key).
UNVERIFIABLE = "unverifiable"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def definition_key(d: DocumentDefinition) -> str:
    """A definition's key: its document and the candidate it is registered as; before it
    is registered, its word, digested (a key is said in traces: no customer's word)."""
    if d.candidate_id:
        return f"{d.document_id}#{d.candidate_id}"
    return f"{d.document_id}#word-{_digest(_norm(d.word))}"


def definition_digest(d: DocumentDefinition) -> str:
    """The digest of what a definition says (its every field but where and how it is said,
    _SAID_BY, and what was made of it, _MADE_OF), whatever order its fields were written
    in."""
    said = d.model_dump(mode="json", exclude=dict.fromkeys(_SAID_BY, True) | _MADE_OF)
    # A change of grouping semantics can alter the answer even when the
    # summary and the scalar formula are identical. Older unpaired digests stay stable.
    if d.calculation and d.calculation.pair:
        said["pair"] = d.calculation.pair.model_dump(mode="json")
    if d._weight:
        # What was decided, never on which wordings: one added to them decides nothing new.
        said["reviewed_weight"] = d._weight.model_dump(mode="json", exclude={"wordings"})
    return _digest(json.dumps(said, sort_keys=True, ensure_ascii=False))


def held_digest(held: Iterable[DocumentDefinition]) -> str:
    """One digest of every definition held, each field of each (where it is said too: which
    of a document's readings is its newest is told by it) and each owner's decision listed
    with them, in any order."""

    def whole(d: DocumentDefinition) -> str:
        said = d.model_dump(mode="json")
        if decision := d._weight or d._decided:
            said["reviewed_weight"] = decision.model_dump(mode="json")
        return json.dumps(said, sort_keys=True, ensure_ascii=False)

    return _digest("\n".join(sorted(whole(d) for d in held)))


# In the key of a definition read for what it says of a column, and of a document that what is
# computed of one is taken from: whose words they are, and no definition the case is held to.
_OF_A_COLUMN, _TAKEN = "#column-", "#taken"


def _line_key(d: DocumentDefinition) -> str:
    """The key of what a document says of the column a definition's word is the name of."""
    return f"{d.document_id}{_OF_A_COLUMN}{_digest('.'.join(d._of_column or ()))}"


def _tables_read(snapshot: KnowledgeSnapshot, sql: str) -> set[str]:
    """The tables (by id) `sql` reads, as answer_scope.relations names them: none of an
    SQL that is not one SELECT."""
    try:
        relations = read_only_tables(sql)
    except Exception:  # an SQL the firewall let run reads
        return set()
    if snapshot.identifier_format == "legacy":
        return set(relations)
    named = physical_ids(snapshot)
    return {t for r in relations if (t := named.get(r.lower())) is not None}


def _words_of(d: DocumentDefinition) -> str:
    """What a definition's words say beyond its own word: its meaning, its formula as
    written, the word it is the rest of, the figures it lists."""
    members = [m.get(k, "") for m in d.members for k in ("word", "definition")]
    return " ".join(w for w in [d.meaning, d.formula, d.complement_of, *members] if w)


def field_sources(snapshot: KnowledgeSnapshot | None) -> dict[str, str]:
    """Immutable native declarations an answer's catalog exposed, with their scoped paths."""
    if snapshot is None:
        return {}
    words_by_source: dict[str, list[tuple[str, str, str, str]]] = defaultdict(list)
    for table in snapshot.tables:
        for column_name, (join, owner, text, citation) in table._display_references.items():
            words_by_source[citation].append((table.id, column_name, join + "/" + owner, text))
        for column_name, (text, citation, key) in table._name_declarations.items():
            words_by_source[citation].append((table.id, column_name, key, text))
        for column in table.columns:
            for path, (words, citation) in column._field_descriptions.items():
                if citation.startswith("document:"):
                    words_by_source[citation].append((table.id, column.name, path, words))
    return {
        cite: _digest(json.dumps(sorted(items), ensure_ascii=False))
        for cite, items in words_by_source.items()
    }


def field_sources_current(recorded: Mapping[str, str] | None, current: Mapping[str, str]) -> bool:
    """Each native dictionary reading previously exposed must still be available."""
    return all(
        current.get(k) == v for k, v in (recorded or {}).items() if k.startswith("document:")
    )


def read_with(
    snapshot: KnowledgeSnapshot,
    held: Sequence[DocumentDefinition],
    question: str,
    sql: str,
    spec: BaseModel | None = None,
) -> dict[str, str]:
    """Of `held`, the documents' definitions a question asked in `snapshot` is read with
    (as for_questions or scoped hold them for its reader: snapshot._document_definitions),
    those `question` and its `sql` are read with (module doc) and those its `spec` computes
    by id (a follow-up's of the answer it changes says no word of them), each key's digest;
    two of one key, one digest of both. Past what code reads in full: {UNVERIFIABLE: why}."""
    sources = field_sources(snapshot)
    if not held:
        return sources
    names = concept_names(snapshot)
    canon = canonical(snapshot)
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    tables = _tables_read(snapshot, sql)
    by_word: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for d in held:
        by_word[canon(d.word)].append(d)

    def said(text: str, group: list[DocumentDefinition], by_name: bool) -> bool:
        if any(said_by_name(snapshot, d, text, names=names) is not None for d in group):
            return True
        if not by_name:
            return False
        metrics = {i: valid[i] for d in group for i in [*d.metrics, *d.pending] if i in valid}
        return any(
            said_at(snapshot, n, text, exact=True, names=names) is not None
            for m in metrics.values()
            for n in names_of(m)
        )

    # The columns holding a concept's key alike (with_document_labels' reach).
    concept_of: dict[tuple[str, str], str] = {}
    holding: dict[str, set[str]] = defaultdict(set)
    for concept in snapshot.concepts:
        for b in concept.bindings:
            if b.aligned and len(b.columns) == 1:
                key = f"{concept.name}\x00{b.identity_scope}"
                concept_of[(b.table, b.columns[0])] = key
                holding[key].add(b.table)

    def labels_read(d: DocumentDefinition) -> bool:
        for c in d.said_whole.get("code_labels") or []:
            place = (c.get("table", ""), c.get("column", ""))
            if place[0] in tables or holding.get(concept_of.get(place, ""), set()) & tables:
                return True
        return False

    def routed(d: DocumentDefinition) -> bool:
        structure = d.structure or {}
        if not d.usable or structure.get("table"):
            return False
        return any(
            r.get("rows") in tables or r.get("table") in tables
            for r in structure.get("reads") or []
        )

    ids = document_ids(spec)
    read: list[DocumentDefinition] = []
    words: set[str] = set()
    for word, group in by_word.items():
        if said(question, group, by_name=True) or any(
            document_id(d.document_id, d.word) in ids for d in group
        ):
            read += group
            words.add(word)
        else:
            read += [d for d in group if labels_read(d) or routed(d)]
    after = list(read)
    for _ in range(FORMULA_DEPTH):
        text = " ".join(_words_of(d) for d in after)
        more = [w for w in by_word if w not in words and text and said(text, by_word[w], False)]
        if not more:
            break
        after = [d for w in more for d in by_word[w]]
        words.update(more)
        read += after
    composed = composed_of(snapshot, [d for d in read if d.formula], held)
    if not composed.whole:
        return {UNVERIFIABLE: "part_limit"}
    read += composed.read
    digests: dict[str, set[str]] = defaultdict(set)
    for d in read:
        digests[definition_key(d)].add(definition_digest(d))
        for document in d.calculation.told_by if d.calculation is not None else ():
            digests[f"{document}{_TAKEN}"].add(definition_digest(d))
    for rule in rules_given(snapshot):
        for document in rule.documents:
            digests[f"{document}{_TAKEN}"].add(_digest(rule["says"]))
    for d in held:
        if d._of_column is not None and d._of_column[0] in tables:
            digests[_line_key(d)].add(definition_digest(d))
    return {
        **sources,
        **{
            key: next(iter(found)) if len(found) == 1 else _digest("|".join(sorted(found)))
            for key, found in digests.items()
        },
    }


def changes(then: Mapping[str, str], now: Mapping[str, str]) -> tuple[str, list[str]]:
    """How the definitions read now differ from those read then: a code ("" when they are
    the same: definition_changed, a key's digest another; definition_deleted, a key read
    then and not now, held no more or no longer reached; definition_added, a key read now
    that was not then, the first of these that is so), and every key that differs, changed
    first. Either reading past what code reads in full: definitions_unverifiable, no key. What
    a document says of a column defines no word of the case, nor does one that a calculation
    takes something from: neither tells two apart."""
    if UNVERIFIABLE in then or UNVERIFIABLE in now:
        return "definitions_unverifiable", []
    then, now = (
        {k: digest for k, digest in read.items() if _OF_A_COLUMN not in k and _TAKEN not in k}
        for read in (then, now)
    )
    changed = sorted(k for k in then.keys() & now.keys() if then[k] != now[k])
    gone = sorted(then.keys() - now.keys())
    new = sorted(now.keys() - then.keys())
    code = (
        "definition_changed"
        if changed
        else "definition_deleted"
        if gone
        else "definition_added"
        if new
        else ""
    )
    return code, [*changed, *gone, *new]
