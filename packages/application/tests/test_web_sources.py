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
    # The search page is in scope by its URL (no path word refuses it, audit C3): it is
    # fetched, then dropped by its structure (tier E: a page of a search form).
    assert found.phase == "previewed" and found.in_scope == 7
    assert {s["name"] for s in view["preview"]["sections"]["children"]} == {
        "a",
        "b",
        "b-copy",
        "moved",
        "old",
        "release-notes",
        "search",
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
    assert rounds >= 2 and found.round == rounds + 1 and found.fetched == 8  # the search page too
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
            "usage": {"inputTokens": 1_000_000, "outputTokens": 0},
        }


def _pipeline(client):
    return DocumentPipeline(
        None,
        InMemoryDocumentFiles(),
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


def test_a_refresh_with_nothing_changed_fetches_only_what_it_had_and_reads_nothing(
    service,  # noqa: F811
):
    site = _site()
    sources = _sources(service, site)
    found = sources.create("p", START, "editor")
    sources.preview(_event(found))
    found = sources.get("p", found.id)
    found = sources.start("p", found.id, found.version, [], Caps(usd=100), "editor")
    while sources.crawl(_event(found))["continue"]:
        found = sources.get("p", found.id)
    first = sources.assemble(_event(sources.get("p", found.id)))
    service.prepare({"project_id": "p", "import_id": first["import_id"], "token": first["token"]})
    confirmed = sources.confirm({"project_id": "p", "import_id": first["import_id"]})
    event = {"project_id": "p", "import_id": first["import_id"], "token": confirmed["token"]}
    if service.enqueue(event)["finish"]:
        service.finish(event)
    read_first = list(service.analyses)
    assert read_first and service.imported("p", first["import_id"]).phase == "review"
    # A page appears in the sitemap since: reported, not fetched.
    site.pages[f"{ORIGIN}/docs/sitemap.xml"] = site.pages[f"{ORIGIN}/docs/sitemap.xml"].replace(
        "</urlset>", f"<url><loc>{ORIGIN}/docs/later/</loc></url></urlset>"
    )
    # A page rebuilt: other bytes (a script's version), the same reading.
    site.pages[f"{ORIGIN}/docs/a/"] = site.pages[f"{ORIGIN}/docs/a/"].replace(
        "<body>", "<body><script src='/app.js?v=2'></script>"
    )
    found = sources.get("p", found.id)
    found = sources.refresh("p", found.id, found.version, "editor")
    asked = len(site.asked)
    while sources.crawl(_event(found))["continue"]:
        found = sources.get("p", found.id)
    found = sources.get("p", found.id)
    assert f"{ORIGIN}/docs/later/" not in site.asked[asked:]
    assert found.unchanged == found.fetched and found.new_pages == 1
    again = sources.assemble(_event(found))
    assert again["imported"] and sources.get("p", found.id).measured_usd == 0
    service.prepare({"project_id": "p", "import_id": again["import_id"], "token": again["token"]})
    item = service.imported("p", again["import_id"])
    assert item.unchanged == item.total
    confirmed = sources.confirm({"project_id": "p", "import_id": item.id})
    event = {"project_id": "p", "import_id": item.id, "token": confirmed["token"]}
    if service.enqueue(event)["finish"]:
        service.finish(event)
    # No document read again.
    assert service.analyses == read_first
    report = json.loads(service.files.get_json(f"{source_prefix('p', found.id)}/report.json"))
    assert report["refresh"]["new_pages"] == [f"{ORIGIN}/docs/later/"]
    assert report["refresh"]["fetched_again"] == 0
    assert report["refresh"]["unchanged_by"] == {"hash": found.fetched - 1, "content": 1}


def _overview(asked):
    """The overview call's stand-in: one finding a part, quoting its first statement."""

    def invoke(body):
        asked.append(body)
        if "section_findings" in body:
            findings = body["section_findings"][:1]
        else:
            first = body["sections"][0]
            findings = [
                {
                    "text": f"{first['title']}: {first['statements'][0]['text']}",
                    "quote": {
                        "segment": first["segment"],
                        "quote": first["statements"][0]["quote"],
                    },
                }
            ]
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "input": {
                                    "document_type": "site",
                                    "purpose": "p",
                                    "findings": findings,
                                }
                            }
                        }
                    ]
                }
            },
            "stopReason": "tool_use",
        }

    return invoke


def test_the_site_summary_is_written_from_the_pages_readings_with_their_links(
    service,  # noqa: F811
):
    asked = []
    site = _site()
    sources = _sources(service, site, overview=_overview(asked))
    found = sources.create("p", START, "editor")
    sources.preview(_event(found))
    found = sources.get("p", found.id)
    found = sources.start("p", found.id, found.version, [], Caps(usd=100), "editor")
    while sources.crawl(_event(found))["continue"]:
        found = sources.get("p", found.id)
    done = sources.assemble(_event(sources.get("p", found.id)))
    service.prepare({"project_id": "p", "import_id": done["import_id"], "token": done["token"]})
    confirmed = sources.confirm({"project_id": "p", "import_id": done["import_id"]})
    event = {"project_id": "p", "import_id": done["import_id"], "token": confirmed["token"]}
    if service.enqueue(event)["finish"]:
        service.finish(event)
    fetched = len(site.asked)
    found = sources.get("p", found.id)
    found = sources.ask_summary("p", found.id, found.version)
    assert sources.summarize(_event(found)) == {"continue": False, "round": 1}
    found = sources.get("p", found.id)
    assert found.phase == "imported" and found.summary_key
    written = sources.summary("p", found.id)
    # Its pages were not fetched again, and every finding links the pages it rests on.
    assert len(site.asked) == fetched
    assert written.startswith("# d.example\n")
    assert f"]({ORIGIN}/docs/" in written
    assert asked and all("sections" in b or "section_findings" in b for b in asked)


