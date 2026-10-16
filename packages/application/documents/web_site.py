"""A web site read as a document source, by code alone (docs/web-sources/STRATEGY.md):

1. `discover`: robots.txt, then the sitemaps it lists and the site's `/sitemap.xml`
   (sitemap indexes followed), each page kept when it is on the start URL's host, under
   its folder (or the sections picked) and allowed by robots.txt. A site with no sitemap
   in scope is crawled by its links instead, from the start URL.
2. `preview` (core.web.preview): the sections, their page counts and lastmod ranges, the
   estimate, before a page body is fetched.
3. `crawl`: each page fetched (the fetcher paces and guards) and read
   (core.web.page); a page sending the browser on (an alias), a redirect and a canonical
   URL all lead to the page they name, fetched once.
4. `assemble`: duplicates (one URL a content: canonical, then the same body; near
   duplicates reported), tiers (core.web.tiers), the collection folder
   (core.web.collection) and the measurement.

The fetcher is a port; adapters.web.fetcher is the one that reaches the network."""

import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Protocol

from core.web import dedupe, estimate, robots, sitemap
from core.web.collection import Document, folder, merged_menus
from core.web.page import Page, read_page
from core.web.scope import Scope, normal
from core.web.site_rules import DEFAULT_RULES, SiteRule
from core.web.tiers import DEFAULT_RULES as DEFAULT_TIERS
from core.web.tiers import TierRule, signals, tier_of

MAX_SITEMAPS = 500
LINK_DEPTH = 6
SAMPLE_PER_TIER = 6


class Response(Protocol):
    url: str
    final_url: str
    status: int
    headers: dict[str, str]
    body: bytes
    error: str | None
    from_cache: bool

    @property
    def ok(self) -> bool: ...

    def text(self) -> str: ...


class Fetcher(Protocol):
    def get(self, url: str, *, max_bytes: int | None = None) -> Response: ...


@dataclass
class Discovery:
    start_url: str
    scope: Scope
    robots: robots.Robots
    mode: str = "sitemap"
    # The pages in scope, by URL (normal form), with their sitemap lastmod.
    pages: dict[str, str | None] = field(default_factory=dict)
    sitemaps: list[str] = field(default_factory=list)
    sitemap_errors: list[dict[str, str]] = field(default_factory=list)
    listed: int = 0
    left_out: Counter[str] = field(default_factory=Counter)
    robots_blocked: list[str] = field(default_factory=list)
    seconds: float = 0.0


def discover(fetcher: Fetcher, start_url: str, sections: list[str] | None = None) -> Discovery:
    started = time.monotonic()
    scope = Scope.of(start_url, sections)
    said = fetcher.get(scope.origin + "/robots.txt", max_bytes=robots.MAX_BYTES)
    # Unreachable is a server error's case: nothing may be fetched (RFC 9309 §2.3.1.4).
    rules = (
        robots.of_status(said.status, said.text())
        if said.error is None
        else (robots.Robots(disallow_all=True))
    )
    found = Discovery(start_url=start_url, scope=scope, robots=rules)
    queue = [*rules.sitemaps, scope.origin + "/sitemap.xml"]
    queue += [scope.origin + p + "sitemap.xml" for p in scope.prefixes if p != "/"]
    seen: set[str] = set()
    while queue and len(found.sitemaps) < MAX_SITEMAPS:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        response = fetcher.get(url, max_bytes=sitemap.MAX_BYTES)
        if not response.ok:
            found.sitemap_errors.append(
                {"url": url, "error": response.error or f"status {response.status}"}
            )
            continue
        try:
            read = sitemap.parse(response.body)
        except ValueError as error:
            found.sitemap_errors.append({"url": url, "error": str(error)[:200]})
            continue
        found.sitemaps.append(url)
        queue += read.sitemaps
        for entry in read.pages:
            found.listed += 1
            page = normal(entry.loc)
            if page is None:
                found.left_out["malformed"] += 1
                continue
            reason = scope.refusal(page)
            if reason:
                found.left_out[reason] += 1
            elif not rules.allowed(page):
                found.left_out["robots"] += 1
                found.robots_blocked.append(page)
            elif page not in found.pages or (entry.lastmod or "") > (found.pages[page] or ""):
                found.pages[page] = entry.lastmod
    if not found.pages:
        found.mode = "links"
        start = normal(start_url)
        if start and rules.allowed(start):
            found.pages[start] = None
    found.robots_blocked = sorted(set(found.robots_blocked))
    found.seconds = round(time.monotonic() - started, 2)
    return found


