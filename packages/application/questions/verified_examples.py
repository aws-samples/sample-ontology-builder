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
kept before they were recorded neither, nor any while they cannot be read): its question
asked again, read with them as they are now, and that new answer confirmed is a case of
its own, never the old one given the definitions held now. Found is not relevant: of
those that pass, the first MOST_LISTED are read in one model request beside the question
(core.query.relevant_cases), and only those it reads usable for it are shown, the first
MOST; the reading failing or late, none (it fails closed). A failed search, none found,
none left: no case, the question written as before. The cases are picked once a question
(`Picking`), as soon as what they are read against is in hand: at once within the
linking target, past it once the knowledge search has found the question's metrics,
beside its tables' linking; a question past the target its knowledge decides first (a
choice, a refusal) picks none. The whole pick is held to one time (`Deadline`, PICK_S
from its picking begun): its search, the waits in its queues, the read of the knowledge
and definitions its cases are checked on, and their reading. A step not begun by then,
or once its question is stopped or answered, is never begun; a pick or a reading ending
past it is never read, none shown. A reading still running when its question is answered
is billed to it once it ends (QuestionRunner._run waits for it after the answer is kept).
A reading past the linking target is written with those of them whose every table its
prompt sends in full (`on_linked`). The writer is shown a case's spec as its writer wrote
it (core.query.worked_examples); a later path that writes SQL, its question and SQL. The
question's trace holds, by their ids, the cases found, why each one not shown was left
out (by the documents' definitions: which, by their keys; by its reading: its verdict and
reason), and those each reading was written with (a case's id is of its answer: one
revision, one id).
"""

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cached_property, wraps
from threading import Event, Lock
from typing import Any

from application.knowledge.knowledge_search import EXAMPLE, Embedding, Record
from application.questions.answer_scope import Relations, case_readable, relations
from application.questions.question_store import Question
from application.questions.verified_reference import asked_on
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
    SearchHit,
    SearchIndex,
    SearchQuery,
)
from core.knowledge.document_definitions import DocumentDefinition, held_in_view
from core.knowledge.forms import Item, question_language
from core.knowledge.impact import compiled
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.translate import Batch
from core.query.definitions_read import (
    UNVERIFIABLE,
    changes,
    definition_key,
    field_sources,
    field_sources_current,
    held_digest,
    read_with,
)
from core.query.evaluate import read_only_tables
from core.query.execution_trace import annotate, in_context, span
from core.query.explored import rested_on
from core.query.firewall import EVERYTHING, DataScope, visible
from core.query.held import is_session
from core.query.relevant_cases import (
    LISTED_CHARS,
    MOST_LISTED,
    Candidate,
    Reading,
    in_hand,
    metric_said,
    named_metrics,
    read_relevant,
)
from core.query.spec import Condition, QuerySpec
from core.query.worked_examples import WorkedExample, example, shown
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
# A question's cases picked past this from their picking begun are none (Deadline): their
# search, the waits in its queues, the read of what they are checked on and their reading,
# all within it (the 2026-12-10 fixed check: a reading 2.2 s at the median, 5.6 s at most).
PICK_S = 10.0
# A search past this, within it, is no help: the question is written without cases.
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
# A question's picking (Picking) and its reading each wait on a model or the index alone:
# as many as an evaluation's questions at once, so none waits for another's to start.
_PICKING = ThreadPoolExecutor(max_workers=16, thread_name_prefix="picking-cases")
_READINGS = ThreadPoolExecutor(max_workers=16, thread_name_prefix="relevant-cases")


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


# A version of the knowledge as a person of a scope sees it (application.knowledge.views.
# view_of, over the project's artifacts).
View = Callable[[KnowledgeSnapshot, DataScope], KnowledgeSnapshot]


def kept_case(
    question: Question,
    confirmed_by: str,
    confirmed_at: datetime,
    then: KnowledgeSnapshot | None,
    names: Relations,
    view: View = visible,
    collected: Mapping[str, str] | None = None,
) -> VerifiedQuery:
    """The case of a confirmed answer (module doc). `then`: the knowledge it was answered
    on, whole; None (gone): an SQL example alone. `collected`: which documents the
    collections granted its asker hold (DataScope.collected)."""
    found = question.answer
    assert found is not None and found.sql
    rev = answer_rev(question)
    day = asked_on(question)
    request = found.corrected_request or question.question
    case = VerifiedQuery(
        id=case_id(question.id, rev),
        project_id=question.project_id,
        question=request,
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
        rests_on=list(rested_on(found.explored)),
    )
    if then is None or not spec_kept(question):
        return case
    assert found.spec is not None
    sql, _, error = compiled(
        view(then, _answered_in(case, collected or {})), found.spec, request, day
    )
    if error or not sql:
        log.info("verified_examples.uncompiled case=%s error=%s", case.id, error[:200])
        return case
    with_spec = case.model_copy(
        update={"spec": found.spec, "written": found.written, "compiled_sql": sql}
    )
    return with_spec if len(stored_json(with_spec)) <= STORED_MOST else case


def _answered_in(case: VerifiedQuery, collected: Mapping[str, str]) -> DataScope:
    """The scope the case was answered in, what its asker saw the knowledge within: all of
    the data for one kept before its scope was, shown to a reader of all of it alone
    (answer_scope.case_readable). A collection granted its asker is kept by its name: which
    documents it holds is what `collected` says, those it does not are read by none."""
    if case.answered_within is None:
        return EVERYTHING
    return replace(case.answered_within.as_scope(), collected=collected)


def _of_collections(scope: DataScope) -> frozenset[str]:
    """The documents a scope reads for the collections granted in it, as they hold them now:
    what tells one check of a case kept from another."""
    return frozenset(d for d, target in scope.collected.items() if target in scope.documents)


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
    *,
    current_fields: Callable[[str], Mapping[str, str]] | None = None,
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
    guarded = any(k.startswith("document:") for k in case.document_definitions or ())

    def current() -> bool:
        return not guarded or field_sources_current(
            case.document_definitions,
            current_fields(case.confirmed_by) if current_fields else field_sources(snapshot),
        )

    if not current():
        return {"skipped": "document_changed"}
    asked_in = question_language(case.question, snapshot.base_language)
    ready = prepared(case, snapshot, languages, translated, asked_in)
    if not current():
        return {"skipped": "document_changed"}
    keys = index.keys(ready)
    listed = cases.replace(ready.model_copy(update={"indexed": sorted({*case.indexed, *keys})}))
    if listed is None:
        return {"skipped": "changed"}
    index.put(ready)
    if not current():
        index.drop(set(keys))
        return {"skipped": "document_changed"}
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
    deleted, the table taken out): suspended, its records dropped. Never shown again (its
    question asked again and that new answer confirmed is a case of its own); its words
    are kept."""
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


