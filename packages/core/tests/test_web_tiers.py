"""A crawled page's tier by general signals (a table of rules, replaceable), duplicates
by body hash and shingles, the collection folder the document import already reads, and
the cost estimate."""

import json

from core.documents.bundle import MANIFEST_SHARE, Stored, digest, inspect
from core.web import dedupe, estimate
from core.web.collection import Document, file_of, folder, merged_menus
from core.web.preview import guess, tree
from core.web.tiers import DEFAULT_RULES, rules_as_json, rules_from_json, signals, tier_of

GUIDE = "# Manage devices\n\n" + "Select the device and choose an action from the list. " * 20
RULES = (
    "# Licenses\n\n" + "A license must be activated before devices can enroll. At most 500 devices "
    "are allowed per license, and a trial license cannot be renewed. " * 6
)


def _tier(url: str, title: str, markdown: str, **kw: bool) -> tuple[str, str]:
    t = tier_of(url, title, signals(markdown), **kw)
    return t.tier, t.reason


def test_tiers_by_structure_never_by_the_words_of_a_url_or_a_title():
    """Audit B29: the defaults read a page's structure only. A release's notes are
    sections each a version or a date, a FAQ sections each a question, a glossary terms
    each with what it is; the words of its URL or title (release-notes, faq, About) and
    rule words in its text decide nothing."""
    base = "https://d.example/product/"
    notes = "# Notes\n\n" + "".join(f"## 26.{i}\n\n- Added report {i}.\n\n" for i in range(1, 5))
    assert _tier(base + "x/", "Notes", notes) == ("C", "dated_sections")
    dated = "# Changes\n\n" + "".join(
        f"## March {i}, 2026\n\nFixed item {i}.\n\n" for i in range(1, 5)
    )
    assert _tier(base + "x/", "Changes", dated) == ("C", "dated_sections")
    faq = "# Q\n\n" + "".join(
        f"## How do I enroll device {i}?\n\nOpen the console and pick it.\n\n" for i in range(4)
    )
    assert _tier(base + "x/", "Q", faq) == ("C", "question_sections")
    glossary = "# Terms\n\n" + "".join(
        f"- **Mode {i}**: the device runs in mode {i} until it is reset.\n" for i in range(6)
    )
    assert _tier(base + "x/", "Terms", glossary) == ("A", "defined_terms")
    sections = "# Kiosk\n\n" + "".join(
        f"## Kiosk mode {i}\n\nKiosk mode {i} keeps one app on screen.\n\n" for i in range(5)
    )
    assert _tier(base + "x/", "Kiosk", sections) == ("A", "defined_terms")
    # The words of the URL, the title or the text decide nothing.
    assert _tier(base + "release-notes/26-10/", "26.10 release notes", GUIDE) == (
        "B",
        "default_guide",
    )
    assert _tier(base + "faq/", "FAQ", GUIDE)[0] == "B"
    assert _tier(base + "how-to/activate/", "Activate devices", RULES)[0] == "B"
    assert _tier(base + "about/", "About the console", GUIDE)[0] == "B"
    assert _tier(base + "x/", "Spec", "# Spec\n", api_widget=True) == ("D", "api_reference_widget")
    assert _tier(base + "x/", "Sign in", GUIDE, password_form=True) == ("E", "sign_in")
    code = "# Sample\n\n```java\n" + "int x = 1;\n" * 200 + "```\n\nShort words."
    assert _tier(base + "samples/a/", "Sample", code) == ("D", "code_heavy")


def test_empty_and_index_pages_are_tier_e_but_a_short_answer_is_not():
    base = "https://d.example/product/"
    empty = "# Title\n\n## Section {#s}\n"
    assert _tier(base + "a/", "Title", empty) == ("E", "empty")
    index = "# Articles\n\nThe articles below answer the questions asked most often.\n\n" + "".join(
        f"[Article number {i}](https://d.example/{i}/)\n\n" for i in range(30)
    )
    assert _tier(base + "list/", "Articles", index) == ("E", "index_page")
    short = "# Contact\n\nCall the hotline, Monday to Friday 08:00 - 18:00, for any claim."
    assert _tier(base + "contact/", "Contact", short)[0] == "B"


def test_the_tier_table_is_replaceable_from_json():
    # A site's own table may name its URLs: the operator's, never the defaults.
    mine = rules_from_json(json.dumps([{"tier": "A", "reason": "all_policy", "path": "/policy/"}]))
    assert tier_of("https://d.example/policy/x/", "x", signals(GUIDE), rules=mine).reason == (
        "all_policy"
    )
    assert tier_of("https://d.example/other/", "x", signals(GUIDE), rules=mine).tier == "B"
    assert rules_from_json(json.dumps(rules_as_json(DEFAULT_RULES))) == DEFAULT_RULES


def test_signals_count_code_tables_and_links_apart():
    md = "# T\n\nWords here.\n\n| a | b |\n| --- | --- |\n\n[link words](u)\n\n```\ncode\n```"
    s = signals(md)
    assert s.code_chars == 5 and s.links == 1 and s.link_chars == len("link words")
    assert s.table_chars > 0 and s.headings == 1


