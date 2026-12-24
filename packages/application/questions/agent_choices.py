"""The agent's own clarification: options grounded in what its turn read, and the word a
person's answer to one teaches.

A data question asks back through the engine (Clarification, reply). The agent asks back
itself only about what is not a calculation (what a word means, which document): its
`clarify` call names, per option, the metric, term, concept or document it stands for, as
one of this turn's tool results gave it. An id no result gave is refused, so no option is
invented. The ids stay on the turn (AgentTurn.choices); the person reads labels.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from application.questions.agent_models import ChoiceGround, ClarifyInput
from application.questions.agent_words import tool_results
from application.questions.question_intake import ClarificationReply
from core.knowledge.model import TermKnowledge, TermRef
from core.knowledge.wording import as_read
from core.query.spec import Clarification


def _ground(key: str, value: dict[str, Any], out: dict[str, ChoiceGround]) -> None:
    """What `value`, found under `key` of a tool result, is a reference to, if anything."""
    if isinstance(value.get("id"), str) and "definition_tool" in value:  # list_metrics
        out.setdefault(
            value["id"],
            ChoiceGround(ref=value["id"], kind="metric", table=str(value.get("table") or "")),
        )
    elif key == "definition" and isinstance(value.get("id"), str):  # get_metric
        out[value["id"]] = ChoiceGround(
            ref=value["id"],
            kind="metric",
            table=str(value.get("table") or ""),
            column=str(value.get("target_column") or ""),
        )
    elif isinstance(value.get("term"), str) and "meaning" in value:  # a learned term
        out.setdefault(value["term"], ChoiceGround(ref=value["term"], kind="term"))
    elif key == "concepts" and isinstance(value.get("name"), str):  # describe_knowledge
        out.setdefault(value["name"], ChoiceGround(ref=value["name"], kind="concept"))
    elif isinstance(value.get("id"), str) and "media_type" in value:  # a document
        out.setdefault(value["id"], ChoiceGround(ref=value["id"], kind="document"))
    if isinstance(value.get("document_id"), str):  # a search hit or document assertion
        out.setdefault(
            value["document_id"], ChoiceGround(ref=value["document_id"], kind="document")
        )


def _walk(value: Any, key: str, out: dict[str, ChoiceGround]) -> None:
    if key == "kept_refs" and isinstance(value, list):
        # A compacted result's references (agent_context.compacted), as they were read.
        for item in value:
            if isinstance(item, dict):
                try:
                    kept = ChoiceGround.model_validate(item)
                except ValidationError:
                    continue
                out.setdefault(kept.ref, kept)
        return
    if isinstance(value, dict):
        _ground(key, value, out)
        for inner, item in value.items():
            _walk(item, str(inner), out)
    elif isinstance(value, list):
        for item in value:
            _walk(item, key, out)


def grounds_of(result: Any) -> dict[str, ChoiceGround]:
    """The metrics, terms, concepts and documents one tool result names, by id."""
    found: dict[str, ChoiceGround] = {}
    _walk(result, "", found)
    return found


def grounds(messages: Iterable[dict[str, Any]]) -> dict[str, ChoiceGround]:
    """The metrics, terms, concepts and documents the turn's tool results named, by id."""
    found: dict[str, ChoiceGround] = {}
    for result in tool_results(messages):
        _walk(result, "", found)
    return found


def asked_back(
    arguments: dict[str, Any],
    messages: Iterable[dict[str, Any]],
    given: Iterable[str],
) -> tuple[Clarification, list[ChoiceGround]] | str:
    """The clarification a `clarify` call asks, with what each option stands for; or why
    it may not be asked (said to the model, which may call it again). `given`: what the agent
    had read of the documents in its conversation and in the knowledge it reads
    (QuestionRunner.read_by), beside those its tools' results name."""
    try:
        asked = ClarifyInput.model_validate(arguments)
    except ValidationError:
        return "clarify의 인자가 형식에 맞지 않습니다."
    labels = [o.label.strip().casefold() for o in asked.options]
    if len(set(labels)) != len(labels):
        return "선택지의 라벨이 서로 달라야 합니다."
    read = grounds(messages)
    unknown = [o.ref for o in asked.options if o.ref not in read]
    if unknown:
        return (
            "선택지의 ref는 이번 턴의 도구 결과가 준 지표·용어·개념·문서 ID여야 합니다. "
            "근거를 찾지 못한 ref: " + ", ".join(unknown[:6])
        )
    chosen = [read[o.ref] for o in asked.options]
    # Its words are the agent's, of all it had read, whatever its options stand for.
    named = [f"document:{ground.ref}" for ground in read.values() if ground.kind == "document"]
    documents = [s.removeprefix("document:") for s in as_read([*named, *given])]
    return asked.clarification().model_copy(update={"documents": documents}), chosen


def taught_term(
    clarification: Clarification,
    choices: list[ChoiceGround],
    reply: ClarificationReply,
    *,
    source: str,
    added_by: str,
) -> TermKnowledge | None:
    """The word an answer to the agent's own term clarification teaches: the option's
    meaning (refers: the metric's table and column it stands for), or the person's own
    words. A choice of document or item teaches no word (None)."""
    if clarification.kind != "term":
        return None
    if reply.option is not None:
        option = clarification.options[reply.option]
        ground = choices[reply.option] if reply.option < len(choices) else None
        meaning = f"{option.label}: {option.meaning or option.description}"
        refers = (
            [TermRef(table=ground.table, column=ground.column or None)]
            if ground is not None and ground.kind == "metric" and ground.table
            else []
        )
    elif reply.text:
        meaning, refers = reply.text, []
    else:
        return None
    return TermKnowledge(
        term=clarification.term,
        meaning=meaning[:1000],
        refers=refers,
        source=source,
        added_by=added_by,
        added_at=datetime.now(UTC),
        documents=clarification.documents_shown(),
    )