def ranked_cases(
    words: Sequence[SearchHit],
    meaning: Sequence[SearchHit],
    current_keys: Callable[[str], Collection[str]] | None = None,
) -> list[tuple[str, tuple[str, ...]]]:
    """Fuse current case IDs, retaining the record keys for the later validity check."""
    keys: dict[str, dict[str, None]] = {}
    channels: dict[str, list[str]] = {}
    for channel, hits in (("words", words), ("meaning", meaning)):
        ranked = []
        for hit in hits:
            case = hit.fields.get("item_id")
            if not isinstance(case, str) or not case or hit.fields.get("kind") != EXAMPLE:
                continue
            if channel == "meaning" and hit.score < NEAR:
                continue
            if current_keys is not None and hit.key not in current_keys(case):
                continue
            keys.setdefault(case, {})[hit.key] = None
            ranked.append(case)
        channels[channel] = ranked
    return [(hit.key, tuple(keys[hit.key])) for hit in fuse(channels)]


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
        self,
        project_id: str,
        question: str,
        hidden_tables: Iterable[str] = (),
        load_cases: Callable[[tuple[str, ...]], dict[str, VerifiedQuery]] | None = None,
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
        if load_cases is None:
            return ranked_cases(hits.words, hits.meaning)
        ids = tuple(
            dict.fromkeys(
                case
                for hit in (*hits.words, *(h for h in hits.meaning if h.score >= NEAR))
                if hit.fields.get("kind") == EXAMPLE
                and isinstance(case := hit.fields.get("item_id"), str)
                and case
            )
        )
        cases = load_cases(ids)
        return ranked_cases(
            hits.words, hits.meaning, lambda case: cases[case].indexed if case in cases else ()
        )


