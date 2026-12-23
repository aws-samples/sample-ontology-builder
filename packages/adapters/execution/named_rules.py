"""The rules of the documents a question names (core.documents.rule_sets), read for it from
their published analyses and pages: a question naming none reads no file."""

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait

from application.documents.document_store import (
    DocumentRepository,
    JsonFiles,
    load_analysis,
    load_segment,
)
from core.documents.model import Document
from core.documents.rule_sets import named_in, pages_of_rules, rule_set
from core.knowledge.document_definitions import DocumentDefinition, formulas
from core.knowledge.model import KnowledgeSnapshot
from core.query.execution_trace import in_context, span

log = logging.getLogger(__name__)

# How long a question waits for them: past it, it is asked without them, as one naming none.
DEADLINE = 3.0
# The most documents of a question whose rules are read, and the pages of one: one of more
# pages of rules is past what a question is given (rule_sets.MOST_CHARACTERS), in all but name.
DOCUMENTS = 3
PAGES = 12

NamedRules = Callable[[str, KnowledgeSnapshot, str], list[DocumentDefinition]]


def named_rules(
    documents: DocumentRepository,
    files: JsonFiles,
    claims: Callable[[str, list[Document]], list[Document]] | None = None,
    *,
    deadline: float = DEADLINE,
) -> NamedRules:
    """`documents`: those a question may read. `claims`: of them, those whose statements a
    person has not turned down. A read that fails or is late gives none of that document's:
    never a part of its rules. Their listing late raises TimeoutError."""

    def naming(
        project_id: str, snapshot: KnowledgeSnapshot, question: str
    ) -> list[tuple[str, Document]]:
        named = named_in(snapshot, documents.list(project_id), question)
        if named and claims:
            usable = {d.id for d in claims(project_id, [d for _, d in named])}
            named = [(name, d) for name, d in named if d.id in usable]
        return named[:DOCUMENTS]

    def one(
        name: str, document: Document, snapshot: KnowledgeSnapshot
    ) -> DocumentDefinition | None:
        assert document.analysis_version is not None
        at = (files, document.project_id, document.id)
        analysis = load_analysis(*at, document.analysis_version)
        pages = pages_of_rules(analysis)
        if not pages or len(pages) > PAGES:
            return None
        with ThreadPoolExecutor(max_workers=min(4, len(pages))) as pool:
            opened = pool.map(lambda i: load_segment(*at, i, analysis.content_version), pages)
            found = rule_set(name, document, analysis, dict(zip(pages, opened, strict=True)))
        # The catalog's columns its words name, as any definition of a document's words.
        return None if found is None else formulas(snapshot, found)

    def rules(
        project_id: str, snapshot: KnowledgeSnapshot, question: str
    ) -> list[DocumentDefinition]:
        until = time.monotonic() + deadline
        pool = ThreadPoolExecutor(max_workers=DOCUMENTS)
        try:
            listed = pool.submit(in_context(naming), project_id, snapshot, question)
            if not (named := listed.result(timeout=deadline)):
                return []
            with span("documents.named", documents=len(named)) as observed:
                asked = [pool.submit(in_context(one), *n, snapshot) for n in named]
                done, late = wait(asked, timeout=max(0.0, until - time.monotonic()))
                failed = [f for f in done if f.exception() is not None]
                for f in failed:
                    log.warning(
                        "named rules of %s unread: %s", project_id, type(f.exception()).__name__
                    )
                read = [f.result() for f in asked if f in done and f not in failed]
                found = [d for d in read if d is not None]
                observed["unread"] = len(late) + len(failed)
                observed["rules"] = sum(d.rules for d in found)
                # Given to nothing: no rule it states, or more than a question is given.
                observed["unstated"] = len(read) - len(found)
            return found
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    return rules
