"""The note-code table a plan-shape flip carries (e5, 2026-10-02): for each pinned spec the
plan answers as the shape alone, phase 1's note codes beside the plan's reader notes (its
head and notes), each difference classed. A note phase 1 says and the plan does not blocks
the flip, unless the plan says it in its basis (how it was computed, render.Said) or in
another code of the same meaning; one only the plan says to the reader is checked against
the plan's SQL where a check is known, and listed to be read where none is. The plan's
basis notes are listed apart: they are said in the answer's read, not to the reader.

Only codes and counts are printed: no value, no table or column name. The specs are the
ones evaluation reports kept (their `cases[].spec`), read over the knowledge snapshot they
were asked of, as the answer path reads them (settle, then the sense of time).

    uv run python scripts/flip_evidence.py --shape single --today 2026-10-01 \\
        --project SNAPSHOT.json 'REPORTS-GLOB' [--project SNAPSHOT.json 'GLOB' ...]

A flip carries this table with the shadow gate (knoria_ops shadow-report --gate: 100 specs
of the shape on the build to be switched, or every stored one replayed when fewer exist,
with the failure rate's 95% bound, 3/n), the golden corpus's rows of the shape on both
compilers, and the mutation gate on the switching commit (scripts/mutation_gate.py).
"""

import argparse
import glob
import json
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from knoria_core.knowledge.model import STORED, KnowledgeSnapshot
from knoria_core.query.compiler import compile_spec
from knoria_core.query.notes import Note
from knoria_core.query.plan import PlanCompiled, compile_plan
from knoria_core.query.plan.shadow import shapes_of
from knoria_core.query.settle import by_sense, settle
from knoria_core.query.spec import QuerySpec

# Codes of one meaning, whichever compiler says which: one fact, one note.
ONE_MEANING: tuple[frozenset[str], ...] = (
    # The data's newest day before the period's end: by the buckets after it, or by the
    # days the value is of (render._one_cover says one, by the answer's time axis).
    frozenset({"empty.after_newest", "period.covered_until"}),
)
# Codes of one meaning: what phase 1 says (key) the plan says in the codes beside it.
SAME_MEANING: dict[str, frozenset[str]] = {
    # A period on another date of a partitioned table: phase 1 says it widened the
    # partitions by the lag; the plan says the lag it read them by (render._window_notes).
    "period.partition_lag": frozenset({"scan.lag"}),
    **{code: one - {code} for one in ONE_MEANING for code in one},
}


def _days_in(sql: str, note: Note) -> bool:
    start, end = str(note.params.get("start", "")), str(note.params.get("end", ""))
    return all(any(f in sql for f in (d, d.replace("-", ""))) for d in (start, end))


def _both_forms(sql: str, note: Note) -> bool:
    return "'%Y%m%d'" in sql and "1, 10)" in sql


# How a note only the plan says is checked against the plan's SQL.
TRUE_IN_SQL: dict[str, Callable[[str, Note], bool]] = {
    "period.range": _days_in,  # its days are the ones read
    "scan.lag": _days_in,  # its partitions are the ones read
    "date.form_unmeasured": _both_forms,  # a text date read in either form
}


@dataclass
class Table:
    specs: int = 0
    lost: Counter[str] = field(default_factory=Counter)
    same: Counter[tuple[str, str]] = field(default_factory=Counter)
    # One meaning the plan says twice, in two codes, phase 1 in neither: counted once
    # gained, the second here (a doubled note, not a same-meaning pair of the compilers).
    twice: Counter[tuple[str, str]] = field(default_factory=Counter)
    gained: Counter[tuple[str, str]] = field(default_factory=Counter)
    # Phase 1's reader notes the plan says in its basis, and the plan's basis notes.
    to_basis: Counter[str] = field(default_factory=Counter)
    basis: Counter[str] = field(default_factory=Counter)

    @property
    def blocks(self) -> bool:
        return bool(self.lost)

    def lines(self, shape: str) -> list[str]:
        out = [f"{self.specs} specs the plan answers as {shape}"]
        out.append(f"lost (phase 1 says, the plan not): {sum(self.lost.values())}")
        out += [f"  {code}: {n}" for code, n in sorted(self.lost.items())]
        out.append(f"same meaning, another code: {sum(self.same.values())}")
        out += [f"  {a} -> {b}: {n}" for (a, b), n in sorted(self.same.items())]
        if self.twice:
            out.append(f"said twice by the plan, one meaning: {sum(self.twice.values())}")
            out += [f"  {a} + {b}: {n}" for (a, b), n in sorted(self.twice.items())]
        out.append(
            "moved to the basis (phase 1 says, the plan in its read): "
            f"{sum(self.to_basis.values())}"
        )
        out += [f"  {code}: {n}" for code, n in sorted(self.to_basis.items())]
        out.append(
            f"gained (the plan says to the reader, phase 1 not): {sum(self.gained.values())}"
        )
        out += [f"  {code} {how}: {n}" for (code, how), n in sorted(self.gained.items())]
        out.append(f"basis (said in the answer's read, listed only): {sum(self.basis.values())}")
        out += [f"  {code}: {n}" for code, n in sorted(self.basis.items())]
        out.append("verdict: " + ("BLOCKED by a lost note" if self.blocks else "no note lost"))
        return out


