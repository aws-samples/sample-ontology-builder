"""People's edits the source changed under (core.knowledge.held_edits), each a decision card
of the review registry, as an analysis's metric decisions are (expansion_intake).

The card's candidate is the change a person adopts: the edit applied again on the source
as it is now, or the item without the values gone. Rejecting it is the other choice (the
edit dropped, or kept as it is). Its case is scoped to the column and HELD, apart from
any other case of its target: a column's decisions are one card (each an alternative),
each term or metric naming its values one. Writing them again (the
next analysis, a resumed publish) writes none twice: each held edit is marked once
(HELD_EDIT#, by its key), and a finding already marked is not registered again, whatever
became of its card. A card is shown while the knowledge still shows what it found
(shown): a decision a person made again, or values back in the column, settle it.
"""

from typing import Any

from pydantic import TypeAdapter

from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionConflict
from core.knowledge.edit import Change, EditError
from core.knowledge.held_edits import HeldCards, HeldEdit, rebuilt
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.registration import DecisionNeed, classify

CONTEXT = "DECISION_CONTEXT#"
MARK = "HELD_EDIT#"
EXTRACTOR = "held-edits-v1"
# The scope a held edit's case is kept in, apart from any other case of its target.
HELD = "held"
# The most of a card's reason kept (several held edits of one column said together).
REASON_CHARS = 2000


def _need(held: list[HeldEdit], members: list[str]) -> DecisionNeed:
    return DecisionNeed(
        question=held[0].question if len(held) == 1 else f"{held[0].question} 외 {len(held) - 1}건",
        reason="\n".join(h.reason for h in held)[:REASON_CHARS],
        alternatives=held[0].alternatives,
        affected=[f"edit:{h.key}" for h in held],
        members=members,
        impact="unknown",
    )


def hold_edit(
    registry: ExpansionRegistry,
    project: str,
    held: HeldEdit,
    *,
    run_id: str,
    source_id: str,
    knowledge_version: int,
    expected_version: int | None,
    mapping: dict[str, str] | None = None,
) -> str | None:
    """`held` as a decision card (module doc): its candidate's id, or None when it was
    written before. `mapping`: a legacy snapshot's table ids to the canonical ones its candidates
    are kept in."""
    mark = MARK + held.key
    if registry.records.get(project, mark) is not None:
        return None
    change = TypeAdapter(Change).validate_python(held.change, context=STORED)
    table = held.table
    if mapping:
        from core.knowledge.identifier_references import remap_references

        change = remap_references(change, mapping)
        table = mapping.get(table, table)
    candidate = registry.observe(
        project,
        change,
        source_kind="analysis",
        source_id=source_id,
        content_version=str(knowledge_version),
        locator="edit:" + held.key,
        extractor=EXTRACTOR,
        run_id=run_id,
        knowledge_version=knowledge_version,
        scope={"table": table, "column": held.column, "edit": HELD},
        original=held.edit,
        expected_knowledge_version=expected_version,
    )
    key = CONTEXT + candidate.case_id
    for _ in range(6):
        previous = registry.records.get(project, key)
        kept = [
            HeldEdit.model_validate(h)
            for h in ((previous.data if previous else {}).get("held_edits") or [])
            if h.get("key") != held.key
        ]
        together = [*kept, held]
        need = _need(together, [f"{table}.{held.column}"])
        candidates = {
            **((previous.data if previous else {}).get("held_candidates") or {}),
            candidate.id: held.key,
        }
        context = {
            **classify(grounded=True, need=need).model_dump(mode="json"),
            "decision_key": fingerprint(
                [project, "held-edit", candidate.case_id, sorted(h.key for h in together)]
            ),
            "held_edits": [h.model_dump(mode="json") for h in together],
            # Which held edit each candidate is the change of (adopted: made again, rebuilt).
            "held_candidates": candidates,
        }
        try:
            registry.records.transact(
                project,
                {key: previous.revision if previous else None, mark: None},
                {key: context, mark: {"case_id": candidate.case_id}},
                knowledge_version=expected_version,
            )
            return candidate.id
        except ExpansionConflict:
            if registry.records.get(project, mark) is not None:
                return None
    raise ExpansionConflict("The held edit's card is being written; retry")


def shown(
    snapshot: KnowledgeSnapshot | None, context: dict[str, Any], cards: HeldCards | None = None
) -> bool:
    """Whether a card's context is shown: one of no held edit, or one some of whose held
    edits the knowledge still shows. `cards`: of `snapshot`, kept over a list's cards."""
    held = context.get("held_edits")
    if not held or snapshot is None:
        return True
    cards = cards if cards is not None and cards.snapshot is snapshot else HeldCards(snapshot)
    return any(cards.still_held(HeldEdit.model_validate(h)) for h in held)


def adopted_change(
    registry: ExpansionRegistry, project: str, case_id: str, candidate_id: str, snapshot
) -> Change | None:
    """The change a held edit's candidate is adopted as, made again from `snapshot` (as
    stored): None for a candidate of no held edit. Refused (ValueError, said in Korean)
    where its item changed since the card was made, or its finding no longer holds."""
    row = registry.records.get(project, CONTEXT + case_id)
    data = row.data if row else {}
    key = (data.get("held_candidates") or {}).get(candidate_id)
    held = next((h for h in data.get("held_edits") or [] if h.get("key") == key), None)
    if held is None:
        return None
    try:
        return rebuilt(snapshot, HeldEdit.model_validate(held))
    except EditError as error:
        raise ValueError(str(error)) from error
