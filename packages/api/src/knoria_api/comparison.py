"""Two evaluations of the same cases, the active version's and a candidate's, scored under
one condition: what a promotion is decided on.

Each path both reports ran for every case is scored on its own: the QuerySpec, Ontop
(the Ontop service serves the version asked for, a candidate's too; a report made before
it did has none for a candidate) and the SQL the model writes; and the cascade between
them, worked out again from what each case kept. A path one of them lacks is left out of
both. Only the cases scored in both count.
"""

from typing import Any

from pydantic import BaseModel

from knoria_api.evaluation import CaseResult, EvaluationReport, cascade

# The paths a report scores on its own, in the cascade's order.
COMPARED = ["queryspec", "ontop", "direct"]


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
    # QuerySpec, then Ontop and the SQL the model writes (those compared) when it passed
    # the question on.
    cascade: Score
    ontop: Score | None = None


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


def _cascade(case: CaseResult, paths: list[str]) -> tuple[bool, bool]:
    ran = {"ontop": case.ontop, "direct": case.direct}
    engines = {p: e for p in paths if (e := ran.get(p)) is not None}
    _, matched, answered = cascade(case.status, case.match, case.fallthrough, engines)
    return answered, matched


def _score(results: list[Any]) -> Score:
    return Score(
        answered=sum(bool(r and r.status == "answered") for r in results),
        matched=sum(bool(r and r.match) for r in results),
    )


def _side(report: EvaluationReport, key: str, ids: list[str], paths: list[str]) -> Side:
    cases = {c.id: c for c in report.cases}
    kept = [cases[i] for i in ids]
    runs = [_cascade(c, paths) for c in kept]
    direct = "direct" in paths
    return Side(
        version=report.knowledge_version,
        key=key,
        ran=report.paths,
        queryspec=Score(
            answered=sum(c.status == "answered" for c in kept), matched=sum(c.match for c in kept)
        ),
        direct=_score([c.direct for c in kept]) if direct else None,
        ontop=_score([c.ontop for c in kept]) if "ontop" in paths else None,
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
    # A later path is compared only when both ran it for every case.
    paths = ["queryspec"] + [
        p
        for p in COMPARED[1:]
        if all(getattr(before[i], p) is not None and getattr(after[i], p) is not None for i in ids)
    ]
    gold_differs = sorted(
        i
        for i in ids
        if before[i].gold_sql and after[i].gold_sql and (before[i].gold_sql != after[i].gold_sql)
    )
    flipped = []
    for i in ids:
        pairs = {
            "queryspec": (before[i].match, after[i].match),
            "cascade": (_cascade(before[i], paths)[1], _cascade(after[i], paths)[1]),
        }
        for p in paths[1:]:
            a, b = getattr(before[i], p), getattr(after[i], p)
            pairs[p] = (bool(a and a.match), bool(b and b.match))
        flipped += [
            Flip(id=i, path=path, active=a, candidate=b) for path, (a, b) in pairs.items() if a != b
        ]
    gold_by: dict[str, int] = {}
    for i in ids:
        gold_by[before[i].gold_by or "unknown"] = gold_by.get(before[i].gold_by or "unknown", 0) + 1
    condition = {
        "paths": paths,
        "ontop": "included" if "ontop" in paths else "excluded",
        "cascade": " then ".join(paths),
        "cases": len(ids),
        "only_active": sorted(before.keys() - after.keys()),
        "only_candidate": sorted(after.keys() - before.keys()),
        "gold_by": gold_by,
        "gold_differs": gold_differs,
    }
    return Comparison(
        condition=condition,
        active=_side(active, active_key, ids, paths),
        candidate=_side(candidate, candidate_key, ids, paths),
        flipped=flipped,
    )


def render(comparison: Comparison) -> list[str]:
    condition = comparison.condition
    total = condition["cases"]
    a, b = comparison.active, comparison.candidate
    lines = [
        f"v{a.version} (active) vs v{b.version} (candidate): {total} cases scored in both,"
        f" paths {' + '.join(condition['paths'])}, Ontop {condition['ontop']}",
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
    row("ontop", a.ontop, b.ontop)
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
