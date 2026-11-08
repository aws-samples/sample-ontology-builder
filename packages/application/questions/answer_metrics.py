"""How each question's run ended, as metrics of our own (emf.py), for the alarms on the
share that failed and on how long an answer takes (packages/infra monitoring.ts): one
line a run, by the model it was answered with and in all.

A question that failed (no path could answer it, or its run raised) is counted Failed;
one that raised, Crashed besides. A run that ended asking which relationship a
calculation should follow is counted RelationshipAsked; a reply that picked one of those
relationships, RelationshipChosen (relationship_chosen): together, how often explicit
relationship choice reaches people and how often they answer it.

A question read past its deadline never ends its run (the worker's Lambda timed out): it
is counted by the function's own errors, not here."""

from application.questions.emf import say

DIMENSIONS = ((), ("Model",))


def finished(
    status: str, *, crashed: bool, ms: int, model_id: str, relationship_asked: bool = False
) -> None:
    """A question's run ended `status` after `ms` from its start, answered with `model_id`;
    `crashed`: the run raised (it is kept failed); `relationship_asked`: it ended asking
    which relationship to follow."""
    say(
        {
            "Questions": 1,
            "Failed": int(status == "failed"),
            "Crashed": int(crashed),
            "RelationshipAsked": int(relationship_asked),
            "AnswerMs": ms,
        },
        {"AnswerMs": "Milliseconds"},
        DIMENSIONS,
        {"Model": model_id or "unknown"},
    )


def relationship_chosen() -> None:
    """A reply picked one of the relationships a question asked back about."""
    say({"RelationshipChosen": 1}, {}, ((),), {})


def ontop_projection_unread() -> None:
    """One Ontop attempt could not preserve its projection/order contract.

    Count attempts, including a later successful fallback, without putting SQL,
    a refusal's dynamic detail, or any customer identifier into metric dimensions.
    """
    say({"OntopProjectionUnread": 1}, {}, ((),), {})
