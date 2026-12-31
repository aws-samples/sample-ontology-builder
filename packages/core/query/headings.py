"""What heads the columns of an answer a SPARQL gave.

SPARQL names what it selects by variables, and those were all such an answer was headed by: over
the numbers a person had asked for in their own words stood `rate_pct`, `pm` or `new_cnt` (each of
the 18 answers it gave to 324 questions over eight businesses, 2026-12-31). A QuerySpec's labels
and an SQL's aliases are written to be read; a variable is a name for the query.

So its writer says what a person reads over each, once the query is written (`HEADINGS_FIELD`), in
the order they are selected in (`by_variable`). Where it says none, a column that shows a stored
one as it is has that one's label, where the label is in the reader's language, and any other the
question's own words for it, which its writer records of each thing asked to be shown
(asked_outputs.AskedOutput): "which farm", "the mortality rate in May". One of no such words, or of
words that head another, keeps its name.

The answer's columns stay named as its SQL returns them, which is how they are found in it again
(whole_result); these stand in their place where a person reads them (`headed`).
"""

import re
from collections import Counter
from collections.abc import Mapping, Sequence

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.semantics import label_language
from core.query.asked_outputs import AskedOutput, recorded_at
from core.query.asked_words import IN_READER_LANGUAGE, READER
from core.query.entity_grain import _bind, _shown
from core.query.shown_values import headers_beside, label_identifier, label_name

HEADINGS_FIELD = (
    "sparql의 SELECT가 내는 변수마다 하나씩, 그 순서대로: 결과 표에서 사람이 읽을 그 열의 머리글. "
    f"변수 이름이 아니라 질문이 쓴 말로 된 짧은 명사구({IN_READER_LANGUAGE})"
)

# A name for the query and no words: a variable written in letters of code.
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Words longer than this are the question, and head nothing.
LONGEST = 80
# What a sentence or a question ends with, in Latin letters and in East Asian ones.
_ENDS = " ?!.,:;\uff1f\uff01\u3002\u3001\uff0c\uff1a\uff1b"


def by_variable(columns: Sequence[str], headings: Sequence[str]) -> dict[str, str]:
    """What its writer says of each variable, by the variable; nothing where it says another
    number of them, for which is of which is then not told."""
    return dict(zip(columns, headings, strict=True)) if len(columns) == len(headings) else {}


def headed(
    snapshot: KnowledgeSnapshot,
    sql: str,
    columns: Sequence[str],
    outputs: Sequence[AskedOutput],
    written: Mapping[str, str],
) -> dict[str, str]:
    """What heads each of `columns` that is a variable's name, by that name. `written` and
    `outputs`: what its writer says of them (by_variable) and recorded; `sql`: the one that ran."""
    variables = [c for c in columns if _VARIABLE.fullmatch(c) and columns.count(c) == 1]
    said: dict[str, str] = {}

    def heads(words: Mapping[str, str]) -> None:
        for name in variables:
            taken = {c.casefold() for c in (*columns, *said.values())}
            heading = _words(words.get(name, ""))
            if name not in said and 0 < len(heading) <= LONGEST and heading.casefold() not in taken:
                said[name] = heading

    heads(written)
    if len(said) < len(variables):
        heads(_labels(snapshot, sql))
        # In the question's words, those no two of the rest share.
        rest = {n: recorded_at(outputs, columns, columns.index(n)) for n in variables}
        asked = {n: {_words(o.asked) for o in found} for n, found in rest.items() if n not in said}
        shared = Counter(words for one in asked.values() for words in one)
        heads({n: w for n, one in asked.items() if len(one) == 1 for w in one if shared[w] == 1})
    # A name or a kind shown beside one is headed by that one's own heading.
    for name, heading in [*said.items()]:
        for kind, header in (("name", label_name), ("identifier", label_identifier)):
            said |= {c: header(heading) for c in headers_beside(kind, name) if c in columns}
    return said


def _words(text: str) -> str:
    """A text as a heading: on one line, and no sentence's or question's end."""
    return " ".join(text.split()).strip(_ENDS)


def _labels(snapshot: KnowledgeSnapshot, sql: str) -> dict[str, str]:
    """The labels in the reader's language of the outputs that show a stored column as it is, by
    the names the SQL gives them."""
    bound = _bind(snapshot, sql)
    found: dict[str, str] = {}
    for name, origin in _shown(bound) if bound is not None else ():
        if origin is None:
            continue
        table, column = origin
        label = next((c.label for c in table.columns if c.name.lower() == column.lower()), "")
        if label_language(label) == READER.get():
            found[name] = label
    return found
