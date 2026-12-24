import json
from datetime import UTC, datetime

from application.documents.document_store import save_analysis, save_segment
from application.projects.access import Role
from application.projects.document_access import ACCESS_EPOCH, CHANGE_PREFIX, PREFIX
from core.documents.model import ClassProposal, Document, DocumentAnalysis, Evidence, Segment
from core.query.firewall import DataScope


def seed(app, project, *, version=1, text="Customers have accounts.", id="guide"):
    evidence = Evidence(segment=0, start=0, end=len(text), quote=text)
    document = Document(
        id=id,
        project_id=project,
        name="Guide",
        media_type="text/plain",
        uploaded_by="alice",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=version,
        content_version=version,
        segments=1,
    )
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=id,
        version=version,
        content_version=version,
        created_at=datetime.now(UTC),
        model="already-stored",
        prompt_version="already-stored",
        class_proposals=[
            ClassProposal(
                name="customer",
                label="Customer",
                description=text,
                evidence=[evidence],
            )
        ],
    )
    app.state.documents.put(document)
    save_analysis(app.state.document_files, analysis)
    save_segment(
        app.state.document_files, project, id, Segment(index=0, kind="section", text=text), version
    )
    return document


def test_stored_document_is_explorable_without_db_analysis_or_approval(app, client, as_user):
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    seed(app, project)
    root = f"/projects/{project}/knowledge/project-graph"
    result = client.post(root + "/refresh", json={}, headers=as_user("alice"))
    assert result.status_code == 200, result.text
    assert result.json()["completed"] == 1
    assert result.json()["model_calls"] == result.json()["analysis_jobs"] == 0
    graph = client.get(root, headers=as_user("alice"))
    assert graph.status_code == 200, graph.text
    data = graph.json()
    assert data["counts"] == {"document": 1, "concept": 1}
    assert [node["label"] for node in data["nodes"]] == ["Customer"]
    node = data["nodes"][0]["id"]
    details = client.get(
        root,
        params={
            "manifest": data["basis"]["manifest"],
            "node": node,
        },
        headers=as_user("alice"),
    ).json()
    assert {n["kind"] for n in details["nodes"]} == {"document", "concept"}
    assert details["links"][0]["kind"] == "explains"
    assert any(
        p["quote"] == "Customers have accounts." for n in details["nodes"] for p in n["provenance"]
    )
    assert app.state.knowledge.active(project) is None
    assert app.state.knowledge_changes.pending(project) == []
    assert client.post(root + "/refresh", json={}, headers=as_user("alice")).json()["reused"] == 1


def test_pinned_source_content_is_stable_but_deletion_and_grant_revocation_apply_now(
    app, client, as_user
):
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "scoped", Role.VIEWER)
    app.state.projects.set_scope(project, "scoped", DataScope(tables=frozenset()))
    seed(app, project, text="10 USD")
    root = f"/projects/{project}/knowledge/project-graph"
    client.post(root + "/refresh", json={}, headers=as_user("alice")).raise_for_status()
    assert client.get(root, headers=as_user("scoped")).json()["counts"] == {}
    grant = {
        "target_kind": "document",
        "target_id": "guide",
        "readers": ["scoped"],
        "reason": "Source independently readable",
    }
    assert (
        client.put(root + "/document-access", json=grant, headers=as_user("alice")).status_code
        == 200
    )
    first = client.get(root, headers=as_user("scoped")).json()
    owner_manifest = client.get(root, headers=as_user("alice")).json()["basis"]["manifest"]
    assert first["nodes"][0]["description"] == "10 USD"
    documents = f"/projects/{project}/documents"
    assert client.get(documents + "/guide", headers=as_user("scoped")).status_code == 200
    segment = client.get(documents + "/guide/segments", headers=as_user("scoped"))
    assert segment.status_code == 200, segment.text
    assert segment.json()["segments"][0]["text"] == "10 USD"
    listed = client.get(documents, headers=as_user("scoped")).json()["documents"]
    assert len(listed) == 1 and listed[0]["concepts"] == {}
    assert listed[0]["connections"] == []
    manifest = first["basis"]["manifest"]
    seed(app, project, version=2, text="900 USD")
    client.post(root + "/refresh", json={}, headers=as_user("alice")).raise_for_status()
    assert (
        client.get(root, headers=as_user("scoped")).json()["nodes"][0]["description"] == "900 USD"
    )
    assert (
        client.get(root, params={"manifest": manifest}, headers=as_user("scoped")).json()["nodes"][
            0
        ]["description"]
        == "10 USD"
    )
    client.put(
        root + "/document-access",
        json={**grant, "readers": [], "revision": 1},
        headers=as_user("alice"),
    ).raise_for_status()
    assert (
        client.get(root, params={"manifest": manifest}, headers=as_user("scoped")).status_code
        == 409
    )
    for path in ("/guide", "/guide/segments", "/guide/analysis", "/guide/file"):
        assert client.get(documents + path, headers=as_user("scoped")).status_code == 404
    assert client.get(documents, headers=as_user("scoped")).json()["documents"] == []
    app.state.documents.delete(project, "guide")
    assert (
        client.get(root, params={"manifest": owner_manifest}, headers=as_user("alice")).json()[
            "counts"
        ]
        == {}
    )


