"""Two models reading the same web pages the way documents are read (one call a segment,
core.documents.reading.read_segment, its quotes checked by core.documents.extract's
validate), for docs/web-sources/STRATEGY.md §8: which model reads which tier.

The pages are a web-probe's (knoria_ops web-probe): a seeded sample of each tier, from
its collection folder, each prepared as the collection import prepares it (front matter,
packed sections, the file's context). Each page is read by the reference model, by the
candidate, and (the first --repeat a tier) by the reference again: the reference's own
repeatability is the ceiling the candidate's recall is held to. Every answer is kept on
disk (--out), so a second run asks only what is missing; the spend has a ceiling in code
(model_budget.Budgeted).

    env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/web_reading_bench.py \\
        --probe docs/local/web-probe/<host> --out docs/local/web-probe/<host>/phase1

`--score` only scores what is kept.
"""

import argparse
import json
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from model_budget import Budgeted, BudgetSpent

REFERENCE = "global.anthropic.claude-sonnet-5-5"
CANDIDATE = "global.anthropic.claude-haiku-5-5"
SEED = "web-reading-bench-1"
# A span overlapping another by this share of the shorter is the same place.
OVERLAP = 0.3


def _sample(probe: Path, tiers: list[str], per_tier: int) -> list[dict[str, Any]]:
    from core.web.collection import file_of

    rows = [json.loads(line) for line in (probe / "pages.jsonl").open(encoding="utf-8")]
    picked = []
    for tier in tiers:
        members = sorted(
            (r for r in rows if r["tier"] == tier and not r["duplicate_of"]),
            key=lambda r: str(r["url"]),
        )
        for row in members:
            row["file"] = file_of(row["url"])
        members = [r for r in members if (probe / "collection" / r["file"]).exists()]
        chosen = random.Random(f"{SEED}-{tier}").sample(members, min(per_tier, len(members)))
        picked += [{**r, "rank": n} for n, r in enumerate(chosen)]
    return picked


def _segments(probe: Path, row: dict[str, Any]) -> list[Any]:
    """The page's segments as the collection import makes them (document_pipeline's
    prepare of a collection file)."""
    from core.documents.bundle import bounded, frontmatter
    from core.documents.bundle_reading import read_bundle_document

    data = (probe / "collection" / row["file"]).read_bytes()
    prepared = read_bundle_document("text/markdown", data, row["file"])
    assert prepared is not None
    metadata = bounded(frontmatter(data)[0])
    for part in prepared.segments:
        part.title = f"{row['title']} · {part.title}"
        part.document_context = {
            **part.document_context,
            "path": row["file"],
            "document_type": "document",
            **{f"metadata.{k}": v for k, v in metadata.items()},
        }
    return prepared.segments


@dataclass
class _Recorder:
    """The client the reading calls, counting each call's tokens and time."""

    client: Any
    usage: list[dict[str, Any]]

    def converse(self, **request: Any) -> Any:
        started = time.monotonic()
        response = self.client.converse(**request)
        self.usage.append(
            {"usage": response.get("usage", {}), "seconds": time.monotonic() - started}
        )
        return response


def _read(client: Any, model: str, segments: list[Any], language: str) -> dict[str, Any]:
    from core.bedrock import tokens_of, usd
    from core.documents.extract import ontology_context, validate
    from core.documents.reading import read_segment

    usage: list[dict[str, Any]] = []
    recorder = _Recorder(client, usage)
    started = time.monotonic()
    whole = len(segments) == 1
    kept: dict[str, list[dict[str, Any]]] = {"entities": [], "relations": [], "statements": []}
    rejected: list[str] = []
    asked = 0
    for number, segment in enumerate(segments):
        reading = read_segment(
            segment, ontology_context(None), recorder.converse, model, whole, language
        )
        for piece_number, (pieces, extraction) in enumerate(reading.pieces):
            asked += (
                sum(len(e.mentions) + len(e.attributes) for e in extraction.entities)
                + len(extraction.relations)
                + len(extraction.statements)
            )
            checked = validate(extraction, pieces, set(), set(), f"s{number}p{piece_number}")
            rejected += checked.rejected
            names = {e.id: e.name for e in checked.entities}
            kept["entities"] += [{"name": e.name, "aliases": e.aliases} for e in checked.entities]
            kept["relations"] += [
                {
                    "subject": names.get(r.subject, ""),
                    "predicate": r.predicate,
                    "object": names.get(r.object, ""),
                }
                for r in checked.relations
            ]
            kept["statements"] += [
                {
                    "kind": s.kind,
                    "term": s.term,
                    "text": s.text,
                    "segment": s.evidence.segment,
                    "start": s.evidence.start,
                    "end": s.evidence.end,
                    "quote": s.evidence.quote,
                }
                for s in checked.statements
            ]
    tokens = [tokens_of(u["usage"]) for u in usage]
    summed = {k: sum(t.get(k, 0) for t in tokens) for k in tokens[0]} if tokens else {}
    return {
        "model": model,
        "segments": len(segments),
        "calls": len(usage),
        "tokens": summed,
        "usd": round(sum(usd(t, model) or 0.0 for t in tokens), 4),
        "seconds": round(time.monotonic() - started, 1),
        "call_seconds": round(sum(u["seconds"] for u in usage), 1),
        "asked": asked,
        "rejected": rejected,
        "grounding_failures": sum(1 for r in rejected if "없는 인용" in r),
        **kept,
    }


