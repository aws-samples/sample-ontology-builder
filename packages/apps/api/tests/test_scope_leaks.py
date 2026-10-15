"""A member kept to part of the data is told nothing of the rest, by any route.

Every GET route a viewer may call is called as a member kept to one table; no response
names another table, whether as an id, a name or inside a sentence.
"""

import json
import re

import pytest

from application.projects.access import Role

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS_METRIC = "game_dw.sales_txn.sales_txn_rows"


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def test_no_route_names_a_table_the_member_may_not_see(app, client, as_user, model, scoped):
    alice, vera = as_user("alice"), as_user("vera")
    project = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    source = client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=alice
    ).json()
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    shown = scoped(project, ROWS_METRIC.rsplit(".", 1)[0])
    put = client.put(
        f"/projects/{project}/members/vera/scope", json={"tables": [shown]}, headers=alice
    )
    assert put.status_code == 200, put.text
    everything = client.get(f"/projects/{project}/knowledge/pages", headers=alice).json()["data"][
        "snapshot"
    ]
    hidden = [t for t in everything["tables"] if t["id"] != shown]
    assert hidden
    # An edit of a hidden table: it describes the table in words of its own.
    secret = {"kind": "table.update", "table": hidden[0]["id"], "description": "VIP 원장 비공개"}
    applied = client.post(
        f"/projects/{project}/knowledge/changes",
        json={"changes": [secret], "title": f"{hidden[0]['name']} 설명", "apply": True},
        headers=alice,
    )
    assert applied.status_code == 201, applied.text
    model.spec = scoped(
        project, {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    )
    asked = client.post(
        f"/projects/{project}/questions", json={"question": "결제 건수"}, headers=vera
    ).json()
    runs = client.get(f"/projects/{project}/sources/{source['id']}/analyses", headers=alice)
    run = (runs.json().get("analyses") or [{}])[0].get("id", "none")
    values = {
        "project_id": project,
        "source_id": source["id"],
        "number": "2",
        "question_id": asked["id"],
        "conversation_id": asked["conversation_id"],
        "run_id": run,
        "analysis_id": run,
    }
    words = [
        "VIP 원장 비공개",
        *(t["id"] for t in hidden),
        *(t["name"] for t in hidden),
        *(t["label"] for t in hidden if t.get("label")),
    ]
    called, leaks = [], []
    for path, operations in app.openapi()["paths"].items():
        if "get" not in operations or not path.startswith("/projects/{project_id}"):
            continue
        params = re.findall(r"{(\w+)}", path)
        if any(p not in values for p in params):
            continue
        url = path.format(**values)
        response = client.get(url, headers=vera)
        called.append((url, response.status_code))
        if response.status_code != 200 or "json" not in response.headers.get("content-type", ""):
            continue
        for text in _strings(response.json()):
            for word in words:
                if word and (text == word or (len(word) > 4 and word in text)):
                    leaks.append((path, word, text[:120]))
    assert len(called) > 10, called
    assert not leaks, json.dumps(leaks[:20], ensure_ascii=False, indent=1)


def test_how_a_source_is_reached_is_for_those_who_edit_it(app, client, as_user):
    alice = as_user("alice")
    project = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=alice
    )
    app.state.projects.add_member(project, "vic", Role.VIEWER)
    app.state.projects.add_member(project, "ed", Role.EDITOR)
    for who, sees in [("vic", False), ("ed", True), ("alice", True)]:
        [source] = client.get(f"/projects/{project}/sources", headers=as_user(who)).json()[
            "sources"
        ]
        assert (source["config"]["role_arn"] == CONFIG["role_arn"]) is sees
        assert (source["config"]["output_location"] == CONFIG["output_location"]) is sees
        assert source["config"]["databases"] == CONFIG["databases"]


def test_a_copied_warehouse_is_shown_to_a_member_kept_to_part_of_it():
    """A copy's config names its own database and no tables to trim: a member kept to
    part of the data sees it as it is, not its last error (2026-10-10: its tables were
    read as a CSV source's, and the listing raised)."""
    from datetime import UTC, datetime

    from application.projects.source_store import Source, WarehouseCopyConfig
    from knoria_api.sources import _as_seen

    now = datetime.now(UTC)
    copied = Source(
        id="source-0000000000c1",
        project_id="project-0000000000p1",
        kind="warehouse_copy",
        name="copy",
        config=WarehouseCopyConfig(import_id="i1", glue_database="kcopy_i1"),
        created_at=now,
        updated_at=now,
        last_error="kcopy_i1.vip_ledger: failed",
    )
    seen = _as_seen(copied, Role.VIEWER, {"source-0000000000c1/kcopy_i1.sales"})
    assert seen.config == copied.config
    assert seen.last_error == ""


@pytest.fixture
def client(reviewed_client):
    return reviewed_client
