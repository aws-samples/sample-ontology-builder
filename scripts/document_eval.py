"""How much of what documents say the document reading gets: a gold set of documents, each
with what it states (definitions, rules, facts) and names (entities), read the way the
worker reads them (core.documents: prepare, page analysis, extraction, quote validation),
then scored against the gold.

    mise exec -- uv run python scripts/document_eval.py \
        --gold docs/local/document-eval/gold-r1 \
        --snapshots docs/local/document-eval/snapshots \
        --rendered docs/local/document-eval/rendered \
        --out docs/local/document-eval/runs/<name>

The gold (`cases.jsonl`, one document a line):
    {"file": "files/x.pdf", "media_type": "...", "snapshot": "<name>",
     "statements": [{"id", "term": [names], "must": ["a|b", ...], "kinds": [...]}],
     "entities": [{"id", "names": [...], "has": ["token", ...]}]}
A statement is found when one extracted statement holds every `must` token (an `a|b`
token: either) in its term, text or quote, and, when `term` is given, names one of them.
It is "captured" when the tokens are in any one extracted item (a statement, an entity's
attribute, a relation's quote): said somewhere the graph keeps. An entity is found when
one extracted entity's name or alias is one of `names`, and every `has` token is in its
name, aliases or attributes.

The project's knowledge (`--snapshots/<name>.json`, a KnowledgeSnapshot) is what the
extraction reads the document into, as the worker's does. Office files are read with
their rendered pages when `--rendered/<file stem>.pdf` is there (the renderer's output),
as the worker reads them; otherwise natively. A page with no text layer (a scan, a photo)
is read by the vision model as the worker reads it, with no OCR lines beside it (the OCR
function gives the boxes; the words are the model's either way).

Model calls go to the profile's Bedrock (Claude alone, model_account.as_profile), at most
`--budget` of them.
"""

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from typing import Any

from botocore.config import Config

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model_account import as_profile

from adapters.models.bedrock import model_client
from application.documents.document_pipeline import batches
from application.settings import Settings
from core.documents.extract import (
    Validated,
    batch_part,
    bedrock_invoke,
    extract_split,
    ontology_context,
)
from core.documents.header_roles import (
    HeaderRoles,
    bedrock_header_roles,
    read_header_roles,
    workbook_candidates,
)
from core.documents.page_text import read_page_text
from core.documents.pages import analyze_page, with_analysis
from core.documents.prepare import prepare
from core.documents.reading import read_segment
from core.documents.rendering import OFFICE_TYPES, combine_rendering, on_rendered_pages
from core.documents.resolve import merge_within
from core.knowledge.model import KnowledgeSnapshot
from core.project_graph.structure import structured_segments


class Budget:
    """The client, its calls counted and capped."""

    def __init__(self, client: Any, most: int) -> None:
        self.client, self.most, self.calls, self.lock = client, most, 0, Lock()

    def converse(self, **kwargs: Any) -> Any:
        with self.lock:
            self.calls += 1
            if self.calls > self.most:
                raise RuntimeError(f"model-call budget of {self.most} spent")
        return self.client.converse(**kwargs)


