from datetime import UTC, datetime, timedelta

from application.artifacts import InMemoryArtifactStore
from application.questions.gap_queue import build, grouped, set_aside, signals_of, stored
from application.questions.question_store import Question
from core.query.answer import Answer

NOW = datetime(2026, 11, 20, 9, tzinfo=UTC)


def asked(id, text, status="answered", minutes=0, conversation="c1", **extra):
    answer = Answer(question=text, knowledge_version=1, status=status, message="")
    return Question(
        id=id, project_id="p", conversation_id=conversation, question=text, asked_by="u",
        asked_at=NOW - timedelta(minutes=minutes), status=status, answer=answer, **extra,
    )  # fmt: skip


def test_only_explicit_signals_are_read_and_asking_again_soon_in_other_words_is_one():
    questions = [
        asked("q1", "주요 국가 매출", status="needs_clarification", minutes=30),
        asked("q2", "주요 국가별 매출 알려줘", minutes=25),  # asked again after q1
        asked("q3", "어제 매출", minutes=20, conversation="c2"),  # fine
        asked("q4", "청솔지표 추이", status="not_answerable", minutes=10, conversation="c3"),
        asked("q5", "환불 건수", minutes=5, conversation="c4", feedback="down"),
        asked("q6", "오래된 질문", status="not_answerable", minutes=60 * 24 * 20),
    ]
    found = {a.id: a.signals for a in signals_of(questions, NOW - timedelta(days=14))}
    assert found == {
        "q1": ["asked_back", "asked_again"],
        "q4": ["not_answered"],
        "q5": ["unhelpful"],
    }


def test_questions_alike_are_grouped_by_their_mean_largest_first():
    vectors = [[1, 0, 0], [0, 1, 0], [0.98, 0.1, 0], [0.97, 0.05, 0.05], [0, 0.99, 0.1]]
    assert grouped(vectors) == [[0, 2, 3], [1, 4]]


class Labeller:
    def __init__(self):
        self.asked = []

    def converse(self, **request):
        self.asked.append(request)
        said = {"missing": "'주요 국가'가 어느 국가인지", "fix": "term"}
        return {"output": {"message": {"content": [{"toolUse": {"input": said}}]}}}


def embed(text, purpose):
    return [1.0, 0.0] if "국가" in text else [0.0, 1.0]


def test_the_queue_says_what_each_group_lacks_and_a_group_set_aside_comes_back_folded():
    questions = [
        asked("q1", "주요 국가 매출", status="needs_clarification", conversation="a"),
        asked("q2", "주요 국가의 결제자", status="not_answerable", conversation="b"),
        asked("q3", "청솔지표", status="not_answerable", conversation="c"),
    ]
    artifacts, model = InMemoryArtifactStore(), Labeller()
    queue = build(questions, "p", artifacts, embed, model, "m", NOW)
    first, _ = queue.gaps
    assert [q.id for q in first.questions] == ["q1", "q2"]
    assert (first.missing, first.fix, first.signals) == (
        "'주요 국가'가 어느 국가인지",
        "term",
        {"asked_back": 1, "not_answered": 1},
    )
    assert stored(artifacts, "p") == queue
    set_aside(artifacts, "p", first.key, "국가 목록은 사업부마다 달라 정의하지 않음", "alice", NOW)
    # Asked again, with one more question alike: the same group, folded with its reason.
    more = [*questions, asked("q4", "주요 국가 ARPU", status="not_answerable", conversation="d")]
    again = build(more, "p", artifacts, embed, model, "m", NOW)
    folded = next(g for g in again.gaps if "q4" in [q.id for q in g.questions])
    assert folded.set_aside and folded.set_aside.reason.startswith("국가 목록은")
    assert folded.missing == ""  # set aside: not said again
