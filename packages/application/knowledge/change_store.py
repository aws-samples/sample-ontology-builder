"""Change sets: edits people make to the knowledge, proposed and then applied."""

import builtins
import hashlib
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema

from core.knowledge.edit import Change

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


ChangeStatus = Literal["pending", "applied", "discarded"]


class ReviewRejection(BaseModel):
    project_id: str
    scope: str
    key: str
    change_id: str
    title: str
    reason: str
    by: str
    at: datetime
    knowledge_version: int
    source_revision: int
    active: bool = True


def rejection_prefix(scope: str) -> str:
    return "REVIEW_REJECTION#" + hashlib.sha256(scope.encode()).hexdigest() + "#"


def rejection_key(scope: str, key: str) -> str:
    return rejection_prefix(scope) + key


class ChangeSet(BaseModel):
    id: str
    project_id: str
    title: str
    changes: list[Change]
    status: ChangeStatus
    author: str
    created_at: datetime
    # The version it was written against, and the one applying it made.
    base_version: int
    applied_version: int | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None
    # Where it came from when not the knowledge editor: `conversation:{id}` for a word
    # someone taught in a conversation.
    origin: str = ""
    # Source passages behind a proposed definition (including a document contradicting
    # a term already in use). Kept with the decision rather than losing them in a diff.
    evidence: list[str] = []
    evidence_by_change: dict[int, list[str]] = {}
    evidence_key: str = Field(default="", exclude_if=lambda value: not value)
    # What the model that wrote these changes had read of the documents (document:<id>,
    # collection:<id>:<import>), all that the knowledge it was given says of them among it: its
    # words may be theirs, said otherwise or in another language, and nothing says which are
    # (evidence.written_in). None: nothing says what it had read, if one wrote them
    # (`documents_read`).
    read_with: SkipJsonSchema[list[str] | None] = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # A read-time qualification of legacy previews; full source lists are separate.
    evidence_complete: bool = Field(default=True, exclude=True)
    review_scope: str = Field(default="", exclude_if=lambda value: not value)
    review_key: str = Field(default="", exclude_if=lambda value: not value)
    review_sources: str = Field(default="", exclude_if=lambda value: not value)
    rejection: ReviewRejection | None = Field(default=None, exclude_if=lambda value: value is None)
    # The stored status stays "discarded", readable by older releases. This is a
    # publication supersession, not a person's rejection of the proposed meaning.
    superseded: dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)

    def documents_read(self) -> list[str]:
        """What a model had read of the documents when it wrote these changes: one nobody can
        name (core.knowledge.wording.UNKNOWN) where it wrote them, or may have (a word taught
        in a conversation, a definition approved in the review of one's), before that was
        kept."""
        if self.read_with is not None:
            return self.read_with
        written_there = self.origin.startswith(("chat:", "conversation:", "review:"))
        return ["document:"] if written_there else []


def new_change_set(
    project_id: str,
    changes: list[Change],
    *,
    title: str,
    author: str,
    base_version: int,
    origin: str = "",
    evidence: list[str] | None = None,
    evidence_by_change: dict[int, list[str]] | None = None,
) -> ChangeSet:
    """A pending change set: it changes nothing until an editor applies it. One confirming
    a family partitioned waits for the release a rollback goes to to read it
    (partitions.writes_enabled): refused before."""
    from core.knowledge import meanings
    from core.knowledge.edit import EditError
    from core.knowledge.partitions import WRITES, writes_enabled

    if not writes_enabled() and any(c.kind == "family.partitioned" for c in changes):
        raise EditError(
            f"[family.partition_writes] {WRITES}=1 이후에 기록합니다: 되돌릴 릴리스가 이 변경을 "
            "읽게 된 뒤입니다."
        )
    from core.knowledge import human_joins

    if not human_joins.writes_enabled() and any(c.kind == "join.add" for c in changes):
        raise EditError(
            f"[join.writes] {human_joins.WRITES}=1 이후에 기록합니다: 되돌릴 릴리스가 이 변경을 "
            "읽게 된 뒤입니다."
        )
    if not meanings.writes_enabled() and any(c.kind in meanings.KINDS for c in changes):
        raise EditError(
            f"[meaning.writes] {meanings.WRITES}=1 이후에 기록합니다: 되돌릴 릴리스가 이 변경을 "
            "읽게 된 뒤입니다."
        )
    now = datetime.now(UTC)
    return ChangeSet(
        id=f"change-{now:%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}",
        project_id=project_id,
        title=title,
        changes=changes,
        status="pending",
        author=author,
        created_at=now,
        base_version=base_version,
        origin=origin,
        evidence=evidence or [],
        evidence_by_change=evidence_by_change or {},
    )