# ---- picked for a question


@dataclass(frozen=True)
class Asker:
    """Who a case is picked for: their scope, how the project's knowledge names what SQL
    reads, and the definitions their conversation holds (each word's digest)."""

    scope: DataScope
    names: Relations
    conversation: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Reader:
    """What reads which of the cases found the question can use (core.query.
    relevant_cases): the question's own model, and what the cases are read against, read
    only once a case is to be read: the definitions its words have in hand in `snapshot`
    (the question's knowledge as it is read, relevant_cases.in_hand), the metrics its
    knowledge search found (`found`, None: none ran) and those it names (`named`)."""

    client: Any
    model_id: str
    snapshot: KnowledgeSnapshot
    question: str
    found: frozenset[str] | None = None

    @cached_property
    def in_hand(self) -> list[dict[str, str]]:
        return in_hand(self.snapshot, self.question)

    @cached_property
    def named(self) -> frozenset[str]:
        return named_metrics(self.snapshot, self.question)

    @cached_property
    def conversation(self) -> dict[str, str]:
        """Each word its conversation defines (casefolded), as it defines it."""
        return {t.term.strip().casefold(): t.meaning for t in self.snapshot.terms if is_session(t)}


@dataclass(frozen=True)
class PickedCases:
    """The cases shown for a question, best first, and the tokens their reading spent."""

    cases: list[VerifiedQuery] = field(default_factory=list)
    tokens: dict[str, int] = field(default_factory=dict)


class Deadline:
    """The time a question's cases are picked by (`at`, on time.monotonic: PICK_S from
    their picking begun), one for all its steps. Past it (`passed`) none of them is read;
    past it, its question stopped (`stopped`, read as each step begins) or its question
    answered (`end`), none of them begins (`over`)."""

    def __init__(self, seconds: float, stopped: Callable[[], bool] | None = None) -> None:
        self.at = time.monotonic() + seconds
        self._stopped = stopped
        self._ended = Event()

    def left(self) -> float:
        return max(0.0, self.at - time.monotonic())

    def passed(self) -> bool:
        return time.monotonic() >= self.at

    def end(self) -> None:
        self._ended.set()

    def over(self) -> bool:
        if self.passed() or self._ended.is_set():
            return True
        try:
            return self._stopped is not None and self._stopped()
        except Exception:  # unread: not stopped (StoppedClient reads it before any call)
            log.warning("verified_examples.stop_unread")
            return False


class _Unbegun(Exception):
    """A step of a pick reached once its deadline was over: never begun."""


def _begun_by[**Args, Result](
    deadline: Deadline, step: Callable[Args, Result]
) -> Callable[Args, Result]:
    """`step`, begun only while `deadline` is not over: one waiting in a full queue past its
    time, or for a question stopped or answered meanwhile, never runs (_Unbegun)."""

    def run(*args: Args.args, **kwargs: Args.kwargs) -> Result:
        if deadline.over():
            raise _Unbegun()
        return step(*args, **kwargs)

    return run


def _by[Result](deadline: Deadline, running: Future[Result], most: float | None = None) -> Result:
    """What `running` gives, waited for until `deadline` (`most` seconds, if sooner): past it
    FutureTimeout, and `running` taken off its queue if it has not begun."""
    left = deadline.left() if most is None else min(most, deadline.left())
    try:
        return running.result(timeout=left)
    except FutureTimeout:
        running.cancel()
        raise


