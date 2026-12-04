import json

import pytest

from adapters.models.document_pipeline import document_client
from adapters.warehouse.analysis import source_query
from application.documents.document_pipeline import DocumentPipeline, InlineDocumentStarter
from application.documents.document_store import original_key
from application.projects.access import Role
from core.documents.model import PageAnalysis
from core.tests.header_fake import answer as header_answer

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
MEMO = """# 운영 정책

라이브운영팀은 아스트라리 나이트메어를 운영한다.

## 용어

NPU는 첫 결제일이 기준일인 유저를 말한다.
"""

EXTRACTION = {
    "summary": "운영 정책과 용어",
    "entities": [
        {
            "ref": "e1",
            "name": "아스트라리 나이트메어",
            "concept": "game",
            "new_concept": {"name": "game", "label": "게임", "description": "회사의 게임"},
            "mentions": [{"segment": 0, "quote": "아스트라리 나이트메어를"}],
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
def documents_app(app, reading_fake):
    """The app, reading documents with a fake model."""
    pipeline = DocumentPipeline(
        app.state.documents,
        app.state.document_files,
        app.state.artifacts,
        app.state.knowledge,
        "test-model",
        read_fn=lambda png, reference: "",
        invoke=fake_invoke,
        header_invoke=header_answer,
        page_fn=lambda segment, image: PageAnalysis(summary=f"{segment.index}쪽 요약"),
        query_factory=source_query,
        model_client=document_client,
        source_knowledge=app.state.source_knowledge,
        expansion=app.state.expansion_intake,
    )
    pipeline.read_text = reading_fake(pipeline)
    app.state.document_starter = InlineDocumentStarter(pipeline)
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


def upload(app, client, project_id, as_user, name="memo.md", body=MEMO):
    [ticket] = client.post(
        f"/projects/{project_id}/documents", json={"files": [name]}, headers=as_user("alice")
    ).json()["uploads"]
    document = ticket["document"]
    app.state.document_files.write(
        original_key(app.state.documents.get(project_id, document["id"])),
        body.encode(),
        "text/markdown",
    )
    return document["id"]


def test_all_definitions_survive_and_competing_choices_cannot_be_applied_together(
    app, client, project_id, as_user
):
    from core.documents.extract import ExtractedStatement, Extraction, Quote
    from core.documents.reading import SegmentReading

    summaries = []
    invented = "요약에만 있고 원문에는 없는 문장이다."

    def read(segment, context, whole):
        meaning = (
            "AU는 최근 30일 로그인한 사용자다."
            if "30일" in segment.text
            else "AU는 최근 7일 로그인한 사용자다."
        )
        return SegmentReading(
            page=PageAnalysis(summary=f"{meaning} {invented}"),
            pieces=[
                (
                    [segment],
                    Extraction(
                        summary=meaning,
                        statements=[
                            ExtractedStatement(
                                kind="definition",
                                term="AU",
                                text=meaning,
                                quote=Quote(segment=segment.index, quote=meaning),
                            )
                        ],
                    ),
                )
            ],
        )

    def summary(body):
        summaries.append(body)
        sections = body["sections"]
        assert all("text" not in section for section in sections)
        findings = [
            {
                "text": section["statements"][0]["text"],
                "quote": {
                    "segment": section["segment"],
                    "quote": section["statements"][0]["quote"],
                },
            }
            for section in sections[:2]
        ]
        findings.append({"text": invented, "quote": {"segment": 0, "quote": invented}})
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "input": {
                                    "document_type": "정의 비교",
                                    "purpose": "서로 다른 기간 정의 확인",
                                    "findings": findings,
                                }
                            }
                        }
                    ]
                }
            }
        }

    pipeline = app.state.document_starter._pipeline
    pipeline.read_text = read
    pipeline.summary_invoke = summary
    body = (
        "# A\nAU는 최근 7일 로그인한 사용자다.\n\n"
        "# B\nAU는 최근 30일 로그인한 사용자다.\n\n"
        "# C\nAU는 최근 7일 로그인한 사용자다."
    )
    document = upload(app, client, project_id, as_user, body=body)
    completed = client.post(
        f"/projects/{project_id}/documents/{document}/complete", headers=as_user("alice")
    )
    assert completed.json()["status"] == "analyzed", completed.text
    analysis = client.get(
        f"/projects/{project_id}/documents/{document}/analysis", headers=as_user("alice")
    ).json()
    assert len([s for s in analysis["statements"] if s["term"] == "AU"]) == 3
    assert len(summaries) == 1
    assert len(analysis["overview"]["findings"]) == 2
    assert analysis["overview"]["issues"]
    assert all(finding["text"] != invented for finding in analysis["overview"]["findings"])
    assert not app.state.knowledge_changes.pending(project_id)
    graph = client.get(
        f"/projects/{project_id}/knowledge/source-graph", headers=as_user("alice")
    ).json()
    assert len([node for node in graph["nodes"] if node["label"] == "AU"]) == 2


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
    game = next(e for e in analysis["entities"] if e["name"] == "아스트라리 나이트메어")
    mention = game["mentions"][0]
    text = segments["segments"][0]["text"]
    assert text[mention["start"] : mention["end"]] == "아스트라리 나이트메어를"
    assert analysis["relations"][0]["proposed_predicate"] is True
    assert not app.state.knowledge_changes.pending(project_id)
    graph = client.get(
        f"/projects/{project_id}/knowledge/source-graph", headers=as_user("vera")
    ).json()
    assert graph["has_usable_knowledge"]
    assert any(edge["predicate"] == "operates" for edge in graph["edges"])
    assert all(node["basis"] == "source" for node in graph["nodes"])
    assert any(node["kind"] == "statement" and node["label"] == "NPU" for node in graph["nodes"])


def test_evidence_membership_is_published_only_after_graph_load_and_hidden_from_responses(
    app, client, project_id, as_user
):
    from rdflib import Graph

    from core.documents.evidence_index import graph_membership, membership_key

    loaded = []
    pipeline = app.state.document_starter._pipeline

    def load(project, document_id, key, version):
        current = app.state.documents.get(project, document_id)
        assert current.evidence_index is None
        assert current.analysis_version is None
        graph = Graph().parse(data=app.state.document_files.get_json(key), format="turtle")
        loaded.append(graph_membership(graph, project, document_id, version))

    pipeline.graph_loader = load
    document_id = upload(app, client, project_id, as_user)
    base = f"/projects/{project_id}/documents"
    completed = client.post(f"{base}/{document_id}/complete", headers=as_user("alice")).json()
    stored = app.state.documents.get(project_id, document_id)
    assert stored.status == "analyzed"
    assert stored.evidence_index == loaded[0]
    assert membership_key("term", "NPU") in stored.evidence_index.keys
    for response in [
        completed,
        client.get(f"{base}/{document_id}", headers=as_user("vera")).json(),
        client.get(base, headers=as_user("vera")).json()["documents"][0],
    ]:
        assert "evidence_index" not in response


