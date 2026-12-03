"""A fetched web page read by code: its content as Markdown (core.documents.html_markdown,
never cut), its title, canonical URL, redirect (a `<meta http-equiv=refresh>` alias),
breadcrumb, sidebar menu and the page's place in it, its last change, its links, and
whether any of its content is only there once a browser runs its scripts.

The content is where the site rule (core.web.site_rules) says, else the generic
heuristic: navigation, headers, footers, asides, tables of contents, breadcrumbs,
scripts and styles taken out, then the smallest element holding nearly all the text that
is not links (the densest block). Content the HTML holds but does not show (a closed
accordion, a `<details>`, a hidden tab) is kept: a tab panel gets its tab's name as a
heading above it. A tab or a disclosure whose content is not in the HTML, an API
reference a script draws from its specification, an application shell: those pages need
rendering, and `needs_js` says why.
"""

import re
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import lxml.html
from lxml import etree

from core.documents.html_markdown import markdown_of
from core.web.scope import normal
from core.web.site_rules import DEFAULT_RULES, SiteRule

_WRAPPERS = {"div", "aside", "section", "ul", "ol", "header", "footer", "form", "span"}
# The words a table of contents says beside its links, at most ("On this page").
_OWN_WORDS_BESIDE_LINKS = 20
# A date written out ("October 13th, 2026", "Oct 13 2026"): a word, a day, a year. Which
# word is a month is the calendar's to say (datetime.strptime), never a list here.
_WRITTEN_DATE = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:[a-z]{2})?,?\s+(\d{4})\b")
_ISO_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})(?:[T ][\d:.]+(?:Z|[+-]\d{2}:?\d{2})?)?\b")
# `0; url=…`, and the forms browsers take too: `0;URL='…`, `0; https://…`.
_REFRESH = re.compile(r"""^\s*\d*\s*[;,]?\s*(?:url\s*=\s*)?['"]?([^'"]*)""", re.I)
# Elements a script fills in: API references drawn from a specification, app shells.
_WIDGETS = (
    "//redoc | //rapi-doc | //elements-api | //*[@spec-url] | //*[@data-spec-url]"
    " | //*[@id='swagger-ui'] | //*[@id='redoc-container']"
)
_SHELLS = "//*[@id='root' or @id='app' or @id='__next' or @id='__nuxt' or @id='___gatsby']"
_TAB_CONTROLS = (
    ".//*[@role='tab'] | .//*[@data-bs-toggle='tab' or @data-toggle='tab'"
    " or @data-bs-toggle='pill' or @data-toggle='pill']"
    " | .//ul[contains(concat(' ', normalize-space(@class), ' '), ' nav-tabs ')]//a"
)
_TAB_PANELS = (
    ".//*[@role='tabpanel'] | .//*[contains(concat(' ', normalize-space(@class), ' '),"
    " ' tab-pane ')]"
)
_COLLAPSE_CONTROLS = ".//*[@data-bs-toggle='collapse' or @data-toggle='collapse']"
_LISTS = {"ul", "ol"}
# What the densest block may be: a wrapper, never one paragraph, list or table of it.
_CONTAINERS = {"div", "section", "article", "main"}


@dataclass
class Page:
    url: str
    title: str = ""
    markdown: str = ""
    canonical: str | None = None
    # A page that only sends the browser on (a site generator's alias of a moved page).
    refresh: str | None = None
    links: list[str] = field(default_factory=list)
    menu: list[dict[str, Any]] = field(default_factory=list)
    menu_path: list[str] = field(default_factory=list)
    breadcrumb: list[str] = field(default_factory=list)
    lastmod: str | None = None
    rule: str = "generic"
    needs_js: list[str] = field(default_factory=list)
    spec_urls: list[str] = field(default_factory=list)
    embeds: list[str] = field(default_factory=list)
    # The content as the HTML had it (before it became Markdown): for a person to check.
    content_html: str = ""
    language: str | None = None
    # A form asking for a password: a sign-in page, no document (core.web.tiers).
    password_form: bool = False


