"""A web site added as a document source, end to end (docs/engineering/web-sources.md).

1. `create` (the API): the start URL checked (the fetcher's guard: http(s), a public
   address) and recorded; its preview runs in the worker.
2. `preview` (the worker): its pages found, no body fetched (application.documents.
   web_site.discover); the sections, their counts and lastmod ranges, and the estimate
   kept beside the record.
3. `start` (the API): the sections a person chose, and the caps; refused when the
   chosen pages are more than the page cap.
4. `crawl` (the worker, a round a run, as long as a run may last): its pages fetched and
   read, each round's pages kept, the frontier kept between rounds.
5. `assemble` (the worker): duplicates, tiers and the folder; what reading it would cost
   (each tier by its model, C and D by code) held to the caps (over them: nothing is
   imported, the record says by how much; raise the caps to go on); then the folder is
   the collection's new import (Collections.import_files), prepared, confirmed (`confirm`)
   and analyzed by the collection as a folder a person uploaded.

Everything a round fetched is kept under the record's prefix, so a failure loses no page
fetched before it, and over the caps nothing is fetched again.
"""

import gzip
import hashlib
import json
import time
import uuid
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from application.analysis.deadlines import WEB_ROUND_SECONDS, WEB_ROUNDS
from application.documents.collections import Collections
from application.documents.document_store import DocumentFiles, load_analysis
from application.documents.web_site import (
    Crawled,
    Fetcher,
    Frontier,
    assemble,
    crawl_round,
    crawled_from,
    crawled_said,
    discover,
    discovery_from,
    discovery_said,
)
from application.documents.web_store import (
    Caps,
    WebSource,
    WebSourceChanged,
    WebSourceRepository,
)
from application.documents.web_summary import (
    SitePage,
    markdown,
    section_key,
    summarize_section,
    summarize_site,
)
from core.documents.bundle import MAX_FILES
from core.documents.overview import Invoke
from core.web import estimate, preview
from core.web.scope import Scope
from core.web.site_rules import DEFAULT_RULES, SiteRule
from core.web.tiers import DEFAULT_RULES as DEFAULT_TIERS
from core.web.tiers import TierRule

# How long one crawl round fetches, and the rounds a crawl may take (the state machine's
# loop is bounded by them: application.analysis.deadlines).
ROUND_SECONDS = WEB_ROUND_SECONDS
ROUNDS = WEB_ROUNDS
# Requests in flight, a second to the site.
WORKERS = 4
PER_SECOND = 3.0


def tier_readings(model_id: str, tier_models: dict[str, str]) -> dict[str, str | None]:
    """Each tier's model as the document pipeline reads it (its model, a tier's own
    model in its place), C and D by code."""
    return {
        "A": tier_models.get("A", model_id),
        "B": tier_models.get("B", model_id),
        "C": None,
        "D": None,
    }


def source_prefix(project: str, id: str) -> str:
    return f"projects/{project}/web-sources/{id}"


def configured_scenario(tier_models: dict[str, str | None]) -> estimate.Scenario:
    """The estimate of the reading as configured: each model tier at full depth by its
    model (the same reading, read_segment), C, D and E by code."""
    return estimate.Scenario(
        "configured",
        {
            tier: estimate.Reading(model, estimate.depth_of(model))
            if model
            else estimate.Reading(None)
            for tier, model in tier_models.items()
        },
    )


def round_said(batch: list[Crawled]) -> dict[str, Any]:
    """A round's pages as kept: each page's sidebar menu once (a site shows the same one
    on every page of a section: kept by its hash), its links not at all (they led the
    crawl already)."""
    menus: dict[str, Any] = {}
    pages = []
    for crawled in batch:
        said = crawled_said(crawled)
        page = said["page"]
        if page:
            menu = json.dumps(page["menu"], sort_keys=True)
            key = hashlib.sha256(menu.encode()).hexdigest()[:16]
            menus.setdefault(key, page["menu"])
            page["menu"], page["links"] = key, []
        pages.append(said)
    return {"menus": menus, "pages": pages}


