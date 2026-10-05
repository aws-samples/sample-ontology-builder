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
        --project SNAPSHOT.json 'REPORTS-GLOB' [--project SNAPSHOT.json 'GLOB' ...] \\
        [--expect-project ID --expect-version N, once per --project, in its order]

Each snapshot is said by its own project, version and size (snapshot_file), and refused
when it is not the one expected. A project whose specs its snapshot does not know (a
metric, table or column unknown) past UNKNOWN_SHARE stops the run with the count: the
snapshot is not the one the reports were asked of, and its table would be of the rest.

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

from snapshot_file import load_snapshot_file

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query import refusals
from knoria_core.query.compiler import compile_spec
from knoria_core.query.notes import Note
from knoria_core.query.plan import PlanCompiled, compile_plan
from knoria_core.query.plan.errors import PlanBug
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
    # The plan's own bugs (PlanBug) on a spec read, whatever its shape would have been: a
    # crash, never a refusal (2026-10-05: counted as refused, one went unseen).
    crashed: Counter[str] = field(default_factory=Counter)

    @property
    def blocks(self) -> bool:
        return bool(self.lost or self.crashed)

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
        out.append(f"crashed (the plan's PlanBug, any shape): {sum(self.crashed.values())}")
        out += [f"  {code}: {n}" for code, n in sorted(self.crashed.items())]
        verdict = (
            "BLOCKED by a lost note"
            if self.lost
            else "BLOCKED by a PlanBug"
            if self.crashed
            else "no note lost"
        )
        out.append("verdict: " + verdict)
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
    """Each answerable spec the reports kept, once: two that differ only in their words
    (reason, chat, unsupported) are one spec, as the shape corpus and the replay lists
    count them (b6's key)."""
    seen: set[str] = set()
    for path in sorted(glob.glob(pattern)):
        for case in json.loads(Path(path).read_text(encoding="utf-8"))["cases"]:
            raw = case.get("spec")
            raw = json.loads(raw) if isinstance(raw, str) else raw
            if not raw or not raw.get("answerable"):
                continue
            key = json.dumps(
                {k: v for k, v in raw.items() if k not in ("reason", "chat", "unsupported")},
                sort_keys=True,
            )
            if key not in seen:
                seen.add(key)
                yield case, raw


# The refusals that say the snapshot does not know what a spec names (derived from the
# table, never listed), and how many of a project's specs may say one before the snapshot
# is taken for the wrong one.
UNKNOWN = frozenset(code for code in refusals.KO if code.endswith(".unknown"))
UNKNOWN_SHARE = 0.2


def tabulate(
    snapshot: KnowledgeSnapshot, pattern: str, shape: str, today: date, table: Table
) -> None:
    read = 0
    unknown: Counter[str] = Counter()
    for case, raw in specs(pattern):
        read += 1
        reading = by_sense(snapshot, settle(snapshot, QuerySpec.model_validate(raw)))
        if reading.refused:
            continue
        question = case.get("question")
        try:
            first = compile_spec(snapshot, reading.spec, question)
            planned = compile_plan(
                snapshot, reading.spec, today_is=today, question=question, sense_read=reading.read
            )
        except PlanBug as error:  # the plan's own bug: a crash, said apart, never dropped
            table.crashed[error.code] += 1
            continue
        except Exception as error:  # either refuses it: the shape's switch does not answer it
            code = getattr(error, "code", "")
            if code in UNKNOWN:
                unknown[code] += 1
            continue
        # A set of shapes, comma-joined (first_last,over): a pair flips as one.
        if shapes_of(planned) != set(shape.split(",")):
            continue
        table.specs += 1
        compare(first.notes, planned, table)
    if read and sum(unknown.values()) > UNKNOWN_SHARE * read:
        said = ", ".join(f"{code} {n}" for code, n in sorted(unknown.items()))
        raise SystemExit(
            f"{sum(unknown.values())} of {read} specs of {pattern} name what "
            f"{snapshot.project_id} v{snapshot.version} does not know ({said}): "
            "is it the snapshot the reports were asked of?"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shape", required=True)
    parser.add_argument("--today", type=date.fromisoformat, required=True)
    parser.add_argument("--project", nargs=2, action="append", metavar=("SNAPSHOT", "REPORTS"))
    parser.add_argument("--expect-project", action="append", default=[], metavar="ID")
    parser.add_argument("--expect-version", action="append", default=[], type=int, metavar="N")
    args = parser.parse_args(argv)
    projects = args.project or []
    for given in (args.expect_project, args.expect_version):
        if given and len(given) != len(projects):
            parser.error("--expect-project and --expect-version: one per --project, or none")
    table = Table()
    for i, (snapshot_path, pattern) in enumerate(projects):
        snapshot = load_snapshot_file(
            snapshot_path,
            expect_project=args.expect_project[i] if args.expect_project else None,
            expect_version=args.expect_version[i] if args.expect_version else None,
        )
        tabulate(snapshot, pattern, args.shape, args.today, table)
    print("\n".join(table.lines(args.shape)))
    return 1 if table.blocks else 0


if __name__ == "__main__":
    sys.exit(main())