@dataclass
class Crawled:
    url: str
    depth: int = 0
    # page: read; alias: only sends on (meta refresh); failed; not_html; outside: its
    # redirect left the scope; robots: its redirect is disallowed.
    kind: str = "page"
    status: int = 0
    final_url: str = ""
    error: str | None = None
    from_cache: bool = False
    html_bytes: int = 0
    page: Page | None = None
    alias_of: str | None = None
    seconds: float = 0.0
    read_seconds: float = 0.0

    @property
    def identity(self) -> str:
        """The URL the content is at: its canonical one (in scope), else where it ended."""
        if self.page and self.page.canonical:
            return self.page.canonical
        return self.final_url or self.url


def _fetch_one(
    fetcher: Fetcher, discovery: Discovery, url: str, depth: int, rules: tuple[SiteRule, ...]
) -> Crawled:
    started = time.monotonic()
    response = fetcher.get(url)
    done = Crawled(url=url, depth=depth, status=response.status, from_cache=response.from_cache)
    done.final_url = normal(response.final_url) or url
    done.html_bytes = len(response.body)
    if response.error or response.status != 200:
        done.kind, done.error = "failed", response.error or f"status {response.status}"
    elif discovery.scope.refusal(done.final_url):
        done.kind, done.error = "outside", f"redirected to {done.final_url}"
    elif not discovery.robots.allowed(done.final_url):
        done.kind = "robots"
    elif "html" not in response.headers.get("content-type", "text/html").lower():
        done.kind, done.error = "not_html", response.headers.get("content-type", "")
    else:
        reading = time.monotonic()
        done.page = read_page(response.text(), done.final_url, rules)
        done.read_seconds = time.monotonic() - reading
        page = done.page
        if page.canonical and discovery.scope.refusal(page.canonical):
            page.canonical = None
        if page.refresh and page.refresh != done.final_url and len(page.markdown) < 300:
            done.kind, done.alias_of = "alias", page.refresh
    done.seconds = time.monotonic() - started
    return done


def crawl(
    fetcher: Fetcher,
    discovery: Discovery,
    *,
    workers: int = 4,
    max_pages: int | None = None,
    rules: tuple[SiteRule, ...] = DEFAULT_RULES,
    progress: Callable[[int, int], None] | None = None,
) -> list[Crawled]:
    """Every page in scope fetched and read once, those it leads to as well (an alias's
    target, a redirect's, a canonical URL; in a links crawl, its links to a depth)."""
    frontier = [(url, 0) for url in sorted(discovery.pages)]
    seen = set(discovery.pages)
    done: list[Crawled] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while frontier:
            if max_pages is not None:
                frontier = frontier[: max(0, max_pages - len(done))]
            if not frontier:
                break
            wave = pool.map(lambda item: _fetch_one(fetcher, discovery, *item, rules), frontier)
            total = len(done) + len(frontier)
            frontier = []
            for crawled in wave:
                done.append(crawled)
                if progress:
                    progress(len(done), total)
                # Where a redirect ended was fetched with it: not again.
                seen.add(crawled.final_url)
                leads = [crawled.alias_of]
                if crawled.page:
                    leads.append(crawled.page.canonical)
                    if discovery.mode == "links" and crawled.depth < LINK_DEPTH:
                        leads += crawled.page.links
                for lead in leads:
                    if (
                        lead
                        and lead not in seen
                        and discovery.scope.refusal(lead) is None
                        and discovery.robots.allowed(lead)
                    ):
                        seen.add(lead)
                        frontier.append((lead, crawled.depth + 1))
    return done


# The measurement.


@dataclass
class Assembled:
    files: dict[str, bytes]
    report: dict[str, Any]
    pages: list[dict[str, Any]]
    samples: list[dict[str, Any]]


def _menu_place(page: Page) -> list[str]:
    if page.menu_path:
        return page.menu_path
    return [*page.breadcrumb, page.title] if page.breadcrumb else []


