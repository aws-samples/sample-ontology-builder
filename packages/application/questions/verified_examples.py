"""A confirmed answer kept as a case, and the cases a new question is written with.

Kept (`kept_case`): one confirmed answer is one case, its id made of its question's id
and the answer's own digest (`answer_rev`), so a confirmation again, or two at once, is
the same case (VerifiedRepository.create). Its spec is kept only where the QuerySpec
computed the final answer (engine queryspec, the reading that gave it recorded with it:
Answer.written), whole (no figure left out, nothing asked unshown): a spec that failed
before a later path answered is no computation of what was confirmed. With it, the SQL
that spec compiles to on the knowledge it was confirmed on, within the scope it was
answered in (`compiled_sql`), the tables it read, the conversation's definitions it had
in hand, the scope.

Its words in each of the project's languages are prepared in the worker after it is kept
(`prepared`): its question as asked, translated by the knowledge's translator for the
others (its quoted values never sent: each held by a mark and put back), and what it
computes, written by code from its spec in each language's labels. Each language's words
are one record of the knowledge index (KNOWLEDGE, kind EXAMPLE), every record of a case
by the case's id: its translations are one case, never more.

Picked (`VerifiedExamples.picked`): the index finds records for the question by words and
meaning, merged by case; each case is read again from the store and shown only when it is
the case its record was made of (the record one of its keys now), usable, holds on the
knowledge as it is now (`holds`: its question and SQL read with the documents' definitions
they were read with, each alike, core.query.definitions_read, once a version and a reading
of the definitions; its spec compiling there, within the scope it was answered in, to the
SQL it compiled to then, once a knowledge version), may be read by the asker
(answer_scope.case_readable) and needs no definition of another conversation that this
one does not hold alike. A document's definitions are rewritten in place, the knowledge's
version unchanged: one of them changed, gone or new since, and the case is not shown (one
kept before they were recorded neither, nor any while they cannot be read). A failed
search, none found, none left: no case, the question written as before. A reading past
the linking target is written with those of them whose every table its prompt sends in
full (`on_linked`). The writer is shown a case's spec as its writer wrote it
(core.query.worked_examples); a later path that writes SQL, its question and SQL. The
question's trace holds, by their ids, the cases found, why each one not shown was left
out (by the documents' definitions: which, by their keys), and those each reading was
written with (a case's id is of its answer: one revision, one id).
"""

import hashlib
import json
import logging
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from threading import Lock
from typing import Any

from application.knowledge.knowledge_search import EXAMPLE, Embedding, Record
from application.questions.answer_scope import Relations, case_readable, relations
from application.questions.question_store import Question
from application.questions.verified_store import (
    FORMAT,
    CaseTexts,
    VerifiedQuery,
    VerifiedRepository,
    stored_json,
)
from application.search.search_index import (
    KNOWLEDGE,
    All,
    Eq,
    Filter,
    In,
    Not,
    SearchIndex,
    SearchQuery,
)
from core.knowledge.document_definitions import DocumentDefinition, held_in_view
from core.knowledge.forms import Item
from core.knowledge.impact import compiled
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.translate import Batch
from core.query.definitions_read import changes, held_digest, read_with
from core.query.evaluate import read_only_tables
from core.query.execution_trace import annotate
from core.query.firewall import EVERYTHING, DataScope, visible
from core.query.spec import Condition, QuerySpec
from core.query.worked_examples import WorkedExample, example
from core.search.fusion import fuse

log = logging.getLogger(__name__)

