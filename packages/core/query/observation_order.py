"""Writer guidance for observation order and date differences in confirmed definitions."""

import re

from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query.logarithm_base import logarithm_system
from core.query.previous_answer import unanswered_question
from core.query.told_parts import in_hand

_OBSERVATION = re.compile(
    r"\b(?:latest|most recent)\s+(?:\w+[ -]){0,2}"
    r"(?:readings?|observations?|measurements?|records?|assessments?)\b"
    r"|(?:가장\s*최근|최신)\s*(?:센서\s*)?(?:측정|관측|기록)",
    re.IGNORECASE,
)


_PER_SUBJECT = re.compile(
    r"\b(?:each|per|every)\b|\b[\w-]+[\u2019']s\s+(?:most recent|latest)"
    r"|(?:각|별로|마다)",
    re.IGNORECASE,
)


def _per_subject_observation(words: str) -> bool:
    return any(
        _OBSERVATION.search(clause) and _PER_SUBJECT.search(clause)
        for clause in re.split(r"[.!?;。\uff01\uff1f\n]", words)
    )


_COMPLEMENT = re.compile(r"\b(?:1\s*[-\u2212]|one minus\b)", re.IGNORECASE)
_UNIT_ENDPOINT = re.compile(
    r"\b(?:undefined|zero)\s+(?:if|when)\b[^.!?;\n]{1,100}\b(?:is|equals?|reaches)\s+1(?:\.0+)?(?!\d|\.\d|\s*(?:%|percent\b|percentage\b))",
    re.IGNORECASE,
)
_QUARTILE = re.compile(r"\bquartiles?\b|사분위|四分位", re.IGNORECASE)
_FIXED_DAY = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_DAY_DIFFERENCE = re.compile(
    r"\bdays? (?:overdue|elapsed|between)\b|\b(?:number of )?days? (?:since|until)\b",
    re.IGNORECASE,
)


def _before_after_means(words: str) -> bool:
    return all(
        re.search(pattern, words, re.IGNORECASE)
        for pattern in (
            r"\b(?:average|mean)\b",
            r"\b(?:before|previous|baseline)\b",
            r"\b(?:after|current|follow-up)\b",
            r"\b(?:change|difference|delta)\b",
        )
    )


_SCORE_THRESHOLD = re.compile(
    r"\b([a-z][a-z-]+\s+[a-z][a-z-]+)\s+score\s+(?:(?:is|must be)\s+)?"
    r"(?:above|below|over|under|[<>])\s*\d",
    re.I,
)


def _score_index_threshold(snapshot: KnowledgeSnapshot) -> bool:
    subjects = {
        " ".join(match[1].lower().split())
        for definition in in_hand(snapshot, documents=False)
        for match in _SCORE_THRESHOLD.finditer(definition.words)
    }
    if not subjects:
        return False
    descriptions = (
        " ".join(
            (
                column.name.replace("_", " "),
                column.label or "",
                column.description or "",
                column.source_description or "",
            )
        ).lower()
        for table in snapshot.tables
        for column in table.columns
    )
    return any(
        re.search(rf"\b{re.escape(subject)}\s+index\b", words)
        for words in descriptions
        for subject in subjects
    )


_DEFINED_DIFFERENCE = re.compile(
    r"\b(?P<name>[a-z][a-z -]{0,60})\s+\([^()\n]{1,75}\bminus\b[^()\n]{1,75}\)", re.I
)


def _stored_difference(snapshot: KnowledgeSnapshot) -> bool:
    phrases = [
        m["name"].strip().lower().split()
        for d in in_hand(snapshot, documents=False)
        for m in _DEFINED_DIFFERENCE.finditer(d.words)
    ]
    if not phrases:
        return False
    names = {
        re.sub(r"[ _-]", "", name.lower())
        for table in snapshot.tables
        for col in table.columns
        for name in (col.name, col.label or "", *col.synonyms)
        if name
    }
    return any(
        "".join(words[i:]) in names
        for words in phrases
        for i in range(max(0, len(words) - 5), len(words))
    )