def test_failed_document_access_requests_keep_their_status_and_leave_no_audit(app, client, as_user):
    project = client.post("/projects", json={"name": "Access"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "reader", Role.VIEWER)
    seed(app, project)
    url = f"/projects/{project}/knowledge/project-graph/document-access"
    body = {
        "target_kind": "document",
        "target_id": "guide",
        "readers": ["reader"],
        "reason": "Approved",
    }
    records = app.state.expansion_records
    for actor, request, status in [
        ("outsider", body, 404),
        ("reader", body, 403),
        ("alice", {**body, "readers": ["outsider"]}, 422),
        ("alice", {**body, "target_id": "absent"}, 404),
        ("alice", {**body, "target_kind": "collection", "target_id": "absent"}, 404),
    ]:
        response = client.put(url, json=request, headers=as_user(actor))
        assert response.status_code == status, response.text
        assert records.page(project, CHANGE_PREFIX)[0] == []
        assert records.get(project, ACCESS_EPOCH) is None
        assert records.get(project, PREFIX + "document:guide") is None

    client.put(url, json=body, headers=as_user("alice")).raise_for_status()
    before = records.page(project, "")[0]
    for revision in (None, 2):
        response = client.put(
            url, json={**body, "readers": [], "revision": revision}, headers=as_user("alice")
        )
        assert response.status_code == 409, response.text
        assert records.page(project, "")[0] == before


def test_applied_mapping_reuses_unchanged_meaning_but_not_a_changed_definition(
    app, client, as_user
):
    from application.documents.document_store import load_analysis, load_segment
    from application.knowledge.project_graph_mapping import validated
    from core.project_graph.projection import source_projection

    project = client.post("/projects", json={"name": "Mapping"}, headers=as_user("alice")).json()[
        "id"
    ]
    files = app.state.document_files
    first = seed(app, project)
    analysis = load_analysis(files, project, first.id, 1)
    segments = [load_segment(files, project, first.id, 0, 1)]
    app.state.source_knowledge.publish(first, analysis, segments)
    source = source_projection(first, analysis, segments)
    concept = next(n for n in source.nodes if n.kind == "concept")
    mapping = {
        "node": concept.id,
        "document_id": first.id,
        "analysis_version": 1,
        "page": concept.properties["source_page"],
        "concept": "customer",
        "table": "table",
        "columns": ["id"],
        "change_id": "applied",
    }
    second = seed(app, project, version=2)
    next_source = source_projection(
        second,
        load_analysis(files, project, second.id, 2),
        [load_segment(files, project, second.id, 0, 2)],
    )
    assert validated(files, project, second, next_source, [mapping])[0]["analysis_version"] == 2
    changed = seed(app, project, version=3, text="Customers exclude guests.")
    changed_source = source_projection(
        changed,
        load_analysis(files, project, changed.id, 3),
        [load_segment(files, project, changed.id, 0, 3)],
    )
    assert validated(files, project, changed, changed_source, [mapping]) == []


def seed_team(app, project, id, text):
    """A document naming a team, found in it alone (no key, code or term)."""
    from core.documents.model import DocumentEntity

    seed(app, project, id=id, text=text)
    quote = "라이브운영팀"
    start = text.index(quote)
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=id,
        version=1,
        content_version=1,
        created_at=datetime.now(UTC),
        model="already-stored",
        prompt_version="already-stored",
        entities=[
            DocumentEntity(
                id="e1",
                name=quote,
                concept="team",
                mentions=[Evidence(segment=0, start=start, end=start + len(quote), quote=quote)],
            )
        ],
    )
    save_analysis(app.state.document_files, analysis)


