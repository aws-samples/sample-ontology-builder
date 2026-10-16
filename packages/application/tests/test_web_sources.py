"""A web source end to end over a fake site: created (its URL guarded), previewed (no
page body fetched), started with its sections and caps (refused above them), crawled in
rounds, held to its caps after reading, then imported as the collection's new import,
whose documents are read by their tier: C and D by code, the others by their tier's
model; a folder a person uploads is never read by a tier its own columns name."""

import json

import pytest

from application.documents import web_site
from application.documents.collections import prefix
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_store import InMemoryDocumentFiles
from application.documents.web_sources import WebSources, source_prefix
from application.documents.web_store import Caps, InMemoryWebSources, WebSourceChanged
from core.documents.model import Document, DocumentSource, Segment

from .test_document_collections import prepared, service  # noqa: F401
from .test_web_site import ORIGIN, _site

START = f"{ORIGIN}/docs/"


def _sources(collections, site, **kw):
    return WebSources(
        InMemoryWebSources(),
        collections.files,
        collections,
        lambda scope: site,
        tier_models={"A": "sonnet", "B": "haiku", "C": None, "D": None},
        **kw,
    )


def _event(found):
    return {"project_id": found.project_id, "web_source_id": found.id, "token": found.run_token}


def test_a_url_the_guard_refuses_is_not_recorded(service):  # noqa: F811
    def refuse(url):
        raise ValueError("refused: private: internal.example 10.0.0.5")

    sources = _sources(service, _site(), check_url=refuse)
    with pytest.raises(ValueError, match="private"):
        sources.create("p", "https://internal.example/", "editor")
    with pytest.raises(ValueError):
        sources.create("p", "file:///etc/passwd", "editor")
    assert sources.records.list("p") == []


def test_a_site_previewed_started_crawled_and_imported(service, monkeypatch):  # noqa: F811
    site = _site()
    sources = _sources(service, site, round_seconds=3)
    found = sources.create("p", START, "editor")
    assert found.phase == "previewing"
    sources.preview(_event(found))
    found = sources.get("p", found.id)
    view = sources.view("p", found.id)
    assert found.phase == "previewed" and found.in_scope == 6
    assert {s["name"] for s in view["preview"]["sections"]["children"]} == {
        "a",
        "b",
        "b-copy",
        "moved",
        "old",
        "release-notes",
    }
    # No page body was fetched to preview it.
    assert not any(u.endswith(("/docs/a/", "/docs/b/")) for u in site.asked)
    with pytest.raises(ValueError, match="Not a section"):
        sources.start("p", found.id, found.version, ["nowhere"], Caps(), "editor")
    with pytest.raises(ValueError, match="more than the cap of 2"):
        sources.start("p", found.id, found.version, [], Caps(pages=2), "editor")
    found = sources.start("p", found.id, found.version, [], Caps(usd=0.000001), "chooser")
    with pytest.raises(WebSourceChanged):
        sources.start("p", found.id, found.version - 1, [], Caps(), "editor")
    # A round fetches until its time is up: here two pages a round, a second a page.
    clock = iter(range(0, 10_000))
    monkeypatch.setattr(web_site, "CHUNK", 2)
    monkeypatch.setattr("application.documents.web_sources.time.monotonic", lambda: next(clock))
    monkeypatch.setattr(web_site.time, "monotonic", lambda: next(clock))
    rounds = 0
    while sources.crawl({**_event(found), "round": rounds})["continue"]:
        rounds += 1
        found = sources.get("p", found.id)
    found = sources.get("p", found.id)
    assert rounds >= 2 and found.round == rounds + 1 and found.fetched == 7
    # Read, it costs more than its cap: nothing imported, by how much said.
    assert sources.assemble(_event(found)) == {"imported": False}
    found = sources.get("p", found.id)
    assert found.phase == "over_cap" and "$" in found.error and found.measured_usd > 0
    assert found.measured["C"]["calls"] == 0 if "C" in found.measured else True
    asked = len(site.asked)
    found = sources.raise_caps("p", found.id, found.version, Caps(usd=100))
    done = sources.assemble(_event(found))
    # Nothing was fetched again to assemble it.
    assert done["imported"] and len(site.asked) == asked
    found = sources.get("p", found.id)
    assert found.phase == "imported" and found.import_id == done["import_id"]
    item = service.imported("p", done["import_id"])
    assert item.phase == "preparing" and item.origin == "web"
    service.prepare({"project_id": "p", "import_id": item.id, "token": done["token"]})
    confirmed = sources.confirm({"project_id": "p", "import_id": item.id})
    assert service.imported("p", item.id).phase == "analyzing" and confirmed["token"]
    readings = {
        d.source.path: d.source.reading
        for d in service.documents.list("p")
        if d.source and d.source.import_id == item.id
    }
    assert readings == {"a.md": "A", "b-copy.md": "B", "moved.md": "B", "new.md": "B"}
    report = json.loads(service.files.get_json(f"{source_prefix('p', found.id)}/report.json"))
    assert report["configured"]["cost"]["scenario"] == "configured"
    listing = json.loads(
        service.files.get_json(prefix("p", item.collection_id, item.id) + "/listing.json")
    )
    assert {f["path"] for f in listing["files"]} >= {"_manifest.csv", "_menu.json", "a.md"}


def test_a_folder_a_person_uploads_is_not_read_by_a_tier_its_columns_name(service):  # noqa: F811
    prepared(
        service,
        {"_manifest.csv": "path,tier\na.md,C\n", "a.md": "# A\n\nA policy must be set."},
    )
    [document] = [d for d in service.documents.list("p") if d.source]
    assert document.source.metadata["tier"] == "C" and document.source.reading == ""


class _Client:
    def __init__(self):
        self.models = []

    def converse(self, **request):
        self.models.append(request["modelId"])
        return {
            "output": {
                "message": {"content": [{"toolUse": {"input": {"summary": "s", "statements": []}}}]}
            },
            "stopReason": "tool_use",
        }


def _pipeline(client):
    return DocumentPipeline(
        None,
        InMemoryDocumentFiles(),
        None,
        None,
        None,
        "sonnet-id",
        query_factory=None,
        model_client=lambda: client,
        tier_models={"B": "haiku-id"},
    )


def _document(reading):
    return Document(
        id="d",
        project_id="p",
        name="a.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at="2026-10-17T00:00:00Z",
        size=1,
        sha256="x",
        source=DocumentSource(
            collection_id="c", import_id="i", path="a.md", title="Errors", reading=reading
        ),
    )


SEGMENT = Segment(
    index=0,
    kind="section",
    text="# Errors\n\n| Code | Meaning |\n| --- | --- |\n| E1 | The license is expired |\n",
)


@pytest.mark.parametrize(
    ("reading", "models"), [("A", ["sonnet-id"]), ("B", ["haiku-id"]), ("", ["sonnet-id"])]
)
def test_a_tier_is_read_by_its_model(reading, models):
    client = _Client()
    _pipeline(client)._read_text(_document(reading), 1, SEGMENT, None)
    assert client.models == models


def test_tiers_c_and_d_are_read_by_code_their_quotes_the_page_s_own():
    client = _Client()
    pipeline = _pipeline(client)
    [(_, extraction)] = pipeline._read_text(_document("D"), 1, SEGMENT, None)
    assert client.models == []
    [said] = extraction.statements
    assert said.term == "E1" and said.quote.quote == "| E1 | The license is expired |"
    assert pipeline._read_overview(_document("C"), 1) == []
