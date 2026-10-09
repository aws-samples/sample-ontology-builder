"""How right a project's knowledge is, scored against the warehouse's own documentation of
its columns: an answer key the analyzer never sees (packages/core/tests/
test_reference_leak.py). Read only: the knowledge version as the worker keeps it, and
the reference CSV given. Only the label check calls a model (Claude, blind to which
side is which); its cost is said before it runs.

The reference is one row per column, with these headers: DB명, 테이블명, 테이블한글명,
컬럼명, 데이터타입, 컬럼한글명, 파티션 (V: a partition column), PK (V: of the key),
데이터 예시, 설명. A name with a %WORD% in it (a table every game has its own of) is a
template: every table of the knowledge it matches is scored as an instance of it.

Per check, what is compared:
- documentation already in the catalog: columns whose catalog comment holds their
  documented description. The analyzer reads the catalog, so where this is high the
  checks below score how it reads the catalog's own words, not an independent truth;
- keys: a table's key columns with its PK; its partition columns with its partition marks;
- types: each documented column's type;
- exclusions: a flag the description says leaves rows out of figures ("집계 제외", with
  its "Y: 제외" value), against the rules the knowledge carries: precision and recall;
- code domains: the values a description enumerates ("A/B/C", "1: 신규, 0: 기존"), against
  the column's values and its code domain's; enumerations that could not be read are
  counted, never guessed;
- time semantics: what the description says a figure is in time (당일: a day's state,
  누적: a total to date, 최근 N일: a rolling window, a 내역 table: events), against
  each measured metric's time_semantics; and how many metrics were measured at all;
- labels: each table's and column's label against its documented name, judged for
  meaning (agree, partial, wrong) or missing;
- joins: whether each join between documented tables meets its parent on the parent's
  documented key.

The report, names and all, goes to a local path git ignores; what is printed is numbers.

    uv run python scripts/knowledge_vs_reference.py REFERENCE.csv PROJECT_ID \\
        [--version N] [--out docs/local/eval/knowledge-vs-reference-<date>.md] [--judge]
"""

import argparse
import csv
import json
import random
import re
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from core.bedrock import usd
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.semantics import measured_columns

HEADERS = {
    "database": "DB명",
    "table": "테이블명",
    "table_label": "테이블한글명",
    "column": "컬럼명",
    "type": "데이터타입",
    "label": "컬럼한글명",
    "partition": "파티션",
    "key": "PK",
    "example": "데이터 예시",
    "about": "설명",
}
_TEMPLATE = re.compile(r"%[A-Za-z_]+%")
# A label's model: small, and Claude's (customer names go to Claude models only).
JUDGE_MODEL = "global.anthropic.claude-haiku-4-5-20251001-v1:0"
JUDGE_BATCH = 25


@dataclass(frozen=True)
class RefColumn:
    name: str
    type: str
    label: str
    partition: bool
    key: bool
    example: str
    about: str


@dataclass
class RefTable:
    database: str
    name: str
    label: str
    columns: list[RefColumn] = field(default_factory=list)

    @property
    def templated(self) -> bool:
        return bool(_TEMPLATE.search(self.database + self.name))

    def matches(self, name: str) -> bool:
        """A table of this name; a template's, any it fits."""
        parts = _TEMPLATE.split(self.name.lower())
        return bool(re.fullmatch(".+".join(re.escape(p) for p in parts), name.lower()))

    def in_database(self, database: str) -> bool:
        """Its documented database is the knowledge's, or what the knowledge's ends with
        (a documentation's "DW" for a catalog's "<prefix>_dw")."""
        doc, glue = self.database.lower(), database.lower()
        return glue == doc or glue.endswith("_" + doc)

    def column(self, name: str) -> RefColumn | None:
        return next((c for c in self.columns if c.name.lower() == name.lower()), None)


def read_reference(path: str) -> list[RefTable]:
    with open(path, encoding="utf-8-sig", newline="") as opened:
        rows = list(csv.DictReader(opened))
    missing = [h for h in HEADERS.values() if rows and h not in rows[0]]
    if missing:
        sys.exit(f"the reference lacks the columns {missing}")
    tables: dict[tuple[str, str], RefTable] = {}
    for row in rows:
        get = {k: (row.get(h) or "").strip() for k, h in HEADERS.items()}
        table = tables.setdefault(
            (get["database"], get["table"]),
            RefTable(get["database"], get["table"], get["table_label"]),
        )
        table.columns.append(
            RefColumn(
                name=get["column"],
                type=get["type"],
                label=get["label"],
                partition=bool(get["partition"]),
                key=bool(get["key"]),
                example=get["example"],
                about=get["about"],
            )
        )
    return list(tables.values())


