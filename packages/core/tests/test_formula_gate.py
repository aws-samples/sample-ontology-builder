"""The formula gate (definition_choice.uncomputed_formulas, answer._what_it_asks): a word
the question says that a document defines as a formula is answered on the QuerySpec path
only by a spec computing it, wherever the spec computes it (a measure's expression, a
filter's compared numbers or conditions, a label's or a case's condition, rows_in, the
figures an inner query hands up and those compared); a formula naming no column is
computed of the formulas its words name ("High-Risk Data Flow: RES above 0.7"), one built
on no column of the catalog when the spec says it read it (used_terms) or reads each JSON
field its words name by key, and a document's words on a column the catalog names is held
to nothing. The writer's question back about another word, its refusal and its parts are
honoured before the gate. A reading that does not compute one is sent back once, told
which and what of it, then a later path writes the SQL (2026-12-06, BIRD-Interact s2:
answerable specs computing the formula were refused "this question's calculation cannot
be expressed yet", and questions back about a ratio no document defined were never
asked). Synthetic tables; the questions and the documents' words are the benchmark's."""

from datetime import date

from test_document_formulas import CCS, SNQI, _said
from test_document_formulas import _asked as _ccs_asked
from test_query import FakeModel
from test_query_semantics import column, snapshot, table

from core.analysis.athena import QueryResult
from core.analysis.json_text import JsonField
from core.knowledge.document_definitions import for_questions, formulas
from core.knowledge.json_columns import with_field_columns
from core.query.answer import answer
from core.query.definition_choice import formula_repair, uncomputed_formulas
from core.query.spec import QuerySpec


def _held(shot, *definitions):
    """`shot` holding the documents' definitions as the question runner gives them
    (formulas read, then held for questions)."""
    shot = shot.model_copy()
    shot._document_definitions = for_questions(shot, [formulas(shot, d) for d in definitions])
    return shot


def _column(table_id, name):
    return {"column": {"table": table_id, "column": name}}


def _op(op, left, right):
    return {"op": op, "left": left, "right": right}


def _words(found):
    return [u.definition.word for u in found]


# BIRD-Interact s2 cross_db_1, the first turn: a class built on a formula, naming no column
# itself.
FLOWS = table(
    "net.flows",
    [
        column("FlowSign", "string", "identifier"),
        column("RiskAssess", "double", "measure"),
        column("CtrlEff", "double", "measure"),
        column("VolGb", "double", "measure"),
        column("DataSense", "string", "code", values=["High", "Medium", "Low", "Critical"]),
    ],
)
HIGH_RISK = _said(
    "High-Risk Data Flow",
    "A High-Risk Data Flow is a data flow where RES is greater than 0.7 and DSI is greater "
    "than 100.",
).model_copy(update={"kind": "definition"})
RES = _said(
    "Risk Exposure Score (RES)",
    "RES is the overall risk exposure, computed as RiskAssess multiplied by the inverse of "
    "CtrlEff.",
)
FLOWS_HELD = _held(snapshot([FLOWS]), HIGH_RISK, RES)
TOP_FLOWS = (
    "List the top 5 high-risk data flows, showing each flows ID, risk score, and data "
    "sensitivity. Sort by data sensitivity."
)
# The person's reply to its question back (DSI's weights, of no document): "the data volume
# in GB multiplied by a sensitivity weight. The weight is 3 if ... High, 2 if ... Medium,
# and 1 if ... Low"; any other level the lowest weight, 1.
DSI = _op(
    "*",
    _column("net.flows", "VolGb"),
    {
        "case": {
            "branches": [
                {
                    "when": {"table": "net.flows", "column": "DataSense", "op": "=", "value": v},
                    "then": {"number": n},
                }
                for v, n in (("High", 3), ("Medium", 2))
            ],
            "otherwise": {"number": 1},
        }
    },
)
RES_ABOVE = {
    "compared": {
        "expression": _op("/", _column("net.flows", "RiskAssess"), _column("net.flows", "CtrlEff")),
        "op": ">",
        "value": 0.7,
    }
}
DSI_ABOVE = {"compared": {"expression": DSI, "op": ">", "value": 100}}


