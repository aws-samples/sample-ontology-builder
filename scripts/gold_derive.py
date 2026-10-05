"""Gold written without seeing the system's answers, twice, blind to each other (finding 5).

    uv run python scripts/gold_derive.py derive --snapshot S.json --cases Q.jsonl --out DIR
        --max-usd USD [--model-a ID] [--model-b ID] [--limit N] [--no-samples]
    uv run python scripts/gold_derive.py agree --derived DIR/derived.jsonl --project P --out DIR

`derive` asks two writers for each question's gold SQL; neither sees any path's SQL, any
answer, or the gold written before:
- A, definition first: the knowledge as published (the catalog the SQL the model writes
  reads: tables, columns, the rules as SQL, the metrics as SQL, the users' terms);
- B, schema first, another Claude model with another prompt: the raw catalog alone
  (names, types, partitions, a few sampled values unless --no-samples), the terms and
  rules a person supplied or confirmed, and nothing the analysis inferred (no metric
  SQL, no rule a person did not confirm): so A = B also checks the knowledge, and a case
  where they differ and B is right is a defect of it.
The project's data goes to Claude models only (the user's decision, 2026-09-29): A and
B are one model family with different prompts, and every gold says so.
Both read the definitions of meaning (docs/COMPILER-DESIGN.md §2.3). The sampling
setting is the model's own (the models refuse `temperature`); each prompt's digest and
each model id are kept with its SQL.

`agree` runs both SQLs where the project's data lives (the deployed worker's source
query, read-only, within the question's scan cap) and compares them by type
(evaluate.compare_results, a top N with its ties): the same result is gold
(gold_by "derived:2-blind"); another goes to review.jsonl, unscored until a person
resolves it (the user; the list names the first row they differ in). Questions, SQL
and results stay in DIR (docs/local or /tmp): they name the customer's tables.
"""

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from snapshot_file import load_snapshot_file

ROOT = Path(__file__).resolve().parents[1]
MODEL_A = "global.anthropic.claude-sonnet-5"
MODEL_B = "global.anthropic.claude-opus-5-5"


@dataclass(frozen=True)
class Price:
    """USD per million tokens. A cache write is 1.25 times an input token, a cache read
    a tenth of one (Bedrock's prompt-cache pricing)."""

    input: float
    output: float


# Assumed list prices: the Sonnet and Opus tiers' ($3/$15, $5/$25 per million). A model
# not here is refused: its cost could not be kept under the ceiling.
PRICES = {MODEL_A: Price(3.0, 15.0), MODEL_B: Price(5.0, 25.0)}
MAX_TOKENS = 8000
# The counts of Bedrock's usage a call is priced by (it reports other fields besides:
# totals, cache details as a list).
USAGE = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheWriteInputTokens")


def priced(model: str, usage: dict[str, int]) -> float:
    price = PRICES[model]
    tokens = (
        usage.get("inputTokens", 0) * price.input
        + usage.get("cacheWriteInputTokens", 0) * price.input * 1.25
        + usage.get("cacheReadInputTokens", 0) * price.input * 0.1
        + usage.get("outputTokens", 0) * price.output
    )
    return tokens / 1_000_000


