import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_knowledge_changes import Named

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS_METRIC = "game_dw.sales_txn.sales_txn_rows"
TERM = {
    "kind": "term.add",
    "term": {
        "term": "결제 건",
        "meaning": "매출 거래 한 건",
        "refers": [{"table": "game_dw.sales_txn"}],
        "source": "chat:c1",
        "added_by": "alice",
        "added_at": "2026-09-25T10:00:00+00:00",
    },
}


def rewrite_active(app, project, edit):
    version = app.state.knowledge.active(project)
    snapshot = json.loads(app.state.artifacts.get_json(version.snapshot_key))
    edit(snapshot)
    app.state.artifacts.put_json(version.snapshot_key, json.dumps(snapshot))
    return version


@pytest.mark.parametrize("kind", ["denominator", "rdf"])
def test_new_integrity_errors_are_structured_422_in_impact_propose_and_legacy_apply(
    app, client, project_id, as_user, kind
):
    from pydantic import TypeAdapter

    from application.knowledge.change_store import new_change_set
    from application.knowledge.impact_reading import impact_token
    from core.knowledge.edit import Change

    if kind == "denominator":

        def edit(snapshot):
            denominator = {**snapshot["metrics"][0], "id": "payers"}
            snapshot["metrics"][0]["divide_by"] = denominator["id"]
            snapshot["metrics"].append(denominator)

        before = rewrite_active(app, project_id, edit)
        raw = {"kind": "metric.remove", "metric": "payers"}
        code = "knowledge.missing_denominator"
    else:

        def edit(snapshot):
            # The collision is of the legacy encoding (rdf.validate_iri_names); scoped
            # identifiers encode each name losslessly, so the knowledge is made legacy.
            snapshot.pop("identifier_format")
            snapshot.pop("identifier_manifest")
            snapshot["terms"].append({**TERM["term"], "term": "a.b"})

        before = rewrite_active(app, project_id, edit)
        raw = {**TERM, "term": {**TERM["term"], "term": "a__b"}}
        code = "knowledge.rdf_identifier_collision"
    paths = f"/projects/{project_id}/knowledge"
    responses = [
        client.post(paths + "/impact", json={"changes": [raw]}, headers=as_user("alice")),
        client.post(paths + "/changes", json={"changes": [raw]}, headers=as_user("alice")),
    ]
    # A pending set created before the new guard still reaches the final apply boundary.
    changes = TypeAdapter(list[Change]).validate_python([raw])
    pending = new_change_set(
        project_id,
        changes,
        title="Previously proposed",
        author="alice",
        base_version=before.version,
    )
    app.state.knowledge_changes.put(pending)
    responses.append(
        client.post(
            paths + f"/changes/{pending.id}/apply",
            json={
                "base_version": before.version,
                "impact_token": impact_token(
                    project_id,
                    before.version,
                    changes,
                    [pending.id],
                    source_revision=app.state.knowledge.source_revision(project_id),
                ),
            },
            headers=as_user("alice"),
        )
    )
    for response in responses:
        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        assert detail["code"] == code
        assert detail["target"] and detail["related"] and detail["message"]
    assert app.state.knowledge.active(project_id).version == before.version
    assert app.state.knowledge_changes.get(project_id, pending.id).status == "pending"