def _top_flows(*filters, labels=None):
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {"table": "net.flows", "aggregation": "max", "expression": DSI, "label": "DSI"}
            ],
            "dimensions": [
                {"table": "net.flows", "column": "FlowSign", "label": "Flow ID"},
                {"table": "net.flows", "column": "RiskAssess", "label": "Risk score"},
                {"table": "net.flows", "column": "DataSense", "label": "Data sensitivity"},
                *([labels] if labels else []),
            ],
            "filters": list(filters),
            "top": {"n": 5},
            "sort": {"measure": 0},
            "used_terms": ["High-Risk Data Flow", "Risk Exposure Score (RES)"],
        }
    )


def test_a_class_naming_no_column_is_computed_of_the_formula_it_names_read_in_a_filter():
    # As written: RES read only by a filter's compared numbers, the class by none of its own.
    assert uncomputed_formulas(FLOWS_HELD, TOP_FLOWS, _top_flows(RES_ABOVE, DSI_ABOVE)) == []
    # A paraphrase says the same word: read the same.
    again = "Show the five High-Risk Data Flows with the largest DSI, each with its flow ID."
    assert uncomputed_formulas(FLOWS_HELD, again, _top_flows(RES_ABOVE, DSI_ABOVE)) == []
    # A spec holding the raw risk assessment over 0.7 computes no RES: its CtrlEff unread,
    # named, whatever the spec says it used.
    raw = {"table": "net.flows", "column": "RiskAssess", "op": ">", "value": "0.7"}
    [missing] = uncomputed_formulas(FLOWS_HELD, TOP_FLOWS, _top_flows(raw, DSI_ABOVE))
    assert missing.definition.word == "High-Risk Data Flow"
    assert missing.unread == ("net.flows.CtrlEff",)
    assert "net.flows.CtrlEff" in formula_repair([missing])
    # RES read as a label's condition is computed too.
    labelled = {
        "table": "net.flows",
        "label": "Exposure",
        "labels": {"branches": [{"when": RES_ABOVE, "label": "high"}], "otherwise": "low"},
    }
    spec = _top_flows(DSI_ABOVE, labels=labelled)
    assert uncomputed_formulas(FLOWS_HELD, TOP_FLOWS, spec) == []


def test_a_class_on_one_column_is_computed_by_a_condition_and_not_by_an_aggregate():
    accounts = table(
        "web.accounts",
        [column("AcctId", "string", "identifier"), column("PostFreq", "double", "measure")],
    )
    farm = _said(
        "Content Farm", "A Content Farm is an account whose PostFreq is above 50 posts a day."
    ).model_copy(update={"kind": "definition"})
    held = _held(snapshot([accounts]), farm)
    question = "How many accounts are Content Farms?"
    counted = {"table": "web.accounts", "aggregation": "count", "label": "n"}

    def spec(**extra):
        return QuerySpec.model_validate({"answerable": True, "measures": [counted], **extra})

    over = {"table": "web.accounts", "column": "PostFreq", "op": ">", "value": "50"}
    assert uncomputed_formulas(held, question, spec(filters=[over])) == []
    # The same condition held by the measure alone, or by rows_in's having: computed.
    within = spec(measures=[counted | {"filters": [over]}])
    assert uncomputed_formulas(held, question, within) == []
    having = {
        "table": "web.accounts",
        "having": {"aggregation": "max", "column": "PostFreq", "op": ">", "value": 50},
    }
    assert uncomputed_formulas(held, question, spec(rows_in=[having])) == []
    # An average of the column is no class of it: never answered as one.
    averaged = spec(
        measures=[
            {"table": "web.accounts", "column": "PostFreq", "aggregation": "avg", "label": "f"}
        ]
    )
    assert _words(uncomputed_formulas(held, question, averaged)) == ["Content Farm"]


