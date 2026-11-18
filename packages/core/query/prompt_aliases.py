"""Short aliases for the generated ids of a QuerySpec request (scoped-v1 knowledge).

A generated id (table_, metric_, join_, ... and 32 hex digits) costs the model some 25
tokens each time it is read or written, and a wide prompt holds 900 to 1,300 of them: one
counted at 122,348 input tokens was 98,436 with each id written as a short alias, the same
knowledge (2026-11-18). Random hex is also what a model blends (the start of one id
joined to the end of another, 2026-11-06).

The request's ids are minted here and read back here, nowhere else (11-06 design):

- `mint` writes each generated id of the request's text as @T12 (a table), @M305 (a
  metric), @J4, @D2, @S1, @A0 (join, code list, code set, shared axis). The numbers are
  the item's place among the snapshot's own (the person's view of the version), so a
  question's catalog prefix is the same for every question on it and stays cached.
- `unmint` reads the model's answer back to the ids before anything else reads it: every
  string of it but data (a condition's `value`, a term's `values`), so prose naming an
  alias (a reason) reads as the id it names. An alias no item has is left as written and
  refused as an unknown id downstream, never matched to a near one.

Nothing stored or shown holds an alias.
"""

import re
from dataclasses import dataclass
from typing import Any

from core.knowledge.model import KnowledgeSnapshot

_KINDS = {
    "table": "T",
    "metric": "M",
    "join": "J",
    "code_domain": "D",
    "code_set": "S",
    "shared_axis": "A",
}
GENERATED = re.compile(r"\b(?:" + "|".join(_KINDS) + r")_[0-9a-f]{32}\b")
ALIAS = re.compile(r"@[" + "".join(_KINDS.values()) + r"]\d+\b")
# Keys whose strings are the data's own words, never an id the model was shown.
DATA = frozenset({"value", "values"})


@dataclass(frozen=True)
class Aliases:
    alias: dict[str, str]  # id -> alias
    real: dict[str, str]  # alias -> id

    def mint(self, text: str) -> str:
        return GENERATED.sub(lambda m: self.alias.get(m.group(0), m.group(0)), text)

    def minted(self, value: Any) -> Any:
        """`value` (a request's blocks, messages, a tool call's input) with its ids minted."""
        if isinstance(value, str):
            return self.mint(value)
        if isinstance(value, list):
            return [self.minted(v) for v in value]
        if isinstance(value, dict):
            return {k: self.minted(v) for k, v in value.items()}
        return value

    def unmint(self, value: Any) -> Any:
        """The model's answer with every alias read back to its id; data left as it is."""
        if isinstance(value, str):
            return ALIAS.sub(lambda m: self.real.get(m.group(0), m.group(0)), value)
        if isinstance(value, list):
            return [self.unmint(v) for v in value]
        if isinstance(value, dict):
            return {k: v if k in DATA else self.unmint(v) for k, v in value.items()}
        return value


NONE = Aliases({}, {})


def aliases(snapshot: KnowledgeSnapshot) -> Aliases:
    """The snapshot's generated ids, each by its kind's letter and its place."""
    if snapshot.identifier_format != "scoped-v1":
        return NONE
    alias: dict[str, str] = {}
    for ids in (
        [t.id for t in snapshot.tables],
        [m.id for m in snapshot.metrics],
        [j.id for j in snapshot.joins],
        [d.id for d in snapshot.code_domains],
        [c.id for c in snapshot.code_sets],
        [a.id for a in snapshot.shared_axes],
    ):
        for index, id in enumerate(ids):
            if GENERATED.fullmatch(id):
                alias[id] = f"@{_KINDS[id.rsplit('_', 1)[0]]}{index}"
    return Aliases(alias, {a: i for i, a in alias.items()})
