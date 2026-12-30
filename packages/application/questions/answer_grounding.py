"""Answer sections whose basis is derived from host-observed references."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from application.questions.agent_words import handed, tool_results
from application.questions.question_store import Question


class AnswerPiece(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(
        min_length=1,
        max_length=6000,
        description="The paragraph itself; the host adds basis and approval labels.",
    )
    references: list[str] = Field(min_length=1, max_length=20)


# Whether the person asks for a procedure, as the model that read the question says it when
# it finishes its answer (begin_answer, compose_answer): such an answer's coverage of the
# steps asked is checked (adapters/models/answer_coverage.needed), never decided by words.
PROCEDURE_ASKED = (
    "true when the person asks how to do something: the steps of a procedure, their order, "
    "its prerequisites or preparation. Levels or tiers that are called steps (approval steps "
    "by amount) and a breakdown by a method are not procedures"
)


class GroundedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sections: list[AnswerPiece] = Field(min_length=1, max_length=12)
    procedure_asked: bool = Field(default=False, description=PROCEDURE_ASKED)


class AnswerSection(BaseModel):
    text: str
    kinds: list[Literal["source", "project", "calculation"]]
    references: list[dict]


# Why a section of a composed answer is refused, as its writer is told.
UNREAD = "Read the evidence before citing its exact returned reference ID"
MIXED = "Separate source claims, project definitions and calculations into their own sections"
BUDGET = 16_000


def references(turn, *, earlier: bool = True) -> dict[str, dict]:
    """What a section of the turn's answer may cite, by the ID it is cited by. `earlier`:
    with the earlier turns' data results it was given (earlier_read); without them, what
    the turn itself read."""
    found = {id: {"id": id, **value} for id, value in turn.graph_references.items()}
    for value in found.values():
        if value["kind"] == "source":
            value["sources"] = [
                {"document_id": id, **turn.source_revisions[id]}
                for id in value.get("documents", [])
                if id in turn.source_revisions
            ]
    found.update(
        {
            id: {
                "id": id,
                "kind": "source",
                "document_id": id,
                "analysis_version": pin.get("analysis_version"),
            }
            for id, pin in turn.source_revisions.items()
        }
    )
    for call in turn.calls:
        question_id, version = call.question_id, turn.knowledge_version
        if not question_id and call.name == "get_question":
            again = call.arguments.get("question_id", "")
            if again in turn.question_ids:
                question_id = again
            elif again in turn.earlier_results:
                # An earlier turn's result keeps the version it was computed on.
                question_id, version = again, turn.earlier_results[again]
        if question_id and call.status == "completed":
            found[question_id] = {
                "id": question_id,
                "kind": "calculation",
                "knowledge_version": version,
            }
    for part in parts_read(turn):
        found.setdefault(
            part,
            {"id": part, "kind": "calculation", "knowledge_version": turn.knowledge_version},
        )
    for id, version in earlier_read(turn).items() if earlier else ():
        found.setdefault(id, {"id": id, "kind": "calculation", "knowledge_version": version})
    return found


def earlier_read(turn) -> dict[str, int | None]:
    """The earlier turns' data results this one was given with the conversation
    (agent_run.results_of: as this person may see them), by ID, each with the version it was
    computed on. The agent is told to read one there, or whole with get_question, and until
    2026-12-31 only one read again could be cited: of nine follow-ups composed in the
    conversations kept, three cited a result they had been given, were refused, read it again
    and wrote the same answer. One given by its ID alone, for want of room, has not been
    read."""
    versions = getattr(turn, "earlier_results", None) or {}
    return {
        result["question_id"]: versions[result["question_id"]]
        for told in (handed(turn.messages) if versions else ())
        for previous in told.get("earlier_conversation") or []
        for result in previous.get("results") or []
        if result.get("question_id") in versions
        and set(result) - {"question_id", "definitions_changed_since"}
    }


def parts_read(turn) -> list[str]:
    """The parts of a split data question whose own results came with it. Each is a result
    this turn read as get_question would have given it, so a section may cite it by its ID
    at once. Until 2026-12-23 only the question asked could be cited: five of the six split
    turns kept had their answer refused, read each part again and wrote the same answer. A
    part listed without its result has not been read, and one that failed or was stopped has
    none: a calculation asked alone is no basis either then (references)."""
    messages = getattr(turn, "messages", None) or []
    results = [r for r in tool_results(messages) if isinstance(r, dict)]
    parts = [p for r in results for p in r.get("part_results") or [] if isinstance(p, dict)]
    return [
        str(part["question_id"])
        for part in parts
        if part.get("question_id") in turn.question_ids
        and part.get("status") not in {None, "running", "failed", "cancelled"}
    ]


def quoted_by_results(turn) -> dict[str, int]:
    """The documents this turn's data results name as their evidence, each with the segment
    of the passage quoted first."""
    asked = {*turn.question_ids, *turn.earlier_results}
    found: dict[str, int] = {}

    def read(result: Any) -> None:
        if not isinstance(result, dict):
            return
        if result.get("question_id") in asked:
            for quoted in result.get("evidence") or []:
                document = quoted.get("document_id") if isinstance(quoted, dict) else None
                if isinstance(document, str) and type(quoted.get("segment")) is int:
                    found.setdefault(document, quoted["segment"])
        for part in result.get("part_results") or []:
            read(part)

    for result in tool_results(turn.messages):
        read(result)
    return found


def standing(turn, body: dict) -> tuple[list[AnswerSection], list[str]]:
    """The sections of a composed answer whose basis holds, and what is wrong with the
    others: every one of them, by its place and what it cites. Told the first alone and not
    where, a writer put it right and was refused again for the next (2026-12-31: one answer
    of seven sections had three wrong)."""
    draft = GroundedAnswer.model_validate(body)
    known = references(turn)
    sections, unread, mixed = [], [], []
    for number, piece in enumerate(draft.sections, 1):
        cited = list(dict.fromkeys(piece.references))
        proofs = [known[ref] for ref in cited if ref in known]
        kinds = sorted({p["kind"] for p in proofs})
        if missing := [ref[:120] for ref in cited if ref not in known]:
            unread.append(f"section {number} cites {', '.join(missing)}")
        if len(kinds) > 1:
            each = ", ".join(f"{p['id']} ({p['kind']})" for p in proofs)
            mixed.append(f"section {number} cites {each}")
        if not missing and len(kinds) == 1:
            sections.append(AnswerSection(text=piece.text, references=proofs, kinds=kinds))
    wrong = [f"{why}: {'; '.join(at)}" for why, at in ((UNREAD, unread), (MIXED, mixed)) if at]
    return sections, wrong


def resolve(turn, body: dict) -> list[AnswerSection]:
    sections, wrong = standing(turn, body)
    if wrong:
        raise ValueError(". ".join(wrong))
    if sum(len(s.text) for s in sections) > BUDGET:
        raise ValueError("Answer exceeds its display budget")
    return sections


def left_to_read(turn, body: dict) -> bool:
    """Whether a refused answer cites what the turn was told of and has not read: that can
    be read before it is written again. An ID found nowhere in what it was given was made
    up, and there is nothing to read for it."""
    known = references(turn)
    try:
        draft = GroundedAnswer.model_validate(body)
    except ValueError:
        return False
    missing = {ref for piece in draft.sections for ref in piece.references} - set(known)
    told = (
        [str(m.get("content")) for m in turn.messages if m.get("role") == "user"] if missing else []
    )
    refused = f"{UNREAD}: "
    return any(ref in words for ref in missing for words in told if refused not in words)


def rendered(sections: list[AnswerSection], language="ko") -> str:
    labels = {
        "ko": {
            "source": "자료 기준 · 미승인",
            "project": "프로젝트 기준",
            "calculation": "계산 결과",
        },
        "en": {
            "source": "Source-based · not approved",
            "project": "Project definition",
            "calculation": "Calculated result",
        },
        "ja": {
            "source": "資料に基づく · 未承認",
            "project": "プロジェクト基準",
            "calculation": "計算結果",
        },
    }.get(language or "ko")
    if not labels:
        labels = {
            "source": "Source-based · not approved",
            "project": "Project definition",
            "calculation": "Calculated result",
        }
    return "\n\n".join(
        f"**{' · '.join(labels[kind] for kind in section.kinds)}**\n{section.text}"
        for section in sections
    )


def presented_source_question(
    question: Question, user: str, turns: Any, documents: Any, access: Any
) -> Question:
    if not question.source_access_guard:
        return question
    turn = turns.get(question.project_id, question.id)
    if turn is not None and turn.user == user and turn.source_scope is not None:
        sources = documents.get_many(question.project_id, list(turn.source_revisions))
        policy = access.policy(question.project_id, user)
        if len(sources) == len(turn.source_revisions) and all(
            policy.allows(document) for document in sources
        ):
            return question.model_copy(update={"answered_within": turn.source_scope})
    return question.model_copy(update={"answer": None, "parts": [], "withheld": "source.access"})