@dataclass
class Meter:
    """The spend so far against `--max-usd`. A question is asked only while the spend and
    what each writer's last call cost (before its first: its whole prompt written to
    the cache and its longest answer) stay under the ceiling."""

    max_usd: float
    spent: float = 0.0
    last: dict[str, float] = field(default_factory=dict)

    def estimate(self, model: str, prompt: str) -> float:
        if model not in PRICES:
            raise SystemExit(f"{model}: no price, so no ceiling can hold; add it to PRICES")
        if model in self.last:
            return self.last[model]
        # A token is at least two characters of this text (Korean, JSON, SQL).
        written = {"cacheWriteInputTokens": len(prompt) // 2, "outputTokens": MAX_TOKENS}
        return priced(model, written)

    def charge(self, model: str, usage: dict[str, int]) -> float:
        cost = priced(model, usage)
        self.spent += cost
        self.last[model] = cost
        return cost


COMMON = """You write the gold SQL for an evaluation: the one query whose result is the
correct answer to a business question over an Athena (Trino) data warehouse. Answer
only through the `record_gold` tool.
- One read-only SELECT, Trino dialect, tables as database.table; column aliases in
  ASCII or double-quoted (Athena refuses a bare non-ASCII alias).
- Follow the definitions of meaning given (DEFINITIONS): empty groups, NULL against 0,
  predicates on NULL, the order rules apply in, and how periods read partitions.
- Relative dates ("7월", "지난주") resolve against the newest date the data holds (each
  table's `newest`), not today: the year is the newest data's, and a period that runs
  past the newest data is read up to it. A question with no period reads as the
  definitions say for a question with no period.
- A count of payments, refunds, orders or other transactions counts distinct
  transaction ids, not rows: a table can hold a transaction's line items.
- Empty groups: a period or bucket inside the range the data covers is 0 for a sum, a
  count or a distinct count; a period outside that range is not a row.
- A percentile or a median is deterministic: approx_percentile(x, 1, p, 0.0001), or an
  exact one; never approx_percentile's default accuracy, which drifts between runs.
- ORDER BY and LIMIT only when the question asks for an order or a top N.
- Say every assumption you made in `assumptions` (Korean), and set answerable=false if
  the schema cannot answer the question."""

A = (
    COMMON
    + """
You are given the published knowledge of the warehouse: each table's columns, its row
rules as SQL conditions (always apply them), its published metrics as SQL (a metric the
question names is computed as its SQL says), and the users' terms."""
)

B = (
    COMMON
    + """
You are given the raw schema only: tables, column names and types, dated partitions and
a few sampled values, the users' own terms and the row rules a person confirmed. Decide
from the names, the types and the values what the question means; apply only the rules
given."""
)


def _definitions() -> str:
    text = (ROOT / "docs" / "COMPILER-DESIGN.md").read_text(encoding="utf-8")
    start = text.index("### 2.3")
    return text[start : text.index("### 2.4", start)]


def published(snapshot: Any) -> dict[str, Any]:
    """What writer A reads: the catalog the SQL the model writes reads."""
    from knoria_core.query.direct import catalog

    return catalog(snapshot)


def raw(snapshot: Any, samples: bool = True) -> dict[str, Any]:
    """What writer B reads: nothing the analysis inferred."""
    tables = []
    for t in snapshot.tables:
        confirmed = [
            f"{c.name} != {c.excludes_rows_when!r} (NULL kept)"
            for c in t.columns
            if c.excludes_rows_when is not None and c.exclusion_scope is not None
        ]
        tables.append(
            {
                "table": f"{t.database}.{t.name}",
                "columns": [
                    {
                        "name": c.name,
                        "type": c.type,
                        **({"values": c.values[:5]} if samples and c.values else {}),
                    }
                    for c in t.columns
                ],
                **({"partitions": t.temporal_partition_keys} if t.temporal_partition_keys else {}),
                **({"newest": t.latest_partition} if t.latest_partition else {}),
                **({"confirmed_rules": confirmed} if confirmed else {}),
            }
        )
    terms = [{"term": t.term, "meaning": t.meaning} for t in snapshot.terms]
    return {"tables": tables, "terms": terms}


TOOL = {
    "toolSpec": {
        "name": "record_gold",
        "description": "Record the gold SQL, or why the question cannot be answered.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "answerable": {"type": "boolean"},
                    "sql": {"type": "string"},
                    "assumptions": {"type": "string"},
                },
                "required": ["answerable"],
            }
        },
    }
}


def write(
    client: Any, model: str, system: str, context: dict[str, Any], question: str, today: str
) -> dict[str, Any]:
    from knoria_core.query.evaluate import NotReadOnly, read_only_tables

    request = {
        "modelId": model,
        "system": [
            {"text": system},
            {"text": "DEFINITIONS\n" + _definitions()},
            {"text": "CATALOG " + json.dumps(context, ensure_ascii=False)},
            # The same for every question: written once per writer, then read.
            {"cachePoint": {"type": "default"}},
        ],
        "messages": [
            {
                "role": "user",
                "content": [
                    {"text": json.dumps({"today": today, "question": question}, ensure_ascii=False)}
                ],
            }
        ],
        # Chosen by the model, the prompt asking for it: Opus refuses a forced tool, and
        # both writers are asked alike.
        "toolConfig": {"tools": [TOOL], "toolChoice": {"auto": {}}},
        "inferenceConfig": {"maxTokens": MAX_TOKENS},
    }
    response = client.converse(**request)
    blocks = response["output"]["message"]["content"]
    called = next((b["toolUse"]["input"] for b in blocks if "toolUse" in b), None)
    found = called or {}
    sql = (found.get("sql") or "").strip()
    problem = "" if called is not None else "no record_gold call"
    if response.get("stopReason") == "max_tokens":
        problem = f"cut at {MAX_TOKENS} output tokens"
    if found.get("answerable") and sql:
        try:
            read_only_tables(sql)
        except NotReadOnly as error:
            problem = str(error)[:200]
    return {
        "answerable": bool(found.get("answerable")),
        "sql": sql,
        "assumptions": found.get("assumptions", ""),
        "problem": problem,
        "usage": {k: int(v) for k, v in response.get("usage", {}).items() if k in USAGE},
    }


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _client() -> Any:
    from botocore.config import Config
    from model_account import as_profile

    from knoria_core.bedrock import model_client

    as_profile()  # said where the model is asked, not before agree or resolve
    return model_client(Config(read_timeout=300, retries={"max_attempts": 8, "mode": "adaptive"}))


