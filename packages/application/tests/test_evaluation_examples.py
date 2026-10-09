from datetime import UTC, datetime

import pytest

from application.knowledge.evaluation_models import EvaluationCheck, EvaluationRun, ReferenceCase
from application.knowledge.evaluation_runner import EvaluationExamples
from application.questions.verified_store import InMemoryVerifiedRepository, VerifiedQuery


def test_regressions_keep_production_examples_and_generalization_holds_out_only_its_questions():
    source = InMemoryVerifiedRepository()
    now = datetime.now(UTC)
    for id, question in [("a", "매출"), ("b", "사용자 수"), ("c", "결제 건수")]:
        source.put(
            VerifiedQuery(
                id=id,
                project_id="p",
                question=question,
                sql="SELECT 1",
                tables=[],
                engine="queryspec",
                question_id=id,
                confirmed_by="editor",
                confirmed_at=now,
                knowledge_version=1,
            )
        )
    cases = [
        ReferenceCase(
            id=id,
            project_id="p",
            title=text,
            question=text,
            created_by="editor",
            updated_at=now,
            purpose=purpose,
            checks=[EvaluationCheck(kind="status", value="answered")],
        )
        for id, text, purpose in [
            ("x", "매출", "regression"),
            ("y", "사용자 수", "generalization"),
        ]
    ]
    run = EvaluationRun(
        id="r",
        project_id="p",
        requested_by="editor",
        created_at=now,
        base_version=1,
        model_id="m",
        candidate_model_id="m",
        cases=cases,
        today=now.date(),
    )
    examples = EvaluationExamples(source, run)
    assert {q.id for q in examples.list("p")} == {"a", "c"}
    assert examples.get("p", "b") is None
    with pytest.raises(RuntimeError):
        examples.delete("p", "a")
    assert len(source.list("p")) == 3
