"""A code its writer names in saying how it read a question, where nothing it wrote reads a column
that holds it.

A document says that parcels sent back (code RT) are in no count of deliveries. Their writer counted
them, and said so after: "parcels sent back (RT) are not to be counted; no condition leaves them out
yet" (2026-12-31, one of 11 readings of one request). It says how it read the question once it has
written the reading, and is asked which rules the reading does not hold (QuerySpec.rules_unheld)
before it writes any of it, so a rule it thinks of last is in those words alone, and the figure was
answered without it.

So its words are compared with what it reads (`unread`). A code alone is looked for: a stored value
of capital letters and digits, which a sentence holds as nothing but itself, while "High" and "it"
are its own words too. One is told of where the reading reads the table and no column of it that
holds the code, by a condition, a breakdown or a figure, nor writes the code anywhere. Where all
the codes of the column are named, they are said to be told apart by none ("own and hired vans
alike").

Its writer is told once, of the first reading: it holds what it said, lists the rule among those it
does not hold, or says that those rows are counted. What it writes then goes on as it is. Of 1,060
readings kept of two sets of questions one is told of, the one above.
"""

import json
import re
from dataclasses import dataclass

from core.knowledge.labels import labelled
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec
from core.query.spec_reads import WORDS, reads
from core.query.uncounted_rows import carried

_CODE = re.compile(r"(?<![A-Za-z0-9_])(?=[0-9_-]*[A-Z])[A-Z0-9][A-Z0-9_-]*[A-Z0-9](?![A-Za-z0-9_])")


@dataclass(frozen=True)
class Unread:
    """A code the writer named (`code`), and the columns holding it that it does not read."""

    code: str
    columns: tuple[tuple[str, str], ...]


def unread(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Unread]:
    """The codes that `spec` names in its reason and reads nowhere (module doc), in its order."""
    named = list(dict.fromkeys(_CODE.findall(spec.reason)))
    if not named:
        return []
    written = json.dumps(spec.model_dump(mode="json", exclude=set(WORDS)), ensure_ascii=False)
    named = [code for code in named if f'"{code}"' not in written]
    read = reads(snapshot, spec)
    # The rows code leaves out of every figure are held by it, not by the writer.
    columns = read.columns.union(*(rule.own for rule in carried(snapshot)))
    said = set(_CODE.findall(spec.reason))
    found = []
    for code in named:
        holding = {
            (t.id, c.name): {*c.values, *c.value_labels}
            for t in snapshot.tables
            if t.id in read.tables
            for c in t.columns
            if code in c.values or code in c.value_labels
        }
        apart = tuple(at for at, codes in holding.items() if not codes <= said)
        if apart and not columns & holding.keys():
            found.append(Unread(code, apart))
    return found


def repair(snapshot: KnowledgeSnapshot, found: list[Unread]) -> str:
    """What the writer is told of the codes it named and does not read."""
    each = "; ".join(
        f"{x.code}({', '.join(f'{t}.{c} {labelled(snapshot, t, c)}' for t, c in x.columns)})"
        for x in found
    )
    return (
        f"reason에 말한 코드를 이 스펙의 조건·묶음·수치 어디에서도 읽지 않습니다: {each}. reason의 "
        "말은 결과를 바꾸지 않습니다. 그 말대로 행을 빼거나 남겨야 하면 그 행을 세는 수치의 "
        "filters에 조건으로 쓰세요. 이 스펙의 필드로 담을 수 없는 문서의 규칙이면 rules_unheld에 "
        "그 말을 적으세요. 그 코드의 행도 세는 것이 맞으면 reason에 그렇게 적고 그대로 두세요. "
        "나머지는 그대로 두세요."
    )
