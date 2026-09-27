"""Two evaluations of the same cases, the active version's and a candidate's, scored under
one condition: what a promotion is decided on.

A candidate is evaluated without Ontop (the Ontop service serves the active version's
mapping only), so the active version's report is scored without it too: the QuerySpec
and the SQL the model writes, each on its own, and the cascade between the two alone,
worked out again from what each case kept. Only the cases scored in both count.
"""

from typing import Any

from pydantic import BaseModel

from knoria_api.evaluation import CaseResult, EvaluationReport, cascade

# The paths every report has scored on its own: Ontop is left out.
COMPARED = ["queryspec", "direct"]


class Score(BaseModel):
    answered: int
    matched: int


class Side(BaseModel):
    version: int
    key: str
    # The paths its evaluation ran, as it said (empty: kept before reports said so).
    ran: list[str]
    queryspec: Score
    direct: Score | None
    # QuerySpec, then the SQL the model writes when it passed the question on.
    cascade: Score


class Flip(BaseModel):
    id: str
    path: str  # queryspec | direct | cascade
    active: bool
    candidate: bool


class Comparison(BaseModel):
    # What both were scored under: the paths, the cases, whose gold.
    condition: dict[str, Any]
    active: Side
    candidate: Side
    flipped: list[Flip]


def _cascade(case: CaseResult) -> tuple[bool, bool]:
    engines = {"direct": case.direct} if case.direct else {}
    _, matched, answered = cascade(case.status, case.match, case.fallthrough, engines)
    return answered, matched


def _side(report: EvaluationReport, key: str, ids: list[str], direct: bool) -> Side:
    cases = {c.id: c for c in report.cases}
    kept = [cases[i] for i in ids]
    runs = [_cascade(c) for c in kept]
    return Side(
        version=report.knowledge_version,
        key=key,
        ran=report.paths,
        queryspec=Score(
            answered=sum(c.status == "answered" for c in kept), matched=sum(c.match for c in kept)
        ),
        direct=Score(
            answered=sum(bool(c.direct and c.direct.status == "answered") for c in kept),
            matched=sum(bool(c.direct and c.direct.match) for c in kept),
        )
        if direct
        else None,
        cascade=Score(answered=sum(a for a, _ in runs), matched=sum(m for _, m in runs)),
    )


def compare_reports(
    active: EvaluationReport,
    candidate: EvaluationReport,
    *,
    active_key: str = "",
    candidate_key: str = "",
) -> Comparison:
    if active.project_id != candidate.project_id:
        raise ValueError("두 평가의 프로젝트가 다릅니다.")
    before = {c.id: c for c in active.cases if c.status != "no_gold"}
    after = {c.id: c for c in candidate.cases if c.status != "no_gold"}
    ids = sorted(before.keys() & after.keys())
    # The SQL the model writes is compared only when both ran it for every case.
    direct = all(before[i].direct is not None and after[i].direct is not None for i in ids)
    gold_differs = sorted(
        i
        for i in ids
        if before[i].gold_sql and after[i].gold_sql and (before[i].gold_sql != after[i].gold_sql)
    )
    flipped = []
    for i in ids:
        pairs = {
            "queryspec": (before[i].match, after[i].match),
            "cascade": (_cascade(before[i])[1], _cascade(after[i])[1]),
        }
        if direct:
            pairs["direct"] = (
                bool(before[i].direct and before[i].direct.match),
                bool(after[i].direct and after[i].direct.match),
            )
        flipped += [
            Flip(id=i, path=path, active=a, candidate=b) for path, (a, b) in pairs.items() if a != b
        ]
    gold_by: dict[str, int] = {}
    for i in ids:
        gold_by[before[i].gold_by or "unknown"] = gold_by.get(before[i].gold_by or "unknown", 0) + 1
    condition = {
        "paths": COMPARED if direct else COMPARED[:1],
        "ontop": "excluded",
        "cascade": "queryspec then direct" if direct else "queryspec",
        "cases": len(ids),
        "only_active": sorted(before.keys() - after.keys()),
        "only_candidate": sorted(after.keys() - before.keys()),
        "gold_by": gold_by,
        "gold_differs": gold_differs,
    }
    return Comparison(
        condition=condition,
        active=_side(active, active_key, ids, direct),
        candidate=_side(candidate, candidate_key, ids, direct),
        flipped=flipped,
    )


def render(comparison: Comparison) -> list[str]:
    condition = comparison.condition
    total = condition["cases"]
    a, b = comparison.active, comparison.candidate
    lines = [
        f"v{a.version} (active) vs v{b.version} (candidate): {total} cases scored in both,"
        f" paths {' + '.join(condition['paths'])}, Ontop excluded",
    ]

    def row(name: str, x: Score | None, y: Score | None) -> None:
        if x is None or y is None:
            return
        delta = y.matched - x.matched
        lines.append(
            f"  {name:<10} EX {x.matched:>3}/{total} -> {y.matched:>3}/{total}  ({delta:+d})"
            f"   answered {x.answered} -> {y.answered}"
        )

    row("queryspec", a.queryspec, b.queryspec)
    row("direct", a.direct, b.direct)
    row("cascade", a.cascade, b.cascade)
    for flip in comparison.flipped:
        mark = "gained" if flip.candidate else "lost"
        lines.append(f"    {mark:<6} {flip.path:<10} {flip.id}")
    for name in ("only_active", "only_candidate", "gold_differs"):
        if condition[name]:
            lines.append(f"  {name}: {', '.join(condition[name])}")
    if set(condition["gold_by"]) - {"customer"}:
        lines.append("  (gold not written by the customer is not independent of this system)")
    return lines
