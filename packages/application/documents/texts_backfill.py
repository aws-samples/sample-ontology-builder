"""The words of what was made before its words were prepared where they are made, written
once, apart from any screen (knoria_ops texts-backfill): each analyzed document's analysis
of a project with more than one knowledge language, its graph written again
(DocumentPipeline.prepare_texts); its definitions already registered (their cards,
pending notes and candidates: document_definitions.with_texts); and the open decisions an
analysis registered (candidate_texts.CandidateTexts). Counted first, without --apply:
nothing is asked of the model and nothing written until it is given."""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from application.documents.document_store import DocumentRepository, JsonFiles, load_analysis
from application.knowledge import candidate_texts
from application.knowledge.expansion_store import ExpansionRepository
from core.documents import texts


@dataclass
class Scope:
    """What a backfill touches (or would): per project, its languages and counts."""

    projects: dict[str, dict[str, Any]] = field(default_factory=dict)

    def totals(self) -> dict[str, int]:
        found: dict[str, int] = {}
        for counts in self.projects.values():
            for name, n in counts.items():
                if isinstance(n, int):
                    found[name] = found.get(name, 0) + n
        return found


def _decisions(records: ExpansionRepository, project: str) -> list[tuple[str, dict[str, Any]]]:
    """The open cases' candidates of a metric or a concept (an analysis's decisions) and
    the payload key each one's words are read from."""
    found = []
    after = ""
    while True:
        rows, following = records.page(project, "CANDIDATE#", 100, after)
        for row in rows:
            if row.data.get("kind") in {"metric.add", "concept.add"} and (
                row.data.get("status") == "open"
            ):
                found.append((row.data["id"], row.data))
        if following is None:
            return found
        after = following


def backfill(
    projects: Iterable[str],
    languages: Callable[[str], Sequence[str]],
    documents: DocumentRepository,
    files: JsonFiles,
    records: ExpansionRepository | None,
    *,
    apply: bool,
    prepare_document: Callable[[str, str], dict[str, Any]] | None = None,
    carry_definitions: Callable[[Any, Any], int] | None = None,
    decisions: candidate_texts.CandidateTexts | None = None,
    payload: Callable[[str], dict[str, Any]] | None = None,
    say: Callable[[str], None] = print,
) -> Scope:
    """Counts, per project of more than one language: its analyzed documents, those whose
    analysis misses words in some language and how many (item, language) are missing,
    those whose words are kept but not yet carried on (its graph, its definitions:
    analysis_texts.due), and the open decisions whose kept words miss a language of the
    project. With `apply`, each step still due is done, whatever a run before left: a
    document's missing words and its graph by `prepare_document` (project, document id),
    its definitions by `carry_definitions` (document, analysis), the decisions by
    `decisions` (their changes read by `payload`, a payload key -> the change). A step
    that fails stays due: running it again does what is left."""
    from application.documents.analysis_texts import due, mark

    scope = Scope()
    for project in projects:
        langs = tuple(languages(project))
        if len(langs) < 2:
            continue
        counts: dict[str, Any] = {
            "languages": ",".join(langs),
            "documents": 0,
            "documents_missing": 0,
            "forms_missing": 0,
            "carry_missing": 0,
            "decisions": 0,
            "decisions_missing": 0,
            "written": 0,
            "failed": 0,
        }
        for document in documents.list(project):
            if document.status != "analyzed" or document.analysis_version is None:
                continue
            counts["documents"] += 1
            try:
                analysis = load_analysis(files, project, document.id, document.analysis_version)
            except Exception as error:
                counts["failed"] += 1
                say(f"{project} {document.id}: unread ({type(error).__name__})")
                continue
            gaps = texts.missing(analysis, langs)
            carry = due(files, analysis, "graph") or (
                carry_definitions is not None and due(files, analysis, "definitions")
            )
            counts["documents_missing"] += bool(gaps)
            counts["forms_missing"] += len(gaps)
            counts["carry_missing"] += bool(carry) and not gaps
            if not apply or not (gaps or carry):
                continue
            try:
                done: dict[str, Any] = {}
                if prepare_document is not None and (gaps or due(files, analysis, "graph")):
                    done = prepare_document(project, document.id)
                    counts["written"] += int(done.get("written", 0)) + bool(done.get("graph"))
                current = documents.get(project, document.id)
                if (
                    carry_definitions is not None
                    and "skipped" not in done
                    and current is not None
                    and current.analysis_version == document.analysis_version
                ):
                    now = load_analysis(files, project, current.id, document.analysis_version)
                    if due(files, now, "definitions"):
                        counts["written"] += carry_definitions(current, now)
                        mark(files, now, "definitions")
                say(f"{project} {document.id}: {done}")
            except Exception as error:
                counts["failed"] += 1
                say(f"{project} {document.id}: failed ({type(error).__name__}: {error})")
        if records is not None:
            found = _decisions(records, project)
            held = candidate_texts.read(records, project, [id_ for id_, _ in found])
            counts["decisions"] = len(found)
            missing = []
            for id_, data in found:
                if payload is None:
                    short = id_ not in held
                else:
                    value = payload(data["payload_key"])
                    view = candidate_texts.view(
                        held.get(id_), candidate_texts.words_of(value), langs
                    )
                    short = "preparing" in view["languages"].values()
                if short:
                    missing.append((id_, data))
            counts["decisions_missing"] = len(missing)
            if apply and decisions is not None and payload is not None and missing:
                try:
                    counts["written"] += decisions.prepare(
                        records,
                        project,
                        [(id_, payload(data["payload_key"])) for id_, data in missing],
                    )
                except Exception as error:
                    counts["failed"] += 1
                    say(f"{project} decisions: failed ({type(error).__name__})")
        scope.projects[project] = counts
        say(f"{project}: {counts}")
    return scope
