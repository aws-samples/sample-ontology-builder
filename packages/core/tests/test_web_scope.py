"""A web source's URLs: their normal form, the scope (host, folder, sections; no search,
login or pagination page), robots.txt as RFC 9309 reads it, and sitemaps."""

import gzip

import pytest

from core.web import robots, sitemap
from core.web.scope import Scope, normal


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("HTTPS://Docs.Example.COM:443/a/b/", "https://docs.example.com/a/b/"),
        ("https://docs.example.com/a/./c/../b/?q=1#top", "https://docs.example.com/a/b/"),
        ("https://docs.example.com", "https://docs.example.com/"),
        ("https://docs.example.com/a/index.html", "https://docs.example.com/a/"),
        ("https://docs.example.com:8443/x", "https://docs.example.com:8443/x"),
        ("https://docs.example.com/%7Euser/a%20b", "https://docs.example.com/~user/a%20b"),
        ("ftp://docs.example.com/a", None),
        ("javascript:alert(1)", None),
        ("https://user:secret@docs.example.com/", None),
        ("mailto:someone@example.com", None),
    ],
)
def test_a_url_s_normal_form(given, expected):
    assert normal(given) == expected


def test_a_relative_link_is_read_against_its_page():
    assert normal("../b/#x", "https://d.example/a/c/") == "https://d.example/a/b/"


def test_the_scope_is_the_start_url_s_host_and_folder():
    scope = Scope.of("https://docs.example.com/guide/start/")
    assert scope.prefixes == ("/guide/start/",)
    assert scope.refusal("https://docs.example.com/guide/start/page/") is None
    assert scope.refusal("https://docs.example.com/guide/start/") is None
    assert scope.refusal("https://docs.example.com/guide/other/") == "outside_prefix"
    assert scope.refusal("https://other.example.com/guide/start/a/") == "other_host"
    assert scope.refusal("http://docs.example.com/guide/start/a/") == "other_host"
    # A file's folder is its scope.
    assert Scope.of("https://docs.example.com/guide/start.html").prefixes == ("/guide/",)


def test_sections_narrow_the_scope_to_folders_under_the_start():
    scope = Scope.of("https://docs.example.com/", ["admin", "/dev/"])
    assert scope.prefixes == ("/admin/", "/dev/")
    assert scope.refusal("https://docs.example.com/admin/a/") is None
    assert scope.refusal("https://docs.example.com/dev/") is None
    assert scope.refusal("https://docs.example.com/partner/a/") == "outside_prefix"
    with pytest.raises(ValueError):
        Scope.of("https://docs.example.com/", [" ", "/"])


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        # A path's words decide nothing (audit C3): what a search, sign-in or listing
        # page holds once read does (core.web.tiers, tier E).
        ("/search/", None),
        ("/a/login/", None),
        ("/blog/page/3/", None),
        ("/a/logo.png", "not_a_page"),
        ("/a/spec.yaml", "not_a_page"),
        # A word inside a page's name is not the page kind.
        ("/a/search-devices/", None),
        ("/kbas/kba-12-login-popup-missing/", None),
    ],
)
def test_files_are_not_pages_and_a_path_s_words_decide_nothing(path, reason):
    assert Scope.of("https://d.example/").refusal("https://d.example" + path) == reason


ROBOTS = """
User-agent: *
Disallow: /private/
Disallow: /*?
Disallow: /*.pdf$
Allow: /private/open/
Crawl-delay: 2

User-agent: OtherBot
Disallow: /

Sitemap: https://d.example/a/sitemap.xml
Sitemap: https://d.example/b/sitemap.xml
"""


def test_robots_longest_rule_decides_with_wildcards_and_end_anchors():
    rules = robots.parse(ROBOTS)
    assert rules.allowed("https://d.example/guide/")
    assert not rules.allowed("https://d.example/private/x/")
    assert rules.allowed("https://d.example/private/open/x/")
    assert not rules.allowed("https://d.example/list?page=2")
    assert not rules.allowed("https://d.example/files/a.pdf")
    assert rules.allowed("https://d.example/files/a.pdf.html")
    assert rules.sitemaps == ["https://d.example/a/sitemap.xml", "https://d.example/b/sitemap.xml"]
    assert rules.crawl_delay == 2.0


def test_robots_a_group_naming_us_replaces_the_star_group():
    rules = robots.parse("User-agent: *\nDisallow: /\n\nUser-agent: Knoria\nDisallow: /x/\n")
    assert rules.allowed("https://d.example/a/")
    assert not rules.allowed("https://d.example/x/a")
    # Another bot's group is not ours.
    assert robots.parse(ROBOTS).allowed("https://d.example/")


def test_robots_an_equal_length_allow_wins_and_an_empty_disallow_allows():
    tie = robots.parse("User-agent: *\nDisallow: /a\nAllow: /a\n")
    assert tie.allowed("https://d.example/a")
    assert robots.parse("User-agent: *\nDisallow:\n").allowed("https://d.example/a")


def test_robots_missing_allows_everything_and_unreachable_nothing():
    assert robots.of_status(404, "").allowed("https://d.example/a")
    assert not robots.of_status(503, "").allowed("https://d.example/a")
    assert not robots.of_status(500, "").allowed("https://d.example/")


URLSET = b"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc> https://d.example/a/ </loc><lastmod>2026-01-02</lastmod></url>
  <url><loc>https://d.example/b/</loc></url>
  <url><lastmod>2026-01-02</lastmod></url>
</urlset>"""


def test_a_sitemap_lists_its_pages_with_their_lastmod():
    read = sitemap.parse(URLSET)
    assert read.pages == [
        sitemap.Entry("https://d.example/a/", "2026-01-02"),
        sitemap.Entry("https://d.example/b/", None),
    ]
    assert read.sitemaps == []


def test_a_sitemap_index_lists_sitemaps_and_gzip_is_opened():
    index = b"""<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <sitemap><loc>https://d.example/a/sitemap.xml</loc></sitemap>
      <sitemap><loc>https://d.example/b/sitemap.xml.gz</loc></sitemap></sitemapindex>"""
    assert sitemap.parse(gzip.compress(index)).sitemaps == [
        "https://d.example/a/sitemap.xml",
        "https://d.example/b/sitemap.xml.gz",
    ]


def test_a_sitemap_s_entities_are_not_expanded_nor_is_anything_fetched():
    hostile = b"""<?xml version="1.0"?>
<!DOCTYPE urlset [<!ENTITY x SYSTEM "file:///etc/passwd">]>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>&x;</loc></url></urlset>"""
    read = sitemap.parse(hostile)
    assert all("root:" not in e.loc for e in read.pages)


def test_what_is_no_sitemap_says_so():
    with pytest.raises(ValueError):
        sitemap.parse(b"<html><body>not found</body></html>")
    with pytest.raises(ValueError):
        sitemap.parse(b"not xml at all")