def test_legacy_missing_denominator_is_readable_but_blocks_republication_until_repaired(
    app, client, project_id, as_user, scoped
):
    from application.knowledge.impact_reading import impact_token
    from core.knowledge.edit import MetricUpdate

    rows = scoped(project_id, ROWS_METRIC)

    before = rewrite_active(app, project_id, lambda s: s["metrics"][0].update(divide_by="missing"))
    change = MetricUpdate(metric=rows, label="Readable label")
    paths = f"/projects/{project_id}/knowledge"
    page = client.get(paths + "/pages", headers=as_user("alice")).json()["data"]["snapshot"]
    existing = next(m for m in page["metrics"] if m["id"] == rows)
    assert any("knowledge.missing_denominator" in p for p in existing["problems"])
    impact = client.post(
        paths + "/impact", json={"changes": [change.model_dump()]}, headers=as_user("alice")
    )
    assert impact.status_code == 422, impact.text
    assert impact.json()["detail"]["code"] == "knowledge.missing_denominator"
    result = client.post(
        paths + "/changes",
        json={
            "changes": [change.model_dump()],
            "apply": True,
            "base_version": before.version,
            "impact_token": impact_token(
                project_id,
                before.version,
                [change],
                source_revision=app.state.knowledge.source_revision(project_id),
            ),
        },
        headers=as_user("alice"),
    )
    assert result.status_code == 422, result.text
    assert result.json()["detail"]["code"] == "knowledge.missing_denominator"
    from application.knowledge.knowledge_store import load_snapshot

    now = load_snapshot(app.state.artifacts, app.state.knowledge.active(project_id))
    metric = next(m for m in now.metrics if m.id == rows)
    assert app.state.knowledge.active(project_id).version == before.version
    assert metric.label != "Readable label" and metric.divide_by == "missing"
    assert any("knowledge.missing_denominator" in p for p in metric.problems)


def test_restore_creates_clean_reference_version_without_rewriting_history(
    app, client, project_id, as_user
):
    from datetime import UTC, datetime

    from application.knowledge.knowledge_store import load_snapshot, publish_version

    def old_references(snapshot):
        metric = snapshot["metrics"][0]["id"]
        snapshot["definition_pairs"] = [{"metrics": [metric, "retired-metric"]}]
        snapshot["name_collisions"] = [{"word": "old name", "metrics": [metric, "retired-metric"]}]

    old = rewrite_active(app, project_id, old_references)
    original = app.state.artifacts.get_json(old.snapshot_key)
    newer = load_snapshot(app.state.artifacts, old).model_copy(
        update={"version": old.version + 1, "created_at": datetime.now(UTC)}, deep=True
    )
    newer.tables[0].label = "Current table label"
    current = publish_version(
        app.state.artifacts,
        app.state.knowledge,
        newer,
        origin="change:new-label",
        applied="approved",
        replaces=old.version,
    )
    response = client.post(
        f"/projects/{project_id}/knowledge/versions/{old.version}/restore",
        headers=as_user("alice"),
    )
    assert response.status_code == 200, response.text
    restored = app.state.knowledge.active(project_id)
    assert restored.version > current.version
    normalized = load_snapshot(app.state.artifacts, restored)
    assert normalized.definition_pairs == []
    assert all("retired-metric" not in group.metrics for group in normalized.name_collisions)
    assert app.state.artifacts.get_json(old.snapshot_key) == original
    assert restored.reference_normalization_key


def test_final_publication_integrity_error_is_also_structured_422(
    app, client, project_id, as_user, monkeypatch, scoped
):
    from core.knowledge.edit import TermAdd
    from core.knowledge.model import TermKnowledge
    from knoria_api import knowledge_changes

    change = TermAdd(term=TermKnowledge.model_validate(scoped(project_id, TERM["term"])))
    before = app.state.knowledge.active(project_id)

    def bad_verification(_before, after):
        return after.model_copy(
            update={
                "metrics": [
                    after.metrics[0].model_copy(update={"divide_by": "missing"}),
                    *after.metrics[1:],
                ]
            }
        )

    monkeypatch.setattr(knowledge_changes, "_verify", lambda *_: bad_verification)
    response = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={
            "changes": [TERM],
            "apply": True,
            "base_version": before.version,
            "impact_token": knowledge_changes.impact_token(
                project_id,
                before.version,
                [change],
                source_revision=app.state.knowledge.source_revision(project_id),
            ),
        },
        headers=as_user("alice"),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "knowledge.missing_denominator"
    assert app.state.knowledge.active(project_id).version == before.version


