"""The steward as a Strands agent: the instructions and knowledge it starts from, and its
tools bound to one conversation's desk."""

from datetime import date
from typing import Any

from pydantic import ValidationError
from strands import Agent, tool
from strands.models import BedrockModel, CacheConfig, Model

from adapters.models.bedrock import drop_foreign_key
from core.knowledge.steward import (
    LookUp,
    MeasureInput,
    Proposal,
    Question,
    context_of,
    stamped,
)
from core.query.spec import Condition, Dimension, Measure, Period
from core.response_language import ResponseLanguage, response_instruction
from knoria_steward.desk import Desk

PROPOSAL_SCHEMA = {k: v for k, v in Proposal.model_json_schema().items() if k != "title"}


def tools_for(desk: Desk, source: str) -> list[Any]:
    @tool
    def look_up(kind: str, id: str) -> dict[str, Any]:
        """Read one thing in full. kind: table (database.table), metric (id), term,
        concept (name), code_list (id), code_set (id), document (id) or change (a waiting
        change set id).
        """
        return desk.look_up(LookUp(kind=kind, id=id))

    @tool
    def find_documents(query: str = "") -> dict[str, Any]:
        """The analysed documents, newest first, with their summary, the concepts they
        name and how many of their proposed changes still wait. `query` narrows to those
        whose name or summary mentions it."""
        return desk.find_documents(query)

    @tool
    def pending_changes(origin: str = "") -> dict[str, Any]:
        """Every change set waiting for review, oldest first, with its changes, origin
        (document:{id}, chat:{id}, or empty for an edit) and author. `origin` narrows to
        one origin."""
        return desk.pending_changes(origin)

    @tool
    def measure(
        measures: list[Measure],
        dimensions: list[Dimension] | None = None,
        filters: list[Condition] | None = None,
        period: Period | None = None,
    ) -> dict[str, Any]:
        """Run a measurement over the data through the query compiler: a published metric
        or an ad-hoc aggregate, optionally grouped and filtered. Rules that leave rows out
        of a table's figures apply as they do for every answer. Returns up to 20 rows."""
        check = desk.measure(
            MeasureInput(
                measures=measures,
                dimensions=dimensions or [],
                filters=filters or [],
                period=period,
            )
        )
        return check.model_dump(exclude={"label"})

    # The model sees what a change is; the input stays raw until a term is stamped as the
    # person's, then it is checked like any edit.
    @tool(inputSchema={"json": PROPOSAL_SCHEMA})
    def propose(
        summary: str,
        changes: list[dict[str, Any]] | None = None,
        applies: list[str] | None = None,
        replaces: list[str] | None = None,
    ) -> dict[str, Any]:
        """Propose, once the person agrees, what to do to the knowledge: new `changes`,
        waiting change sets to apply as they are (`applies`), and waiting change sets this
        takes the place of (`replaces`, withdrawn). For term.add leave source, added_by and
        added_at empty: they are filled in."""
        raw = {
            "summary": summary,
            "changes": changes or [],
            "applies": applies or [],
            "replaces": replaces or [],
        }
        try:
            proposal = Proposal.model_validate(stamped(raw, desk.user, source))
        except ValidationError as error:
            return {"error": str(error)[:2000]}
        return desk.propose(proposal)

    @tool
    def ask(questions: list[Question]) -> dict[str, Any]:
        """Ask the person to decide: one to three questions, each with two to four options
        (recommended first). The screen shows them as choices and always lets the person
        write their own answer, so no option asks for that. The answer comes as their next
        message; end the turn after asking."""
        return desk.ask(questions)

    return [look_up, find_documents, pending_changes, measure, propose, ask]


def steward_agent(
    desk: Desk,
    *,
    model_id: str,
    region: str,
    today: date,
    source: str,
    messages: list[dict[str, Any]],
    model: Model | None = None,
    response_language: ResponseLanguage | None = None,
) -> Agent:
    if model is None:
        drop_foreign_key()  # the Bedrock client strands makes reads the environment
    return Agent(
        # A turn is several calls (each tool's result goes back): the conversation so far
        # is cached for the next step (strategy auto), besides the knowledge's own point.
        model=model
        or BedrockModel(
            model_id=model_id,
            region_name=region,
            max_tokens=16000,
            cache_config=CacheConfig(strategy="auto"),
        ),
        system_prompt=[
            *context_of(desk.snapshot, today, response_language),
            *([{"text": response_instruction(response_language)}] if response_language else []),
        ],
        tools=tools_for(desk, source),
        messages=messages,
        callback_handler=None,
    )
