from test_query_semantics import snapshot

from core.query.observation_order import writer_system
from core.query.told_parts import told_with


def test_recency_guidance_follows_the_confirmed_definition():
    knowledge = snapshot([])
    prompt = "Write the query."
    with told_with(
        [{"term": "measurement", "meaning": "Use the most recent sensor reading for each vehicle."}]
    ):
        system = writer_system(prompt, "Tighten the thresholds.", knowledge)
        assert "before applying thresholds" in system
        assert "ordering the person specified" in system
    assert writer_system(prompt, "List the latest three calendar months.", knowledge) == prompt

    assert (
        writer_system(
            prompt,
            "For each position compute value. Use the single latest market volatility reading.",
            knowledge,
        )
        == prompt
    )


def test_fixed_day_difference_requires_a_reference_date_in_the_definition():
    knowledge = snapshot([])
    question = "Show the days overdue."
    assert writer_system("system", question, knowledge) == "system"
    with told_with(
        [{"term": "overdue", "meaning": "Days overdue is 2025-04-01 minus the due date."}]
    ):
        assert "signed calendar-day difference" in writer_system("system", question, knowledge)