# Cases shown at most, and the length of all of them as sent: a case past what is left
# is left out whole, never cut (its spec, a formula or a condition read in half).
MOST = 3
SHOWN_CHARS = 6000
# Records read by each retrieval, before they are merged by case.
HITS = 20
# A record found by meaning alone is a case's only this near (cosine): the nearest is
# always some record. As knowledge_search.LOOKUP_NEAR, measured on Nova.
NEAR = 0.55
# A search past this is no help: the question is written without cases.
SEARCH_S = 3.0
# Past this a case is kept as an SQL example alone (a DynamoDB item holds 400 KB).
STORED_MOST = 350_000
# What a confirmed answer says when its request is not met whole: a figure left out, an
# output asked and unshown, a part the data does not link. Its spec is no case.
UNMET = frozenset({"answer.figure_left_out", "answer.asked_unshown", "across.figures_unmet"})
# A quoted value of a question (its quotes kept): held by a mark while it is translated.
_QUOTED = re.compile(r"'[^'\n]{1,200}'|\"[^\"\n]{1,200}\"|“[^”\n]{1,200}”|「[^」\n]{1,200}」")
_MARK = "⟦{}⟧"

_SEARCHES = ThreadPoolExecutor(max_workers=4, thread_name_prefix="verified-examples")


def answer_rev(question: Question) -> str:
    """The confirmed answer's digest: what it computed (its path, SQL and spec) and when."""
    found = question.answer
    said = [
        found.engine if found else "",
        found.sql if found else "",
        found.spec.model_dump(mode="json") if found and found.spec else None,
        question.finished_at.isoformat() if question.finished_at else "",
    ]
    return hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest()[:16]


def case_id(question_id: str, rev: str) -> str:
    return "verified-" + hashlib.sha256(f"{question_id}|{rev}".encode()).hexdigest()[:20]


def spec_kept(question: Question) -> bool:
    """Whether the confirmed answer's spec computed it, whole: the QuerySpec's final
    answer, the reading that gave it recorded with it, nothing it asked left unmet."""
    found = question.answer
    return (
        found is not None
        and found.status == "answered"
        and found.engine == "queryspec"
        and found.spec is not None
        and found.written is not None
        and not any(n.code in UNMET for n in found.notes)
    )


def _read_tables(sql: str, names: Relations) -> list[str]:
    try:
        tables = read_only_tables(sql)
    except Exception:  # an SQL the firewall let run reads
        return []
    return sorted({t for relation in tables if (t := names(relation)) is not None})


def reads_within(sql: str, names: Relations, held: Collection[str]) -> bool:
    """Whether each table the SQL reads is one of `held`, by the name the SQL reads it by
    (answer_scope.relations: the same across the knowledge's own ids, a table named by two
    none)."""
    try:
        tables = read_only_tables(sql)
    except Exception:
        return False
    return all(names(relation) in held for relation in tables)


def reads_known(sql: str, now: KnowledgeSnapshot) -> bool:
    """Whether each table the SQL reads is one `now` holds."""
    return reads_within(sql, relations(now), {t.id for t in now.tables})


def kept_case(
    question: Question,
    confirmed_by: str,
    confirmed_at: datetime,
    then: KnowledgeSnapshot | None,
    names: Relations,
) -> VerifiedQuery:
    """The case of a confirmed answer (module doc). `then`: the knowledge it was answered
    on, whole; None (gone): an SQL example alone."""
    found = question.answer
    assert found is not None and found.sql
    rev = answer_rev(question)
    day = question.reference_day or confirmed_at.date()
    case = VerifiedQuery(
        id=case_id(question.id, rev),
        project_id=question.project_id,
        question=question.question,
        sql=found.sql,
        tables=sorted(read_only_tables(found.sql)),
        engine=found.engine,
        question_id=question.id,
        confirmed_by=confirmed_by,
        confirmed_at=confirmed_at,
        knowledge_version=found.knowledge_version,
        format=FORMAT,
        answer_rev=rev,
        conversation_id=question.conversation_id,
        reference_day=day,
        checked_version=found.knowledge_version,
        read_tables=_read_tables(found.sql, names),
        conversation_definitions=dict(found.conversation_definitions),
        document_definitions=(
            None if found.document_definitions is None else dict(found.document_definitions)
        ),
        answered_within=question.answered_within,
    )
    if then is None or not spec_kept(question):
        return case
    assert found.spec is not None
    sql, _, error = compiled(_within(then, case), found.spec, question.question, day)
    if error or not sql:
        log.info("verified_examples.uncompiled case=%s error=%s", case.id, error[:200])
        return case
    with_spec = case.model_copy(
        update={"spec": found.spec, "written": found.written, "compiled_sql": sql}
    )
    return with_spec if len(stored_json(with_spec)) <= STORED_MOST else case


