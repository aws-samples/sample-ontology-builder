import pytest

from knoria_api.access import Role
from knoria_api.document_pipeline import DocumentPipeline, InlineDocumentStarter
from knoria_api.document_store import original_key
from knoria_core.documents.model import PageAnalysis

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
MEMO = """# 운영 정책

라이브운영팀은 game_01_ko 나이트메어를 운영한다.

## 용어

NPU는 첫 결제일이 기준일인 유저를 말한다.
"""

EXTRACTION = {
    "summary": "운영 정책과 용어",
    "entities": [
        {
            "ref": "e1",
            "name": "game_01_ko 나이트메어",
            "concept": "game",
            "new_concept": {"name": "game", "label": "게임", "description": "회사의 게임"},
            "mentions": [{"segment": 0, "quote": "game_01_ko 나이트메어를"}],
        },
        {
            "ref": "e2",
            "name": "라이브운영팀",
            "concept": "team",
            "new_concept": {"name": "team", "label": "팀", "description": "조직 단위"},
            "mentions": [{"segment": 0, "quote": "라이브운영팀은"}],
        },
    ],
    "relations": [
        {
            "subject": "e2",
            "predicate": "operates",
            "new_relation": {
                "name": "operates",
                "label": "운영한다",
                "domain": "team",
                "range": "game",
            },
            "object": "e1",
            "quote": {"segment": 0, "quote": "운영한다"},
        }
    ],
    "statements": [
        {
            "kind": "definition",
            "term": "NPU",
            "text": "NPU는 첫 결제일이 기준일인 유저다.",
            "quote": {"segment": 1, "quote": "NPU는 첫 결제일이 기준일인 유저"},
        }
    ],
}


def fake_invoke(body):
    return {"output": {"message": {"content": [{"toolUse": {"input": EXTRACTION}}]}}}


@pytest.fixture
def documents_app(app):
    """The app, reading documents with a fake model."""
    app.state.document_starter = InlineDocumentStarter(
        DocumentPipeline(
            app.state.documents,
            app.state.document_files,
            app.state.artifacts,
            app.state.knowledge,
            app.state.knowledge_changes,
            "test-model",
            read_fn=lambda png, reference: "",
            invoke=fake_invoke,
            page_fn=lambda segment, image: PageAnalysis(summary=f"{segment.index}쪽 요약"),
        )
    )
    return app


