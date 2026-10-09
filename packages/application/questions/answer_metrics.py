"""How each question's run ended, as metrics of our own (emf.py), for the alarms on the
share that failed and on how long an answer takes (packages/infra monitoring.ts): one
line a run, by the model it was answered with and in all.

A question that failed (no path could answer it, or its run raised) is counted Failed;
one that raised, Crashed besides. A question read past its deadline never ends its run
(the worker's Lambda timed out): it is counted by the function's own errors, not here."""

from application.questions.emf import say

DIMENSIONS = ((), ("Model",))


def finished(status: str, *, crashed: bool, ms: int, model_id: str) -> None:
    """A question's run ended `status` after `ms` from its start, answered with `model_id`;
    `crashed`: the run raised (it is kept failed)."""
    say(
        {
            "Questions": 1,
            "Failed": int(status == "failed"),
            "Crashed": int(crashed),
            "AnswerMs": ms,
        },
        {"AnswerMs": "Milliseconds"},
        DIMENSIONS,
        {"Model": model_id or "unknown"},
    )
