"""A web page read by code: its content found (a site rule, else the densest block),
made Markdown with nothing cut and nothing hidden dropped (tabs, details, accordions),
the pages that need a browser named, its place in the menu kept."""

from core.documents.html_markdown import markdown_of
from core.documents.prepare import prepare
from core.web.page import date_in, menu_path, read_page

URL = "https://docs.example.com/guide/setup/"

THEMED = """<!DOCTYPE html><html lang="en"><head><title>Setup | Guide | Docs</title>
<script>var tracking = 1;</script><style>body{}</style></head><body>
<nav class="nav-top"><a href="/">Docs home</a></nav>
<main><div class="container-xxl l-layout">
  <div class="l-sidebar"><aside><nav class="side-nav"><ul>
    <li><div><a href="../overview/">Overview</a></div></li>
    <li><div><span>Configure</span></div>
      <div class="collapse" id="sub-configure"><ul>
        <li><div><a href="../setup/">Setup</a></div></li>
        <li><div><a href="../network/">Network</a></div></li>
      </ul></div></li>
  </ul></nav></aside></div>
  <div class="l-main">
    <div class="l-content-top">
      <div class="l-breadcrumb"><a href="../../">Home</a><span> /</span>
<a href="../">Guide</a></div>
      <div class="mt-4"><h1>Setup</h1></div>
      <p><span>Last updated March 3rd, 2026</span></p>
    </div>
    <div class="l-content">
      <h2 id="before">Before you begin</h2>
      <p>You <strong>must</strong> have an admin account.</p>
      <div class="accordion"><div class="accordion-item">
        <h4><button class="accordion-button" data-bs-toggle="collapse"
             data-bs-target="#c1"><div>Network ports</div></button></h4>
        <div id="c1" class="accordion-collapse collapse"><div class="accordion-body">
          <p>Open port 443.</p></div></div></div></div>
    </div>
    <div class="l-toh"><nav id="TableOfContents"><ul><li><a href="#before">Before</a></li>
</ul></nav></div>
  </div>
</div>
<div id="feedbackQuestion"><p>Is this page helpful?</p><button>YES</button></div>
</main><footer><a href="/terms/">Terms</a></footer></body></html>"""


def test_a_site_rule_takes_its_content_title_breadcrumb_date_and_menu():
    page = read_page(THEMED, URL)
    assert page.rule == "hugo-l-layout"
    assert page.title == "Setup"
    assert page.lastmod == "2026-03-03"
    assert page.breadcrumb == ["Home", "Guide"]
    assert page.menu_path == ["Configure", "Setup"]
    assert page.menu[1]["children"][1] == {
        "label": "Network",
        "url": "https://docs.example.com/guide/network/",
        "children": [],
    }
    md = page.markdown
    assert md.startswith("# Setup\n\n## Before you begin {#before}")
    assert "You **must** have an admin account." in md
    # The collapsed accordion's text is kept, under its own heading.
    assert "#### Network ports" in md and "Open port 443." in md
    for outside in ("Docs home", "Is this page helpful", "Terms", "tracking", "Before]("):
        assert outside not in md
    assert page.needs_js == []


GENERIC = """<html><head><title>Plain page</title>
<link rel="canonical" href="https://docs.example.com/guide/setup/"></head><body>
<header><a href="/">Logo</a><a href="/a/">A</a><a href="/b/">B</a></header>
<nav class="sidebar"><ul><li><a href="/guide/setup/">Setup</a></li><li><a href="/x/">X</a>
</li></ul></nav>
<div class="wrapper"><div class="content">
  <h1>Plain page</h1>
  <p>This paragraph is the body of the page and it is long enough to be the content.</p>
  <p>A second paragraph with more words, so the content block holds most of the text.</p>
</div><div class="breadcrumbs"><a href="/">Home</a></div></div>
<footer>Copyright notice that is fairly long but sits in the footer of every page.</footer>
</body></html>"""


def test_the_generic_heuristic_takes_the_densest_block():
    page = read_page(GENERIC, "https://docs.example.com/guide/setup/?from=x")
    assert page.rule == "generic"
    assert page.canonical == "https://docs.example.com/guide/setup/"
    assert page.menu_path == ["Setup"]
    assert page.markdown.startswith("# Plain page\n\nThis paragraph is the body")
    assert "A second paragraph" in page.markdown
    for outside in ("Logo", "Copyright", "Home"):
        assert outside not in page.markdown


TABS = """<html><body><main><article>
<h2>Install</h2>
<ul class="nav nav-tabs" role="tablist">
  <li><a href="#tab-android" data-bs-toggle="tab" role="tab">Android</a></li>
  <li><a href="#tab-ios" data-bs-toggle="tab" role="tab">iOS</a></li>
  <li><button role="tab" aria-controls="tab-web">Web</button></li>
</ul>
<div class="tab-content">
  <div class="tab-pane active" id="tab-android" role="tabpanel"><p>Run the APK installer.</p></div>
  <div class="tab-pane" id="tab-ios" role="tabpanel" style="display:none">
<p>Use the App Store.</p></div>
</div>
<details><summary>Troubleshooting</summary><p>Restart the device.</p></details>
</article></main></body></html>"""