def _key(row: dict[str, Any], label: str) -> str:
    return re.sub(r"[^\w-]+", "-", f"{row['tier']}-{row['rank']:02d}-{label}")


def run(args: argparse.Namespace) -> None:
    from adapters.models.document_pipeline import document_client

    probe, out = Path(args.probe), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = [
        r for r in _sample(probe, args.tiers.split(","), args.per_tier) if r["rank"] < args.ranks
    ]
    (out / "sample.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")
    client = Budgeted(document_client(), args.max_usd)
    jobs = []
    for row in rows:
        labels = ["reference", "candidate"] + (["repeat"] if row["rank"] < args.repeat else [])
        for label in labels:
            if not (out / f"{_key(row, label)}.json").exists():
                jobs.append((row, label))
    print(f"{len(rows)} pages, {len(jobs)} readings to make, ceiling ${args.max_usd}")

    def one(job: tuple[dict[str, Any], str]) -> None:
        row, label = job
        model = args.candidate if label == "candidate" else REFERENCE
        try:
            read = _read(client, model, _segments(probe, row), args.language)
        except BudgetSpent:
            raise
        except Exception as error:  # a reading that failed is kept as failed, said why
            read = {"model": model, "failed": f"{type(error).__name__}: {error}"[:500]}
        read.update({"url": row["url"], "tier": row["tier"], "label": label})
        (out / f"{_key(row, label)}.json").write_text(
            json.dumps(read, ensure_ascii=False, indent=1), "utf-8"
        )
        print(
            f"  {row['tier']} {row['rank']:02d} {label:9} {read.get('calls', 0)} calls "
            f"${read.get('usd', 0)} (spent ${client.spent:.2f})",
            flush=True,
        )

    try:
        if jobs:
            one(jobs[0])  # the prompt's first write alone
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(one, jobs[1:]))
    except BudgetSpent as spent:
        print(f"stopped: {spent}")
    print(f"spent ${client.spent:.2f} in {client.calls} calls")


# The scoring (STRATEGY.md §8's rule, written before the readings were made).


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.casefold()).split())


