"""Questions answered and confirmed by an editor, kept as cases: examples a later
question alike is written with (application/questions/verified_examples.py). Knowledge
grown by use, not by code.

A case is one confirmed answer (its question's id and the answer's own digest): confirmed
again, or by two editors at once, it is the same case (`create`). One whose final answer
the QuerySpec computed keeps that spec beside its SQL, as executed and as its writer wrote
it; any other is an SQL example alone. What it may be shown to, whether it still holds and
its words in each of the project's languages are kept with it."""

import builtins
import json
import threading
import uuid
from datetime import date, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, PrivateAttr, TypeAdapter

from application.questions import later_specs
from application.questions.question_store import AnsweredScope
from core.knowledge.model import STORED
from core.query.explored import Premise
from core.query.spec import QuerySpec

# The form of a case this release writes: 0 is one kept before a case carried its spec,
# 1 one kept before it carried the documents' definitions it was read with.
FORMAT = 2

# usable: shown to the writers it may be shown to. needs_review: the knowledge since
# computes it otherwise (its SQL compiles to another); suspended: it no longer compiles,
# or a source it read is gone. Neither is shown again, nor made usable by confirming its
# answer again: its question asked again, on the knowledge and definitions as they are
# now, and that new answer confirmed is a case of its own.
CaseStatus = Literal["usable", "needs_review", "suspended"]


class CaseTexts(BaseModel):
    """A case's words in one language, as its search finds it: its question and what it
    computes, and the digest of the words they were prepared from (`basis`): a
    preparation of words changed since is prepared again (verified_examples.prepared)."""

    question: str
    computes: str
    basis: str


class VerifiedQuery(BaseModel):
    id: str
    project_id: str
    question: str
    sql: str
    # The tables the SQL reads (database.table): an example goes only to those who see them.
    tables: list[str]
    # The path that wrote the final answer: queryspec, or a later path (ontop, direct).
    engine: str
    question_id: str
    confirmed_by: str
    confirmed_at: datetime
    knowledge_version: int
    format: int = 0
    # The confirmed answer's digest (verified_examples.answer_rev): with question_id, the
    # case's identity.
    answer_rev: str = ""
    conversation_id: str = ""
    # The day the answer's relative dates counted from.
    reference_day: date | None = None
    status: CaseStatus = "usable"
    # Why it is not usable, as a code (verified_examples): empty while it is.
    status_reason: str = ""
    # The knowledge version it was last found to hold on (its SQL compiled alike).
    checked_version: int = 0
    # Stored, never served (STORED_ONLY): the spec its SQL was compiled from (the final
    # answer the QuerySpec computed only), the spec as its writer wrote it (what a later
    # writer is shown), the SQL that spec compiled to on the knowledge it was confirmed on
    # within the scope it was answered in, the tables it read (by id), the conversation's
    # definitions it had in hand (each word's digest), the documents' definitions it was
    # read with (each key's digest, core.query.definitions_read; None: kept before they
    # were recorded, never shown), that scope, what its SQL is right only while the data
    # keeps (core.query.explored), its words in each language, its records' keys in the
    # search index, and the write it is (a token each write makes anew: `replace` writes
    # over the case only while it is the write read).
    spec: QuerySpec | None = Field(default=None, exclude=True)
    written: QuerySpec | None = Field(default=None, exclude=True)
    compiled_sql: str = Field(default="", exclude=True)
    read_tables: list[str] = Field(default=[], exclude=True)
    conversation_definitions: dict[str, str] = Field(default={}, exclude=True)
    document_definitions: dict[str, str] | None = Field(default=None, exclude=True)
    answered_within: AnsweredScope | None = Field(default=None, exclude=True)
    rests_on: list[Premise] = Field(default=[], exclude=True)
    texts: dict[str, CaseTexts] = Field(default={}, exclude=True)
    indexed: list[str] = Field(default=[], exclude=True)
    revision: str = Field(default="", exclude=True)
    # The specifications it was stored with that this release cannot read, by field
    # (later_specs.py): the case is an SQL example here, and they are written back with it.
    _unread: dict[str, Any] = PrivateAttr(default_factory=dict)


