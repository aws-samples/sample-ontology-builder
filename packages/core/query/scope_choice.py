"""Whose rows a question asked as someone means, when a default filter would decide it.

A person's default filter (query/default_filter.py) holds a question naming no customer to the
asker's own ("우리 회사"). A question saying who asks or as whom ("(관리자 계정으로)": the spec's
`asked_as`, the question's own words the intent wrote down) states a view the default may not be: an
administrator sees every customer, or only theirs. That is the person's to say, never read silently
either way, even for an administrator: asked back, the default's reading against every customer's,
each with its figure where the answer is one figure (the same spec, compiled and run as the answer
is). Two readings giving one figure decide nothing and are not asked.

The pick is the conversation's: answering makes the asked words a term of the
conversation (query/terms.term_from_option), whose meaning is one of the two this module
writes, so a later question asked as the same view reads as picked, asked no more. A
question naming its customer, or all of them, lifts the default before (no ask then);
one saying nothing of who asks keeps the default, as before; one naming the default's
own value (its customer's id) asks nothing either: the person said whose rows.
"""

from collections.abc import Callable, Collection

from core.knowledge.labels import note_names
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge, TermRef
from core.knowledge.semantics import _norm
from core.query.asked_words import asked as asked_sentence
from core.query.asker import asker
from core.query.default_filter import (
    _kinds,
    placed_refs,
    roles,
    with_default_filters,
)
from core.query.default_reading import (
    Reading,
    acknowledge,
    applied,
    current_scope,
    meanings,
    reading,
    word_said,
)
from core.query.notes import Note, note
from core.query.spec import Clarification, Option, QuerySpec


def _said(asked_as: str, words: list[str]) -> bool:
    """Whether the asked-as words are the person's own (in the question or their words)."""
    wanted = _norm(asked_as.strip("()[] "))
    return bool(wanted) and any(wanted in _norm(w) for w in words if w)


def _meanings(asked_as: str, term: TermKnowledge, kind: str) -> dict[Reading, str]:
    return meanings(asked_as, term, kind, "criteria")