def instances(
    reference: list[RefTable], snapshot: KnowledgeSnapshot
) -> list[tuple[RefTable, TableKnowledge]]:
    """Each documented table with each knowledge table it is (a template: every one), by
    its name; where tables of one name are in more than one database, the one in its
    documented database."""
    found = []
    for ref in reference:
        named = [t for t in sorted(snapshot.tables, key=lambda t: t.id) if ref.matches(t.name)]
        by_name: dict[str, list[TableKnowledge]] = {}
        for table in named:
            by_name.setdefault(table.name.lower(), []).append(table)
        for same in by_name.values():
            placed = [t for t in same if ref.in_database(t.database)]
            found += [(ref, t) for t in (placed if len(same) > 1 and placed else same)]
    return found


@dataclass
class Score:
    """One check: `agree` of `total`, and what it says beyond that, line by line (names
    in them: for the local report only)."""

    check: str
    agree: int = 0
    total: int = 0
    counts: Counter[str] = field(default_factory=Counter)
    lines: list[str] = field(default_factory=list)

    def said(self) -> str:
        return f"{self.check} {self.agree}/{self.total}"


def _lower(names: Iterable[str]) -> set[str]:
    return {n.lower() for n in names}


def _words(text: str) -> str:
    """Text as compared word for word: no spaces or underscores, any case."""
    return re.sub(r"[\s_]+", "", text).lower()


def score_overlap(pairs: list[tuple[RefTable, TableKnowledge]]) -> Score:
    """How much of the documentation the catalog itself already says: a column whose
    comment holds its documented description. The analyzer reads the catalog, so where
    this is high, the checks score how it reads the catalog's words, not an independent
    truth: said first, before any score is read."""
    score = Score("documentation already in the catalog")
    for ref, table in pairs:
        known = {c.name.lower(): c for c in table.columns}
        for column in ref.columns:
            held = known.get(column.name.lower())
            if held is None or not column.about:
                continue
            score.total += 1
            score.agree += _words(column.about) in _words(held.source_description)
    return score


def score_keys(pairs: list[tuple[RefTable, TableKnowledge]]) -> list[Score]:
    keys, parts = Score("keys"), Score("partitions")
    for ref, table in pairs:
        documented = _lower(c.name for c in ref.columns if c.key)
        known = _lower(table.key_columns)
        if not documented:
            keys.counts["no documented key"] += 1
        else:
            keys.total += 1
            how = (
                "same" if known == documented
                else "none known" if not known
                else "fewer" if known < documented
                else "more" if known > documented
                else "other"
            )  # fmt: skip
            keys.agree += how == "same"
            keys.counts[
                f"{how}, {'verified unique' if table.key_verified else 'not verified'}"
            ] += 1
            if how != "same":
                keys.lines.append(f"{table.id}: {sorted(known)} vs {sorted(documented)}")
        marked = _lower(c.name for c in ref.columns if c.partition)
        held = _lower(
            [*table.temporal_partition_keys, *(c.name for c in table.columns if c.partition_key)]
        )
        parts.total += 1
        parts.agree += held == marked
        if held != marked:
            parts.lines.append(f"{table.id}: {sorted(held)} vs {sorted(marked)}")
    return [keys, parts]


_SAME_TYPE = {"varchar": "string", "char": "string", "integer": "int"}


def _type(kind: str) -> str:
    bare = kind.lower().split("(")[0].strip()
    return _SAME_TYPE.get(bare, bare)


def score_types(pairs: list[tuple[RefTable, TableKnowledge]]) -> Score:
    score = Score("types")
    for ref, table in pairs:
        known = {c.name.lower(): c for c in table.columns}
        for column in ref.columns:
            held = known.get(column.name.lower())
            if held is None:
                score.counts["not in the knowledge"] += 1
                score.lines.append(f"{table.id}.{column.name}: not in the knowledge")
                continue
            score.total += 1
            if _type(held.type) == _type(column.type):
                score.agree += 1
            else:
                score.counts[f"{_type(column.type)} read as {_type(held.type)}"] += 1
    return score