@dataclass(frozen=True)
class Current:
    """The project as a case is checked on: its whole knowledge as it is now, and its
    documents' definitions as the registry holds them, read on it (document_definitions.
    read_unread), as QuestionRunner.snapshot reads a question with them. `definitions`
    None: the registry could not be read, and no case holds. `view`: how a person of a
    scope sees it, and `collected`: the documents of the collections the asker was granted
    (DataScope.collected): what a case answered in a scope is checked within."""

    knowledge: KnowledgeSnapshot
    definitions: Sequence[DocumentDefinition] | None
    view: View = visible
    collected: Mapping[str, str] = field(default_factory=dict)

    @cached_property
    def definitions_digest(self) -> str:
        held = held_digest(self.definitions or ())
        sources = field_sources(self.knowledge)
        if not sources:
            return held
        return held + hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()[:16]


# Whether a case's question and SQL are read with the documents' definitions they were
# (definitions_changed: by its project, id, answer, the knowledge's version and every
# definition held), and whether its spec compiles alike on a knowledge version (holds: by
# the version), each by the documents of the collections its scope names: the same for
# every question of the process, read once.
_READ: dict[tuple[str, str, str, int, frozenset[str], str], tuple[str, tuple[str, ...]]] = {}
_HELD: dict[tuple[str, str, str, int, frozenset[str]], str] = {}
_HELD_MOST = 20_000
_HELD_LOCK = Lock()


