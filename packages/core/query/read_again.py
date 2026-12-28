"""What stands of a calculation read before, where its words are read again.

A document's calculations are read again whenever another document may change them, and with
each analysis (application/documents/calculation_readings). A reading that holds nothing is no
proof that the one before was wrong: of the definitions of 18 databases, four once held were let
go by a later reading of the same words, by a slip of its writing or a question of what the
words had answered (2026-12-26). So one held to its words stands over a later one that holds
nothing, while all it was read with is what it was: what its document says of the word and of
those it names, and the files whose rules it was read with.

Not where the later one was read with the rules of a document the first had not seen, or with
those of what says its codes, asks of what the first took for granted (document_calculation.
asks_of), or finds what the document says against itself. Nor where the first was held to its
words by other checks than those of now (document_calculation.CHECKS): they were changed for what
they let through, and what was held by them is not known to be held. A document that has come
since, or in another file, may say the word and rule nothing new of it, as one that makes a figure
of its own of it does: all that was given to the two is then the same, to the letter
(ReadCalculation.given), and a slip of the later one is a slip still (2026-12-27). A question it
asks then is heard.

Read with more rules beside it than before, a definition is asked of all over again, and one of
its readings asks what two had answered: of eight businesses read once, six right calculations
were let go so (2026-12-29), the takings of a hut for a line on who keeps its lantern. So the one
held stands there too, where the later reading itself finds nothing in what is new
(`nothing_in`): it says of each of those rules that it changes nothing, and what it asks is of
none of them. Of just what it was read from it is not read again at all, but where another
reading may say more (`may_say_more`).

One that holds something is what the word is computed by; but where nothing it was read with has
changed and it computes another thing, neither is surer than the other: the first stands, and
the other is kept for whoever reviews it (ReadCalculation.read_anew). A column as it stands and
what its sizes are called ("up to 4 is mild") are no two things, though: words that say both are
read to the more they say, whichever of the two was read first.
"""

from collections.abc import Callable, Collection, Sequence
from typing import Any

from pydantic import ValidationError

from core.documents.definition_rules import Rule
from core.knowledge.codes_told import places_read, places_told
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.query.document_calculation import (
    CHECKS,
    _days_said,
    _said,
    alike,
    as_read,
    asks_of,
)
from core.query.held import HeldDefinition
from core.query.plan.held import _walk
from core.query.spec import Condition


def held_before(d: DocumentDefinition) -> ReadCalculation | None:
    """What a definition was held to when its document was last registered: nothing where that is
    in a form this release does not know."""
    before = next((p.calculation for p in d.parts if p.calculation and p.calculation.held), None)
    if before is not None:
        try:
            HeldDefinition.model_validate(before.held)
        except ValidationError:
            return None
    return before


def standing(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    after: ReadCalculation,
    others: Sequence[DocumentDefinition],
    *,
    alone: bool = False,
) -> ReadCalculation:
    """What `d` is computed by, `after` what was read of it now and its own calculation what
    was before. `others`: the definitions it is held among. `alone`: the later reading holds
    nothing, and finds nothing in what it was given besides (nothing_in)."""
    before = held_before(d)
    if before is None or before.checks != CHECKS:
        return after
    if (before := _with_those_of_now(before, after, others, alone)) is None:
        return after
    held = as_read(snapshot, d.model_copy(update={"calculation": before}), others)
    if held is None:
        return after
    if after.held is not None:
        now = HeldDefinition.model_validate(after.held)
        if before.given != after.given or _names_the_sizes(now, held):
            return after
        if _names_the_sizes(held, now):
            return before
        if alike(with_field_columns(snapshot), held, now):
            return after
        return before.model_copy(update={"read_anew": after.held})
    if alone:
        return before
    unseen = after.rules_of.keys() - before.rules_of.keys()
    unseen |= {*(after.of_codes or [])} - {*(before.of_codes or [])}
    return after if unseen or asks_of(before, after) else before


def nothing_in(
    new: Sequence[tuple[int, Rule]],
    known: Sequence[str],
    before: ReadCalculation,
    after: ReadCalculation,
    said: Callable[[str], Collection[str]],
) -> bool:
    """Whether a later reading that holds nothing finds nothing in the rules that are `new` to it,
    each by its number: every reading says of each that it changes nothing, and what is asked
    says no number, day or defined word (`said`: which a text says) that they write and what was
    given before (`known`) does not; of one said elsewhere, or told of another word, no defined
    word at all, that one among them. "From April a hut boarded up is no longer counted" is said
    to change nothing by the very reading that asks which huts are counted since April
    (2026-12-29).

    Not where it asks what the words never say (asks_of), or for what no SQL writes: code says
    that of what is written, whoever reads it."""
    if after.held is not None or after.carried is None or asks_of(before, after):
        return False
    if {n for n, _ in new} & {*after.carried} or any(x.why == "operation" for x in after.lacks):
        return False
    asked = "\n".join(f"{x.name}\n{x.asks}" for x in after.lacks)
    told, given = "\n".join(rule.words() for _, rule in new), "\n".join(known)
    elsewhere = "\n".join(f"{r.words()}\n{r.about}" for _, r in new if r.of or r.about)
    if {*said(asked)} & {*said(elsewhere)}:
        return False
    each: list[Callable[[str], Collection[Any]]] = [_said, _days_said, said]
    return not any(({*says(asked)} & {*says(told)}) - {*says(given)} for says in each)


def may_say_more(read: ReadCalculation) -> bool:
    """Whether another reading of just what this one was read from may be taken for it: of a
    column as it stands, one that names its sizes is (_names_the_sizes)."""
    figure = (read.held or {}).get("figure") or {}
    return bool(figure.get("column"))


def _names_the_sizes(one: HeldDefinition, other: HeldDefinition) -> bool:
    """Whether one of two readings names the sizes of the very column that the other reads as it
    stands."""
    column = other.figure.column if other.figure is not None else None
    if column is None or one.labels is None:
        return False
    read = {(m.table, m.column) for _, m in _walk(one.labels) if isinstance(m, Condition)}
    return read == {(column.table, column.column)}


def _with_those_of_now(
    before: ReadCalculation,
    after: ReadCalculation,
    others: Sequence[DocumentDefinition],
    alone: bool = False,
) -> ReadCalculation | None:
    """What was read before, as one read with the documents of now, each in its analysis of now;
    None where one it was read with is gone, or may say otherwise of it in the file it is by now
    (in its analysis, where the file was not kept with the reading).

    Where the two were given the same and the later asks nothing, what has come since said
    nothing of it. What a code is, is no part of what was given: a document that says so of a
    column it reads may have told the later one alone. (Not where the two are known to be told the
    same of those columns, and the later finds nothing in what is new: `alone`.)"""
    same = before.given != "" and before.given == after.given and after.why != "open"
    read = {at[:2] for at in places_read(before.held)}
    telling = {o.document_id for o in others if any(at[:2] in read for at in places_told(o))}
    seen: set[str] = set()
    for i, at in after.rules_of.items():
        if alone or (same and i not in telling):
            seen.add(i)
        elif i in before.rules_of:
            file = before.rules_in.get(i)
            if (after.rules_in.get(i) != file) if file else at != before.rules_of[i]:
                return None
            seen.add(i)
    if before.rules_of.keys() - seen:
        return None
    return before.model_copy(
        update={
            "rules_of": {i: at for i, at in after.rules_of.items() if i in seen},
            "rules_in": {i: of for i, of in after.rules_in.items() if i in seen},
            "of_words": after.of_words if same or alone else before.of_words,
        }
    )
