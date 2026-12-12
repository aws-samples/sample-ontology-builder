"""Source descriptions are reviewed before the first run, and pinned to candidates later."""

import io

import pytest
from openpyxl import Workbook

from application.documents.document_store import load_segment, original_key
from application.projects.access import Role
from application.projects.source_context_objects import material_key
from application.projects.source_context_store import ContextChanged
from core.documents.model import PageAnalysis
from core.query import direct, intent
from core.query.firewall import DataScope
from core.source_context.model import MaterialRef

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


@pytest.fixture
def project(client, as_user, app):
    project = client.post("/projects", json={"name": "context"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "viewer", Role.VIEWER)
    return project


def call(client, as_user, method, path, **body):
    response = getattr(client, method)(path, json=body, headers=as_user("alice"))
    assert response.status_code < 300, response.text
    return response.json()


def attach(
    app,
    client,
    as_user,
    project,
    *,
    source_id="",
    request_id="same-request",
    purpose="schema",
    content=None,
):
    root = f"/projects/{project}"
    ticket = call(client, as_user, "post", root + "/documents", files=["schema.xlsx"])["uploads"][0]
    doc = ticket["document"]
    draft = call(
        client,
        as_user,
        "post",
        root + "/source-context",
        request_id=request_id,
        materials=[{"document_id": doc["id"], "purpose": purpose}],
        source_id=source_id,
    )
    assert draft["draft"]["phase"] == "waiting_documents"
    book = Workbook()
    book.active.append(["서비스", "컬렉션", "필드 경로", "타입", "설명"])
    book.active.append(["Sales", "sales_txn", "guid", "String", "고객 식별자"])
    book.active.append(["Sales", "user_mst", "guid", "String", "가입자 식별자"])
    data = io.BytesIO()
    book.save(data)
    app.state.document_files.write(
        original_key(app.state.documents.get(project, doc["id"])),
        content if content is not None else data.getvalue(),
        doc["media_type"],
    )
    completed = call(client, as_user, "post", root + f"/documents/{doc['id']}/complete")
    assert completed["status"] == "analyzed", completed
    id = draft["draft"]["id"]
    return client.get(root + f"/source-context/{id}", headers=as_user("alice")).json()


def approved(client, as_user, project, view, *, term=True):
    path = f"/projects/{project}/source-context/{view['draft']['id']}"
    extra = {}
    if term:
        collection = next(c for c in view["collections"] if c["name"] == "sales_txn")
        extra["terms"] = [
            {
                "term": "매출 내역",
                "meaning": "판매 원장의 거래 목록",
                "requirement": "resource",
                "collections": [collection["id"]],
            }
        ]
    selected = call(
        client, as_user, "patch", path, version=view["draft"]["version"], accept_exact=True, **extra
    )
    return call(client, as_user, "post", path + "/confirm", version=selected["draft"]["version"])


def term_review(app, client, as_user, project, *, different=True, narrow=False, synonyms=None):
    from core.source_context.model import Claim

    view = attach(app, client, as_user, project)
    service = app.state.source_context
    draft = service.get(project, view["draft"]["id"])
    ref = draft.material_refs[0]
    material = service.material(project, ref)
    collections = {c.name: c.id for c in material.collections}
    a, b = collections["sales_txn"], collections["user_mst"]
    citation = material.claims[0].citation
    claims = [
        Claim(
            id="term-a",
            collection=a,
            kind="term",
            term="Clients",
            description="Definition A",
            synonyms=["Customer"] if synonyms is None else synonyms,
            citation=citation.model_copy(update={"quote": "Definition A"}),
        ),
        Claim(
            id="term-b",
            collection=b,
            kind="term",
            term="Clients",
            description="Definition B" if different else "Definition A",
            synonyms=["customer"],
            citation=citation.model_copy(update={"quote": "Definition B", "segment": 1}),
        ),
    ]
    if narrow:
        claims.append(
            claims[0].model_copy(
                update={"id": "term-a2", "collection": b, "citation": claims[1].citation}
            )
        )
    service.files.put_json(
        material_key(project, ref),
        material.model_copy(update={"claims": [*material.claims, *claims]}).model_dump_json(),
    )
    root = f"/projects/{project}"
    call(
        client,
        as_user,
        "post",
        root + "/sources",
        name="Sales",
        config=CONFIG,
        context_draft_id=draft.id,
    )
    path = root + f"/source-context/{draft.id}"
    view = client.get(path, headers=as_user("alice")).json()
    return root, path, view, a, b


@pytest.mark.parametrize(("different", "narrow"), [(True, False), (False, False), (True, True)])
def test_term_selection_publishes_only_its_definition_scope_and_normalized_synonyms(
    app, client, as_user, project, different, narrow, scoped
):
    root, path, view, a, b = term_review(
        app, client, as_user, project, different=different, narrow=narrow
    )
    assert len(view["term_alternatives"]["Clients"]) == (2 if different else 1)
    # Beside the documented term, one for each service the dictionary groups by.
    [choice] = [t for t in view["terms"] if t["term"] == "Clients"]
    # An old client sends the former aggregate scope; the server must settle it too.
    choice.update(
        meaning="Definition A",
        collections=[a] if narrow else [a, b],
        synonyms=["Customer", "customer"],
    )
    selected = call(
        client,
        as_user,
        "patch",
        path,
        version=view["draft"]["version"],
        terms=[choice],
        accept_exact=True,
    )
    [term] = selected["terms"]
    assert set(term["collections"]) == ({a} if different else {a, b})
    assert term["synonyms"] == ["Customer"]
    assert len(term["citations"]) == (1 if different and not narrow else 2)
    confirmed = call(
        client, as_user, "post", path + "/confirm", version=selected["draft"]["version"]
    )
    done = call(client, as_user, "post", path + "/analyze", version=confirmed["draft"]["version"])
    assert done["analysis"]["status"] == "succeeded", done
    snapshot = client.get(root + "/knowledge/pages", headers=as_user("alice")).json()["data"][
        "snapshot"
    ]
    term = next(t for t in snapshot["terms"] if t["term"] == "Clients")
    expected = ["game_dw.sales_txn"] if different else ["game_dw.sales_txn", "game_dw.user_mst"]
    assert {r["table"] for r in term["refers"]} == set(scoped(project, expected))


def test_a_term_list_over_the_former_300_is_saved_whole(app, client, as_user, project):
    """A person's term list replaces the draft's: one of 821 terms saved as sent, past the
    300 the review once took (a customer's three specs gave 821)."""
    from knoria_api.source_context import MAX_REVIEW_TERMS

    _, path, view, a, _ = term_review(app, client, as_user, project)
    many = [
        {**view["terms"][0], "term": f"Term {i}", "meaning": f"Meaning {i}", "collections": [a]}
        for i in range(821)
    ]
    saved = call(client, as_user, "patch", path, version=view["draft"]["version"], terms=many)
    assert [t["term"] for t in saved["terms"]] == [t["term"] for t in many]
    over = client.patch(
        path,
        json={"version": saved["draft"]["version"], "terms": many * 3},
        headers=as_user("alice"),
    )
    assert len(many * 3) > MAX_REVIEW_TERMS and over.status_code == 422


def test_synonym_supplement_overflow_preserves_readable_draft_and_allows_correction(
    app, client, as_user, project, monkeypatch
):
    _, path, view, a, _ = term_review(
        app, client, as_user, project, synonyms=["Document alias one", "Document alias two"]
    )
    service = app.state.source_context
    old = service.get(project, view["draft"]["id"])
    body = service.artifacts.get_json(old.body_key)
    aliases = [f"User alias {i}" for i in range(30)]
    choice = {
        **view["terms"][0],
        "meaning": "Definition A",
        "collections": [a],
        "synonyms": aliases,
    }
    # A rejected supplement must reach neither the artifact store nor the draft pointer.
    with monkeypatch.context() as checked:
        checked.setattr(
            service.artifacts, "put_json", lambda *_: pytest.fail("wrote invalid draft")
        )
        rejected = client.patch(
            path, json={"version": old.version, "terms": [choice]}, headers=as_user("alice")
        )
    assert rejected.status_code == 422, rejected.text
    assert "동의어" in rejected.json()["detail"]
    assert service.get(project, old.id) == old
    assert service.artifacts.get_json(old.body_key) == body
    assert client.get(path, headers=as_user("alice")).status_code == 200
    choice["synonyms"] = aliases[:28]
    repaired = call(client, as_user, "patch", path, version=old.version, terms=[choice])
    assert len(repaired["terms"][0]["synonyms"]) == 30
    reloaded = client.get(path, headers=as_user("alice"))
    assert reloaded.status_code == 200
    assert reloaded.json()["terms"] == repaired["terms"]


def test_draft_write_revalidates_nested_models_before_any_write(
    app, client, as_user, project, monkeypatch
):
    from core.source_context.model import ContextError

    _, _, view, _, _ = term_review(app, client, as_user, project)
    service = app.state.source_context
    old = service.get(project, view["draft"]["id"])
    context = service.body(old)
    invalid = context.model_copy(
        update={
            "terms": [
                context.terms[0].model_copy(update={"synonyms": [f"alias {i}" for i in range(32)]}),
            ]
        }
    )
    monkeypatch.setattr(service.artifacts, "put_json", lambda *_: pytest.fail("wrote invalid body"))
    with pytest.raises(ContextError):
        service._write_body(old, app.state.sources.get(project, old.source_id), invalid, [], [])
    assert service.get(project, old.id) == old


@pytest.mark.parametrize("purpose", ["schema", "guide"])
def test_schema_attachment_holds_first_analysis_and_pins_approved_revision(
    app, client, as_user, project, profiler, purpose, scoped
):
    root = f"/projects/{project}"
    pipeline = app.state.document_starter._pipeline
    pipeline.page_fn = lambda *_: pytest.fail("Typed schema rows need no model reading")
    pipeline.invoke = lambda *_: pytest.fail("Typed schema rows need no model extraction")
    view = attach(app, client, as_user, project, purpose=purpose)
    assert view["draft"]["phase"] == "ready"
    assert not profiler.calls
    source = call(
        client,
        as_user,
        "post",
        root + "/sources",
        name="Sales",
        config=CONFIG,
        context_draft_id=view["draft"]["id"],
    )
    assert app.state.knowledge.active(project) is None
    assert not profiler.calls
    again = call(
        client,
        as_user,
        "post",
        root + "/sources",
        name="Sales",
        config=CONFIG,
        context_draft_id=view["draft"]["id"],
    )
    assert again["id"] == source["id"]
    assert len(app.state.sources.list(project)) == 1
    path = root + f"/source-context/{view['draft']['id']}"
    view = client.get(path, headers=as_user("alice")).json()
    assert view["counts"] == {"exact": 2}
    view = approved(client, as_user, project, view)
    assert app.state.knowledge.active(project) is None
    done = call(client, as_user, "post", path + "/analyze", version=view["draft"]["version"])
    assert done["analysis"]["status"] == "succeeded", done
    revision = done["draft"]["confirmed_revision"]
    assert done["analysis"]["context_revision"] == revision
    seen = client.get(root + "/knowledge/pages", headers=as_user("alice")).json()["data"][
        "snapshot"
    ]
    # Scoped from its first version (schema 3), which also reads source context (2).
    assert seen["schema_version"] == 3
    assert seen["source_context"] == {source["id"]: revision}
    assert (
        next(t for t in seen["tables"] if t["name"] == "sales_txn")["columns"][0]["description"]
        == "고객 식별자"
    )
    context = client.get(root + "/knowledge/source-context", headers=as_user("alice")).json()
    assert context["terms"][0]["tables"] == scoped(project, ["game_dw.sales_txn"])
    # Stored semantics stay readable when the write flag is disabled.
    app.state.source_context_enabled = False
    assert app.state.question_runner.snapshot(project, "alice")._source_context["terms"]
    assert not app.state.knowledge_changes.pending(project)


@pytest.mark.parametrize("has_schema", [False, True])
def test_automatic_workbook_reads_definitions_and_rules_together_with_any_schema(
    app, client, as_user, project, has_schema
):
    book = Workbook()
    if has_schema:
        book.active.title = "columns"
        book.active.append(["테이블명", "컬럼명", "자료형", "설명"])
        book.active.append(["sales_txn", "guid", "string", "고객 식별자"])
        sheet = book.create_sheet("guide")
    else:
        sheet = book.active
    sheet.append(["업무 용어", "정의", "샘플 SQL"])
    sheet.append(["매출 내역", "판매 원장의 거래 목록", "SELECT guid FROM sales_txn"])
    sheet.append(["매출 집계", "취소 거래는 제외한다.", ""])
    output = io.BytesIO()
    book.save(output)
    book.close()
    reference_index = int(has_schema)
    read = []
    pipeline = app.state.document_starter._pipeline

    def page(segment, _image):
        read.append(segment)
        return PageAnalysis(summary="업무 용어와 집계 규칙")

    def invoke(_body):
        # The schema alone has not been published as an already-complete attachment.
        [draft] = app.state.source_context_records.list(project)
        [selected] = draft.materials
        document = app.state.documents.get(project, selected.document_id)
        assert document.status == "processing"
        original = app.state.document_files.read(original_key(document), document.file_version)
        import hashlib

        ref = MaterialRef(
            document_id=document.id,
            purpose="guide",
            analysis_version=1,
            sha256=hashlib.sha256(original).hexdigest(),
        )
        assert app.state.document_files.stat(material_key(project, ref)) is None
        result = {
            "summary": "업무 용어와 집계 규칙",
            "entities": [],
            "relations": [],
            "statements": [
                {
                    "kind": "definition",
                    "term": "매출 내역",
                    "text": "판매 원장의 거래 목록",
                    "quote": {"segment": reference_index, "quote": "판매 원장의 거래 목록"},
                },
                {
                    "kind": "rule",
                    "term": "매출 집계",
                    "text": "취소 거래는 제외한다.",
                    "quote": {"segment": reference_index, "quote": "취소 거래는 제외한다."},
                },
            ],
        }
        return {"output": {"message": {"content": [{"toolUse": {"input": result}}]}}}

    pipeline.page_fn = page
    pipeline.invoke = invoke
    view = attach(app, client, as_user, project, purpose="guide", content=output.getvalue())
    assert view["draft"]["phase"] == "ready"
    [ref] = [MaterialRef.model_validate(r) for r in view["draft"]["material_refs"]]
    material = app.state.source_context.material(project, ref)
    assert [c.kind for c in material.claims] == (["field"] if has_schema else []) + [
        "term",
        "rule",
    ]
    assert {c.name for c in material.collections} == ({"sales_txn"} if has_schema else set())
    assert len(read) == 1 and read[0].index == reference_index
    assert "SELECT guid FROM sales_txn" in read[0].text
    document = app.state.documents.get(project, ref.document_id)
    assert document.extracted == document.segments == 1 + int(has_schema)
    for claim in material.claims:
        c = claim.citation
        segment = load_segment(app.state.document_files, project, ref.document_id, c.segment)
        assert segment.text[c.start : c.end] == c.quote
    # Connection material stays within its source review, without an unrelated change set.
    assert not app.state.knowledge_changes.pending(project)


def test_existing_source_publishes_candidate_without_replacing_active_meaning(
    app, client, as_user, project
):
    root = f"/projects/{project}"
    source = call(client, as_user, "post", root + "/sources", name="Sales", config=CONFIG)
    active = app.state.knowledge.active(project).version
    view = attach(app, client, as_user, project, source_id=source["id"])
    assert view["draft"]["phase"] == "review"
    view = approved(client, as_user, project, view)
    path = root + f"/source-context/{view['draft']['id']}"
    done = call(client, as_user, "post", path + "/analyze", version=view["draft"]["version"])
    assert done["analysis"]["status"] == "succeeded", done
    assert done["analysis"]["candidate"]
    assert app.state.knowledge.active(project).version == active
    assert not app.state.question_runner.snapshot(project, "alice").source_context
    # Repeat submission returns the same run, not another candidate.
    again = call(client, as_user, "post", path + "/analyze", version=done["draft"]["version"])
    assert again["analysis"]["id"] == done["analysis"]["id"]


def test_context_review_requires_whole_editor_and_uses_compare_and_swap(
    app, client, as_user, project
):
    source = call(
        client, as_user, "post", f"/projects/{project}/sources", name="Sales", config=CONFIG
    )
    view = attach(app, client, as_user, project, source_id=source["id"])
    path = f"/projects/{project}/source-context/{view['draft']['id']}"
    assert client.get(path, headers=as_user("viewer")).status_code == 403
    assert client.get(path, headers=as_user("outsider")).status_code == 404
    old_version = view["draft"]["version"]
    call(client, as_user, "patch", path, version=old_version, accept_exact=True)
    assert (
        client.patch(
            path, json={"version": old_version, "terms": []}, headers=as_user("alice")
        ).status_code
        == 409
    )
    assert (
        client.get(path + f"/bindings?version={old_version}", headers=as_user("alice")).status_code
        == 409
    )


def test_active_context_scope_hides_unavailable_inventory_and_private_bindings(
    app, client, as_user, project, scoped
):
    view = attach(app, client, as_user, project)
    call(
        client,
        as_user,
        "post",
        f"/projects/{project}/sources",
        name="Sales",
        config=CONFIG,
        context_draft_id=view["draft"]["id"],
    )
    path = f"/projects/{project}/source-context/{view['draft']['id']}"
    view = client.get(path, headers=as_user("alice")).json()
    view = approved(client, as_user, project, view)
    call(client, as_user, "post", path + "/analyze", version=view["draft"]["version"])
    whole = app.state.question_runner.snapshot(project, "alice")
    users = scoped(project, "game_dw.user_mst")
    narrowed = app.state.question_runner.snapshot(project, "alice", DataScope(tables=[users]))
    assert whole._source_context["terms"]
    assert not narrowed._source_context["terms"]
    assert set(narrowed._source_context["tables"]) == {users}


def test_a_narrowed_member_reads_the_context_of_what_their_scope_shows(
    app, client, as_user, project, scoped
):
    """The MCP tool's route and the question path, for a member narrowed to one table and
    then to every table but one column: nothing of the hidden table, nor the description
    of the hidden column, is served."""
    view = attach(app, client, as_user, project)
    call(
        client,
        as_user,
        "post",
        f"/projects/{project}/sources",
        name="Sales",
        config=CONFIG,
        context_draft_id=view["draft"]["id"],
    )
    path = f"/projects/{project}/source-context/{view['draft']['id']}"
    view = approved(client, as_user, project, client.get(path, headers=as_user("alice")).json())
    call(client, as_user, "post", path + "/analyze", version=view["draft"]["version"])
    route = f"/projects/{project}/knowledge/source-context"
    whole = client.get(f"/projects/{project}/knowledge/pages", headers=as_user("alice"))
    assert "고객 식별자" in whole.text and "매출 내역" in whole.text
    assert "sales_txn" in client.get(route, headers=as_user("viewer")).text

    users = scoped(project, "game_dw.user_mst")
    app.state.projects.set_scope(project, "viewer", DataScope(tables=frozenset({users})))
    seen = client.get(route, headers=as_user("viewer"))
    assert seen.status_code == 200, seen.text
    assert set(seen.json()["tables"]) == {users}
    assert not seen.json()["terms"]
    assert "sales_txn" not in seen.text and "매출 내역" not in seen.text
    asked = app.state.question_runner.snapshot(project, "viewer")
    assert "sales_txn" not in str(asked._source_context)

    app.state.projects.set_scope(
        project,
        "viewer",
        DataScope(denied_columns=frozenset({scoped(project, "game_dw.sales_txn.guid")})),
    )
    seen = client.get(route, headers=as_user("viewer"))
    assert seen.status_code == 200, seen.text
    assert "고객 식별자" not in seen.text
    knowledge = client.get(f"/projects/{project}/knowledge/pages", headers=as_user("viewer"))
    assert "고객 식별자" not in knowledge.text
    asked = app.state.question_runner.snapshot(project, "viewer")
    sales = next(t for t in asked.tables if t.id == scoped(project, "game_dw.sales_txn"))
    assert "guid" not in {c.name for c in sales.columns}
    assert "고객 식별자" not in str(intent.catalog(asked)) + str(direct.catalog(asked))


def test_deleted_project_or_old_lease_cannot_finish_a_draft(app, client, as_user, project):
    view = attach(app, client, as_user, project)
    service = app.state.source_context
    old = service.get(project, view["draft"]["id"])
    newer = service._save(old, error="newer")
    with pytest.raises(ContextChanged):
        service._save(old, error="old worker")
    assert service.get(project, old.id).version == newer.version
    assert service.get(project, old.id).error == "newer"


def test_prepared_materials_can_be_reused_after_correcting_connection_settings(
    app, client, as_user, project, connector
):
    view = attach(app, client, as_user, project)
    path = f"/projects/{project}/source-context/{view['draft']['id']}"
    first = call(client, as_user, "post", path + "/reuse", request_id="attempt-one")
    again = call(client, as_user, "post", path + "/reuse", request_id="attempt-one")
    assert again["draft"]["id"] == first["draft"]["id"]
    connector.fail = True
    failed = client.post(
        f"/projects/{project}/sources",
        json={"name": "Wrong", "config": CONFIG, "context_draft_id": first["draft"]["id"]},
        headers=as_user("alice"),
    )
    assert failed.status_code == 422
    connector.fail = False
    second = call(client, as_user, "post", path + "/reuse", request_id="corrected-settings")
    source = call(
        client,
        as_user,
        "post",
        f"/projects/{project}/sources",
        name="Corrected",
        config=CONFIG,
        context_draft_id=second["draft"]["id"],
    )
    assert source["name"] == "Corrected"
    assert len(app.state.documents.list(project)) == 1
    assert len(app.state.sources.list(project)) == 1
    assert app.state.knowledge.active(project) is None


def test_lost_confirmation_response_resumes_the_same_frozen_revision(
    app, client, as_user, project, monkeypatch
):
    view = attach(app, client, as_user, project)
    call(
        client,
        as_user,
        "post",
        f"/projects/{project}/sources",
        name="Source",
        config=CONFIG,
        context_draft_id=view["draft"]["id"],
    )
    path = f"/projects/{project}/source-context/{view['draft']['id']}"
    view = client.get(path, headers=as_user("alice")).json()
    view = call(client, as_user, "patch", path, version=view["draft"]["version"], accept_exact=True)
    put = app.state.artifacts.put_json
    interrupted = False

    def once(key, value):
        nonlocal interrupted
        if key.endswith("/revision.json") and not interrupted:
            interrupted = True
            raise RuntimeError("response lost")
        put(key, value)

    monkeypatch.setattr(app.state.artifacts, "put_json", once)
    with pytest.raises(RuntimeError, match="response lost"):
        client.post(
            path + "/confirm", json={"version": view["draft"]["version"]}, headers=as_user("alice")
        )
    frozen = app.state.source_context.get(project, view["draft"]["id"])
    assert frozen.phase == "confirming"
    assert client.get(path, headers=as_user("alice")).status_code == 200
    finished = call(client, as_user, "post", path + "/confirm", version=view["draft"]["version"])
    assert finished["draft"]["confirmed_revision"] == frozen.confirmed_revision
    revision = app.state.source_context.revision(
        project, frozen.source_id, frozen.confirmed_revision
    )
    assert revision.created_at == frozen.confirmed_at
    assert app.state.knowledge.active(project) is None


def test_confirmed_materials_and_project_scope_cannot_be_bypassed(app, client, as_user, project):
    view = attach(app, client, as_user, project)
    other = client.post("/projects", json={"name": "other"}, headers=as_user("alice")).json()["id"]
    material = view["draft"]["materials"][0]
    invalid = client.post(
        f"/projects/{other}/source-context",
        json={"request_id": "other", "materials": [material]},
        headers=as_user("alice"),
    )
    assert invalid.status_code == 422
    source = call(
        client,
        as_user,
        "post",
        f"/projects/{project}/sources",
        name="Source",
        config=CONFIG,
        context_draft_id=view["draft"]["id"],
    )
    # The regular analysis button cannot silently skip this initial attachment.
    assert (
        client.post(
            f"/projects/{project}/sources/{source['id']}/analyses", headers=as_user("alice")
        ).status_code
        == 422
    )
    path = f"/projects/{project}/source-context/{view['draft']['id']}"
    view = approved(client, as_user, project, client.get(path, headers=as_user("alice")).json())
    assert (
        client.delete(
            f"/projects/{project}/documents/{material['document_id']}", headers=as_user("alice")
        ).status_code
        == 409
    )
    assert (
        client.post(
            path + "/cancel", json={"version": view["draft"]["version"]}, headers=as_user("alice")
        ).status_code
        == 409
    )


def test_an_import_keeps_its_success_when_document_binding_needs_retry(
    app, client, as_user, project, monkeypatch
):
    view = attach(app, client, as_user, project)
    original = app.state.source_context.bind_source

    def failed(*_args, **_kwargs):
        raise ValueError("transient artifact read")

    monkeypatch.setattr(app.state.source_context, "bind_source", failed)
    source = call(
        client,
        as_user,
        "post",
        f"/projects/{project}/sources",
        name="Source",
        config=CONFIG,
        context_draft_id=view["draft"]["id"],
    )
    assert source["status"] == "ready" and source["capture"]
    path = f"/projects/{project}/source-context/{view['draft']['id']}"
    failed_view = client.get(path, headers=as_user("alice")).json()
    assert failed_view["draft"]["phase"] == "failed"
    assert app.state.knowledge.active(project) is None
    monkeypatch.setattr(app.state.source_context, "bind_source", original)
    retried = call(
        client, as_user, "post", path + "/retry", version=failed_view["draft"]["version"]
    )
    assert retried["draft"]["phase"] == "review"
    assert retried["counts"]["exact"] == 2


def test_recapture_preserves_reviewed_mappings_but_requires_a_new_revision(
    app, client, as_user, project
):
    view = attach(app, client, as_user, project)
    source = call(
        client,
        as_user,
        "post",
        f"/projects/{project}/sources",
        name="Source",
        config=CONFIG,
        context_draft_id=view["draft"]["id"],
    )
    path = f"/projects/{project}/source-context/{view['draft']['id']}"
    view = approved(client, as_user, project, client.get(path, headers=as_user("alice")).json())
    call(client, as_user, "post", path + "/analyze", version=view["draft"]["version"])
    active = app.state.knowledge.active(project).version
    call(client, as_user, "post", f"/projects/{project}/sources/{source['id']}/capture")
    drafts = app.state.source_context_records.list(project)
    refresh = next(d for d in drafts if d.id != view["draft"]["id"])
    assert refresh.phase == "review" and not refresh.confirmed_revision
    context = app.state.source_context.body(refresh)
    assert len(context.terms) == 1
    assert sum(b.accepted for b in context.bindings) == 2
    assert app.state.knowledge.active(project).version == active


def connected(app, client, as_user, project):
    view = attach(app, client, as_user, project)
    call(
        client,
        as_user,
        "post",
        f"/projects/{project}/sources",
        name="Sales",
        config=CONFIG,
        context_draft_id=view["draft"]["id"],
    )
    path = f"/projects/{project}/source-context/{view['draft']['id']}"
    return path, client.get(path, headers=as_user("alice")).json()


def test_collections_bind_and_their_exact_descriptions_apply_without_a_person(
    app, client, as_user, project
):
    path, view = connected(app, client, as_user, project)
    assert view["matched"]
    named = {c["id"]: c["name"] for c in view["collections"]}
    assert {named[m["collection"]]: m["basis"] for m in view["matches"]} == {
        "sales_txn": "auto",
        "user_mst": "auto",
    }
    assert view["matches"][0]["candidates"][0]["name"] == "exact"
    assert view["accepted"] == 2 and view["open_conflicts"] == 0
    # Applying needs nothing more from the person.
    confirmed = call(client, as_user, "post", path + "/confirm", version=view["draft"]["version"])
    assert confirmed["draft"]["phase"] == "confirmed"
    assert confirmed["matched"]


def test_a_persons_choice_and_left_out_description_survive_binding_again(
    app, client, as_user, project
):
    path, view = connected(app, client, as_user, project)
    sales = next(d for d in view["datasets"] if d["root_table"].endswith("sales_txn"))
    users = next(d for d in view["datasets"] if d["root_table"].endswith("user_mst"))
    left_out = next(
        b["id"]
        for b in client.get(
            path + f"/bindings?version={view['draft']['version']}", headers=as_user("alice")
        ).json()["bindings"]
        if b["collection"]["name"] == "sales_txn"
    )
    view = call(
        client, as_user, "patch", path, version=view["draft"]["version"], accept_remove=[left_out]
    )
    view = call(
        client,
        as_user,
        "patch",
        path,
        version=view["draft"]["version"],
        choices=[{"dataset": users["id"], "collection": None}],
    )
    basis = {m["dataset"]: (m["basis"], m["collection"]) for m in view["matches"]}
    assert basis[users["id"]] == ("person", None)
    assert basis[sales["id"]][0] == "auto"
    assert [(c["dataset"], c["collection"]) for c in view["choices"]] == [(users["id"], None)]
    assert view["accepted"] == 0
    view = call(client, as_user, "post", path + "/rebind", version=view["draft"]["version"])
    basis = {m["dataset"]: (m["basis"], m["collection"]) for m in view["matches"]}
    assert basis[users["id"]] == ("person", None)
    assert view["accepted"] == 0
    # Back to the evidence: the person's choice dropped, the collection binds again and
    # its exact description applies; the one left out stays out.
    view = call(client, as_user, "patch", path, version=view["draft"]["version"], choices=[])
    assert {m["basis"] for m in view["matches"]} == {"auto"}
    assert view["accepted"] == 1


def test_a_body_bound_before_choices_were_kept_reads_its_collections_as_chosen(
    app, client, as_user, project
):
    path, view = connected(app, client, as_user, project)
    records = app.state.source_context_records
    draft = records.get(project, view["draft"]["id"])
    # As a release before this one wrote it: no match_key.
    records.put(draft.model_copy(update={"match_key": ""}), draft.version)
    view = client.get(path, headers=as_user("alice")).json()
    assert not view["matched"] and view["matches"] == []
    assert view["datasets"][0]["collection_id"]
    view = call(client, as_user, "post", path + "/rebind", version=view["draft"]["version"])
    assert view["matched"]
    assert {m["basis"] for m in view["matches"]} == {"person"}


def test_an_analysis_that_succeeded_is_not_timed_out_by_the_draft_s_deadline(
    app, client, as_user, project
):
    """A draft says analyzing while its run works, and the run says how it ended. Read
    more than the draft's job deadline after it was confirmed, a run that succeeded is
    still the candidate it made, not a job that ran out of time; a draft analyzing with
    no run yet still is one."""
    from datetime import UTC, datetime, timedelta

    from application.projects.source_context import JOB_DEADLINE

    root = f"/projects/{project}"
    source = call(client, as_user, "post", root + "/sources", name="Sales", config=CONFIG)
    view = approved(
        client, as_user, project, attach(app, client, as_user, project, source_id=source["id"])
    )
    path = root + f"/source-context/{view['draft']['id']}"
    done = call(client, as_user, "post", path + "/analyze", version=view["draft"]["version"])
    assert done["analysis"]["status"] == "succeeded" and done["draft"]["phase"] == "analyzing"
    records = app.state.source_context.records
    key = (project, view["draft"]["id"])

    def aged(**update):
        stored = records._drafts[key]
        past = datetime.now(UTC) - JOB_DEADLINE - timedelta(minutes=1)
        records._drafts[key] = stored.model_copy(update={"updated_at": past, **update})

    def read():
        response = client.get(path, headers=as_user("alice"))
        assert response.status_code == 200, response.text
        return response.json()

    aged()
    now = read()
    assert now["draft"]["phase"] == "analyzing" and not now["draft"]["error"]
    assert now["draft"]["candidate"] and now["analysis"]["status"] == "succeeded"
    aged(analysis_id="")
    now = read()
    assert now["draft"]["phase"] == "confirmed" and now["draft"]["error"]


def test_a_workbook_analysed_before_it_was_attached_as_a_glossary_has_its_code_tables_read(
    app, client, as_user, project
):
    """A spec workbook analysed as an ordinary document, then attached as a glossary: its
    code tables are read as a schema reading has them, beside its statements."""
    root = f"/projects/{project}"
    pipeline = app.state.document_starter._pipeline
    pipeline.page_fn = lambda _segment, _image: PageAnalysis(summary="코드 명세")
    empty = {"summary": "코드 명세", "entities": [], "relations": [], "statements": []}
    pipeline.invoke = lambda _body: {
        "output": {"message": {"content": [{"toolUse": {"input": empty}}]}}
    }
    doc = call(client, as_user, "post", root + "/documents", files=["codes.xlsx"])["uploads"][0][
        "document"
    ]
    book = Workbook()
    book.active.append(["컬렉션", "필드", "코드", "설명"])
    book.active.append(["sales_txn", "status", "PAID", "결제 완료 (화면 표시 완료)"])
    book.active.append(["sales_txn", "status", "VOID", "결제 취소"])
    data = io.BytesIO()
    book.save(data)
    app.state.document_files.write(
        original_key(app.state.documents.get(project, doc["id"])),
        data.getvalue(),
        doc["media_type"],
    )
    assert call(client, as_user, "post", root + f"/documents/{doc['id']}/complete")["status"] == (
        "analyzed"
    )
    view = call(
        client,
        as_user,
        "post",
        root + "/source-context",
        request_id="glossary-codes",
        materials=[{"document_id": doc["id"], "purpose": "glossary"}],
    )
    service = app.state.source_context
    draft = service.get(project, view["draft"]["id"])
    [ref] = draft.material_refs
    assert ref.parser_version == "source-context-3"
    material = service.material(project, ref)
    [coded] = [c for c in material.claims if "문서 코드표:" in c.description]
    assert coded.path == ["k:status"]
    assert "`PAID` = 결제 완료 (화면 표시 «완료»)" in coded.description
    assert [c.name for c in material.collections] == ["sales_txn"]


def test_a_draft_of_suggested_terms_only_passes_confirmation(app, client, as_user, project):
    """Suggestions a person need not edit: listed services split, terms sharing a name
    joined, and none the knowledge already defines otherwise."""
    from core.source_context.model import Claim

    root = f"/projects/{project}"
    taught = [
        {
            "kind": "term.add",
            "term": {
                "term": word,
                "meaning": f"사람이 정한 {word}",
                "source": "business",
                "added_by": "alice",
                "added_at": "2026-10-01T00:00:00Z",
            },
        }
        for word in ("Alpha", "Gamma")
    ]
    impact = call(client, as_user, "post", root + "/knowledge/impact", changes=taught, run=False)
    call(
        client,
        as_user,
        "post",
        root + "/knowledge/changes",
        changes=taught,
        apply=True,
        base_version=impact["base_version"],
        impact_token=impact["impact_token"],
    )
    view = attach(app, client, as_user, project)
    service = app.state.source_context
    draft = service.get(project, view["draft"]["id"])
    [ref] = draft.material_refs
    material = service.material(project, ref)
    citation = material.claims[0].citation
    listed = ["alpha, beta", "BETA, Alpha"]
    collections = [
        c.model_copy(update={"service": listed[i % 2], "group": "Gamma"})
        for i, c in enumerate(material.collections)
    ]
    claims = [
        Claim(
            id="term-pair",
            collection="",
            kind="term",
            term="DE/DF",
            description="두 이름의 같은 서비스",
            citation=citation,
        ),
        Claim(
            id="term-one",
            collection="",
            kind="term",
            term="DF",
            description="같은 서비스의 다른 설명",
            synonyms=["DE"],
            citation=citation.model_copy(update={"segment": 1}),
        ),
    ]
    service.files.put_json(
        material_key(project, ref),
        material.model_copy(
            update={"collections": collections, "claims": [*material.claims, *claims]}
        ).model_dump_json(),
    )
    call(
        client,
        as_user,
        "post",
        root + "/sources",
        name="Sales",
        config=CONFIG,
        context_draft_id=draft.id,
    )
    path = root + f"/source-context/{draft.id}"
    view = client.get(path, headers=as_user("alice")).json()
    terms = {t["term"]: t for t in view["terms"]}
    assert "Alpha" not in terms and "alpha" not in terms and "Gamma" not in terms
    assert "beta" in terms and terms["beta"]["synonyms"] == []
    assert len(terms["beta"]["collections"]) == 2
    [joined] = [t for t in terms.values() if t["term"] in {"DE/DF", "DF"}]
    assert {s.casefold() for s in joined["synonyms"]} == {"de", "de/df"}
    confirmed = call(client, as_user, "post", path + "/confirm", version=view["draft"]["version"])
    assert confirmed["draft"]["phase"] == "confirmed"


@pytest.mark.parametrize("already_analyzed", [False, True])
def test_text_glossary_fields_reach_only_their_own_columns(
    app, client, as_user, project, already_analyzed
):
    from core.analysis.interpret import ColumnMeaning

    analysis = app.state.analysis_starter._pipeline
    interpret = analysis.interpret_fn

    def with_identifiers(table, *args, **kwargs):
        result = interpret(table, *args, **kwargs)
        meaning = ColumnMeaning(
            column="guid", label="Account", description="Account identifier", role="identifier"
        )
        assert "Identifies" in table.columns[0].description
        result.interpretation.columns = [meaning]
        return result

    analysis.interpret_fn = with_identifiers
    root = f"/projects/{project}"
    pipeline = app.state.document_starter._pipeline
    pipeline.page_fn = lambda _segment, _image: PageAnalysis(summary="Account fields")
    empty = {"summary": "Account fields", "entities": [], "relations": [], "statements": []}
    pipeline.invoke = lambda _body: {
        "output": {"message": {"content": [{"toolUse": {"input": empty}}]}}
    }
    words = (
        "sales_txn.guid: Label: 'Paying account'. Identifies the customer of this transaction.\n"
        "user_mst.guid: Label: 'Registered account'. Identifies the member at registration."
    )
    [ticket] = call(client, as_user, "post", root + "/documents", files=["accounts.txt"])["uploads"]
    doc = ticket["document"]
    app.state.document_files.write(
        original_key(app.state.documents.get(project, doc["id"])), words.encode(), doc["media_type"]
    )
    complete = root + f"/documents/{doc['id']}/complete"
    if already_analyzed:
        assert call(client, as_user, "post", complete)["status"] == "analyzed"
    view = call(
        client,
        as_user,
        "post",
        root + "/source-context",
        request_id="glossary",
        materials=[{"document_id": doc["id"], "purpose": "glossary"}],
    )
    if not already_analyzed:
        assert call(client, as_user, "post", complete)["status"] == "analyzed"
    path = root + "/source-context/" + view["draft"]["id"]
    view = client.get(path, headers=as_user("alice")).json()
    call(
        client,
        as_user,
        "post",
        root + "/sources",
        name="Sales",
        config=CONFIG,
        context_draft_id=view["draft"]["id"],
    )
    view = client.get(path, headers=as_user("alice")).json()
    assert view["accepted"] == 2
    approved = call(client, as_user, "post", path + "/confirm", version=view["draft"]["version"])
    done = call(client, as_user, "post", path + "/analyze", version=approved["draft"]["version"])
    assert done["analysis"]["status"] == "succeeded"
    snapshot = client.get(root + "/knowledge/pages", headers=as_user("alice")).json()["data"][
        "snapshot"
    ]
    from core.knowledge.model import STORED, KnowledgeSnapshot

    shot = KnowledgeSnapshot.model_validate(snapshot, context=STORED)
    tabs = {t.name: t.id for t in shot.tables}
    offered = {t["id"]: t["columns"] for t in intent.catalog(shot)["tables"]}
    for name, label, other in (
        ("sales_txn", "Paying account", "Registered account"),
        ("user_mst", "Registered account", "Paying account"),
    ):
        cols = offered[tabs[name]]
        key = next(col for col in cols if col["name"] == "guid")
        assert label in key["synonyms"] and label in key["description"]
        assert other not in key["description"]
    visible = app.state.question_runner.snapshot(
        project, "alice", DataScope(denied_columns=frozenset({tabs["sales_txn"] + ".guid"}))
    )
    assert "Paying account" not in str(intent.catalog(visible))
