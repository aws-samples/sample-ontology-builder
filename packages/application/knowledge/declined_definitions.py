"""The documents' definitions an owner declined, as a question must no longer be given them.

A definition a person rejects on its card, or keeps apart from the figure it names, leaves
those a question is read with (document_definitions.pending). Its statement stays in its
document, which a question's writers are also given for what it states of their tables
(core.documents.given_rules): "Key account = a vendor whose flag is Y", rejected, was still
handed to every question of key accounts (2026-12-24). These are the ones to leave out.
"""

from collections.abc import Iterator

from application.knowledge.document_definitions import CONTEXT, PENDING, _held
from application.knowledge.expansion_store import ExpansionRepository, Row
from core.documents.given_rules import plain
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import STORED

CANDIDATE = "CANDIDATE#"
DECLINED = frozenset({"rejected", "separate"})


class DeclinedDefinitions:
    """Of a project, each declined definition's document with its word, and with its words (a
    rule of no word is known by them), read once while the registry's revision stays (each
    write of its rows moves it: ExpansionRepository.revision)."""

    def __init__(self, records: ExpansionRepository) -> None:
        self._records = records
        self._read: dict[str, tuple[int, frozenset[tuple[str, str]]]] = {}

    def __call__(self, project: str) -> frozenset[tuple[str, str]]:
        # Read before the rows: a write between the two is read again next time.
        revision = self._records.revision(project)
        kept = self._read.get(project)
        if kept is None or kept[0] != revision:
            kept = self._read[project] = (revision, self._listed(project))
        return kept[1]

    def _listed(self, project: str) -> frozenset[tuple[str, str]]:
        declined = {
            row.key.removeprefix(CANDIDATE): str(row.data.get("case_id", ""))
            for row in self._rows(project, CANDIDATE)
            if row.data.get("status") in DECLINED
        }
        if not declined:
            return frozenset()
        held: list[DocumentDefinition] = []
        for case in dict.fromkeys(declined.values()):
            card = self._records.get(project, CONTEXT + case)
            held += _held(card.data if card else None)
        held += [
            DocumentDefinition.model_validate(row.data["definition"], context=STORED)
            for row in self._rows(project, PENDING)
        ]
        return frozenset(
            (d.document_id, plain(words))
            for d in held
            if d.candidate_id in declined
            for words in (d.word, d.meaning)
            if words.strip()
        )

    def _rows(self, project: str, prefix: str) -> Iterator[Row]:
        after = ""
        while True:
            rows, following = self._records.page(project, prefix, 100, after)
            yield from rows
            if following is None:
                return
            after = following
