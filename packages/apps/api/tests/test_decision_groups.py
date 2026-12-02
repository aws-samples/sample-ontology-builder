from knoria_api.decision_groups import related_groups


def item(key, members, *, state="open", blocked=False):
    return {
        "id": key,
        "members": members,
        "title": "Same title",
        "state": state,
        "blocked": blocked,
        "basis": key,
        "state_revision": 0,
    }


def test_groups_follow_shared_metric_ids_without_merging_decisions():
    items = [
        item("definition_pair:a|b", ["a", "b"]),
        item("definition_pair:c|d", ["c", "d"]),
        item("definition_pair:b|c", ["b", "c"]),
        item("definition_pair:x|y", ["x", "y"]),
        item("metric:a", ["a"]),
    ]
    groups = related_groups(items)
    assert len(groups) == 3
    assert groups[0]["members"] == ["a", "b", "c", "d"]
    assert groups[0]["items"] == items[:3]
    assert groups[1]["items"] == items[3:4]
    assert groups[2]["items"] == items[4:]
    assert {g["id"] for g in groups} == {g["id"] for g in related_groups(items[::-1])}


def test_grouped_navigation_paginates_members_and_preserves_filters_and_access(
    app, client, as_user, monkeypatch
):
    project = client.post(
        "/projects", json={"name": "Review groups"}, headers=as_user("alice")
    ).json()["id"]
    items = [item(f"definition_pair:a|b{i}", ["a", f"b{i}"]) for i in range(25)]
    items += [
        item("definition_pair:a|z", ["a", "z"], state="deferred"),
        item("definition:blocked", ["doc"], blocked=True),
    ]
    monkeypatch.setattr("knoria_api.knowledge_decisions.all_decisions", lambda *_: (items, None))
    root = f"/projects/{project}/knowledge/decisions"
    headers = as_user("alice")
    result = client.get(
        root + "?grouped=true&review_state=open&include_deferred=true", headers=headers
    ).json()
    assert result["total"] == 2
    assert result["decision_total"] == 26
    assert result["counts"] == {
        "all": 27,
        "open": 26,
        "deferred": 1,
        "blocked": 1,
        "now": 0,
        "in_flow": 0,
        "quiet": 0,
    }  # fmt: skip  (cards all_decisions has not placed: no section)
    group = result["items"][0]["group"]
    assert group["count"] == 25
    assert group["preview"] == {"items": items[:20], "total": 25, "next": 20}
    assert "z" not in group["members"]
    assert result["items"][0]["basis"] == items[0]["basis"]
    query = f"?group={group['id']}&review_state=open&include_deferred=true&limit=20"
    page = client.get(root + query, headers=headers).json()
    assert page["total"] == 25 and page["next"] == 20
    assert page["items"] == items[:20]
    assert client.get(root + query + "&offset=20", headers=headers).json()["items"] == items[20:25]
    blocked = client.get(root + "?grouped=true&review_state=blocked", headers=headers).json()
    assert blocked["items"][0]["id"] == "definition:blocked" and blocked["total"] == 1
    deferred = client.get(
        root + "?grouped=true&review_state=deferred&include_deferred=true", headers=headers
    ).json()
    assert deferred["total"] == 1 and deferred["items"][0]["group"]["id"] == group["id"]
    assert client.get(root + "?grouped=true", headers=as_user("stranger")).status_code == 404
    assert (
        client.get(root + "?include_deferred=true&limit=100", headers=headers).json()["items"]
        == items
    )


def test_calculation_changes_group_by_exact_table_and_search_before_paging(
    client, as_user, monkeypatch
):
    project = client.post(
        "/projects", json={"name": "Calculation groups"}, headers=as_user("alice")
    ).json()["id"]
    items = [item(f"metric:m{i}", ["table-1"]) for i in range(30)]
    items[-1]["title"] = "설치 성공률"
    items += [item("metric:another", ["table-2"])]
    monkeypatch.setattr("knoria_api.knowledge_decisions.all_decisions", lambda *_: (items, None))
    root = f"/projects/{project}/knowledge/decisions"
    headers = as_user("alice")
    grouped = client.get(root + "?grouped=true", headers=headers).json()
    assert grouped["total"] == 2 and grouped["decision_total"] == 31
    assert grouped["items"][0]["group"] == {
        "id": "table:table-1",
        "kind": "calculations",
        "count": 30,
        "members": ["table-1"],
        "subjects": [f"m{i}" for i in range(30)],
        "titles": [it["title"] for it in items[:30]],
        "preview": {"items": items[:20], "total": 30, "next": 20},
    }
    found = client.get(
        root, params={"grouped": True, "search": "설치 성공"}, headers=headers
    ).json()
    assert found["total"] == 1 and found["decision_total"] == 1
    assert found["items"][0]["id"] == "metric:m29"
    assert found["items"][0]["group"]["id"] == "table:table-1"
    assert "preview" not in found["items"][0]["group"]
    assert (
        client.get(root, params={"grouped": True, "search": "absent"}, headers=headers).json()[
            "total"
        ]
        == 0
    )


def test_registry_reviews_share_scope_but_definition_conflicts_stay_separate():
    items = [
        item("metric:a", ["table"]),
        {**item("review-b", ["table"]), "kind": "registry"},
        {**item("review-c", ["table"]), "kind": "registry", "definitions": {"word": "Active"}},
        {**item("review-d", ["another-table"]), "kind": "registry"},
    ]
    groups = related_groups(items)
    assert len(groups) == 3
    assert groups[0]["items"] == items[:2]
    assert groups[1]["items"] == items[2:3]
    assert groups[2]["items"] == items[3:]