def test_one_team_named_in_two_documents_is_a_candidate_until_an_editor_decides(
    app, client, as_user
):
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    seed_team(app, project, "memo", "라이브운영팀이 운영한다.")
    seed_team(app, project, "plan", "다음 분기에도 라이브운영팀이 맡는다.")
    root = f"/projects/{project}/knowledge/project-graph"
    assert (
        client.post(root + "/refresh", json={}, headers=as_user("alice")).json()["completed"] == 2
    )
    teams = client.get(root, params={"kind": "entity"}, headers=as_user("alice")).json()["nodes"]
    first, second = sorted(n["id"] for n in teams if n["label"] == "라이브운영팀")

    def identity(reader="alice"):
        links = client.get(root, params={"node": first}, headers=as_user(reader)).json()["links"]
        return [
            (e["judgment"], e["basis"])
            for e in links
            if e["kind"] == "entity_identity" and {e["subject"], e["object"]} == {first, second}
        ]

    # Shown as maybe one, taken as one by no one.
    assert identity() == [("candidate", "same-concept-and-name")]
    overview = client.get(root, headers=as_user("alice")).json()
    entities = client.get(root, params={"kind": "entity"}, headers=as_user("alice")).json()
    assert not any(first in members for members in entities["representatives"].values())

    decide = root + "/identities"
    body = {"subject": first, "object": second, "judgment": "confirmed"}
    assert client.post(decide, json=body, headers=as_user("vera")).status_code == 403
    unrelated = {**body, "object": overview["nodes"][0]["id"]}
    assert client.post(decide, json=unrelated, headers=as_user("alice")).status_code == 404
    decided = client.post(decide, json=body, headers=as_user("alice"))
    assert decided.status_code == 200, decided.text
    assert decided.json()["decision"]["judgment"] == "confirmed"
    assert identity("vera") == [("confirmed", "person-decision")]
    entities = client.get(root, params={"kind": "entity"}, headers=as_user("alice")).json()
    assert any(set(members) == {first, second} for members in entities["representatives"].values())

    # Two after all, then undecided again: a candidate once more.
    client.post(decide, json={**body, "judgment": "distinct"}, headers=as_user("alice"))
    assert identity() == [("distinct", "person-decision")]
    client.post(decide, json={**body, "judgment": "open"}, headers=as_user("alice"))
    assert identity() == [("candidate", "same-concept-and-name")]


def test_two_documents_saying_the_same_of_a_team_are_shown_one_team_until_an_editor_says_two(
    app, client, as_user
):
    from core.documents.model import Attribute, DocumentEntity

    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]

    def seed_said(id, text, attributes):
        seed(app, project, id=id, text=text)
        quote = "라이브운영팀"
        start = text.index(quote)

        def at(words):
            begin = text.index(words)
            return Evidence(segment=0, start=begin, end=begin + len(words), quote=words)

        save_analysis(
            app.state.document_files,
            DocumentAnalysis(
                project_id=project,
                document_id=id,
                version=1,
                content_version=1,
                created_at=datetime.now(UTC),
                model="already-stored",
                prompt_version="already-stored",
                entities=[
                    DocumentEntity(
                        id="e1",
                        name=quote,
                        concept="team",
                        mentions=[
                            Evidence(segment=0, start=start, end=start + len(quote), quote=quote)
                        ],
                        attributes=[
                            # The team code, as the reading said, tells one team apart.
                            Attribute(name=name, value=value, evidence=at(value), identifies=True)
                            for name, value in attributes
                        ],
                    )
                ],
            ),
        )

    seed_said("memo", "라이브운영팀 팀 코드: LV-1.", [("팀 코드", "LV-1")])
    seed_said("plan", "라이브운영팀(LV-1)이 맡는다.", [("팀 코드", "LV-1")])
    seed_said("note", "라이브운영팀 팀 코드: LV-2.", [("팀 코드", "LV-2")])
    root = f"/projects/{project}/knowledge/project-graph"
    client.post(root + "/refresh", json={}, headers=as_user("alice")).raise_for_status()
    teams = client.get(root, params={"kind": "entity"}, headers=as_user("alice")).json()["nodes"]
    ids = sorted(n["id"] for n in teams if n["label"] == "라이브운영팀")
    assert len(ids) == 3

    def identities(node):
        links = client.get(root, params={"node": node}, headers=as_user("alice")).json()["links"]
        return {
            (frozenset((e["subject"], e["object"])), e["judgment"], e["basis"])
            for e in links
            if e["kind"] == "entity_identity"
        }

    def document_of(node):
        found = client.get(root, params={"node": node}, headers=as_user("alice")).json()
        [shown] = [n for n in found["nodes"] if n["id"] == node]
        return shown["provenance"][0]["document_id"]

    by = {document_of(id): id for id in ids}
    memo, plan, note = by["memo"], by["plan"], by["note"]
    # The two giving it one code are one, read from either; the one giving another code
    # (an attribute of the same name) stays a candidate, never joined.
    joined = (frozenset((memo, plan)), "confirmed", "same-name-and-identifier")
    candidate = (frozenset((memo, note)), "candidate", "same-concept-and-name")
    assert identities(memo) == {joined, candidate}
    assert joined in identities(plan)
    entities = client.get(root, params={"node": memo}, headers=as_user("alice")).json()
    assert any(set(members) == {memo, plan} for members in entities["representatives"].values())
    # An editor's word undoes the join.
    body = {"subject": memo, "object": plan, "judgment": "distinct"}
    decided = client.post(root + "/identities", json=body, headers=as_user("alice"))
    assert decided.status_code == 200, decided.text
    assert identities(memo) == {
        (frozenset((memo, plan)), "distinct", "person-decision"),
        candidate,
    }