_PAIR = re.compile(r"([A-Za-z0-9_]+)\s*:\s*([^,/)]+)")


def excluding_value(about: str) -> str | None:
    """The value of a flag its description says leaves rows out of figures ("집계 제외
    대상 여부 (Y: 제외, N: 포함)"): the code whose words say 제외. None: not such a flag."""
    if not re.search(r"집계", about) or not re.search(r"제외", about):
        return None
    inside = re.findall(r"\(([^()]*)\)", about)
    for group in inside:
        named = [(code, words) for code, words in _PAIR.findall(group) if "제외" in words]
        if len(named) == 1:
            return str(named[0][0])
    return None


def score_exclusions(pairs: list[tuple[RefTable, TableKnowledge]]) -> list[Score]:
    expected = {
        (table.id, column.name.lower(), value)
        for ref, table in pairs
        for column in ref.columns
        if (value := excluding_value(column.about)) is not None
    }
    carried = {
        (table.id, c.name.lower(), c.excludes_rows_when)
        for _, table in pairs
        for c in table.columns
        if c.excludes_rows_when is not None
    }
    proposed = {
        (table.id, c.name.lower(), c.proposed_exclusion)
        for _, table in pairs
        for c in table.columns
        if c.proposed_exclusion is not None
    }
    both = expected & carried
    precision = Score("exclusion precision", len(both), len(carried))
    recall = Score("exclusion recall", len(both), len(expected))
    for missed in sorted(expected - carried):
        how = "proposed, waiting" if missed in proposed else "not carried"
        if any(c[:2] == missed[:2] for c in carried):
            how = "another value"
        recall.counts[how] += 1
        recall.lines.append(f"{missed[0]}.{missed[1]} = {missed[2]}: {how}")
    for extra in sorted(carried - expected):
        precision.lines.append(f"{extra[0]}.{extra[1]} = {extra[2]}: not documented as one")
    return [precision, recall]


@dataclass(frozen=True)
class Enumeration:
    codes: frozenset[str]
    # Ends with 등 ("and so on"): the codes named are some of them.
    open: bool


def enumeration(about: str) -> Enumeration | str | None:
    """The codes a description lists in parentheses: "A/B/C", "신규 NRU / 잔존 RETAIN",
    "1: 신규, 0: 기존", "4:신용카드/61: MyCard 등". None: it lists none. "unread": it looks
    like a list (a / or a : in parentheses) but could not be read as one."""
    groups = [g for g in re.findall(r"\(([^()]*)\)", about) if "/" in g or ":" in g]
    if not groups:
        return None
    group = groups[-1].strip()
    if "+" in group:
        return "unread"  # positions of a bitmap, not codes
    open_ = bool(re.search(r"등\s*$", group))
    body = re.sub(r"\s*등\s*$", "", group)
    if ":" in body:
        codes = [code for code, _ in _PAIR.findall(body)]
        if len(codes) < (1 if open_ else 2) or len(codes) != len(re.split(r"\s*[,/]\s*", body)):
            return "unread"
    else:
        codes = []
        for piece in re.split(r"\s*/\s*", body):
            tokens = re.findall(r"[A-Z0-9][A-Z0-9_]*", piece)
            if len(tokens) != 1:
                return "unread"
            codes.append(tokens[0])
        if len(codes) < (1 if open_ else 2):
            return "unread"
    return Enumeration(frozenset(codes), open_)


def score_code_domains(
    pairs: list[tuple[RefTable, TableKnowledge]], snapshot: KnowledgeSnapshot
) -> list[Score]:
    domains = {d.id: d for d in snapshot.code_domains}
    columns, codes = Score("code domains (columns)"), Score("code domains (codes)")
    for ref, table in pairs:
        known = {c.name.lower(): c for c in table.columns}
        for column in ref.columns:
            listed = enumeration(column.about)
            if listed is None:
                continue
            if listed == "unread":
                columns.counts["unread"] += 1
                columns.lines.append(f"{table.id}.{column.name}: unread: {column.about}")
                continue
            assert isinstance(listed, Enumeration)
            held = known.get(column.name.lower())
            values = set(held.values) if held else set()
            if held and held.code_domain in domains:
                values |= set(domains[held.code_domain].values)
            if not values:
                columns.counts["no values known"] += 1
                columns.lines.append(f"{table.id}.{column.name}: no values known")
                continue
            found = listed.codes & values
            columns.total += 1
            codes.total += len(listed.codes)
            codes.agree += len(found)
            if found == listed.codes:
                columns.agree += 1
            extra = values - listed.codes
            if extra and not listed.open:
                columns.counts["values beyond a closed list"] += 1
            if found != listed.codes or (extra and not listed.open):
                columns.lines.append(
                    f"{table.id}.{column.name}: documented {sorted(listed.codes)}"
                    f"{' (open)' if listed.open else ''}, known {sorted(values)[:20]}"
                )
    return [columns, codes]


