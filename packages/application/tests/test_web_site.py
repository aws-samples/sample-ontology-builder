"""A web site read as a document source end to end over a fake fetcher: robots.txt and
sitemaps (an index among them) find the pages, scope and robots leave some out, aliases,
redirects, canonical URLs and identical bodies are read once, a site with no sitemap is
crawled by its links, and the folder written is one the collection import reads."""

from dataclasses import dataclass, field

from application.documents.web_site import assemble, crawl, discover
from core.documents.bundle import Stored, digest, inspect

ORIGIN = "https://d.example"


@dataclass
class _Response:
    url: str
    final_url: str
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    error: str | None = None
    from_cache: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and 200 <= self.status < 300

    def text(self) -> str:
        return self.body.decode()


class _Site:
    def __init__(self, pages: dict[str, str | bytes], redirects: dict[str, str] | None = None):
        self.pages = pages
        self.redirects = redirects or {}
        self.asked: list[str] = []

    def get(self, url: str, *, max_bytes: int | None = None, validators=None) -> _Response:
        self.asked.append(url)
        final = self.redirects.get(url, url)
        body = self.pages.get(final)
        if body is None:
            return _Response(url, final, 404)
        data = body.encode() if isinstance(body, str) else body
        kind = "application/xml" if final.endswith(".xml") else "text/html"
        return _Response(url, final, 200, {"content-type": kind}, data)


def _page(title: str, body: str, extra_head: str = "") -> str:
    return (
        f"<html><head><title>{title}</title>{extra_head}</head><body>"
        f"<nav><ul><li><a href='/docs/a/'>A</a></li><li><a href='/docs/b/'>B</a></li></ul></nav>"
        f"<main><h1>{title}</h1>{body}</main></body></html>"
    )