@pytest.fixture
def project_id(documents_app, client, as_user):
    app = documents_app
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    client.post(
        f"/projects/{project}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    return project


def upload(app, client, project_id, as_user, name="memo.md"):
    [ticket] = client.post(
        f"/projects/{project_id}/documents", json={"files": [name]}, headers=as_user("alice")
    ).json()["uploads"]
    document = ticket["document"]
    app.state.document_files.write(
        original_key(app.state.documents.get(project_id, document["id"])),
        MEMO.encode(),
        "text/markdown",
    )
    return document["id"]


def test_a_document_is_analyzed_into_assertions_with_their_words(app, client, project_id, as_user):
    document_id = upload(app, client, project_id, as_user)
    done = client.post(
        f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
    ).json()
    assert (done["status"], done["segments"], done["analysis_version"]) == ("analyzed", 2, 1)
    assert done["concepts"] == {"game": 1, "team": 1} and done["summary"]

    base = f"/projects/{project_id}/documents/{document_id}"
    segments = client.get(f"{base}/segments", headers=as_user("vera")).json()
    assert segments["total"] == 2 and segments["segments"][1]["title"] == "용어"
    assert segments["segments"][1]["analysis"]["summary"] == "1쪽 요약"
    outline = client.get(f"{base}/outline", headers=as_user("vera")).json()
    assert [(i["index"], i["title"], i["summary"]) for i in outline["items"]] == [
        (0, "운영 정책", "0쪽 요약"),
        (1, "용어", "1쪽 요약"),
    ]
    assert outline["items"][0]["evidence"] == 3 and outline["items"][1]["evidence"] == 1
    analysis = client.get(f"{base}/analysis", headers=as_user("vera")).json()
    game = next(e for e in analysis["entities"] if e["name"] == "game_01_ko 나이트메어")
    mention = game["mentions"][0]
    text = segments["segments"][0]["text"]
    assert text[mention["start"] : mention["end"]] == "game_01_ko 나이트메어를"
    assert analysis["relations"][0]["proposed_predicate"] is True

    [change] = [
        c
        for c in client.get(
            f"/projects/{project_id}/knowledge/changes", headers=as_user("alice")
        ).json()["changes"]
        if c["origin"] == f"document:{document_id}"
    ]
    kinds = [c["kind"] for c in change["changes"]]
    assert kinds.count("concept.add") >= 1 and "relation_type.add" in kinds
    assert "term.add" in kinds


def test_approved_kinds_are_recognized_when_analyzed_again(app, client, project_id, as_user):
    document_id = upload(app, client, project_id, as_user)
    base = f"/projects/{project_id}/documents/{document_id}"
    client.post(f"{base}/complete", headers=as_user("alice"))
    [change] = [
        c
        for c in client.get(
            f"/projects/{project_id}/knowledge/changes", headers=as_user("alice")
        ).json()["changes"]
        if c["origin"] == f"document:{document_id}"
    ]
    applied = client.post(
        f"/projects/{project_id}/knowledge/changes/{change['id']}/apply", headers=as_user("alice")
    )
    assert applied.status_code == 200, applied.text
    knowledge = client.get(f"/projects/{project_id}/knowledge", headers=as_user("alice")).json()
    assert [r["name"] for r in knowledge["snapshot"]["relation_types"]] == ["operates"]
    assert any(c["name"] == "team" for c in knowledge["snapshot"]["concepts"])

    again = client.post(f"{base}/reanalyze", headers=as_user("alice")).json()
    assert again["analysis_version"] == 2
    analysis = client.get(f"{base}/analysis", headers=as_user("vera")).json()
    assert analysis["relations"][0]["proposed_predicate"] is False
    assert client.get(f"{base}/analysis?version=1", headers=as_user("vera")).status_code == 200


def test_viewers_read_editors_upload_and_unknown_formats_are_refused(
    app, client, project_id, as_user
):
    refused = client.post(
        f"/projects/{project_id}/documents", json={"files": ["a.md"]}, headers=as_user("vera")
    )
    assert refused.status_code == 403
    unknown = client.post(
        f"/projects/{project_id}/documents", json={"files": ["a.exe"]}, headers=as_user("alice")
    )
    assert unknown.status_code == 422
    [ticket] = client.post(
        f"/projects/{project_id}/documents", json={"files": ["a.md"]}, headers=as_user("alice")
    ).json()["uploads"]
    missing = client.post(
        f"/projects/{project_id}/documents/{ticket['document']['id']}/complete",
        headers=as_user("alice"),
    )
    assert missing.status_code == 422


def test_a_deleted_document_takes_its_files_with_it(app, client, project_id, as_user):
    document_id = upload(app, client, project_id, as_user)
    base = f"/projects/{project_id}/documents/{document_id}"
    client.post(f"{base}/complete", headers=as_user("alice"))
    assert client.delete(base, headers=as_user("alice")).status_code == 204
    assert client.get(base, headers=as_user("alice")).status_code == 404
    assert not any(document_id in key for key in app.state.document_files.items)


def test_a_scanned_page_gets_its_words_read_and_its_lines_placed(app, client, project_id, as_user):
    import io

    from PIL import Image

    from knoria_core.documents.model import Box

    app.state.document_starter._pipeline.read_fn = lambda png, reference: (
        "라이브운영팀은 game_01_ko 나이트메어를 운영한다.\n"
        "NPU는 첫 결제일이 기준일인 유저를 말한다."
    )
    app.state.document_starter._pipeline.ocr_fn = lambda key: [
        (Box(left=0.1, top=0.2, width=0.6, height=0.05), "라이브운영팀은 game_01_ko"),
        (Box(left=0.1, top=0.3, width=0.6, height=0.05), "NPU는 첫 결제일"),
    ]
    out = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(out, format="PNG")
    [ticket] = client.post(
        f"/projects/{project_id}/documents", json={"files": ["scan.png"]}, headers=as_user("alice")
    ).json()["uploads"]
    document_id = ticket["document"]["id"]
    app.state.document_files.write(
        original_key(app.state.documents.get(project_id, document_id)), out.getvalue(), "image/png"
    )
    base = f"/projects/{project_id}/documents/{document_id}"
    client.post(f"{base}/complete", headers=as_user("alice"))
    assert client.get(f"{base}/pages/0", headers=as_user("vera")).status_code == 200
    analysis = client.get(f"{base}/analysis", headers=as_user("vera")).json()
    team = next(e for e in analysis["entities"] if e["name"] == "라이브운영팀")
    assert team["mentions"][0]["box"]["top"] == 0.2


def test_a_member_kept_to_part_of_the_data_reads_no_documents(app, client, project_id, as_user):
    from knoria_core.query.firewall import DataScope

    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    base = f"/projects/{project_id}/documents"
    assert client.get(base, headers=as_user("vera")).status_code == 200
    app.state.projects.set_scope(project_id, "vera", DataScope(tables=frozenset({"dw.sales"})))
    assert client.get(base, headers=as_user("vera")).status_code == 403


def test_a_document_too_large_to_analyze_is_refused_and_not_kept(app, client, project_id, as_user):
    app.state.document_max_bytes = 10
    document_id = upload(app, client, project_id, as_user)
    refused = client.post(
        f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
    )
    assert refused.status_code == 413 and "최대" in refused.json()["detail"]
    assert app.state.documents.get(project_id, document_id) is None


def test_a_batch_whose_extraction_crashed_is_left_out_and_said_the_others_are_published(
    documents_app, client, project_id, as_user, monkeypatch
):
    """As the state machine's Map catches an item (a worker timed out): that batch is
    failed with the error, the document is analyzed from the others and says which."""
    from knoria_api import document_pipeline

    monkeypatch.setattr(document_pipeline, "BATCH_SEGMENTS", 1)  # one segment a batch
    pipeline = documents_app.state.document_starter._pipeline
    read = pipeline.page_fn

    def crashes(segment, image):
        if segment.index == 1:
            raise TimeoutError("Task timed out after 900.00 seconds")
        return read(segment, image)

    monkeypatch.setattr(pipeline, "page_fn", crashes)
    document_id = upload(documents_app, client, project_id, as_user)
    done = client.post(
        f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
    ).json()

    assert done["status"] == "analyzed"
    # Batches count from 1: the second segment is the second batch.
    assert list(done["failed_batches"]) == ["2"] and "timed out" in done["failed_batches"]["2"]


def test_a_batch_extracted_twice_is_counted_once(documents_app):
    from datetime import UTC, datetime

    from knoria_core.documents.model import Document

    documents = documents_app.state.documents
    documents.put(
        Document(
            id="document-1",
            project_id="p",
            name="memo.md",
            media_type="text/markdown",
            size=1,
            status="processing",
            uploaded_by="alice",
            uploaded_at=datetime.now(UTC),
        )
    )
    for batch in (0, 0, 1):
        documents.add_extracted("p", "document-1", 5, batch)
    assert documents.get("p", "document-1").extracted == 10


def test_a_reanalysis_with_a_batch_that_crashed_keeps_the_analysis_before_it(
    documents_app, client, project_id, as_user, monkeypatch
):
    """The document's graph is one per analysis, and batches are cut anew each time: a
    batch's facts cannot be carried alone. So a re-analysis a batch failed publishes
    nothing: the analysis before stays, and the document says which batches failed."""
    from knoria_api import document_pipeline

    monkeypatch.setattr(document_pipeline, "BATCH_SEGMENTS", 1)
    document_id = upload(documents_app, client, project_id, as_user)
    base = f"/projects/{project_id}/documents/{document_id}"
    first = client.post(f"{base}/complete", headers=as_user("alice")).json()
    assert (first["analysis_version"], first["failed_batches"]) == (1, {})
    before = client.get(f"{base}/analysis", headers=as_user("alice")).json()

    pipeline = documents_app.state.document_starter._pipeline
    read = pipeline.page_fn

    def crashes(segment, image):
        if segment.index == 1:
            raise TimeoutError("Task timed out after 900.00 seconds")
        return read(segment, image)

    monkeypatch.setattr(pipeline, "page_fn", crashes)
    again = client.post(f"{base}/reanalyze", headers=as_user("alice"))
    assert again.status_code < 300
    now = client.get(base, headers=as_user("alice")).json()

    assert now["status"] == "analyzed" and now["analysis_version"] == 1
    assert list(now["failed_batches"]) == ["2"]
    assert client.get(f"{base}/analysis", headers=as_user("alice")).json() == before


def test_a_document_analysed_again_twice_at_once_is_analysed_once(
    documents_app, client, project_id, as_user, monkeypatch
):
    """Both read it analyzed, both started it: two pipelines over one document. Now the
    start is written only while the document is as it was read: the other is refused."""
    import threading

    document_id = upload(documents_app, client, project_id, as_user)
    base = f"/projects/{project_id}/documents/{document_id}"
    client.post(f"{base}/complete", headers=as_user("alice"))
    documents = documents_app.state.documents
    both_read = threading.Barrier(2)
    read = documents.get

    reads = []

    def get_then_wait(*args):
        found = read(*args)
        reads.append(1)
        if len(reads) <= 2:  # the two requests' first reads meet here
            both_read.wait(5)
        return found

    started = []
    starter = documents_app.state.document_starter
    monkeypatch.setattr(starter, "start", lambda document: started.append(document.id))
    monkeypatch.setattr(documents, "get", get_then_wait)
    answers = []
    threads = [
        threading.Thread(
            target=lambda: answers.append(
                client.post(f"{base}/reanalyze", headers=as_user("alice"))
            )
        )
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)

    assert sorted(a.status_code for a in answers) == [200, 409]
    assert started == [document_id]
    refused = next(a for a in answers if a.status_code == 409)
    assert refused.json()["detail"]["code"] == "document.busy"