def _text(element: Any) -> str:
    return " ".join(str(element.text_content()).split())


def _attr(element: Any, name: str) -> str:
    return str(element.get(name) or "").strip()


def _parsed(html: str) -> Any:
    html = re.sub(r"\A\s*<\?xml[^>]*\?>", "", html)
    try:
        return lxml.html.document_fromstring(html)
    except etree.ParserError, ValueError:
        return None


def read_page(html: str, url: str, rules: tuple[SiteRule, ...] = DEFAULT_RULES) -> Page:
    """The page at `url` read from its HTML."""
    url = normal(url) or url
    page = Page(url=url)
    doc = _parsed(html)
    if doc is None:
        page.needs_js.append("no_html")
        return page
    base = url
    for found in doc.xpath("//base[@href]"):
        base = normal(_attr(found, "href"), url) or url
        break
    page.language = _attr(doc, "lang") or None
    for link in doc.xpath("//link[@rel='canonical'][@href]"):
        page.canonical = normal(_attr(link, "href"), base)
        break
    for meta in doc.xpath("//meta[translate(@http-equiv, 'REFRESH', 'refresh')='refresh']"):
        target = _REFRESH.match(_attr(meta, "content"))
        if target and target.group(1).strip():
            page.refresh = normal(target.group(1).strip(), base)
        break
    page.links = list(
        dict.fromkeys(
            found
            for a in doc.iter("a")
            if (href := _attr(a, "href")) and not href.startswith("#")
            if (found := normal(href, base))
        )
    )
    rule = next((r for r in rules if doc.xpath(r.detect)), None)
    page.rule = rule.name if rule else "generic"
    page.spec_urls = list(
        dict.fromkeys(
            found
            for widget in doc.xpath(_WIDGETS)
            for name in ("spec-url", "data-spec-url")
            if (value := _attr(widget, name))
            if (found := normal(value, base))
        )
    )
    if doc.xpath(_WIDGETS):
        page.needs_js.append("api_reference_widget")
    page.password_form = bool(
        doc.xpath("//input[translate(@type, 'PASWORD', 'pasword')='password']")
    )
    page.menu = _menu_of(doc, rule, base, url)
    page.menu_path = menu_path(page.menu, url)
    page.breadcrumb = _breadcrumb(doc, rule)
    page.lastmod = _lastmod(doc, rule)
    heading = (rule.title and doc.xpath(rule.title)) if rule else None
    titles = [
        _text(heading[0]) if heading else "",
        *(_attr(m, "content") for m in doc.xpath("//meta[@property='og:title']")),
        *(_text(h) for h in doc.xpath("//h1")[:1]),
        *(_text(t) for t in doc.xpath("//title")[:1]),
    ]
    page.title = next((t for t in titles if t), "")
    contents = _contents(doc, rule)
    if not contents:
        page.needs_js.append("no_content")
        return page
    html_parts, markdown_parts = [], []
    for content in contents:
        _clean(content, rule)
        page.needs_js += _expand_tabs(content, doc)
        page.embeds += [
            found
            for frame in content.iter("iframe")
            if (found := normal(_attr(frame, "src") or _attr(frame, "data-src"), base))
        ]
        if content.xpath(".//noscript[string-length(normalize-space(.)) > 40] | .//template"):
            page.needs_js.append("script_only_content")
        serialized = lxml.html.tostring(content, encoding="unicode")
        html_parts.append(serialized)
        markdown_parts.append(markdown_of(serialized, base_url=base))
    page.content_html = "\n".join(html_parts)
    page.markdown = "\n\n".join(p for p in markdown_parts if p)
    if page.title and not re.match(r"#\s", page.markdown):
        page.markdown = f"# {page.title}\n\n{page.markdown}".rstrip()
    shells = [s for s in doc.xpath(_SHELLS) if not _text(s)]
    if shells and len(re.sub(r"\s+", "", page.markdown)) < 200:
        page.needs_js.append("application_shell")
    page.needs_js = list(dict.fromkeys(page.needs_js))
    return page


