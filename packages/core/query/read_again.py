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
they let through, and what was held by them is not known to be held. One that holds something is
what the word is computed by; but where nothing it was read with has changed and it computes
another thing, neither is surer than the other: the first stands, and the other is kept for
whoever reviews it (ReadCalculation.read_anew).
"""

from collections.abc import Sequence

from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.query.document_calculation import CHECKS, alike, as_read, asks_of
from core.query.held import HeldDefinition


def standing(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    after: ReadCalculation,
    others: Sequence[DocumentDefinition],
) -> ReadCalculation:
    """What `d` is computed by, `after` what was read of it now and its own calculation what
    was before. `others`: the definitions it is held among."""
    before = next((p.calculation for p in d.parts if p.calculation and p.calculation.held), None)
    if before is None or before.checks != CHECKS:
        return after
    if not _of_the_same_files(before, after):
        return after
    # One of them may have been analysed again since.
    before = before.model_copy(update={"rules_of": {i: after.rules_of[i] for i in before.rules_of}})
    held = as_read(snapshot, d.model_copy(update={"calculation": before}), others)
    if held is None:
        return after
    if after.held is not None:
        now = HeldDefinition.model_validate(after.held)
        if before.given != after.given or alike(with_field_columns(snapshot), held, now):
            return after
        return before.model_copy(update={"read_anew": after.held})
    unseen = after.rules_of.keys() - before.rules_of.keys()
    unseen |= {*(after.of_codes or [])} - {*(before.of_codes or [])}
    return after if unseen or asks_of(before, after) else before


def _of_the_same_files(before: ReadCalculation, after: ReadCalculation) -> bool:
    """Whether each document whose rules `before` was read with is one `after` was, its file
    the same (its analysis, where the file was not kept with the reading)."""
    return all(
        i in after.rules_of
        and (
            after.rules_in.get(i) == file
            if (file := before.rules_in.get(i))
            else at == after.rules_of[i]
        )
        for i, at in before.rules_of.items()
    )
