"""A web site added as a document source: its record (what was asked, where it stands)
and the repository it is kept in, written with its revision checked."""

import builtins
import threading
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field

Phase = Literal[
    # Its pages are being found (robots.txt, sitemaps), no body fetched.
    "previewing",
    # Found: the sections and the estimate wait for a person's choice.
    "previewed",
    # Chosen and confirmed: its pages are being fetched and read, a round at a time.
    "crawling",
    # Read, but more than its caps allow: nothing imported; raise the caps to go on.
    "over_cap",
    # Its folder is the collection's new import, prepared and analyzed by the collection.
    "imported",
    # Its summary is being written from its pages' readings (back to imported after).
    "summarizing",
    "failed",
]


class Caps(BaseModel):
    """The most an import of the site may take: pages fetched, tokens read by a model,
    and dollars, at the per-tier reading's prices."""

    pages: int = Field(default=5000, ge=1, le=5000)
    tokens: int = Field(default=5_000_000, ge=1)
    usd: float = Field(default=200.0, gt=0)


class WebSource(BaseModel):
    id: str
    project_id: str
    start_url: str
    created_at: datetime
    created_by: str
    version: int = 0
    phase: Phase = "previewing"
    run_token: str = ""
    started_at: datetime | None = None
    error: str = ""
    # What was found (the preview's JSON is kept beside it, preview_key).
    preview_key: str = ""
    listed: int = 0
    in_scope: int = 0
    robots_blocked: int = 0
    # What a person chose.
    sections: list[str] = Field(default_factory=list)
    caps: Caps = Field(default_factory=Caps)
    chosen_by: str = ""
    # The crawl: rounds run, pages done of those known.
    round: int = 0
    fetched: int = 0
    known: int = 0
    failed_pages: int = 0
    # What the read pages would cost to read, by tier: {"A": {"pages", "tokens", ...}}.
    measured: dict[str, dict[str, float]] = Field(default_factory=dict)
    measured_usd: float = 0.0
    measured_tokens: int = 0
    # A refresh: only the pages it had fetched again, each asked whether it changed;
    # what did not is not read again. Its pages unchanged, and those in scope it did not
    # have (reported, not imported: a person includes them).
    refresh: bool = False
    unchanged: int = 0
    new_pages: int = 0
    # Its summary (web_summary), once written: the key of its Markdown.
    summary_key: str = ""
    # The collection its pages are imported into, and that import.
    collection_id: str = ""
    import_id: str = ""


class WebSourceChanged(Exception):
    pass


class WebSourceRepository(Protocol):
    def get(self, project: str, id: str) -> WebSource | None: ...
    def list(self, project: str) -> builtins.list[WebSource]: ...
    def put(self, value: WebSource, expected: int | None) -> WebSource: ...


class InMemoryWebSources:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], WebSource] = {}
        self.lock = threading.RLock()

    def get(self, project: str, id: str) -> WebSource | None:
        with self.lock:
            value = self.items.get((project, id))
            return value.model_copy(deep=True) if value else None

    def list(self, project: str) -> builtins.list[WebSource]:
        with self.lock:
            return [v.model_copy(deep=True) for (p, _), v in self.items.items() if p == project]

    def put(self, value: WebSource, expected: int | None) -> WebSource:
        with self.lock:
            key = (value.project_id, value.id)
            before = self.items.get(key)
            if (before.version if before else None) != expected:
                raise WebSourceChanged(value.id)
            saved = value.model_copy(update={"version": (expected or 0) + 1}, deep=True)
            self.items[key] = saved
            return saved.model_copy(deep=True)