def test_a_figure_an_inner_query_hands_up_and_the_outer_compares_is_computed():
    # BIRD-Interact s2 virtual_10, the first turn: the step read by the inner query, compared by the
    # outer one's label.
    fans = table(
        "club.fans",
        [column("FanId", "string", "identifier"), column("TierStep", "double", "measure")],
    )
    superfan = _said("Superfan", "A Superfan is a fan whose TierStep is 8 or more.")
    held = _held(snapshot([fans]), superfan)
    question = "Which fans are Superfans?"
    inner = {
        "measures": [{"table": "club.fans", "aggregation": "count", "label": "n"}],
        "dimensions": [
            {"table": "club.fans", "column": "FanId", "label": "fan"},
            {"table": "club.fans", "column": "TierStep", "label": "step"},
        ],
    }
    step = {"table": "over", "column": "d1", "aggregation": "max", "label": "step"}
    compared = {
        "label": "kind",
        "labels": {
            "branches": [
                {"when": {"figure": {"measure": 0, "op": ">=", "value": 8}}, "label": "Superfan"}
            ]
        },
    }

    def spec(*measures):
        return QuerySpec.model_validate(
            {
                "answerable": True,
                "over": inner,
                "dimensions": [{"table": "over", "column": "d0", "label": "fan"}],
                "measures": list(measures),
            }
        )

    assert uncomputed_formulas(held, question, spec(step, compared)) == []
    # The step shown and never compared computes no Superfan.
    assert _words(uncomputed_formulas(held, question, spec(step))) == ["Superfan"]


# BIRD-Interact s2 robot_1, the first turn: a formula in words, naming no column of the catalog.
UPKEEP = table(
    "ops.upkeep",
    [
        column("RobotId", "string", "identifier"),
        column("FaultPredScore", "double", "measure"),
        column("UpkeepDueDays", "double", "measure"),
    ],
)
RFPS = _said(
    "Recent Fault Prediction Score (RFPS)",
    "RFPS is the fault prediction score of the maintenance_and_fault record of a robot that "
    "has the minimum upkeep due days.",
)
ROBOTS = (
    "Identify robots with a high safety issue and a High Fault Risk based on their latest "
    "maintenance record. List the robot ID, Safety Incident Score, and the recent fault "
    "prediction score. Show the top results."
)


def _recent_faults(used):
    """The recorded reading: each robot's score of its record of the fewest upkeep due days
    (the person's reply: "the fault prediction score from its most recent maintenance
    record, meaning the record with the smallest upkeep due days"), kept above 0.5 (High
    Fault Risk, the person's)."""
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "over": {
                "measures": [
                    {
                        "table": "ops.upkeep",
                        "aggregation": "first",
                        "column": "FaultPredScore",
                        "by": "UpkeepDueDays",
                        "label": "Recent Fault Prediction Score",
                    }
                ],
                "dimensions": [{"table": "ops.upkeep", "column": "RobotId", "label": "Robot ID"}],
                "compare": [{"measure": 0, "op": ">", "value": 0.5}],
            },
            "measures": [{"table": "over", "column": "m0", "aggregation": "max", "label": "RFPS"}],
            "dimensions": [{"table": "over", "column": "d0", "label": "Robot ID"}],
            "used_terms": used,
        }
    )


def test_a_formula_naming_no_column_is_computed_when_the_spec_says_it_read_it():
    held = _held(snapshot([UPKEEP]), RFPS)
    assert formulas(held, RFPS).named == []
    used = ["Safety Incident Score", "High Fault Risk", "Recent Fault Prediction Score (RFPS)"]
    assert uncomputed_formulas(held, ROBOTS, _recent_faults(used)) == []
    # By any of its forms.
    assert uncomputed_formulas(held, ROBOTS, _recent_faults(["RFPS"])) == []
    # Unsaid, nothing tells it was read: not answered silently, its use asked for.
    [unsaid] = uncomputed_formulas(held, ROBOTS, _recent_faults(["High Fault Risk"]))
    assert (unsaid.definition.word, unsaid.unread) == (RFPS.word, ())
    assert "used_terms" in formula_repair([unsaid])