def _of_everything(case: VerifiedQuery) -> bool:
    """Whether the case was answered for a reader of all of the data (one kept before its
    scope was is shown to such a reader alone: answer_scope.case_readable)."""
    return case.answered_within is None or case.answered_within.as_scope() == EVERYTHING


def _within(snapshot: KnowledgeSnapshot, case: VerifiedQuery) -> KnowledgeSnapshot:
    """The knowledge as the case's asker saw it: within the scope it was answered in."""
    if _of_everything(case):
        return snapshot
    assert case.answered_within is not None
    return visible(snapshot, case.answered_within.as_scope())


# ---- its words, in each language


def _label(item: Any, language: str, fallback: str) -> str:
    form = getattr(item, "i18n", {}).get(language)
    return (form.label if form is not None and form.label else "") or fallback


def _column_label(snapshot: KnowledgeSnapshot, table: str, column: str, language: str) -> str:
    try:
        held = snapshot.table(table)
    except StopIteration:
        return column
    found = next((c for c in held.columns if c.name == column), None)
    if found is None:
        return column
    return _label(found, language, found.label or column)


def computes(snapshot: KnowledgeSnapshot, spec: QuerySpec, language: str) -> str:
    """What a case computes, in `language`'s labels as the knowledge holds them (the
    project's own where it has none): its figures, what they are broken down by, its
    conditions with their values as written, its days, how many of the top. Code's
    words: no model writes them."""
    metrics = {m.id: m for m in snapshot.metrics}
    figures = []
    for m in spec.measures:
        metric = metrics.get(m.metric or "")
        figures.append(_label(metric, language, metric.label) if metric else m.label)
    parts = [" / ".join(f for f in figures if f)]
    by = [_column_label(snapshot, d.table, d.column, language) for d in spec.dimensions]
    if by:
        parts.append("by " + ", ".join(b for b in by if b))
    for c in spec.filters:
        if isinstance(c, Condition) and c.defined is None:
            value = c.value if isinstance(c.value, str) else ", ".join(c.value)
            parts.append(f"{_column_label(snapshot, c.table, c.column, language)} {c.op} {value}")
    if spec.period is not None:
        parts.append(f"{spec.period.start}~{spec.period.end}")
    if spec.period_relative is not None:
        parts.append(spec.period_relative.relative)
    if spec.top is not None:
        parts.append(f"top {spec.top.n}")
    return "; ".join(p for p in parts if p)


def _basis(*words: str) -> str:
    return hashlib.sha256("\n".join(words).encode()).hexdigest()[:16]


def masked(text: str) -> tuple[str, list[str]]:
    """`text` with each quoted value held by a mark, and the values in the marks' order."""
    held: list[str] = []

    def mark(found: re.Match[str]) -> str:
        held.append(found.group(0))
        return _MARK.format(len(held))

    return _QUOTED.sub(mark, text), held


def unmasked(text: str, held: Sequence[str]) -> str | None:
    """The marks put back; None when the translation lost or added one."""
    marks = re.findall(r"⟦(\d+)⟧", text)
    if sorted(int(m) for m in marks) != list(range(1, len(held) + 1)):
        return None
    for n, value in enumerate(held, start=1):
        text = text.replace(_MARK.format(n), value)
    return text


# The knowledge's translator (adapters.models.translation.translate_with_bedrock: a
# Claude model): a batch of items and the languages each needs, from the base language.
Translate = Callable[[Sequence[tuple[Item, Sequence[str]]], str], Batch]


