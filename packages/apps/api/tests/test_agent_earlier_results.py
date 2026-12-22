"""A new turn is given the conversation's newest data results beside the words said of them
(agent_run.earlier_context): what those words got wrong is corrected from the results."""

from types import SimpleNamespace

from application.questions.agent_context import size
from application.questions.agent_figures import EARLIER_BYTES, EARLIER_TURNS
from knoria_api.agent_run import earlier_context


def turn(**fields):
    return SimpleNamespace(
        id="now", project_id="p", user="u", conversation_id="c", knowledge_version=5,
        source_revisions={}, collection_revisions={}, earlier_results={}, **fields,
    )  # fmt: skip


def state(*versions, turns=None):
    """The knowledge `versions` (version, origin, the one it was made from), and the agent's
    earlier turns by id: none is a question asked before the agent answered them."""
    kept = {v: SimpleNamespace(version=v, origin=o, base_version=b) for v, o, b in versions}
    return SimpleNamespace(
        agent_service=SimpleNamespace(
            turns=SimpleNamespace(get=lambda project, id: (turns or {}).get(id))
        ),
        knowledge=SimpleNamespace(get=lambda project, version: kept.get(version)),
    )


def asked(id, said="답했습니다.", **fields):
    return {"id": id, "status": "chat", "question": id, "answer": {"message": said}, **fields}


def data(id, of, version=5, rows=(("Harbor", "3"), ("Mill", "9")), **fields):
    return {
        "id": id, "status": "answered", "question": "내부 계산", "agent_turn_id": of,
        "answer": {
            "status": "answered", "message": "계산", "columns": ["store", "orders"],
            "rows": [list(row) for row in rows], "knowledge_version": version,
        },
        **fields,
    }  # fmt: skip


def ids(entries):
    return [[r["question_id"] for r in e.get("results", [])] for e in entries]


def test_the_newest_turns_results_are_given_and_kept_with_their_version():
    now = turn()
    screens = [asked("t1"), asked("t2"), asked("t3"), asked("t4")]
    calculated = [data("d1", "t1"), data("d2", "t2"), data("d3", "t2"), data("d4", "t4")]
    given = earlier_context(state(), now, screens, calculated)
    assert [e["question"] for e in given] == ["t1", "t2", "t3", "t4"]
    # A turn that computed nothing is none of the two.
    assert EARLIER_TURNS == 2 and ids(given) == [[], ["d2", "d3"], [], ["d4"]]
    assert now.earlier_results == {"d2": 5, "d3": 5, "d4": 5}
    (facts,) = given[3]["results"][0]["column_extremes"]
    assert (facts["highest_row"], facts["lowest_row"]) == ("Mill", "Harbor")


def test_a_question_answered_without_the_agent_is_its_own_result():
    alone = {**data("q1", ""), "question": "가게별 주문"}
    given = earlier_context(state(), now := turn(), [alone], [])
    assert ids(given) == [["q1"]] and now.earlier_results == {"q1": 5}


def test_a_result_of_definitions_changed_since_is_marked_and_a_translation_changes_none():
    versions = [
        (3, "analysis", None),
        (4, "translate:ja", 3),
        (5, "review", 4),
        (6, "translate:en", 5),
    ]
    knowledge = state(*versions)
    now = turn()
    now.knowledge_version = 6
    calculated = [data("old", "t1", version=3), data("same", "t2", version=5)]
    given = earlier_context(knowledge, now, [asked("t1"), asked("t2")], calculated)
    marks = [r.get("definitions_changed_since") for e in given for r in e["results"]]
    assert marks == [True, None]


def test_the_room_is_shared_by_the_turns_the_newest_first():
    wordy = [data(f"d{n}", f"t{1 + n // 3}") for n in range(6)]
    for each in wordy:
        each["answer"]["message"] = "계산한 " * 500
    now = turn()
    older, newest = earlier_context(state(), now, [asked("t1"), asked("t2")], wordy)
    assert size([older["results"], newest["results"]]) <= EARLIER_BYTES + 100
    # What does not fit whole is given by its facts, and by its id at least: the rest of it
    # is read by that.
    assert "message" in newest["results"][0] and "rows" in newest["results"][0]
    assert "message" not in newest["results"][1] and "column_extremes" in newest["results"][1]
    assert ids([older, newest]) == [["d0", "d1", "d2"], ["d3", "d4", "d5"]]
    assert set(now.earlier_results) == {"d0", "d1", "d2", "d3", "d4", "d5"}


def test_a_turn_whose_sources_may_no_longer_be_read_gives_no_result():
    other = SimpleNamespace(user="someone else", conversation_id="c")
    now = turn()
    knowledge = state(turns={"t1": other})
    assert earlier_context(knowledge, now, [asked("t1")], [data("d1", "t1")]) == []
    assert now.earlier_results == {}
