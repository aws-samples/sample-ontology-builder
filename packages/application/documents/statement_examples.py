"""Whether what was read of a document's figures is what its own worked examples compute (core.
documents.example_checks), asked of the document's model before its analysis is published.

The analysis is published with the words that stand, so whatever is made of it says them: its
graph and search records, its words in the project's other languages, its definitions and what
their calculations are read with. What was read, and what each example came to, is kept in a file
beside it (DocumentExamples).

Nothing waits for it that would not come without: where a model does not answer, or not in the
time (READ_FOR_S), every statement stands as it was read. A publish begun again is told what the
one before it was.
"""

import json
import logging
import math
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any

from application.documents.document_store import JsonFiles, document_prefix
from application.documents.in_time import in_time
from application.projects.source_context_objects import missing
from core.documents.example_checks import (
    PROMPT_VERSION,
    READINGS,
    UNREAD,
    Asked,
    DocumentExamples,
    Example,
    ExampleCheck,
    Read,
    Stated,
    Unsure,
    Worked,
    agreed,
    as_checked,
    check_of,
    comes,
    examples_in,
    formulas_of,
    in_calls,
    in_doubt,
    paragraph_of,
    said_elsewhere,
    stated_in_numbers,
    written_again,
)
from core.documents.model import DocumentAnalysis, DocumentStatement, Segment
from core.documents.open_answers import Pool, Said
from core.knowledge.proposal_identity import fingerprint

log = logging.getLogger(__name__)

# The calls of one document made at once.
READ_AT_ONCE = 4
# How long one document's examples are asked about: what is not answered by then is let go. They
# are not begun in less than one round of calls takes.
READ_FOR_S = 240.0
BEGIN_S = 60.0


class Unread(RuntimeError):
    """What was asked was not answered in the time there was."""


def examples_key(project_id: str, document_id: str, version: int) -> str:
    return f"{document_prefix(project_id, document_id)}/analysis/v{version:04d}.examples.json"


def held_to_examples(
    files: JsonFiles,
    analysis: DocumentAnalysis,
    page: Callable[[int], Segment | None],
    name: str,
    client: Callable[[], Any],
    model: str,
    left_s: Callable[[], float] = lambda: math.inf,
) -> DocumentAnalysis:
    """`analysis`, not yet published, with the words that stand of each figure its document works
    out in numbers. `page`: a segment of the text it was made on. `name`: the document's.
    `client`: the model client, opened where there is something to ask. `left_s`: the seconds
    there still are for it. Raises what a call that failed did, with nothing kept."""
    stated = stated_in_numbers(analysis.statements, page)
    if not stated:
        return analysis
    key = examples_key(analysis.project_id, analysis.document_id, analysis.version)
    basis = basis_of(analysis.statements)
    checks = _told_before(files, key, basis)
    if checks is None:
        if left_s() < BEGIN_S:
            raise Unread(name)
        began = time.monotonic()
        checks = _asked(analysis, stated, page, name, client(), model, left_s)
        found = DocumentExamples(
            project_id=analysis.project_id,
            document_id=analysis.document_id,
            analysis_version=analysis.version,
            model=model,
            created_at=datetime.now(UTC),
            basis=basis,
            checks=checks,
        )
        files.put_json(key, found.model_dump_json())
        log.info(
            "document.examples %s",
            json.dumps(
                {
                    "document": analysis.document_id,
                    "asked": len(stated),
                    "worked": len(checks),
                    **dict(sorted(Counter(c.kept for c in checks).items())),
                    "seconds": round(time.monotonic() - began, 1),
                }
            ),
        )
    return analysis.model_copy(update={"statements": as_checked(analysis.statements, checks)})


def basis_of(statements: Sequence[DocumentStatement]) -> str:
    """What of the statements the examples are worked by, and the ids they are kept by."""
    return fingerprint([[s.id, s.kind, s.term, s.text, s.formula] for s in statements])


def _told_before(files: JsonFiles, key: str, basis: str) -> list[ExampleCheck] | None:
    """What a publish before this one was told of the same statements, asked as they are now."""
    try:
        kept = DocumentExamples.model_validate_json(files.get_json(key))
    except ValueError:
        return None
    except Exception as error:
        if missing(error):
            return None
        raise
    same = kept.basis == basis and kept.prompt_version == PROMPT_VERSION
    return kept.checks if same else None


def _asked(
    analysis: DocumentAnalysis,
    stated: Sequence[Stated],
    page: Callable[[int], Segment | None],
    name: str,
    client: Any,
    model: str,
    left_s: Callable[[], float],
) -> list[ExampleCheck]:
    until = time.monotonic() + READ_FOR_S
    pool = ThreadPoolExecutor(READ_AT_ONCE)

    def at_once[T](calls: Sequence[Callable[[], T]]) -> list[T]:
        made = [pool.submit(call) for call in calls]
        done = [*in_time(made, lambda: min(left_s(), until - time.monotonic()))]
        if any(call is None for call in done):
            raise Unread(name)
        return [call.result() for call in done if call is not None]

    try:
        return _Asking(client, model, name, analysis, page, at_once).checks(stated)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