def documented_time(ref: RefTable, columns: list[str]) -> str | None:
    """What the documentation says a figure over `columns` is in time, from those
    columns' names and descriptions first, then the table's name; None: it does not say."""
    words = " ".join(
        f"{c.label} {c.about}" for name in columns if (c := ref.column(name)) is not None
    )
    if re.search(r"최근\s*\d+\s*일", words):
        return "rolling"
    if "누적" in words:
        return "cumulative"
    if "당일" in words:
        return "state"
    if "내역" in ref.label:
        return "event"
    return None


def score_time(
    pairs: list[tuple[RefTable, TableKnowledge]], snapshot: KnowledgeSnapshot
) -> list[Score]:
    by_table = {table.id: (ref, table) for ref, table in pairs}
    coverage, agreement = Score("time semantics measured"), Score("time semantics")
    for metric in snapshot.metrics:
        if metric.table not in by_table or metric.status != "valid":
            continue
        ref, table = by_table[metric.table]
        coverage.total += 1
        measured = metric.time_semantics not in (None, "unknown")
        coverage.agree += measured
        coverage.counts[metric.time_semantics or "not measured"] += 1
        if not measured:
            continue
        said = documented_time(ref, measured_columns(table, metric) or [metric.target_column or ""])
        if said is None:
            agreement.counts["documentation silent"] += 1
            continue
        agreement.total += 1
        if said == metric.time_semantics:
            agreement.agree += 1
        else:
            agreement.counts[f"documented {said}, measured {metric.time_semantics}"] += 1
            agreement.lines.append(
                f"{metric.id}: documented {said}, measured {metric.time_semantics}"
            )
    return [coverage, agreement]


# A template's placeholder in a documented name ("%게임%_공통유저마스터"): no word of it.
_PLACEHOLDER = re.compile(r"%[^%]+%_?")


@dataclass
class Labels:
    """The labels of the documented tables and columns: those to judge (where, documented
    name, knowledge label); how many have none of their own (empty, or the raw name); how
    many say the documented name word for word (spacing aside), agreeing with no judge
    asked; and of the columns, how many the catalog's own comment already names as the
    documentation does (a label then says less of the analyzer's reading)."""

    judged: list[tuple[str, str, str]] = field(default_factory=list)
    missing: Counter[str] = field(default_factory=Counter)
    alike: int = 0
    told: int = 0
    columns: int = 0


def label_pairs(pairs: list[tuple[RefTable, TableKnowledge]]) -> Labels:
    found = Labels()
    for ref, table in pairs:
        named = [("table", table.id, ref.label, table.label, table.name)]
        known = {c.name.lower(): c for c in table.columns}
        for column in ref.columns:
            held = known.get(column.name.lower())
            if held is None:
                continue
            named.append(
                ("column", f"{table.id}.{column.name}", column.label, held.label, held.name)
            )
            documented = _words(_PLACEHOLDER.sub("", column.label))
            found.columns += 1
            found.told += bool(documented) and documented in _words(held.source_description)
        for kind, where, documented, label, raw in named:
            if not documented:
                continue
            if not label.strip() or label.strip().lower() == raw.lower():
                found.missing[kind] += 1
                continue
            documented = _PLACEHOLDER.sub("", documented)
            if _words(documented) == _words(label):
                found.alike += 1
                continue
            found.judged.append((where, documented, label))
    return found


JUDGE_SYSTEM = (
    "Each numbered line gives two names, A and B, that two sources gave the same database "
    "table or column. Say whether they mean the same thing. agree: the same meaning "
    "(wording, language or abbreviation may differ). partial: overlapping, but one is "
    "broader, narrower, or misses a qualifier that changes what is counted. wrong: they "
    'mean different things. Answer with JSON only: a list of {"i": <line number>, '
    '"v": "agree" | "partial" | "wrong"}.'
)


