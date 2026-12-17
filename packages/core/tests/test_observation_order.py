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


def test_quartile_numbering_is_independent_of_display_order():
    knowledge = snapshot([])
    question = "Show the ten largest totals."
    assert writer_system("system", question, knowledge) == "system"
    with told_with(
        [{"term": "ranking", "meaning": "Include the score quartile for each account."}]
    ):
        prompt = writer_system("system", question, knowledge)
        assert "Q4 for the highest" in prompt
        assert "explicit bucket numbering" in prompt


def test_rate_scale_uses_an_explicit_unit_endpoint():
    knowledge = snapshot([])
    question = "Which positions have the highest score?"
    for endpoint, expected in [
        ("1.", True),
        ("1.0.", True),
        ("1 percent.", False),
        ("1%.", False),
        ("100.", False),
    ]:
        definition = (
            "Score is the amount divided by (1 - rate). It is undefined when the rate is "
            + endpoint
        )
        with told_with([{"term": "score", "meaning": definition}]):
            assert ("scale established" in writer_system("system", question, knowledge)) == expected


def test_before_after_means_preserve_requested_cohort_on_follow_up():
    knowledge = snapshot([])
    definition = "Show average score before and after treatment and average change."
    with told_with([{"term": "analysis", "meaning": definition}]):
        prompt = writer_system("system", "Group the same analysis by clinic.", knowledge)
        assert "each endpoint over its observed values" in prompt
        assert "matched cases for all measures" in prompt
    assert writer_system("system", "Show change in average revenue.", knowledge) == "system"


def test_grouping_by_name_honors_the_requested_group_keys():
    knowledge = snapshot([])
    question = "For the qualifying records, group by venue name and show the count."
    guidance = writer_system("system", question, knowledge)
    assert "combines records with the same name" in guidance
    assert "includes the ID in the grouping" in guidance
    assert writer_system("system", "Group by venue ID and display its name.", knowledge) == "system"


def test_grand_total_order_follows_the_confirmed_sort_request():
    knowledge = snapshot([])
    question = "Compare the regions and add a grand total row."
    assert writer_system("system", question, knowledge) == "system"
    with told_with(
        [
            {
                "term": "report",
                "meaning": "Include a grand total. Sort by average cost, highest first.",
            }
        ]
    ):
        guidance = writer_system("system", "Regroup by district.", knowledge)
        assert "sort the full result including its grand total" in guidance
        assert "such as a footer or the last row" in guidance
    assert writer_system("system", "List the highest totals first.", knowledge) == "system"


def test_signed_total_guidance_requires_a_negative_total_and_magnitude():
    knowledge = snapshot([])
    question = "Show realized amounts by account."
    with told_with(
        [
            {
                "term": "ratio",
                "meaning": "Divide gains by the absolute value of the total negative amounts.",
            }
        ]
    ):
        guidance = writer_system("system", question, knowledge)
        assert "Display that signed total" in guidance
        assert "explicitly requests the magnitude" in guidance
    assert (
        writer_system("system", "Show the absolute value of the variance.", knowledge) == "system"
    )
    assert writer_system("system", "Show the sum of negative amounts.", knowledge) == "system"


def test_direct_median_guidance_preserves_explicit_estimates_and_other_queries():
    from core.query.direct import system_for

    knowledge = snapshot([])
    normal = system_for(knowledge)
    assert system_for(knowledge, "What is the average reading?") == normal
    assert "A median or percentile is approx_percentile" in normal
    for question in ("Report the median.", "중앙값을 보여 줘", "中央値を集計"):
        prompt = system_for(knowledge, question)
        assert "average of the two middle values" in prompt
        assert "explicitly approximate median" in prompt
        assert "A median or percentile is approx_percentile" not in prompt


def test_score_threshold_uses_a_related_index_in_the_visible_catalog():
    from test_query_semantics import column, table

    sensor = table("db.sensor", [column("temperature_stability_index", "double", "measure")])
    finance = table("db.market", [column("market_price_index", "double", "measure")])
    words = [{"term": "eligible", "meaning": "Require a Temperature Stability Score above 0.9."}]
    with told_with(words):
        assert "similar label" in writer_system(
            "system", "List eligible sensors.", snapshot([sensor])
        )
        assert writer_system("system", "List eligible sensors.", snapshot([finance])) == "system"
    assert writer_system("system", "List all sensors.", snapshot([sensor])) == "system"


def test_stated_difference_requires_a_matching_stored_metric():
    from test_query_semantics import column, table

    balances = snapshot([table("db.balances", [column("net_amount", "double", "measure")])])
    with told_with([{"term": "report", "meaning": "Show net amount (gross minus fees)."}]):
        assert "stated operands" in writer_system("system", "Show balances.", balances)
        assert writer_system("system", "Show balances.", snapshot([])) == "system"
    with told_with([{"term": "report", "meaning": "Show net amount as recorded."}]):
        assert writer_system("system", "Show balances.", balances) == "system"


