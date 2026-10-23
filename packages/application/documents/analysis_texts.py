"""A document analysis's words prepared in the project's other languages as it is
published (core.documents.texts), and again for what is still missing (a retry, the
backfill command): the forms the analysis before held for the same words reused, only
what is missing asked of the translator (application.knowledge.display_texts)."""

from collections.abc import Sequence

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
            "statements": {"__all__": {"i18n"}},
            "class_proposals": {"__all__": {"i18n"}},
            "relation_proposals": {"__all__": {"i18n"}},
        },
    )