def judge_labels(
    judged: list[tuple[str, str, str]], ask: Callable[[str], str], seed: int = 7
) -> list[str]:
    """Each pair's verdict, in order ("unread" for one the answer left out), asked in
    batches with A and B shuffled so the model cannot tell the documentation's side."""
    rng = random.Random(seed)
    verdicts: list[str] = []
    for start in range(0, len(judged), JUDGE_BATCH):
        batch = judged[start : start + JUDGE_BATCH]
        lines = []
        for i, (_, documented, label) in enumerate(batch, 1):
            a, b = (documented, label) if rng.random() < 0.5 else (label, documented)
            lines.append(f"{i}. A: {a} | B: {b}")
        said = ask("\n".join(lines))
        found = {}
        try:
            for item in json.loads(said[said.index("[") : said.rindex("]") + 1]):
                found[int(item["i"])] = str(item["v"])
        except ValueError, KeyError, TypeError:
            pass
        verdicts += [found.get(i, "unread") for i in range(1, len(batch) + 1)]
    return verdicts


def score_labels(labels: Labels, verdicts: list[str]) -> Score:
    score = Score("labels")
    counted = Counter(verdicts)
    score.total = labels.alike + len(verdicts) + sum(labels.missing.values())
    score.agree = labels.alike + counted["agree"]
    score.counts["agree, word for word"] = labels.alike
    score.counts.update({f"{v}, judged": n for v, n in counted.items()})
    score.counts.update({f"missing ({k})": n for k, n in labels.missing.items()})
    score.counts["columns whose catalog comment already names them so"] = labels.told
    score.counts["columns"] = labels.columns
    judged = labels.judged
    wrong = [
        (w, d, k, v)
        for (w, d, k), v in zip(judged, verdicts, strict=True)
        if v in ("wrong", "partial")
    ]
    for where, documented, label, v in random.Random(3).sample(wrong, min(20, len(wrong))):
        score.lines.append(f"{v}: {where}: documented '{documented}', known '{label}'")
    return score


def score_joins(pairs: list[tuple[RefTable, TableKnowledge]], snapshot: KnowledgeSnapshot) -> Score:
    refs = {table.id: ref for ref, table in pairs}
    score = Score("joins on documented keys")
    for join in snapshot.joins:
        if join.child_table not in refs or join.parent_table not in refs:
            continue
        key = _lower(c.name for c in refs[join.parent_table].columns if c.key)
        # Its pairs, the values it fixes, and the day it meets the parent on, if any.
        dated = [join.aligned_on[1]] if join.aligned_on else []
        met = _lower([p for _, p in join.pairs] + [c for c, _ in join.parent_conditions] + dated)
        if not key:
            score.counts["parent has no documented key"] += 1
            continue
        score.total += 1
        if met <= key:
            score.agree += 1
            whole = met in (key, key - _partitions(refs[join.parent_table]))
            score.counts["the whole key" if whole else "part of the key"] += 1
        else:
            score.counts["off the key"] += 1
            score.lines.append(f"{join.id}: meets {sorted(met)}, key {sorted(key)}")
    return score


def _partitions(ref: RefTable) -> set[str]:
    return _lower(c.name for c in ref.columns if c.partition)


def render(
    project: str,
    version: int,
    pairs: list[tuple[RefTable, TableKnowledge]],
    reference: list[RefTable],
    scores: list[Score],
    spent: str,
) -> str:
    matched = Counter(ref.name for ref, _ in pairs)
    lines = [
        f"# Knowledge vs reference — {project} v{version} ({time.strftime('%Y-%m-%d')})",
        "",
        f"Reference: {len(reference)} tables ({sum(r.templated for r in reference)} templates), "
        f"{sum(len(r.columns) for r in reference)} columns. Knowledge instances matched: "
        f"{len(pairs)}; documented tables with none: "
        f"{sum(1 for r in reference if not matched[r.name])}.",
        f"Matched in another database than documented: "
        f"{sum(1 for r, t in pairs if not r.in_database(t.database))}.",
        f"Label judging: {spent}",
        "",
        "| check | agree | of | rate |",
        "|---|---|---|---|",
    ]
    for s in scores:
        rate = f"{s.agree / s.total:.0%}" if s.total else "—"
        lines.append(f"| {s.check} | {s.agree} | {s.total} | {rate} |")
    for s in scores:
        if not (s.counts or s.lines):
            continue
        lines += ["", f"## {s.check}", ""]
        lines += [f"- {k}: {n}" for k, n in sorted(s.counts.items())]
        if s.lines:
            lines += ["", *(f"    {line}" for line in s.lines)]
    unmatched = [r for r in reference if not matched[r.name]]
    if unmatched:
        lines += ["", "## documented tables the knowledge has none of", ""]
        lines += [f"- {r.database}.{r.name}" for r in unmatched]
    return "\n".join(lines) + "\n"