@pytest.mark.parametrize("published_before", [False, True])
def test_failed_graph_publication_never_publishes_a_negative_membership_receipt(
    app, client, project_id, as_user, published_before
):
    pipeline = app.state.document_starter._pipeline
    document_id = upload(app, client, project_id, as_user)
    base = f"/projects/{project_id}/documents/{document_id}"
    previous = None
    if published_before:
        pipeline.graph_loader = lambda *_: None
        client.post(f"{base}/complete", headers=as_user("alice"))
        previous = app.state.documents.get(project_id, document_id).evidence_index
        assert previous is not None

    def failed(*_):
        raise TimeoutError("graph not confirmed")

    pipeline.graph_loader = failed
    client.post(
        f"{base}/{'reanalyze' if published_before else 'complete'}", headers=as_user("alice")
    )
    stored = app.state.documents.get(project_id, document_id)
    assert stored.status == "failed"
    assert stored.analysis_version == (1 if published_before else None)
    assert stored.evidence_index == previous


def test_documents_build_first_knowledge_without_a_database_then_keep_it_when_a_database_arrives(
    documents_app, client, as_user
):
    app = documents_app
    project = client.post(
        "/projects", json={"name": "Documents first"}, headers=as_user("alice")
    ).json()["id"]
    document = upload(app, client, project, as_user)
    completed = client.post(
        f"/projects/{project}/documents/{document}/complete", headers=as_user("alice")
    )
    assert completed.status_code == 200 and completed.json()["analysis_version"] == 1
    root = f"/projects/{project}/knowledge"
    assert app.state.knowledge.active(project) is None
    evidence = client.get(root + "/evidence", headers=as_user("alice"))
    assert evidence.status_code == 200 and evidence.json()["definitions"] == []
    assert (
        client.get(root + "/changes?status=pending", headers=as_user("alice")).json()["changes"]
        == []
    )
    graph = client.get(root + "/source-graph", headers=as_user("alice"))
    assert graph.status_code == 200, graph.text
    first = graph.json()
    assert first["canonical_version"] is None and first["has_usable_knowledge"]
    assert {node["concept"] for node in first["nodes"]} >= {"game", "team"}
    assert any(edge["predicate"] == "operates" for edge in first["edges"])
    assert client.get(root + "/decisions", headers=as_user("alice")).json()["total"] == 0
    options = client.get(f"/projects/{project}/chat/question-options", headers=as_user("alice"))
    assert options.json()["agent_chat"] is True
    added = client.post(
        f"/projects/{project}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    assert added.status_code == 201, added.text
    assert app.state.knowledge.active(project).tables > 0
    after = client.get(root + "/source-graph", headers=as_user("alice")).json()
    assert after["canonical_version"] is not None
    assert {node["id"] for node in after["nodes"]} == {node["id"] for node in first["nodes"]}
    assert after["source_revisions"] == first["source_revisions"]
    from application.knowledge.knowledge_store import load_snapshot

    known = load_snapshot(app.state.artifacts, app.state.knowledge.active(project))
    table = next(table for table in known.tables if table.columns)
    concept = next(node for node in after["nodes"] if node["kind"] == "concept")
    body = {
        "document_id": document,
        "analysis_version": 1,
        "page": concept["page"],
        "node": concept["id"],
        "concept": "document_concept",
        "new_concept": True,
        "table": table.id,
        "columns": [table.columns[0].name],
        "base_version": known.version,
    }
    prepared = client.post(root + "/source-graph/mapping", json=body, headers=as_user("alice"))
    assert prepared.status_code == 200, prepared.text
    assert prepared.json()["status"] == "pending"
    assert prepared.json()["evidence_by_change"]
    assert app.state.knowledge.active(project).version == known.version
    assert (
        client.post(root + "/source-graph/mapping", json=body, headers=as_user("alice")).json()[
            "id"
        ]
        == prepared.json()["id"]
    )
    applied = client.post(
        root + f"/changes/{prepared.json()['id']}/apply", headers=as_user("alice")
    )
    assert applied.status_code == 200, applied.text
    mapped = client.get(
        root + "/source-graph/evidence",
        params={
            "document_id": document,
            "version": 1,
            "page": concept["page"],
            "node": concept["id"],
        },
        headers=as_user("alice"),
    ).json()
    assert mapped["mapping"]["concept"] == "document_concept"
    assert (
        client.get(f"/projects/{project}/chat/question-options", headers=as_user("alice")).json()[
            "agent_chat"
        ]
        is True
    )


def test_approved_kinds_are_recognized_when_analyzed_again(app, client, project_id, as_user):
    document_id = upload(app, client, project_id, as_user)
    base = f"/projects/{project_id}/documents/{document_id}"
    client.post(f"{base}/complete", headers=as_user("alice"))
    # Approved as a person's edit (a document's own proposals ask nothing by themselves).
    applied = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={
            "changes": [
                {
                    "kind": "concept.add",
                    "name": "game",
                    "label": "게임",
                    "description": "회사의 게임",
                },
                {"kind": "concept.add", "name": "team", "label": "팀", "description": "조직 단위"},
                {
                    "kind": "relation_type.add",
                    "relation": {
                        "name": "operates",
                        "label": "운영한다",
                        "domain": "team",
                        "range": "game",
                    },
                },
            ],
            "apply": True,
        },
        headers=as_user("alice"),
    )
    assert applied.status_code == 201, applied.text
    knowledge = client.get(
        f"/projects/{project_id}/knowledge/pages", headers=as_user("alice")
    ).json()["data"]
    assert [r["name"] for r in knowledge["snapshot"]["relation_types"]] == ["operates"]
    assert any(c["name"] == "team" for c in knowledge["snapshot"]["concepts"])

    again = client.post(f"{base}/reanalyze", headers=as_user("alice")).json()
    assert again["analysis_version"] == 2
    analysis = client.get(f"{base}/analysis", headers=as_user("vera")).json()
    assert analysis["relations"][0]["proposed_predicate"] is False
    assert client.get(f"{base}/analysis?version=1", headers=as_user("vera")).status_code == 200