def _defaults(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[tuple[TermKnowledge, str]]:
    """Each default term the spec was counted with that scopes whose rows they are: one
    holding an identifier column (role identifier, or a column bound to a concept) to the
    asker's own, with the word of its column's kind. A default of another kind (a state
    the person reads by default) is no asker's scope: kept whatever is picked here."""
    bound = {(b.table, c) for k in snapshot.concepts for b in k.bindings for c in b.columns}
    found: dict[str, tuple[TermKnowledge, str]] = {}
    for term, ref in placed_refs(snapshot, spec):
        column = next(
            (c for c in snapshot.table(ref.table or "").columns if c.name == ref.column), None
        )
        if column is None or not (column.role == "identifier" or (ref.table, ref.column) in bound):
            continue
        kinds = _kinds(snapshot, ref)
        found.setdefault(term.term, (term, kinds[0] if kinds else ""))
    return list(found.values())


def every_reading(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    undefaulted: QuerySpec,
    question: str,
    widened: Collection[str] = (),
) -> QuerySpec:
    """`spec` read over every one of the asked default's kind: the spec before the
    defaults, given every other default again (another identifier's, a branch, too) and
    every condition of its own: only the default the question back names is lifted."""
    defaults = _defaults(snapshot, spec)
    lifted = {defaults[0][0].term} if defaults else set()
    others = snapshot.model_copy(
        update={"terms": [t for t in snapshot.terms if t.term not in lifted]}
    )
    return with_default_filters(others, undefaulted, question, widened)


def picked(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Reading | None:
    """The reading the conversation picked for the spec's asked-as words: a term of the
    conversation of those words, meaning one of this module's readings; None: not picked."""
    asked = spec.asked_as.strip()
    if not asked:
        return None
    # The default asked of (the question back names the first): only its readings.
    defaults = _defaults(snapshot, spec)[:1]
    for t in snapshot.terms:
        if not t.source.startswith("conversation:"):
            continue
        if _norm(t.term) not in {_norm(asked), _norm(asked.strip("()[] "))}:
            continue
        if not word_said(t.term, asked, asker()):
            continue
        for term, kind in defaults:
            if (chosen := reading(snapshot, t, term, kind, "criteria")) is not None:
                return chosen
    return None


def scope_choice(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    undefaulted: QuerySpec,
    words: list[str],
    rows: Callable[[QuerySpec], list[list[str | None]] | None] | None = None,
    question: str = "",
    *,
    remember: bool = True,
) -> Clarification | None:
    """The question back for a spec counted with a default filter whose question says who
    asks (`asked_as`, the person's own words: `words`): the default's reading or every
    one of its kind, each with its figure where the answer is one figure (`rows`); None
    when not asked: no such words, no default applied, picked before, or one figure."""
    asked = spec.asked_as.strip()
    if not asked or not spec.defaulted or not _said(asked, words):
        return None
    selected = picked(snapshot, spec)
    if selected is not None:
        if remember:
            defaults = _defaults(snapshot, spec)
            if defaults:
                term, kind = defaults[0]
                refs = [ref for default, ref in placed_refs(snapshot, spec) if default == term]
                acknowledge(snapshot, term, kind, refs, selected, question)
        return None
    # A choice may already have lifted the original first default for another path.
    # Keep every other default, instead of treating the next one as a new first choice.
    before = applied(snapshot)
    if before is not None and before.lifted:
        original = with_default_filters(before.original, spec, question)
        prior = _defaults(before.original, original)
        if prior and prior[0][0].term in before.lifted:
            return None
    defaults = _defaults(snapshot, spec)
    if not defaults:
        return None
    if (
        current_scope(
            snapshot,
            defaults[0][0],
            question or (words[0] if words else ""),
            original="\n".join(words[1:]) or None,
        )
        == "own"
    ):
        # The question names the default's own customer: whose rows is said, not asked
        # ("(관리자 계정 기준)" beside the customer's own id is not asked ours or all).
        return None
    figures: dict[Reading, str] = {}
    if rows is not None and not spec.dimensions and len(spec.measures) == 1:
        every = every_reading(snapshot, spec, undefaulted, question)
        readings: tuple[tuple[Reading, QuerySpec], ...] = (("ours", spec), ("all", every))
        for reading, read in readings:
            found = rows(read)
            if found and len(found) == 1 and found[0] and found[0][-1] is not None:
                figures[reading] = str(found[0][-1])
        if len(figures) == 2 and figures["ours"] == figures["all"]:
            return None  # one figure either way: nothing to choose
    term, kind = defaults[0]
    meanings = _meanings(asked, term, kind)
    values = ", ".join(sorted({v for r in term.refers for v in r.values}))
    # In the reader's language, as outside_default's same choice is.
    labels: dict[Reading, str] = {
        "ours": asked_sentence("default_scope_option", options="", word=term.term, values=values),
        "all": asked_sentence("all_scope_option", options="", word=kind).replace("  ", " "),
    }
    options = [
        Option(
            label=labels[reading],
            description=(f"{labels[reading]}: {figures[reading]}" if reading in figures else ""),
            meaning=meanings[reading],
        )
        for reading in ("ours", "all")
    ]
    return Clarification(
        kind="choice",
        term=asked,
        question=asked_sentence("scope", word=asked, options=", ".join(o.label for o in options)),
        options=options,
    )


def picked_all_notes(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Note]:
    """What an answer counted over every customer, as the conversation picked, says."""
    return [
        note(
            "scope.default_filter_picked_all",
            term=term.term,
            asked_as=spec.asked_as.strip(),
            values=", ".join(sorted({v for r in term.refers for v in r.values})),
        )
        for term, _ in _defaults(snapshot, spec)[:1]
    ]


def uncovered_choice(
    snapshot: KnowledgeSnapshot, missing: list[tuple[TermKnowledge, TermRef]]
) -> Clarification:
    """The question back for a default filter that does not reach a table the spec reads
    (default_filter.uncovered_reads): which of that table's columns of the term's kind is
    the asker's, one option each (an upload's customer, its uploader's), the term's values
    held on it. Every customer is no option: it is the person's to ask for, by its words,
    never a default left unapplied made good."""
    term, ref = missing[0]
    table = snapshot.table(ref.table or "")
    shown = note_names(snapshot).get(table.id, table.label or table.name)
    values = ", ".join(sorted(ref.values))
    labels = {c.name: c.label or c.name for c in table.columns}
    options = [
        Option(
            label=asked_sentence(
                "column_scope_option", options="", word=labels.get(column, column)
            )[:120],
            description=asked_sentence(
                "column_scope_rows",
                options="",
                word=labels.get(column, column),
                table=shown,
                values=values,
            )[:300],
            meaning=(
                f"'{term.term}'은(는) {shown}에서 {labels.get(column, column)}({column})이 "
                f"{values}인 행"
            ),
            refers=[TermRef(table=table.id, column=column, values=list(ref.values))],
        )
        for column in roles(snapshot, ref)
        if column in labels
    ]
    return Clarification(
        kind="choice",
        term=term.term,
        question=asked_sentence(
            "uncovered_scope",
            word=term.term,
            table=shown,
            options=", ".join(o.label for o in options),
        ),
        options=options,
    )