# The content.


def _contents(doc: Any, rule: SiteRule | None) -> list[Any]:
    if rule:
        found: list[Any] = []
        for path in rule.content:
            found += [deepcopy(e) for e in doc.xpath(path) if e not in found]
        if found:
            return found
    body = doc.find("body")
    if body is None:
        return []
    body = deepcopy(body)
    _strip_boilerplate(body)
    return [_densest(body)]


def _in_page_navigation(element: Any) -> bool:
    """A wrapper whose every link goes to a place on this page (#…), with few words of
    its own beside them: a table of contents, a skip link. Never one holding a tab's
    control (a tab list's links show its panels: _expand_tabs)."""
    links = list(element.iter("a"))
    if not links or any(not _attr(a, "href").startswith("#") for a in links):
        return False
    if element.xpath(".//*[@role='tab' or @role='tablist' or @data-bs-toggle or @data-toggle]"):
        return False
    if _attr(element, "role") in {"tab", "tablist"}:
        return False
    return _own_words(element) <= _OWN_WORDS_BESIDE_LINKS


def _boilerplate(element: Any) -> bool:
    """A wrapper around the content (never a heading, paragraph or cell): navigation by
    its tag or its landmark role, or in-page navigation by its links. Never by the words
    of its class or id: what a site repeats on every page beside the content (a feedback
    question, a cookie notice) is found across its pages (dedupe.repeated_blocks)."""
    if element.tag == "nav":
        return True
    if element.tag not in _WRAPPERS:
        return False
    role = _attr(element, "role")
    if role in {"navigation", "banner", "contentinfo", "search", "complementary"}:
        return True
    return _in_page_navigation(element)


def _strip_boilerplate(body: Any) -> None:
    """Navigation, the page's header and footer, asides and tables of contents out of the
    page (a header, footer or aside of the article itself stays)."""
    gone = []
    for element in body.iter():
        if not isinstance(element.tag, str):
            continue
        inside_article = any(a.tag in {"article", "main"} for a in element.iterancestors())
        if _boilerplate(element) or (
            element.tag in {"header", "footer", "aside", "form"} and not inside_article
        ):
            gone.append(element)
    for element in gone:
        if element.getparent() is not None:
            element.drop_tree()


def _own_words(element: Any) -> int:
    whole = len(" ".join(str(element.text_content()).split()))
    links = sum(len(" ".join(str(a.text_content()).split())) for a in element.iter("a"))
    return whole - links


def _densest(body: Any) -> Any:
    """The smallest element holding at least nine tenths of the text that is not links:
    from `main` or the `article` with most, else the body, down while one child holds it."""
    starts = body.xpath(".//main | .//*[@role='main'] | .//article")
    node = max(starts, key=_own_words) if starts else body
    if starts and _own_words(node) < 0.5 * _own_words(body):
        node = body
    while True:
        children = [c for c in node if isinstance(c.tag, str)]
        if not children:
            return node
        best = max(children, key=_own_words)
        total = _own_words(node)
        if best.tag not in _CONTAINERS or total <= 0 or _own_words(best) < 0.9 * total:
            return node
        node = best


def _clean(content: Any, rule: SiteRule | None) -> None:
    gone = [
        e for e in content.iter() if isinstance(e.tag, str) and e is not content and _boilerplate(e)
    ]
    for path in rule.drop if rule else ():
        gone += content.xpath(path)
    gone += [b for b in content.iter("button") if not _text(b)]
    # A page footer inside the content is the page's markup left unclosed; an article's
    # own footer stays.
    gone += [
        f for f in content.iter("footer") if not any(a.tag == "article" for a in f.iterancestors())
    ]
    for element in gone:
        if element.getparent() is not None:
            element.drop_tree()