def test_a_class_of_a_formula_in_words_is_held_to_its_own_word():
    # BIRD-Interact s2 crypto_4, the follow-up: Margin Call Risk built on Margin
    # Utilization, both in words.
    profiles = table(
        "trade.profiles",
        [
            column("ProfileId", "string", "identifier"),
            column("InitHold", "double", "measure"),
            column("MargSum", "double", "measure"),
        ],
    )
    call = _said(
        "Margin Call Risk",
        "Margin Call Risk applies to accounts whose Margin Utilization exceeds 80%.",
    ).model_copy(update={"kind": "definition"})
    utilization = _said(
        "Margin Utilization",
        "Margin Utilization is the initial margin required divided by the margin account "
        "balance, times 100, expressed as a percentage.",
    )
    held = _held(snapshot([profiles]), call, utilization)
    question = "I also want to know margin call risk of each risk and margin record"
    usage = _op(
        "*",
        _op("/", _column("trade.profiles", "InitHold"), _column("trade.profiles", "MargSum")),
        {"number": 100},
    )

    def spec(used):
        return QuerySpec.model_validate(
            {
                "answerable": True,
                "measures": [
                    {
                        "table": "trade.profiles",
                        "aggregation": "max",
                        "expression": usage,
                        "label": "Margin usage (%)",
                    },
                    {
                        "label": "Margin call risk",
                        "labels": {
                            "branches": [
                                {
                                    "when": {"figure": {"measure": 0, "op": ">", "value": 80}},
                                    "label": "Margin Call Risk",
                                }
                            ],
                            "otherwise": "No Margin Call Risk",
                        },
                    },
                ],
                "dimensions": [
                    {"table": "trade.profiles", "column": "ProfileId", "label": "Risk profile ID"}
                ],
                "used_terms": used,
            }
        )

    assert (
        uncomputed_formulas(held, question, spec(["Margin Call Risk", "Margin Utilization"])) == []
    )
    # The word the question says is what it is held to; the one it is built on, given
    # beside it, is no word of the question.
    assert uncomputed_formulas(held, question, spec(["Margin Call Risk"])) == []
    assert _words(uncomputed_formulas(held, question, spec([]))) == ["Margin Call Risk"]


# BIRD-Interact s2 crypto_8, the first turn: the documents' words on a JSON column's
# fields, and a ratio no document defines, asked back.
PROFILE_FIELDS = [
    JsonField(path=["position", "possum"], kind="number", seen=3),
    JsonField(path=["position", "posmagn"], kind="number", seen=3),
    JsonField(path=["position", "posedge"], kind="text", seen=3, values=["Short", "Long"]),
    JsonField(path=["leverage", "levscale"], kind="number", seen=3),
    JsonField(path=["leverage", "margform"], kind="text", seen=3, values=["Isolated", "Cross"]),
]
MARGIN = table(
    "trade.margin",
    [
        column("RiskMarginId", "string", "identifier"),
        column("risk_margin_profile", "string", "attribute", json_fields=PROFILE_FIELDS),
        column("WalletSum", "double", "measure"),
    ],
)
GLOSSARY = [
    _said(
        "position",
        "In risk_margin_profile, position holds poscount (position size in base units), "
        "possum (notional value), posedge (enum PosEdge_enum: Short or Long), posmagn (enum "
        "PosMagn_enum: position leverage 1, 2, 3, 5, 10, 20, 50 or 100).",
    ),
    _said(
        "leverage",
        "The leverage group of risk_margin_profile holds margform, an enum for margin mode "
        "(Isolated, Cross), and levscale, an enum for leverage (1, 2, 3, 5, 10, 20, 50, 100).",
    ),
    _said("posedge", "posedge is an enum (PosEdge_enum) for position direction, Short or Long."),
    _said("levscale", "levscale is an enum (LevScale_enum) for leverage, 1 to 100."),
    _said(
        "posmagn",
        "posmagn is an enum of leverage multipliers 1, 2, 3, 5, 10, 20, 50 or 100; 10 means "
        "the position uses 10x leverage.",
    ),
    _said("margform", "margform is an enum (MargForm_enum) for margin mode, Isolated or Cross."),
]
LEVERAGE = (
    "To analyze the leverage for positions, please provide the risk/margin record ID, "
    "position value, position leverage multiplier, the account balance, and the resulting "
    "leverage ratio for each relevant position."
)
RATIO_ASKED = {
    "answerable": False,
    "reason": "The catalog gives no formula for the leverage ratio.",
    "clarify": {
        "kind": "term",
        "term": "resulting leverage ratio",
        "question": "How is 'resulting leverage ratio' calculated?",
        "options": [],
        "reads_as": "computed",
    },
}


