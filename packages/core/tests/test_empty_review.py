import pytest

from core.query.review import review


@pytest.mark.parametrize(
    ("stop", "name", "value", "accepted"),
    [
        ("tool_use", "record_review", {"answers": True}, True),
        ("tool_use", "record_review", {"answers": True, "problem": "Extra filter"}, False),
        ("tool_use", "record_review", {"answers": False, "problem": "Extra filter"}, False),
        ("tool_use", "record_review", {"answers": False}, False),
        ("tool_use", "record_review", {"answers": "unknown"}, False),
        ("tool_use", "other", {"answers": True}, False),
        ("max_tokens", "record_review", {"answers": True}, False),
        ("end_turn", "", {}, False),
        ("timeout", "", {}, False),
    ],
)
def test_confirming_absence_requires_an_explicit_complete_review(stop, name, value, accepted):
    class Client:
        def converse(self, **request):
            if stop == "timeout":
                raise TimeoutError
            blocks = [{"toolUse": {"name": name, "input": value}}] if name else []
            return {"stopReason": stop, "output": {"message": {"content": blocks}}}

    verdict, _ = review(
        "List the matching orders.",
        {},
        "SELECT id FROM orders WHERE amount > 0",
        [],
        ["id"],
        [],
        client=Client(),
        model_id="fixture",
        require_confirmation=True,
    )
    assert verdict.answers is accepted