def _bedrock_ask(model: str) -> tuple[Callable[[str], str], dict[str, int]]:
    from adapters.models.bedrock import model_client

    client = model_client()
    used = {"input": 0, "output": 0}

    def ask(text: str) -> str:
        reply = client.converse(
            modelId=model,
            system=[{"text": JUDGE_SYSTEM}],
            messages=[{"role": "user", "content": [{"text": text}]}],
            inferenceConfig={"maxTokens": 2000},
        )
        used["input"] += reply["usage"]["inputTokens"]
        used["output"] += reply["usage"]["outputTokens"]
        return "".join(part.get("text", "") for part in reply["output"]["message"]["content"])

    return ask, used


def _load(project_id: str, version: int | None) -> KnowledgeSnapshot:
    from knoria_ops import load_deployed_settings

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.knowledge_store import find_version, load_snapshot
    from application.settings import get_settings

    # The deployed settings, read first: Settings built before them fails (Cognito's
    # fields unset), as an operator's script runs (2026-10-06).
    load_deployed_settings()
    settings = get_settings()
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    found = (
        knowledge.active(project_id)
        if version is None
        else find_version(knowledge, project_id, version)
    )
    if found is None:
        sys.exit(f"{project_id} has no such knowledge version")
    return load_snapshot(S3ArtifactStore(settings.artifact_bucket), found)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("reference")
    parser.add_argument("project_id")
    parser.add_argument("--version", type=int)
    parser.add_argument(
        "--out", default=time.strftime("docs/local/eval/knowledge-vs-reference-%Y-%m-%d.md")
    )
    parser.add_argument("--judge", action="store_true", help="judge the labels with the model")
    parser.add_argument("--model", default=JUDGE_MODEL)
    args = parser.parse_args()
    if subprocess.run(["git", "check-ignore", "-q", args.out], check=False).returncode != 0:
        sys.exit(f"{args.out} is not ignored by git: the report names the customer's tables")

    reference = read_reference(args.reference)
    snapshot = _load(args.project_id, args.version)
    pairs = instances(reference, snapshot)
    labels = label_pairs(pairs)
    judged = labels.judged
    calls = -(-len(judged) // JUDGE_BATCH)
    # At the judge model's price (core.bedrock): none, the cost is said unknown.
    expected = {"input": len(judged) * 40 + calls * 250, "output": len(judged) * 12}
    estimate = usd(expected, args.model)
    about = f"about ${estimate:.2f}" if estimate is not None else "cost unknown (no price)"
    print(f"labels to judge: {len(judged)} in {calls} calls of {args.model}, {about}")
    if args.judge:
        ask, used = _bedrock_ask(args.model)
        verdicts = judge_labels(judged, ask)
        cost = usd(used, args.model)
        tokens = f"{used['input']} in / {used['output']} out tokens"
        dollars = f"${cost:.3f}" if cost is not None else "cost unknown (no price)"
        spent = f"{len(judged)} pairs, {calls} calls, {tokens}, {dollars}"
    else:
        verdicts, spent = ["not judged"] * len(judged), "not run (--judge)"
    scores = [
        score_overlap(pairs),
        *score_keys(pairs),
        score_types(pairs),
        *score_exclusions(pairs),
        *score_code_domains(pairs, snapshot),
        *score_time(pairs, snapshot),
        score_labels(labels, verdicts),
        score_joins(pairs, snapshot),
    ]
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(
        render(args.project_id, snapshot.version, pairs, reference, scores, spent), encoding="utf-8"
    )
    print(", ".join(s.said() for s in scores))
    print(f"report: {args.out}")


if __name__ == "__main__":
    main()
