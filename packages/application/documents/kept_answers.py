"""What the readings of a calculation wrote, kept with all they were read from.

A calculation is held to its document's words by the checks of the release that read it
(core.query.document_calculation.CHECKS). A release with other checks cannot tell whether they
hold it, and let each go to be read again: what two readings had answered alike a third asks, and
of 175 words of eight businesses twelve right calculations are lost so, of 403 definitions of 18
databases eleven (2026-12-29). What the two wrote is enough to tell by. The later release holds
that to its own checks, as if it had just been written, and asks no model; where it does not hold,
or computes anything else, the definition is read again.

The words of each document are kept with that document alone, under the number of the reading. One
that is deleted takes its own with it, and what was read with them is held to nobody's words any
more: it is read again. Kept with them is who wrote it and what it was told to do (`WrittenBy`),
which a later release that holds it leaves as it was: what another model or another prompt wrote
can be found by it.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel

from application.documents.document_store import JsonFiles, document_prefix
from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    Wrote,
    together,
)
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.query import document_calculation as dc
from core.query.asked_relations import ReadRows
from core.query.document_names import letters
from core.query.held import HeldDefinition

# Something a document says: the document, and its place among what is kept of that.
type _At = tuple[str, int]


class WrittenBy(BaseModel):
    """Who wrote what is kept: the model, the prompt and the form of the answer it was given, each
    by its digest, and the checks it was held to then."""

    model: str
    prompt: str
    form: str
    checks: int


class _Stated(BaseModel):
    """A statement of a definition as it was read, and the passage of its document it stood in."""

    definition: DocumentDefinition
    passage: str | None = None


class _Words(BaseModel):
    """What one document says of all that a calculation was read from."""

    statements: list[_Stated] = []
    rules: list[dict[str, Any]] = []
    # What of its words code holds (document_calculation.KeptByCode).
    clauses: list[str] = []


class _Readings(BaseModel):
    """The readings of a calculation, with what they were read from: each of it by where it is
    said, and the words of its own document."""

    by: WrittenBy
    own: _Words
    # The other documents whose words it was read with.
    others: list[str]
    of: list[_At]
    named: list[list[_At]]
    rules: list[_At]
    # Of those rules the numbers that code holds, and the clauses it does.
    rules_held: list[int]
    clauses: list[_At]
    headings: dict[str, str]
    # What answers a question of an earlier reading: a word of `named`, or a rule, by its number.
    answers: list[tuple[Literal["word", "rule"], int, str]]
    # Of each reading each record, and what it had been asked before it wrote that.
    wrote: list[list[tuple[dict[str, Any] | None, list[str]]]]
    # What the readings it was held by say of its rules, by their numbers.
    uses: tuple[list[int] | None, list[int], list[int]]


def _uses(read: ReadCalculation) -> tuple[list[int] | None, list[int], list[int]]:
    return read.carried, read.asked, read.left_again


def _key(project: str, document: str, number: str) -> str:
    return f"{document_prefix(project, document)}/readings/{number}.json"


def keep_answers(
    files: JsonFiles,
    project: str,
    d: DocumentDefinition,
    named: Sequence[DocumentDefinition],
    rules: Sequence[Rule],
    said_by: Sequence[Sequence[str]],
    headings: Mapping[str, str],
    answers: Mapping[str, str],
    kept: dc.KeptByCode,
    read: ReadCalculation,
    by: WrittenBy,
) -> str:
    """The number that what the readings of `d` wrote is kept by, with what they were given
    (document_calculation.read). `said_by`: the other documents that say each of the rules."""
    words: dict[str, _Words] = defaultdict(_Words)

    def stated(part: DocumentDefinition) -> _At:
        of = words[part.document_id].statements
        # What it was read to before is nothing it says.
        said = part.model_copy(update={"calculation": None})
        of.append(_Stated(definition=said, passage=part._passage))
        return part.document_id, len(of) - 1

    def ruled(rule: Rule, by: Sequence[str]) -> _At:
        of = words[at := by[0] if by else d.document_id].rules
        of.append(rule._asdict())
        return at, len(of) - 1

    def held(clause: str) -> _At:
        parts = [part for o in (d, *named) for part in o.parts]
        says = (p.document_id for p in parts if letters(clause) in letters(dc.own_words(p)))
        of = words[at := next(says, d.document_id)].clauses
        of.append(clause)
        return at, len(of) - 1

    def answering(what: str, question: str) -> tuple[Literal["word", "rule"], int, str]:
        for n, o in enumerate(named):
            if o.word == what:
                return "word", n, question
        return "rule", [r.says for r in rules].index(what), question

    readings = _Readings(
        of=[stated(part) for part in d.parts],
        named=[[stated(part) for part in o.parts] for o in named],
        rules=[ruled(rule, by) for rule, by in zip(rules, said_by, strict=True)],
        rules_held=[n for n, rule in enumerate(rules) if rule.says in kept.rules],
        clauses=[held(clause) for clause in kept.clauses],
        headings={c: headings[c] for part in d.parts for c in part.citations if c in headings},
        answers=[answering(*of) for of in answers.items()],
        wrote=[[(w.record, sorted(w.asked)) for w in each] for each in read._wrote],
        uses=_uses(read),
        by=by,
        own=words[d.document_id],
        others=sorted(words.keys() - {d.document_id}),
    )
    each = {at: words[at].model_dump_json() for at in readings.others}
    own = readings.model_dump_json()
    number = fingerprint([own, *sorted(each.items())])
    for at, said in each.items():
        files.put_json(_key(project, at, number), said)
    files.put_json(_key(project, d.document_id, number), own)
    return number


def still_holds(
    files: JsonFiles,
    snapshot: KnowledgeSnapshot,
    document: str,
    read: ReadCalculation,
    read_rows: ReadRows | None = None,
) -> bool:
    """Whether the checks of now hold what the readings of a calculation of `document` wrote, and
    what those make of it computes the same, by the same rules. `snapshot`: the knowledge it is
    read onto, with what the documents say of it."""
    project = snapshot.project_id
    kept = _Readings.model_validate_json(
        files.get_json(_key(project, document, read.readings)), context=STORED
    )
    words = {document: kept.own} | {
        at: _Words.model_validate_json(
            files.get_json(_key(project, at, read.readings)), context=STORED
        )
        for at in kept.others
    }

    def stated(at: Sequence[_At]) -> DocumentDefinition:
        parts = []
        for of, n in at:
            said = words[of].statements[n]
            said.definition._passage = said.passage
            parts.append(said.definition)
        return together(parts)

    def ruled(at: _At) -> Rule:
        of, n = at
        said = words[of].rules[n]
        return Rule(**{name: said[name] for name in Rule._fields if name in said})

    named, rules = [stated(at) for at in kept.named], [ruled(at) for at in kept.rules]
    now = dc.read_of_answers(
        snapshot,
        stated(kept.of),
        named,
        rules,
        [[Wrote(record, frozenset(asked)) for record, asked in each] for each in kept.wrote],
        kept.headings,
        read_rows,
        {named[n].word if by == "word" else rules[n].says: q for by, n, q in kept.answers},
        dc.KeptByCode(
            [*dict.fromkeys(rules[n].says for n in kept.rules_held)],
            [words[of].clauses[n] for of, n in kept.clauses],
        ),
    )
    if now is None or now.held is None or (_uses(now), now.pair) != (kept.uses, read.pair):
        return False
    if now.held == read.held:
        return True
    then, held = (HeldDefinition.model_validate(x.held) for x in (read, now))
    return dc.alike(with_field_columns(snapshot), then, held)