def _related_names(question: str, snapshot: KnowledgeSnapshot) -> list[str]:
    if snapshot._scoped:
        return []
    tables = {table.id: table for table in snapshot.tables}
    subjects = {
        t.id for t in snapshot.tables if re.search(rf"\b{re.escape(t.name)}\b", question, re.I)
    }
    routes = []
    for join in snapshot.joins:
        if (
            join.child_table not in subjects
            or join.parent_table not in tables
            or not join.parent_unique
            or not join.verification
            or join.verification.child_sampled
            or not join.verification.parent_complete
            or len(join.pairs) != 1
            or join.parent_conditions
            or join.aligned_on
        ):
            continue
        parent = tables[join.parent_table]
        source_key, target_key = join.pairs[0]
        label = parent.names.get(target_key)
        if not label:
            labels = [
                c.name
                for c in parent.columns
                if re.match(r"^(?:a |the )?descriptive (?:name|label)\b", c.description or "", re.I)
            ]
            if len(labels) != 1:
                continue
            label = labels[0]
        routes.append(
            f"{join.child_table}.{source_key} references {parent.id}.{target_key}. "
            f"The descriptive name is {parent.id}.{label}."
        )
    return routes


def _documented_route(snapshot: KnowledgeSnapshot, name: str) -> bool:
    definitions = [
        item for item in snapshot._document_definitions if item.word.casefold() == name.casefold()
    ]
    meanings = {item.meaning for item in definitions}
    return (
        len(meanings) == 1
        and any(item.citations for item in definitions)
        and bool(re.search(r"""['"]\w+ (?:->|→|/|\|) \w+['"]""", definitions[0].meaning))
    )