def definitions_changed(case: VerifiedQuery, now: Current) -> tuple[str, tuple[str, ...]]:
    """Why the case's question and SQL are not read with the documents' definitions they
    were read with ("": they are), and the keys of those that differ: each definition read
    now as it would be for a person of the scope it was answered in (held_in_view, on the
    knowledge within it), compared with those it kept (definitions_read.changes). Kept
    before they were recorded: definitions_unrecorded; read, then or now, past what code
    reads in full (a formula of more parts than it composes): definitions_unverifiable;
    the registry unread: definitions_unread. One back to what it said reads alike again."""
    if now.definitions is None:
        return "definitions_unread", ()
    if case.document_definitions is None:
        return "definitions_unrecorded", ()
    if UNVERIFIABLE in case.document_definitions:
        return "definitions_unverifiable", ()
    scope = _answered_in(case, now.collected)
    key = (case.project_id, case.id, case.answer_rev, now.knowledge.version)
    keyed = (*key, _of_collections(scope), now.definitions_digest)
    with _HELD_LOCK:
        if keyed in _READ:
            return _READ[keyed]
    view, held = held_in_view(
        now.view(now.knowledge, scope),
        now.definitions,
        whole=scope == EVERYTHING,
        reads=scope.reads_document,
    )
    read = read_with(view, held, case.question, case.sql, case.spec)
    why, keys = changes(case.document_definitions, read)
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
    scope = _answered_in(case, now.collected)
    documents = _of_collections(scope)
    key = (case.project_id, case.id, case.answer_rev, knowledge.version, documents)
    with _HELD_LOCK:
        if key in _HELD:
            return _HELD[key]
    if case.spec is None:
        why = "" if reads_known(case.sql, knowledge) else "suspended"
    elif case.checked_version == knowledge.version:
        why = ""
    else:
        day = case.reference_day or case.confirmed_at.date()
        sql, _, error = compiled(now.view(knowledge, scope), case.spec, case.question, day)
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
        reader: Reader | None,
        *,
        hidden_tables: Iterable[str] = (),
        most: int = MOST,
        deadline: Deadline | None = None,
    ) -> PickedCases:
        """The cases shown for `question` (module doc), best first: one selection for every
        path, the QuerySpec's writer shown those with a spec (worked), a later path's SQL
        writer any (sql_examples). Of those found, the first MOST_LISTED that pass the
        checks (excluded) are read in one request (core.query.relevant_cases) and the first
        `most` read usable are shown: none read so, the reading failing or late, or no
        `reader`, none. `now`: the project's whole knowledge as it is now and its
        documents' definitions, read only when a case is found. All by `deadline` (PICK_S
        from now, if none): its search (SEARCH_S at most), the read of `now`, the reading;
        one past it ends the pick with none shown, the steps after it never begun."""
        if self.index is None:
            return PickedCases()
        deadline = deadline or Deadline(PICK_S)
        cases: dict[str, VerifiedQuery] = {}
        search_until = time.monotonic() + SEARCH_S

        def load_cases(ids: tuple[str, ...]) -> dict[str, VerifiedQuery]:
            if deadline.over() or time.monotonic() >= search_until:
                raise _Unbegun()
            cases.update(self.cases.get_many(project_id, ids))
            return cases

        searching = _begun_by(deadline, self.index.found)
        try:
            hits = _by(
                deadline,
                _SEARCHES.submit(searching, project_id, question, tuple(hidden_tables), load_cases),
                SEARCH_S,
            )
        except FutureTimeout, _Unbegun:
            log.warning("verified_examples.search_slow project=%s", project_id)
            annotate(cases={"found": [], "reasons": [], "shown": [], "late": "search"})
            return PickedCases()
        reasons: list[str] = []
        # The documents' definitions (their keys) each case left out by them differs in.
        differ: dict[str, list[str]] = {}
        # Those that pass the checks, each with its place in `reasons`: read for relevance.
        left: list[tuple[int, VerifiedQuery]] = []
        whole: list[Current] = []
        for found, keys in hits:
            if len(left) >= MOST_LISTED:
                break
            case = cases.get(found)
            if case is None:
                reasons.append("gone")
                continue
            if not whole:
                whole.append(now())
            why = self.excluded(case, keys, asker, whole[0])
            reasons.append(why or "relevance_unread")
            if not why:
                left.append((len(reasons) - 1, case))
            elif why.startswith("definition_"):
                differ[case.id] = list(definitions_changed(case, whole[0])[1])
        picked: list[VerifiedQuery] = []
        read: dict[str, dict[str, str | None]] = {}
        tokens: dict[str, int] = {}
        late = ""
        if left and reader is not None and deadline.passed():
            # Its time spent on the search and the read of what they are checked on: their
            # reading never begins.
            late = "read"
            for at, _ in left:
                reasons[at] = "pick_late"
        elif left and reader is not None:
            listed = []
            for at, case in left:
                one = candidate(case, whole[0], reader, question)
                if one.size() > LISTED_CHARS:
                    reasons[at] = "relevance_unlisted"
                else:
                    listed.append((at, case, one))
            reading = _relevant(
                project_id, question, reader, [one for _, _, one in listed], deadline
            )
            if isinstance(reading, str):
                for at, _, _ in listed:
                    reasons[at] = reading
            else:
                tokens = reading.tokens
                for (at, case, _), verdict, why in zip(
                    listed, reading.verdicts, reading.why, strict=True
                ):
                    read[case.id] = {"verdict": verdict, "why": why}
                    if verdict != "usable":
                        reasons[at] = f"relevance_{verdict or 'unanswered'}"
                    elif len(picked) < most:
                        reasons[at] = "shown"
                        picked.append(case)
                    else:
                        reasons[at] = "past_most"
        if picked and deadline.passed():
            # Read in time, picked past it: none of them is read either.
            late, picked = "pick", []
            reasons = ["pick_late" if r == "shown" else r for r in reasons]
        said: dict[str, Any] = {
            "found": [f for f, _ in hits],
            "reasons": reasons,
            "shown": [c.id for c in picked],
            **({"definitions": differ} if differ else {}),
            **({"late": late} if late else {}),
        }
        # The question's trace (its ids and reasons alone, beside the question): what was
        # found, why each was left out, what was shown; and what the reading said of each
        # it read (the model's words, kept with the question alone, never logged).
        annotate(cases={**said, **({"relevance": read} if read else {})})
        log.info("verified_examples.picked %s", json.dumps({"project": project_id, **said}))
        return PickedCases(picked, tokens)