def prepared(
    case: VerifiedQuery,
    snapshot: KnowledgeSnapshot,
    languages: Sequence[str],
    translated: Translate | None,
    asked_in: str,
) -> VerifiedQuery:
    """The case with its words in each of `languages` (module doc): those prepared for
    its words as they are kept, the missing ones prepared now. A language its question
    could not be translated in stays missing (preparing, never its question in another
    language). `asked_in`: the language its question was asked in."""
    spec = case.written or case.spec
    words = {lang: computes(snapshot, spec, lang) if spec else "" for lang in languages}
    texts = {
        lang: held
        for lang, held in case.texts.items()
        if lang in languages and held.basis == _basis(case.question, words[lang])
    }
    if asked_in in languages and asked_in not in texts:
        texts[asked_in] = CaseTexts(
            question=case.question,
            computes=words[asked_in],
            basis=_basis(case.question, words[asked_in]),
        )
    missing = [lang for lang in languages if lang not in texts]
    if missing and translated is not None:
        sent, held = masked(case.question)
        item = Item("document_text", "question", "", sent, (), {}, "a question asked of the data")
        batch = translated([(item, missing)], asked_in)
        for form in batch.forms:
            back = unmasked(form.description, held) if form.lang in missing else None
            if back:
                texts[form.lang] = CaseTexts(
                    question=back,
                    computes=words[form.lang],
                    basis=_basis(case.question, words[form.lang]),
                )
    return case.model_copy(update={"texts": texts})


def prepare_case(
    cases: VerifiedRepository,
    index: ExampleIndex,
    project_id: str,
    verified_id: str,
    snapshot: KnowledgeSnapshot,
    languages: Sequence[str],
    translated: Translate | None,
) -> dict[str, Any]:
    """A kept case's words prepared and its records put (the worker's job after it is
    kept, and the backfill's), the records of its words before dropped. Its records'
    keys are kept with it before they are put, so no record is one its case does not
    list (what takes a case away drops what it lists). A case taken away or written
    while it ran (suspended, prepared by another job) is not written back, and what it
    put that the case does not list then is dropped: a late job never brings back what
    was taken away. A case not usable is not prepared."""
    from core.knowledge.forms import question_language

    case = cases.get(project_id, verified_id)
    if case is None or case.status != "usable":
        return {"skipped": case.status if case else "gone"}
    asked_in = question_language(case.question, snapshot.base_language)
    ready = prepared(case, snapshot, languages, translated, asked_in)
    keys = index.keys(ready)
    listed = cases.replace(ready.model_copy(update={"indexed": sorted({*case.indexed, *keys})}))
    if listed is None:
        return {"skipped": "changed"}
    index.put(ready)
    if cases.replace(listed.model_copy(update={"indexed": keys})) is None:
        now = cases.get(project_id, verified_id)
        index.drop(set(keys) - set(now.indexed if now else ()))
        return {"skipped": "changed"}
    stale = set(case.indexed) - set(keys)
    index.drop(stale)
    return {
        "put": len(keys),
        "dropped": len(stale),
        "languages": sorted(ready.texts),
        "preparing": sorted(set(languages) - set(ready.texts)),
    }


def suspend_unread(
    cases: VerifiedRepository, index: ExampleIndex | None, now: KnowledgeSnapshot
) -> list[str]:
    """Each case of `now`'s project that read a table `now` no longer holds (its source
    deleted, the table taken out): suspended, its records dropped. Never shown again
    until a person confirms an answer again; its words are kept."""
    suspended = []
    for listed in cases.list(now.project_id):
        case: VerifiedQuery | None = listed
        # Written meanwhile (its words prepared): read again.
        for _ in range(3):
            if case is None or case.status == "suspended" or reads_known(case.sql, now):
                break
            gone = case.model_copy(
                update={"status": "suspended", "status_reason": "source_removed", "indexed": []}
            )
            if cases.replace(gone) is not None:
                if index is not None:
                    index.drop(case.indexed)
                suspended.append(case.id)
                break
            case = cases.get(now.project_id, case.id)
    return suspended