def test_a_reanalysis_reads_with_the_editors_instructions_and_only_that_once(
    documents_app, client, project_id, as_user
):
    pipeline = documents_app.state.document_starter._pipeline
    seen, reading = [], pipeline.read_text

    def read(segment, context, whole):
        seen.append(segment.document_context.get("reader_instructions"))
        return reading(segment, context, whole)

    pipeline.read_text = read
    document_id = upload(documents_app, client, project_id, as_user)
    base = f"/projects/{project_id}/documents/{document_id}"
    client.post(f"{base}/complete", headers=as_user("alice"))
    assert seen and set(seen) == {None}

    seen.clear()
    again = client.post(
        f"{base}/reanalyze", json={"instructions": "  표의 각주까지  "}, headers=as_user("alice")
    )
    assert again.status_code == 200, again.text
    assert seen and set(seen) == {"표의 각주까지"}

    seen.clear()
    client.post(f"{base}/reanalyze", headers=as_user("alice"))
    assert seen and set(seen) == {None}  # a reanalysis without them reads as before

    too_long = client.post(
        f"{base}/reanalyze", json={"instructions": "가" * 2001}, headers=as_user("alice")
    )
    assert too_long.status_code == 422
    viewer = client.post(f"{base}/reanalyze", json={"instructions": "x"}, headers=as_user("vera"))
    assert viewer.status_code == 403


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
    graph_path = f"/projects/{project_id}/knowledge/source-graph"
    before = client.get(graph_path, headers=as_user("alice")).json()
    assert before["nodes"]
    node = before["nodes"][0]
    assert client.delete(base, headers=as_user("alice")).status_code == 204
    assert client.get(base, headers=as_user("alice")).status_code == 404
    assert not any(document_id in key for key in app.state.document_files.items)
    assert client.get(graph_path, headers=as_user("alice")).json()["nodes"] == []
    assert (
        client.get(
            graph_path + "/evidence",
            params={
                "document_id": document_id,
                "version": 1,
                "page": 0,
                "node": node["id"],
            },
            headers=as_user("alice"),
        ).status_code
        == 404
    )