@pytest.fixture
def project_id(client, as_user, model, scoped):
    headers = as_user("alice")
    project = client.post("/projects", json={"name": "p"}, headers=headers).json()["id"]
    client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=headers
    )
    model.spec = scoped(
        project, {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    )
    asked = client.post(
        f"/projects/{project}/questions", json={"question": "결제 건수"}, headers=headers
    ).json()
    # Its person confirmed this answer: the knowledge must keep giving it.
    repo = client.app.state.questions
    repo.put(repo.get(project, asked["id"]).model_copy(update={"verified_id": "verified-1"}))
    return project


def impact_of(client, project_id, as_user, **body):
    return client.post(
        f"/projects/{project_id}/knowledge/impact", json=body, headers=as_user("alice")
    )


def test_removing_a_metric_breaks_the_confirmed_question_that_counts_with_it(
    client, project_id, as_user, scoped
):
    found = impact_of(
        client, project_id, as_user, changes=[{"kind": "metric.remove", "metric": ROWS_METRIC}]
    ).json()
    assert found["questions_read"] == 1 and found["counts"]["breaks"] == 1
    [broken] = found["differing"]
    assert (broken["question"], broken["how"], broken["confirmed"]) == ("결제 건수", "breaks", True)
    assert found["safe"] is False
    rows = scoped(project_id, ROWS_METRIC)
    assert {"kind": "metric", "id": rows, "how": "removed"}.items() <= found["reached"][0].items()
    # A removed metric breaks answers: counted apart from those that may change or only
    # change words.
    assert found["reached"][0]["effect"] == "breaks"
    assert found["effects"]["breaks"] >= 1
    assert sum(found["effects"].values()) == found["reached_total"]


def test_a_new_word_reaches_the_term_and_changes_no_answer(client, project_id, as_user):
    found = impact_of(client, project_id, as_user, changes=[TERM]).json()
    assert found["counts"] == {"same": 1, "changes": 0, "breaks": 0, "mends": 0}
    assert found["safe"] is True
    assert [(r["kind"], r["how"]) for r in found["reached"]] == [("term", "added")]


def test_remembering_an_assumption_is_not_confirmation_of_the_answer(
    client, project_id, as_user, app
):
    [question] = app.state.questions.list(project_id, 10)
    app.state.questions.put(question.model_copy(update={"verified_id": "", "remembered": [0]}))
    found = impact_of(client, project_id, as_user, changes=[TERM]).json()
    assert found["questions_read"] == 1
    assert found["confirmed_read"] == 0
    assert found["safe"] is False


def test_waiting_changes_are_read_with_the_proposal_and_a_bad_one_is_refused(
    client, project_id, as_user
):
    waiting = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"title": "문서에서", "changes": [TERM]},
        headers=as_user("alice"),
    ).json()
    found = impact_of(client, project_id, as_user, applies=[waiting["id"]]).json()
    assert [r["id"] for r in found["reached"]] == ["결제 건"]
    refused = impact_of(
        client, project_id, as_user, changes=[{"kind": "metric.remove", "metric": "nope"}]
    )
    assert refused.status_code == 422


def test_a_rule_that_leaves_rows_out_changes_the_sql_and_both_are_run_and_compared(
    client, project_id, as_user, source_queries
):
    ran = len(source_queries.sql)
    rule = {"kind": "exclusion.set", "table": "game_dw.sales_txn", "column": "guid", "value": "x"}
    found = impact_of(client, project_id, as_user, changes=[rule]).json()
    [changed] = found["differing"]
    assert changed["how"] == "changes" and "guid" in changed["after_sql"]
    # Both readings ran where the data is; with the same (empty) rows they agree.
    assert len(source_queries.sql) == ran + 2
    assert changed["compared"]["same"] is True
    assert found["safe"] is True
    # Asked not to run, only the SQL is compared.
    quiet = impact_of(client, project_id, as_user, changes=[rule], run=False).json()
    assert quiet["differing"][0]["compared"] is None and len(source_queries.sql) == ran + 2