def forget_cases(cases: VerifiedRepository, index: ExampleIndex, project_id: str) -> int:
    """Every record of the project's cases dropped (its erasure, before its cases go)."""
    keys = [key for case in cases.list(project_id) for key in case.indexed]
    index.drop(keys)
    return len(keys)


# ---- the index


@dataclass
class ExampleIndex:
    """The cases' records in the knowledge index (KNOWLEDGE, kind EXAMPLE): one a language,
    keyed as knowledge records are (Record.key), never in the knowledge's ledger, so the
    knowledge's indexing neither writes nor deletes them; each case lists its own."""

    index_records: SearchIndex
    embed: Embedding

    @staticmethod
    def records(case: VerifiedQuery) -> list[Record]:
        return [
            Record(
                kind=EXAMPLE,
                item_id=case.id,
                names=(texts.question,),
                text=texts.computes,
                required_tables=tuple(case.read_tables),
                required_columns=(),
            )
            for _, texts in sorted(case.texts.items())
        ]

    def keys(self, case: VerifiedQuery) -> list[str]:
        """The keys of its records: of its words, the same words the same keys."""
        return [r.key(case.project_id) for r in self.records(case)]

    def put(self, case: VerifiedQuery) -> list[str]:
        """Its records put (embedded), and their keys."""
        from application.search.search_index import SearchRecord

        made = self.records(case)
        if made:
            self.index_records.put(
                KNOWLEDGE,
                [
                    SearchRecord(
                        r.key(case.project_id),
                        r.fields(case.project_id),
                        self.embed(r.embedded(), "GENERIC_INDEX"),
                    )
                    for r in made
                ],
            )
        return [r.key(case.project_id) for r in made]

    def drop(self, keys: Iterable[str]) -> None:
        gone = sorted(set(keys))
        if gone:
            self.index_records.delete(KNOWLEDGE, gone)

    def found(
        self, project_id: str, question: str, hidden_tables: Iterable[str] = ()
    ) -> list[tuple[str, tuple[str, ...]]]:
        """The cases the question's words and meaning find, best first, each by its id
        and the keys of its records found, best first; none when the search fails."""
        parts: list[Filter] = [Eq("project_id", project_id), In("kind", (EXAMPLE,))]
        hidden = tuple(sorted(set(hidden_tables)))
        if hidden and len(hidden) < self.index_records.filter_values - 2:
            parts.append(Not(In("required_tables", hidden)))
        try:
            vector: list[float] | None = self.embed(question, "TEXT_RETRIEVAL")
        except Exception as error:  # words alone, then
            log.warning("verified_examples.embed_failed error=%s", type(error).__name__)
            vector = None
        try:
            hits = self.index_records.search(
                KNOWLEDGE,
                SearchQuery(
                    filter=All(tuple(parts)),
                    text=question,
                    text_fields=("labels", "text"),
                    vector=vector,
                    size=HITS,
                ),
            )
        except Exception as error:  # a help: the question is written without cases
            log.warning("verified_examples.search_failed error=%s", type(error).__name__)
            return []
        near = [h for h in hits.meaning if h.score >= NEAR]
        items = {h.key: h.fields for h in (*hits.words, *near)}
        fused = fuse({"words": [h.key for h in hits.words], "meaning": [h.key for h in near]})
        keys: dict[str, list[str]] = {}
        for hit in fused:
            fields = items[hit.key]
            case = str(fields.get("item_id", ""))
            if fields.get("kind") == EXAMPLE and case:
                keys.setdefault(case, []).append(hit.key)
        return [(case, tuple(found)) for case, found in keys.items()]


# ---- picked for a question