def test_a_scanned_page_gets_its_words_read_and_its_lines_placed(app, client, project_id, as_user):
    import io

    from PIL import Image

    from core.documents.model import Box

    app.state.document_starter._pipeline.read_fn = lambda png, reference: (
        "라이브운영팀은 아스트라리 나이트메어를 운영한다.\n"
        "NPU는 첫 결제일이 기준일인 유저를 말한다."
    )
    app.state.document_starter._pipeline.ocr_fn = lambda key: [
        (Box(left=0.1, top=0.2, width=0.6, height=0.05), "라이브운영팀은 아스트라리"),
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
    from core.query.firewall import DataScope

    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    base = f"/projects/{project_id}/documents"
    assert client.get(base, headers=as_user("vera")).status_code == 200
    app.state.projects.set_scope(project_id, "vera", DataScope(tables=frozenset({"dw.sales"})))
    limited = client.get(base, headers=as_user("vera"))
    assert limited.status_code == 200
    assert limited.json()["documents"] == []
    graph = f"/projects/{project_id}/knowledge/source-graph"
    assert client.get(graph, headers=as_user("vera")).status_code == 403
    assert (
        client.get(
            graph + "/evidence",
            params={
                "document_id": "any",
                "version": 1,
                "page": 0,
                "node": "any",
            },
            headers=as_user("vera"),
        ).status_code
        == 403
    )


def test_document_access_remains_false_for_nonmembers_and_deleted_members(app, project_id):
    from datetime import UTC, datetime

    from core.documents.model import Document
    from core.query.firewall import EVERYTHING

    document = Document(
        id="document-private",
        project_id=project_id,
        name="Guide",
        media_type="text/plain",
        uploaded_by="alice",
        uploaded_at=datetime.now(UTC),
    )
    access = app.state.document_access
    assert access.allows(project_id, "alice", document)
    assert not access.allows(project_id, "outsider", document)
    # A caller-supplied whole-data scope does not make a nonmember a document reader.
    assert not access.policy(project_id, "outsider", scope=EVERYTHING).allows(document)
    app.state.projects.close(project_id)
    assert not access.allows(project_id, "alice", document)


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
    from application.documents import document_pipeline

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


def test_a_text_segment_cut_at_the_output_ceiling_is_read_in_halves_and_published_whole(
    documents_app, client, project_id, as_user, monkeypatch
):
    """A text segment is read and extracted in one call (core.documents.reading); its
    answer cut at maxTokens (the structured answer left as its cut text, stopReason
    kept), it is read again a half of its text at a time: nothing fails, nothing is lost."""
    import json as jsonlib
    from types import SimpleNamespace

    pipeline = documents_app.state.document_starter._pipeline
    first = "라이브운영팀은 아스트라리 나이트메어를 운영한다. " * 40
    second = "NPU는 첫 결제일이 기준일인 유저를 말한다. " * 40
    asked = []

    def converse(**request):
        [segment] = jsonlib.loads(request["messages"][0]["content"][0]["text"])["segments"]
        text = segment["text"]
        asked.append(len(text))
        if "운영한다" in text and "NPU" in text:
            cut = {"text": '{"summary": "운영 정책과'}
            return {"output": {"message": {"content": [cut]}}, "stopReason": "max_tokens"}
        said = {
            "summary": "조각의 반",
            "key_information": ["담당: 라이브운영팀"] if "운영한다" in text else ["NPU"],
            "entities": EXTRACTION["entities"] if "운영한다" in text else [],
            "relations": EXTRACTION["relations"] if "운영한다" in text else [],
            "statements": [
                {**EXTRACTION["statements"][0], "quote": "NPU는 첫 결제일이 기준일인 유저"}
            ]
            if "NPU" in text
            else [],
        }
        return {"output": {"message": {"content": [{"toolUse": {"input": said}}]}}}

    monkeypatch.setattr(pipeline, "read_text", None)
    monkeypatch.setattr(pipeline, "model_client", lambda: SimpleNamespace(converse=converse))
    document_id = upload(
        documents_app, client, project_id, as_user, body=f"# 운영 정책\n\n{first}\n\n{second}"
    )
    done = client.post(
        f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
    ).json()

    assert len(asked) == 3 and asked[1] + asked[2] >= asked[0] - 2
    assert (done["status"], done["failed_batches"], done["error"]) == ("analyzed", {}, "")
    assert done["concepts"] == {"game": 1, "team": 1}
    base = f"/projects/{project_id}/documents/{document_id}"
    [segment] = client.get(f"{base}/segments?start=0", headers=as_user("vera")).json()["segments"]
    # One page reading, of both halves: what each said (its statements), and both summaries.
    assert segment["analysis"]["key_information"] == ["NPU는 첫 결제일이 기준일인 유저다."]
    assert segment["analysis"]["summary"] == "조각의 반 조각의 반"


def test_a_batch_extracted_twice_is_counted_once(documents_app):
    from datetime import UTC, datetime

    from core.documents.model import Document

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
    from application.documents import document_pipeline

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


def scanned(pages: int) -> bytes:
    """A PDF of `pages` pages with no text layer: each is read from its image."""
    import pypdfium2

    pdf = pypdfium2.PdfDocument.new()
    for _ in range(pages):
        pdf.new_page(300, 400)
    import io

    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


def upload_scan(app, client, project_id, as_user, pages: int) -> str:
    [ticket] = client.post(
        f"/projects/{project_id}/documents", json={"files": ["scan.pdf"]}, headers=as_user("alice")
    ).json()["uploads"]
    document = app.state.documents.get(project_id, ticket["document"]["id"])
    app.state.document_files.write(original_key(document), scanned(pages), "application/pdf")
    return document.id


def test_a_scanned_page_is_read_once_so_a_run_cut_short_goes_on_from_where_it_was(
    documents_app, client, project_id, as_user, monkeypatch
):
    """Each page is read on its own (the state machine's ReadPages, a Map): a run whose
    worker died after two pages reads the third alone when it is asked again, and an
    analysis again reads none."""
    from application.documents import document_pipeline

    monkeypatch.setattr(document_pipeline, "PAGE_WORKERS", 1)  # the pages in order
    pipeline = documents_app.state.document_starter._pipeline
    read, failing = [], {"page": 2}

    def reading(png, reference):
        if len(read) == failing["page"]:
            failing["page"] = -1
            raise TimeoutError("Task timed out after 900.00 seconds")
        read.append(1)
        return f"{len(read)}쪽 글"

    monkeypatch.setattr(pipeline, "read_fn", reading)
    document_id = upload_scan(documents_app, client, project_id, as_user, pages=3)
    base = f"/projects/{project_id}/documents/{document_id}"
    first = client.post(f"{base}/complete", headers=as_user("alice")).json()
    assert first["status"] == "failed" and len(read) == 2

    again = client.post(f"{base}/reanalyze", headers=as_user("alice")).json()
    assert again["status"] == "analyzed" and len(read) == 3  # the third page alone
    client.post(f"{base}/reanalyze", headers=as_user("alice"))
    assert len(read) == 3  # read once for good


def test_a_document_past_the_pages_it_may_have_is_refused_by_its_code(
    documents_app, client, project_id, as_user, monkeypatch
):
    from core.documents import prepare

    monkeypatch.setattr(prepare, "MAX_PAGES", 2)
    document_id = upload_scan(documents_app, client, project_id, as_user, pages=3)
    done = client.post(
        f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
    ).json()

    assert done["status"] == "failed" and "document.too_many_pages" in done["error"]


def test_a_page_read_by_another_reader_or_of_another_file_is_read_again(
    documents_app, client, project_id, as_user, monkeypatch, caplog
):
    """A read is kept only while what read it (the vision model, its prompt, the OCR
    image) and what it read (the file, which a still valid upload URL could replace) are
    the same: an upgrade reaches the documents analysed before it."""
    import logging

    from application.documents import document_pipeline

    pipeline = documents_app.state.document_starter._pipeline
    read = []
    monkeypatch.setattr(pipeline, "read_fn", lambda png, reference: read.append(1) or "글")
    document_id = upload_scan(documents_app, client, project_id, as_user, pages=2)
    base = f"/projects/{project_id}/documents/{document_id}"
    client.post(f"{base}/complete", headers=as_user("alice"))
    assert len(read) == 2
    client.post(f"{base}/reanalyze", headers=as_user("alice"))
    assert len(read) == 2  # the same reader, the same file: kept

    caplog.set_level(logging.INFO, logger="application.documents.document_pipeline")
    monkeypatch.setattr(document_pipeline, "OCR_READER", "ocr-2")
    client.post(f"{base}/reanalyze", headers=as_user("alice"))
    assert len(read) == 4
    assert "document.page_reread" in caplog.text and "reader_changed" in caplog.text

    # The file put again is another version: not what this document's analyses read.
    document = documents_app.state.documents.get(project_id, document_id)
    documents_app.state.document_files.write(
        original_key(document), scanned(2) + b"\n%", "application/pdf"
    )
    client.post(f"{base}/reanalyze", headers=as_user("alice"))
    assert len(read) == 4 and "file_changed" not in caplog.text
    # Where the bucket keeps no version, the newest is read: another file, read again.
    documents_app.state.documents.put(document.model_copy(update={"file_version": None}))
    client.post(f"{base}/reanalyze", headers=as_user("alice"))
    assert len(read) == 6 and "file_changed" in caplog.text


def test_a_file_put_again_after_its_upload_completed_is_not_what_is_analysed(
    documents_app, client, project_id, as_user, monkeypatch
):
    """The upload link can be used again while it lasts: a second PUT is a new version of
    the original. The analysis, every analysis after it, and the link to the original
    read the version its upload completed with."""
    pipeline = documents_app.state.document_starter._pipeline
    files = documents_app.state.document_files
    document_id = upload(documents_app, client, project_id, as_user)
    key = original_key(documents_app.state.documents.get(project_id, document_id))
    prepare = pipeline.prepare

    def put_again_first(event):
        # Between the upload's completion and the analysis reading it.
        files.write(key, b"# other\n\nnot the file uploaded", "text/markdown")
        return prepare(event)

    monkeypatch.setattr(pipeline, "prepare", put_again_first)
    base = f"/projects/{project_id}/documents/{document_id}"
    done = client.post(f"{base}/complete", headers=as_user("alice")).json()
    assert done["status"] == "analyzed" and done["file_version"]

    def texts():
        segments = client.get(f"{base}/segments", headers=as_user("vera")).json()["segments"]
        return " ".join(s["text"] for s in segments)

    assert "운영 정책" in texts() and "not the file uploaded" not in texts()
    again = client.post(f"{base}/reanalyze", headers=as_user("alice")).json()
    assert again["status"] == "analyzed" and "not the file uploaded" not in texts()
    link = client.get(f"{base}/file", headers=as_user("vera")).json()["url"]
    assert link.endswith(f"version={done['file_version']}")


@pytest.fixture
def client(reviewed_client):
    return reviewed_client


def test_a_document_analysed_again_is_searched_at_its_new_version_alone(
    app, client, project_id, as_user
):
    """The analysis indexes its version into the vector index, the record names the index
    once it is published, and the vectors of the version it replaced are deleted."""
    from application.documents.document_search import INDEXED as VECTORS
    from application.search.search_index import InMemorySearchIndex

    memory = InMemorySearchIndex(2)
    search = app.state.document_search
    search.dimensions, search.index_records, search.embed = 2, memory.index(), lambda *_: [1.0, 0.0]
    pipeline = app.state.document_starter._pipeline
    pipeline.index_document, pipeline.retire_index = search.index, search.retire
    document_id = upload(app, client, project_id, as_user)
    base = f"/projects/{project_id}/documents/{document_id}"
    first = client.post(f"{base}/complete", headers=as_user("alice")).json()
    assert (first["search_indexed"], first["search_index"]) == (True, VECTORS)
    assert {k.split("#")[2] for k in memory.items["documents-v1"]} == {"1"}
    again = client.post(f"{base}/reanalyze", headers=as_user("alice")).json()
    assert again["analysis_version"] == 2 and again["search_index"] == VECTORS
    assert {k.split("#")[2] for k in memory.items["documents-v1"]} == {"2"}
    found = client.get(
        f"/projects/{project_id}/documents/search/meaning",
        params={"query": "운영"},
        headers=as_user("alice"),
    ).json()
    assert found["matches"] and {m["analysis_version"] for m in found["matches"]} == {2}


def test_on_an_index_searched_by_current_a_document_analysed_again_is_found_at_its_new_version(
    app, client, project_id, as_user
):
    """On an index whose filters are small (S3 Vectors), each version is promoted just
    before it is published: found by `current`, its predecessor's records deleted after."""
    from application.search.search_index import InMemorySearchIndex

    memory = InMemorySearchIndex(2, filter_values=80, marks_current=True)
    search = app.state.document_search
    search.dimensions, search.index_records, search.embed = 2, memory.index(), lambda *_: [1.0, 0.0]
    pipeline = app.state.document_starter._pipeline
    promoted = []

    def promote(document, version):
        # Before the publish: the record still says the version before.
        promoted.append(
            (version, app.state.documents.get(project_id, document.id).analysis_version)
        )
        return search.promote(document, version)

    pipeline.index_document, pipeline.retire_index = search.index, search.retire
    pipeline.promote_index = promote
    document_id = upload(app, client, project_id, as_user)
    base = f"/projects/{project_id}/documents/{document_id}"
    client.post(f"{base}/complete", headers=as_user("alice"))
    again = client.post(f"{base}/reanalyze", headers=as_user("alice")).json()
    assert again["analysis_version"] == 2
    assert promoted == [(1, None), (2, 1)]
    held = memory.items["documents-v1"]
    assert {k.split("#")[2] for k in held} == {"2"} and all(
        r.fields["current"] for r in held.values()
    )
    found = client.get(
        f"/projects/{project_id}/documents/search/meaning",
        params={"query": "운영"},
        headers=as_user("alice"),
    ).json()
    assert found["matches"] and {m["analysis_version"] for m in found["matches"]} == {2}


def test_graph_index_failure_does_not_skip_observation_retirement_or_publication_followups(
    app, client, project_id, as_user, monkeypatch
):
    from application.knowledge import expansion_intake

    pipeline = app.state.document_starter._pipeline
    pipeline.expansion = expansion_intake.ExpansionIntake(
        app.state.expansion_registry, "observe", app.state.identifiers, app.state.knowledge
    )
    original = expansion_intake.observe_document
    observed, retired, ready = [], [], []

    def observe(intake, document, analysis, comparer=None):
        observed.append(document.id)
        return original(intake, document, analysis)

    monkeypatch.setattr(expansion_intake, "observe_document", observe)
    pipeline.retire_index = lambda _document, version: retired.append(version)
    pipeline.on_ready = lambda _project, document: ready.append(document)
    projector = app.state.source_knowledge.project_projection

    def broken(*_args):
        raise RuntimeError("graph unavailable")

    monkeypatch.setattr(app.state.source_knowledge, "project_projection", broken)
    document = upload(app, client, project_id, as_user)
    result = client.post(
        f"/projects/{project_id}/documents/{document}/complete", headers=as_user("alice")
    )
    assert result.json()["status"] == "analyzed"
    assert observed == ready == [document] and retired == [1]
    with pytest.raises(RuntimeError, match="graph unavailable"):
        pipeline.publish({"project_id": project_id, "document_id": document, "version": 1})
    assert observed == ready == [document, document] and retired == [1, 1]
    monkeypatch.setattr(app.state.source_knowledge, "project_projection", projector)
    assert pipeline.publish({"project_id": project_id, "document_id": document, "version": 1})[
        "already_published"
    ]
    assert app.state.project_graph.repository.heads(project_id)


# Docs-site Markdown as a site generator reads it: front matter, shortcodes, an admonition,
# pictures not uploaded with it, and a code fence showing a shortcode as code.
DOCS_SITE = """---
title: Dashboard overview
description: How the dashboard shows tiles.
---

The dashboard {{< icon type="ellipsis" >}} is the console's first screen.

{{< note >}}
The dashboard refreshes every minute.
{{< /note >}}

{{< image-block src="jai-dashboard-main.jpg" alt="Main dashboard" >}}

## Tiles

![Tiles explained](dashboard-tiles-explained.png)

:::tip
A tile opens its chart.
:::

```text
{{< note >}}literal{{< /note >}}
```
"""

DOCS_EXTRACTION = {
    "summary": "대시보드",
    "entities": [],
    "relations": [],
    "statements": [
        {
            "kind": "fact",
            "text": "대시보드는 1분마다 새로 고친다.",
            "quote": {"segment": 0, "quote": "The dashboard refreshes every minute."},
        },
        {
            "kind": "fact",
            "text": "타일은 차트를 연다.",
            "quote": {"segment": 1, "quote": "**Tip:** A tile opens its chart."},
        },
        {
            "kind": "fact",
            "text": "코드 예시는 노트 숏코드를 쓴다.",
            "quote": {"segment": 1, "quote": "{{< note >}}literal{{< /note >}}"},
        },
        {
            "kind": "fact",
            "text": "아이콘 숏코드",
            "quote": {"segment": 0, "quote": '{{< icon type="ellipsis" >}}'},
        },
    ],
}


def docs_site(documents_app, monkeypatch, page_fn=None):
    pipeline = documents_app.state.document_starter._pipeline
    monkeypatch.setattr(
        pipeline,
        "invoke",
        lambda body: {
            "output": {"message": {"content": [{"toolUse": {"input": DOCS_EXTRACTION}}]}}
        },
    )
    if page_fn:
        monkeypatch.setattr(pipeline, "page_fn", page_fn)
    return pipeline


def test_docs_site_markdown_is_read_as_shown_and_its_missing_pictures_are_a_note_not_partial(
    documents_app, client, project_id, as_user, monkeypatch
):
    docs_site(documents_app, monkeypatch)
    document_id = upload(documents_app, client, project_id, as_user, "overview.md", DOCS_SITE)
    base = f"/projects/{project_id}/documents/{document_id}"
    done = client.post(f"{base}/complete", headers=as_user("alice")).json()

    assert done["status"] == "analyzed"
    assert done["quality"]["state"] == "complete" and done["quality"]["issues"] == []
    assert done["quality"]["notes"] == [
        "이미지 2개는 함께 올라오지 않아 alt 텍스트만 반영했습니다."
    ]
    # The original is kept as it came.
    stored = documents_app.state.document_files.read(
        original_key(documents_app.state.documents.get(project_id, document_id))
    )
    assert stored == DOCS_SITE.encode()

    first, second = client.get(f"{base}/segments", headers=as_user("vera")).json()["segments"]
    assert first["title"] == "Dashboard overview" and "{{< icon" not in first["text"]
    assert "**Note:** The dashboard refreshes every minute." in first["text"]
    assert [(i["alt"], i["src"]) for i in first["referenced_images"]] == [
        ("Main dashboard", "jai-dashboard-main.jpg")
    ]
    assert [(i["alt"], i["src"]) for i in second["referenced_images"]] == [
        ("Tiles explained", "dashboard-tiles-explained.png")
    ]
    texts = {0: first["text"], 1: second["text"]}

    # Every quote of the analysis is the stored segment's own words, where it says.
    analysis = client.get(f"{base}/analysis", headers=as_user("vera")).json()
    quoted = {s["evidence"]["quote"]: s["evidence"] for s in analysis["statements"]}
    for evidence in quoted.values():
        assert texts[evidence["segment"]][evidence["start"] : evidence["end"]] == evidence["quote"]
    assert "The dashboard refreshes every minute." in quoted
    assert "**Tip:** A tile opens its chart." in quoted
    # The code is the source's: a shortcode shown as code is quoted as written.
    assert "{{< note >}}literal{{< /note >}}" in quoted
    # A shortcode the site renders away is not the document's words.
    assert any("{{< icon" in r for r in analysis["rejected"])
    assert analysis["quality"]["notes"] == done["quality"]["notes"]


def test_a_docs_site_page_with_a_real_failure_is_partial_its_note_kept(
    documents_app, client, project_id, as_user, monkeypatch
):
    def unsure(segment, image):
        return PageAnalysis(
            summary="요약", uncertainties=["표의 마지막 행이 잘렸습니다."], status="partial"
        )

    docs_site(documents_app, monkeypatch, unsure)
    document_id = upload(documents_app, client, project_id, as_user, "overview.md", DOCS_SITE)
    done = client.post(
        f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
    ).json()
    assert done["quality"]["state"] == "partial"
    assert any("마지막 행" in issue for issue in done["quality"]["issues"])
    assert done["quality"]["notes"] == [
        "이미지 2개는 함께 올라오지 않아 alt 텍스트만 반영했습니다."
    ]


def test_a_markdown_file_without_pictures_has_no_note(documents_app, client, project_id, as_user):
    document_id = upload(documents_app, client, project_id, as_user)
    done = client.post(
        f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
    ).json()
    assert (done["quality"]["state"], done["quality"]["notes"]) == ("complete", [])


def test_document_list_exposes_only_connection_names_and_preserves_document_records(
    documents_app, client, project_id, as_user, monkeypatch
):
    from datetime import UTC, datetime

    from application.projects.source_context_store import ContextDraft
    from core.query.firewall import DataScope
    from core.source_context.model import MaterialInput

    app = documents_app
    root = f"/projects/{project_id}"
    ticket = client.post(
        root + "/documents", json={"files": ["schema.xlsx"]}, headers=as_user("alice")
    ).json()["uploads"][0]
    doc = ticket["document"]
    source = app.state.sources.list(project_id)[0]
    before = app.state.documents.get(project_id, doc["id"]).model_dump_json()
    app.state.source_context_records.put(
        ContextDraft(
            id="private-draft-id",
            project_id=project_id,
            created_by="alice",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            source_id=source.id,
            materials=[MaterialInput(document_id=doc["id"], purpose="guide")],
            error="private review detail",
        ),
        None,
    )
    response = client.get(root + "/documents", headers=as_user("vera"))
    assert response.status_code == 200
    [listed] = response.json()["documents"]
    assert listed["connection_material"] is True
    assert listed["connections"] == [{"source_id": source.id, "source_name": source.name}]
    assert "private-draft-id" not in response.text and "private review detail" not in response.text
    assert app.state.documents.get(project_id, doc["id"]).model_dump_json() == before
    # Existing answer callers retain the connection badges unless they opt out.
    answer = client.get(root + "/documents?purpose=answer", headers=as_user("vera"))
    assert answer.status_code == 200
    assert answer.json()["documents"][0]["connections"] == listed["connections"]

    def unexpected_scan(*_args, **_kwargs):
        raise AssertionError("Connection metadata was explicitly omitted")

    monkeypatch.setattr(app.state.source_context.sources, "list", unexpected_scan)
    monkeypatch.setattr(app.state.source_context.records, "list", unexpected_scan)
    skipped = client.get(
        root + "/documents?purpose=answer&include_connections=false", headers=as_user("vera")
    )
    assert skipped.status_code == 200
    assert skipped.json()["documents"] == [
        {**listed, "connection_material": False, "connections": []}
    ]
    app.state.projects.add_member(project_id, "limited", Role.VIEWER)
    app.state.projects.set_scope(project_id, "limited", DataScope(tables=["game_dw.user_mst"]))
    limited = client.get(root + "/documents", headers=as_user("limited"))
    assert limited.status_code == 200
    assert limited.json()["documents"] == []


def test_a_document_of_one_segment_is_read_in_one_call_and_its_overview_with_it(
    documents_app, client, project_id, as_user, monkeypatch
):
    """IDP's text path: one call a text segment reads and extracts it; a one-segment
    document's overview is in that answer (no overview call), a front-matter page is
    read without any call, and a document of several segments has its overview asked."""
    import json as jsonlib
    from types import SimpleNamespace

    pipeline = documents_app.state.document_starter._pipeline
    calls, overviews = [], []

    def converse(**request):
        [segment] = jsonlib.loads(request["messages"][0]["content"][0]["text"])["segments"]
        calls.append(segment["index"])
        said = {
            "summary": "운영 안내",
            "entities": [],
            "statements": [{"kind": "fact", "text": "운영한다", "quote": segment["text"][:12]}],
            "topics": ["운영"],
        }
        return {"output": {"message": {"content": [{"toolUse": {"input": said}}]}}}

    def overview(body):
        overviews.append(body)
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "input": {
                                    "document_type": "안내",
                                    "purpose": "안내",
                                    "findings": [],
                                }
                            }
                        }
                    ]
                }
            }
        }

    monkeypatch.setattr(pipeline, "read_text", None)
    monkeypatch.setattr(pipeline, "model_client", lambda: SimpleNamespace(converse=converse))
    monkeypatch.setattr(pipeline, "summary_invoke", overview)

    def analyzed(body):
        document_id = upload(documents_app, client, project_id, as_user, body=body)
        return client.post(
            f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
        ).json()

    one = analyzed("# 안내\n\n라이브운영팀은 신규 서비스를 운영한다.")
    assert one["status"] == "analyzed" and calls == [0] and overviews == []
    assert one["summary"]
    long = "\n\n".join(f"## 절 {i}\n" + "운영 기준은 매주 검토한다. " * 300 for i in range(3))
    calls.clear()
    several = analyzed(long)
    assert several["status"] == "analyzed" and len(calls) == several["segments"] > 1
    assert len(overviews) >= 1


