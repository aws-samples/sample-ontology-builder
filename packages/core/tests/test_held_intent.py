"""What the intent writer is sent of a held definition (core.query.held): its word by id in
the catalog and the answers, the reference in its tool's schema and the rule for it, each
only while the conversation holds one whole; a request holding none is as before."""

import json
from datetime import date

from test_plan_held import RISK, SCORE, SOURCE, score
from test_query_semantics import snapshot

from core.knowledge.model import TermKnowledge
from core.prompts import text
from core.query import intent
from core.query.plan.held import placed
from core.query.spec import QuerySpec
from core.query.told_parts import beside

RULE = text("query/intent/held-definitions")
SPEC_OF_SCORE = {
    "answerable": True,
    "measures": [{"table": "bank.risk", "aggregation": "avg", "expression": SCORE, "label": "s"}],
}
PLAIN = snapshot([RISK])


def taught(held=None, source: str = SOURCE) -> TermKnowledge:
    return TermKnowledge(
        term="risk score",
        meaning="0.6 x behaviour + 0.4 x relation",
        source=source,
        added_by="u",
        added_at=PLAIN.created_at,
        held=held.model_dump(mode="json") if held else None,
    )


def with_term(term: TermKnowledge):
    return PLAIN.model_copy(update={"terms": [term]})


def _properties(tool: dict, name: str) -> dict:
    return tool["toolSpec"]["inputSchema"]["json"]["$defs"][name]["properties"]


def test_a_conversation_holding_none_is_sent_as_before():
    for snap in (
        PLAIN,
        with_term(taught()),
        with_term(taught(score().model_copy(update={"whole": False}))),
    ):
        assert RULE not in intent.system_for(snap)
        assert intent.system_for(snap) == intent.system_for(PLAIN)
        tool = intent.tool_spec(snap)
        assert tool == intent.tool_spec(PLAIN)
        assert "definition" not in _properties(tool, "Expression")
    assert RULE not in intent.system() and RULE in intent.system_all()


def test_one_held_whole_is_named_by_id_its_reference_in_the_schema_and_its_rule_sent():
    d = score()
    snap = with_term(taught(d))
    assert RULE in intent.system_for(snap)
    tool = intent.tool_spec(snap)
    assert _properties(tool, "Expression")["definition"]["type"] == "string"
    assert _properties(tool, "ConditionTree")["definition"]["type"] == "string"
    # The membership writer is shown the definition by its id alike: it can write it so,
    # its own fields kept (the membership dimension) and nothing else let in.
    member = intent.tool_spec(snap, membership=True)
    assert _properties(member, "Expression")["definition"]["type"] == "string"
    assert _properties(member, "ConditionTree")["definition"]["type"] == "string"
    assert "membership" in _properties(member, "MembershipDimension")
    assert "definition" not in _properties(intent.tool_spec(PLAIN, membership=True), "Expression")
    plain_member = intent.tool_spec(PLAIN, membership=True)["toolSpec"]["inputSchema"]["json"]
    for name, model in member["toolSpec"]["inputSchema"]["json"]["$defs"].items():
        if model.get("type") == "object":
            assert model.get("additionalProperties") is False, name
            added = set(model.get("properties", {})) - set(
                plain_member["$defs"].get(name, {}).get("properties", {})
            )
            assert added <= {"definition"}, (name, added)
    [term] = intent.catalog(snap)["terms"]
    assert term == {
        "term": "risk score",
        "definition": d.id,
        "reads": "figure",
        "table": "bank.risk",
    }
    answered = [{"term": "Risk Score", "meaning": "0.6 x ...", "asked": "formula"}]
    payload = intent.question_payload("q", snap, date(2026, 9, 27), answered)
    assert payload["answered"] == [
        {
            "term": "Risk Score",
            "asked": "formula",
            "definition": d.id,
            "reads": "figure",
            "table": "bank.risk",
            "reply": "0.6 x ...",
        }
    ]
    # The answers as given are not changed: the told checks read their words.
    assert answered[0]["meaning"] == "0.6 x ..."


def _sent(*answered):
    snap = with_term(taught(score()))
    return intent.question_payload("q", snap, date(2026, 9, 27), list(answered))["answered"]


def test_a_reply_named_by_id_keeps_all_else_it_says():
    # The definition holds the calculation; the order, the day counted from and the rows to
    # keep are in the reply alone.
    reply = "0.6 x behaviour + 0.4 x relation. Highest first; keep the banks with no score."
    asked = {"asked": "formula", "replies_to": "How is the risk score computed?"}
    [sent] = _sent({"term": "risk score", "meaning": beside("The weighted sum.", reply)} | asked)
    assert sent["definition"] == score().id and "meaning" not in sent
    assert sent["reply"] == reply and sent["replies_to"] == asked["replies_to"]
    # Answered twice: both of them, never the model's readings of them.
    first, then = "0.6 x behaviour + 0.4 x relation", "and only the open banks"
    twice = f"{beside('The sum.', first)} \u00b7 {beside('Open ones.', then)}"
    [sent] = _sent({"term": "risk score", "meaning": twice})
    assert sent["reply"] == f"{first}\n{then}"


def test_a_reply_another_answer_holds_is_sent_once():
    reply = "1) 0.6 x behaviour + 0.4 x relation\n2) highest first"
    word = {"term": "risk score", "meaning": beside("The weighted sum.", reply)}
    order = {"term": "sorted", "meaning": " ".join(reply.split())}
    for answers in ([word, order], [order, word]):
        sent = {a["term"]: a for a in _sent(*answers)}
        assert sent["sorted"] == order and "reply" not in sent["risk score"]
    # Another reply's words hold none of it.
    other = {"term": "sorted", "meaning": "by name"}
    assert _sent(word, other)[0]["reply"] == reply


def test_a_spec_sent_back_carries_the_reference_it_was_written_with():
    d = score()
    written = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "table": "bank.risk",
                    "aggregation": "avg",
                    "expression": {"definition": d.id},
                    "label": "s",
                }
            ],
        }
    )
    kept = placed(written, {d.id: d}).spec
    [call, _] = intent._sent_back(kept, "again")
    given = call["content"][0]["toolUse"]["input"]
    assert given["measures"][0]["expression"]["definition"] == d.id
    assert '"held"' not in json.dumps(given) and "0.6" not in json.dumps(given)
    # A spec of no reference is sent back as before: no key of either.
    plain = json.dumps(intent._sent_back(QuerySpec.model_validate(SPEC_OF_SCORE), "again"))
    assert '"definition"' not in plain and '"held"' not in plain