def test_every_namesake_is_shown_however_many_documents_name_it(app, client, as_user):
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    for n in range(30):  # past one refresh batch (16) and past any page of a read
        seed_team(app, project, f"doc{n:02d}", f"{n}번 문서: 라이브운영팀이 맡는다.")
    root = f"/projects/{project}/knowledge/project-graph"
    offset, batch = 0, ""
    while offset is not None:
        done = client.post(
            root + "/refresh", json={"offset": offset, "batch": batch}, headers=as_user("alice")
        ).json()
        offset, batch = done["next"], done["batch"]
    teams = sorted(
        node["id"]
        for page in (0, 100)
        for node in client.get(
            root, params={"kind": "entity", "offset": page, "limit": 100}, headers=as_user("alice")
        ).json()["nodes"]
        if node["label"] == "라이브운영팀"
    )
    assert len(teams) == 30
    opened = teams[17]  # not the first of them, in a later refresh batch
    links = client.get(root, params={"node": opened}, headers=as_user("alice")).json()["links"]
    shown = {
        e["object"] if e["subject"] == opened else e["subject"]
        for e in links
        if e["kind"] == "entity_identity" and opened in (e["subject"], e["object"])
    }
    assert shown == set(teams) - {opened}


def seed_said(app, project, id, text, meaning):
    """A document naming the team and saying what 활성 사용자 means."""
    from core.documents.model import DocumentEntity, DocumentStatement

    seed(app, project, id=id, text=text)

    def at(quote):
        start = text.index(quote)
        return Evidence(segment=0, start=start, end=start + len(quote), quote=quote)

    analysis = DocumentAnalysis(
        project_id=project,
        document_id=id,
        version=1,
        content_version=1,
        created_at=datetime.now(UTC),
        model="already-stored",
        prompt_version="already-stored",
        entities=[
            DocumentEntity(
                id="e1", name="라이브운영팀", concept="team", mentions=[at("라이브운영팀")]
            )
        ],
        statements=[
            DocumentStatement(
                id="s1", kind="definition", term="활성 사용자", text=meaning, evidence=at(meaning)
            )
        ],
    )
    save_analysis(app.state.document_files, analysis)