def test_current_precision_request_in_a_ranked_report():
    known = snapshot([])
    question = "Order the devices by efficiency."
    with told_with(
        [
            {
                "term": "efficiency",
                "meaning": "Efficiency is output divided by input. Round it to two decimals.",
            }
        ]
    ):
        prompt = writer_system("system", question, known)
        assert "include the rounded measure" in prompt
        assert "Respect a request to hide it" in prompt
        assert writer_system("system", "Count the devices.", known) == "system"
        assert writer_system("system", "Sort by rank.", known) == "system"
    assert writer_system("system", question, known) == "system"


def test_related_display_name_follows_the_requested_table_and_verified_role():
    from datetime import UTC, datetime

    from test_query_semantics import column, join, table

    from core.query.join_contract import JoinVerification, signature

    subjects = table("d.shipments", [column("department_ref", "string", "identifier")])
    parent = table(
        "d.departments",
        [
            column("id", "string", "identifier"),
            column(
                "caption",
                "string",
                "attribute",
                description="A descriptive name of the department.",
            ),
        ],
    )
    edge = join(subjects.id, parent.id, ("department_ref", "id"))
    proof = JoinVerification(
        project_id="p",
        source_id="s",
        signature=signature(edge.pairs, []),
        measured_at=datetime.now(UTC),
        child_sampled=False,
        parent_complete=True,
    )
    edge = edge.model_copy(update={"verification": proof, "parent_unique": True})
    known = snapshot([subjects, parent], [edge])
    requested = "List shipments and their details."
    assert "d.departments.caption" in writer_system("system", requested, known)
    assert writer_system("system", "List shipment patterns and their details.", known) == "system"
    assert writer_system("system", "List shipments by ID.", known) == "system"
    from core.query.previous_answer import UnansweredRequest, following

    with following(None, unanswered=UnansweredRequest(requested, ())):
        assert "d.departments.caption" in writer_system("system", "Also show shipping cost.", known)
        assert writer_system("system", "Start over and count invoices.", known) == "system"
        known._scoped = True
        assert writer_system("system", "Also show shipping cost.", known) == "system"
    assert writer_system("system", requested, known) == "system"


def test_named_score_display_precision_in_a_grouped_ranking():
    known = snapshot([])
    with told_with([{"term": "safety", "meaning": "Round the safety score to 2 decimals."}]):
        guide = writer_system("system", "Rank by safety score within each zone.", known)
        assert "full calculated score" in guide
        assert "rank by that rounded score" in guide
        assert writer_system("system", "Rank by weight within each zone.", known) == "system"
        assert writer_system("system", "Show the safety score.", known) == "system"


def test_years_since_installation_distinguishes_anniversaries_and_elapsed_days():
    known = snapshot([])
    guide = writer_system("system", "Show years since installation for each device.", known)
    assert "completed service anniversaries or fractional elapsed years" in guide
    assert writer_system("system", "Show installations by year.", known) == "system"


def test_measure_related_details_can_require_an_output_clarification():
    known = snapshot([])
    question = "List posting frequency-related details for each account."
    assert "confirm which fields to return" in writer_system("system", question, known)
    assert writer_system("system", "Show posting frequency for each account.", known) == "system"


def test_classification_framework_with_a_score_checks_both_definitions():
    known = snapshot([])
    guidance = writer_system("system", "Apply our classification framework and rank sites.", known)
    assert "category labels and their assignment rules" in guidance
    assert "Use definitions the person has already supplied" in guidance
    assert writer_system("system", "Rank the sites by area.", known) == "system"


def test_ranked_subjects_joined_into_a_string_use_the_inner_ranking():
    known = snapshot([])
    ask = "List the top 4 stores by average sales, joined into a single comma-separated string."
    assert "inside the list aggregate" in writer_system("base", ask, known)
    separate = "List each store and its tags joined into one string. Show the top 4 stores."
    assert writer_system("base", separate, known) == "base"


def test_request_for_route_output_distinguishes_a_path_from_its_endpoint_columns():
    known = snapshot([])
    asked = writer_system("base", "List the shipment route for each order.", known)
    assert "endpoint order and separator" in asked
    assert "separate columns" in asked
    assert writer_system("base", "Filter by shipment route. List the order IDs.", known) == "base"


def test_discrete_age_groups_require_a_yearly_grouping_request():
    known = snapshot([])
    with told_with([{"term": "age", "meaning": "Groups by panel age in whole years."}]):
        assert "numeric count of anniversaries" in writer_system("base", "Compare panels.", known)
    assert writer_system("base", "Group by region and show fractional age.", known) == "base"
    assert writer_system("base", "Show age in whole years for one item.", known) == "base"


def test_cited_unambiguous_route_format_already_answers_the_format_question():
    from core.knowledge.document_definitions import DocumentDefinition

    known = snapshot([])
    definition = DocumentDefinition(
        word="Shipment route",
        meaning="Use 'sender -> receiver'.",
        document_id="guide",
        document_name="Guide",
        citations=["guide:1"],
    )
    question = "List the shipment route as a single string."
    known._document_definitions = [definition]
    assert writer_system("base", question, known) == "base"
    known._document_definitions.append(
        definition.model_copy(update={"meaning": "Use 'receiver -> sender'."})
    )
    assert "endpoint order and separator" in writer_system("base", question, known)
