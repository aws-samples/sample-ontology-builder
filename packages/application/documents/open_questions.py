"""The questions a document's calculations leave open, asked of what else its project's documents
say (core.documents.open_answers), what is picked of them kept by all that was asked.

One call for each definition that asks something: the same questions over the same statements
find what was picked then, at every step of a registration and at each one after. A document
added or changed is another call only where what is shown for a question is another."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, NamedTuple

from pydantic import BaseModel

from application.artifacts import ArtifactNotFound
from application.documents.document_store import JsonFiles
from core.documents.definition_rules import Rule
from core.documents.given_rules import plain
from core.documents.open_answers import Picked, Pool, Question, Said, read, request
from core.knowledge.document_definitions import CalculationLack, DocumentDefinition
from core.knowledge.proposal_identity import fingerprint
from core.query.document_calculation import own_words

log = logging.getLogger(__name__)


class Answer(NamedTuple):
    """An open question of a definition, and the statements that answer it."""

    question: Question
    picked: list[Picked]


class _At(BaseModel):
    """A statement picked, by its document and its id there, and its words that answer."""

    document: str
    statement: str
    quote: str


class _Kept(BaseModel):
    """What was picked of each question, in their order, and how many statements the call was
    not shown."""

    picked: list[list[_At]]
    left: int = 0


@dataclass
class OpenQuestions:
    """`pool`: what the documents say; `prefix`: where what is picked is kept."""

    files: JsonFiles
    client: Callable[[], Any]
    model: str
    prefix: str
    pool: Pool
    # How many calls were made, and the most statements one of all was not shown.
    called: int = field(default=0, init=False)
    left: int = field(default=0, init=False)
    _counting: Lock = field(default_factory=Lock, init=False)

    def answers(
        self,
        d: DocumentDefinition,
        named: Sequence[DocumentDefinition],
        rules: Sequence[Rule],
        lacks: Sequence[CalculationLack],
    ) -> list[Answer] | None:
        """What answers each question a definition left open, read with those its words name and
        with `rules`; None where one of them stands."""
        questions = [Question(lack.name, lack.asks) for lack in lacks]
        shown = self.pool.shown("\n".join(q.said() for q in questions))
        every = shown.each()
        words = plain("\n".join([*map(own_words, [d, *named]), *(r.words() for r in rules)]))
        given = {n for n, s in enumerate(every, 1) if _is_in(s, words) or _defines(s, d)}
        if len(given) == len(every):  # nothing is said that it was not read with
            return None
        definition = {"word": d.word, "definition": own_words(d), "document": self.pool.name}
        asked = request(definition, questions, given, shown, self.model)
        of = [(s.document_id, s.statement.id) for s in every]
        key = f"{self.prefix}/answers/{fingerprint([asked, of])}.json"
        picked = self._kept(key, every)
        if picked is None:
            picked = read(self.client(), asked, len(questions), given, shown)
            if picked is None:
                log.warning("document.answers_unwritten")
                return None
            kept = _Kept(picked=[[*map(_at, each)] for each in picked], left=shown.left)
            self.files.put_json(key, kept.model_dump_json())
            with self._counting:
                self.called += 1
        with self._counting:
            self.left = max(self.left, shown.left)
        if not all(picked):
            return None
        return [Answer(q, p) for q, p in zip(questions, picked, strict=True)]

    def _kept(self, key: str, shown: Sequence[Said]) -> list[list[Picked]] | None:
        try:
            kept = _Kept.model_validate_json(self.files.get_json(key))
        except ArtifactNotFound, ValueError:
            return None
        said = {(s.document_id, s.statement.id): s for s in shown}
        return [
            [Picked(said[at.document, at.statement], at.quote) for at in p] for p in kept.picked
        ]


def _is_in(said: Said, words: str) -> bool:
    """Whether a definition was read with a statement: it is of its words, or a rule of it."""
    each = (plain(x) for x in (said.statement.text, said.statement.evidence.quote))
    return any(x and x in words for x in each)


def _defines(said: Said, d: DocumentDefinition) -> bool:
    """Whether a statement defines the same word: another document's holds or this one does,
    which is their owner's to say, and is no answer to what this one leaves open."""
    return plain(said.statement.term) == plain(d.word)


def _at(p: Picked) -> _At:
    return _At(document=p.said.document_id, statement=p.said.statement.id, quote=p.quote)