def _relevant(
    project_id: str,
    question: str,
    reader: Reader,
    listed: Sequence[Candidate],
    deadline: Deadline,
) -> Reading | str:
    """The reading of `listed` for `question` (relevant_cases.read_relevant), or why there
    is none, each listed case's reason then: the reading failing (relevance_failed), or not
    done by `deadline` (relevance_late: never begun past it, or still running, its answer
    never read; what it spends is its question's, StoppedClient's Spent). Fails closed: no
    case is shown without it."""
    if not listed:
        return Reading((), ())
    reading = _begun_by(deadline, in_context(read_relevant))
    running = _READINGS.submit(
        reading, reader.client, reader.model_id, question, reader.in_hand, listed
    )
    try:
        return _by(deadline, running)
    except FutureTimeout, _Unbegun:
        log.warning("relevant.read_late project=%s s=%s", project_id, PICK_S)
        return "relevance_late"
    except Exception as error:  # a help: the question is written without cases
        log.warning("relevant.read_failed error=%s", type(error).__name__)
        return "relevance_failed"


def candidate(case: VerifiedQuery, now: Current, reader: Reader, question: str) -> Candidate:
    """The case as its reading lists it (relevant_cases.Candidate): its question, what it
    computes in the question's language (`computes`, the knowledge's labels now), its spec
    as its writer wrote it (worked_examples.shown) or its SQL alone, the metrics its spec
    computes by id as the knowledge computes them now (metric_said), the definitions it was
    read with (the documents', by key, as the registry holds them now: alike, or it would
    not hold; its conversation's, as the question holds them: alike, or it would be
    excluded), and the code's evidence of its metrics."""
    spec = case.written or case.spec
    known = {m.id: m for m in now.knowledge.metrics}
    ids = dict.fromkeys(m.metric for m in spec.measures if m.metric) if spec else {}
    metrics = {i: metric_said(known[i]) if i in known else {"label": i} for i in ids}
    by_key = {definition_key(d): d for d in now.definitions or ()}
    documents = [by_key[k] for k in sorted(case.document_definitions or {}) if k in by_key]
    definitions = [
        {"word": d.word, "meaning": _cut(d.meaning), "source": "document"} for d in documents
    ] + [
        {"word": word, "meaning": _cut(reader.conversation[word]), "source": "conversation"}
        for word in sorted(case.conversation_definitions)
        if word in reader.conversation
    ]
    language = question_language(question, now.knowledge.base_language)
    return Candidate(
        question=case.question,
        computes=computes(now.knowledge, spec, language) if spec else "",
        spec=shown(case.written) if case.written is not None else None,
        sql=case.sql if case.written is None else "",
        metrics=metrics,
        definitions=definitions,
        found=None if reader.found is None else [i for i in metrics if i in reader.found],
        named=[i for i in metrics if i in reader.named],
    )


def _cut(words: str, most: int = 300) -> str:
    flat = " ".join(words.split())
    return flat if len(flat) <= most else flat[: most - 1] + "…"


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
    kept: list[WorkedExample] = []
    left = budget
    for case in cases:
        if case.written is None:
            continue
        one = example(case.question, case.written)
        if one.size() <= left:
            kept.append(one)
            left -= one.size()
    return kept


def sql_examples(cases: Sequence[VerifiedQuery], *, checks: bool = False) -> list[dict[str, Any]]:
    """The cases as a later path's SQL writer is shown them: question and SQL. SQL right
    only while the data keeps something is shown with what that is, to a writer that can
    say it of its own SQL and have it checked (`checks`, core.query.explore): to any other
    it is left out, since written after it, SQL would answer as if the data kept it still."""
    return [
        {
            "question": c.question,
            "sql": c.sql,
            **({"rests_on": [p.said for p in c.rests_on]} if c.rests_on else {}),
        }
        for c in cases
        if checks or not c.rests_on
    ]