def test_exact_duplicates_hash_their_body_not_their_title_or_links():
    bodies = {
        "a": "# One\n\nThe same words [here](https://x/1).",
        "b": "# Two\n\nThe  same WORDS [here](https://x/2).",
        "c": "# Three\n\nOther words.",
    }
    assert dedupe.exact_groups(bodies) == [["a", "b"]]


def test_near_duplicates_are_found_and_grouped():
    words = " ".join(f"word{i}" for i in range(400))
    bodies = {
        "a": f"# A\n\n{words}",
        "b": f"# B\n\n{words} extra tail words",
        "c": "# C\n\n" + " ".join(f"other{i}" for i in range(400)),
        "short": "# S\n\ntoo short to judge",
    }
    pairs = dedupe.near_pairs(bodies)
    assert [(p.a, p.b) for p in pairs] == [("a", "b")] and pairs[0].similarity > 0.95
    assert dedupe.clusters(pairs) == [["a", "b"]]


def test_a_page_s_file_is_its_url_path():
    assert file_of("https://d.example/admin/a/b/") == "admin/a/b.md"
    assert file_of("https://d.example/") == "index.md"
    assert file_of("https://d.example/admin/a/", prefix="/admin/") == "a.md"
    assert file_of("https://d.example/a/%E2%80%99q%20x/") == "a/q-x.md"
    assert file_of("https://d.example/a/page.html") == "a/page.md"


def test_the_folder_is_one_the_collection_import_reads_unchanged():
    docs = [
        Document(
            url="https://d.example/guide/setup/",
            title="Setup: first steps",
            markdown="# Setup: first steps\n\nDo this.",
            tier="B",
            lastmod="2026-01-02",
            menu_path=["Configure", "Setup"],
            breadcrumb=["Home", "Guide"],
            aliases=["https://d.example/guide/old-setup/"],
        ),
        Document(
            url="https://d.example/guide/",
            title="Guide",
            markdown="# Guide\n\nAbout it.",
            tier="A",
        ),
    ]
    menus = merged_menus(
        [
            [{"label": "Setup", "url": "https://d.example/guide/setup/", "children": []}],
            [{"label": "Setup", "url": "https://d.example/guide/setup/", "children": []}],
        ]
    )
    assert menus == [
        {
            "scope": "https://d.example/guide/setup/",
            "pages": 2,
            "tree": [{"label": "Setup", "url": "https://d.example/guide/setup/", "children": []}],
        }
    ]
    files = folder(docs, menus)
    assert sorted(files) == ["_manifest.csv", "_menu.json", "guide.md", "guide/setup.md"]
    stored = [Stored(path, len(data), digest(data)) for path, data in files.items()]
    bundle = inspect(stored, files.__getitem__)
    assert bundle.manifests == ["_manifest.csv"]
    assert {s["path"]: s["reason"] for s in bundle.skipped} == {
        "_manifest.csv": "manifest",
        "_menu.json": "unsupported",
    }
    [setup] = [u for u in bundle.units if u.path == "guide/setup.md"]
    assert setup.title == "Setup: first steps"
    assert setup.metadata["sourceUrl"] == "https://d.example/guide/setup/"
    assert setup.metadata["menuPath"] == "Configure > Setup"
    assert setup.metadata["lastmod"] == "2026-01-02"
    assert setup.metadata["tier"] == "B"
    assert setup.metadata["aliases"] == "https://d.example/guide/old-setup/"
    assert bundle.warnings == []
    assert MANIFEST_SHARE <= 1


def test_the_estimate_reads_c_d_e_by_code_in_the_tiered_scenario():
    pages = [("A", 12_000), ("B", 4_000), ("C", 4_000), ("E", 100)]
    full, tiered = estimate.costs(pages)
    assert full.calls == 2 + 1 + 1 + 1 and tiered.calls == 3
    assert tiered.dollars < full.dollars
    assert full.input_tokens == (12_000 + 4_000 + 4_000 + 100) // 4
    assert estimate.percentiles([1, 2, 3, 4, 100]) == {"p50": 3, "p90": 100, "p99": 100, "max": 100}


def test_the_preview_counts_sections_and_lastmod_ranges():
    root = tree(
        [
            ("https://d.example/admin/a/x/", "2026-01-01"),
            ("https://d.example/admin/a/y/", "2026-03-01T00:00:00Z"),
            ("https://d.example/dev/z/", None),
        ],
        "/",
    )
    said = root.said()
    assert said["pages"] == 3
    [admin, dev] = said["children"]
    assert admin["name"] == "admin" and admin["lastmod"] == ["2026-01-01", "2026-03-01"]
    assert admin["children"][0] == {
        "name": "a",
        "pages": 2,
        "lastmod": ["2026-01-01", "2026-03-01"],
        "children": [],
    }
    assert dev["lastmod"] is None
    assert guess(10)["pages"] == 10
