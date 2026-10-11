"""The knowledge's words in the project's other languages, written after a version is
published: an analysis's, a change applied, a version restored or promoted, or a language
added to the project. What each item is was worked out once; only its words are written
again, for the items and languages missing them (core.knowledge.forms.missing), from the
knowledge there is: no source is read.

A job runs in the worker (`translate`), in batches of BATCH items, each one model call for
every language its items need. It stops starting calls when the invocation has less than
CALL_RESERVE_S left and publishes what it has, then the next round, an invocation of its
own, goes on from the knowledge as published (TRANSLATE_ROUNDS at most): every round's
forms are a version, so nothing written is lost, and nothing is written twice.

A late result is fenced twice: each form carries the digest of the words it was written
for (forms.with_generated drops it when its item changed since), and the version is
published over the one it was read from (publish_version's condition on the pointer; a
version published meanwhile is read again and the forms put over it). A batch the model
does not answer is left missing and said (`TranslationRecord`), the knowledge standing as
it is: what is missing is written by the next job, or a person's retry.
"""

import json
import logging
import math
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel

from application.artifacts import ArtifactStore
from application.knowledge.knowledge_store import (
    KnowledgeRepository,
    VersionConflict,
    load_snapshot,
    next_version,
    publish_version,
)
from application.projects.repository import ProjectRepository, knowledge_languages
from application.questions import cost_metrics
from core.bedrock import LONG_CALL_READ_S
from core.knowledge.forms import Generated, Item, counts, missing, with_generated
from core.knowledge.translate import Batch

log = logging.getLogger(__name__)

# Items a model call writes the words of (each in every language it needs): a batch's
# answer is a few thousand tokens, well inside a call's time.
BATCH = 40
# What an invocation keeps for a call it starts and the publish after: a call's read
# timeout (core.bedrock.LONG_CALL_READ_S, adapters/models/translation.py) and half a minute.
CALL_RESERVE_S = LONG_CALL_READ_S + 30
# Rounds a job runs in at most: a project's whole knowledge in two languages is a few
# rounds; past this the rest waits for the next job.
TRANSLATE_ROUNDS = 8
# Publishes tried over a version published meanwhile.
PUBLISH_TRIES = 3
# The engine its cost is counted under (cost_metrics.spent).
ENGINE = "translate"


class TranslateFn(Protocol):
    def __call__(self, items: Sequence[tuple[Item, Sequence[str]]], base: str) -> Batch: ...


# Starts a job for a project (its first round), without waiting for it.
TranslationStarter = Callable[[str], None]


def record_key(project_id: str) -> str:
    return f"projects/{project_id}/knowledge/translation.json"


class TranslationRecord(BaseModel):
    """What the project's last translation round did, for its people to read: the version
    it published (None: none), what is still missing per language after it, the forms it
    could not use (a batch the model did not answer, or words changed since it asked)."""

    at: datetime
    round: int
    version: int | None
    written: int
    failed: int
    fenced: int
    missing: dict[str, int]
    error: str = ""
    more: bool = False