# A claim left by a request that died holds no longer than this: past any request that
# decides (the API's 29 s, deadlines.API_TIMEOUT_SECONDS; a test holds it at twice that
# at least), so a live decision's claim is never taken from it.
CLAIM_HOLDS = timedelta(minutes=5)


class ChangeBusy(Exception):
    """Another request is deciding the change, or has decided it."""

    code = "change.busy"


class ReviewUnavailable(RuntimeError):
    pass


class ChangeRepository(Protocol):
    def rejected(
        self, project_id: str, scope: str, keys: builtins.list[str]
    ) -> dict[str, ReviewRejection]: ...
    def rejections(
        self,
        project_id: str,
        limit: int = 50,
        after: str = "",
        *,
        scope: str = "",
    ) -> tuple[builtins.list[ReviewRejection], str | None]: ...
    def get_many(self, project_id: str, ids: builtins.list[str]) -> dict[str, ChangeSet]: ...
    def forget_rejection(self, project_id: str, scope: str, key: str, change_id: str) -> None: ...
    def put(self, change: ChangeSet, claimed: str | None = None) -> None:
        """Write `change`; with `claimed`, only while that claim holds, and let it go."""

    def claim(self, project_id: str, change_id: str) -> str:
        """The change held for one request to decide (apply, discard), while it is pending
        and no other holds it: the claim's token, or ChangeBusy. Taken before a decision
        acts, so two decisions at once are one and a refusal."""

    def release(self, project_id: str, change_id: str, claimed: str) -> None:
        """Let a claim go when its decision failed."""

    def get(self, project_id: str, change_id: str) -> ChangeSet | None: ...
    def history(
        self, project_id: str, limit: int, before: str | None = None
    ) -> tuple[builtins.list[ChangeSet], str | None]:
        """At most `limit` change sets, newest first, those older than `before` (a change
        id; None: from the newest); and the id to read on from (None: no more)."""

    def pending(self, project_id: str) -> builtins.list[ChangeSet]:
        """The project's change sets waiting for review, newest first: read alone, not
        found among every change the project ever had."""

    def pending_by(self, project_id: str, author: str) -> builtins.list[ChangeSet]:
        """`author`'s change sets waiting for review, newest first."""


class InMemoryChangeRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self, knowledge: Any = None) -> None:
        self._items: dict[tuple[str, str], ChangeSet] = {}
        self._claims: dict[tuple[str, str], tuple[str, datetime]] = {}
        self._lock = threading.Lock()
        self._knowledge = knowledge
        self._rejections: dict[tuple[str, str], ReviewRejection] = {}

    def rejected(self, project_id, scope, keys):
        with self._lock:
            return {
                key: found.model_copy(deep=True)
                for key in set(keys)
                if (found := self._rejections.get((project_id, rejection_key(scope, key))))
                and found.active
            }

    def rejections(self, project_id, limit=50, after="", *, scope=""):
        with self._lock:
            items = sorted(
                (key, value)
                for (project, key), value in self._rejections.items()
                if project == project_id
                and key > after
                and value.active
                and (not scope or value.scope == scope)
            )
            page = items[:limit]
            return [v.model_copy(deep=True) for _, v in page], page[-1][0] if len(
                items
            ) > limit else None

    def forget_rejection(self, project_id, scope, key, change_id):
        with self._lock:
            stored = self._rejections.get((project_id, rejection_key(scope, key)))
            if stored is None or stored.change_id != change_id or not stored.active:
                raise ChangeBusy(change_id)
            self._rejections[(project_id, rejection_key(scope, key))] = stored.model_copy(
                update={"active": False}
            )

    def claim(self, project_id: str, change_id: str) -> str:
        key, now = (project_id, change_id), datetime.now(UTC)
        with self._lock:
            change = self._items.get(key)
            held = self._claims.get(key)
            if change is None or change.status != "pending":
                raise ChangeBusy(change_id)
            if held and now - held[1] < CLAIM_HOLDS:
                raise ChangeBusy(change_id)
            token = uuid.uuid4().hex
            self._claims[key] = (token, now)
            return token

    def release(self, project_id: str, change_id: str, claimed: str) -> None:
        with self._lock:
            if self._claims.get((project_id, change_id), ("",))[0] == claimed:
                del self._claims[(project_id, change_id)]

    def put(self, change: ChangeSet, claimed: str | None = None) -> None:
        if change.superseded is not None:
            if self._knowledge is None or claimed is None or change.status != "discarded":
                raise ChangeBusy(change.id)
            with self._knowledge.source_epoch.lock, self._lock:
                key = change.project_id, change.id
                if (
                    self._claims.get(key, ("",))[0] != claimed
                    or self._knowledge.pointer(change.project_id)
                    != change.superseded["knowledge_version"]
                ):
                    raise ChangeBusy(change.id)
                self._items[key] = change
                del self._claims[key]
            return
        if change.rejection is not None:
            decision = change.rejection
            if (
                self._knowledge is None
                or claimed is None
                or change.status != "discarded"
                or decision.project_id != change.project_id
                or decision.change_id != change.id
                or decision.key != change.review_key
                or decision.scope != change.review_scope
            ):
                raise ChangeBusy(change.id)
            with self._knowledge.source_epoch.lock, self._lock:
                if (
                    self._claims.get((change.project_id, change.id), ("",))[0] != claimed
                    or (self._knowledge.pointer(change.project_id) or 0)
                    != decision.knowledge_version
                    or self._knowledge.source_revision(change.project_id)
                    != decision.source_revision
                ):
                    raise ChangeBusy(change.id)
                self._items[(change.project_id, change.id)] = change
                del self._claims[(change.project_id, change.id)]
                self._rejections[
                    (change.project_id, rejection_key(decision.scope, decision.key))
                ] = decision
            return
        if claimed is not None:
            with self._lock:
                key = (change.project_id, change.id)
                if self._claims.get(key, ("",))[0] != claimed:
                    raise ChangeBusy(change.id)
                del self._claims[key]
                self._items[key] = change
                return
        self._items[(change.project_id, change.id)] = change

    def get(self, project_id: str, change_id: str) -> ChangeSet | None:
        return self._items.get((project_id, change_id))

    def get_many(self, project_id, ids):
        with self._lock:
            return {
                id: value
                for id in set(ids)
                if (value := self._items.get((project_id, id))) is not None
            }

    def _newest_first(self, project_id: str) -> builtins.list[ChangeSet]:
        mine = [c for (p, _), c in self._items.items() if p == project_id]
        return sorted(mine, key=lambda c: c.id, reverse=True)

    def history(
        self, project_id: str, limit: int, before: str | None = None
    ) -> tuple[builtins.list[ChangeSet], str | None]:
        older = [c for c in self._newest_first(project_id) if before is None or c.id < before]
        page = older[:limit]
        return page, (page[-1].id if len(older) > limit else None)

    def pending(self, project_id: str) -> builtins.list[ChangeSet]:
        return [c for c in self._newest_first(project_id) if c.status == "pending"]

    def pending_by(self, project_id: str, author: str) -> builtins.list[ChangeSet]:
        return [c for c in self.pending(project_id) if c.author == author]


def pending_key(project_id: str, author: str, change_id: str) -> dict[str, str]:
    """A pending change set's entry in GSI1, beside the USER# entries a person's projects
    are listed by (repository.py): the project's pending sets under PENDING#{project},
    a person's among them by AUTHOR#{author}#, never a USER# key."""
    return {
        "GSI1PK": f"PENDING#{project_id}",
        "GSI1SK": f"AUTHOR#{author}#CHANGE#{change_id}",
    }