def test_a_document_shows_the_documents_naming_its_things_and_terms(app, client, as_user):
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    seed_said(app, project, "memo", "라이브운영팀 기준: 최근 7일 접속", "최근 7일 접속")
    seed_said(app, project, "plan", "라이브운영팀 기준: 최근 30일 결제", "최근 30일 결제")
    seed_said(app, project, "note", "라이브운영팀 기준: 최근 7일 접속", "최근 7일 접속")
    seed(app, project, id="other", text="Customers have accounts.")
    root = f"/projects/{project}/knowledge/project-graph"
    assert (
        client.post(root + "/refresh", json={}, headers=as_user("alice")).json()["completed"] == 4
    )
    read = client.get(root + "/documents/memo", headers=as_user("alice"))
    assert read.status_code == 200, read.text
    found = {d["document_id"]: d for d in read.json()["documents"]}
    # The one saying the term otherwise first; the unrelated one not at all.
    assert list(found) == ["plan", "note"]
    assert found["plan"]["differs"] and not found["note"]["differs"]
    assert {r["kind"] for r in found["note"]["reasons"]} == {"term", "namesake"}
    # A reader who may not read a document is not told of it, nor of the document itself.
    app.state.projects.add_member(project, "scoped", Role.VIEWER)
    app.state.projects.set_scope(project, "scoped", DataScope(tables=frozenset()))
    for id in ("memo", "note"):
        grant = {"target_kind": "document", "target_id": id, "readers": ["scoped"], "reason": "r"}
        assert (
            client.put(root + "/document-access", json=grant, headers=as_user("alice")).status_code
            == 200
        )
    scoped = client.get(root + "/documents/memo", headers=as_user("scoped")).json()
    assert [d["document_id"] for d in scoped["documents"]] == ["note"]
    assert client.get(root + "/documents/plan", headers=as_user("scoped")).status_code == 404
    assert client.get(root + "/documents/missing", headers=as_user("alice")).status_code == 404


class Judge:
    """A model that records the comparisons it is asked and says they differ."""

    def __init__(self):
        self.asked = []

    def converse(self, **request):
        self.asked.append(json.loads(request["messages"][0]["content"][0]["text"]))
        verdict = {"verdict": "different", "reason": "7일 접속과 30일 결제는 다릅니다."}
        return {
            "stopReason": "tool_use",
            "output": {
                "message": {"content": [{"toolUse": {"name": "record_meaning", "input": verdict}}]}
            },
        }


def test_a_term_worded_otherwise_is_compared_for_its_meaning_once_on_request(app, client, as_user):
    from application.knowledge.term_meanings import TermMeanings

    judge = Judge()
    app.state.term_meanings = TermMeanings(app.state.artifacts, lambda: judge, "model")
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    seed_said(app, project, "memo", "라이브운영팀 기준: 최근 7일 접속", "최근 7일 접속")
    seed_said(app, project, "plan", "라이브운영팀 기준: 최근 30일 결제", "최근 30일 결제")
    root = f"/projects/{project}/knowledge/project-graph"
    client.post(root + "/refresh", json={}, headers=as_user("alice"))

    def term(read):
        [plan] = read["documents"]
        return next(r for r in plan["reasons"] if r["kind"] == "term")

    # Not asked until someone asks: a wording is not a meaning.
    assert (
        term(client.get(root + "/documents/memo", headers=as_user("alice")).json())["meaning"]
        is None
    )
    assert judge.asked == []
    asked = root + "/documents/memo/meanings"
    body = {"other": "plan", "term": "활성 사용자"}
    meaning = client.post(asked, json=body, headers=as_user("alice"))
    assert meaning.status_code == 200, meaning.text
    assert meaning.json()["meaning"]["verdict"] == "different"
    # Sent the two documents' own words, as data.
    assert judge.asked == [
        {
            "language": "Korean",
            "term": "활성 사용자",
            "definitions": ["최근 7일 접속", "최근 30일 결제"],
        }
    ]
    # Kept: the next read shows it, and asking again (either way round) asks no one.
    assert (
        term(client.get(root + "/documents/memo", headers=as_user("alice")).json())["meaning"][
            "verdict"
        ]
        == "different"
    )
    client.post(
        root + "/documents/plan/meanings", json={**body, "other": "memo"}, headers=as_user("alice")
    )
    assert len(judge.asked) == 1
    # Only a term the two documents word otherwise: never words a caller sends.
    other = client.post(asked, json={**body, "term": "anything"}, headers=as_user("alice"))
    assert other.status_code == 404
    # The pair asked of, by its two statements: one the connections do not show is none.
    shown = term(client.get(root + "/documents/memo", headers=as_user("alice")).json())
    pinned = {**body, "own": shown["own"]["id"], "theirs": shown["other"][0]["id"]}
    assert client.post(asked, json=pinned, headers=as_user("alice")).status_code == 200
    elsewhere = client.post(asked, json={**pinned, "theirs": "x"}, headers=as_user("alice"))
    assert elsewhere.status_code == 404