def assemble(
    discovery: Discovery,
    crawled: list[Crawled],
    *,
    tiers: tuple[TierRule, ...] = DEFAULT_TIERS,
    assume: estimate.Assumptions = estimate.DEFAULT,
    seconds: float = 0.0,
) -> Assembled:
    read = [c for c in crawled if c.kind == "page" and c.page is not None]
    # One URL a content: the canonical identity first, then the body.
    by_identity: dict[str, list[Crawled]] = {}
    for c in sorted(read, key=lambda c: (c.identity != c.url, len(c.url), c.url)):
        by_identity.setdefault(c.identity, []).append(c)
    primaries = {identity: group[0] for identity, group in by_identity.items()}
    aliases: dict[str, list[str]] = {
        identity: sorted(
            {c.url for c in group[1:]} | {c.url for c in crawled if c.alias_of == identity}
        )
        for identity, group in by_identity.items()
    }
    # A page a script draws (an API reference) is its specification: two such pages are
    # alike only when their specifications are.
    bodies = {
        identity: "\n".join([c.page.markdown, *c.page.spec_urls])
        for identity, c in primaries.items()
        if c.page
    }
    exact = dedupe.exact_groups(bodies)
    body_duplicate = {key: group[0] for group in exact for key in group[1:]}
    near = dedupe.near_pairs({k: v for k, v in bodies.items() if k not in body_duplicate})
    rows: list[dict[str, Any]] = []
    documents: list[Document] = []
    for identity, c in sorted(primaries.items()):
        page = c.page
        assert page is not None
        s = signals(page.markdown)
        tiered = tier_of(
            identity,
            page.title,
            s,
            api_widget="api_reference_widget" in page.needs_js,
            rules=tiers,
        )
        lastmod = page.lastmod or discovery.pages.get(c.url) or discovery.pages.get(identity)
        row = {
            "url": identity,
            "fetched_as": c.url,
            "title": page.title,
            "tier": tiered.tier,
            "tier_reason": tiered.reason,
            "chars": s.chars,
            "tokens": estimate.tokens(s.chars),
            "html_bytes": c.html_bytes,
            "ratios": s.ratios(),
            "rule": page.rule,
            "lastmod": lastmod,
            "menu_path": _menu_place(page),
            "needs_js": page.needs_js,
            "spec_urls": page.spec_urls,
            "embeds": page.embeds,
            "duplicate_of": body_duplicate.get(identity),
            "aliases": aliases.get(identity, []),
        }
        rows.append(row)
        if tiered.tier != "E" and identity not in body_duplicate:
            also = aliases.get(identity, []) + [
                k for k, v in body_duplicate.items() if v == identity
            ]
            documents.append(
                Document(
                    url=identity,
                    title=page.title,
                    markdown=page.markdown,
                    tier=tiered.tier,
                    lastmod=lastmod,
                    menu_path=_menu_place(page),
                    breadcrumb=page.breadcrumb,
                    aliases=sorted(also),
                )
            )
    menus = merged_menus([c.page.menu for c in primaries.values() if c.page])
    prefix = discovery.scope.prefixes[0] if len(discovery.scope.prefixes) == 1 else "/"
    files = folder(documents, menus, prefix=prefix)
    report = _report(discovery, crawled, rows, exact, near, documents, assume, seconds)
    samples = _samples(rows, primaries)
    return Assembled(files=files, report=report, pages=rows, samples=samples)