def writer_system(system: str, question: str, snapshot: KnowledgeSnapshot) -> str:
    system = logarithm_system(system, question, snapshot)
    if re.search(
        r"\b(?:top|bottom)[ -]+\d+\s+[^.!?;]{1,120}?\s+by\s+[^.!?;]{1,120}?,?\s+joined into"
        r" (?:a |one )?(?:single )?(?:comma[- ]separated |delimited )?string\b",
        question,
        re.I,
    ):
        system = system.rstrip() + "\n" + text("query/semantics/ranked-string")
    route = re.search(
        r"\b(?:list|show|display|include|return)\b[^.!?;\n]{0,180}?"
        r"\b(?P<name>(?:transfer|delivery|travel|shipment) (?:path|route))\b"
        r"(?P<string> as (?:a |one )?single string\b)?",
        question,
        re.I,
    )
    if route and not (route["string"] and _documented_route(snapshot, route["name"])):
        system = system.rstrip() + "\n" + text("query/semantics/route-display")
    definitions = in_hand(snapshot)
    if _per_subject_observation(question) or any(
        _per_subject_observation(t.words) for t in definitions
    ):
        system = system.rstrip() + "\n" + text("query/semantics/observation-order")
    if any(_FIXED_DAY.search(t.words) and _DAY_DIFFERENCE.search(t.words) for t in definitions):
        system = system.rstrip() + "\n" + text("query/semantics/fixed-day-difference")
    if _QUARTILE.search(question) or any(
        _QUARTILE.search(t.words) for t in in_hand(snapshot, documents=False)
    ):
        system = system.rstrip() + "\n" + text("query/semantics/quartile-order")
    if any(_COMPLEMENT.search(t.words) and _UNIT_ENDPOINT.search(t.words) for t in definitions):
        system = system.rstrip() + "\n" + text("query/semantics/fraction-scale")
    if _before_after_means(question) or any(
        _before_after_means(t.words) for t in in_hand(snapshot, documents=False)
    ):
        system = system.rstrip() + "\n" + text("query/semantics/before-after-means")
    if re.search(r"\bgroup(?:ed|ing)? by (?:[\w-]+ ){0,3}names?\b", question, re.I):
        system = system.rstrip() + "\n" + text("query/semantics/named-groups")
    if any(
        re.search(r"\b(?:grand total|total row)\b", words, re.I)
        and re.search(r"\b(?:highest|lowest|ascending|descending)\b", words, re.I)
        for words in (question, *(t.words for t in in_hand(snapshot, documents=False)))
    ):
        system = system.rstrip() + "\n" + text("query/semantics/total-row-order")
    if any(
        re.search(r"\babsolute (?:value|amount)\b", words, re.I)
        and re.search(r"\b(?:sum|total)\b[^.!?\n]{0,40}\bnegative\b", words, re.I)
        for words in (question, *(t.words for t in in_hand(snapshot, documents=False)))
    ):
        system = system.rstrip() + "\n" + text("query/semantics/signed-component")
    if _score_index_threshold(snapshot):
        system = system.rstrip() + "\n" + text("query/semantics/score-threshold")
    if _stored_difference(snapshot):
        system = system.rstrip() + "\n" + text("query/semantics/stated-difference")
    ordered = re.search(
        r"\b(?:sort|order)(?:ed)?(?: the (?:[\w-]+ ){0,2}[\w-]+)? by (?:the )?"
        r"([\w -]+?)(?= from | in (?:ascending|descending)|[.,;!?]|$)",
        question,
        re.I,
    )
    if ordered and any(
        re.search(rf"\b{re.escape(ordered[1].strip())}\s+(?:is|equals|means)\b", t.words, re.I)
        and re.search(
            r"\bround (?:it|this|the (?:value|ratio|score)) to (?:\d+|one|two|three) decimals?\b",
            t.words,
            re.I,
        )
        for t in in_hand(snapshot, documents=False, earlier=False)
    ):
        system = system.rstrip() + "\n" + text("query/semantics/rounded-output")
    details = re.compile(r"\b(?:their|its) details\b", re.I)
    detail_request = question
    if not details.search(question) and re.match(
        r"\s*(?:also (?:show|include|add)|in addition)\b", question, re.I
    ):
        detail_request = unanswered_question()
    if details.search(detail_request):
        routes = _related_names(detail_request, snapshot)
        if routes:
            system = "\n".join([system.rstrip(), text("query/semantics/related-display"), *routes])
    if re.search(
        r"\b(?:classif(?:ied|ication)|categor(?:y|ies)|within each)\b", question, re.I
    ) and re.search(
        r"\brank(?:ed|ing)?\b|\b(?:restrict|limit) (?:the|this) report\b", question, re.I
    ):
        specified = [
            m[1]
            for t in in_hand(snapshot, documents=False)
            for m in re.finditer(
                r"\bround (?:the )?([\w-]+(?: [\w-]+){0,5}) score to \d+ decimals?\b", t.words, re.I
            )
        ]
        if any(re.search(rf"\b{re.escape(name)}\b", question, re.I) for name in specified):
            system = system.rstrip() + "\n" + text("query/semantics/rank-before-rounding")
    if any(
        re.search(
            r"\b(?:group(?:s|ed|ing)? by [^.?!;\n]{0,60}?(?:whole|completed|full) years?"
            r"|each (?:whole |completed |full )?year of age is (?:its own|a separate) group)\b",
            words,
            re.I,
        )
        for words in (question, *(t.words for t in in_hand(snapshot, documents=False)))
    ):
        system = system.rstrip() + "\n" + text("query/semantics/whole-year-groups")
    if re.search(r"\byears since (?:setup|installation|commissioning)\b", question, re.I):
        system = system.rstrip() + "\n" + text("query/semantics/service-years")
    if re.search(r"\b[\w-]+[- ]related details\b", question, re.I):
        system = system.rstrip() + "\n" + text("query/semantics/related-details")
    if re.search(r"\bclassification framework\b", question, re.I) and re.search(
        r"\b(?:score|scores|rank|ranking)\b", question, re.I
    ):
        system = system.rstrip() + "\n" + text("query/semantics/classification-clarification")
    return system
