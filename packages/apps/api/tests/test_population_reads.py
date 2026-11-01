from datetime import UTC, datetime

import pytest

from application.projects.access import Role
from application.questions.question_store import AnsweredScope, Conversation, Question
from core.query.answer import Answer
from core.query.firewall import EVERYTHING, DataScope, visible
from core.query.read import answer_read
from core.tests.test_read_population import CHILD, CHILD_SQL, known
from knoria_api import questions as question_routes


@pytest.fixture
def population_page(app, client, as_user, monkeypatch):
    project = client.post(
        "/projects", headers=as_user("alice"), json={"name": "Population"}
    ).json()["id"]
    app.state.projects.add_member(project, "viewer", Role.VIEWER)
    now = datetime.now(UTC)
    app.state.conversations.put(
        Conversation(
            id="population",
            project_id=project,
            title="Population",
            created_by="viewer",
            created_at=now,
            updated_at=now,
        )
    )
    for index in range(4):
        snapshot = known()
        read = answer_read(snapshot, CHILD_SQL, []).model_copy(update={"population": None})
        app.state.questions.put(
            Question(
                id=f"population-{index}",
                project_id=project,
                conversation_id="population",
                question="List device records",
                asked_by="viewer",
                asked_at=now,
                status="answered",
                answered_within=AnsweredScope.of(EVERYTHING),
                answer=Answer(
                    question="List device records",
                    status="answered",
                    knowledge_version=1,
                    sql=CHILD_SQL,
                    read=read,
                    rows=[["d1", "APPROVED"]],
                ),
            )
        )
    loads = []

    def snapshot(_knowledge, _artifacts, project_id, version, scope):
        loads.append((version, "viewer", scope))
        return visible(known(version).model_copy(update={"project_id": project_id}), scope)

    monkeypatch.setattr(question_routes, "population_snapshot", snapshot)
    monkeypatch.setattr(
        app.state.question_runner, "at", lambda *_: pytest.fail("No calculation runner")
    )
    monkeypatch.setattr(
        app.state.question_runner, "snapshot", lambda *_: pytest.fail("No current snapshot")
    )
    monkeypatch.setattr(
        app.state.question_runner.changes, "pending_by", lambda *_: pytest.fail("No pending terms")
    )
    monkeypatch.setattr(
        app.state.question_runner, "_definitions", lambda *_: pytest.fail("No document definitions")
    )
    monkeypatch.setattr(
        app.state.question_runner, "relations", lambda _project: lambda table: table
    )
    return project, loads


def test_conversation_groups_population_metadata_load_and_never_updates_stored_answers(
    app, client, as_user, population_page
):
    project, loads = population_page
    response = client.get(
        f"/projects/{project}/conversations/population/questions", headers=as_user("viewer")
    )
    assert response.status_code == 200, response.text
    rows = response.json()["questions"]
    assert len(rows) == 4 and all(
        q["answer"]["read"]["population"]["kind"] == "related_records_only" for q in rows
    )
    assert len(loads) == 1 and loads[0][:2] == (1, "viewer")
    assert all(
        app.state.questions.get(project, q["id"]).answer.read.population is None for q in rows
    )
    single = client.get(f"/projects/{project}/questions/population-0", headers=as_user("viewer"))
    assert single.status_code == 200 and single.json()["answer"]["read"]["population"]
    assert len(loads) == 2


def test_current_permission_projection_precedes_population_lookup(
    app, client, as_user, population_page
):
    project, loads = population_page
    app.state.projects.set_scope(project, "viewer", DataScope(tables=frozenset({CHILD})))
    response = client.get(f"/projects/{project}/questions/population-0", headers=as_user("viewer"))
    assert response.status_code == 200 and response.json()["withheld"]
    assert response.json()["answer"] is None and loads == []


def test_unavailable_historical_metadata_does_not_fail_question_reads(
    app, client, as_user, population_page, monkeypatch
):
    project, _loads = population_page

    def fail(*_args):
        raise RuntimeError("historical metadata unavailable")

    monkeypatch.setattr(question_routes, "population_snapshot", fail)
    response = client.get(f"/projects/{project}/questions/population-0", headers=as_user("viewer"))
    assert response.status_code == 200 and response.json()["status"] == "answered"
    assert response.json()["answer"]["rows"] == [["d1", "APPROVED"]]


@pytest.mark.parametrize("page", [False, True])
def test_permissions_are_rechecked_after_legacy_metadata_load(
    app, client, as_user, population_page, monkeypatch, page
):
    project, loads = population_page
    old_snapshot = question_routes.population_snapshot

    def snapshot(knowledge, artifacts, project_id, version, scope):
        result = old_snapshot(knowledge, artifacts, project_id, version, scope)
        app.state.projects.set_scope(project_id, "viewer", DataScope(tables=frozenset({CHILD})))
        return result

    monkeypatch.setattr(question_routes, "population_snapshot", snapshot)
    tail = "conversations/population/questions" if page else "questions/population-0"
    response = client.get(f"/projects/{project}/{tail}", headers=as_user("viewer"))
    assert response.status_code == 200
    rows = response.json()["questions"] if page else [response.json()]
    assert rows and all(q["withheld"] and q["answer"] is None for q in rows)
    assert len(loads) == 1


