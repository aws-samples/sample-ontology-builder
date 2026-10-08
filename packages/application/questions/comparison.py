"""Two evaluations of the same cases, the active version's and a candidate's, scored under
one condition: what a promotion is decided on.

Each path both reports ran for every case is scored on its own: the QuerySpec, Ontop
(the Ontop service serves the version asked for, a candidate's too; a report made before
it did has none for a candidate) and the SQL the model writes; and the cascade between
them, worked out again from what each case kept. A path one of them lacks is left out of
both. Only the cases scored in both count.

Each answer is judged by the comparison by type (match_v2) where its report read it so,
by the six-digit one (match) where it did not: the condition says which it was.
"""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel

from application.questions.evaluation import (
    CaseResult,
    EngineResult,
    EvaluationReport,
    cascade_by_type,
    verdict,
)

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
    _, matched, answered = cascade_by_type(case, paths)
    return answered, matched


def _score(results: Sequence[CaseResult | EngineResult | None]) -> Score:
    return Score(
        answered=sum(bool(r and r.status == "answered") for r in results),
        matched=sum(verdict(r) for r in results),
    )


def _read_by_type(cases: list[CaseResult], paths: list[str]) -> bool:
    """Whether any of these cases' answers on `paths` was judged by the comparison by type."""
    return any(
        r is not None and r.match_v2 is not None
        for c in cases
        for r in (c, *(getattr(c, p) for p in paths[1:]))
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
        queryspec=_score(kept),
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
    other_days: bool = False,
    other_builds: bool = False,
) -> Comparison:
    if active.project_id != candidate.project_id:
        raise ValueError("두 평가의 프로젝트가 다릅니다.")
    # Asked on different days, relative dates ("어제") read differently on each side: not
    # compared as alike unless the operator says so (other_days).
    if active.today and candidate.today and active.today != candidate.today and not other_days:
        raise ValueError(
            f"두 평가를 물은 날이 다릅니다({active.today} / {candidate.today}). "
            "같은 날로 다시 평가하거나(--today), 다른 날끼리 비교함을 밝히세요(--other-days)."
        )
    # Run on different builds, a flip may be the code's, not the knowledge's: not compared
    # as alike unless the operator says so (other_builds). A report naming none (kept
    # before the build was said) compares as before, said in the condition.
    builds = [active.commit, candidate.commit]
    if all(builds) and builds[0] != builds[1] and not other_builds:
        raise ValueError(
            f"두 평가를 돌린 빌드가 다릅니다({builds[0][:12]} / {builds[1][:12]}). "
            "같은 빌드로 다시 평가하거나, 다른 빌드끼리 비교함을 밝히세요(--other-builds)."
        )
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
            "queryspec": (verdict(before[i]), verdict(after[i])),
            "cascade": (_cascade(before[i], paths)[1], _cascade(after[i], paths)[1]),
        }
        for p in paths[1:]:
            a, b = getattr(before[i], p), getattr(after[i], p)
            pairs[p] = (verdict(a), verdict(b))
        flipped += [
            Flip(id=i, path=path, active=a, candidate=b) for path, (a, b) in pairs.items() if a != b
        ]
    gold_by: dict[str, int] = {}
    for i in ids:
        gold_by[before[i].gold_by or "unknown"] = gold_by.get(before[i].gold_by or "unknown", 0) + 1
    by_type = [_read_by_type([c[i] for i in ids], paths) for c in (before, after)]
    condition = {
        # Whose verdict scored them: by type (v2), six-digit (v1), or each report its own
        # when only one was read by type (mixed).
        "verdict": "v2" if all(by_type) else "mixed" if any(by_type) else "v1",
        "paths": paths,
        "ontop": "included" if "ontop" in paths else "excluded",
        "cascade": " then ".join(paths),
        "cases": len(ids),
        "only_active": sorted(before.keys() - after.keys()),
        "only_candidate": sorted(after.keys() - before.keys()),
        "gold_by": gold_by,
        "gold_differs": gold_differs,
        # Runs asked on different days, compared because the operator said so: kept with
        # the comparison (and the promotion decided on it).
        "other_days": bool(
            other_days and active.today and candidate.today and active.today != candidate.today
        ),
        # The builds each ran on ("" unknown), and whether the operator compared two.
        "builds": builds,
        "other_builds": bool(other_builds and all(builds) and builds[0] != builds[1]),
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
        f" paths {' + '.join(condition['paths'])}, Ontop {condition['ontop']},"
        f" verdict {condition.get('verdict', 'v1')}",
    ]
    if condition.get("verdict") == "mixed":
        lines.append("  (one report was not read by type: its answers are judged by v1)")
    if condition.get("other_days"):
        lines.append("  (asked on different days, compared as the operator said: --other-days)")
    if condition.get("other_builds"):
        builds = " / ".join(c[:12] for c in condition["builds"])
        lines.append(f"  (run on different builds, {builds}, as the operator said: --other-builds)")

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