def test_empty_document_list_does_not_scan_source_connections(
    documents_app, client, project_id, as_user, monkeypatch
):
    def unexpected_scan(*_args, **_kwargs):
        raise AssertionError("An empty document list needs no connection metadata")

    monkeypatch.setattr(documents_app.state.source_context.sources, "list", unexpected_scan)
    monkeypatch.setattr(documents_app.state.source_context.records, "list", unexpected_scan)
    result = client.get(f"/projects/{project_id}/documents", headers=as_user("alice"))
    assert result.status_code == 200
    assert result.json() == {"documents": []}


class FakeTranscriber:
    """The speech-to-text service as the pipeline asks it: a job begun, running once, then
    done, its transcript written where it was asked to."""

    def __init__(self, files, transcript: dict, fails: str = "") -> None:
        self.files, self.transcript, self.fails = files, transcript, fails
        self.jobs: dict[str, dict] = {}
        self.forgotten: list[str] = []

    def status(self, job):
        from application.documents.transcription import Transcription

        if job not in self.jobs:
            return Transcription("absent")
        asked = self.jobs[job]
        asked["asked"] += 1
        if asked["asked"] < 2:
            return Transcription("running")
        if self.fails:
            return Transcription("failed", self.fails)
        self.files.write(asked["output"], json.dumps(self.transcript).encode(), "application/json")
        return Transcription("done")

    def start(self, job, *, original, version, media, media_format, output, languages):
        self.jobs[job] = {
            "original": original,
            "media": media,
            "format": media_format,
            "output": output,
            "languages": languages,
            "asked": 0,
        }

    def forget(self, job, media):
        self.forgotten.append(job)