def test_conversation_reuses_relation_names_and_revalidates_scope_at_the_end(
    app, client, as_user, population_page, monkeypatch
):
    project, _loads = population_page
    names_calls = []
    scope_calls = []
    original_scope = app.state.projects.scope_of

    def names(project_id):
        names_calls.append(project_id)
        return lambda table: table

    def scope(project_id, user):
        scope_calls.append((project_id, user))
        return original_scope(project_id, user)

    monkeypatch.setattr(app.state.question_runner, "relations", names)
    monkeypatch.setattr(app.state.projects, "scope_of", scope)
    response = client.get(
        f"/projects/{project}/conversations/population/questions", headers=as_user("viewer")
    )
    assert response.status_code == 200
    assert len(response.json()["questions"]) == 4
    assert names_calls == [project]
    assert 2 <= scope_calls.count((project, "viewer")) <= 3


def test_scope_narrowing_during_a_page_read_applies_to_all_rows(
    app, client, as_user, population_page, monkeypatch
):
    project, _loads = population_page
    calls = []
    narrowed = DataScope(tables=frozenset({CHILD}))

    def scope(_project, _user):
        calls.append(True)
        return EVERYTHING if len(calls) == 1 else narrowed

    monkeypatch.setattr(app.state.projects, "scope_of", scope)
    response = client.get(
        f"/projects/{project}/conversations/population/questions", headers=as_user("viewer")
    )
    assert response.status_code == 200
    assert all(q["withheld"] and q["answer"] is None for q in response.json()["questions"])


def test_membership_revocation_during_a_page_read_denies_the_response(
    app, client, as_user, population_page, monkeypatch
):
    project, _loads = population_page
    original = app.state.question_runner.relations
    original_role = app.state.projects.role_of
    revoked = False

    def role(project_id, user):
        return None if revoked and user == "viewer" else original_role(project_id, user)

    def revoke(project_id):
        nonlocal revoked
        revoked = True
        return original(project_id)

    monkeypatch.setattr(app.state.projects, "role_of", role)
    monkeypatch.setattr(app.state.question_runner, "relations", revoke)
    response = client.get(
        f"/projects/{project}/conversations/population/questions", headers=as_user("viewer")
    )
    assert response.status_code == 404


def test_single_read_rechecks_membership_after_historical_metadata(
    app, client, as_user, population_page, monkeypatch
):
    project, _loads = population_page
    original = question_routes.population_snapshot
    original_role = app.state.projects.role_of
    revoked = False

    def role(project_id, user):
        return None if revoked and user == "viewer" else original_role(project_id, user)

    def snapshot(*args):
        nonlocal revoked
        result = original(*args)
        revoked = True
        return result

    monkeypatch.setattr(app.state.projects, "role_of", role)
    monkeypatch.setattr(question_routes, "population_snapshot", snapshot)
    response = client.get(f"/projects/{project}/questions/population-0", headers=as_user("viewer"))
    assert response.status_code == 404


@pytest.mark.parametrize("page", [False, True])
@pytest.mark.parametrize("unavailable", [False, True])
def test_narrowed_scope_is_rechecked_when_legacy_metadata_adds_no_fact(
    app, client, as_user, population_page, monkeypatch, page, unavailable
):
    project, loads = population_page
    old_snapshot = question_routes.population_snapshot
    old_names = app.state.question_runner.relations
    names_calls = []

    def names(project_id):
        names_calls.append(project_id)
        return old_names(project_id)

    def snapshot(knowledge, artifacts, project_id, version, scope):
        result = old_snapshot(knowledge, artifacts, project_id, version, scope)
        app.state.projects.set_scope(project_id, "viewer", DataScope(tables=frozenset({CHILD})))
        if unavailable:
            raise RuntimeError("historical metadata temporarily unavailable")
        # Available history without declared array lineage adds no population fact.
        result._source_context = None
        return result

    monkeypatch.setattr(app.state.question_runner, "relations", names)
    monkeypatch.setattr(question_routes, "population_snapshot", snapshot)
    tail = "conversations/population/questions" if page else "questions/population-0"
    response = client.get(f"/projects/{project}/{tail}", headers=as_user("viewer"))
    assert response.status_code == 200
    rows = response.json()["questions"] if page else [response.json()]
    assert rows and all(q["withheld"] and q["answer"] is None for q in rows)
    assert len(loads) == 1
    assert names_calls == [project]