def read_document(
    path: Path,
    media_type: str,
    snapshot: KnowledgeSnapshot | None,
    rendered: Path | None,
    budget: Budget,
    model: str,
    language: str = "ko",
) -> tuple[Validated, dict[str, Any]]:
    """The document read as the worker reads it: what it extracted, validated."""
    prepared = prepare(path.name, media_type, path.read_bytes())
    if rendered is not None and rendered.is_file() and media_type in OFFICE_TYPES:
        pages = prepare(path.name, "application/pdf", rendered.read_bytes())
        prepared, _ = combine_rendering(prepared, pages, native_first=False)
    segments = {
        s.index: s.model_copy(update={"image_key": f"page/{s.index}"})
        if s.index in prepared.images
        else s
        for s in prepared.segments
    }
    context = ontology_context(snapshot)
    known = {c.name for c in snapshot.concepts} if snapshot else set()
    approved = {r.name for r in snapshot.relation_types} if snapshot else set()
    unread = [i for i in prepared.unread if not segments[i].text.strip()]
    for index in unread:
        # Within the budget, as the worker reads it on its counted client.
        text = read_page_text(prepared.images[index], "", budget.converse, model)
        segments[index] = segments[index].model_copy(
            update={"text": text, "source_text": text, "origin": "vision", "unread": False}
        )
    parts: list[Validated] = []

    def page(index: int) -> tuple[int, Any]:
        segment = segments[index]
        analysis = analyze_page(
            segment, prepared.images.get(index), budget.converse, model, language
        )
        return index, with_analysis(segment, analysis)

    # What the worker reads by code (typed tables, schema rows) is no model's to extract.
    headers = (
        read_header_roles(
            workbook_candidates(path.read_bytes()), bedrock_header_roles(budget, model)
        )
        if media_type.endswith("spreadsheetml.sheet")
        else HeaderRoles()
    )
    typed = structured_segments(list(segments.values()), headers)
    for number, batch in enumerate(batches(list(segments.values())), start=1):
        batch = [i for i in batch if i not in typed]
        if not batch:
            continue
        first = segments[batch[0]]
        if len(batch) == 1 and first.image_key is None:
            reading = read_segment(
                first, context, budget.converse, model, len(segments) == 1, language
            )
            pieces = reading.pieces
        else:
            with ThreadPoolExecutor(8) as pool:
                for index, segment in pool.map(page, batch):
                    segments[index] = segment
            pieces = extract_split(
                [segments[i] for i in batch], context, bedrock_invoke(budget, model, language)
            )
        parts.append(batch_part(pieces, list(segments.values()), known, approved, number))
    facts = {
        "segments": len(segments),
        "pages_with_image": len(prepared.images),
        "read_by_vision": unread,
    }
    # As the document's publish makes one of its batches (resolve.merge_within), its
    # Office text placed on the rendered pages.
    return on_rendered_pages(merge_within(parts), list(segments.values())), facts


def norm(text: str) -> str:
    return re.sub(r"[\s,*`'\"\u201c\u201d\u2018\u2019]+", "", text.lower())


def holds(text: str, token: str) -> bool:
    return any(norm(t) in text for t in token.split("|"))


