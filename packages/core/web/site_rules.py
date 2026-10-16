"""Where a docs site's page keeps its content, title, breadcrumb and menu, by its theme's
markup. A rule applies to a page whose HTML has its `detect` element: it names a
generator's or theme's layout, never a customer. A page no rule detects is read by the
generic heuristic (core.web.page). Rules are a table: a site's own can be given as JSON
(`rules_from_json`), tried before these."""

import json
from dataclasses import dataclass, field


def has_class(name: str) -> str:
    """The XPath test for an element with `name` among its classes."""
    return f"contains(concat(' ', normalize-space(@class), ' '), ' {name} ')"


@dataclass(frozen=True)
class SiteRule:
    name: str
    # XPath: the rule applies when it finds an element.
    detect: str
    # XPath: the content, each element found in turn (together, in document order).
    content: tuple[str, ...]
    title: str | None = None
    breadcrumb: str | None = None
    # XPath: the element holding the sidebar menu (nested lists of links).
    menu: str | None = None
    # XPath: an element whose text says when the page was last changed.
    lastmod: str | None = None
    # XPath: elements inside the content that are not content.
    drop: tuple[str, ...] = field(default_factory=tuple)


_LAYOUT_CONTENT = f"//div[{has_class('l-layout')}]//div[{has_class('l-content')}]"

DEFAULT_RULES: tuple[SiteRule, ...] = (
    # A Hugo docs theme of the "l-" layout: a sidebar (`aside` > `nav.side-nav`), the
    # content (`.l-content`) under a top block holding the breadcrumb, the title and the
    # date, and an "On this page" column (`.l-toh`) beside it.
    SiteRule(
        name="hugo-l-layout",
        detect=_LAYOUT_CONTENT,
        content=(_LAYOUT_CONTENT,),
        title=f"//div[{has_class('l-content-top')}]//h1",
        breadcrumb=f"//div[{has_class('l-breadcrumb')}]//a",
        menu=f"//nav[{has_class('side-nav')}]",
        lastmod=(
            f"//div[{has_class('l-content-top')}]"
            "//p[starts-with(normalize-space(.), 'Last updated')]"
        ),
    ),
    # Docsy (Hugo).
    SiteRule(
        name="docsy",
        detect=f"//div[{has_class('td-content')}]",
        content=(f"//div[{has_class('td-content')}]",),
        title=f"//div[{has_class('td-content')}]//h1",
        breadcrumb="//nav[@aria-label='breadcrumb']//li",
        menu="//nav[@id='td-section-nav']",
        drop=(f".//div[{has_class('td-page-meta')}]", ".//nav[@aria-label='breadcrumb']"),
    ),
    # Docusaurus.
    SiteRule(
        name="docusaurus",
        detect=f"//div[{has_class('theme-doc-markdown')}]",
        content=(f"//div[{has_class('theme-doc-markdown')}]",),
        breadcrumb=f"//nav[{has_class('theme-doc-breadcrumbs')}]//li",
        menu=f"//nav[{has_class('menu')}]",
    ),
    # MkDocs Material.
    SiteRule(
        name="mkdocs-material",
        detect=f"//article[{has_class('md-content__inner')}]",
        content=(f"//article[{has_class('md-content__inner')}]",),
        menu=f"//nav[{has_class('md-nav--primary')}]",
        drop=(f".//a[{has_class('md-content__button')}]",),
    ),
    # Sphinx.
    SiteRule(
        name="sphinx",
        detect="//div[@role='main' and @itemprop='articleBody'] | //div[@itemprop='articleBody']",
        content=("//div[@itemprop='articleBody']",),
        menu=f"//div[{has_class('sphinxsidebar')}] | //nav[{has_class('wy-nav-side')}]",
        drop=(".//a[@class='headerlink']",),
    ),
)


def rules_from_json(text: str) -> tuple[SiteRule, ...]:
    """A site's own rules (a JSON list of SiteRule's fields), before the defaults."""
    rules = []
    for item in json.loads(text):
        item = dict(item)
        item["content"] = tuple(item.get("content") or ())
        item["drop"] = tuple(item.get("drop") or ())
        rules.append(SiteRule(**item))
    return (*rules, *DEFAULT_RULES)