def test_a_version_says_what_it_changed_and_where_it_came_from_and_can_be_gone_back_from(
    client, project_id, as_user
):
    headers = as_user("alice")
    first = client.get(f"/projects/{project_id}/knowledge/pages", headers=headers).json()["data"][
        "version"
    ]
    applied = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"title": "결제 건 정의", "changes": [TERM], "apply": True},
        headers=headers,
    ).json()
    version = applied["applied_version"]
    told = client.get(
        f"/projects/{project_id}/knowledge/versions/{version}/changes", headers=headers
    ).json()
    assert told["previous"] == first["version"]
    assert [s["title"] for s in told["sources"]] == ["결제 건 정의"]
    assert [(r["kind"], r["id"], r["how"]) for r in told["reached"]] == [
        ("term", "결제 건", "added")
    ]
    # New lately, for the graph to light.
    recent = client.get(f"/projects/{project_id}/knowledge/recent", headers=headers).json()
    assert [r["id"] for r in recent["reached"]] == ["결제 건"]

    back = client.post(
        f"/projects/{project_id}/knowledge/versions/{first['version']}/restore", headers=headers
    ).json()
    assert back["version"] == version + 1 and back["origin"] == f"restore:{first['version']}"
    now = client.get(f"/projects/{project_id}/knowledge/pages", headers=headers).json()["data"]
    assert now["snapshot"]["terms"] == []
    # Going back is a version too: what it undid is told like any other.
    undone = client.get(
        f"/projects/{project_id}/knowledge/versions/{back['version']}/changes", headers=headers
    ).json()
    assert [(r["id"], r["how"]) for r in undone["reached"]] == [("결제 건", "removed")]


@pytest.fixture
def client(reviewed_client, scoped):
    return Named(reviewed_client, scoped)


def test_the_results_compared_are_confirmed_questions_first_then_referenced_then_newest():
    from application.knowledge.impact_reading import RereadResult, to_compare

    def read(i, confirmed=False, referenced=False, how="changes"):
        return RereadResult(
            question_id=f"q{i}", question=f"q{i}", confirmed=confirmed, referenced=referenced,
            how=how,
        )  # fmt: skip

    # Newest first as read: three plain questions, a referenced one, then seven confirmed.
    differing = [
        read(0), read(1), read(2), read(3, referenced=True),
        *(read(10 + i, confirmed=True) for i in range(7)), read(20, how="breaks"),
    ]  # fmt: skip
    chosen = to_compare(differing)
    assert len(chosen) == 6 and all(r.confirmed for r in chosen)
    # Fewer confirmed than places: the referenced ones next, then the newest.
    few = [read(0), read(1), read(2), read(3, referenced=True), read(10, confirmed=True)]
    assert [r.question_id for r in to_compare(few)] == ["q10", "q3", "q0", "q1", "q2"]


def test_results_are_grouped_and_the_uncounted_are_kept_apart():
    from application.knowledge.impact_reading import Compared, RereadResult, result_groups

    def read(i, how, same):
        compared = None if same == "none" else Compared(same=same)
        return RereadResult(
            question_id=f"q{i}", question="q", confirmed=False, how=how, compared=compared
        )

    groups = result_groups(
        [read(0, "changes", True), read(1, "changes", False), read(2, "changes", None),
         read(3, "changes", "none"), read(4, "breaks", "none"), read(5, "mends", "none")]
    )  # fmt: skip
    assert groups == {"same": 1, "differs": 1, "unchecked": 2, "breaks": 1}


def test_a_question_a_reference_case_was_saved_from_is_read_as_referenced(
    app, client, project_id, as_user
):
    from datetime import UTC, datetime

    from application.knowledge.evaluation_models import EvaluationCheck, ReferenceCase

    [asked] = app.state.questions.list(project_id, 10)
    app.state.evaluations.save_case(
        ReferenceCase(
            id="case-1", project_id=project_id, title="결제 건수", question="결제 건수",
            checks=[EvaluationCheck(kind="status", value="answered")],
            origin_question=asked.id, reference_source="existing_answer",
            created_by="alice", updated_at=datetime.now(UTC),
        ),
        0,
    )  # fmt: skip
    found = impact_of(
        client, project_id, as_user, changes=[{"kind": "metric.remove", "metric": ROWS_METRIC}]
    ).json()
    [broken] = found["differing"]
    assert broken["referenced"] is True and broken["confirmed"] is True
    assert found["results"]["breaks"] == 1


