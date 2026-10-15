"""The knowledge's other languages through the API: written after an analysis and after a
change (each a version of their own), filled when a language is added, never over a
person's words, and retried by an editor."""

import sys
from pathlib import Path

import pytest

from application.knowledge.translation import InlineTranslationStarter, Translation
from application.projects.access import Role
from core.knowledge.forms import Generated
from core.knowledge.translate import Batch

sys.path.insert(0, str(Path(__file__).parent))
from test_knowledge_changes import Named

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


def echo_translate(items, base):
    """Writes each item's words as `<label> [<lang>]` (its description so too), without a
    model."""
    return Batch(
        forms=[
            Generated(
                item.kind,
                item.id,
                lang,
                item.basis,
                f"{item.label} [{lang}]"[:40],
                f"{item.description} [{lang}]" if item.description else "",
                (),
            )
            for item, languages in items
            for lang in languages
        ],
        tokens={"input": 1, "output": 1},
    )


@pytest.fixture
def echoed(app):
    """The app's translation job with a model writing `<label> [<lang>]`."""
    calls = []

    def translate(items, base):
        calls.append([(item.id, tuple(langs)) for item, langs in items])
        return echo_translate(items, base)

    app.state.translations = InlineTranslationStarter(
        Translation(
            artifacts=app.state.artifacts,
            knowledge=app.state.knowledge,
            projects=app.state.projects,
            translate=translate,
            model_id="global.anthropic.claude-sonnet-5-5",
            load_graph=lambda project_id, version: app.state.graph_loader(project_id, version),
        ),
        background=False,
    )
    return calls


def analysed(client, as_user, languages):
    alice = as_user("alice")
    project = client.post(
        "/projects", json={"name": "p", "knowledge_languages": languages}, headers=alice
    ).json()["id"]
    client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=alice
    )
    return project


def active(client, project, as_user):
    return client.get(f"/projects/{project}/knowledge/pages", headers=as_user("alice")).json()[
        "data"
    ]


def sales(knowledge):
    return next(t for t in knowledge["snapshot"]["tables"] if t["name"] == "sales_txn")


def test_an_analysis_then_a_change_each_get_their_forms_as_a_version_of_their_own(
    app, client, as_user, echoed, scoped
):
    loaded = []
    app.state.graph_loader = lambda project_id, version: loaded.append(version)
    project = analysed(client, as_user, ["ko", "en", "ja"])
    knowledge = active(client, project, as_user)
    assert knowledge["version"]["version"] == 2
    assert knowledge["version"]["origin"] == "translate:en,ja"
    assert knowledge["snapshot"]["base_language"] == "ko"
    form = sales(knowledge)["i18n"]["en"]
    assert (form["label"], form["origin"]) == (f"{sales(knowledge)['label']} [en]", "generated")
    # A change: only the item it changed is asked again.
    echoed.clear()
    change = client.post(
        f"/projects/{project}/knowledge/changes",
        json={
            "changes": [{"kind": "table.update", "table": "game_dw.sales_txn", "label": "매출"}],
            "apply": True,
        },
        headers=as_user("alice"),
    )
    assert change.status_code == 201 and change.json()["applied_version"] == 3
    assert echoed == [[(scoped(project, "game_dw.sales_txn"), ("en", "ja"))]]
    knowledge = active(client, project, as_user)
    assert knowledge["version"]["version"] == 4
    assert sales(knowledge)["i18n"]["ja"]["label"] == "매출 [ja]"
    assert loaded[-2:] == [3, 4]
    counts = client.get(f"/projects/{project}/knowledge/translations", headers=as_user("alice"))
    said = counts.json()
    assert said["languages"] == ["ko", "en", "ja"]
    assert said["counts"]["en"]["missing"] == 0 and said["last"]["version"] == 4


def test_a_language_added_is_filled_from_the_knowledge_there_is(app, client, as_user, echoed):
    project = analysed(client, as_user, ["ko"])
    assert echoed == [] and active(client, project, as_user)["version"]["version"] == 1
    widened = client.patch(
        f"/projects/{project}",
        json={"name": "p", "knowledge_languages": ["ko", "ja"]},
        headers=as_user("alice"),
    )
    assert widened.status_code == 200
    knowledge = active(client, project, as_user)
    assert knowledge["version"]["origin"] == "translate:ja"
    assert "ja" in sales(knowledge)["i18n"] and "en" not in sales(knowledge)["i18n"]
    # Back to one: the forms stay.
    client.patch(
        f"/projects/{project}",
        json={"name": "p", "knowledge_languages": ["ko"]},
        headers=as_user("alice"),
    )
    assert "ja" in sales(active(client, project, as_user))["i18n"]


def test_a_persons_form_stays_and_is_marked_when_its_base_words_change(client, as_user, echoed):
    project = analysed(client, as_user, ["ko", "en"])
    alice = as_user("alice")
    path = f"/projects/{project}/knowledge/changes"
    form = {
        "kind": "form.set",
        "target": "table",
        "id": "game_dw.sales_txn",
        "lang": "en",
        "label": "Sales ledger",
    }
    made = client.post(path, json={"changes": [form], "apply": True}, headers=alice)
    assert made.status_code == 201
    relabel = {"kind": "table.update", "table": "game_dw.sales_txn", "label": "매출 원장"}
    relabelled = client.post(path, json={"changes": [relabel], "apply": True}, headers=alice)
    assert relabelled.status_code == 201
    held = sales(active(client, project, as_user))["i18n"]["en"]
    assert (held["label"], held["origin"], held["needs_review"]) == ("Sales ledger", "edited", True)
    said = client.get(f"/projects/{project}/knowledge/translations", headers=alice).json()
    assert said["counts"]["en"]["review"] == 1


def test_an_editor_retries_and_a_viewer_cannot(app, client, as_user, echoed):
    project = analysed(client, as_user, ["ko", "en"])
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    path = f"/projects/{project}/knowledge/translations"
    assert client.post(path, headers=as_user("vera")).status_code == 403
    assert client.post(path, headers=as_user("alice")).status_code == 202
    single = analysed(client, as_user, ["en"])
    refused = client.post(f"/projects/{single}/knowledge/translations", headers=as_user("alice"))
    assert refused.status_code == 409
    # Analysed in Korean, then offered in English alone: English is still made, retried.
    korean = analysed(client, as_user, ["ko", "en", "ja"])
    client.patch(
        f"/projects/{korean}",
        json={"name": "p", "knowledge_languages": ["en"]},
        headers=as_user("alice"),
    )
    again = client.post(f"/projects/{korean}/knowledge/translations", headers=as_user("alice"))
    assert again.status_code == 202


@pytest.fixture
def client(reviewed_client, scoped):
    """A client that has read each edit's impact before applying it (conftest), naming
    tables by the knowledge's ids (test_knowledge_changes.Named)."""
    return Named(reviewed_client, scoped)


def test_the_last_round_is_said_only_to_a_reader_of_all_the_data(app, client, as_user, echoed):
    """The last round's record is the project's whole: its error may name a column a
    member kept to part of the data may not see. Theirs are the counts of what they see."""
    project = analysed(client, as_user, ["ko", "en", "ja"])
    alice = as_user("alice")
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    client.put(f"/projects/{project}/members/vera/scope", json={"tables": []}, headers=alice)
    path = f"/projects/{project}/knowledge/translations"
    assert client.get(path, headers=alice).json()["last"] is not None
    kept = client.get(path, headers=as_user("vera")).json()
    assert kept["last"] is None and set(kept["counts"]) == {"en", "ja"}