def rounds_from(said: dict[str, Any]) -> list[Crawled]:
    menus = said["menus"]
    pages = []
    for page in said["pages"]:
        if page["page"]:
            page["page"]["menu"] = menus[page["page"]["menu"]]
        pages.append(crawled_from(page))
    return pages


class WebSources:
    def __init__(
        self,
        records: WebSourceRepository,
        files: DocumentFiles,
        collections: Collections | None,
        fetcher_for: Callable[[Scope], Fetcher],
        *,
        check_url: Callable[[str], None] = lambda url: None,
        # The model each tier is read by (a Bedrock id, or estimate's short names); None:
        # by code (core.web.structured), E: no document (tier_readings).
        tier_models: dict[str, str | None] | None = None,
        rules: tuple[SiteRule, ...] = DEFAULT_RULES,
        tiers: tuple[TierRule, ...] = DEFAULT_TIERS,
        round_seconds: float = ROUND_SECONDS,
        workers: int = WORKERS,
        # The document overview's call (core.documents.overview.bedrock_overview), which
        # writes the site's summary from its pages' readings; and the project's language.
        overview: Invoke | None = None,
        language_of: Callable[[str], str] = lambda project: "ko",
    ) -> None:
        self.records, self.files, self.collections = records, files, collections
        self._summary_data = lru_cache(maxsize=16)(self._read_summary_data)
        self.fetcher_for, self.check_url = fetcher_for, check_url
        self.tier_models = tier_models or {"A": "sonnet", "B": "sonnet", "C": None, "D": None}
        self.rules, self.tiers = rules, tiers
        self.round_seconds, self.workers = round_seconds, workers
        self.overview, self.language_of = overview, language_of

    # The record.

    def get(self, project: str, id: str) -> WebSource:
        found = self.records.get(project, id)
        if found is None:
            raise LookupError("Web source not found")
        return found

    def _current(self, event: dict[str, Any], phase: str) -> WebSource:
        found = self.get(event["project_id"], event["web_source_id"])
        if event.get("token") != found.run_token or found.phase != phase:
            raise WebSourceChanged("Web source is no longer at this step")
        return found

    def _put(self, value: WebSource, **update: Any) -> WebSource:
        return self.records.put(value.model_copy(update=update), value.version)

    def view(self, project: str, id: str, *, details: bool = True) -> dict[str, Any]:
        """The record, its preview (once found) and its measurement (once read)."""
        found = self.get(project, id)
        said: dict[str, Any] = {"source": found.model_dump(mode="json")}
        for name in ("preview", "report"):
            if not details and (name == "report" or found.phase not in {"previewed", "failed"}):
                said[name] = None
                continue
            try:
                said[name] = json.loads(
                    self.files.get_json(f"{source_prefix(project, id)}/{name}.json")
                )
            except Exception:
                said[name] = None
        # Why its import stopped reading (its dollar cap reached), for a refresh to go on.
        said["stopped"] = ""
        if self.collections is not None and found.import_id:
            with suppress(LookupError):
                said["stopped"] = self.collections.imported(project, found.import_id).stopped
        return said

    # The API's steps.

    def create(self, project: str, start_url: str, user: str) -> WebSource:
        scope = Scope.of(start_url)
        self.check_url(start_url)
        now = datetime.now(UTC)
        return self.records.put(
            WebSource(
                id="web-" + uuid.uuid4().hex[:20],
                project_id=project,
                start_url=scope.origin + scope.prefixes[0],
                created_at=now,
                created_by=user,
                run_token=uuid.uuid4().hex,
                started_at=now,
            ),
            None,
        )

    def start(
        self, project: str, id: str, version: int, sections: list[str], caps: Caps, user: str
    ) -> WebSource:
        found = self.get(project, id)
        if found.version != version or found.phase not in {"previewed", "failed", "over_cap"}:
            raise WebSourceChanged("Web source changed before it was started")
        said = self.view(project, id)["preview"]
        if said is None:
            raise ValueError("The site's pages have not been found yet")
        counts = {s["name"]: s["pages"] for s in said["sections"]["children"]}
        unknown = sorted(set(sections) - set(counts))
        if unknown:
            raise ValueError(f"Not a section of the site: {', '.join(unknown)}")
        pages = sum(counts[s] for s in sections) if sections else said["sections"]["pages"]
        most = min(caps.pages, MAX_FILES)
        if pages > most:
            raise ValueError(
                f"The sections chosen have {pages} pages, more than the cap of {most}: "
                "choose fewer sections or raise the page cap."
            )
        return self._put(
            found,
            phase="crawling",
            sections=sorted(sections),
            caps=caps,
            chosen_by=user,
            run_token=uuid.uuid4().hex,
            started_at=datetime.now(UTC),
            round=0,
            fetched=0,
            known=pages,
            failed_pages=0,
            error="",
        )

    def refresh(
        self, project: str, id: str, version: int, user: str, caps: Caps | None = None
    ) -> WebSource:
        """An imported source fetched again: only the pages it has, each asked whether
        it changed (its ETag, Last-Modified, then its body's hash), new pages in scope
        reported, not imported. Its folder is the collection's next import: a page
        unchanged is the same file, so its document is not read again; one its last
        import did not read (its dollar cap reached, `stopped`) is read now, under
        `caps` when given."""
        found = self.get(project, id)
        if found.version != version or found.phase != "imported":
            raise WebSourceChanged("Only an imported web source is fetched again")
        if self.collections is not None and found.collection_id:
            head = self.collections.head(project, found.collection_id)
            if head.pending_import:
                current = self.collections.imported(project, head.pending_import)
                if current.phase in {"uploaded", "preparing", "ready", "analyzing"}:
                    raise WebSourceChanged("Its collection's import is not finished yet")
        base = source_prefix(project, id)
        # What it had: every page read so far, kept as the refresh's "before".
        had = self._before(found) | {c.url: c for c in self._rounds(found)}
        self.files.write(
            f"{base}/crawl/before.json.gz",
            gzip.compress(json.dumps(round_said(list(had.values()))).encode()),
            "application/gzip",
        )
        return self._put(
            found,
            phase="crawling",
            caps=caps or found.caps,
            refresh=True,
            chosen_by=user,
            run_token=uuid.uuid4().hex,
            started_at=datetime.now(UTC),
            round=0,
            fetched=0,
            known=len(had),
            unchanged=0,
            new_pages=0,
            failed_pages=0,
            error="",
        )

    def _before(self, found: WebSource) -> dict[str, Crawled]:
        """The pages a refresh compares with (none for a first crawl)."""
        if not found.refresh:
            return {}
        data = gzip.decompress(
            self.files.read(f"{source_prefix(found.project_id, found.id)}/crawl/before.json.gz")
        )
        return {c.url: c for c in rounds_from(json.loads(data))}

    def raise_caps(self, project: str, id: str, version: int, caps: Caps) -> WebSource:
        """An import over its caps, given larger ones: assembled again from the pages
        kept (none fetched again)."""
        found = self.get(project, id)
        if found.version != version or found.phase != "over_cap":
            raise WebSourceChanged("Web source is not waiting on its caps")
        return self._put(found, caps=caps, phase="crawling", run_token=uuid.uuid4().hex)

    # The worker's steps.

    def preview(self, event: dict[str, Any]) -> dict[str, Any]:
        found = self._current(event, "previewing")
        scope = Scope.of(found.start_url)
        found_pages = discover(self.fetcher_for(scope), found.start_url)
        tree = preview.tree(sorted(found_pages.pages.items()), scope.prefixes[0], levels=2)
        key = f"{source_prefix(found.project_id, found.id)}/preview.json"
        self.files.put_json(
            key,
            json.dumps(
                {
                    "mode": found_pages.mode,
                    "sitemaps": found_pages.sitemaps,
                    "sitemap_errors": found_pages.sitemap_errors,
                    "left_out": dict(found_pages.left_out),
                    "robots_blocked": found_pages.robots_blocked[:100],
                    "sections": tree.said(),
                    "estimate": preview.guess(len(found_pages.pages)),
                },
                ensure_ascii=False,
            ),
        )
        self._put(
            found,
            phase="previewed",
            preview_key=key,
            listed=found_pages.listed,
            in_scope=len(found_pages.pages),
            robots_blocked=len(found_pages.robots_blocked),
        )
        return {"done": True}

    def _rounds(self, found: WebSource) -> list[Crawled]:
        base = source_prefix(found.project_id, found.id)
        pages: list[Crawled] = []
        for number in range(found.round):
            data = gzip.decompress(self.files.read(f"{base}/crawl/round-{number:04d}.json.gz"))
            pages += rounds_from(json.loads(data))
        return pages

    def crawl(self, event: dict[str, Any]) -> dict[str, Any]:
        """One round: until the frontier is empty or the round's time is up."""
        found = self._current(event, "crawling")
        started = time.monotonic()
        base = source_prefix(found.project_id, found.id)
        scope = Scope.of(found.start_url, found.sections or None)
        fetcher = self.fetcher_for(scope)
        before = self._before(found)
        if found.round == 0:
            discovery = discover(fetcher, found.start_url, found.sections or None)
            frontier = Frontier.of(discovery, set(before) if found.refresh else None)
            self.files.put_json(
                f"{base}/crawl/discovery.json", json.dumps(discovery_said(discovery))
            )
        else:
            discovery = discovery_from(
                json.loads(self.files.get_json(f"{base}/crawl/discovery.json"))
            )
            frontier = Frontier.from_said(
                json.loads(self.files.get_json(f"{base}/crawl/frontier.json"))
            )
        batch = crawl_round(
            fetcher,
            discovery,
            frontier,
            done=found.fetched,
            workers=self.workers,
            max_pages=found.caps.pages,
            rules=self.rules,
            deadline=started + self.round_seconds,
            before=before,
        )
        self.files.write(
            f"{base}/crawl/round-{found.round:04d}.json.gz",
            gzip.compress(json.dumps(round_said(batch)).encode()),
            "application/gzip",
        )
        self.files.put_json(f"{base}/crawl/frontier.json", json.dumps(frontier.said()))
        found = self._current(event, "crawling")
        fetched = found.fetched + len(batch)
        self._put(
            found,
            round=found.round + 1,
            fetched=fetched,
            known=fetched + len(frontier.waiting),
            failed_pages=found.failed_pages + sum(1 for c in batch if c.kind == "failed"),
            unchanged=found.unchanged + sum(1 for c in batch if c.from_cache),
            new_pages=len(frontier.new),
        )
        return {"continue": bool(frontier.waiting), "round": found.round + 1}

    def measured(
        self, report: dict[str, Any], pages: list[dict[str, Any]], refresh: bool = False
    ) -> dict[str, Any]:
        """What reading the pages costs as configured: by tier, and in all (a refresh's,
        its changed pages alone: an unchanged one is not read again)."""
        unique = [
            (p["tier"], p["chars"])
            for p in pages
            if not p["duplicate_of"] and p["tier"] != "E" and not (refresh and p["unchanged"])
        ]
        cost = estimate.cost(unique, configured_scenario(self.tier_models))
        model_tokens = sum(
            estimate.tokens(chars) for tier, chars in unique if self.tier_models.get(tier)
        )
        return {"cost": vars(cost), "model_tokens": model_tokens}

    def assemble(self, event: dict[str, Any]) -> dict[str, Any]:
        found = self._current(event, "crawling")
        started = time.monotonic()
        base = source_prefix(found.project_id, found.id)
        discovery = discovery_from(json.loads(self.files.get_json(f"{base}/crawl/discovery.json")))
        result = assemble(discovery, self._rounds(found), tiers=self.tiers)
        if found.refresh:
            frontier = Frontier.from_said(
                json.loads(self.files.get_json(f"{base}/crawl/frontier.json"))
            )
            counted = Counter(c.unchanged_by for c in self._rounds(found))
            result.report["refresh"] = {
                "unchanged": found.unchanged,
                "unchanged_by": {k or "changed": v for k, v in counted.items()},
                "fetched_again": found.fetched - found.unchanged,
                "new_pages": sorted(frontier.new),
            }
        spent = self.measured(result.report, result.pages, found.refresh)
        result.report["configured"] = spent
        result.report["seconds"] = round(time.monotonic() - started, 1)
        self.files.put_json(
            f"{base}/report.json", json.dumps(result.report, ensure_ascii=False, default=str)
        )
        cost = spent["cost"]
        measured = {
            tier: {"pages": row["pages"], "calls": row["calls"], "usd": row["dollars"]}
            for tier, row in cost["by_tier"].items()
        }
        over = []
        if spent["model_tokens"] > found.caps.tokens:
            over.append(f"tokens {spent['model_tokens']} > {found.caps.tokens}")
        if cost["dollars"] > found.caps.usd:
            over.append(f"${cost['dollars']} > ${found.caps.usd}")
        update = {
            "measured": measured,
            "measured_usd": cost["dollars"],
            "measured_tokens": spent["model_tokens"],
        }
        if over:
            self._put(found, phase="over_cap", error="; ".join(over), **update)
            return {"imported": False}
        if self.collections is None:
            raise RuntimeError("WebSources: no collections assembled")
        documents = [k for k in result.files if k.endswith(".md")]
        if not documents:
            raise ValueError("No page of the site was read as a document")
        item = self.collections.import_files(
            found.project_id,
            urlsplit(found.start_url).netloc,
            found.chosen_by or found.created_by,
            result.files,
            origin="web",
            collection_id=found.collection_id,
            # Its caps hold while its pages are read too, not only at its estimate.
            budget_usd=found.caps.usd,
        )
        self._put(
            found,
            phase="imported",
            collection_id=item.collection_id,
            import_id=item.id,
            **update,
        )
        return {"imported": True, "import_id": item.id, "token": item.run_token}

    def confirm(self, event: dict[str, Any]) -> dict[str, Any]:
        """The import, prepared, confirmed for analysis: a person confirmed it when they
        started the source (its sections and caps)."""
        if self.collections is None:
            raise RuntimeError("WebSources: no collections assembled")
        item = self.collections.imported(event["project_id"], event["import_id"])
        item = self.collections.confirm(item.project_id, item.id, item.version, [])
        return {"import_id": item.id, "token": item.run_token}

    # The site's summary.

    def ask_summary(self, project: str, id: str, version: int) -> WebSource:
        """An imported source's summary, written in the worker from its pages' readings
        once its collection has published them."""
        found = self.get(project, id)
        if found.version != version or found.phase != "imported":
            raise WebSourceChanged("Only an imported web source is summarized")
        if self.collections is None or not found.collection_id:
            raise ValueError("The source has no collection yet")
        head = self.collections.head(project, found.collection_id)
        if not head.document_ids:
            raise ValueError("Its collection has published no document yet")
        return self._put(found, phase="summarizing", run_token=uuid.uuid4().hex)

    def _site_pages(self, found: WebSource) -> list[SitePage]:
        """Each published page's reading: its summary and statements (no page read)."""
        assert self.collections is not None
        head = self.collections.head(found.project_id, found.collection_id)
        prefix = urlsplit(found.start_url).path

        def one(id: str) -> SitePage | None:
            document = self.collections.documents.get(found.project_id, id)
            if document is None or not document.source or not document.analysis_version:
                return None
            analysis = load_analysis(self.files, found.project_id, id, document.analysis_version)
            if analysis is None:
                return None
            url = document.source.metadata.get("sourceUrl", "")
            path = urlsplit(url).path
            path = path[len(prefix) :] if path.startswith(prefix) else path.lstrip("/")
            section = "/".join([p for p in path.split("/") if p][:2]) or "/"
            return SitePage(
                url=url,
                title=document.source.title,
                section=section,
                summary=analysis.summary,
                statements=[
                    (s.kind, s.term, s.text, s.evidence.quote) for s in analysis.statements
                ],
            )

        with ThreadPoolExecutor(max_workers=16) as pool:
            pages = [p for p in pool.map(one, head.document_ids) if p and p.url]
        return sorted(pages, key=lambda p: p.url)

    def summarize(self, event: dict[str, Any]) -> dict[str, Any]:
        """A round of the summary: its sections, each from its pages' readings, until
        the round's time is up; the site from them once all are."""
        found = self._current(event, "summarizing")
        if self.overview is None:
            raise RuntimeError("WebSources: no overview call assembled")
        started = time.monotonic()
        base = f"{source_prefix(found.project_id, found.id)}/summary"
        language = self.language_of(found.project_id)
        pages = self._site_pages(found)
        by_section: dict[str, list[SitePage]] = {}
        for page in pages:
            by_section.setdefault(page.section, []).append(page)
        done: dict[str, dict[str, Any]] = {}
        for name in by_section:
            try:
                done[name] = json.loads(
                    self.files.get_json(f"{base}/sections/{section_key(name)}.json")
                )
            except Exception:
                continue
        left = [name for name in by_section if name not in done]

        def one(name: str) -> None:
            if time.monotonic() - started > self.round_seconds:
                return
            said = summarize_section(by_section[name], self.overview, language)  # type: ignore[arg-type]
            self.files.put_json(
                f"{base}/sections/{section_key(name)}.json", json.dumps(said, ensure_ascii=False)
            )
            done[name] = said

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(one, left))
        round = int(event.get("round", 0)) + 1
        if len(done) < len(by_section):
            return {"continue": True, "round": round}
        sections = [done[name] for name in sorted(by_section, key=lambda n: -len(by_section[n]))]
        overall = summarize_site(sections, self.overview, language)
        site = urlsplit(found.start_url).netloc
        self.files.put_json(
            f"{base}/summary.json",
            json.dumps(
                {"site": overall, "sections": sections, "pages": len(pages)}, ensure_ascii=False
            ),
        )
        key = f"{base}/summary.md"
        self.files.write(key, markdown(site, overall, sections).encode(), "text/markdown")
        found = self._current(event, "summarizing")
        self._put(found, phase="imported", summary_key=key, error="")
        return {"continue": False, "round": round}

    def summary(self, project: str, id: str) -> str:
        found = self.get(project, id)
        if not found.summary_key:
            raise LookupError("No summary yet")
        return self.files.read(found.summary_key).decode()

    def _read_summary_data(self, project: str, id: str, version: int, key: str) -> dict[str, Any]:
        # Older summaries already contain structured findings. Keep a bounded, versioned
        # read cache so paging never downloads or parses the full markdown again.
        return json.loads(self.files.get_json(key.rsplit("/", 1)[0] + "/summary.json"))

    def summary_page(
        self, project: str, id: str, section: str = "", offset: int = 0, limit: int = 6
    ) -> dict[str, Any]:
        found = self.get(project, id)
        if not found.summary_key:
            raise LookupError("No summary yet")
        data = self._summary_data(project, id, found.version, found.summary_key)
        sections = [
            {
                "id": s["section"],
                "name": s["section"],
                "pages": s["pages"],
                "total": len(s["findings"]),
            }
            for s in data["sections"]
        ]
        selected = next((s for s in data["sections"] if s["section"] == section), None)
        if section and selected is None:
            raise LookupError("No summary section")
        findings = selected["findings"] if selected is not None else data["site"]["findings"]
        return {
            "sections": [{"id": "", "name": "", "total": len(data["site"]["findings"])}, *sections],
            "section": section,
            "offset": offset,
            "total": len(findings),
            "items": findings[offset : offset + limit],
        }

    def fail(self, event: dict[str, Any]) -> None:
        found = self.records.get(event["project_id"], event["web_source_id"])
        if found is None or found.run_token != event.get("token"):
            return
        error = event.get("error")
        said = error if isinstance(error, str) else json.dumps(error, ensure_ascii=False)
        if found.phase == "summarizing":
            # Its summary failed: it stays imported, said why.
            self._put(found, phase="imported", error=said[:1000])
            return
        if found.phase == "imported":
            # A stage of the collection's import failed: the import says so, as one a
            # person uploaded would (the source itself is imported).
            if self.collections is not None and found.import_id:
                item = self.collections.imported(found.project_id, found.import_id)
                self.collections.fail(
                    {
                        "project_id": item.project_id,
                        "import_id": item.id,
                        "token": item.run_token,
                        "error": said[:1000],
                    }
                )
            return
        self._put(found, phase="failed", error=said[:1000])
