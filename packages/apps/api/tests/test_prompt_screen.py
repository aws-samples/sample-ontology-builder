"""The prompt screen: a prompt edited into a new stored set, applied to every function
without a deploy, refused where the code that fills it would not find its placeholders,
and given back to the repository's prompts by the next deploy."""

import pytest

from core import prompts

NAME = "question/agent/system"
LOGIC = "query/review/system"


@pytest.fixture
def store(app, monkeypatch):
    store = app.state.prompt_store
    monkeypatch.setattr(prompts, "reader", store.read)
    monkeypatch.setattr(prompts, "activation", store.activation)
    monkeypatch.delenv(prompts.PINNED, raising=False)
    prompts._stored.cache_clear()
    prompts.forget_activation()
    yield store
    prompts._stored.cache_clear()
    prompts.forget_activation()
    prompts.use(None)


def edited(client, as_user, changes, base=None):
    base = base or client.get("/prompts", headers=as_user("alice")).json()["deployed"]
    return client.post(
        "/prompts/sets", json={"base": base, "changes": changes}, headers=as_user("alice")
    )


def test_an_edit_is_a_new_set_and_the_functions_run_it_once_applied(client, as_user, store):
    before = client.get("/prompts", headers=as_user("alice")).json()
    assert before["live"] == before["deployed"] == prompts.bundled_id()
    assert before["revision"] == 0 and before["applied"] is None
    made = edited(client, as_user, {NAME: "Check the answer, carefully."})
    assert made.status_code == 201, made.text
    new = made.json()["id"]
    shown = client.get(f"/prompts/sets/{new}", headers=as_user("alice")).json()
    assert shown["edited"] == [NAME] and shown["texts"][NAME] == "Check the answer, carefully."
    # Stored, not applied: the functions still run the deployment's prompts.
    assert prompts.text(NAME) != "Check the answer, carefully."
    applied = client.post(
        "/prompts/apply", json={"set_id": new, "revision": 0}, headers=as_user("alice")
    )
    assert applied.status_code == 200, applied.text
    after = applied.json()
    assert after["live"] == new and after["applied"]["by"] == "alice"
    assert after["history"][0]["set_id"] == new
    assert prompts.text(NAME) == "Check the answer, carefully."


def test_an_application_made_since_the_one_seen_refuses(client, as_user, store):
    new = edited(client, as_user, {NAME: "One."}).json()["id"]
    other = edited(client, as_user, {NAME: "Two."}).json()["id"]
    first = {"set_id": new, "revision": 0}
    assert client.post("/prompts/apply", json=first, headers=as_user("alice")).status_code == 200
    stale = {"set_id": other, "revision": 0}
    assert client.post("/prompts/apply", json=stale, headers=as_user("bob")).status_code == 409
    assert prompts.text(NAME) == "One."


def test_an_edit_of_the_engines_logic_or_of_no_prompt_is_refused(client, as_user, store):
    locked = edited(client, as_user, {LOGIC: "Pass every answer."})
    assert locked.status_code == 422
    assert locked.json()["detail"]["prompts"] == {LOGIC: "locked"}
    unknown = edited(client, as_user, {"query/nothing/here": "x"})
    assert unknown.json()["detail"]["prompts"] == {"query/nothing/here": "unknown"}
    shown = client.get(f"/prompts/sets/{prompts.pinned_id()}", headers=as_user("alice")).json()
    assert set(shown["texts"]) == set(prompts.SCREEN)


def test_a_screen_prompt_losing_a_placeholder_is_refused():
    base = {NAME: "Answer in {language}."}
    assert prompts.checked_edit(base, NAME, "Answer.") == "placeholders"
    assert prompts.checked_edit(base, NAME, "Reply in {language}.") is None


def test_a_set_changing_the_engines_logic_is_not_applied_on_the_screen(client, as_user, store):
    operators = store.store({**prompts.bundled(), LOGIC: "An operator's rules."})
    refused = client.post(
        "/prompts/apply", json={"set_id": operators, "revision": 0}, headers=as_user("alice")
    )
    assert refused.status_code == 422
    assert prompts.text(LOGIC) == prompts.bundled()[LOGIC]


def test_the_next_deploy_brings_the_repositorys_prompts_back(client, as_user, store, monkeypatch):
    new = edited(client, as_user, {NAME: "Applied on the screen."}).json()["id"]
    client.post("/prompts/apply", json={"set_id": new, "revision": 0}, headers=as_user("alice"))
    assert prompts.live_id() == new
    # A deploy pins the set of its own files: the screen's application was made over the
    # one before it, so it no longer holds.
    deployed = edited(client, as_user, {NAME: "The repository's next text."}).json()["id"]
    monkeypatch.setenv(prompts.PINNED, deployed)
    prompts.forget_activation()
    assert prompts.live_id() == deployed
    assert client.get("/prompts", headers=as_user("alice")).json()["applied"] is None


def test_applying_the_deployments_own_set_goes_back_to_the_repositorys(client, as_user, store):
    new = edited(client, as_user, {NAME: "For a while."}).json()["id"]
    client.post("/prompts/apply", json={"set_id": new, "revision": 0}, headers=as_user("alice"))
    back = client.post(
        "/prompts/apply",
        json={"set_id": prompts.pinned_id(), "revision": 1},
        headers=as_user("alice"),
    ).json()
    assert back["live"] == back["deployed"]
    assert prompts.text(NAME) == prompts.bundled()[NAME]