def test_every_tab_panel_and_disclosure_is_kept_under_its_name():
    page = read_page(TABS, URL)
    md = page.markdown
    assert "### Android\n\nRun the APK installer." in md
    # A hidden panel is text in the HTML: kept.
    assert "### iOS\n\nUse the App Store." in md
    assert "### Troubleshooting\n\nRestart the device." in md
    # The tab bar itself is gone (its names are the headings now).
    assert md.count("Android") == 1
    # The Web tab's panel is not in the HTML: a browser would fetch it.
    assert page.needs_js == ["tab_content_missing"]


def test_a_collapsed_block_missing_from_the_html_needs_rendering():
    html = (
        "<html><body><main><h1>T</h1><p>Some words here for the body of it.</p>"
        '<a data-bs-toggle="collapse" href="#later">Show more</a></main></body></html>'
    )
    assert read_page(html, URL).needs_js == ["collapsed_content_missing"]


def test_an_api_reference_drawn_by_a_script_needs_rendering_and_names_its_spec():
    html = (
        "<html><head><title>API reference</title></head><body><main><h1>API reference</h1>"
        '<redoc spec-url="../assets/api.yml"></redoc></main><script src="redoc.js"></script>'
        "</body></html>"
    )
    page = read_page(html, URL)
    assert "api_reference_widget" in page.needs_js
    assert page.spec_urls == ["https://docs.example.com/guide/assets/api.yml"]


def test_an_application_shell_needs_rendering():
    html = '<html><body><div id="root"></div><script src="/app.js"></script></body></html>'
    assert "application_shell" in read_page(html, URL).needs_js


def test_a_meta_refresh_page_is_an_alias_of_its_target():
    html = (
        '<html><head><meta http-equiv="refresh" content="0; url=../new-place/">'
        '<link rel="canonical" href="https://docs.example.com/guide/new-place/"></head></html>'
    )
    page = read_page(html, URL)
    assert page.refresh == "https://docs.example.com/guide/new-place/"
    assert page.canonical == "https://docs.example.com/guide/new-place/"


def test_tables_code_links_and_images_are_markdown():
    html = """<html><body><main>
<h1>Reference</h1>
<table><thead><tr><th>Code</th><th>Meaning</th></tr></thead>
<tbody><tr><td>E1|2</td><td><p>Bad input</p><p>Check it</p></td></tr></tbody></table>
<div class="highlight"><pre><code class="language-json">{
  "a": 1
}
</code></pre></div>
<p>See <a href="../other/">the other page</a>, <a href="#top">the top</a> and
<img src="img/shot.png" alt="A screenshot"> with <code>inline()</code>.</p>
<ol><li>First<ul><li>nested</li></ul></li><li>Second</li></ol>
<blockquote><p>Quoted words.</p></blockquote>
</main></body></html>"""
    md = read_page(html, URL).markdown
    assert "| Code | Meaning |\n| --- | --- |\n| E1\\|2 | Bad input<br>Check it |" in md
    assert '```json\n{\n  "a": 1\n}\n```' in md
    assert "[the other page](https://docs.example.com/guide/other/)" in md
    assert "[the top](#top)" in md
    assert "![A screenshot](https://docs.example.com/guide/setup/img/shot.png)" in md
    assert "`inline()`" in md
    assert "1. First\n  - nested\n2. Second" in md
    assert "> Quoted words." in md


def test_nothing_is_cut_however_long_the_page():
    rows = "".join(f"<tr><td>row {i}</td><td>{'word ' * 20}</td></tr>" for i in range(3000))
    paragraphs = "".join(f"<p>Paragraph {i} {'text ' * 40}</p>" for i in range(1500))
    html = f"<html><body><main><h1>Long</h1>{paragraphs}<table>{rows}</table></main></body></html>"
    md = read_page(html, URL).markdown
    assert len(html) > 700_000
    assert "Paragraph 1499 " in md and "| row 2999 |" in md
    assert md.count("| row ") == 3000 and md.count("Paragraph ") == 1500


def test_an_uploaded_html_file_reads_through_the_same_converter():
    page = b"<html><body><h4>Deep</h4><p>Text</p><table><tr><td>a</td><td>b</td></tr></table>"
    [segment] = prepare("p.html", "text/html", page).segments
    # A heading past the third is cut to it there: a section starts at each.
    assert segment.text.startswith("### Deep\n\nText") and "| a | b |" in segment.text


def test_the_converter_keeps_heading_anchors_and_drops_icon_links():
    md = markdown_of('<h2 id="a">Title<a href="#a" class="anchor"></a></h2><p>x</p>')
    assert md == "## Title {#a}\n\nx"