def test_the_documents_map_shows_what_connects_them_as_the_reader_may_see_it(app, client, as_user):
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    seed_said(app, project, "memo", "라이브운영팀 기준: 최근 7일 접속", "최근 7일 접속")
    seed_said(app, project, "plan", "라이브운영팀 기준: 최근 30일 결제", "최근 30일 결제")
    seed_said(app, project, "note", "라이브운영팀 기준: 최근 7일 접속", "최근 7일 접속")
    root = f"/projects/{project}/knowledge/project-graph"
    client.post(root + "/refresh", json={}, headers=as_user("alice"))
    found = client.get(root + "/documents", headers=as_user("alice"))
    assert found.status_code == 200, found.text
    links = {(e["a"], e["b"]): e["kinds"] for e in found.json()["links"]}
    assert links[("memo", "note")] == {"namesake": 1, "term_same": 1}
    assert links[("memo", "plan")]["term_different"] == 1
    assert {d["document_id"]: d["differs"] for d in found.json()["documents"]} == {
        "memo": True,
        "note": True,
        "plan": True,
    }
    # A scoped reader is shown only the documents granted, and what connects those.
    app.state.projects.add_member(project, "scoped", Role.VIEWER)
    app.state.projects.set_scope(project, "scoped", DataScope(tables=frozenset()))
    for id in ("memo", "note"):
        grant = {"target_kind": "document", "target_id": id, "readers": ["scoped"], "reason": "r"}
        client.put(root + "/document-access", json=grant, headers=as_user("alice"))
    scoped = client.get(root + "/documents", headers=as_user("scoped")).json()
    assert [d["document_id"] for d in scoped["documents"]] == ["memo", "note"]
    assert [(e["a"], e["b"]) for e in scoped["links"]] == [("memo", "note")]


def test_the_documents_map_is_kept_until_what_it_was_read_under_changes(app, client, as_user):
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    for n in range(6):
        seed_said(app, project, f"doc{n}", "라이브운영팀 기준: 최근 7일 접속", "최근 7일 접속")
    root = f"/projects/{project}/knowledge/project-graph"
    client.post(root + "/refresh", json={}, headers=as_user("alice"))
    graph = app.state.project_graph
    loads = []
    original = graph._load

    def counted(key):
        loads.append(key)
        return original(key)

    graph._load = counted
    first = client.get(root + "/documents", headers=as_user("alice")).json()
    # Read off the connections the manifest gathered: no unit's graph opened.
    assert not [key for key in loads if "/fragments/" in key or "/manifests/links/" in key]
    assert any("/manifests/connections/" in key for key in loads)
    read_first = len(loads)
    loads.clear()
    again = client.get(root + "/documents", headers=as_user("alice")).json()
    # The second read opens the kept map.
    assert again == first and len(loads) < read_first
    assert any("/manifests/views/" in key for key in loads)
    # A person's decision on two of them is a new map.
    teams = client.get(root, params={"kind": "entity"}, headers=as_user("alice")).json()["nodes"]
    a, b = sorted(n["id"] for n in teams if n["label"] == "라이브운영팀")[:2]
    decided = client.post(
        root + "/identities",
        json={"subject": a, "object": b, "judgment": "distinct"},
        headers=as_user("alice"),
    )
    assert decided.status_code == 200, decided.text
    after = client.get(root + "/documents", headers=as_user("alice")).json()
    assert sum(e["kinds"].get("namesake", 0) for e in after["links"]) < sum(
        e["kinds"].get("namesake", 0) for e in first["links"]
    )


def test_the_agent_and_mcp_reach_a_documents_connections_through_the_private_api(
    app, client, as_user
):
    import asyncio

    from knoria_api.auth import Principal
    from knoria_api.mcp_bridge import project_client

    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    seed_said(app, project, "memo", "라이브운영팀 기준: 최근 7일 접속", "최근 7일 접속")
    seed_said(app, project, "plan", "라이브운영팀 기준: 최근 30일 결제", "최근 30일 결제")
    client.post(
        f"/projects/{project}/knowledge/project-graph/refresh", json={}, headers=as_user("alice")
    )

    async def related():
        async with project_client(app, Principal(sub="alice", username="alice"), project) as c:
            return await c.call("get_related_knowledge", project_id=project, document_id="memo")

    found = asyncio.run(related())
    assert [d["document_id"] for d in found["documents"]] == ["plan"]
    # Each named with its analysis's version: what the agent's turn pins and checks
    # again before an answer resting on them is shown (mcp_contract.agent).
    assert found["analysis_version"] == 1
    assert [d["analysis_version"] for d in found["documents"]] == [1]


