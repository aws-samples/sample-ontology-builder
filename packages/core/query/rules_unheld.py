"""A document's rule of the figure asked that the query written does not hold, by its own
writer's word (QuerySpec.rules_unheld, SparqlAnswer.rules_unheld): another figure, never
answered as the one asked. The question is passed on to a path that writes its own query and
may hold it; the last of them, SQL, holds whatever a rule says.

The writer says it: whether a query holds "a trip is counted once however many tickets it was
sold with" is a reading of the query, and the one who wrote it knows what it left out. It says
so once asked: told of the omission in `reason` alone, the figure was answered without the rule.
A rule that code reads itself is passed on the same way where code is not certain to hold it
(RuleUnheld).
"""

from typing import Any

from core.knowledge.model import KnowledgeSnapshot

RULES_UNHELD_FIELD = (
    "묻는 수치를 정하는 document_rules의 조건·한도·계산 가운데 이 질의가 담지 못했거나 비슷하게만 "
    "담은 것: 문서의 그 말 그대로 하나씩(원문의 언어로). 모두 담았으면 []. 행마다 끝수를 처리한 뒤 "
    "더하라는 것도 계산의 단계라 담지 못했으면 적고, 보이는 자릿수나 보이는 방법은 적지 않는다. "
    "reason에만 적고 답하지 않는다"
)
# The code such a query is passed on by, and the shape it is counted under: never the
# document's words.
RULE_UNHELD = "document.rule_unheld"
RULE_SHAPE = "a document's rule"
# What the id of a rule that code holds begins with (repeated_rows.Upheld): its writer names one
# the question asks nothing of among what it leaves out (QuerySpec.excluded_terms).
KEPT_ID = "once_"
# And of one that says which rows are in no figure (uncounted_rows.LeftOut): of the same letters,
# so that what names one the question is of (QuerySpec.excluded_terms) is read as any other, and
# told apart by the ones that follow (repeated_rows.Upheld's are eight, none of them "_").
OUT_ID = KEPT_ID + "out_"
# And of one that says in which unit columns are kept (kept_units.GivenUnit): its writer names it
# where the question asks for the amounts in that.
UNIT_ID = KEPT_ID + "unit_"


class RuleUnheld(Exception):
    """A rule of the figure asked that code reads, and is not certain to hold. `said`: the words
    to say it by, the document's; `why`: what the code saw, in none of its words."""

    def __init__(self, why: str, said: str):
        super().__init__(why)
        self.why, self.said = why, said


def asked_of(snapshot: KnowledgeSnapshot | None) -> bool:
    """Whether a query's writer is asked for them: where a document's statements are given."""
    return snapshot is not None and bool(snapshot._document_rules)


def as_listed(call: dict[str, Any]) -> dict[str, Any]:
    """What a writer's call holds, one rule written alone read as the list of it, and an empty
    text as none."""
    if not isinstance(rule := call.get("rules_unheld"), str):
        return call
    return call | {"rules_unheld": [rule] if rule.strip() else []}