WORDS = "<p>" + "Configure the device policy before enrollment starts. " * 8 + "</p>"
GLOSSARY = (
    "<ul>"
    + "".join(
        f"<li><strong>Mode {i}</strong>: the device runs in mode {i} until it is reset.</li>"
        for i in range(5)
    )
    + "</ul>"
)
ROBOTS = f"User-agent: *\nDisallow: /docs/secret/\n\nSitemap: {ORIGIN}/index.xml\n"
INDEX = f"""<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<sitemap><loc>{ORIGIN}/docs/sitemap.xml</loc></sitemap></sitemapindex>"""
URLSET = f"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>{ORIGIN}/docs/a/</loc><lastmod>2026-01-01</lastmod></url>
<url><loc>{ORIGIN}/docs/b/</loc><lastmod>2026-02-01</lastmod></url>
<url><loc>{ORIGIN}/docs/b-copy/</loc></url>
<url><loc>{ORIGIN}/docs/old/</loc></url>
<url><loc>{ORIGIN}/docs/moved</loc></url>
<url><loc>{ORIGIN}/docs/secret/x/</loc></url>
<url><loc>{ORIGIN}/docs/search/</loc></url>
<url><loc>{ORIGIN}/docs/release-notes/</loc></url>
<url><loc>{ORIGIN}/blog/post/</loc></url>
<url><loc>https://other.example/docs/a/</loc></url>
</urlset>"""


def _site() -> _Site:
    return _Site(
        {
            f"{ORIGIN}/robots.txt": ROBOTS,
            f"{ORIGIN}/index.xml": INDEX,
            f"{ORIGIN}/docs/sitemap.xml": URLSET,
            # A glossary by its structure (terms each with what it is): tier A.
            f"{ORIGIN}/docs/a/": _page("Device policy overview", WORDS + GLOSSARY),
            # A search page: no prose of its own once read (tier E), whatever its path says.
            f"{ORIGIN}/docs/search/": _page("Search", "<form><input type='search'></form>"),
            f"{ORIGIN}/docs/b/": _page("Enroll devices", WORDS.replace("policy", "profile")),
            f"{ORIGIN}/docs/b-copy/": _page(
                "Enroll devices again", WORDS.replace("policy", "profile")
            ),
            f"{ORIGIN}/docs/old/": (
                f'<html><head><meta http-equiv="refresh" content="0; url={ORIGIN}/docs/new/">'
                "</head></html>"
            ),
            f"{ORIGIN}/docs/new/": _page(
                "New place",
                WORDS.replace("device", "tablet"),
                f'<link rel="canonical" href="{ORIGIN}/docs/new/">',
            ),
            f"{ORIGIN}/docs/moved/": _page("Moved", WORDS.replace("device", "phone")),
            f"{ORIGIN}/docs/release-notes/": _page(
                "Release notes",
                "".join(
                    f"<p><a href='/docs/release-notes/{i}/'>Release {i}</a></p>" for i in range(20)
                ),
            ),
        },
        redirects={f"{ORIGIN}/docs/moved": f"{ORIGIN}/docs/moved/"},
    )


def test_discovery_reads_robots_and_sitemaps_and_keeps_the_scope():
    site = _site()
    found = discover(site, f"{ORIGIN}/docs/")
    assert found.mode == "sitemap"
    assert found.sitemaps == [f"{ORIGIN}/index.xml", f"{ORIGIN}/docs/sitemap.xml"]
    assert sorted(found.pages) == [
        f"{ORIGIN}/docs/a/",
        f"{ORIGIN}/docs/b-copy/",
        f"{ORIGIN}/docs/b/",
        f"{ORIGIN}/docs/moved",
        f"{ORIGIN}/docs/old/",
        f"{ORIGIN}/docs/release-notes/",
        f"{ORIGIN}/docs/search/",
    ]
    assert found.pages[f"{ORIGIN}/docs/b/"] == "2026-02-01"
    assert dict(found.left_out) == {
        "robots": 1,
        "outside_prefix": 1,
        "other_host": 1,
    }
    assert found.robots_blocked == [f"{ORIGIN}/docs/secret/x/"]
    # No page body was fetched to find them.
    assert not any("/docs/a/" in u for u in site.asked)


def test_each_content_is_read_once_and_the_folder_imports():
    site = _site()
    found = discover(site, f"{ORIGIN}/docs/")
    crawled = crawl(site, found, workers=2)
    kinds = {c.url: c.kind for c in crawled}
    assert kinds[f"{ORIGIN}/docs/old/"] == "alias"
    # The alias's target was fetched though no sitemap listed it.
    assert kinds[f"{ORIGIN}/docs/new/"] == "page"
    # A redirect's target is the page; it is not fetched a second time.
    assert site.asked.count(f"{ORIGIN}/docs/moved/") == 0
    result = assemble(found, crawled)
    rows = {r["url"]: r for r in result.pages}
    assert rows[f"{ORIGIN}/docs/new/"]["aliases"] == [f"{ORIGIN}/docs/old/"]
    assert rows[f"{ORIGIN}/docs/moved/"]["fetched_as"] == f"{ORIGIN}/docs/moved"
    # The same body at two URLs: the first in order is the document.
    assert rows[f"{ORIGIN}/docs/b/"]["duplicate_of"] == f"{ORIGIN}/docs/b-copy/"
    assert rows[f"{ORIGIN}/docs/release-notes/"]["tier"] == "E"
    assert rows[f"{ORIGIN}/docs/search/"]["tier"] == "E"
    assert rows[f"{ORIGIN}/docs/a/"]["tier"] == "A"
    report = result.report
    assert report["duplicates"]["exact_pages"] == 1 and report["duplicates"]["aliases"] == 1
    assert report["content"]["documents"] == 4
    assert report["discovery"]["robots_blocked"] == 1
    assert {s["tier"] for s in result.samples} == {"A", "B", "E"}
    files = result.files
    stored = [Stored(path, len(data), digest(data)) for path, data in files.items()]
    bundle = inspect(stored, files.__getitem__)
    assert sorted(u.path for u in bundle.units) == ["a.md", "b-copy.md", "moved.md", "new.md"]
    [new] = [u for u in bundle.units if u.path == "new.md"]
    assert new.title == "New place" and new.metadata["sourceUrl"] == f"{ORIGIN}/docs/new/"
    assert new.metadata["aliases"] == f"{ORIGIN}/docs/old/"
    [copy] = [u for u in bundle.units if u.path == "b-copy.md"]
    assert copy.metadata["aliases"] == f"{ORIGIN}/docs/b/"
    [a] = [u for u in bundle.units if u.path == "a.md"]
    assert a.metadata["menuPath"] == "A" and a.metadata["lastmod"] == "2026-01-01"


def test_a_site_without_a_sitemap_is_crawled_by_its_links_within_scope():
    site = _Site(
        {
            f"{ORIGIN}/robots.txt": "User-agent: *\nDisallow: /docs/b/\n",
            f"{ORIGIN}/docs/": _page(
                "Home", WORDS + "<a href='/docs/c/'>C</a><a href='/out/'>O</a>"
            ),
            f"{ORIGIN}/docs/a/": _page("A", WORDS.replace("policy", "a")),
            f"{ORIGIN}/docs/c/": _page("C", WORDS.replace("policy", "c")),
        }
    )
    found = discover(site, f"{ORIGIN}/docs/")
    assert found.mode == "links" and list(found.pages) == [f"{ORIGIN}/docs/"]
    crawled = crawl(site, found)
    fetched = sorted(c.url for c in crawled)
    assert fetched == [f"{ORIGIN}/docs/", f"{ORIGIN}/docs/a/", f"{ORIGIN}/docs/c/"]
    assert f"{ORIGIN}/out/" not in site.asked and f"{ORIGIN}/docs/b/" not in site.asked


def test_the_page_cap_stops_the_crawl():
    site = _site()
    found = discover(site, f"{ORIGIN}/docs/")
    assert len(crawl(site, found, max_pages=2)) == 2


def test_an_unreachable_robots_txt_disallows_everything():
    site = _Site({})
    site.get = lambda url, max_bytes=None: _Response(url, url, 0, error="failed: timeout")  # type: ignore[method-assign]
    found = discover(site, f"{ORIGIN}/docs/")
    assert found.pages == {} and found.robots.disallow_all


def test_a_crawl_in_rounds_reads_what_one_crawl_reads():
    from application.documents.web_site import (
        Frontier,
        crawl_round,
        crawled_from,
        crawled_said,
        discovery_from,
        discovery_said,
    )

    site = _site()
    found = discover(site, f"{ORIGIN}/docs/")
    kept = discovery_said(found)
    frontier, done = Frontier.of(found), []
    while frontier.waiting:
        # Each round from what the last kept: the discovery, the frontier, the pages.
        again = discovery_from(kept)
        frontier = Frontier.from_said(frontier.said())
        batch = crawl_round(site, again, frontier, done=len(done), deadline=0.0)
        assert batch == []  # past its deadline a round starts nothing
        frontier.waiting = frontier.waiting  # still all there
        batch = crawl_round(site, again, frontier, done=len(done))
        done += [crawled_from(crawled_said(c)) for c in batch]
    whole = crawl(_site(), discover(_site(), f"{ORIGIN}/docs/"))
    assert sorted(c.url for c in done) == sorted(c.url for c in whole)
    assert assemble(found, done).report["content"] == assemble(found, whole).report["content"]
    assert all(c.etag == "" and c.body_sha256 for c in done if c.kind == "page")
