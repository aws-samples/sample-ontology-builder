"""A document analysis's words prepared in the project's other languages as it is
published (core.documents.texts), and again for what is still missing (a retry, the
backfill command): the forms the analysis before held for the same words reused, only
what is missing asked of the translator (application.knowledge.display_texts)."""

import json
from collections.abc import Sequence

from application.documents.document_store import JsonFiles
from application.knowledge.display_texts import Prepared, TextPreparer
from core.documents import texts
from core.documents.model import DocumentAnalysis


def prepared(
    preparer: TextPreparer | None,
    analysis: DocumentAnalysis,
    languages: Sequence[str],
    previous: DocumentAnalysis | None = None,
) -> tuple[DocumentAnalysis, Prepared]:
    """`analysis` with its words in each of `languages` (the base first) it can have:
    reused from `previous` where the words are the same, the rest asked; its readiness
    said. Without a preparer (or with the base language alone) nothing is asked: a
    language missing words is `preparing`."""
    analysis = texts.reused(analysis, previous)
    todo = texts.missing(analysis, languages)
    said = preparer(todo, languages[0]) if preparer is not None and todo else Prepared()
    written, _ = texts.with_generated(analysis, said.forms, languages)
    return written, said


def same_meaning(before: DocumentAnalysis, after: DocumentAnalysis) -> bool:
    """Whether two analyses say the same but for their words in other languages: what a
    preparation of those words may change, and nothing else."""
    return _without_texts(before) == _without_texts(after)


def _without_texts(analysis: DocumentAnalysis) -> dict[str, object]:
    return analysis.model_dump(
        mode="json",
        exclude={
            "summary_i18n": True,
            "texts": True,
            "page_words": True,
            "document_texts": True,
            "statements": {"__all__": {"i18n"}},
            "class_proposals": {"__all__": {"i18n"}},
            "relation_proposals": {"__all__": {"i18n"}},
        },
    )


# What carries an analysis's words on once they are kept on it: its graph written again
# (kn:shownText) and its definitions' cards, notes and kept texts (document_definitions.
# with_texts). Each is done for the words it was done for, said in a receipt beside the
# analysis: a step that failed, or was done for fewer words, is due again (the backfill).
STEPS = ("graph", "definitions")


def texts_digest(analysis: DocumentAnalysis) -> str:
    """The digest of the analysis's words in other languages alone: "" with none."""
    from core.knowledge.proposal_identity import fingerprint

    forms = analysis.model_dump(
        mode="json",
        include={
            "summary_i18n": True,
            "statements": {"__all__": {"id", "i18n"}},
            "class_proposals": {"__all__": {"name", "i18n"}},
            "relation_proposals": {"__all__": {"name", "i18n"}},
        },
    )
    held = [
        *(s.i18n for s in analysis.statements),
        *(c.i18n for c in analysis.class_proposals),
        *(r.i18n for r in analysis.relation_proposals),
    ]
    if not analysis.summary_i18n and not any(held):
        return ""
    return fingerprint(forms)


def receipt_key(analysis: DocumentAnalysis) -> str:
    from application.documents.document_store import analysis_key

    key = analysis_key(analysis.project_id, analysis.document_id, analysis.version)
    return key.removesuffix(".json") + ".texts.json"


def propagated(files: JsonFiles, analysis: DocumentAnalysis) -> dict[str, str]:
    """Each step and the words' digest it was last done for ({}: none said)."""
    try:
        found = json.loads(files.get_json(receipt_key(analysis)))
    except Exception:  # none yet (or unreadable): each step is due
        return {}
    return {k: v for k, v in found.items() if isinstance(v, str)}


def due(files: JsonFiles, analysis: DocumentAnalysis, step: str) -> bool:
    """Whether `step` is still to be done for the words the analysis holds now."""
    now = texts_digest(analysis)
    return bool(now) and propagated(files, analysis).get(step) != now


def mark(files: JsonFiles, analysis: DocumentAnalysis, step: str) -> None:
    """`step` done for the words the analysis holds now."""
    held = propagated(files, analysis)
    held[step] = texts_digest(analysis)
    files.put_json(receipt_key(analysis), json.dumps(held, sort_keys=True))
