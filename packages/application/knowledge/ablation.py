"""What an evaluation leaves out of the product to measure what it is worth: the same cases,
the same code and prompts, with one part of the ontology's use taken away (2026-11-30
review: "그래서 성능이 좋다" needs each part's own share, not a bundle of changes).

- documents: the documents' rules about a question's tables read off the graph before it
  is written (graph_rules), the rules of a document the question names (named_rules), and
  the documents' definitions (terms of the question, code labels, route rules, definition
  choices). What the answer cites after it is computed (evidence) stays: it changes no
  figure.
- hierarchy: every broader concept (rdfs:subClassOf) a concept or a defined concept is a
  kind of, so no question reads a concept's narrower ones or its ancestors' rules.
- knowledge_search: the knowledge index a question searches for its items beside its
  approved names (concept and meaning seeds).

Only an evaluation run names them (EvaluationRun.ablate); a person's question never does.
The run's fingerprint holds them, so a run is never resumed, compared or read as another
with fewer or other parts left out.
"""

from dataclasses import replace
from typing import TYPE_CHECKING, Literal

from core.knowledge.model import KnowledgeSnapshot

if TYPE_CHECKING:
    from application.questions.question_runner import QuestionRunner

Ablation = Literal["documents", "hierarchy", "knowledge_search"]


def ablated(
    runner: QuestionRunner, snapshot: KnowledgeSnapshot, ablate: list[Ablation] | tuple[()]
) -> tuple[QuestionRunner, KnowledgeSnapshot]:
    """`runner` and `snapshot` with the parts `ablate` names left out."""
    if not ablate:
        return runner, snapshot
    if "documents" in ablate:
        runner = replace(runner, graph_rules=None, named_rules=None, definitions=None)
        snapshot = snapshot.model_copy()
        snapshot._document_definitions = []
    if "hierarchy" in ablate:
        snapshot = snapshot.model_copy(
            update={
                "concepts": [
                    c.model_copy(update={"broader": []}) if c.broader else c
                    for c in snapshot.concepts
                ],
                "terms": [
                    t.model_copy(
                        update={"structure": t.structure.model_copy(update={"broader": []})}
                    )
                    if t.structure is not None and t.structure.broader
                    else t
                    for t in snapshot.terms
                ],
            }
        )
    if "knowledge_search" in ablate:
        runner = replace(runner, knowledge_search=None, request_index=None)
    return runner, snapshot
