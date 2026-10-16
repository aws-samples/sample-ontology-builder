"""A sitemap (sitemaps.org): its pages with their lastmod, or, for an index, the
sitemaps it lists. Gzipped ones are opened. Read with no entity, DTD or network
(lxml's XMLParser so told), bounded in size."""

import gzip
import io
from dataclasses import dataclass, field

from lxml import etree

MAX_BYTES = 50 * 1024 * 1024
MAX_URLS = 50_000


@dataclass(frozen=True)
class Entry:
    loc: str
    lastmod: str | None = None


@dataclass
class Sitemap:
    pages: list[Entry] = field(default_factory=list)
    sitemaps: list[str] = field(default_factory=list)


def _opened(data: bytes) -> bytes:
    if data[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as unpacked:
            data = unpacked.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("The sitemap is larger than its bound once unpacked")
    return data


def parse(data: bytes) -> Sitemap:
    """The sitemap's pages or sitemaps; ValueError when it is no sitemap."""
    data = _opened(data)
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False, recover=False
    )
    try:
        root = etree.fromstring(data, parser=parser)
    except etree.XMLSyntaxError as error:
        raise ValueError(f"Not a sitemap: {error}") from error
    kind = etree.QName(root).localname
    if kind not in {"urlset", "sitemapindex"}:
        raise ValueError(f"Not a sitemap: <{kind}>")
    found = Sitemap()
    child = "url" if kind == "urlset" else "sitemap"
    for item in root:
        if not isinstance(item.tag, str) or etree.QName(item).localname != child:
            continue
        loc = lastmod = None
        for part in item:
            if not isinstance(part.tag, str):
                continue
            name = etree.QName(part).localname
            if name == "loc":
                loc = (part.text or "").strip()
            elif name == "lastmod":
                lastmod = (part.text or "").strip() or None
        if not loc:
            continue
        if kind == "urlset":
            found.pages.append(Entry(loc, lastmod))
        else:
            found.sitemaps.append(loc)
        if len(found.pages) + len(found.sitemaps) >= MAX_URLS:
            break
    return found