def _targets(control: Any) -> list[str]:
    """The ids a control may show, as the script would look them up: its target first
    (Bootstrap's `data-bs-target`, an `href`), `aria-controls` last (themes misname it)."""
    found = []
    for name in ("data-bs-target", "data-target", "href", "aria-controls"):
        value = _attr(control, name)
        if value.startswith("#") and len(value) > 1:
            found.append(value[1:])
        elif value and name == "aria-controls":
            found.append(value)
    return list(dict.fromkeys(found))


def _shown(control: Any, content: Any, doc: Any) -> tuple[bool, Any]:
    """Whether a control names an id at all, and the element with content it shows
    (None when the HTML has no such element, or an empty one)."""
    targets = _targets(control)
    for target in targets:
        for scope in (content, doc):
            found = scope.xpath(".//*[@id=$id]", id=target)
            if found and (_text(found[0]) or found[0].xpath(".//img | .//iframe")):
                return True, found[0]
    return bool(targets), None


def _heading_levels(content: Any) -> dict[Any, int]:
    """Each element's level for a heading put at its start: one below the last before."""
    levels: dict[Any, int] = {}
    last = 1
    for element in content.iter():
        if not isinstance(element.tag, str):
            continue
        if re.fullmatch(r"h[1-6]", element.tag):
            last = int(element.tag[1])
        levels[element] = min(last + 1, 6)
    return levels


def _label(panel: Any, label: str, level: int) -> None:
    """A heading of the label at the panel's start, before its first words."""
    heading = etree.Element(f"h{level}")
    heading.text = label
    heading.tail, panel.text = panel.text, None
    panel.insert(0, heading)


def _expand_tabs(content: Any, doc: Any) -> list[str]:
    """Tab panels labelled with their tab's name; the tab bars taken out. Returns why the
    page needs rendering: a tab or a collapsed block whose content is not in the HTML."""
    reasons = []
    levels = _heading_levels(content)
    labelled = set()
    controls = list(dict.fromkeys(content.xpath(_TAB_CONTROLS)))
    for control in controls:
        label = _text(control)
        _, panel = _shown(control, content, doc)
        if panel is None:
            reasons.append("tab_content_missing")
            continue
        if label and panel not in labelled:
            _label(panel, label, levels.get(panel, 2))
            labelled.add(panel)
    for panel in content.xpath(_TAB_PANELS):
        if panel in labelled:
            continue
        named = [
            _text(e)
            for e in content.xpath(".//*[@id=$id]", id=_attr(panel, "aria-labelledby"))
            if _attr(panel, "aria-labelledby")
        ]
        label = next(
            (t for t in [*named, _attr(panel, "data-tab-name"), _attr(panel, "title")] if t), ""
        )
        if not _text(panel):
            reasons.append("tab_content_missing")
        elif label:
            _label(panel, label, levels.get(panel, 2))
    for control in controls:
        holder = control.getparent()
        if holder is not None and holder.tag == "li":
            control = holder
        if control.getparent() is not None:
            control.drop_tree()
    for control in content.xpath(_COLLAPSE_CONTROLS):
        named, shown = _shown(control, content, doc)
        if named and shown is None:
            reasons.append("collapsed_content_missing")
    return reasons


# The page's place in the site.


def _own(item: Any) -> Iterator[Any]:
    """An item's elements, its nested lists' left out."""
    for child in item:
        if not isinstance(child.tag, str) or child.tag in _LISTS:
            continue
        yield child
        yield from _own(child)


def _nested(item: Any) -> Iterator[Any]:
    """The lists directly in an item (not in a list nested in it)."""
    for child in item:
        if not isinstance(child.tag, str):
            continue
        if child.tag in _LISTS:
            yield child
        else:
            yield from _nested(child)


def _items(listing: Any, base: str) -> list[dict[str, Any]]:
    nodes = []
    for item in _nested_items(listing):
        link = next((e for e in _own(item) if e.tag == "a" and _text(e)), None)
        label = _text(link) if link is not None else ""
        if not label:
            label = next((_text(e) for e in _own(item) if _text(e)), "")
        url = normal(_attr(link, "href"), base) if link is not None else None
        children = [n for sub in _nested(item) for n in _items(sub, base)]
        if label or children:
            nodes.append({"label": label, "url": url, "children": children})
    return nodes