def document_presentation(app, allowed, calls):
    """Use the actual source projection with a mutable synthetic document grant."""
    from types import SimpleNamespace

    from application.questions.answer_grounding import presented_source_question

    turns = SimpleNamespace(
        get=lambda *_: SimpleNamespace(
            user="viewer", source_scope=AnsweredScope.of(EVERYTHING), source_revisions={"doc": "v1"}
        )
    )
    documents = SimpleNamespace(get_many=lambda *_: [SimpleNamespace(id="doc")])
    access = SimpleNamespace(policy=lambda *_: SimpleNamespace(allows=lambda _document: allowed[0]))

    def present(question, user):
        calls.append((question.id, question.source_access_guard))
        return presented_source_question(question, user, turns, documents, access)

    app.dependency_overrides[question_routes.source_presentation] = lambda: present


@pytest.mark.parametrize("page", [False, True])
@pytest.mark.parametrize("unavailable", [False, True])
def test_source_grants_are_rechecked_after_metadata_even_without_a_data_scope_change(
    app, client, as_user, population_page, monkeypatch, page, unavailable
):
    project, _loads = population_page
    original = app.state.questions.get(project, "population-0")
    guarded = original.model_copy(update={"source_access_guard": True})
    # A normal mixed history: document prose has no SQL, but another answer loads metadata.
    if page:
        guarded = guarded.model_copy(
            update={
                "id": "document-answer",
                "answer": Answer(
                    question="Document answer",
                    status="chat",
                    message="PRIVATE DOCUMENT PROSE",
                    knowledge_version=1,
                ),
            }
        )
    app.state.questions.put(guarded)
    allowed, calls = [True], []
    document_presentation(app, allowed, calls)
    original_snapshot = question_routes.population_snapshot

    def snapshot(*args):
        found = original_snapshot(*args)
        allowed[0] = False
        if unavailable:
            raise RuntimeError("metadata failed after grant changed")
        return found

    monkeypatch.setattr(question_routes, "population_snapshot", snapshot)
    tail = "conversations/population/questions" if page else "questions/population-0"
    response = client.get(f"/projects/{project}/{tail}", headers=as_user("viewer"))
    assert response.status_code == 200
    rows = response.json()["questions"] if page else [response.json()]
    served = next(row for row in rows if row["id"] == guarded.id)
    assert served["withheld"] == "source.access" and served["answer"] is None
    assert calls.count((guarded.id, True)) == 2
    assert app.state.questions.get(project, guarded.id).answer == guarded.answer


def test_source_recheck_keeps_population_annotation_on_an_allowed_served_copy(
    app, client, as_user, population_page
):
    project, _loads = population_page
    original = app.state.questions.get(project, "population-0")
    guarded = original.model_copy(update={"source_access_guard": True})
    app.state.questions.put(guarded)
    calls = []
    document_presentation(app, [True], calls)
    response = client.get(f"/projects/{project}/questions/{guarded.id}", headers=as_user("viewer"))
    assert response.status_code == 200
    assert response.json()["answer"]["read"]["population"]["kind"] == "related_records_only"
    assert calls == [(guarded.id, True), (guarded.id, True)]
    assert app.state.questions.get(project, guarded.id).answer.read.population is None


def test_source_restoration_does_not_widen_an_already_redacted_copy_mid_response(
    app, client, as_user, population_page, monkeypatch
):
    project, _loads = population_page
    original = app.state.questions.get(project, "population-0")
    guarded = original.model_copy(
        update={
            "id": "document-answer",
            "source_access_guard": True,
            "answer": Answer(
                question="Document answer",
                status="chat",
                message="PRIVATE PROSE",
                knowledge_version=1,
            ),
        }
    )
    app.state.questions.put(guarded)
    allowed, calls = [False], []
    document_presentation(app, allowed, calls)
    original_snapshot = question_routes.population_snapshot

    def snapshot(*args):
        found = original_snapshot(*args)
        allowed[0] = True
        return found

    monkeypatch.setattr(question_routes, "population_snapshot", snapshot)
    url = f"/projects/{project}/conversations/population/questions"
    response = client.get(url, headers=as_user("viewer"))
    served = next(row for row in response.json()["questions"] if row["id"] == guarded.id)
    assert served["answer"] is None and served["withheld"] == "source.access"
    fresh = client.get(url, headers=as_user("viewer"))
    restored = next(row for row in fresh.json()["questions"] if row["id"] == guarded.id)
    assert restored["answer"]["message"] == "PRIVATE PROSE" and not restored["withheld"]


def test_ordinary_sql_rows_do_not_add_a_second_source_presentation_pass(
    app, client, as_user, population_page
):
    project, loads = population_page
    original = app.state.questions.get(project, "population-0")
    for index in range(4, 24):
        app.state.questions.put(original.model_copy(update={"id": f"population-{index}"}))
    calls = []
    document_presentation(app, [True], calls)
    response = client.get(
        f"/projects/{project}/conversations/population/questions", headers=as_user("viewer")
    )
    assert response.status_code == 200
    assert len(response.json()["questions"]) == 24
    assert len(calls) == 24 and all(not guarded for _, guarded in calls)
    assert len(loads) == 1