@dataclass(frozen=True)
class Asker:
    """Who a case is picked for: their scope, how the project's knowledge names what SQL
    reads, and the definitions their conversation holds (each word's digest)."""

    scope: DataScope
    names: Relations
    conversation: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Current:
    """The project as a case is checked on: its whole knowledge as it is now, and its
    documents' definitions as the registry holds them, read on it (document_definitions.
    read_unread), as QuestionRunner.snapshot reads a question with them. `definitions`
    None: the registry could not be read, and no case holds."""

    knowledge: KnowledgeSnapshot
    definitions: Sequence[DocumentDefinition] | None

    @cached_property
    def definitions_digest(self) -> str:
        return held_digest(self.definitions or ())


# Whether a case's question and SQL are read with the documents' definitions they were
# (definitions_changed: by its project, id, answer, the knowledge's version and every
# definition held), and whether its spec compiles alike on a knowledge version (holds: by
# the version): the same for every question of the process, read once.
_READ: dict[tuple[str, str, str, int, str], tuple[str, tuple[str, ...]]] = {}
_HELD: dict[tuple[str, str, str, int], str] = {}
_HELD_MOST = 20_000
_HELD_LOCK = Lock()


def definitions_changed(case: VerifiedQuery, now: Current) -> tuple[str, tuple[str, ...]]:
    """Why the case's question and SQL are not read with the documents' definitions they
    were read with ("": they are), and the keys of those that differ: each definition read
    now as it would be for a person of the scope it was answered in (held_in_view, on the
    knowledge within it), compared with those it kept (definitions_read.changes). Kept
    before they were recorded: definitions_unrecorded; the registry unread:
    definitions_unread. One back to what it said then reads alike again."""
    if now.definitions is None:
        return "definitions_unread", ()
    if case.document_definitions is None:
        return "definitions_unrecorded", ()
    key = (case.project_id, case.id, case.answer_rev, now.knowledge.version)
    keyed = (*key, now.definitions_digest)
    with _HELD_LOCK:
        if keyed in _READ:
            return _READ[keyed]
    view, held = held_in_view(
        _within(now.knowledge, case), now.definitions, whole=_of_everything(case)
    )
    why, keys = changes(case.document_definitions, read_with(view, held, case.question, case.sql))
    found = (why, tuple(keys))
    with _HELD_LOCK:
        if len(_READ) >= _HELD_MOST:
            _READ.clear()
        _READ[keyed] = found
    return found


def holds(case: VerifiedQuery, now: Current) -> str:
    """Why the case does not hold on `now` ("": it does): its question and SQL read with
    another reading of the documents' definitions than they were (definitions_changed);
    else, a case with a spec: that spec compiled within the scope it was answered in
    (never an asker's) to the SQL it compiled to when it was confirmed, at its day;
    another SQL is needs_review, none suspended. An SQL example alone: each table it reads
    still held. Its compilation once a version, its definitions once a reading of them."""
    why, _ = definitions_changed(case, now)
    if why:
        return why
    knowledge = now.knowledge
    key = (case.project_id, case.id, case.answer_rev, knowledge.version)
    with _HELD_LOCK:
        if key in _HELD:
            return _HELD[key]
    if case.spec is None:
        why = "" if reads_known(case.sql, knowledge) else "suspended"
    elif case.checked_version == knowledge.version:
        why = ""
    else:
        day = case.reference_day or case.confirmed_at.date()
        sql, _, error = compiled(_within(knowledge, case), case.spec, case.question, day)
        same = bool(sql) and not error and sql == case.compiled_sql
        why = "" if same else "suspended" if error or not sql else "needs_review"
    with _HELD_LOCK:
        if len(_HELD) >= _HELD_MOST:
            _HELD.clear()
        _HELD[key] = why
    return why