STORED_ONLY = tuple(name for name, f in VerifiedQuery.model_fields.items() if f.exclude)


def written(verified: VerifiedQuery) -> VerifiedQuery:
    """The case as a write keeps it: a token of its own (`revision`)."""
    return verified.model_copy(update={"revision": uuid.uuid4().hex})


def _as_kept(body: str) -> VerifiedQuery:
    return VerifiedQuery.model_validate_json(body, context=STORED)


def read_stored(body: str) -> VerifiedQuery:
    """The case as it is stored, one a later release wrote too: without the specifications
    this one cannot read (later_specs), which `stored_json` writes back."""
    found, unread = later_specs.read(_as_kept, body)
    found._unread = {str(at[0]): value for at, value in unread.items()}
    return found


def stored_json(verified: VerifiedQuery) -> str:
    """The case as it is stored: as served, what is never served (STORED_ONLY), and what it
    was read without (read_stored)."""
    data = verified.model_dump(mode="json")
    for name in STORED_ONLY:
        kind = VerifiedQuery.model_fields[name].annotation
        data[name] = TypeAdapter(kind).dump_python(getattr(verified, name), mode="json")
    for name, value in verified._unread.items():
        if data.get(name) is None:
            data[name] = value
    return json.dumps(data, ensure_ascii=False)


class VerifiedRepository(Protocol):
    def create(self, verified: VerifiedQuery) -> VerifiedQuery:
        """The case kept, unless one of its id is kept already: then that one, unchanged
        (a confirmation again, or two at once)."""

    def put(self, verified: VerifiedQuery) -> None: ...
    def replace(self, verified: VerifiedQuery) -> VerifiedQuery | None:
        """The case written over the one kept while that is still the write `verified` was
        read from (its `revision`), as written; None when it was written, taken away or
        kept anew since. A late job never writes back what was changed or taken away."""

    def get(self, project_id: str, verified_id: str) -> VerifiedQuery | None: ...
    def get_many(self, project_id: str, ids: tuple[str, ...]) -> dict[str, VerifiedQuery]: ...
    def delete(self, project_id: str, verified_id: str) -> None: ...
    def list(self, project_id: str) -> builtins.list[VerifiedQuery]:
        """Newest first."""


class InMemoryVerifiedRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], str] = {}
        # A create's check and its write are one step, as DynamoDB's condition is.
        self._lock = threading.Lock()

    def create(self, verified: VerifiedQuery) -> VerifiedQuery:
        key = (verified.project_id, verified.id)
        with self._lock:
            if key not in self._items:
                self._items[key] = stored_json(written(verified))
            return self._read(self._items[key])

    def put(self, verified: VerifiedQuery) -> None:
        with self._lock:
            self._items[(verified.project_id, verified.id)] = stored_json(written(verified))

    def replace(self, verified: VerifiedQuery) -> VerifiedQuery | None:
        key = (verified.project_id, verified.id)
        with self._lock:
            kept = self._items.get(key)
            if kept is None or self._read(kept).revision != verified.revision:
                return None
            made = written(verified)
            self._items[key] = stored_json(made)
            return made

    def get(self, project_id: str, verified_id: str) -> VerifiedQuery | None:
        found = self._items.get((project_id, verified_id))
        return self._read(found) if found is not None else None

    def get_many(self, project_id: str, ids: tuple[str, ...]) -> dict[str, VerifiedQuery]:
        with self._lock:
            return {
                key: self._read(raw)
                for key in ids
                if (raw := self._items.get((project_id, key))) is not None
            }

    def delete(self, project_id: str, verified_id: str) -> None:
        with self._lock:
            self._items.pop((project_id, verified_id), None)

    def list(self, project_id: str) -> builtins.list[VerifiedQuery]:
        mine = [self._read(v) for (p, _), v in self._items.items() if p == project_id]
        return sorted(mine, key=lambda v: v.confirmed_at, reverse=True)

    @staticmethod
    def _read(raw: str) -> VerifiedQuery:
        return read_stored(raw)
