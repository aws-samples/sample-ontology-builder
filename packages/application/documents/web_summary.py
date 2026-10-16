"""A web site's summary, built from what its pages were read to say, never from the pages
again (docs/web-sources/STRATEGY.md §2, the last row): each section's pages summarized
by the document overview (core.documents.overview.summarize_document, the same call
and grounding as a long document's), each page a "segment" made of its summary and its
statements' exact quotes; then the site from its sections' findings. Every finding keeps
the pages it rests on as links."""

import hashlib
from dataclasses import dataclass, field
from typing import Any

from core.documents.extract import Validated
from core.documents.model import DocumentStatement, Evidence, PageAnalysis, Segment
from core.documents.overview import Invoke, summarize_document

# The statements of a page a summary reads (the overview's digest reads six).
PAGE_STATEMENTS = 6


@dataclass
class SitePage:
    url: str
    title: str
    section: str
    summary: str
    # Each (kind, term, text, quote): the page's statements as read, quotes its own.
    statements: list[tuple[str, str, str, str]] = field(default_factory=list)


def _grounded(
    items: list[tuple[str, str, str]], invoke: Invoke, language: str
) -> list[dict[str, Any]]:
    """`items` (a title, a summary, lines) read as one document's segments: its findings,
    each with the items (their indexes) it rests on."""
    segments, statements = [], []
    for index, (title, summary, lines) in enumerate(items):
        segment = Segment(
            index=index,
            kind="section",
            title=title[:200],
            text=lines,
            analysis=PageAnalysis(summary=summary[:600]),
        )
        segments.append(segment)
        at = 0
        for number, line in enumerate(lines.split("\n")):
            if line.strip():
                statements.append(
                    DocumentStatement(
                        id=f"s{index}-{number}",
                        kind="fact",
                        text=line[:200],
                        evidence=Evidence(segment=index, quote=line, start=at, end=at + len(line)),
                    )
                )
            at += len(line) + 1
    result = summarize_document(
        segments,
        Validated(
            summary="",
            entities=[],
            relations=[],
            statements=statements,
            class_proposals=[],
            relation_proposals=[],
            rejected=[],
        ),
        invoke=invoke,
        language=language,
    )
    return [
        {
            "text": f.text,
            "items": sorted({e.segment for e in f.evidence}),
            "quotes": [e.quote for e in f.evidence],
        }
        for f in result.overview.findings
    ]


def summarize_section(pages: list[SitePage], invoke: Invoke, language: str) -> dict[str, Any]:
    """A section's findings, each with the URLs of the pages it rests on."""
    items = [
        (
            page.title,
            page.summary,
            "\n".join(quote for _, _, _, quote in page.statements[:PAGE_STATEMENTS]),
        )
        for page in pages
    ]
    found = _grounded(items, invoke, language)
    return {
        "section": pages[0].section if pages else "",
        "pages": len(pages),
        "findings": [
            {"text": f["text"], "links": [pages[i].url for i in f["items"] if i < len(pages)]}
            for f in found
        ],
    }


def summarize_site(sections: list[dict[str, Any]], invoke: Invoke, language: str) -> dict[str, Any]:
    """The site's findings from its sections' (each finding's own words its quotes), each
    with the pages its sections' findings rest on."""
    items = [
        (s["section"], "", "\n".join(f["text"].replace("\n", " ") for f in s["findings"]))
        for s in sections
    ]
    found = _grounded(items, invoke, language)
    findings = []
    for f in found:
        links: list[str] = []
        for i in f["items"]:
            for said in sections[i]["findings"]:
                if any(q in said["text"].replace("\n", " ") for q in f["quotes"]):
                    links += said["links"]
        findings.append({"text": f["text"], "links": list(dict.fromkeys(links))[:8]})
    return {"findings": findings}


def markdown(site: str, overall: dict[str, Any], sections: list[dict[str, Any]]) -> str:
    """The summary as a document: the site's findings, then each section's, every one
    with the pages it rests on."""

    def said(finding: dict[str, Any]) -> str:
        links = ", ".join(f"[{n}]({u})" for n, u in enumerate(finding["links"][:5], start=1))
        return f"- {finding['text']}" + (f" ({links})" if links else "")

    lines = [f"# {site}", ""]
    lines += [said(f) for f in overall["findings"]]
    for section in sections:
        lines += ["", f"## {section['section']} ({section['pages']})", ""]
        lines += [said(f) for f in section["findings"]]
    return "\n".join(lines).strip() + "\n"


def section_key(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:16]
