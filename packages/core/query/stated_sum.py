"""The sum a person explicitly said to divide before subtracting it from a constant.

A reading can carry every correct operand yet divide the difference instead of the
parenthesized sum. Match the actual stated comparison, operands, coefficients, and
divisor before moving that divisor. This is only a row predicate in the question.
"""

import re
from collections import defaultdict
from dataclasses import dataclass

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.held import unique_expression
from core.query.spec import Condition, ConditionTree, Expression, NumbersCompared, QuerySpec
from core.query.told_parts import in_hand

_NUMBER = r"[0-9]+(?:\.[0-9]+)?"
# "SESR is 10 minus (...), with that sum divided by 3". A bare "all divided by"
# can refer to the entire difference and leaves the writing alone.
_NAME = r"[^\W\d_][\w -]{0,64}?"
_CLAUSE = re.compile(
    rf"(?P<subject>{_NAME})(?: (?:is|equals) |\s*=\s*)(?P<offset>{_NUMBER})"
    rf"(?: minus |\s*-\s*)\((?P<terms>[^()\n!?;]{{1,400}})\)"
    rf"(?:,? with (?:that(?: whole)?|the (?:whole|entire)) sum divided by |\s*/\s*)"
    rf"(?P<divisor>{_NUMBER})[.!。]?$"
)
_PREFIX = re.compile(r"(?<=[.!?])\s+|[。;\r\n]+")
_COMPARISONS = {"below": "<", "less than": "<", "above": ">", "greater than": ">"}
_COMPARE = re.compile(
    rf"(?P<name>{_NAME})(?: \((?P<alias>{_NAME})\))?"
    rf"(?: is |\s*)(?P<op>below|less than|above|greater than|<|>)\s*(?P<value>{_NUMBER})[.!]?$"
)
# A correction, analogy or second equation leaves the scope of this small reader.
_OTHER_RULE = re.compile(
    r"\b(?:example|suppose|hypothetical|previously|obsolete|ignore|disregard|rather than|"
    r"instead|do not use|don't use|not the rule|wrong (?:rule|formula)|except when|except for)\b"
)
_HOURS = re.compile(r"\b(\d+)[ -]*hours?\b")
# This grammar is the person's ordered sum of simple terms. It does not infer a
# coefficient, a column, another aggregation, or the meaning of a negated definition.
_OPS = {
    "+": "+",
    "plus": "+",
    "*": "*",
    "times": "*",
    "multiplied by": "*",
    "/": "/",
    "divided by": "/",
}
_OP_WORD = re.compile(
    r"\s*(?:,\s*)?(\+|\*|/|\bplus\b|\btimes\b|\bmultiplied by\b|\bdivided by\b)\s*"
)


def _words(text: str) -> str:
    return _HOURS.sub(r"\1h", " ".join(text.casefold().split()))


@dataclass(frozen=True)
class _Sum:
    offset: float
    terms: tuple[str, ...]
    divisor: float
    op: str
    threshold: float


def _stated(text: str) -> _Sum | None:
    if (
        _OTHER_RULE.search(text.casefold())
        or len(re.findall(r"\bminus\s*\(|-\s*\(", text, re.I)) != 1
    ):
        return None
    sentences = [_words(w) for w in _PREFIX.split(text)]
    found = []
    for i, sentence in enumerate(sentences):
        formula = _CLAUSE.fullmatch(sentence)
        if not formula or not i:
            continue
        subject = formula["subject"]
        tested = sentences[i - 1]
        if re.search(
            r"\b(?:not|never|if|when|unless|without|except|excluding|but|whereas|although|provided)\b",
            tested,
        ):
            continue
        comparison = _COMPARE.search(tested)
        if not comparison:
            continue
        name = comparison["name"].removeprefix("its ").removeprefix("the ")
        if subject not in (name, comparison["alias"], "that " + name.split()[-1]):
            continue
        terms = tuple(
            _OPS.get(word, word.removeprefix("the ")) for word in _OP_WORD.split(formula["terms"])
        )
        if "+" not in terms or not all(terms):
            continue
        found.append(
            _Sum(
                float(formula["offset"]),
                terms,
                float(formula["divisor"]),
                _COMPARISONS.get(comparison["op"], comparison["op"]),
                float(comparison["value"]),
            )
        )
    return found[0] if len(found) == 1 else None


