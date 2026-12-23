"""An evaluation that leaves a part of the ontology's use out: what each part takes away,
nothing else, and a fingerprint of its own (application/knowledge/ablation.py)."""

from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from adapters.execution.evaluations import execution_config
from application.knowledge.ablation import ablated
from core.knowledge.model import Concept, ConceptBinding, KnowledgeSnapshot


@dataclass
class Runner:
    graph_rules: Any = "rules"
    named_rules: Any = "named"
    definitions: Any = "definitions"
    knowledge_search: Any = "search"
    request_index: Any = "index"
    evidence: Any = "evidence"


def snapshot() -> KnowledgeSnapshot:
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        metrics=[],
        concepts=[
            Concept(
                name="jme_license",
                label="JME 라이선스",
                bindings=[ConceptBinding(table="t", columns=["id"])],
                broader=["license"],
            ),
            Concept(name="license", label="라이선스", bindings=[]),
        ],
    )
    known._document_definitions = [SimpleNamespace(word="프리미엄")]
    return known


def test_nothing_left_out_is_the_runner_and_knowledge_as_they_are():
    runner, known = Runner(), snapshot()
    assert ablated(runner, known, []) == (runner, known)


def test_each_part_takes_its_own_away_and_nothing_else():
    runner, known = ablated(Runner(), snapshot(), ["documents"])
    assert (runner.graph_rules, runner.named_rules, runner.definitions) == (None, None, None)
    assert known._document_definitions == []
    # The answer's evidence stays: it changes no figure.
    assert runner.evidence == "evidence" and runner.knowledge_search == "search"
    assert [c.broader for c in known.concepts] == [["license"], []]

    runner, known = ablated(Runner(), snapshot(), ["hierarchy"])
    assert [c.broader for c in known.concepts] == [[], []]
    assert runner.graph_rules == "rules" and len(known._document_definitions) == 1

    runner, known = ablated(Runner(), snapshot(), ["knowledge_search"])
    assert (runner.knowledge_search, runner.request_index) == (None, None)
    assert runner.graph_rules == "rules" and known.concepts[0].broader == ["license"]


def test_the_whole_knowledge_is_not_changed_by_a_run_leaving_parts_out():
    known = snapshot()
    ablated(Runner(), known, ["documents", "hierarchy"])
    assert known.concepts[0].broader == ["license"]
    assert len(known._document_definitions) == 1


def test_a_run_leaving_parts_out_has_a_fingerprint_of_its_own():
    runner = SimpleNamespace(
        spec_engine="plan", split_questions=True, direct=True, review=True, translate=None,
        evidence=None,
    )  # fmt: skip
    settings = SimpleNamespace(
        commit="c", ontop_function_name="", scope_engine=True, question_scan_limit_bytes=1,
        graph_reader_function_name="g",
    )  # fmt: skip
    plain = execution_config(runner, settings, "engine", "p" * 64)
    assert execution_config(runner, settings, "engine", "p" * 64, []) == plain
    left = execution_config(runner, settings, "engine", "p" * 64, ["hierarchy", "documents"])
    assert left[0] != plain[0] and left[1]["ablate"] == "documents,hierarchy"
    again = execution_config(runner, settings, "engine", "p" * 64, ["documents", "hierarchy"])
    assert again[0] == left[0]


def test_only_the_named_parts_can_be_left_out():
    from knoria_api.evaluations import StartEvaluation

    assert StartEvaluation(case_ids=["c"], ablate=["documents"]).ablate == ["documents"]
    with pytest.raises(ValidationError):
        StartEvaluation(case_ids=["c"], ablate=["everything"])


def test_an_ablated_case_is_served_to_the_agent_s_tools_a_stored_one_is_not():
    """2026-12-01 review: with the hierarchy left out, the agent's tool lookups still read the
    stored version's broader concepts (served only for a candidate's changes)."""
    from application.knowledge.evaluation_runner import CaseRunner
    from application.questions.question_runner import QuestionRunner

    runner = QuestionRunner.__new__(QuestionRunner)
    for f in __import__("dataclasses").fields(QuestionRunner):
        if f.init:
            setattr(runner, f.name, None)
    runner.membership_writes = False
    _, known = ablated(Runner(), snapshot(), ["hierarchy"])
    pins = object()
    plain = CaseRunner.of(runner, known, pins, changed=False)
    assert (plain.case_changed, plain.case_served) == (False, False)
    left_out = CaseRunner.of(runner, known, pins, changed=False, served=True)
    # Evidence stays (the documents describe the stored knowledge); the tools read the case's.
    assert (left_out.case_changed, left_out.case_served) == (False, True)
    assert [c.broader for c in left_out.case_snapshot.concepts] == [[], []]