class Picking:
    """The cases a question is written with, picked once (VerifiedExamples.picked, by
    `pick`, given its Deadline): begun as soon as what they are read against is in hand
    (`begin`, by the question runner: within the linking target at once, past it beside
    the linking), else when a writer first reads them (`get`); one never begun nor read
    picks none (no search, no reading). Picked in a thread of its own, in the context it
    was made in (its trace: one place, whichever path first reads them), by its deadline
    (PICK_S from `begin`): waited for until then at most, none once a reader gave up on it
    (nor any picked past it: VerifiedExamples.picked), no step of it begun once its
    question is stopped (`stopped`) or answered (`end`, by ending_picks). Its first
    reader's wait is in the trace (span cases.wait)."""

    def __init__(
        self, pick: Callable[[Deadline], PickedCases], stopped: Callable[[], bool] | None = None
    ) -> None:
        def picked(deadline: Deadline) -> PickedCases:
            if deadline.over():
                # Its time spent waiting in its queue, or its question stopped or answered.
                annotate(cases={"found": [], "reasons": [], "shown": [], "late": "unbegun"})
                return PickedCases()
            return pick(deadline)

        self._pick = in_context(picked)
        self._stopped = stopped
        made = _MADE.get()
        if made is not None:
            made.append(self)
        self._lock = Lock()
        self._begun: Future[PickedCases] | None = None
        self._deadline: Deadline | None = None
        self._read = False
        self._late = False

    def begin(self) -> None:
        with self._lock:
            if self._begun is None:
                self._deadline = Deadline(PICK_S, self._stopped)
                self._begun = _PICKING.submit(self._pick, self._deadline)

    def get(self) -> list[VerifiedQuery]:
        self.begin()
        begun, deadline = self._begun, self._deadline
        assert begun is not None and deadline is not None
        with self._lock:
            first, self._read = not self._read, True
        if self._late or begun.cancelled():
            return []
        with span("cases.wait") if first else nullcontext({}) as waited:
            waited["waited"] = not begun.done()
            try:
                return _by(deadline, begun).cases
            except FutureTimeout, CancelledError:
                self._late = waited["late"] = True
                log.warning("verified_examples.pick_late s=%s", PICK_S)
                return []

    def end(self) -> None:
        """Its question answered: none of its steps not begun yet begins."""
        with self._lock:
            if self._deadline is not None:
                self._deadline.end()

    def tokens(self) -> dict[str, int]:
        """What its reading spent, once it is picked; none before, or begun and not yet
        done (a question answered while it is read: its reading's tokens are billed to it
        by its run, once it ends: QuestionRunner._run)."""
        begun = self._begun
        if begun is None or not begun.done() or begun.cancelled():
            return {}
        if begun.exception() is not None:
            return {}
        return begun.result().tokens


# The pickings made while a question is asked (ending_picks), each ended once it returns.
_MADE: ContextVar[list[Picking] | None] = ContextVar("pickings_made", default=None)


def ending_picks[**Args, Result](ask: Callable[Args, Result]) -> Callable[Args, Result]:
    """`ask`, every Picking made while it runs ended once it returns or raises (Picking.
    end): no step of a pick not begun by then begins, its cases read by none."""

    @wraps(ask)
    def asking(*args: Args.args, **kwargs: Args.kwargs) -> Result:
        made: list[Picking] = []
        token = _MADE.set(made)
        try:
            return ask(*args, **kwargs)
        finally:
            _MADE.reset(token)
            for picking in made:
                picking.end()

    return asking


class Once[T]:
    """`value`, computed at its first call alone (the others wait for it), and read as it
    is without computing it or waiting for it (`known`: None before it is computed)."""

    def __init__(self, value: Callable[[], T]) -> None:
        self._value = value
        self._lock = Lock()
        self._held: list[T] = []

    def __call__(self) -> T:
        with self._lock:
            if not self._held:
                self._held.append(self._value())
            return self._held[0]

    def known(self) -> T | None:
        # Never under the lock: a path past its time may still be computing it.
        held = self._held
        return held[0] if held else None


_PICKED: ContextVar[Callable[[], Sequence[VerifiedQuery]]] = ContextVar(
    "verified_cases", default=lambda: ()
)


@contextmanager
def picking(cases: Callable[[], Sequence[VerifiedQuery]]) -> Iterator[None]:
    """The cases picked for the question answered in this context, read when a path first
    reads them: the one selection its paths read (the writer's worked examples, a later
    path's SQL examples)."""
    token = _PICKED.set(cases)
    try:
        yield
    finally:
        _PICKED.reset(token)


def picked_now() -> tuple[VerifiedQuery, ...]:
    return tuple(_PICKED.get()())
