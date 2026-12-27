"""Why a question the definition tables say nothing of is answered all the same.

The interpreter leaves a question it has no definition for (interpreter.uncovered), and the
compiler mostly refuses it. Where it answers, no definition holds the answer: each reason such a
question was drawn for is here with why, and any other fails (engine.differ). A reason leaves this
list once the interpreter reads it, or the compiler refuses it.
"""

ANSWERED: dict[str, str] = {
    "spine.two_time_buckets": "two time buckets beside each other: which empty pairs are rows",
    "over.uncovered_period": "an inner question whose period reaches past the data",
    "rows_in.subject": "rows elsewhere whose subject the question does not say",
    "over.loose": "an inner figure of two right values, asked again",
    "over.inner_rows_shown": "an inner question of more rows than an answer shows",
    "fill.condition": "every one of a thing under a condition not known to be of the thing",
    "dimension.bins": "ranges of a number that the rows of an inner question have",
    "filter.real_literal_coercion": "a number held in 32 bits beside one its two readings part at",
    "gap.same_moment": "days between rows of one moment, which have no order",
    "order.shown_cut": "a cut in an order that compares a figure as it is shown, rounded",
}