def derive(args: argparse.Namespace) -> int:
    """Each question's two golds, serially (the first call of each writer warms its
    cache), within `--max-usd`: exit 2 when it stopped before the ceiling, the golds
    written so far kept. `--only-writer A` (or B) asks that writer alone and takes the
    other's gold from `--keep` (an earlier derived.jsonl), where it was written from the
    same prompt: a fix to one writer's prompt is not paid for twice."""
    snapshot = load_snapshot_file(
        args.snapshot,
        expect_project=getattr(args, "expect_project", None),
        expect_version=getattr(args, "expect_version", None),
    )
    cases = [json.loads(line) for line in Path(args.cases).read_text().splitlines() if line.strip()]
    cases = cases[: args.limit] if args.limit else cases
    if args.ids:
        wanted = set(args.ids.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    meter = Meter(args.max_usd)
    for model in (args.model_a, args.model_b):
        price = PRICES.get(model)
        if price is not None:
            # The ceiling means what these prices mean: assumed list prices, not billed ones.
            print(f"{model}: ${price.input}/${price.output} per MTok in/out (assumed)")
    seen_a, seen_b = published(snapshot), raw(snapshot, samples=not args.no_samples)
    prompt_a, prompt_b = A + json.dumps(seen_a), B + json.dumps(seen_b)
    meter.estimate(args.model_a, prompt_a), meter.estimate(args.model_b, prompt_b)  # priced
    kept: dict[str, dict[str, Any]] = {}
    if args.only_writer:
        if not args.keep:
            raise SystemExit("--only-writer needs --keep, the derived.jsonl the other gold is in")
        other = "b" if args.only_writer == "A" else "a"
        prompt = digest(prompt_b if other == "b" else prompt_a)
        for written in Path(args.keep).read_text().splitlines():
            if written.strip():
                earlier = json.loads(written)
                if earlier[other].get("prompt") == prompt:
                    kept[earlier["id"]] = earlier[other]
        missing = [c["id"] for c in cases if c["id"] not in kept]
        if missing:
            # Asked again with another prompt it would not be the same writer's gold.
            raise SystemExit(
                f"--keep holds no {other.upper()} gold of this prompt for {', '.join(missing)}"
            )
    asks_a, asks_b = args.only_writer != "B", args.only_writer != "A"
    client = _client()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stopped = False
    with (out / "derived.jsonl").open("w", encoding="utf-8") as found:
        for case in cases:
            ahead = (meter.estimate(args.model_a, prompt_a) if asks_a else 0.0) + (
                meter.estimate(args.model_b, prompt_b) if asks_b else 0.0
            )
            if meter.spent + ahead > args.max_usd:
                print(
                    f"stopped before {case['id']}: ${meter.spent:.2f} spent, the next question"
                    f" up to ${ahead:.2f}, ceiling ${args.max_usd:.2f}",
                    flush=True,
                )
                stopped = True
                break
            today = case.get("as_of") or args.today
            if asks_a:
                a = write(client, args.model_a, A, seen_a, case["question"], today)
                a["usd"] = round(meter.charge(args.model_a, a["usage"]), 6)
                a |= {"model": args.model_a, "prompt": digest(prompt_a)}
            else:
                a = kept[case["id"]]
            if asks_b:
                b = write(client, args.model_b, B, seen_b, case["question"], today)
                b["usd"] = round(meter.charge(args.model_b, b["usage"]), 6)
                b |= {"model": args.model_b, "prompt": digest(prompt_b)}
            else:
                b = kept[case["id"]]
            line = {"id": case["id"], "question": case["question"], "today": today, "a": a, "b": b}
            found.write(json.dumps(line, ensure_ascii=False) + "\n")
            print(
                case["id"],
                "A" if a["sql"] else "-",
                "B" if b["sql"] else "-",
                f"${meter.spent:.2f}",
                flush=True,
            )
    print(f"spent ${meter.spent:.2f} of ${args.max_usd:.2f}")
    return 2 if stopped else 0


def unruled(sql: str, columns: set[str]) -> str | None:
    """`sql` without the conditions that read a column a rule excludes rows by (each
    conjunct of a WHERE naming one): writer A's gold as it reads without the rules the
    analysis applied and no person confirmed. None when it has none to leave out."""
    import sqlglot
    from sqlglot import exp

    tree = sqlglot.parse_one(sql, dialect="trino")
    dropped = False
    for where in list(tree.find_all(exp.Where)):
        if where.parent is None:
            continue  # inside a condition already left out
        conjuncts = list(where.this.flatten()) if isinstance(where.this, exp.And) else [where.this]
        left = [
            c for c in conjuncts if not any(col.name in columns for col in c.find_all(exp.Column))
        ]
        if len(left) == len(conjuncts):
            continue
        dropped = True
        if left:
            where.set("this", exp.and_(*left))
        else:
            where.pop()
    return tree.sql(dialect="trino") if dropped else None


# A gold's figure is suspect on this many rows or more holding one value (FIGURE_ROWS).
FIGURE_ROWS = 5


def constant_figures(result: Any) -> list[str]:
    """What says a gold's figures were not computed: no rows, or a column of numbers (by
    its type, else by its values) or of no values holding one value on FIGURE_ROWS rows
    or more: 0, NULL or another (a day spine joined as text never matched, and every
    cell was 0). Checked before a gold is written; a reviewer may rule one stands."""
    rows = result.rows
    if not rows:
        return ["no rows"]
    if len(rows) < FIGURE_ROWS:
        return []
    found = []
    types = list(result.types) or [""] * len(result.columns)
    for i, (name, kind) in enumerate(zip(result.columns, types, strict=True)):
        held = {row[i] for row in rows}
        numbers = bool(
            re.match(r"(?i)(tiny|small|big)?int|integer|double|real|decimal|float", kind)
        )
        if not kind:
            numbers = all(_number(v) for v in held if v is not None)
        if len(held) == 1 and (numbers or held == {None}):
            [value] = held
            found.append(f"{name}: {'NULL' if value is None else value} on all {len(rows)} rows")
    return found


def _number(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


class Warehouse:
    """Where the project's data lives, read-only: the deployed worker's source_query, each
    query bounded by `max_scanned_gib` and run once."""

    def __init__(self, project: str, source: str, max_scanned_gib: float) -> None:
        sys.path.insert(0, str(ROOT / "scripts"))
        from knoria_ops import deployed_function, invoke, load_deployed_settings

        load_deployed_settings()
        self._invoke, self._worker = invoke, deployed_function("AnalysisWorker")
        self.project, self.source = project, source
        self.cap = int(max_scanned_gib * 1024**3)
        self._ran: dict[str, Any] = {}

    def run(self, sql: str) -> Any:
        """The result, or why it did not run."""
        from knoria_core.analysis.athena import QueryResult

        if sql not in self._ran:
            body = self._invoke(
                self._worker,
                {
                    "action": "source_query",
                    "project_id": self.project,
                    "source_id": self.source,
                    "sql": sql,
                    # Every query bounded: stopped past this, as a question's SQL is.
                    "max_scanned_bytes": self.cap,
                },
            )
            self._ran[sql] = (
                str(body["failed"])
                if "failed" in body
                else QueryResult(
                    body["columns"],
                    body["rows"],
                    body["scanned_bytes"],
                    types=tuple(body.get("types", ())),
                )
            )
        return self._ran[sql]

    def _one_way(self, first: str, second: str) -> tuple[bool, str]:
        from knoria_core.analysis.athena import QueryResult
        from knoria_core.query.evaluate import compare_results, tie_query

        found_a, found_b = self.run(first), self.run(second)
        if isinstance(found_a, str) or isinstance(found_b, str):
            return False, f"did not run: {found_a if isinstance(found_a, str) else found_b}"[:300]
        ranked = tie_query(first)
        ties = self.run(ranked) if ranked else None
        verdict = compare_results(
            found_a,
            found_b,
            ordered=ranked is not None,
            ties=ties if isinstance(ties, QueryResult) else None,
        )
        return verdict.match, verdict.reason

    def compared(self, first: str, second: str) -> tuple[bool, str]:
        """The same result either way round: an answer may hold columns beside the
        gold's (a code beside its name), and neither writer is the other's gold."""
        same, why = self._one_way(first, second)
        if same:
            return True, ""
        back, _ = self._one_way(second, first)
        return back, "" if back else why


def agree(args: argparse.Namespace) -> int:
    warehouse = Warehouse(args.project, args.source, args.max_scanned_gib)
    compared, run = warehouse.compared, warehouse.run

    # The rules the analysis applied and no person confirmed: writer B was not told them.
    unconfirmed: set[str] = set()
    if args.snapshot:
        known = load_snapshot_file(
            args.snapshot,
            expect_project=getattr(args, "expect_project", None),
            expect_version=getattr(args, "expect_version", None),
        )
        unconfirmed = {
            c.name
            for t in known.tables
            for c in t.columns
            if c.excludes_rows_when is not None and c.exclusion_scope is None
        }
    builder = {}
    if args.cases:
        for line in Path(args.cases).read_text().splitlines():
            if line.strip():
                found = json.loads(line)
                builder[found["id"]] = found.get("gold_sql", "")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    gold, review, against = [], [], []
    for line in Path(args.derived).read_text().splitlines():
        case = json.loads(line)
        a, b = case["a"], case["b"]
        if not (a["sql"] and b["sql"]):
            review.append({**case, "why": "a writer found it not answerable"})
            continue
        same, why = compared(a["sql"], b["sql"])
        # Both ran when they agree: the result read again from the run's own record.
        figures = constant_figures(run(a["sql"])) if same else []
        if same and figures:
            # Two writers agreeing on figures never computed: a reviewer rules on it.
            review.append({**case, "why": "constant figure: " + "; ".join(figures)})
        elif same:
            gold.append(
                {
                    "id": case["id"],
                    "question": case["question"],
                    "gold_sql": a["sql"],
                    "gold_by": "derived:2-blind",
                    "as_of": case["today"],
                    "notes": f"A {a['model']} / B {b['model']} agree (one family, two prompts)",
                }
            )
            # The builder's gold against the two that agree: one that differs is likely
            # the builder's mistake, listed with what differs.
            if builder.get(case["id"]):
                kept, differs = compared(a["sql"], builder[case["id"]])
                against.append(
                    {
                        "id": case["id"],
                        "question": case["question"],
                        "builder_sql": builder[case["id"]],
                        "derived_sql": a["sql"],
                        "agrees": kept,
                        "why": "" if kept else differs,
                    }
                )
        else:
            # Whether A without those rules is B: the rules alone set them apart.
            variant = unruled(a["sql"], unconfirmed) if unconfirmed else None
            alone = compared(variant, b["sql"])[0] if variant else None
            review.append({**case, "why": why, "same_without_unconfirmed_rules": alone})
    (out / "gold.jsonl").write_text("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in gold))
    (out / "review.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in review)
    )
    (out / "builder.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in against)
    )
    likely = sum(not r["agrees"] for r in against)
    print(f"gold {len(gold)}, review {len(review)}, builder gold likely wrong {likely}")
    return 0


def resolve(args: argparse.Namespace) -> int:
    """The eval's gold file: the agreed golds (derived:2-blind) and a reviewer's rulings
    on the rest (reviewer:<name>), each ruling taking A's, B's, the builder's or its own
    SQL. Every SQL a ruling writes is run once, and said to equal A or B or neither. A
    second file reads the cases ruled on a rule no person confirmed without it (B's SQL):
    the sensitivity of every figure to that rule."""

    def lines(path: str | Path) -> list[dict[str, Any]]:
        return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]

    derived = {d["id"]: d for d in lines(args.derived)}
    agreed = {g["id"]: g for g in lines(Path(args.agreed) / "gold.jsonl")}
    builder = {c["id"]: c for c in lines(args.cases)}
    rulings = {r["id"]: r for r in lines(args.rulings)}
    warehouse = Warehouse(args.project, args.source, args.max_scanned_gib)
    gold, norule, problems = [], [], []
    for case_id, case in builder.items():
        base = {
            "id": case_id,
            "question": case["question"],
            "tags": case.get("tags", []),
            **({"as_of": case["as_of"]} if case.get("as_of") else {}),
        }
        # A ruling stands over an agreement: two writers can agree on a gold the
        # definitions rule out (a percentile at the default accuracy).
        if case_id in agreed and case_id not in rulings:
            line = {**base, "gold_sql": agreed[case_id]["gold_sql"], "gold_by": "derived:2-blind"}
            line["notes"] = agreed[case_id]["notes"]
            gold.append(line)
            norule.append(line)
            continue
        ruling = rulings.get(case_id)
        if ruling is None:
            problems.append(f"{case_id}: neither agreed nor ruled")
            continue
        both = derived.get(case_id, {"a": {"sql": ""}, "b": {"sql": ""}})
        chosen = {
            "A": both["a"]["sql"],
            "B": both["b"]["sql"],
            "builder": case.get("gold_sql", ""),
            "sql": ruling.get("sql", ""),
        }[ruling["take"]]
        found = warehouse.run(chosen) if chosen else "no SQL"
        if isinstance(found, str):
            problems.append(f"{case_id}: the ruled gold did not run: {found[:200]}")
            continue
        figures = constant_figures(found)
        if figures and not ruling.get("constant"):
            problems.append(
                f"{case_id}: constant figure ({'; '.join(figures)}): rule `constant` with why "
                "it stands, or fix the gold"
            )
            continue
        said = ruling["reason"]
        if figures:
            said += f" (its figure is constant, ruled to stand: {ruling['constant']})"
        if ruling["take"] == "sql":
            equals = [w for w, sql in (("A", both["a"]["sql"]), ("B", both["b"]["sql"])) if sql]
            same = [w for w in equals if warehouse.compared(chosen, chosen_of(both, w))[0]]
            said += f" (written by the reviewer; equals {' and '.join(same) or 'neither A nor B'})"
        line = {**base, "gold_sql": chosen, "gold_by": f"reviewer:{args.reviewer}", "notes": said}
        if ruling.get("keys"):
            line["key_alternatives"] = ruling["keys"]  # the gold's code and its names
        gold.append(line)
        if ruling.get("rule_only"):
            norule.append(
                {
                    **line,
                    "gold_sql": both["b"]["sql"],
                    "notes": "without the exclusion rule no person confirmed (B's)",
                }
            )
        else:
            norule.append(line)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, found_lines in (("gold.jsonl", gold), ("gold-norule.jsonl", norule)):
        (out / name).write_text(
            "".join(json.dumps(g, ensure_ascii=False) + "\n" for g in found_lines)
        )
    levels = Counter(g["gold_by"] for g in gold)
    print(f"gold {len(gold)} of {len(builder)}: {dict(levels)}")
    for problem in problems:
        print(problem)
    return 1 if problems else 0


def rescore(args: argparse.Namespace) -> int:
    """A stored evaluation read again by this tree's comparison by type, against a gold
    file: for the cases asked (all when none), the gold and each path's SQL as the report
    kept it are run once more, where the data lives, and compared (with the gold's key
    alternatives). The answers are the SQL's rows as they ran, before the product adds
    code names to them; the days the gold's conditions fix as the evaluation reads them
    (fixed_days). Writes the report with each case's match_v2 and verdict_v2 read
    again, and `rescored` saying which."""
    from knoria_core.analysis.athena import QueryResult
    from knoria_core.query.evaluate import compare_results, fixed_days, tie_query

    report = json.loads(Path(args.report).read_text())
    gold = {
        c["id"]: c
        for c in (json.loads(x) for x in Path(args.cases).read_text().splitlines() if x.strip())
    }
    wanted = set(args.ids.split(",")) if args.ids else None
    warehouse = Warehouse(args.project, args.source, args.max_scanned_gib)
    rescored = []
    for case in report["cases"]:
        if (wanted and case["id"] not in wanted) or case["id"] not in gold:
            continue
        found = gold[case["id"]]
        expected = warehouse.run(found["gold_sql"])
        if isinstance(expected, str):
            print(f"{case['id']}: the gold did not run: {expected[:200]}")
            continue
        ranked = tie_query(found["gold_sql"])
        ties = warehouse.run(ranked) if ranked else None
        at = {name: i for i, name in enumerate(expected.columns)}
        keys = [[at[n] for n in g if n in at] for g in found.get("key_alternatives", [])]

        alternatives = [g for g in keys if len(g) > 1] or None
        parts = [case, *(case[p] for p in ("ontop", "direct") if isinstance(case.get(p), dict))]
        for part in parts:
            if part.get("status") != "answered":
                continue
            got = warehouse.run(part["sql"]) if part.get("sql") else "no SQL"
            if isinstance(got, str):
                part["match_v2"], part["verdict_v2"] = False, f"did not run: {got[:120]}"
                continue
            said = compare_results(
                expected,
                got,
                ordered=ranked is not None,
                ties=ties if isinstance(ties, QueryResult) else None,
                alternatives=alternatives,
                days=fixed_days(found["gold_sql"]),
            )
            part["match_v2"], part["verdict_v2"] = said.match, said.reason
        case["gold_sql"], case["gold_by"] = found["gold_sql"], found.get("gold_by", "")
        rescored.append(case["id"])
    report["rescored"] = rescored
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False))
    print(f"rescored {len(rescored)}: {', '.join(rescored)}")
    return 0


