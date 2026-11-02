"""Which of the code sets one name calls a condition means (knowledge/code_sets.py).

A dictionary may list one set per service under one name (each service's own major
countries), and a column holding every service's codes (a payment of any game) is of
them all. A family member reads only its own (code_sets.by_scope); elsewhere the set is
the one whose key the question names a value of, through a person's term or a condition
of its spec (the game a payment is of). Picking none, or several, the question is asked
back with them as options, as a family's member is (alike_tables.family_choice): never
one picked silently.
"""

from typing import Any

from core.knowledge.model import CodeSet, KnowledgeSnapshot, TermRef
from core.query.alike_tables import named_values
from core.query.asked_words import asked
from core.query.spec import Clarification, Option, QuerySpec


def code_set_choice(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> tuple[QuerySpec, Clarification | None]:
    """The spec with each condition on a code set reading the one its question picked
    among the sets of that name on its column, or the question to ask back."""
    if not snapshot.code_sets:
        return spec, None
    named = {v for _, _, v in named_values(snapshot, (question or "").lower(), spec)}
    sets = {s.id: s for s in snapshot.code_sets}
    asked: list[Clarification] = []

    def chosen(found: dict[str, Any]) -> None:
        current = sets.get(found["code_set"])
        if current is None:
            return  # the plan refuses an unknown set, said
        column = f"{found['table']}.{found['column']}"
        alike = [s for s in snapshot.code_sets if s.name == current.name and column in s.columns]
        if len(alike) < 2:
            return
        picked = [s for s in alike if _told(s, alike) & named]
        if len(picked) == 1:
            found["code_set"] = picked[0].id
        elif not asked:
            asked.append(_ask(current.name, picked or alike))

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            if value.get("code_set") and {"table", "column"} <= value.keys():
                chosen(value)
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    written = spec.model_dump(mode="json")
    walk(written)
    if asked:
        return spec, asked[0]
    return QuerySpec.model_validate(written), None


def _told(code_set: CodeSet, alike: list[CodeSet]) -> set[str]:
    """The values of its key the others' do not share: what names it among them."""
    shared = set.intersection(*({v for _, v in s.key} for s in alike))
    return {v for _, v in code_set.key} - shared


def _ask(name: str, sets: list[CodeSet]) -> Clarification:
    def said(s: CodeSet) -> str:
        return f"{name} ({', '.join(sorted(_told(s, sets)))})"

    return Clarification(
        kind="choice",
        term=name,
        question=asked("code_set", word=name, options=", ".join(said(s) for s in sets)),
        options=[
            Option(
                label=said(s),
                description=asked("codes_option", options="", word=said(s)),
                refers=[
                    TermRef(table=s.table, column=c, values=[v])
                    for c, v in s.key
                    if v in _told(s, sets)
                ],
            )
            for s in sets
        ],
    )