SAID = ["NPU는", "첫", "결제일이", "기준일인", "유저를", "말한다"]
SPOKEN_MEETING = {
    "results": {
        "language_code": "ko-KR",
        "items": [
            *(
                {
                    "type": "pronunciation",
                    "start_time": str(0.5 * n),
                    "end_time": str(0.5 * n + 0.4),
                    "speaker_label": "spk_0",
                    "alternatives": [{"content": word}],
                }
                for n, word in enumerate(SAID)
            ),
            {"type": "punctuation", "alternatives": [{"content": "."}]},
        ],
    }
}


def test_a_recording_is_transcribed_once_then_read_as_its_timed_lines(
    documents_app, client, project_id, as_user, monkeypatch
):
    from application.documents import document_pipeline

    monkeypatch.setattr(document_pipeline, "TRANSCRIPTION_POLL_S", 0)
    pipeline = documents_app.state.document_starter._pipeline
    transcriber = FakeTranscriber(documents_app.state.document_files, SPOKEN_MEETING)
    pipeline.transcriber = transcriber
    pipeline.invoke = lambda body: {
        "output": {
            "message": {
                "content": [
                    {
                        "toolUse": {
                            "input": {
                                "summary": "용어 회의",
                                "entities": [],
                                "relations": [],
                                "statements": [
                                    {
                                        "kind": "definition",
                                        "term": "NPU",
                                        "text": "NPU는 첫 결제일이 기준일인 유저다.",
                                        "quote": {
                                            "segment": 0,
                                            "quote": "NPU는 첫 결제일이 기준일인 유저를 말한다",
                                        },
                                    }
                                ],
                            }
                        }
                    }
                ]
            }
        }
    }
    document_id = upload(documents_app, client, project_id, as_user, name="회의.m4a", body="audio")
    base = f"/projects/{project_id}/documents/{document_id}"
    done = client.post(f"{base}/complete", headers=as_user("alice")).json()
    assert done["status"] == "analyzed", done["error"]
    [job] = transcriber.jobs.values()
    assert job["format"] == "mp4" and job["media"].endswith(".m4a")
    assert job["original"].endswith("/original/회의.m4a")  # copied from, under a plain key
    assert set(job["languages"]) <= {"ko-KR", "en-US", "ja-JP"} and job["languages"]
    assert transcriber.forgotten == [next(iter(transcriber.jobs))]

    outline = client.get(f"{base}/outline", headers=as_user("alice")).json()["items"]
    assert [(i["kind"], i["start_s"]) for i in outline] == [("audio", 0.0)]
    [segment] = client.get(f"{base}/segments?start=0&limit=1", headers=as_user("alice")).json()[
        "segments"
    ]
    assert segment["text"] == "[00:00 S1] NPU는 첫 결제일이 기준일인 유저를 말한다."
    assert segment["blocks"][0]["start_s"] == 0.0
    analysis = client.get(f"{base}/analysis", headers=as_user("alice")).json()
    assert (
        analysis["statements"][0]["evidence"]["quote"] == "NPU는 첫 결제일이 기준일인 유저를 말한다"
    )

    # Analyzed again, the same file is not transcribed again.
    client.post(f"{base}/reanalyze", headers=as_user("alice"))
    assert len(transcriber.jobs) == 1


