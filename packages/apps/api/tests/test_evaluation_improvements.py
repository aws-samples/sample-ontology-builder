import hashlib
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from application.documents.document_store import (
    load_analysis,
    original_key,
    save_analysis,
    save_segment,
)
from application.knowledge.evaluation_improvement_models import IndependentCandidate
from application.knowledge.evaluation_models import CheckResult, EvaluationAnswer, ReferenceResult
from application.projects.source_store import WarehouseCopyConfig
from core.documents.model import DocumentStatement, Evidence, Segment, StatementShape
from core.query.execution_trace import fingerprint
from knoria_api.evaluation_improvement_sources import current_candidate
from packages.apps.api.tests.test_project_graph import seed
from packages.apps.api.tests.test_registered_evaluations import project as make_project


@pytest.fixture
def project(client, as_user, app, monkeypatch):
    return make_project.__wrapped__(client, as_user, app, monkeypatch)


@pytest.fixture
def workbench(app, client, as_user, project):
    root = f"/projects/{project}/evaluations"
    case_ids = []
    for name in ("alpha", "beta", "gamma", "delta"):
        made = client.post(
            root + "/cases",
            headers=as_user("alice"),
            json={
                "title": name,
                "question": f"What is {name} revenue?",
                "checks": [{"kind": "contains", "value": "SECRET-GOLD-CRITERION"}],
            },
        )
        assert made.status_code == 201, made.text
        case_ids.append(made.json()["id"])
    started = client.post(root + "/runs", headers=as_user("alice"), json={"case_ids": case_ids})
    assert started.status_code == 202, started.text
    run = app.state.evaluations.get_run(project, started.json()["id"])
    text = "Revenue means posted sales."
    doc = seed(app, project, text=text)
    app.state.document_files.write(original_key(doc), text.encode(), "text/plain")
    analysis = load_analysis(app.state.document_files, project, doc.id, 1)
    proof = Evidence(segment=0, start=0, end=len(text), quote=text)
    analysis = analysis.model_copy(
        update={
            "class_proposals": [],
            "statements": [
                DocumentStatement(
                    id="definition",
                    kind="definition",
                    term="Revenue",
                    text=text,
                    evidence=proof,
                    # The reading said its shape: its word is no reader's own organization.
                    shape=StatementShape(),
                )
            ],
        }
    )
    save_analysis(app.state.document_files, analysis)
    app.state.source_knowledge.reindex(doc)
    return project, root + "/improvements", run.id, doc.id