def _same_place(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a["segment"] != b["segment"]:
        return False
    overlap = min(a["end"], b["end"]) - max(a["start"], b["start"])
    shorter = min(a["end"] - a["start"], b["end"] - b["start"]) or 1
    return overlap / shorter >= OVERLAP or _norm(a["quote"]) == _norm(b["quote"])


def _matches(ref: dict[str, Any], got: dict[str, Any]) -> dict[str, tuple[int, int]]:
    """Of the reference's items, how many the other reading has: (found, of)."""
    definitions = [s for s in ref["statements"] if s["kind"] == "definition"]
    theirs = [s for s in got["statements"] if s["kind"] == "definition"]
    found_def = sum(
        1
        for d in definitions
        if any(
            (_norm(d["term"]) and _norm(d["term"]) == _norm(t["term"])) or _same_place(d, t)
            for t in theirs
        )
    )
    found_any = sum(1 for d in definitions if any(_same_place(d, t) for t in got["statements"]))
    found_st = sum(
        1 for s in ref["statements"] if any(_same_place(s, t) for t in got["statements"])
    )
    names = {_norm(n) for e in got["entities"] for n in [e["name"], *e["aliases"]]}
    found_ent = sum(
        1 for e in ref["entities"] if any(_norm(n) in names for n in [e["name"], *e["aliases"]])
    )
    pairs = {(_norm(r["subject"]), _norm(r["object"])) for r in got["relations"]}
    found_rel = sum(
        1 for r in ref["relations"] if (_norm(r["subject"]), _norm(r["object"])) in pairs
    )
    return {
        "definitions": (found_def, len(definitions)),
        "definitions_any_kind": (found_any, len(definitions)),
        "statements": (found_st, len(ref["statements"])),
        "entities": (found_ent, len(ref["entities"])),
        "relations": (found_rel, len(ref["relations"])),
    }


def _recall(pairs: list[tuple[int, int]]) -> float | None:
    of = sum(b for _, b in pairs)
    return round(sum(a for a, _ in pairs) / of, 3) if of else None


def _ratio_bound(
    candidate: list[tuple[int, int]], ceiling: list[tuple[int, int]], draws: int = 2000
) -> float | None:
    """The 5th percentile of recall(candidate)/recall(ceiling), pages resampled."""
    rng = random.Random(SEED)
    ratios = []
    for _ in range(draws):
        c = [candidate[rng.randrange(len(candidate))] for _ in candidate]
        s = [ceiling[rng.randrange(len(ceiling))] for _ in ceiling]
        rc, rs = _recall(c), _recall(s)
        if rc is not None and rs:
            ratios.append(rc / rs)
    if not ratios:
        return None
    ratios.sort()
    return round(ratios[int(0.05 * len(ratios))], 3)


def score(args: argparse.Namespace) -> dict[str, Any]:
    out = Path(args.out)
    kept: dict[tuple[str, str], dict[str, Any]] = {}
    for path in out.glob("*.json"):
        if path.name in {"sample.json", "scores.json"}:
            continue
        read = json.loads(path.read_text("utf-8"))
        kept[(read["url"], read["label"])] = read
    by_tier: dict[str, Any] = {}
    for tier in args.tiers.split(","):
        urls = sorted({u for (u, _), r in kept.items() if r["tier"] == tier})
        good = [
            u
            for u in urls
            if all(
                "failed" not in kept.get((u, x), {"failed": 1}) for x in ("reference", "candidate")
            )
        ]
        found: dict[str, dict[str, list[tuple[int, int]]]] = {"candidate": {}, "repeat": {}}
        for label in found:
            for url in good:
                other = kept.get((url, label))
                if other is None or "failed" in other:
                    continue
                for metric, pair in _matches(kept[(url, "reference")], other).items():
                    found[label].setdefault(metric, []).append(pair)
        totals: dict[str, Any] = {}
        for label in ("reference", "candidate", "repeat"):
            reads = [
                kept[(u, label)]
                for u in good
                if (u, label) in kept and "failed" not in kept[(u, label)]
            ]
            totals[label] = {
                "pages": len(reads),
                "usd": round(sum(r["usd"] for r in reads), 3),
                "seconds_per_page": round(sum(r["seconds"] for r in reads) / max(1, len(reads)), 1),
                "input_tokens": sum(r["tokens"].get("input", 0) for r in reads),
                "output_tokens": sum(r["tokens"].get("output", 0) for r in reads),
                "definitions": sum(
                    1 for r in reads for s in r["statements"] if s["kind"] == "definition"
                ),
                "statements": sum(len(r["statements"]) for r in reads),
                "entities": sum(len(r["entities"]) for r in reads),
                "relations": sum(len(r["relations"]) for r in reads),
                "grounding_failures": sum(r["grounding_failures"] for r in reads),
                "rejected": sum(len(r["rejected"]) for r in reads),
                "asked": sum(r["asked"] for r in reads),
            }
            asked = totals[label]["asked"]
            totals[label]["grounding_failure_rate"] = (
                round(totals[label]["grounding_failures"] / asked, 4) if asked else None
            )
        recall = {
            label: {m: _recall(p) for m, p in metrics.items()} for label, metrics in found.items()
        }
        # The ceiling's pages: the candidate's recall on the same pages, for the ratio.
        repeat_urls = [
            u for u in good if (u, "repeat") in kept and "failed" not in kept[(u, "repeat")]
        ]
        same = {
            m: [_matches(kept[(u, "reference")], kept[(u, "candidate")])[m] for u in repeat_urls]
            for m in ("definitions", "statements")
        }
        by_tier[tier] = {
            "pages": len(good),
            "failed": [u for u in urls if u not in good],
            "totals": totals,
            "recall": recall,
            "candidate_on_repeat_pages": {m: _recall(p) for m, p in same.items()},
            "definition_ratio_bound": _ratio_bound(
                found["candidate"].get("definitions", []), found["repeat"].get("definitions", [])
            )
            if found["repeat"].get("definitions")
            else None,
        }
    (out / "scores.json").write_text(json.dumps(by_tier, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(by_tier, ensure_ascii=False, indent=1))
    return by_tier


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", required=True, help="a web-probe's --out folder")
    parser.add_argument("--out", required=True, help="where the readings are kept")
    parser.add_argument("--tiers", default="A,B,C")
    parser.add_argument("--per-tier", type=int, default=30)
    parser.add_argument(
        "--repeat", type=int, default=10, help="pages a tier read twice by the reference"
    )
    parser.add_argument("--language", default="ko")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-usd", type=float, default=25.0)
    parser.add_argument("--score", action="store_true", help="only score what is kept")
    parser.add_argument("--candidate", default=CANDIDATE, help="the candidate model's id")
    parser.add_argument(
        "--ranks", type=int, default=10_000, help="read only each tier's first N of the sample"
    )
    args = parser.parse_args()
    if not args.score:
        run(args)
    score(args)
    sys.exit(0)


if __name__ == "__main__":
    main()