def _report(
    discovery: Discovery,
    crawled: list[Crawled],
    rows: list[dict[str, Any]],
    exact: list[list[str]],
    near: list[dedupe.Near],
    documents: list[Document],
    assume: estimate.Assumptions,
    seconds: float,
) -> dict[str, Any]:
    kinds = Counter(c.kind for c in crawled)
    failures = Counter(
        (c.error or "").split(":")[0]
        if c.error and c.error.startswith(("refused", "failed"))
        else (c.error or c.kind)
        for c in crawled
        if c.kind in {"failed", "outside", "not_html"}
    )
    tier_rows: dict[str, dict[str, Any]] = {}
    for row in rows:
        t = tier_rows.setdefault(row["tier"], {"pages": 0, "tokens": 0, "reasons": Counter()})
        t["pages"] += 1
        t["tokens"] += row["tokens"]
        t["reasons"][row["tier_reason"]] += 1
    unique = [r for r in rows if not r["duplicate_of"]]
    costs = estimate.costs([(r["tier"], r["chars"]) for r in unique], assume)
    linked = {
        link
        for c in crawled
        if c.page
        for link in c.page.links
        if discovery.scope.refusal(link) is None and discovery.robots.allowed(link)
    }
    known = {c.url for c in crawled} | {c.final_url for c in crawled} | set(discovery.pages)
    # A link without its trailing slash is the page with it (the server redirects).
    unlisted = sorted(u for u in linked - known if u + "/" not in known)
    js = [r for r in rows if r["needs_js"]]
    return {
        "start_url": discovery.start_url,
        "scope": {"origin": discovery.scope.origin, "prefixes": list(discovery.scope.prefixes)},
        "mode": discovery.mode,
        "discovery": {
            "sitemaps_read": len(discovery.sitemaps),
            "sitemap_errors": discovery.sitemap_errors,
            "listed": discovery.listed,
            "in_scope": len(discovery.pages),
            "left_out": dict(discovery.left_out),
            "robots_blocked": len(discovery.robots_blocked),
            "robots_blocked_sample": discovery.robots_blocked[:20],
            "seconds": discovery.seconds,
        },
        "fetch": {
            "requested": len(crawled),
            "by_kind": dict(kinds),
            "fetched_ok": sum(1 for c in crawled if c.status == 200),
            "from_cache": sum(1 for c in crawled if c.from_cache),
            "failed": dict(failures),
            "failed_sample": [
                {"url": c.url, "error": c.error}
                for c in crawled
                if c.kind in {"failed", "outside", "not_html"}
            ][:30],
            "linked_in_scope_not_listed": len(unlisted),
            "linked_not_listed_sample": unlisted[:30],
        },
        "content": {
            "pages_read": len(rows),
            "unique_pages": len(unique),
            "documents": len(documents),
            "html_bytes": sum(r["html_bytes"] for r in rows),
            "markdown_chars": sum(r["chars"] for r in rows),
            "markdown_chars_unique": sum(r["chars"] for r in unique),
            "tokens_unique": sum(r["tokens"] for r in unique),
            "tokens_per_page": estimate.percentiles([r["tokens"] for r in unique]),
            "rules": dict(Counter(r["rule"] for r in rows)),
        },
        "tiers": {
            tier: {"pages": v["pages"], "tokens": v["tokens"], "reasons": dict(v["reasons"])}
            for tier, v in sorted(tier_rows.items())
        },
        "duplicates": {
            "aliases": sum(len(r["aliases"]) for r in rows),
            "exact_groups": len(exact),
            "exact_pages": sum(len(g) - 1 for g in exact),
            "exact_sample": exact[:20],
            "near_pairs": len(near),
            "near_groups": len(dedupe.clusters(near)),
            "near_sample": [vars(p) for p in near[:30]],
        },
        "needs_js": {
            "pages": len(js),
            "by_reason": dict(Counter(reason for r in js for reason in r["needs_js"])),
            "list": [
                {"url": r["url"], "reasons": r["needs_js"], "spec_urls": r["spec_urls"]} for r in js
            ],
        },
        "embeds": {
            "pages": sum(1 for r in rows if r["embeds"]),
            "frames": sum(len(r["embeds"]) for r in rows),
            "sample": [{"url": r["url"], "embeds": r["embeds"]} for r in rows if r["embeds"]][:20],
        },
        "cost": {
            "assumptions": estimate.assumptions_said(assume),
            "scenarios": [vars(c) for c in costs],
        },
        "seconds": round(seconds, 1),
        "read_seconds": round(sum(c.read_seconds for c in crawled), 1),
    }


def _samples(rows: list[dict[str, Any]], primaries: dict[str, Crawled]) -> list[dict[str, Any]]:
    """A stratified sample for a person to check: up to SAMPLE_PER_TIER pages a tier,
    spread over their lengths (shortest to longest), the rest from the largest tiers."""
    by_tier: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if not row["duplicate_of"]:
            by_tier.setdefault(row["tier"], []).append(row)
    wanted = SAMPLE_PER_TIER * 5
    picked: list[dict[str, Any]] = []
    shares = {t: min(len(v), SAMPLE_PER_TIER) for t, v in by_tier.items()}
    spare = wanted - sum(shares.values())
    for tier in sorted(by_tier, key=lambda t: -len(by_tier[t])):
        extra = min(spare, len(by_tier[tier]) - shares[tier])
        shares[tier] += extra
        spare -= extra
    for tier, members in sorted(by_tier.items()):
        ordered = sorted(members, key=lambda r: (r["chars"], r["url"]))
        count = shares[tier]
        step = len(ordered) / count if count else 0
        for i in range(count):
            row = ordered[int(i * step + step / 2)] if count < len(ordered) else ordered[i]
            page = primaries[row["url"]].page
            assert page is not None
            picked.append({**row, "content_html": page.content_html, "markdown": page.markdown})
    return picked