def test_menu_path_and_dates():
    menu = [{"label": "A", "url": None, "children": [{"label": "B", "url": "u", "children": []}]}]
    assert menu_path(menu, "u") == ["A", "B"]
    assert menu_path(menu, "v") == []
    assert date_in("Last updated October 13th, 2026") == "2026-10-13"
    assert date_in("2026-01-02T10:00:00+00:00") == "2026-01-02"
    assert date_in("no date") is None


def test_a_tab_is_found_by_its_target_when_its_aria_controls_misnames_it():
    html = """<html><body><main><h2>Releases</h2>
<ul class="nav nav-tabs" role="tablist"><li><button data-bs-toggle="tab"
 data-bs-target="#current-tab" aria-controls="current" role="tab">26.06</button></li></ul>
<div class="tab-content"><div class="tab-pane" id="current-tab" role="tabpanel">
<div class="tab-toc"><p>On this tab</p><ul><li><a href="#a">A</a></li></ul></div>
<p>The current release's words.</p></div></div></main></body></html>"""
    page = read_page(html, URL)
    assert page.needs_js == []
    assert "### 26.06\n\nThe current release's words." in page.markdown
    assert "On this tab" not in page.markdown


def test_a_heading_whose_words_sound_like_boilerplate_is_kept():
    """No class or id is read for its words (audit C4): an in-page table of contents goes
    by its links, what the site repeats on its pages by being repeated."""
    from core.web.dedupe import repeated_blocks, without_blocks

    def html(n):
        return f"""<html><body><main><h1>T{n}</h1>
<h3 id="improvement-to-error-feedback">Improvement to error feedback</h3><p>Codes {n}.</p>
<h3 id="disable-cookies-and-table-of-contents">Disable cookies</h3><p>For site {n}.</p>
<div id="feedbackQuestion"><p>Is this page helpful?</p></div>
<div class="toc"><a href="#a">A</a></div></main></body></html>"""

    pages = {n: read_page(html(n), URL).markdown for n in range(3)}
    md = pages[0]
    assert "### Improvement to error feedback" in md and "### Disable cookies" in md
    assert "[A]" not in md
    repeated = repeated_blocks(pages)
    assert "Is this page helpful?" in repeated and "Codes 0." not in repeated
    kept = without_blocks(md, repeated)
    assert "helpful" not in kept and "Codes 0." in kept and "### Disable cookies" in kept


def test_a_refresh_without_url_equals_is_an_alias_too():
    html = '<html><head><meta http-equiv="refresh" content="0; https://docs.example.com/new/"></head></html>'
    assert read_page(html, URL).refresh == "https://docs.example.com/new/"


def test_a_tab_showing_an_embedded_frame_is_not_missing_and_the_frame_is_named():
    html = """<html><body><main><h1>T</h1><p>Words enough to be a page body here.</p>
<ul class="nav-tabs"><li><button data-bs-toggle="tab" data-bs-target="#t1">Sample</button></li></ul>
<div class="tab-pane" id="t1"><iframe src="/samples/ux.html"></iframe></div></main></body></html>"""
    page = read_page(html, URL)
    assert page.needs_js == [] and page.embeds == ["https://docs.example.com/samples/ux.html"]


def test_a_merged_cell_is_said_in_every_row_it_spans():
    md = markdown_of(
        "<table><tr><th>Module</th><th>Code</th></tr>"
        "<tr><td rowspan=2>License</td><td>E1</td></tr><tr><td>E2</td></tr>"
        "<tr><td colspan=2>Wide</td></tr></table>"
    )
    assert md == (
        "| Module | Code |\n| --- | --- |\n| License | E1 |\n| License | E2 |\n| Wide | |"
    )


def test_a_structured_page_is_read_by_code_each_statement_quoting_its_line():
    from core.documents.extract import validate
    from core.documents.model import Segment
    from core.web.structured import read_structured

    text = (
        "# 26.10 release notes\n\n## Kiosk {#kiosk}\n\n"
        "A kiosk is a device that runs one app.\n\n- Devices must run Android 12 or later.\n"
        '- Added a battery report.\n\n```json\n{"a": 1}\n```\n'
    )
    segment = Segment(index=0, kind="section", text=text)
    page, extraction = read_structured(segment, "26.10 release notes")
    said = [(s.kind, s.term, s.quote.quote) for s in extraction.statements]
    # Kinds by structure (audit B28): the heading's first line naming its word defines
    # it; list items are facts (a rule is a model's to read, never "must" spotted here).
    assert said == [
        ("definition", "Kiosk", "A kiosk is a device that runs one app."),
        ("fact", "Kiosk", "- Devices must run Android 12 or later."),
        ("fact", "Kiosk", "- Added a battery report."),
    ]
    assert validate(extraction, [segment], set(), set(), "x").rejected == []
    assert page.model.startswith("code:") and page.summary.startswith("26.10 release notes")