def chosen_of(both: dict[str, Any], writer: str) -> str:
    return str(both["a" if writer == "A" else "b"]["sql"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    deriving = commands.add_parser("derive")
    deriving.add_argument("--snapshot", required=True)
    deriving.add_argument("--expect-project", help="refuse a --snapshot of another project")
    deriving.add_argument("--expect-version", type=int, help="refuse one of another version")
    deriving.add_argument("--cases", required=True)
    deriving.add_argument("--out", required=True)
    deriving.add_argument("--model-a", default=MODEL_A)
    deriving.add_argument("--model-b", default=MODEL_B)
    deriving.add_argument("--limit", type=int)
    deriving.add_argument("--ids", help="comma-separated case ids: these alone")
    deriving.add_argument(
        "--max-usd", type=float, required=True, help="stop before the spend could pass this"
    )
    deriving.add_argument("--no-samples", action="store_true", help="B reads no sampled values")
    deriving.add_argument("--today", default="2026-09-28")
    deriving.add_argument("--only-writer", choices=["A", "B"], help="ask this writer alone")
    deriving.add_argument(
        "--keep", help="the derived.jsonl the other writer's golds are taken from"
    )
    agreeing = commands.add_parser("agree")
    agreeing.add_argument("--derived", required=True)
    agreeing.add_argument("--project", required=True)
    agreeing.add_argument("--source", required=True)
    agreeing.add_argument("--out", required=True)
    agreeing.add_argument("--cases", help="the builder's cases (JSONL with gold_sql) to check")
    agreeing.add_argument("--snapshot", help="the knowledge A read: its unconfirmed rules")
    agreeing.add_argument("--expect-project", help="refuse a --snapshot of another project")
    agreeing.add_argument("--expect-version", type=int, help="refuse one of another version")
    agreeing.add_argument("--max-scanned-gib", type=float, default=20.0)
    resolving = commands.add_parser("resolve")
    resolving.add_argument("--derived", required=True)
    resolving.add_argument("--agreed", required=True, help="agree's output directory")
    resolving.add_argument("--cases", required=True, help="the eval's cases (JSONL)")
    resolving.add_argument(
        "--rulings",
        required=True,
        help="JSONL: id, take, sql, reason, rule_only, keys, constant (why a constant "
        "figure stands)",
    )
    resolving.add_argument("--reviewer", required=True)
    resolving.add_argument("--project", required=True)
    resolving.add_argument("--source", required=True)
    resolving.add_argument("--out", required=True)
    resolving.add_argument("--max-scanned-gib", type=float, default=20.0)
    rescoring = commands.add_parser("rescore")
    rescoring.add_argument("--report", required=True, help="a stored evaluation (JSON)")
    rescoring.add_argument("--cases", required=True, help="the gold file (JSONL)")
    rescoring.add_argument("--ids", help="comma-separated case ids: these alone")
    rescoring.add_argument("--project", required=True)
    rescoring.add_argument("--source", required=True)
    rescoring.add_argument("--out", required=True)
    rescoring.add_argument("--max-scanned-gib", type=float, default=20.0)
    args = parser.parse_args()
    commands_run = {"derive": derive, "agree": agree, "resolve": resolve, "rescore": rescore}
    return commands_run[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