def test_an_import_stops_at_its_budget_keeping_what_was_read(service):  # noqa: F811
    from application.analysis.deadlines import BUDGET_REACHED
    from application.documents.import_spend import InMemoryImportSpend

    from .test_document_collections import _analyze

    spend = InMemoryImportSpend()
    service.spend = spend
    service.queue.turns.collection_budget = service.over_budget
    # Each document's reading costs a dollar, counted as the pipeline counts its calls.
    service.queue.run = lambda d: (spend.add("p", d.spend_import, 1.0), _analyze(service, d))
    _, item = prepared(service, {f"page-{i}.md": f"# Page {i}\n\nWords {i}." for i in range(4)})
    item = service.records.put_import(item.model_copy(update={"budget_usd": 1.5}), item.version)
    item = service.confirm("p", item.id, item.version, [])
    event = {"project_id": "p", "import_id": item.id, "token": item.run_token}
    if service.enqueue(event)["finish"]:
        service.finish(event)
    item = service.imported("p", item.id)
    assert item.phase == "review" and (item.completed, item.failed) == (2, 2)
    assert item.stopped.startswith(f"[{BUDGET_REACHED}]") and "$2.00" in item.stopped
    documents = {d.source.path: d for d in service.documents.list("p") if d.source}
    assert (
        sorted(d.error for d in documents.values() if d.status == "failed") == [BUDGET_REACHED] * 2
    )
    # What was read before it is published.
    head = service.head("p", item.collection_id)
    assert len(head.document_ids) == 2


def test_each_reading_call_is_counted_for_its_import():
    from application.documents.import_spend import InMemoryImportSpend

    pipeline = _pipeline(_Client())
    pipeline.spend = InMemoryImportSpend()
    pipeline.model_id = "global.anthropic.claude-sonnet-5-5"
    pipeline._read_text(_document("A"), 1, SEGMENT, None)
    # A million input tokens at Sonnet 5.5's price.
    assert pipeline.spend.get("p", "i") == pytest.approx(2.20)
    pipeline._read_text(_document("C"), 1, SEGMENT, None)  # by code: nothing spent
    assert pipeline.spend.get("p", "i") == pytest.approx(2.20)
    # A page a later import reads again is that import's reading, held to its budget: a
    # refresh's $535 were counted to the import the pages first came by (2026-11-30).
    again = _document("A").model_copy(update={"spend_import": "j"})
    pipeline._read_text(again, 1, SEGMENT, None)
    assert pipeline.spend.get("p", "j") == pytest.approx(2.20)
    assert pipeline.spend.get("p", "i") == pytest.approx(2.20)


def test_a_refresh_after_the_dollar_cap_reads_what_was_left_under_larger_caps(
    service,  # noqa: F811
):
    site = _site()
    sources = _sources(service, site)
    found = sources.create("p", START, "editor")
    sources.preview(_event(found))
    found = sources.get("p", found.id)
    found = sources.start("p", found.id, found.version, [], Caps(usd=40), "editor")
    while sources.crawl(_event(found))["continue"]:
        found = sources.get("p", found.id)
    first = sources.assemble(_event(sources.get("p", found.id)))
    service.prepare({"project_id": "p", "import_id": first["import_id"], "token": first["token"]})
    paths = [
        e["path"]
        for e in service.manifest(service.imported("p", first["import_id"]))["units"]
        if e["path"].endswith(".md")
    ]
    # Its reading stopped at the cap: one page left unread (failed), the import says why.
    left = paths[0]
    service.failing = {left}
    confirmed = sources.confirm({"project_id": "p", "import_id": first["import_id"]})
    event = {"project_id": "p", "import_id": first["import_id"], "token": confirmed["token"]}
    if service.enqueue(event)["finish"]:
        service.finish(event)
    item = service.imported("p", first["import_id"])
    stopped = "[job.budget_reached] 모델 비용 $40.57가 상한 $40.00에 닿았습니다."
    service.records.put_import(item.model_copy(update={"stopped": stopped}), item.version)
    assert sources.view("p", found.id, details=False)["stopped"] == stopped
    read_first = list(service.analyses)
    service.failing = set()
    found = sources.get("p", found.id)
    found = sources.refresh("p", found.id, found.version, "editor", Caps(usd=200))
    assert found.caps.usd == 200
    while sources.crawl(_event(found))["continue"]:
        found = sources.get("p", found.id)
    again = sources.assemble(_event(sources.get("p", found.id)))
    assert service.imported("p", again["import_id"]).budget_usd == 200
    service.prepare({"project_id": "p", "import_id": again["import_id"], "token": again["token"]})
    confirmed = sources.confirm({"project_id": "p", "import_id": again["import_id"]})
    event = {"project_id": "p", "import_id": again["import_id"], "token": confirmed["token"]}
    if service.enqueue(event)["finish"]:
        service.finish(event)
    # Only the page left unread is read; the others stay as they were read.
    assert service.analyses[len(read_first) :] == [left]
    assert sources.view("p", found.id, details=False)["stopped"] == ""