def compare(first: list[Note], planned: PlanCompiled, table: Table) -> None:
    """One spec's notes, phase 1's and the plan's, counted into `table`."""
    mine = Counter(n.code for n in first)
    said = [*planned.head, *planned.notes]
    theirs = Counter(n.code for n in said)
    basis = Counter(n.code for n in getattr(planned, "basis", ()))
    table.basis.update(basis)
    gained = theirs - mine
    for code, n in (mine - theirs).items():
        other = next((c for c in SAME_MEANING.get(code, ()) if gained[c]), None)
        if other is not None:
            table.same[(code, other)] += n
            gained[other] -= n
        elif basis[code] or any(basis[c] for c in SAME_MEANING.get(code, ())):
            table.to_basis[code] += n
        else:
            table.lost[code] += n
    for one in ONE_MEANING:
        # One fact the plan says twice, in two codes: once gained, the second doubled.
        said_twice = sorted(c for c in one if gained[c])
        for other in said_twice[1:]:
            table.twice[(said_twice[0], other)] += gained[other]
            gained[other] = 0
    for code in +gained:
        check = TRUE_IN_SQL.get(code)
        for note in [n for n in said if n.code == code][: gained[code]]:
            if check is None:
                how = "unchecked: read it"
            else:
                how = "true in the SQL" if check(planned.sql, note) else "NOT in the SQL"
            table.gained[(code, how)] += 1


def specs(pattern: str) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Each answerable spec the reports kept, once."""
    seen: set[str] = set()
    for path in sorted(glob.glob(pattern)):
        for case in json.loads(Path(path).read_text(encoding="utf-8"))["cases"]:
            raw = case.get("spec")
            raw = json.loads(raw) if isinstance(raw, str) else raw
            if not raw or not raw.get("answerable"):
                continue
            key = json.dumps(raw, sort_keys=True)
            if key not in seen:
                seen.add(key)
                yield case, raw


def tabulate(
    snapshot: KnowledgeSnapshot, pattern: str, shape: str, today: date, table: Table
) -> None:
    for case, raw in specs(pattern):
        reading = by_sense(snapshot, settle(snapshot, QuerySpec.model_validate(raw)))
        if reading.refused:
            continue
        question = case.get("question")
        try:
            first = compile_spec(snapshot, reading.spec, question)
            planned = compile_plan(
                snapshot, reading.spec, today_is=today, question=question, sense_read=reading.read
            )
        except Exception:  # either refuses it: the shape's switch does not answer it
            continue
        if shapes_of(planned) != {shape}:
            continue
        table.specs += 1
        compare(first.notes, planned, table)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shape", required=True)
    parser.add_argument("--today", type=date.fromisoformat, required=True)
    parser.add_argument("--project", nargs=2, action="append", metavar=("SNAPSHOT", "REPORTS"))
    args = parser.parse_args(argv)
    table = Table()
    for snapshot_path, pattern in args.project or []:
        snapshot = KnowledgeSnapshot.model_validate(
            json.loads(Path(snapshot_path).read_text(encoding="utf-8")), context=STORED
        )
        tabulate(snapshot, pattern, args.shape, args.today, table)
    print("\n".join(table.lines(args.shape)))
    return 1 if table.blocks else 0


if __name__ == "__main__":
    sys.exit(main())