@dataclass
class Translation:
    artifacts: ArtifactStore
    knowledge: KnowledgeRepository
    projects: ProjectRepository
    translate: TranslateFn
    model_id: str
    # A version published is loaded into the graph, as every other.
    load_graph: Callable[[str, int], None]
    batch: int = BATCH
    # Also notifies a round that made no version (all forms failed or were fenced).
    # The S3 record is committed before this signal.
    changed: Callable[[str], None] | None = None

    def run(
        self, project_id: str, round_: int = 0, remaining_s: Callable[[], float] = lambda: math.inf
    ) -> TranslationRecord:
        """One round over the active version: the missing forms written and published."""
        active = self.knowledge.active(project_id)
        now = datetime.now(UTC)
        if active is None:
            return TranslationRecord(
                at=now, round=round_, version=None, written=0, failed=0, fenced=0, missing={}
            )
        snapshot = load_snapshot(self.artifacts, active)
        languages = knowledge_languages(self.projects, project_id)
        todo: dict[tuple[str, str], tuple[Item, list[str]]] = {}
        for item, lang in missing(snapshot, languages):
            todo.setdefault((item.kind, item.id), (item, []))[1].append(lang)
        work = list(todo.values())
        generated: list[Generated] = []
        failed = 0
        errors: list[str] = []
        spent: dict[str, int] = {}
        done = 0
        for start in range(0, len(work), self.batch):
            if remaining_s() < CALL_RESERVE_S:
                break
            part = work[start : start + self.batch]
            said = self.translate(part, snapshot.base_language)
            for kind, n in said.tokens.items():
                spent[kind] = spent.get(kind, 0) + n
            done = start + len(part)
            if said.error:
                failed += sum(len(languages) for _, languages in part)
                errors.append(said.error)
                log.warning(
                    "translate.batch_failed %s",
                    json.dumps({"project": project_id, "items": len(part), "error": said.error}),
                )
                continue
            generated += said.forms
        if spent:
            cost_metrics.spent(spent, self.model_id, ENGINE)
        version, fenced, left = self._publish(project_id, generated, languages)
        record = TranslationRecord(
            at=datetime.now(UTC),
            round=round_,
            version=version,
            written=len(generated) - fenced,
            failed=failed,
            fenced=fenced,
            missing=left,
            error="; ".join(dict.fromkeys(errors))[:500],
            more=done < len(work),
        )
        self.artifacts.put_json(record_key(project_id), record.model_dump_json())
        if self.changed is not None:
            try:
                self.changed(project_id)
            except Exception:
                log.warning("translation.notification_unavailable", exc_info=True)
        log.info("translate.round %s", record.model_dump_json(exclude={"at"}))
        return record

    def _publish(
        self, project_id: str, generated: list[Generated], languages: Sequence[str]
    ) -> tuple[int | None, int, dict[str, int]]:
        """The forms over the active version as it is when they are published: the version
        (None: nothing new), the forms fenced out, and what each language still misses."""
        fenced = len(generated)
        for attempt in range(PUBLISH_TRIES):
            active = self.knowledge.active(project_id)
            if active is None:
                return None, fenced, {}
            current = load_snapshot(self.artifacts, active)
            written, fenced = with_generated(current, generated)
            left = {lang: c["missing"] for lang, c in counts(written, languages).items()}
            if written == current:
                return None, fenced, left
            try:
                version = publish_version(
                    self.artifacts,
                    self.knowledge,
                    written.model_copy(
                        update={
                            "version": next_version(self.knowledge, project_id),
                            "created_at": datetime.now(UTC),
                        }
                    ),
                    origin=f"translate:{','.join(lang for lang in languages[1:])}",
                    applied="automatic",
                    replaces=active.version,
                )
            except VersionConflict:
                if attempt + 1 == PUBLISH_TRIES:
                    raise
                continue
            if version.version != active.version:
                self.load_graph(project_id, version.version)
            return version.version, fenced, left
        return None, fenced, {}


def last_record(artifacts: ArtifactStore, project_id: str) -> TranslationRecord | None:
    try:
        return TranslationRecord.model_validate_json(artifacts.get_json(record_key(project_id)))
    except Exception:  # none yet (or unreadable): no round said anything
        return None


class InlineTranslationStarter:
    """Every round of a job in this process: local runs and tests. `background`: in a
    thread of its own, as the worker runs it apart from the request that started it."""

    def __init__(self, translation: Translation, *, background: bool) -> None:
        self._translation = translation
        self._background = background

    def __call__(self, project_id: str) -> None:
        if not self._background:
            self._rounds(project_id)
            return
        threading.Thread(target=self._rounds, args=(project_id,), daemon=True).start()

    def _rounds(self, project_id: str) -> None:
        try:
            for round_ in range(TRANSLATE_ROUNDS):
                if not self._translation.run(project_id, round_).more:
                    return
        except Exception:
            log.exception("translate: the job failed")


def after_publish(
    load_graph: Callable[[str, int], None],
    translations: TranslationStarter,
    languages: Callable[[str], Sequence[str]],
) -> Callable[[str, int], None]:
    """What follows a version a person's change published: it is loaded into the graph,
    and its words in the project's other languages are started, where it has any."""

    def published(project_id: str, version: int) -> None:
        load_graph(project_id, version)
        if len(languages(project_id)) > 1:
            translations(project_id)

    return published