def test_a_question_back_about_a_word_no_document_defines_is_asked():
    held = _held(with_field_columns(snapshot([MARGIN])), *GLOSSARY)
    asked = QuerySpec.model_validate(RATIO_ASKED)
    assert uncomputed_formulas(held, LEVERAGE, asked) == []
    found = answer(
        LEVERAGE, held, client=FakeModel(RATIO_ASKED), model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 12, 6),
    )  # fmt: skip
    assert found.status == "needs_clarification", found.fallthrough
    assert found.clarification is not None
    assert found.clarification.term == "resulting leverage ratio"


# BIRD-Interact s2 fake_2, the follow-up: a class on two fields of JSON columns, named by
# their keys.
NETWORK_FIELDS = [
    JsonField(path=["engagement_metrics", "engauth"], kind="number", seen=3),
    JsonField(
        path=["interaction_metrics", "tempinteractpat"],
        kind="text",
        seen=3,
        values=["Automated", "Organic"],
    ),
    JsonField(path=["interaction_metrics", "status"], kind="text", seen=3, values=["open"]),
]
NETWORK = table(
    "web.network",
    [
        column("NetId", "string", "identifier"),
        column("net_metrics", "string", "attribute", json_fields=NETWORK_FIELDS),
    ],
)
AUTH = "net_metrics.engagement_metrics.engauth"
PATTERN = "net_metrics.interaction_metrics.tempinteractpat"


def _network(*filters, used=()):
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "dimensions": [{"table": "web.network", "column": "NetId", "label": "Account"}],
            "records_from": {"table": "web.network"},
            "filters": list(filters),
            "used_terms": list(used),
        }
    )


def test_a_class_naming_json_fields_by_their_keys_is_computed_when_it_reads_each():
    manipulator = _said(
        "Engagement Manipulator",
        "An Engagement Manipulator is an account where engauth < 0.3 and tempinteractpat = "
        "'Automated'.",
    ).model_copy(update={"kind": "definition"})
    held = _held(with_field_columns(snapshot([NETWORK])), manipulator)
    assert formulas(held, manipulator).named == []  # no column of the catalog by name
    question = (
        "What if we tighten the engagement authenticity threshold to below 0.2 for "
        "identifying Engagement Manipulators?"
    )
    tight = {"table": "web.network", "column": AUTH, "op": "<", "value": "0.2"}
    automated = {"table": "web.network", "column": PATTERN, "op": "=", "value": "Automated"}
    # As recorded: each field its words name read by a condition, the class unsaid.
    assert uncomputed_formulas(held, question, _network(tight, automated)) == []
    # One of them alone, unsaid: not answered silently.
    [missing] = uncomputed_formulas(held, question, _network(tight))
    assert (missing.definition.word, missing.unread) == ("Engagement Manipulator", ())
    # Said, the writer's.
    assert uncomputed_formulas(held, question, _network(tight, used=[manipulator.word])) == []