@dataclass
class VerifiedExamples:
    cases: VerifiedRepository
    index: ExampleIndex | None

    def excluded(self, case: VerifiedQuery, keys: Iterable[str], asker: Asker, now: Current) -> str:
        """Why the case is not shown for this question ("": it is). `keys`: its records
        found; none of them its own now (a record of words it no longer has), none."""
        if not set(keys) & set(case.indexed):
            return "stale_record"
        if case.status != "usable":
            return case.status
        held = asker.conversation
        if any(held.get(word) != digest for word, digest in case.conversation_definitions.items()):
            return "conversation_definition"
        if not case_readable(case.sql, case.answered_within, asker.scope, asker.names):
            return "scope"
        return holds(case, now)

    def picked(
        self,
        project_id: str,
        question: str,
        asker: Asker,
        now: Callable[[], Current],
        *,
        hidden_tables: Iterable[str] = (),
        most: int = MOST,
    ) -> list[VerifiedQuery]:
        """The cases shown for `question` (module doc), best first: one selection for every
        path, the QuerySpec's writer shown those with a spec (worked), a later path's SQL
        writer any (sql_examples). `now`: the project's whole knowledge as it is now and
        its documents' definitions, read only when a case is found."""
        if self.index is None:
            return []
        running = _SEARCHES.submit(self.index.found, project_id, question, tuple(hidden_tables))
        try:
            hits = running.result(timeout=SEARCH_S)
        except FutureTimeout:
            log.warning("verified_examples.search_slow project=%s", project_id)
            return []
        picked: list[VerifiedQuery] = []
        reasons: list[str] = []
        # The documents' definitions (their keys) each case left out by them differs in.
        differ: dict[str, list[str]] = {}
        whole: list[Current] = []
        for found, keys in hits:
            if len(picked) >= most:
                break
            case = self.cases.get(project_id, found)
            if case is None:
                reasons.append("gone")
                continue
            if not whole:
                whole.append(now())
            why = self.excluded(case, keys, asker, whole[0])
            reasons.append(why or "shown")
            if not why:
                picked.append(case)
            elif why.startswith("definition_"):
                differ[case.id] = list(definitions_changed(case, whole[0])[1])
        said: dict[str, Any] = {
            "found": [f for f, _ in hits],
            "reasons": reasons,
            "shown": [c.id for c in picked],
            **({"definitions": differ} if differ else {}),
        }
        # The question's trace (its ids and reasons alone, beside the question): what was
        # found, why each was left out, what was shown.
        annotate(cases=said)
        log.info("verified_examples.picked %s", json.dumps({"project": project_id, **said}))
        return picked


def on_linked(cases: Sequence[VerifiedQuery], over: KnowledgeSnapshot) -> list[VerifiedQuery]:
    """The cases a reading of `over` is written with. Past the linking target, those whose
    every table is one its prompt sends in full (linking.linked), as a definition the
    knowledge search finds is kept only where its tables are linked: a case of other
    tables computes over data the question was not found to be about, and its writer
    holds no detail of them. Unlinked, the prompt sends every table: each case."""
    chosen = over._linked
    if chosen is None:
        return list(cases)
    names = relations(over)
    return [case for case in cases if reads_within(case.sql, names, chosen.tables)]


def worked(cases: Sequence[VerifiedQuery], budget: int = SHOWN_CHARS) -> list[WorkedExample]:
    """The cases as the writer is shown them, within `budget` characters: one longer than
    what is left is left out whole."""
    shown: list[WorkedExample] = []
    left = budget
    for case in cases:
        if case.written is None:
            continue
        one = example(case.question, case.written)
        if one.size() <= left:
            shown.append(one)
            left -= one.size()
    return shown


def sql_examples(cases: Sequence[VerifiedQuery]) -> list[dict[str, str]]:
    """The cases as a later path's SQL writer is shown them: question and SQL."""
    return [{"question": c.question, "sql": c.sql} for c in cases]


_PICKED: ContextVar[tuple[VerifiedQuery, ...]] = ContextVar("verified_cases", default=())


@contextmanager
def picking(cases: Sequence[VerifiedQuery]) -> Iterator[None]:
    """The cases picked for the question answered in this context: the one selection its
    paths read (the writer's worked examples, a later path's SQL examples)."""
    token = _PICKED.set(tuple(cases))
    try:
        yield
    finally:
        _PICKED.reset(token)


def picked_now() -> tuple[VerifiedQuery, ...]:
    return _PICKED.get()
