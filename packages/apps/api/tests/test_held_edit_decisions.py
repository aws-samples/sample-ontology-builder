"""A person's edit the source changed under, in the decision box as a registry card said
in Korean, until the knowledge no longer shows it (application/knowledge/held_edits).
Synthetic tables."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "application" / "tests"))
from test_held_edits_cards import snapshot, term

from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.knowledge_store import publish_version
from core.knowledge.edit import ColumnUpdate, TermAdd, TermUpdate, recorded, replay
from core.knowledge.merge import replace_source
from core.knowledge.model import TermRef


def test_the_decision_box_shows_each_held_edit_until_it_is_settled(app, client, as_user):
    project = client.post("/projects", json={"name": "Stores"}, headers=as_user("alice")).json()[
        "id"
    ]

    def publish(known, replaces):
        return publish_version(
            app.state.artifacts,
            app.state.knowledge,
            known.model_copy(update={"project_id": project}),
            origin="test",
            applied="approved",
            replaces=replaces,
        )

    first = recorded(
        snapshot(1),
        [
            ColumnUpdate(table="d.branch", column="code", no_value_marker="_"),
            TermAdd(term=term()),
        ],
    )
    publish(first, None)
    second, _ = replay(replace_source(first, snapshot(2, "코드: _ = 본점", ("_", "A")), "s"))
    second = second.model_copy(update={"version": 2, "project_id": project})
    publish(second, 1)
    intake = ExpansionIntake(
        app.state.expansion_registry, "observe", app.state.identifiers, app.state.knowledge
    )
    intake.register_analysis(second, "run", "s")
    root = f"/projects/{project}/knowledge/decisions"

    def cards():
        items = client.get(root + "?limit=20", headers=as_user("alice")).json()["items"]
        return {item["title"]: item for item in items if item["kind"] == "registry"}

    shown = cards()
    assert set(shown) == {
        "지점.code: 원천이 바뀌어 적용하지 않은 결정을 다시 적용할까요?",
        "용어 '운영 지점'이(가) 가리키는 값 'NA'이(가) 원천에서 사라졌습니다. 그 값을 뺄까요?",
    }
    decided = shown["지점.code: 원천이 바뀌어 적용하지 않은 결정을 다시 적용할까요?"]
    assert "'코드' → '코드: _ = 본점'" in decided["reason"]
    # Analysing again writes no card twice.
    intake.register_analysis(second, "run-2", "s")
    assert cards().keys() == shown.keys()
    # The term fixed by a person by hand: its card is settled, the other stays.
    fixed = recorded(
        second,
        [
            TermUpdate(
                term="운영 지점", refers=[TermRef(table="d.branch", column="code", values=["A"])]
            )
        ],
    )
    publish(fixed.model_copy(update={"version": 3}), 2)
    assert set(cards()) == {"지점.code: 원천이 바뀌어 적용하지 않은 결정을 다시 적용할까요?"}