def test_a_question_a_reference_case_keeps_is_held_as_a_confirmed_one(
    app, client, project_id, as_user
):
    from datetime import UTC, datetime

    from application.knowledge.evaluation_models import EvaluationCheck, ReferenceCase

    [asked] = app.state.questions.list(project_id, 10)
    app.state.questions.put(asked.model_copy(update={"verified_id": ""}))
    removed = [{"kind": "metric.remove", "metric": ROWS_METRIC}]
    unheld = impact_of(client, project_id, as_user, changes=removed).json()
    assert (unheld["confirmed_read"], unheld["safe"]) == (0, False)

    def keep(archived: bool) -> None:
        app.state.evaluations.save_case(
            ReferenceCase(
                id="case-1", project_id=project_id, title="결제 건수", question="결제 건수",
                checks=[EvaluationCheck(kind="number", minimum=3, maximum=3)],
                origin_question=asked.id, reference_source="existing_answer",
                observed_outcome="correct", archived=archived, revision=1 + archived,
                created_by="alice", updated_at=datetime.now(UTC),
            ),
            int(archived),
        )  # fmt: skip

    keep(archived=False)
    held = impact_of(client, project_id, as_user, changes=removed).json()
    [broken] = held["differing"]
    assert (broken["confirmed"], broken["referenced"]) == (False, True)
    assert (held["confirmed_read"], held["safe"]) == (1, False)
    # An archived case keeps nothing.
    keep(archived=True)
    assert impact_of(client, project_id, as_user, changes=removed).json()["confirmed_read"] == 0


def test_a_fix_is_filled_from_the_answer_and_its_question_is_read_first(
    app, client, project_id, as_user, model
):
    [asked] = app.state.questions.list(project_id, 10)
    # Filled as the knowledge cannot take it (a count of distinct values of no column):
    # nothing kept, the person told why.
    model.spec = {"metric": "m1", "aggregation": "count_distinct", "said": "고유 건수로 셉니다"}
    root = f"/projects/{project_id}"
    refused = client.post(
        f"{root}/questions/{asked.id}/fix",
        json={"kind": "metric", "returns_read": True},
        headers=as_user("alice"),
    ).json()
    assert refused["changes"] == [] and "count" in refused["refused"]
    model.spec = {"target": "m1", "words": ["결제 횟수"], "said": "결제 횟수도 같은 뜻입니다"}
    root = f"/projects/{project_id}"
    drafted = client.post(
        f"{root}/questions/{asked.id}/fix",
        json={"kind": "synonym", "returns_read": True},
        headers=as_user("alice"),
    )
    assert drafted.status_code == 200, drafted.text
    body = drafted.json()
    assert body["changes"], body
    [change] = body["changes"]
    assert (change["kind"], change["synonyms"][-1], body["said"]) == (
        "metric.update",
        "결제 횟수",
        "결제 횟수도 같은 뜻입니다",
    )
    # The impact of the fix, its question read again first and returned apart.
    read = impact_of(
        client, project_id, as_user, changes=body["changes"], focus=asked.id, run=False
    ).json()
    assert read.get("focus"), read
    assert read["focus"]["question_id"] == asked.id
    assert read["focus"]["how"] in {"changes", "same"}
    # A fix asks an editor who reads all the data.
    from application.projects.access import Role

    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    refused = client.post(
        f"{root}/questions/{asked.id}/fix", json={"kind": "metric"}, headers=as_user("vera")
    )
    assert refused.status_code == 403


def test_what_preparing_derives_anew_is_not_a_change_s_reach(
    app, client, project_id, as_user, monkeypatch
):
    """Preparing a snapshot fills what a release derives (as a newer release fills forms
    the stored version lacks): the reach is the changes', not the preparation's."""
    from knoria_api import knowledge_impact

    real = knowledge_impact.prepare_snapshot

    def drifting(snapshot, base):
        prepared = real(snapshot, base)
        derived = [t.model_copy(update={"description": "derived"}) for t in prepared.tables]
        return prepared.model_copy(update={"tables": derived})

    monkeypatch.setattr(knowledge_impact, "prepare_snapshot", drifting)
    relabel = {"kind": "metric.update", "metric": ROWS_METRIC, "label": "결제 횟수"}
    read = impact_of(client, project_id, as_user, changes=[relabel], run=False).json()
    assert [(r["kind"], r["how"]) for r in read["reached"]] == [("metric", "changed")]
