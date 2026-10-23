"""Words prepared in the project's other languages where they are made, not where they are
shown: a document's analysis when it is published (core.documents.texts) and a proposal
when it is registered (application.knowledge.candidate_texts). The same translator as the
knowledge's (application.knowledge.translation: core.knowledge.translate on the project's
Bedrock model), the same forms (TextForm, a digest of the base words each was written
for), in the same batches: only an item's words go to the model, with its kind and its
identifier, never its evidence, SQL, results or state.

A batch the model does not answer whole leaves those forms missing, the others kept: what
is missing is asked again by the next preparation of the same words (a re-analysis, a
retry, the backfill command), never by a screen.
"""

import json
import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from application.knowledge.translation import BATCH, ENGINE, TranslateFn
from application.questions import cost_metrics
from core.knowledge.forms import Generated, Item

log = logging.getLogger(__name__)

# Batches asked at once: a document's few hundred statements are a few batches.
WORKERS = 4


@dataclass
class Prepared:
    """What one preparation's calls gave: the forms, how many were asked and not given,
    and why (each batch's error, once)."""

    forms: list[Generated] = field(default_factory=list)
    failed: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class TextPreparer:
    translate: TranslateFn
    model_id: str
    batch: int = BATCH
    workers: int = WORKERS

    def __call__(self, todo: Sequence[tuple[Item, str]], base: str) -> Prepared:
        """The forms of each (item, language) of `todo`, asked in batches of `batch` items
        (each in every language it needs); a failed call or batch is said, not raised."""
        by_item: dict[tuple[str, str], tuple[Item, list[str]]] = {}
        for item, lang in todo:
            by_item.setdefault((item.kind, item.id), (item, []))[1].append(lang)
        work = list(by_item.values())
        parts = [work[at : at + self.batch] for at in range(0, len(work), self.batch)]
        result = Prepared()
        if not parts:
            return result
        spent: dict[str, int] = {}

        def ask(part: list[tuple[Item, list[str]]]) -> tuple[list[tuple[Item, list[str]]], Any]:
            try:
                return part, self.translate(part, base)
            except Exception as error:  # an adapter's failure: this batch only
                log.exception("display_texts: the batch failed")
                return part, error

        with ThreadPoolExecutor(max_workers=min(self.workers, len(parts))) as pool:
            answers = list(pool.map(ask, parts))
        for part, said in answers:
            asked = sum(len(languages) for _, languages in part)
            if isinstance(said, Exception):
                result.failed += asked
                result.errors.append(f"model call failed: {type(said).__name__}")
                continue
            for kind, n in said.tokens.items():
                spent[kind] = spent.get(kind, 0) + n
            result.forms += said.forms
            if said.error:
                result.failed += asked - len(said.forms)
                result.errors.append(said.error)
                log.warning(
                    "display_texts.batch_failed %s",
                    json.dumps({"items": len(part), "error": said.error[:300]}),
                )
        if spent:
            cost_metrics.spent(spent, self.model_id, ENGINE)
        result.errors = list(dict.fromkeys(result.errors))
        return result
