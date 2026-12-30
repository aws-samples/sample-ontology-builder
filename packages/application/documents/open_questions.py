"""The questions a document's calculations leave open, asked of what else its project's documents
say (core.documents.open_answers), what is picked of them kept by all that was asked.

One call for each definition that asks something: the same questions over the same statements
find what was picked then, at every step of a registration and at each one after. A document
added or changed is another call only where what is shown for a question is another. One call
more is made for the document where nothing was found for some of its questions and something was
for others: which of them ask the same (core.documents.same_questions), so that what was found
for one is found for each that asks it (`share`).

A reading names what it leaves open by the words of the documents: "trial runs left out". Where
nothing answers that, what defines those words is given, if the definition was not read with it
and it was read to something itself (`_defining`). Of 397 left open in 16 businesses and 18
databases 5 are read again for this, and 3 of them are held (2026-12-29)."""

import logging
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, NamedTuple

from pydantic import BaseModel

from application.artifacts import ArtifactNotFound
from application.documents.document_store import JsonFiles
from core.documents import asked_before
from core.documents.asked_before import Became, RuleTold, open_still
from core.documents.bearings import BEARING
from core.documents.definition_rules import Rule
from core.documents.given_rules import plain
from core.documents.open_answers import Picked, Pool, Question, Said, read, request
from core.documents.same_questions import MOST_OPEN, Asked, answered_by
from core.documents.same_questions import read as read_same
from core.documents.same_questions import request as request_same
from core.knowledge.document_definitions import CalculationLack, DocumentDefinition
from core.knowledge.proposal_identity import fingerprint
from core.query.document_calculation import own_words

log = logging.getLogger(__name__)


class Answer(NamedTuple):
    """An open question of a definition, and the statements that answer it."""

    question: Question
    picked: list[Picked]


@dataclass
class Found:
    """What was found for each question that the definition of `word` leaves open: the statements
    picked, or None where two of them answer it otherwise. `defined`: what defines the words of
    one that nothing was picked for. `read_with`: the statements it was read with, each by its
    document and its id, which answer nothing."""

    word: str
    questions: list[Question]
    picked: list[list[Picked] | None]
    defined: list[list[Picked]]
    read_with: Collection[tuple[str, str]]

    def answers(self, beside: Collection[int] = ()) -> list[Answer] | None:
        """What answers each question that something does; None where one stands that is not of
        `beside` (by its place): those are asked on, whatever the definition is held to."""
        each = zip(self.questions, self.picked, self.defined, strict=True)
        answers = [Answer(question, picked or defined) for question, picked, defined in each]
        if any(not answer.picked and n not in beside for n, answer in enumerate(answers)):
            return None
        return [answer for answer in answers if answer.picked]


class _At(BaseModel):
    """A statement picked, by its document and its id there, and its words that answer."""

    document: str
    statement: str
    quote: str


class _Kept(BaseModel):
    """What was picked of each question, in their order (None: two that answer it otherwise), and
    how many statements the call was not shown."""

    picked: list[list[_At] | None]
    left: int = 0


class _KeptSame(BaseModel):
    """Which open question asks the same as which answered one, by their numbers."""

    same: list[tuple[int, int]]