def test_a_documents_connections_read_the_units_sharing_its_names_and_terms_alone(
    app, client, as_user
):
    """Found by the connections the manifest gathered (connection_index): the units of
    the documents sharing a name, a term or the data with it are read whole, no other,
    and no batch's search text is read for its namesakes and terms."""
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    seed_said(app, project, "memo", "라이브운영팀 기준: 최근 7일 접속", "최근 7일 접속")
    seed_said(app, project, "plan", "라이브운영팀 기준: 최근 30일 결제", "최근 30일 결제")
    seed(app, project, id="other", text="Customers have accounts.")
    root = f"/projects/{project}/knowledge/project-graph"
    client.post(root + "/refresh", json={}, headers=as_user("alice"))
    graph = app.state.project_graph
    loads = []
    original = graph._load
    graph._load = lambda key: loads.append(key) or original(key)
    read = client.get(root + "/documents/memo", headers=as_user("alice")).json()
    assert [d["document_id"] for d in read["documents"]] == ["plan"]
    assert not [key for key in loads if "/search/" in key or "/search-index" in key]
    artifact = {h.document_id: h.artifact for h in graph.repository.heads(project)}
    opened = {key for key in loads if "/fragments/" in key}
    assert opened == {artifact["memo"], artifact["plan"]}  # never other's


def test_a_unit_published_before_its_connections_were_kept_is_read_whole_then_published_again(
    app, client, as_user
):
    from dataclasses import replace

    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    seed_said(app, project, "memo", "라이브운영팀 기준: 최근 7일 접속", "최근 7일 접속")
    seed_said(app, project, "plan", "라이브운영팀 기준: 최근 30일 결제", "최근 30일 결제")
    root = f"/projects/{project}/knowledge/project-graph"
    client.post(root + "/refresh", json={}, headers=as_user("alice"))
    graph = app.state.project_graph
    first = client.get(root + "/documents", headers=as_user("alice")).json()
    repository = graph.repository
    for key, head in list(repository._heads.items()):
        repository._heads[key] = replace(head, connections="", connections_ref="")
    graph._cache.clear()
    before = client.get(root + "/documents", headers=as_user("alice")).json()
    assert before["links"] == first["links"]
    connected = client.get(root + "/documents/memo", headers=as_user("alice")).json()
    assert [d["document_id"] for d in connected["documents"]] == ["plan"]
    again = client.post(root + "/refresh", json={}, headers=as_user("alice")).json()
    assert again["completed"] == 2 and again["reused"] == 0
    assert all(h.connections or h.connections_ref for h in repository._heads.values())


def test_calculation_questions_require_unrestricted_owner(monkeypatch):
    from types import SimpleNamespace

    from application.knowledge import document_definitions, knowledge_store
    from core.knowledge.document_definitions import DocumentDefinition
    from core.query.firewall import EVERYTHING
    from knoria_api.project_graph import definitions_compared

    doc = SimpleNamespace(project_id="p")
    state = SimpleNamespace(
        knowledge=SimpleNamespace(active=lambda p: 1), artifacts=None, expansion_registry=None
    )
    snapshot = SimpleNamespace(metrics=[], terms=[])
    monkeypatch.setattr(knowledge_store, "load_snapshot", lambda *args: snapshot)
    monkeypatch.setattr("knoria_api.project_graph.view_of", lambda *args: snapshot)
    d = DocumentDefinition(word="Duration", meaning="Days", document_id="d")
    for role, scope, allowed in [
        (Role.OWNER, EVERYTHING, True),
        (Role.EDITOR, EVERYTHING, False),
        (Role.VIEWER, EVERYTHING, False),
        (Role.OWNER, DataScope(tables=frozenset()), False),
    ]:
        projects = SimpleNamespace(
            scope_of=lambda *args, s=scope: s, role_of=lambda *args, r=role: r
        )
        calls = []

        def found(*args, review, seen=calls):
            seen.append(review)
            return [{"definition": d, "questions": [{"kind": "missing", "ask": "Which trips?"}]}]

        monkeypatch.setattr(document_definitions, "compared_in", found)
        metrics, questions = definitions_compared(state, projects, doc, "u")
        assert not metrics
        assert bool(questions) == allowed
        assert calls == [snapshot if allowed else None]