def test_a_recording_is_not_sent_to_be_transcribed_when_its_project_turned_it_off(
    documents_app, client, project_id, as_user, monkeypatch
):
    from application.documents import document_pipeline

    monkeypatch.setattr(document_pipeline, "TRANSCRIPTION_POLL_S", 0)
    pipeline = documents_app.state.document_starter._pipeline
    transcriber = FakeTranscriber(documents_app.state.document_files, SPOKEN_MEETING)
    pipeline.transcriber = transcriber
    pipeline.transcribe_media = lambda project: (
        documents_app.state.projects.get(project).transcribe_media
    )

    # Only its owner turns it off: where its recordings go is theirs to say.
    documents_app.state.projects.add_member(project_id, "erin", Role.EDITOR)
    by_editor = client.patch(
        f"/projects/{project_id}",
        json={"name": "p", "transcribe_media": False},
        headers=as_user("erin"),
    )
    assert by_editor.status_code == 403
    off = client.patch(
        f"/projects/{project_id}",
        json={"name": "p", "transcribe_media": False},
        headers=as_user("alice"),
    )
    assert off.status_code == 200 and off.json()["transcribe_media"] is False
    assert (
        client.get(f"/projects/{project_id}", headers=as_user("erin")).json()["transcribe_media"]
        is False
    )
    # An edit leaving it out keeps it.
    client.patch(f"/projects/{project_id}", json={"name": "q"}, headers=as_user("alice"))
    assert documents_app.state.projects.get(project_id).transcribe_media is False

    document_id = upload(documents_app, client, project_id, as_user, name="회의.mp3", body="x")
    failed = client.post(
        f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
    ).json()
    assert failed["status"] == "failed" and "transcription_off" in failed["error"]
    assert transcriber.jobs == {}

    # QuickTime is not one the service takes: said so, nothing sent.
    client.patch(
        f"/projects/{project_id}",
        json={"name": "q", "transcribe_media": True},
        headers=as_user("alice"),
    )
    movie = upload(documents_app, client, project_id, as_user, name="회의.mov", body="x")
    refused = client.post(
        f"/projects/{project_id}/documents/{movie}/complete", headers=as_user("alice")
    ).json()
    assert refused["status"] == "failed" and "not_transcribable" in refused["error"]
    assert transcriber.jobs == {}


