"""A policy whose figure changed (0.50, then 0.70) under the same name, asked before and
after: the question after is given the words as they are now, whatever the conversation or an
index still holds, and a trace tells apart the two ways it can still go wrong: read with the
words of before (`changed`), or read with the words of now and computed by another figure
(`unheld`). Synthetic table and wording."""

import json
from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from application.projects.source_store import InMemorySourceRepository, Source
from application.questions.knowledge_path import knowledge_path
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository, Question
from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.firewall import EVERYTHING

NOW = datetime(2026, 12, 22, tzinfo=UTC)
WORD = "충분한 증거"
ASKED = "충분한 증거를 갖춘 사건은 몇 건?"
CASES = "risk.cases"
UNSAID = {"answerable": False, "reason": "표현할 수 없음", "unsupported": "집계한 값을 다시 집계"}


def policy(least: str) -> DocumentDefinition:
    return DocumentDefinition(
        word=WORD,
        meaning=f"증거 점수(backup_score)가 {least} 이상인 사건",
        document_id="policy",
        document_name="증거 정책",
        named=[(CASES, "backup_score")],
        read_as_words=True,
    )


class Model:
    """The QuerySpec's reading says it cannot say the question; the SQL writer writes its
    count by the figure `figure` picks from the prompt it is given."""

    def __init__(self, figure):
        self.figure, self.asked, self.wrote = figure, [], []

    def converse(self, **request):
        text = json.dumps(request, ensure_ascii=False)
        name = request["toolConfig"]["tools"][0]["toolSpec"]["name"]
        given = UNSAID
        if name == "record_sql":
            self.asked.append(text)
            least = self.figure(text, len(self.asked))
            self.wrote.append(least)
            sql = f"SELECT COUNT(*) AS n FROM risk.cases WHERE backup_score >= {least}"
            given = {"answerable": True, "sql": sql}
        elif name != "record_query":
            given = {"answerable": False, "reason": "답할 수 없음"}
        call = {"toolUse": {"toolUseId": "t", "name": name, "input": given}}
        return {
            "output": {"message": {"role": "assistant", "content": [call]}},
            "stopReason": "tool_use",
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


class World:
    """One project whose policy document is read as `policy`: its question asked as the
    deployed runner asks it, each with a trace of its own."""

    def __init__(self):
        self.artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
        snapshot = KnowledgeSnapshot(
            project_id="p",
            version=1,
            created_at=NOW,
            analysis_runs=[],
            tables=[
                TableKnowledge(
                    id=CASES,
                    database="risk",
                    name="cases",
                    source_id="s",
                    columns=[
                        ColumnKnowledge(name="case_id", type="string"),
                        ColumnKnowledge(name="backup_score", type="double"),
                    ],
                )
            ],
            joins=[],
            code_domains=[],
            concepts=[],
            metrics=[],
        )
        publish_version(
            self.artifacts, versions, snapshot, origin="t", applied="automatic", replaces=None
        )
        sources = InMemorySourceRepository()
        config = {
            "role_arn": "arn:aws:iam::123456789012:role/Synthetic",
            "region": "ap-northeast-2",
            "databases": ["risk"],
            "output_location": "s3://synthetic/athena/",
        }
        sources.put(
            Source(
                id="s",
                project_id="p",
                kind="athena_glue",
                name="Synthetic warehouse",
                config=config,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        self.questions, self.ran = InMemoryQuestionRepository(), []
        self.definitions, self.revision = [policy("0.50")], 1
        self.runner = QuestionRunner(
            self.questions,
            versions,
            self.artifacts,
            sources,
            "m",
            model_client=lambda: self.model,
            query_factory=self.query,
            definitions=lambda _project: self.definitions,
            definitions_revision=lambda _project: self.revision,
            review=False,
            operational=False,
        )
        self.runner.relations = lambda *_: {}
        self.runner._kept_newest = lambda *_: {}
        self.runner._measure_on_demand = lambda *_: None

    def query(self, source, consume, max_scanned_bytes=None, *, stop=None):
        def run(sql):
            self.ran.append(sql)
            return QueryResult(["n"], [["3"]], 10, types=("bigint",))

        return run

    def change(self, least: str) -> None:
        self.definitions, self.revision = [policy(least)], self.revision + 1

    def ask(self, id_: str, figure):
        self.model, self.ran = Model(figure), []
        said = Question(
            id=id_,
            project_id="p",
            conversation_id="c",
            question=ASKED,
            asked_by="owner",
            asked_at=NOW,
            status="running",
        )
        self.questions.put(said)
        self.runner.run({"project_id": "p", "question_id": id_})
        kept = self.questions.get("p", id_)
        assert kept.status == "answered", (kept.status, kept.error, kept.answer)
        return kept.answer

    def followed(self, id_: str):
        """The policy on the way of question `id_`, against the knowledge as it is now."""
        from application.questions.conversation_state import with_documents

        at = f"projects/p/questions/{id_}/traces/"
        found = [json.loads(body) for k, body in self.artifacts._items.items() if at in k]
        now = with_documents(self.runner.snapshot("p", scope=EVERYTHING), ASKED)
        [one] = knowledge_path(found, now, words=[WORD])
        [item] = [i for i in one.items if i.name == WORD]
        return item


@pytest.fixture
def world() -> World:
    return World()


def as_written(text: str, _n: int) -> str:
    """The figure the prompt's definition says: one figure, never two versions of it."""
    said = {n for n in ("0.50", "0.70") if f"{n} 이상인 사건" in text}
    assert len(said) == 1, said
    return said.pop()


def test_a_question_after_the_change_is_read_with_the_policy_as_it_is_now(world):
    world.ask("before", as_written)
    assert ">= 0.50" in world.ran[-1] or ">= 0.5" in world.ran[-1]
    assert not world.followed("before").changed

    world.change("0.70")
    world.ask("after", as_written)
    assert world.model.wrote == ["0.70"]  # given once, held to: nothing sent back
    after = world.followed("after")
    assert after.given and "held" in after.used
    assert (after.changed, after.why, after.lost) == (False, [], "")
    # The answer of before rests on words that say something else now, and its trace says so.
    before = world.followed("before")
    assert before.changed and "held" in before.used


def test_the_policy_as_it_is_now_computed_by_the_figure_of_before_is_another_defect(world):
    world.change("0.70")
    # The writer reads 0.70 and writes the figure it knew: told once, it takes the policy's.
    world.ask("told", lambda _text, n: "0.50" if n == 1 else "0.70")
    assert world.model.wrote == ["0.50", "0.70"]
    assert "held" in world.followed("told").used

    # Insisting, its answer is told from one read with a policy of before: the words given
    # are those of now, and the calculation is what does not hold to them.
    world.ask("insists", lambda *_: "0.50")
    item = world.followed("insists")
    assert not item.changed and item.given
    assert (item.lost, item.why) == ("calculation", ["number"])
