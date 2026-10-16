"""A crawled site as a document collection folder, the one the collection import already
reads (core.documents.bundle): one Markdown file a page, its front matter saying its
title, source URL, last change and place in the menu; `_manifest.csv` listing the files
with the same metadata (its `path` column names them); `_menu.json`, the sidebar trees.

A file's path is its page's URL path (`/a/b/` is `a/b.md`), so the folder is the site's
own tree and two pages never share a file. Tier E pages (empty, index) and exact
duplicates are no files: an E page stays in the menu, a duplicate is named in its
original's `aliases`."""

import csv
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlsplit

import yaml

from core.documents.bundle import path_of

MANIFEST = "_manifest.csv"
MENU = "_menu.json"
MANIFEST_COLUMNS = ("path", "title", "sourceUrl", "lastmod", "menuPath", "breadcrumb", "tier")
_UNSAFE = re.compile(r"[^\w.\-]+")


@dataclass
class Document:
    url: str
    title: str
    markdown: str
    tier: str
    lastmod: str | None = None
    menu_path: list[str] = field(default_factory=list)
    breadcrumb: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    # The OpenAPI specifications the page's reference is drawn from, by URL: each a file
    # beside it (`<page>.spec-1.yaml`), read as the collection reads a specification.
    specs: dict[str, str] = field(default_factory=dict)


def file_of(url: str, prefix: str = "/") -> str:
    """The page's file in the folder: its URL path under `prefix`, `.md` added."""
    path = unquote(urlsplit(url).path)
    if path.startswith(prefix):
        path = path[len(prefix) :]
    parts = [_UNSAFE.sub("-", p).strip("-.") or "_" for p in path.strip("/").split("/") if p]
    if not parts:
        parts = ["index"]
    name = "/".join(parts)
    if name.lower().endswith((".html", ".htm")):
        name = name.rsplit(".", 1)[0]
    return path_of(name + ".md")


def front_matter(doc: Document) -> str:
    said: dict[str, Any] = {"title": doc.title, "sourceUrl": doc.url}
    if doc.lastmod:
        said["lastmod"] = doc.lastmod
    if doc.menu_path:
        said["menuPath"] = " > ".join(doc.menu_path)
    if doc.breadcrumb:
        said["breadcrumb"] = " > ".join(doc.breadcrumb)
    said["tier"] = doc.tier
    if doc.aliases:
        said["aliases"] = doc.aliases
    dumped = yaml.safe_dump(said, allow_unicode=True, sort_keys=False, width=1000)
    return f"---\n{dumped}---\n\n"


def folder(
    documents: list[Document], menus: list[dict[str, Any]], prefix: str = "/"
) -> dict[str, bytes]:
    """The collection's files by path."""
    files: dict[str, bytes] = {}
    rows = []
    for doc in sorted(documents, key=lambda d: d.url):
        path = file_of(doc.url, prefix)
        if path in files:
            raise ValueError(f"Two pages make one file: {path}")
        files[path] = (front_matter(doc) + doc.markdown.rstrip() + "\n").encode()
        row = {
            "path": path,
            "title": doc.title,
            "sourceUrl": doc.url,
            "lastmod": doc.lastmod or "",
            "menuPath": " > ".join(doc.menu_path),
            "breadcrumb": " > ".join(doc.breadcrumb),
            "tier": doc.tier,
        }
        rows.append(row)
        for number, (url, text) in enumerate(sorted(doc.specs.items()), start=1):
            spec = f"{path[:-3]}.spec-{number}.yaml"
            files[spec] = text.encode()
            rows.append({**row, "path": spec, "sourceUrl": url, "tier": "D"})
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=MANIFEST_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    files[MANIFEST] = out.getvalue().encode()
    files[MENU] = json.dumps({"menus": menus}, ensure_ascii=False, indent=1).encode()
    return files


def merged_menus(trees: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """The distinct menus the pages showed (a site shows one a section), each with the
    URL prefix its links share and how many pages showed it."""
    seen: dict[str, dict[str, Any]] = {}
    for tree in trees:
        if not tree:
            continue
        key = json.dumps(tree, sort_keys=True)
        if key in seen:
            seen[key]["pages"] += 1
            continue
        seen[key] = {"scope": _shared_prefix(tree), "pages": 1, "tree": tree}
    return sorted(seen.values(), key=lambda m: (m["scope"], -m["pages"]))


def _urls(tree: list[dict[str, Any]]) -> list[str]:
    return [u for n in tree for u in ([n["url"]] if n["url"] else []) + _urls(n["children"])]


def _shared_prefix(tree: list[dict[str, Any]]) -> str:
    urls = _urls(tree)
    if not urls:
        return ""
    first, last = min(urls), max(urls)
    shared = 0
    while shared < min(len(first), len(last)) and first[shared] == last[shared]:
        shared += 1
    return first[:shared].rsplit("/", 1)[0] + "/"