def _nested_items(listing: Any) -> Iterator[Any]:
    """A list's own items (in wrappers too, not in its nested lists)."""
    for child in listing:
        if not isinstance(child.tag, str):
            continue
        if child.tag == "li":
            yield child
        elif child.tag not in _LISTS:
            yield from _nested_items(child)


def menu_tree(element: Any, base: str) -> list[dict[str, Any]]:
    """A menu's tree: each item's label, link and children, from its nested lists."""
    if element.tag in _LISTS:
        tops = [element]
    else:
        tops = [
            listing
            for listing in element.iter("ul", "ol")
            if not any(a.tag in _LISTS for a in _between(listing, element))
        ]
    return [node for listing in tops for node in _items(listing, base)]


def _between(element: Any, top: Any) -> Iterator[Any]:
    for ancestor in element.iterancestors():
        if ancestor is top:
            return
        yield ancestor


def _menu_of(doc: Any, rule: SiteRule | None, base: str, url: str) -> list[dict[str, Any]]:
    if rule and rule.menu:
        for found in doc.xpath(rule.menu):
            return menu_tree(found, base)
    best: tuple[int, Any] | None = None
    for candidate in doc.xpath("//nav | //aside | //*[@role='navigation']"):
        names = f"{_attr(candidate, 'id')} {_attr(candidate, 'class')}"
        if re.search(r"breadcrumb|toc|table-of-contents", names, re.I):
            continue
        hrefs = [normal(_attr(a, "href"), base) for a in candidate.iter("a")]
        if url in hrefs and (best is None or len(hrefs) > best[0]):
            best = (len(hrefs), candidate)
    return menu_tree(best[1], base) if best else []


def menu_path(menu: list[dict[str, Any]], url: str) -> list[str]:
    """The labels from the menu's top to the item linking to `url`; [] when none does."""
    for node in menu:
        if node["url"] == url:
            return [node["label"]]
        below = menu_path(node["children"], url)
        if below:
            return [node["label"], *below]
    return []


def _breadcrumb(doc: Any, rule: SiteRule | None) -> list[str]:
    path = rule.breadcrumb if rule and rule.breadcrumb else None
    if path is None:
        trails = doc.xpath(
            "//*[@aria-label='breadcrumb' or @aria-label='Breadcrumb'"
            " or contains(@class, 'breadcrumb')]"
        )
        if not trails:
            return []
        items = trails[0].xpath(".//li") or trails[0].xpath(".//a")
    else:
        items = doc.xpath(path)
    return [t for e in items if (t := _text(e).strip(" />|\u203a\u00bb"))]


def _lastmod(doc: Any, rule: SiteRule | None) -> str | None:
    if rule and rule.lastmod:
        for element in doc.xpath(rule.lastmod):
            found = date_in(_text(element))
            if found:
                return found
    for path in (
        "//meta[@property='article:modified_time']/@content",
        "//meta[@property='og:updated_time']/@content",
        "//meta[@itemprop='dateModified']/@content",
        "//*[@itemprop='dateModified']/@datetime",
        "//meta[@name='last-modified']/@content",
    ):
        for value in doc.xpath(path):
            found = date_in(str(value))
            if found:
                return found
    return None


def date_in(text: str) -> str | None:
    """The first date the text says (ISO, or "October 13th, 2026"), as YYYY-MM-DD."""
    iso = _ISO_DATE.search(text)
    if iso:
        return iso.group(1)
    for written in _WRITTEN_DATE.finditer(text):
        month, day, year = written.groups()
        for shape in ("%B %d %Y", "%b %d %Y"):
            try:
                return datetime.strptime(f"{month} {day} {year}", shape).date().isoformat()
            except ValueError:
                continue
    return None