@dataclass(frozen=True)
class _Asking:
    """The examples of one document, as its model is asked about them."""

    client: Any
    model: str
    name: str
    analysis: DocumentAnalysis
    page: Callable[[int], Segment | None]
    # Makes calls together: what each says, in their order.
    at_once: Callable[[Sequence[Callable[[], Any]]], list[Any]]

    def checks(self, stated: Sequence[Stated]) -> list[ExampleCheck]:
        """What is made of each statement whose passage works its word out."""
        readings: dict[str, list[Read]] = defaultdict(list)
        asked, ruled = [*stated], {one.statement.id for one in stated}
        for _ in range(READINGS):
            for id, r in self.read(asked, ruled).items():
                readings[id].append(r)
            doubts = {id: in_doubt(those) for id, those in readings.items()}
            ruled = {id for id, doubt in doubts.items() if doubt == "rule"}
            asked = [one for one in asked if doubts.get(one.statement.id)]
            if not asked:
                break
        read = [(one, agreed(those)) for one in stated if (those := readings.get(one.statement.id))]
        unsure = {one.statement.id: self.unsure(one, r) for one, r in read}
        once_more = self.once_more({id: x for id, x in unsure.items() if x is not None})
        return [check_of(one, r, *once_more.get(one.statement.id, ())) for one, r in read]

    def read(self, stated: Sequence[Stated], ruled: Collection[str]) -> dict[str, Read]:
        """The examples of `stated`, by the statement of each, worked by its words, and those of
        `ruled` by what the document says elsewhere too."""
        found = self.at_once(
            [
                partial(examples_in, self.client, self.name, some, self.model)
                for some in in_calls(stated)
            ]
        )
        worked: list[tuple[Stated, Example]] = [one for some in found for one in some]
        if not worked:
            return {}
        words = [
            Asked(one.statement.term.strip(), example, one.statement.text)
            for one, example in worked
        ]
        calls = [partial(formulas_of, self.client, words, [], self.model)]
        at = [n for n, (one, _) in enumerate(worked) if one.statement.id in ruled]
        if at and (beside := self.beside(worked)):
            by_rule = [words[n]._replace(says=None) for n in at]
            calls.append(partial(formulas_of, self.client, by_rule, beside, self.model))
        own, *rules = self.at_once(calls)
        rule = dict(zip(at, rules[0], strict=True)) if rules else {}
        return {
            one.statement.id: Read(example, own[n], rule.get(n, UNREAD))
            for n, (one, example) in enumerate(worked)
        }

    def beside(self, worked: Sequence[tuple[Stated, Example]]) -> list[DocumentStatement]:
        """What the document says elsewhere: all of it where one call holds it, else what is
        nearest to the words of those examples."""
        of = self.analysis.document_id
        said = said_elsewhere(self.analysis.statements, worked)
        words = [" ".join((one.statement.term, one.statement.text)) for one, _ in worked]
        shown = Pool([Said(of, self.name, s) for s in said], of).shown("\n".join(words))
        return [each.statement for each in shown.each()]

    def unsure(self, one: Stated, read: Read) -> Unsure | None:
        """The words that are to be written once more before anything is made of a statement: its
        own, or those of the document that part from them, with where they stand."""
        word, own, made = one.statement.term.strip(), one.statement.text, comes(read)
        if made == "own" and read.own.value is not None:
            return Unsure(word, read.example, own, [one.passage], read.own.value)
        if made != "rule" or read.rule.value is None:
            return None
        by = [s for s in self.analysis.statements if s.id in read.rule.by]
        pages = [(s, self.page(s.evidence.segment)) for s in by]
        said = dict.fromkeys(paragraph_of(s, page) for s, page in pages if page is not None)
        words = "\n".join(s.text for s in by)
        return Unsure(word, read.example, words, [*said], read.rule.value)

    def once_more(self, unsure: Mapping[str, Unsure]) -> dict[str, tuple[str, Worked]]:
        """The words written once more of each, and what its example comes to by them."""
        if not unsure:
            return {}
        [texts] = self.at_once(
            [partial(written_again, self.client, [*unsure.values()], self.model)]
        )
        says = {id: said for id, said in zip(unsure, texts, strict=True) if said}
        if not says:
            return {}
        asked = [Asked(unsure[id].word, unsure[id].example, said) for id, said in says.items()]
        [worked] = self.at_once([partial(formulas_of, self.client, asked, [], self.model)])
        return {id: (said, w) for (id, said), w in zip(says.items(), worked, strict=True)}