def test_a_scanned_page_is_read_by_the_documents_model_on_its_metered_client(
    documents_app, client, project_id, as_user, monkeypatch
):
    """The vision reading of a page with no text layer is counted as every other call of
    the document is (its cost, its import's budget), with the document's model."""
    from application.documents import document_pipeline

    pipeline = documents_app.state.document_starter._pipeline
    asked, spent = [], []

    class Bedrock:
        def converse(self, **request):
            asked.append(request["modelId"])
            return {
                "output": {"message": {"content": [{"text": "1쪽 글"}]}},
                "stopReason": "end_turn",
                "usage": {"inputTokens": 1000, "outputTokens": 50},
            }

    monkeypatch.setattr(pipeline, "read_fn", None)
    monkeypatch.setattr(pipeline, "model_client", lambda: Bedrock())
    monkeypatch.setattr(
        document_pipeline.cost_metrics, "spent", lambda tokens, model, stage: spent.append(stage)
    )
    document_id = upload_scan(documents_app, client, project_id, as_user, pages=1)
    client.post(
        f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
    )
    assert asked[0] == "test-model"
    assert spent and spent[0] == "documents"


def test_a_reader_kept_to_part_of_the_data_gets_no_other_language_words_of_what_is_withheld(
    app, client, project_id, as_user, monkeypatch
):
    """An analysis made with the project's knowledge loses its prose for a reader kept to
    part of the data; its words in the other languages say the same, so they go with it,
    and only a page's reading (read from the page alone) keeps its forms."""
    from application.documents.document_store import load_analysis, save_analysis
    from core.documents.model import TextForm
    from core.query.firewall import DataScope

    def form(words):
        return TextForm(description=words, origin="generated", basis="b")

    document_id = upload(app, client, project_id, as_user)
    client.post(
        f"/projects/{project_id}/documents/{document_id}/complete", headers=as_user("alice")
    )
    files = app.state.document_files
    analysis = load_analysis(files, project_id, document_id, 1)
    save_analysis(
        files,
        analysis.model_copy(
            update={
                "knowledge_version": 1,
                "document_texts": {
                    "overview/purpose": {"en": form("withheld purpose")},
                    "relation/r1": {"en": form("withheld relation")},
                    "page/0/summary": {"en": form("page zero summary")},
                },
            }
        ),
    )
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    app.state.projects.set_scope(project_id, "vera", DataScope(tables=frozenset({"dw.sales"})))
    monkeypatch.setattr(app.state.document_access, "allows", lambda *_: True)
    base = f"/projects/{project_id}/documents/{document_id}"

    scoped = client.get(f"{base}/analysis", headers=as_user("vera"))
    assert scoped.status_code == 200
    assert scoped.json()["overview"] is None
    assert set(scoped.json()["document_texts"]) == {"page/0/summary"}
    assert "withheld" not in scoped.text
    whole = client.get(f"{base}/analysis", headers=as_user("alice")).json()
    assert set(whole["document_texts"]) == {"overview/purpose", "relation/r1", "page/0/summary"}