def proposal(client, as_user, bench):
    _, root, run, doc = bench
    report = client.get(root + f"/runs/{run}", headers=as_user("alice"))
    assert report.status_code == 200, report.text
    choices = client.get(
        root + "/candidates", params={"document_id": doc}, headers=as_user("alice")
    )
    assert choices.status_code == 200, choices.text
    assert choices.json()["candidates"]
    response = client.post(
        root + "/proposals",
        headers=as_user("alice"),
        json={
            "run_id": run,
            "run_revision": report.json()["run_revision"],
            "document_id": doc,
            "candidate_id": choices.json()["candidates"][0]["id"],
            "case_ids": report.json()["generation_case_ids"],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("digest_present", [True, False])
def test_reference_copy_is_not_independent_even_with_another_document_id(
    app,
    client,
    as_user,
    workbench,
    digest_present,
):
    project, root, _, id = workbench
    document = app.state.documents.get(project, id)
    analysis = load_analysis(app.state.document_files, project, id, 1)
    text = analysis.statements[0].text
    digest = hashlib.sha256(text.encode()).hexdigest() if digest_present else ""
    document = document.model_copy(update={"sha256": digest})
    app.state.documents.put(document)
    copy = document.model_copy(update={"id": "reference-copy"})
    app.state.documents.put(copy)
    app.state.document_files.write(original_key(copy), text.encode(), "text/plain")
    save_analysis(app.state.document_files, analysis.model_copy(update={"document_id": copy.id}))
    save_segment(
        app.state.document_files, project, copy.id, Segment(index=0, kind="section", text=text), 1
    )
    app.state.source_knowledge.reindex(copy)
    case = app.state.evaluations.cases(project)[0]
    app.state.evaluations.save_case(
        case.model_copy(
            update={
                "origin_document": id,
                "revision": case.revision + 1,
            }
        ),
        case.revision,
    )
    response = client.get(
        root + "/candidates", params={"document_id": copy.id}, headers=as_user("alice")
    )
    assert response.status_code == 422, response.text


def test_reference_registration_preserves_digest_before_original_replacement(
    app,
    client,
    as_user,
    workbench,
):
    project, root, _, id = workbench
    original = app.state.documents.get(project, id)
    data = app.state.document_files.read(original_key(original))
    response = client.post(
        f"/projects/{project}/evaluations/cases",
        headers=as_user("alice"),
        json={
            "title": "Reference",
            "question": "What is revenue?",
            "origin_document": id,
            "checks": [{"kind": "contains", "value": "expected"}],
        },
    )
    assert response.status_code == 201, response.text
    # The library source changes before the first improvement candidate is requested.
    app.state.document_files.write(original_key(original), b"Different source.", "text/plain")
    copy = original.model_copy(
        update={"id": "old-copy", "sha256": hashlib.sha256(data).hexdigest()}
    )
    app.state.documents.put(copy)
    response = client.get(
        root + "/candidates", params={"document_id": copy.id}, headers=as_user("alice")
    )
    assert response.status_code == 422, response.text


def test_existing_candidate_rechecks_reference_history_and_import_content(
    app,
    client,
    as_user,
    workbench,
    monkeypatch,
):
    project, root, _, id = workbench
    response = client.get(
        root + "/candidates", params={"document_id": id}, headers=as_user("alice")
    )
    candidate = IndependentCandidate.model_validate(response.json()["candidates"][0])
    request = SimpleNamespace(app=app)
    case = app.state.evaluations.cases(project)[0]
    imported = "evaluation-import:session/file"
    data = app.state.document_files.read(original_key(app.state.documents.get(project, id)))
    monkeypatch.setattr(
        app.state.evaluation_imports,
        "get",
        lambda *_: SimpleNamespace(
            files=[
                SimpleNamespace(id="file", digest=hashlib.sha256(data).hexdigest()),
            ]
        ),
    )
    app.state.evaluations.save_case(
        case.model_copy(
            update={
                "origin_document": imported,
                "revision": case.revision + 1,
            }
        ),
        case.revision,
    )
    with pytest.raises(HTTPException) as error:
        current_candidate(request, project, "alice", candidate)
    assert error.value.status_code == 422
    # Removing the current origin does not erase the earlier reference use.
    case = app.state.evaluations.case(project, case.id)
    app.state.evaluations.save_case(
        case.model_copy(
            update={
                "origin_document": "",
                "revision": case.revision + 1,
            }
        ),
        case.revision,
    )
    with pytest.raises(HTTPException) as error:
        current_candidate(request, project, "alice", candidate)
    assert error.value.status_code == 422


def test_rules_are_idempotent_drafts_private_and_read_write_permissions_separate(
    app, client, as_user, workbench
):
    project, root, run, _ = workbench
    report = client.get(root + f"/runs/{run}", headers=as_user("viewer"))
    assert report.status_code == 200
    assert "SECRET-GOLD-CRITERION" not in report.text
    assert client.get(root + f"/runs/{run}", headers=as_user("outsider")).status_code == 404
    count = len(app.state.evaluation_improvements.rows._rows)
    client.get(root + f"/runs/{run}", headers=as_user("alice")).raise_for_status()
    assert len(app.state.evaluation_improvements.rows._rows) == count
    created = proposal(client, as_user, workbench)
    assert created["state"] == "draft"
    assert app.state.knowledge_changes.pending(project) == []
    assert client.post(
        root + f"/proposals/{created['id']}/decision",
        headers=as_user("viewer"),
        json={"revision": 1, "action": "reject", "reason": "no"},
    ).status_code in {403, 422}
    assert (
        client.post(
            root + f"/proposals/{created['id']}/apply",
            headers=as_user("alice"),
            json={"revision": 1, "evaluation_id": run, "evaluation_revision": 1},
        ).status_code
        == 409
    )
    rejected = client.post(
        root + f"/proposals/{created['id']}/decision",
        headers=as_user("alice"),
        json={"revision": 1, "action": "reject", "reason": "Not our business definition"},
    )
    assert rejected.status_code == 200
    assert proposal(client, as_user, workbench)["state"] == "rejected"


def test_model_diagnosis_has_no_gold_or_holdout_and_reserves_before_model(
    app, client, as_user, workbench
):
    _, root, run, _ = workbench
    report = client.get(root + f"/runs/{run}", headers=as_user("alice")).json()
    calls = []

    class Model:
        def converse(self, **body):
            calls.append(body)
            assert "SECRET-GOLD" not in json.dumps(body)
            return {
                "output": {"message": {"content": [{"toolUse": {"input": {"diagnoses": []}}}]}},
                "usage": {"inputTokens": 10, "outputTokens": 5},
                "stopReason": "tool_use",
            }

    app.state.improvement_model_client = Model()
    body = {
        "run_revision": report["run_revision"],
        "case_ids": report["generation_case_ids"][:1],
        "max_usd": 1,
    }
    for _ in range(2):
        answer = client.post(
            root + f"/runs/{run}/model-diagnosis", headers=as_user("alice"), json=body
        )
        assert answer.status_code == 200, answer.text
    assert len(calls) == 1
    heldout = next(
        d["case_id"]
        for d in report["diagnoses"]
        if d["case_id"] not in body["case_ids"]
        and d["case_id"] not in report["generation_case_ids"]
    )
    denied = client.post(
        root + f"/runs/{run}/model-diagnosis",
        headers=as_user("alice"),
        json=body | {"case_ids": [heldout]},
    )
    assert denied.status_code == 422 and len(calls) == 1


def test_live_data_and_mutated_quote_cannot_start_validation(app, client, as_user, workbench):
    _, root, _, _ = workbench
    created = proposal(client, as_user, workbench)
    quote = client.get(root + f"/proposals/{created['id']}/quote", headers=as_user("alice")).json()
    assert "data_snapshot_unfixed" in quote["blockers"]
    response = client.post(
        root + f"/proposals/{created['id']}/verify",
        headers=as_user("alice"),
        json={
            "revision": created["revision"],
            "quote_digest": "0" * 64,
            "max_scan_bytes": quote["max_scan_bytes"],
            "max_model_usd": quote["max_model_usd"],
        },
    )
    assert response.status_code == 409
    launches = []
    app.state.evaluation_start = lambda p, id: launches.append(id)
    approved = client.post(
        root + f"/proposals/{created['id']}/verify",
        headers=as_user("alice"),
        json={
            "revision": created["revision"],
            "quote_digest": quote["digest"],
            "max_scan_bytes": quote["max_scan_bytes"],
            "max_model_usd": quote["max_model_usd"],
            "acknowledge_live_comparison": True,
        },
    )
    assert approved.status_code == 200, approved.text
    run = app.state.evaluations.get_run(workbench[0], approved.json()["verification_id"])
    assert launches == [run.id] and run.runtime["improvement_data_unfixed"]
    state = client.get(root + f"/proposals/{created['id']}/verification", headers=as_user("alice"))
    assert "data_snapshot_unfixed" in state.json()["blockers"]


@pytest.mark.parametrize(
    "race",
    [
        "none",
        "agent_path",
        "case",
        "evaluation",
        "proposal",
        "source",
        "republished",
        "exposure",
        "reference",
        "runtime",
        "unsettled",
    ],
)
def test_exact_frozen_validation_applies_once_and_preserves_document_evidence(
    app, client, as_user, workbench, monkeypatch, race
):
    project, root, _, _ = workbench
    if race == "agent_path":
        app.state.agent_chat = True
        app.state.connection_settings = app.state.connection_settings.model_copy(
            update={"agent_chat": True}
        )
    for source in app.state.sources.list(project):
        source.kind = "warehouse_copy"
        source.config = WarehouseCopyConfig(import_id="frozen", glue_database="kcopy_fixture")
        app.state.sources.put(source)
    created = proposal(client, as_user, workbench)
    quotation = client.get(
        root + f"/proposals/{created['id']}/quote", headers=as_user("alice")
    ).json()
    assert quotation["blockers"] == [], quotation
    launches = []
    app.state.evaluation_start = lambda p, id: launches.append(id)
    response = client.post(
        root + f"/proposals/{created['id']}/verify",
        headers=as_user("alice"),
        json={
            "revision": created["revision"],
            "quote_digest": quotation["digest"],
            "max_scan_bytes": quotation["max_scan_bytes"],
            "max_model_usd": quotation["max_model_usd"],
        },
    )
    assert response.status_code == 200, response.text
    pending = response.json()
    assert launches == [pending["verification_id"]]
    repository = app.state.evaluations
    assert repository.claim_run(project, pending["verification_id"])
    run = repository.get_run(project, pending["verification_id"])
    for case in run.cases:
        values = []
        for _side in ("before", "after"):
            payload = {
                "project_id": project,
                "run_id": run.id,
                "case_id": case.id,
                "case_revision": case.revision,
                "pins": {"today": run.today.isoformat()},
                "data_basis": quotation["data_basis"],
            }
            ref = (
                f"projects/{project}/reference-evaluations/{run.id}/"
                f"diagnostics/{fingerprint(payload)}.json"
            )
            app.state.artifacts.put_json(ref, json.dumps(payload))
            values.append(
                EvaluationAnswer(
                    status="answered",
                    verdict="passed",
                    diagnostic_ref=ref,
                    checks=[
                        CheckResult(kind=c.kind, required=c.required, verdict="passed")
                        for c in case.checks
                    ],
                )
            )
        repository.save_result(
            run,
            ReferenceResult(
                case_id=case.id,
                revision=case.revision,
                title=case.title,
                before=values[0],
                after=values[1],
                change="unchanged",
            ),
        )
    run.status = "completed"
    repository.save_run(run)
    status = client.get(root + f"/proposals/{created['id']}/verification", headers=as_user("alice"))
    assert status.status_code == 200 and status.json()["blockers"] == [], status.text
    app.state.published = lambda *_: None
    body = {
        "revision": pending["revision"],
        "evaluation_id": run.id,
        "evaluation_revision": status.json()["evaluation_revision"],
        "confirm_project_scope": True,
    }
    active_before = app.state.knowledge.active(project).version
    original_pointer = app.state.knowledge.pointer
    if race not in {"none", "agent_path"}:
        activate = app.state.knowledge.activate

        def changed(version, replaces):
            if race == "case":
                case = repository.case(project, run.cases[0].id)
                repository.save_case(
                    case.model_copy(update={"revision": case.revision + 1}), case.revision
                )
            elif race == "evaluation":
                repository._runs[(project, run.id)].revision += 1
            elif race == "source":
                document = app.state.documents.get(project, workbench[3])
                app.state.source_knowledge.block(document, "rejected", "Rejected during apply")
            elif race == "republished":
                document = app.state.documents.get(project, workbench[3])
                app.state.documents.put(document.model_copy(update={"analysis_version": 2}))
            elif race == "exposure":
                from application.knowledge import evaluation_improvement as policy

                store = app.state.evaluation_improvements
                report = policy.report(store, repository.get_run(project, workbench[2]))
                policy.expose(store, project, report, report.split.holdout, "generation", "other")
            elif race == "reference":
                # New reference not in the verification receipt's case revision map.
                old = repository.case(project, run.cases[0].id)
                repository.save_case(
                    old.model_copy(
                        update={
                            "id": "new-reference",
                            "revision": 1,
                            "origin_document": workbench[3],
                        }
                    ),
                    0,
                )
            elif race == "unsettled":
                from application.knowledge.knowledge_store import VersionConflict

                raise VersionConflict(project)
            else:
                store = app.state.evaluation_improvements
                revision, value = store.require(project, f"PROPOSAL:{created['id']}")
                value.update(state="rejected", revision=revision + 1)
                store.put(project, f"PROPOSAL:{created['id']}", value, revision)
            activate(version, replaces)

        monkeypatch.setattr(app.state.knowledge, "activate", changed)
        if race == "runtime":
            app.state.question_runner.review = not app.state.question_runner.review
            check = client.get(
                root + f"/proposals/{created['id']}/verification", headers=as_user("alice")
            )
            assert "execution_config_changed" in check.json()["blockers"]
        if race == "unsettled":

            def unavailable(*_args):
                raise RuntimeError("Transient pointer read failure")

            monkeypatch.setattr(app.state.knowledge, "pointer", unavailable)
    applied = client.post(
        root + f"/proposals/{created['id']}/apply", headers=as_user("alice"), json=body
    )
    if race not in {"none", "agent_path"}:
        assert applied.status_code == 409, applied.text
        assert app.state.knowledge.active(project).version == active_before
        assert app.state.knowledge_changes.pending(project) == []
        if race == "unsettled":
            monkeypatch.setattr(app.state.knowledge, "pointer", original_pointer)
            monkeypatch.setattr(app.state.knowledge, "activate", activate)
            current = client.get(root + f"/proposals/{created['id']}", headers=as_user("alice"))
            assert current.json()["state"] != "applied"
            retry = client.post(
                root + f"/proposals/{created['id']}/apply",
                headers=as_user("alice"),
                json={**body, "revision": current.json()["revision"]},
            )
            assert retry.status_code == 200, retry.text
            assert app.state.knowledge.active(project).version == retry.json()["applied_version"]
            assert app.state.knowledge.active(project).version > active_before
        return
    assert applied.status_code == 200, applied.text
    assert applied.json()["state"] == "applied"
    version = app.state.knowledge.active(project).version
    repeated = client.post(
        root + f"/proposals/{created['id']}/apply", headers=as_user("alice"), json=body
    )
    assert repeated.status_code == 200
    assert app.state.knowledge.active(project).version == version
    stored = app.state.knowledge_changes.get(project, applied.json()["changeset_id"])
    assert stored.status == "applied" and stored.origin.startswith("document:")
    assert stored.evidence and not app.state.knowledge_changes.pending(project)