type Aliases = dict[str, set[tuple[str, str]]]


def _aliases(snapshot: KnowledgeSnapshot) -> Aliases:
    found: Aliases = defaultdict(set)
    for table in snapshot.tables:
        for col in table.columns:
            for name in (col.name, col.label, *col.synonyms):
                if name:
                    found[_words(name)].add((table.id, col.name))
    return found


def _terms(node: Expression, tokens: list[str], aliases: Aliases) -> bool:
    """Consume an unambiguously named catalog column, number, or infix term at a time."""
    if node.held or node.definition or not tokens:
        return False
    if node.column:
        return aliases.get(tokens.pop(0)) == {(node.column.table, node.column.column)}
    if node.number is not None:
        word = tokens.pop(0)
        return bool(re.fullmatch(_NUMBER, word) and float(word) == node.number)
    if node.op not in ("+", "*", "/") or not node.left or not node.right:
        return False
    # A product or quotient here has two simple operands. Its ordinary infix text
    # must not be allowed to validate an unspoken parenthesized sum or denominator.
    if node.op != "+" and (node.left.op or node.right.op):
        return False
    return (
        _terms(node.left, tokens, aliases)
        and bool(tokens)
        and tokens.pop(0) == node.op
        and _terms(node.right, tokens, aliases)
    )


def _compared(c: NumbersCompared, stated: _Sum, aliases: Aliases) -> NumbersCompared:
    written = c.expression
    numerator = written.left
    divisor = written.right
    if (
        c.op != stated.op
        or c.value != stated.threshold
        or written.held
        or written.op != "/"
        or not divisor
        or divisor.held
        or divisor.number != stated.divisor
        or not numerator
        or numerator.held
        or numerator.op != "-"
        or not numerator.left
        or numerator.left.held
        or numerator.left.number != stated.offset
        or not numerator.right
        or numerator.right.op != "+"
    ):
        return c
    tokens = list(stated.terms)
    if not _terms(numerator.right, tokens, aliases) or tokens:
        return c
    divided = written.model_copy(update={"left": numerator.right})
    return c.model_copy(update={"expression": numerator.model_copy(update={"right": divided})})


def _placed(
    node: Condition | ConditionTree,
    stated: _Sum,
    aliases: Aliases,
    changed_expressions: list[Expression],
) -> Condition | ConditionTree:
    if isinstance(node, Condition) or node.held or node.definition:
        return node
    if node.compared:
        compared = _compared(node.compared, stated, aliases)
        if compared is node.compared:
            return node
        changed_expressions.append(node.compared.expression)
        return node.model_copy(update={"compared": compared})
    changed = {}
    for field in ("any_of", "all_of", "none_of"):
        old = getattr(node, field)
        new = [_placed(item, stated, aliases, changed_expressions) for item in old]
        if any(before is not after for before, after in zip(old, new, strict=True)):
            changed[field] = new
    return node.model_copy(update=changed) if changed else node


def stated_sum(snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str) -> QuerySpec:
    if not spec.answerable or not spec.filters:
        return spec
    # The current person's own words; a follow-up changing an earlier formula does
    # not inherit a stale instruction. Neither the writer's explanation nor SQL is read.
    given = in_hand(snapshot, documents=False, earlier=False)
    if any(t.assumption for t in given):
        return spec
    replies = {t.words for t in given}
    if len(replies) > 1:
        return spec
    text = next(iter(replies), question)
    if "sum divided" not in text.casefold() and not (")" in text and "/" in text):
        return spec
    stated = _stated(text)
    if stated is None:
        return spec
    aliases = _aliases(snapshot)
    changed_expressions: list[Expression] = []
    filters = [_placed(node, stated, aliases, changed_expressions) for node in spec.filters]
    # A different output or another filter using the same arithmetic may intentionally
    # have another grouping. Do not change only one reading of that expression.
    if len(changed_expressions) != 1 or not unique_expression(spec, changed_expressions[0]):
        return spec
    return spec.model_copy(update={"filters": filters})