def score(case: dict[str, Any], read: Validated) -> dict[str, Any]:
    names = {e.id: e for e in read.entities}
    statement_texts = [
        (s, norm(" ".join([s.term, s.text, s.evidence.quote]))) for s in read.statements
    ]
    anywhere = [t for _, t in statement_texts]
    anywhere += [
        norm(
            " ".join(
                [
                    e.name,
                    *e.aliases,
                    *(f"{a.name} {a.value} {a.evidence.quote}" for a in e.attributes),
                ]
            )
        )
        for e in read.entities
    ]
    anywhere += [
        norm(
            " ".join(
                [
                    names[r.subject].name if r.subject in names else "",
                    r.label,
                    r.predicate,
                    names[r.object].name if r.object in names else "",
                    r.evidence.quote,
                ]
            )
        )
        for r in read.relations
    ]
    statements = []
    for gold in case["statements"]:
        hit = None
        for s, text in statement_texts:
            if not all(holds(text, token) for token in gold["must"]):
                continue
            if gold.get("term") and not any(
                norm(t) in norm(s.term) or norm(t) in text for t in gold["term"]
            ):
                continue
            hit = s
            break
        captured = hit is not None or any(
            all(holds(text, token) for token in gold["must"]) for text in anywhere
        )
        statements.append(
            {
                "id": gold["id"],
                "found": hit is not None,
                "captured": captured,
                "kind_ok": hit is not None and (not gold.get("kinds") or hit.kind in gold["kinds"]),
                "as": None
                if hit is None
                else {"kind": hit.kind, "term": hit.term, "text": hit.text},
            }
        )
    entities = []
    for gold in case["entities"]:
        wanted = {norm(n) for n in gold["names"]}
        # Its name or an alias is one of the gold's, or holds one ("구매본부 공급망관리팀").
        entity = next(
            (
                e
                for e in read.entities
                if any(w in n for w in wanted for n in [norm(e.name), *map(norm, e.aliases)])
            ),
            None,
        )
        has = entity is not None and all(
            holds(
                norm(
                    " ".join(
                        [
                            entity.name,
                            *entity.aliases,
                            *(f"{a.name} {a.value}" for a in entity.attributes),
                        ]
                    )
                ),
                token,
            )
            for token in gold.get("has", [])
        )
        entities.append(
            {
                "id": gold["id"],
                "found": entity is not None,
                "complete": has,
                "as": None
                if entity is None
                else {"name": entity.name, "concept": entity.concept, "aliases": entity.aliases},
            }
        )
    matched = {id(s["as"]) for s in statements if s["as"]}
    return {
        "statements": statements,
        "entities": entities,
        "extracted": {
            "statements": len(read.statements),
            "entities": len(read.entities),
            "relations": len(read.relations),
            "rejected": len(read.rejected),
        },
        "unmatched_statements": [
            {"kind": s.kind, "term": s.term, "text": s.text}
            for s in read.statements
            if not any(x["as"] and x["as"]["text"] == s.text for x in statements)
        ],
        "_": len(matched),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--snapshots", type=Path, required=True)
    parser.add_argument("--rendered", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--budget", type=int, default=80)
    parser.add_argument(
        "--language", default="ko", help="the project's base language the reading writes in"
    )
    parser.add_argument(
        "--only", default="", help="read only the cases whose file this regular expression finds in"
    )
    parser.add_argument(
        "--rescore",
        type=Path,
        help="score the extractions saved in this run's folder again (no model)",
    )
    args = parser.parse_args()
    if not args.rescore:
        as_profile()
    model = Settings.model_fields["llm_model_id"].default
    budget = Budget(
        model_client(Config(read_timeout=600, retries={"total_max_attempts": 3})), args.budget
    )
    args.out.mkdir(parents=True, exist_ok=True)
    cases = [
        json.loads(line)
        for line in (args.gold / "cases.jsonl").read_text().splitlines()
        if line.strip()
    ]
    report = []
    for case in cases:
        if args.only and not re.search(args.only, case["file"]):
            continue
        path = args.gold / case["file"]
        snapshot = (
            KnowledgeSnapshot.model_validate_json(
                (args.snapshots / f"{case['snapshot']}.json").read_text()
            )
            if case.get("snapshot")
            else None
        )
        rendered = args.rendered / f"{path.stem}.pdf" if args.rendered else None
        started, calls = time.monotonic(), budget.calls
        if args.rescore:
            read = merge_within(
                [
                    Validated.model_validate_json(
                        (args.rescore / f"{path.stem}.extraction.json").read_text()
                    )
                ]
            )
            facts = {"rescored_from": str(args.rescore)}
        else:
            read, facts = read_document(
                path, case["media_type"], snapshot, rendered, budget, model, args.language
            )
        result = score(case, read)
        result.pop("_")
        result.update(
            file=case["file"],
            facts=facts,
            model_calls=budget.calls - calls,
            seconds=round(time.monotonic() - started, 1),
        )
        (args.out / f"{path.stem}.extraction.json").write_text(read.model_dump_json(indent=1))
        report.append(result)
        s, e = result["statements"], result["entities"]
        print(
            f"{case['file']}: statements found {sum(x['found'] for x in s)}/{len(s)}, "
            f"captured {sum(x['captured'] for x in s)}/{len(s)}, kind ok "
            f"{sum(x['kind_ok'] for x in s)}; entities {sum(x['found'] for x in e)}/{len(e)} "
            f"(complete {sum(x['complete'] for x in e)}); extracted {result['extracted']}; "
            f"{result['model_calls']} calls, {result['seconds']}s",
            flush=True,
        )
    totals = {
        k: sum(sum(x[k] for x in r["statements"]) for r in report)
        for k in ("found", "captured", "kind_ok")
    }
    totals["statements"] = sum(len(r["statements"]) for r in report)
    totals["entities_found"] = sum(sum(x["found"] for x in r["entities"]) for r in report)
    totals["entities"] = sum(len(r["entities"]) for r in report)
    totals["rejected"] = sum(r["extracted"]["rejected"] for r in report)
    totals["model_calls"] = budget.calls
    (args.out / "report.json").write_text(
        json.dumps(
            {"model": model, "totals": totals, "cases": report}, ensure_ascii=False, indent=1
        )
    )
    print(json.dumps(totals, ensure_ascii=False))


if __name__ == "__main__":
    main()