@dataclass
class OpenQuestions:
    """`pool`: what the documents say; `prefix`: where what is picked is kept; `read_as`: the
    definitions a text says the words of that were read to something, each by its document and its
    word."""

    files: JsonFiles
    client: Callable[[], Any]
    model: str
    prefix: str
    pool: Pool
    read_as: Callable[[str], Collection[tuple[str, str]]]
    # How many calls were made, how many questions were answered as one that asks the same, and
    # the most statements one of all was not shown.
    called: int = field(default=0, init=False)
    shared: int = field(default=0, init=False)
    left: int = field(default=0, init=False)
    _counting: Lock = field(default_factory=Lock, init=False)

    def look(
        self,
        d: DocumentDefinition,
        named: Sequence[DocumentDefinition],
        rules: Sequence[Rule],
        lacks: Sequence[CalculationLack],
    ) -> Found | None:
        """What is found for each question a definition left open, read with those its words name
        and with `rules`; None where there is nothing to look among, or no answer was written."""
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
            those = [None if each is None else [*map(_at, each)] for each in picked]
            kept = _Kept(picked=those, left=shown.left)
            self.files.put_json(key, kept.model_dump_json())
            with self._counting:
                self.called += 1
        with self._counting:
            self.left = max(self.left, shown.left)
        defined = [
            self._defining(question, every, given) if those == [] else []
            for question, those in zip(questions, picked, strict=True)
        ]
        read_with = {of[n - 1] for n in given}
        return Found(d.word, questions, picked, defined, read_with)

    def share(self, found: Sequence[Found], late: Callable[[], bool]) -> bool:
        """Gives each question nothing was found for what was found for those that ask the same,
        but what its definition was read with; False where it was too `late` to ask which do.
        Only what this document says is given on: what another one says takes a calculation from
        whoever may not read that. Nor is anything given to a definition that asks what two
        statements answer otherwise: that one stands."""
        found = sorted(found, key=lambda one: one.word)  # one request, however they are read
        answered = answered_by(
            [
                (Asked(one.word, question), picked)
                for one in found
                for question, picked in zip(one.questions, one.picked, strict=True)
                if picked and {p.said.document_id for p in picked} == {self.pool.document}
            ]
        )
        opened = [
            (one, at)
            for one in found
            if None not in one.picked
            for at, picked in enumerate(one.picked)
            if not picked and not one.defined[at]
        ][:MOST_OPEN]
        if not answered or not opened:
            return True
        asks = [Asked(one.word, one.questions[at]) for one, at in opened]
        asked = request_same(self.pool.name, asks, answered, self.model)
        key = f"{self.prefix}/answers/{fingerprint([asked])}.json"
        same = self._kept_same(key)
        if same is None:
            if late():
                return False
            same = read_same(self.client(), asked, len(asks), len(answered))
            if same is None:
                log.warning("document.same_questions_unwritten")
                return True
            self.files.put_json(key, _KeptSame(same=same).model_dump_json())
            self.called += 1
        for n, (one, at) in enumerate(opened, 1):
            those = {_by(p): p for o, a in same if o == n for p in answered[a - 1].picked}
            one.picked[at] = [p for by, p in those.items() if by not in one.read_with]
            self.shared += bool(one.picked[at])
        return True

    def _kept_same(self, key: str) -> list[tuple[int, int]] | None:
        try:
            return _KeptSame.model_validate_json(self.files.get_json(key)).same
        except ArtifactNotFound, ValueError:
            return None

    def _defining(
        self, question: Question, shown: Sequence[Said], given: Collection[int]
    ) -> list[Picked]:
        """What defines the words a question is named by, where no statement answers it. "The rows
        of trial runs" are what a trial run was read to be, and no sentence says so. The words of
        one that was read to nothing were there to be picked."""
        those = self.read_as(question.name)
        return [
            Picked(s, s.statement.evidence.quote)
            for n, s in enumerate(shown, 1)
            if n not in given
            and s.statement.kind not in BEARING
            and (s.document_id, plain(s.statement.term)) in those
        ]

    def _kept(self, key: str, shown: Sequence[Said]) -> list[list[Picked] | None] | None:
        try:
            kept = _Kept.model_validate_json(self.files.get_json(key))
        except ArtifactNotFound, ValueError:
            return None
        said = {(s.document_id, s.statement.id): s for s in shown}
        return [
            None if p is None else [Picked(said[at.document, at.statement], at.quote) for at in p]
            for p in kept.picked
        ]


def asked_on(
    files: JsonFiles,
    client: Callable[[], Any],
    model: str,
    prefix: str,
    d: DocumentDefinition,
    rules: Sequence[RuleTold],
    before: Sequence[CalculationLack],
    now: Sequence[CalculationLack],
) -> list[CalculationLack]:
    """Of what a definition asked before it was told the rows of `rules`, what neither they answer
    nor `now` asks again (core.documents.asked_before): kept by all that was asked, as what is
    picked is. All of it where the model does not say, and one of a name that is asked now once."""
    questions, since = ([Question(x.name, x.asks) for x in each] for each in (before, now))
    definition = {"word": d.word, "definition": own_words(d), "document": d.document_name}
    asked = asked_before.request(definition, rules, questions, since, model)
    key = f"{prefix}/answers/{fingerprint([asked])}.json"
    try:
        said = Became.model_validate_json(files.get_json(key))
    except ArtifactNotFound, ValueError:
        if (said := asked_before.read(client(), asked)) is not None:
            files.put_json(key, said.model_dump_json())
        else:
            log.warning("document.asked_before_unwritten")
    left = range(len(before)) if said is None else open_still(said, rules, len(before), len(now))
    names = {plain(x.name) for x in now}
    return [before[n] for n in left if plain(before[n].name) not in names]


def _is_in(said: Said, words: str) -> bool:
    """Whether a definition was read with a statement: it is of its words, or a rule of it."""
    each = (plain(x) for x in (said.statement.text, said.statement.evidence.quote))
    return any(x and x in words for x in each)


def _defines(said: Said, d: DocumentDefinition) -> bool:
    """Whether a statement defines the same word: another document's holds or this one does,
    which is their owner's to say, and is no answer to what this one leaves open."""
    return plain(said.statement.term) == plain(d.word)


def _by(p: Picked) -> tuple[str, str]:
    return p.said.document_id, p.said.statement.id


def _at(p: Picked) -> _At:
    return _At(document=p.said.document_id, statement=p.said.statement.id, quote=p.quote)