def test_a_key_its_prose_says_is_never_what_a_class_is_refused_for():
    quiet = _said(
        "Quiet Account",
        "A Quiet Account is an account whose engauth is under 0.1, whatever its status.",
    ).model_copy(update={"kind": "definition"})
    held = _held(with_field_columns(snapshot([NETWORK])), quiet)
    question = "How many Quiet Accounts are there?"
    low = {"table": "web.network", "column": AUTH, "op": "<", "value": "0.1"}
    # status, a key its prose says, read by nothing: the class is held to what its writer
    # says, as one naming no field (used_terms).
    assert uncomputed_formulas(held, question, _network(low, used=[quiet.word])) == []
    assert _words(uncomputed_formulas(held, question, _network(low))) == [quiet.word]


def test_the_documents_words_on_a_column_the_catalog_names_hold_a_spec_to_nothing():
    held = _held(with_field_columns(snapshot([MARGIN])), *GLOSSARY)
    field = "risk_margin_profile.position."
    shown = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {"table": "trade.margin", "column": "WalletSum", "aggregation": "max", "label": "b"}
            ],
            "dimensions": [
                {"table": "trade.margin", "column": "RiskMarginId", "label": "id"},
                {"table": "trade.margin", "column": f"{field}possum", "label": "value"},
                {"table": "trade.margin", "column": f"{field}posmagn", "label": "multiplier"},
            ],
        }
    )
    # position and leverage are groups of the column's fields, posmagn one of them.
    assert uncomputed_formulas(held, LEVERAGE, shown) == []
    assert uncomputed_formulas(held, "Average posmagn per record?", shown) == []


def test_a_question_back_about_the_word_a_document_defines_is_not_asked():
    held = _ccs_asked(CCS, SNQI)
    asked = QuerySpec.model_validate(
        {
            "answerable": False,
            "clarify": {"kind": "term", "term": "CCS", "question": "What is CCS?", "options": []},
        }
    )
    [defined] = uncomputed_formulas(held, "Average CCS by signal?", asked)
    assert defined.asked and defined.definition.word == CCS.word
    # About another word, a threshold no document gives: the writer's, asked.
    threshold = asked.model_copy(
        update={"clarify": asked.clarify.model_copy(update={"term": "high CCS cut-off"})}
    )
    assert uncomputed_formulas(held, "Signals with a high CCS?", threshold) == []
    # Nor a refusal: its writer's, honoured as written.
    refused = QuerySpec(answerable=False, reason="no such data", refused_for="data")
    assert uncomputed_formulas(held, "Average CCS by signal?", refused) == []


def test_a_name_of_two_tables_columns_is_read_in_either():
    orders = table(
        "shop.orders",
        [column("OrderId", "string", "identifier"), column("Amount", "double", "measure"),
         column("Fee", "double", "measure")],
    )  # fmt: skip
    refunds = table(
        "shop.refunds",
        [column("RefundId", "string", "identifier"), column("Amount", "double", "measure")],
    )
    net = _said("Net Takings", "Net Takings is the Amount of an order minus its Fee.")
    held = _held(snapshot([orders, refunds]), net)
    assert {c for _, c in formulas(held, net).named} == {"Amount", "Fee"}
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "table": "shop.orders",
                    "aggregation": "sum",
                    "label": "net",
                    "expression": _op(
                        "-", _column("shop.orders", "Amount"), _column("shop.orders", "Fee")
                    ),
                }
            ],
        }
    )
    assert uncomputed_formulas(held, "Total Net Takings?", spec) == []


def test_a_time_between_two_columns_reads_both():
    """By the first of two that has a value too; from one of the two alone, it is not computed."""
    times = [column(name, "timestamp", "time") for name in ("DockTs", "LeaveTs", "RebookTs")]
    trucks = table("yard.trucks", [column("TruckId", "string", "identifier"), *times])
    stay = _said("Yard Stay", "Yard Stay is the hours from DockTs to LeaveTs of a truck.")
    held = _held(snapshot([trucks]), stay)

    def spec(start, end):
        took = {"elapsed": {"start": start, "end": end, "unit": "hour"}}
        figure = {"table": "yard.trucks", "aggregation": "avg", "label": "stay"}
        return QuerySpec.model_validate(
            {"answerable": True, "measures": [figure | {"expression": took}]}
        )

    docked, left, rebooked = (_column("yard.trucks", c.name) for c in times)
    question = "What is the average Yard Stay?"
    assert uncomputed_formulas(held, question, spec(docked, left)) == []
    either = {"first_of": [rebooked, left]}
    assert uncomputed_formulas(held, question, spec(docked, either)) == []
    [missing] = uncomputed_formulas(held, question, spec(docked, rebooked))
    assert missing.unread == ("yard.trucks.LeaveTs",)


class _Readings(FakeModel):
    """Each call answers the next spec (the last again after that)."""

    def __init__(self, *specs):
        super().__init__(specs[0])
        self.specs = list(specs)

    def converse(self, **request):
        self.spec = self.specs.pop(0) if len(self.specs) > 1 else self.specs[0]
        return super().converse(**request)


def _signals(model):
    return answer(
        "Average CCS by signal?", _ccs_asked(CCS, SNQI), client=model, model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 12, 3),
    )  # fmt: skip


MEASURE = {"table": "lab.signals", "aggregation": "avg", "label": "CCS"}
APPROXIMATED = {
    "answerable": True,
    "measures": [MEASURE | {"column": "DecodeConf"}],
}
COMPUTED = {
    "answerable": True,
    "measures": [
        MEASURE
        | {
            "expression": _op(
                "*",
                _op(
                    "*",
                    _op("-", {"number": 1}, _column("lab.signals", "FalsePosProb")),
                    _column("lab.signals", "DecodeConf"),
                ),
                _op("-", _column("lab.signals", "SnrDb"), {"number": 0.1}),
            )
        }
    ],
}


def test_a_reading_not_computing_the_formula_is_sent_back_once_told_what_it_left_out():
    model = _Readings(APPROXIMATED, COMPUTED)
    found = _signals(model)
    assert found.status == "answered" and "DecodeConf" in found.sql
    assert len(model.calls) == 2
    told = str(model.calls[1]["messages"])
    assert CCS.word in told and "lab.signals.FalsePosProb" in told
    codes = [n.code for n in found.notes]
    assert "sent_back.formula_uncomputed" in codes and "answer.retried_sent_back" in codes


def test_read_so_again_the_question_goes_to_a_later_path_coded_by_the_gate():
    model = _Readings(APPROXIMATED)
    found = _signals(model)
    assert len(model.calls) == 2
    assert found.sql == ""  # never the approximation
    [fell] = found.fallthrough
    assert (fell.kind, fell.shape, fell.code) == (
        "shape",
        "definition.formula",
        "gate.definition.formula",
    )


def test_a_formula_retry_still_asks_about_an_unsettled_word():
    """The first clarification has no table choice for a value probe to settle. A retry
    can still make its own assumption about another word of the question."""
    asked = {
        "answerable": False,
        "clarify": {"kind": "term", "term": "CCS", "question": "What is CCS?", "options": []},
    }
    assumption = {
        "term": "signal",
        "meaning": "Signal means decoding confidence.",
        "refers": [{"table": "lab.signals", "column": "DecodeConf"}],
    }
    model = _Readings(asked, COMPUTED | {"assumed_terms": [assumption]})
    found = _signals(model)
    assert "sent_back.formula_uncomputed" in [n.code for n in found.notes]
    assert found.status == "needs_clarification"
    assert found.clarification and found.clarification.term == "signal"
    assert not found.fallthrough and not found.sql
