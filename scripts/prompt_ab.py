"""Does a prompt or tool-schema change make the model answer worse? The same questions are
asked, several times each, with the base ref's prompts and with this tree's, and what the
answers do is counted without running any SQL.

The model smoke asks whether the model accepts each request; a request it accepts can
still be read worse (a direct-path catalog telling a partition's measured distance made
the model read an event table on its newest partition alone in 7-8 of 12 answers, 0
before). Here each answer path whose request differs between the base (the merge-base of
`main` by default) and the working tree is asked on a synthetic warehouse (the fixture
under scripts/tests/fixtures/prompt_ab) or, for a local run, on a knowledge snapshot
and eval questions given. The base's core is its own files, taken from git into a
temporary folder and imported in a subprocess; the candidate is this tree's. What is
counted per answer:

- direct: invalid (no answer in shape), refused, SQL that does not parse, SQL naming a
  table or column not in the catalog, SQL reading a dated-partition table on one
  partition equality and no range (its newest partition alone);
- intent: invalid, refused, asked back, split in parts (on single questions a false
  split), specs the plan compiler refuses; which measures it chose (a published metric, a
  raw aggregate, a derived figure);
- direct/sparql: an explicit time_axis the production structural validator rejects;
- sparql: invalid, refused, SPARQL that does not parse;
- review: a right answer doubted, a wrong one passed;
- interpret: invalid, a name left empty or its description again; role changes.

WORSE when a bad count rises by more than max(1, 10% of a path's runs), or any candidate
time_axis violates the production contract; the exit is then 1. A JSON report goes to
<git common dir>/knoria/prompt-ab/<UTC>-<HEAD>.json (shared by every
worktree, never in git), with a digest of each path's requests on the fixture: the commit
hook runs the same comparison with no model call (HEAD against the staged tree) and is
silent on a request a report measured, whichever commit or worktree it was run on.

    mise run prompt-ab [-- --runs 3 --paths direct --snapshot S.json --cases Q.jsonl]
    mise run prompt-ab -- --detect-only      (which paths' requests changed; no model call)
"""

import argparse
import contextlib
import copy
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import sqlglot
from older_layouts import old_layout, read_older_names

# A side's worker runs with its core on PYTHONPATH (run_sides): a base of the older layout
# (packages/core/src/knoria_core) is read as `core` from before anything imports it
# (model_budget does, below).
if os.environ.get("PYTHONPATH") and old_layout(Path(os.environ["PYTHONPATH"])):
    read_older_names({"core"})

from model_budget import Budgeted, BudgetSpent
from snapshot_file import load_snapshot_file
from sqlglot import exp

if TYPE_CHECKING:
    # Imported where they run: a base's core is not this tree's.
    from core.knowledge.model import KnowledgeSnapshot
    from core.query.spec import QuerySpec

ROOT = Path(__file__).resolve().parents[1]
# The core package: its folder (`import core` from packages/). A tree from before it was
# kept it under packages/core/src/knoria_core (OLD_CORE), read as `core` (older_layouts).
CORE = "packages/core"
OLD_CORE = "packages/core/src"
FIXTURES = ROOT / "scripts" / "tests" / "fixtures" / "prompt_ab"
FIXTURE_SNAPSHOT = FIXTURES / "snapshot.json"
FIXTURE_CASES = FIXTURES / "cases.json"


def reports(root: Path = ROOT) -> Path:
    """<git common dir>/knoria/prompt-ab: the reports every worktree reads and writes,
    beside the identifier list, never in git (one worktree's run measures the requests
    another commits or merges)."""
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return Path(common) / "knoria" / "prompt-ab"


def shown(path: Path) -> str:
    """A report's path as said: from this tree when in it, else whole (the reports sit in
    the git common dir, outside every worktree but the main one)."""
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


MODEL = "global.anthropic.claude-sonnet-5-5"

PATHS = ("intent", "direct", "sparql", "review", "interpret")
INTENT_ENGINES = ("llm", "llm_membership")
# These sources affect the agent's requests or streaming protocol, which the five
# measured paths below do not exercise. This is change detection, not an agent verdict.
AGENT_SOURCES = frozenset(
    {
        "packages/application/questions/agent_loop.py",
        "packages/application/questions/agent_models.py",
        "packages/application/questions/answer_grounding.py",
        "packages/application/settings.py",
        "packages/adapters/models/agent_chat.py",
        "packages/adapters/models/agent_streaming.py",
        "packages/adapters/models/forced_tool.py",
        "packages/adapters/models/observed.py",
        "packages/apps/answerer/src/knoria_answerer/main.py",
        "packages/core/response_language.py",
        "packages/core/prompts/question/agent/system.md",
        "packages/core/prompts/question/answer-coverage/system.md",
        "packages/core/prompts/question/answer-script/repair.md",
        "packages/core/prompts/question/forced-tool/told.md",
        "packages/core/prompts/question/response-language/instruction.md",
        "packages/mcp_contract/agent.py",
        "packages/mcp_contract/documents.py",
        "packages/mcp_contract/server.py",
    }
)


def agent_sources(paths: list[str]) -> list[str]:
    return sorted(AGENT_SOURCES.intersection(paths))


def agent_coverage_advisory(paths: list[str]) -> str:
    changed = agent_sources(paths)
    if not changed:
        return ""
    return (
        "ADVISORY: agent chat sources changed outside the measured prompt-ab paths: "
        + ", ".join(changed)
        + ". Agent SYSTEM/settings/tools and begin_answer/stream_compose are not evaluated "
        "by this comparison; agent quality and streaming need separate measurement."
    )


# Per path: the counts a rise in is worse, then the ones only shown.
BAD = {
    # split: a question read as independent computations; on a set of single questions
    # a rise is a false split.
    # time_unasked / time_dropped: a time breakdown the gold's answer has not / has, judged
    # by the gold's own shape (never by the words the intent's rule gives as examples).
    "intent": (
        "invalid",
        "refused",
        "asked",
        "compile_error",
        "split",
        "time_unasked",
        "time_dropped",
    ),
    # cumulative_dropped: a question asking a total to date answered by a query that sums
    # over no expanding range (the total to date left out). firewall_refused_final: SQL the
    # product's firewall refuses after the one rewrite an answer gets (direct.answer_directly
    # writes it again with the refusal), what the person sees; the first SQL's refusal is a
    # call and its time spent (info).
    "direct": (
        "invalid",
        "refused",
        "unparsed",
        "firewall_refused_final",
        "newest_only",
        "cumulative_dropped",
        "stated_missed",
        "axis_invalid",
    ),
    # empty: said answerable with no SPARQL; mismatched: values not written as their
    # columns hold them (or a class written as a property), each sent back for repair.
    # contradictory: SPARQL written under answerable=false.
    "sparql": (
        "invalid",
        "refused",
        "unparsed",
        "empty",
        "mismatched",
        "contradictory",
        "cumulative_dropped",
        "stated_missed",
        "axis_invalid",
    ),
    # false_refusal: a right answer doubted of a kind the answer path refuses on
    # (REFUSED_KINDS): what that gate would wrongly turn away.
    "review": ("invalid", "doubted", "missed", "false_refusal"),
    "interpret": ("invalid", "unnamed"),
}
INFO = {
    # time_unjudged: an answer of a question with no gold shape to judge its time by.
    "intent": (
        "answered",
        "metric_measures",
        "raw_measures",
        "derived_measures",
        "days_written",
        # days_unstated: stated days with no quote of the question's words naming their year
        # (one rule for both sides, here: the base's core may not have it).
        "days_unstated",
        "time_unjudged",
    ),
    "direct": ("answered", "firewall_refused"),
    "sparql": ("answered",),
    "review": ("doubts", "kind_missing", "column_missing"),
    "interpret": ("role_changes", "issues"),
}
SHARE = 0.1
_SPARQL_PARSE = threading.RLock()


# What the SQL an answer wrote does, read structurally.


def _parsed(sql: str) -> exp.Expr | None:
    if not sql.strip():
        return None
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.SqlglotError:
        return None
    return tree if isinstance(tree, exp.Query) else None


def parses(sql: str) -> bool:
    return _parsed(sql) is not None


def _outside_queries(node: exp.Expr) -> Iterator[exp.Expr]:
    """The nodes of `node`, not those of a query nested in it."""
    return node.walk(prune=lambda n: n is not node and isinstance(n, exp.Subquery | exp.Query))


def _conditions(select: exp.Expr) -> list[exp.Expr]:
    found = []
    if (where := select.args.get("where")) is not None:
        found.append(where.this)
    for join in select.args.get("joins") or []:
        if (on := join.args.get("on")) is not None:
            found.append(on)
    return found


def _bound(column: exp.Column, root: exp.Expr) -> str:
    """How the predicate holding `column` bounds it: "pin" (equal to one value), "range"
    (a range or several values) or "" (anything else: a join, a function around it)."""
    child: exp.Expr = column
    parent = column.parent
    while parent is not None and child is not root:
        if isinstance(parent, exp.And | exp.Or | exp.Not | exp.Where):
            return ""
        if isinstance(parent, exp.EQ):
            other = parent.expression if parent.this is child else parent.this
            joined = any(isinstance(n, exp.Column) for n in _outside_queries(other))
            return "" if joined else "pin"
        if isinstance(parent, exp.In):
            if parent.this is not child:
                return ""
            one = parent.args.get("query") is not None or len(parent.expressions) == 1
            return "pin" if one else "range"
        if isinstance(parent, exp.GT | exp.GTE | exp.LT | exp.LTE | exp.Between):
            return "range"
        child, parent = parent, parent.parent
    return ""


# A total to date, in the words READING gives the paths (knowledge/semantics.py).
_TO_DATE = re.compile(
    r"누적|지금까지|\bcumulative\b|\bto date\b|\brunning total\b|累計|これまで", re.IGNORECASE
)
_ORDERED = (exp.LT, exp.LTE, exp.GT, exp.GTE)


def asks_to_date(question: str) -> bool:
    return bool(_TO_DATE.search(question))


def _expanding_window(w: exp.Window) -> bool:
    """A window SUM or COUNT whose frame runs from the partition's first row: ordered with
    no frame (the default, RANGE UNBOUNDED PRECEDING) or one from UNBOUNDED PRECEDING
    that does not run to its last."""
    if not isinstance(w.this, exp.Sum | exp.Count):
        return False
    spec = w.args.get("spec")
    if spec is None:
        return w.args.get("order") is not None
    start = str(spec.args.get("start") or "").upper()
    end = str(spec.args.get("end") or "").upper()
    following = str(spec.args.get("end_side") or "").upper() == "FOLLOWING"
    return start == "UNBOUNDED" and not (end == "UNBOUNDED" and following)


def expanding_sql(sql: str) -> bool:
    """The SQL sums or counts over an expanding range: an expanding window, or a select
    that sums or counts and compares two columns by order (a self-join, a correlated
    subquery: each row's total over the rows up to it)."""
    tree = _parsed(sql)
    if tree is None:
        return False
    if any(_expanding_window(w) for w in tree.find_all(exp.Window)):
        return True
    for select in tree.find_all(exp.Select):
        if not any(isinstance(a, exp.Sum | exp.Count) for a in _outside_queries(select)):
            continue
        where = select.args.get("where")
        conditions = [where] if where else []
        conditions += [j.args["on"] for j in select.args.get("joins") or [] if j.args.get("on")]
        for condition in conditions:
            for c in condition.find_all(*_ORDERED):
                if c.this.find(exp.Column) and c.expression.find(exp.Column):
                    return True
    return False


def expanding_sparql(sparql: str) -> bool:
    """The SPARQL sums or counts and compares two variables by order (a subquery joined
    on it: each bucket's total over the rows up to it); SPARQL has no window."""
    from rdflib.plugins.sparql.parser import parseQuery
    from rdflib.plugins.sparql.parserutils import CompValue
    from rdflib.term import Variable

    try:
        with _SPARQL_PARSE:
            tree = parseQuery(sparql)
    except Exception:  # the parser raises several kinds
        return False

    def nodes(x: Any) -> Iterator[Any]:
        yield x
        if isinstance(x, dict):
            for v in x.values():
                yield from nodes(v)
        elif isinstance(x, list | tuple) or type(x).__name__ == "ParseResults":
            for v in x:
                yield from nodes(v)

    def has_variable(x: Any) -> bool:
        return any(isinstance(n, Variable) for n in nodes(x))

    found = list(nodes(tree))
    summed = any(
        isinstance(n, CompValue) and n.name in ("Aggregate_Sum", "Aggregate_Count") for n in found
    )
    ordered = any(
        isinstance(n, CompValue)
        and n.name == "RelationalExpression"
        and dict.get(n, "op") in ("<", "<=", ">", ">=")
        and has_variable(dict.get(n, "expr"))
        and has_variable(dict.get(n, "other"))
        for n in found
    )
    return summed and ordered


def newest_only(sql: str, partitioned: dict[str, str]) -> list[str]:
    """The dated-partition tables (id -> partition key) some read of which holds one
    equality on the key and no range on it: the newest partition, or any one, alone."""
    tree = _parsed(sql)
    if tree is None:
        return []
    keys = {t.lower(): k.lower() for t, k in partitioned.items()}
    found = set()
    for table in tree.find_all(exp.Table):
        table_id = f"{table.db}.{table.name}".lower()
        key = keys.get(table_id)
        select = table.parent_select
        if not key or select is None:
            continue
        alias = table.alias_or_name.lower()
        bounds = set()
        for condition in _conditions(select):
            for node in _outside_queries(condition):
                if not isinstance(node, exp.Column) or node.name.lower() != key:
                    continue
                if node.table and node.table.lower() != alias:
                    continue
                bounds.add(_bound(node, condition))
        if "pin" in bounds and "range" not in bounds:
            found.add(table_id)
    return sorted(found)


def firewall_refusal(sql: str, snapshot: Any) -> str:
    """Why the product would not run the SQL, "" when it would: the read-only check and the
    firewall (query/firewall.guard_sql) over its first known table's source, as
    direct.answer_directly and the question's runner check every SQL a model writes (a
    person's scope and the rules hidden from them aside: everything is in scope here). One
    resolution of names, the product's: an alias is its own query level's."""
    from core.query.evaluate import NotReadOnly, read_only_tables
    from core.query.firewall import Refused, guard_sql, source_columns

    known = {f"{t.database}.{t.name}": t for t in snapshot.tables}
    try:
        tables = read_only_tables(sql)
        base = next(known[t] for t in sorted(tables) if t in known)
        guard_sql(sql, source_columns(snapshot, base.source_id))
    except (NotReadOnly, StopIteration) as error:
        return f"읽기 전용 SELECT 한 문장이 아니거나 아는 테이블이 없습니다: {error}"
    except Refused as error:
        return str(error)
    return ""


# What direct.answer_directly tells the model of SQL that did not run, before it writes it
# again (test_prompt_ab holds the two to one text).
def run_failed(error: str) -> str:
    return f"실행 실패: {error}"


def tables_read(sql: str) -> list[str]:
    """The tables (database.table) a query reads, its CTEs aside; [] when it does not parse."""
    tree = _parsed(sql)
    if tree is None:
        return []
    ctes = {c.alias_or_name for c in tree.find_all(exp.CTE)}
    return sorted(
        {f"{t.db}.{t.name}" for t in tree.find_all(exp.Table) if t.db and t.name not in ctes}
    )


def gold_by_time(sql: str, snapshot: Any) -> bool | None:
    """Whether a gold's answer is broken down over time: a column of its outermost select,
    or a group of it, is a time (a time column, or a day or month made of one), traced
    through the CTEs, subqueries and UNNESTs it reads. A figure that is a date (MIN of a
    day) is no breakdown, nor a CASE over a day (a split into named parts, not a grain).
    None: it does not parse."""
    from core.knowledge.sql import is_time

    tree = _parsed(sql)
    if tree is None:
        return None
    outer = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    if outer is None:
        return None
    times = {c.name.lower() for t in snapshot.tables for c in t.columns if is_time(c)}
    times |= {k.lower() for t in snapshot.tables for k in t.temporal_partition_keys}
    # What each name a query makes is made of: a projection's alias, or a column of an
    # UNNEST (a calendar's days, unnested from a sequence of them).
    made: dict[str, exp.Expr] = {}
    for select in tree.find_all(exp.Select):
        for e in select.expressions:
            if isinstance(e, exp.Alias):
                made.setdefault(e.alias.lower(), e.this)
    for unnest in tree.find_all(exp.Unnest):
        alias = unnest.args.get("alias")
        for name in alias.columns if alias else []:
            made.setdefault(name.name.lower(), unnest)
    days = (exp.DateTrunc, exp.TimestampTrunc, exp.Date, exp.TsOrDsToDate, exp.StrToDate)

    def timed(e: exp.Expr, seen: frozenset[str]) -> bool:
        if isinstance(e, exp.AggFunc) and not isinstance(e, exp.Min | exp.Max):
            return False
        # A calendar's bounds are the MIN and MAX of its days; a figure is any other one.
        held = {
            id(n)
            for inner in e.find_all(exp.Case, exp.AggFunc)
            if isinstance(inner, exp.Case) or not isinstance(inner, exp.Min | exp.Max)
            for n in inner.walk()
        }
        # A subquery's conditions keep its rows; they are not its value.
        held |= {id(n) for kept in e.find_all(exp.Where, exp.Having, exp.Join) for n in kept.walk()}
        if any(id(n) not in held for n in e.find_all(*days)):
            return True
        for c in e.find_all(exp.Column):
            name = c.name.lower()
            if id(c) in held:
                continue
            if name in times:
                return True
            if name in made and name not in seen and timed(made[name], seen | {name}):
                return True
        return False

    def column(e: exp.Expr) -> bool:
        """A column of the answer that is a time, never a figure (an aggregate) that is."""
        e = e.this if isinstance(e, exp.Alias) else e
        return not isinstance(e, exp.AggFunc) and timed(e, frozenset())

    group = outer.args.get("group")
    keys = list(group.expressions) if group else []
    for i, g in enumerate(keys):
        if isinstance(g, exp.Literal) and g.is_int and 0 < int(g.this) <= len(outer.expressions):
            keys[i] = outer.expressions[int(g.this) - 1]
    return any(column(e) for e in [*outer.expressions, *keys])


def intent_choice(spec: Any) -> tuple[list[str], list[str]]:
    """What a QuerySpec chose: each figure (a metric, or an aggregate of a column) and the
    time it counts by; and the tables those are of."""
    choice, tables = set(), set()
    for m in spec.measures:
        if m.metric:
            choice.add(f"metric {m.metric}")
            tables.add(m.metric.rsplit(".", 1)[0])
        elif m.table:
            choice.add(f"{m.aggregation}({m.table}.{m.column or '*'})")
            tables.add(m.table)
    for d in spec.dimensions:
        if d.time_grain and d.table:
            choice.add(f"time {d.table}.{d.column}")
            tables.add(d.table)
    period = spec.period
    if period is not None and period.column is not None:
        choice.add(f"time {period.column.table}.{period.column.column}")
        tables.add(period.column.table)
    return sorted(choice), sorted(tables)


def _modal(runs: list[dict[str, Any]]) -> tuple[str, ...] | None:
    found = Counter(tuple(r["detail"].get("choice") or ()) for r in runs if "choice" in r["detail"])
    return found.most_common(1)[0][0] if found else None


def choices(
    base: list[dict[str, Any]], candidate: list[dict[str, Any]], expected: dict[str, list[str]]
) -> dict[str, Any]:
    """How the candidate's choices moved from the base's most common one, per case. Where
    the tables a right answer reads are known (`expected`, from the gold SQL), a moved run
    goes toward them (its tables among them, the base's not) or away (the reverse)."""
    by_case: dict[str, dict[str, Any]] = {}
    moved = away = toward = matched_moves = 0
    moved_questions: list[str] = []
    away_questions: list[str] = []
    for case in sorted({r["case"] for r in base} | {r["case"] for r in candidate}):
        mine = [r for r in candidate if r["case"] == case and "choice" in r["detail"]]
        theirs = [r for r in base if r["case"] == case]
        modal = _modal(theirs)
        if modal is None or not mine:
            continue
        gold = set(expected.get(case) or [])
        base_tables = {
            t
            for r in theirs
            if tuple(r["detail"].get("choice") or ()) == modal
            for t in r["detail"].get("choice_tables") or []
        }
        base_fits = bool(gold) and bool(base_tables) and base_tables <= gold
        shifted = [r for r in mine if tuple(r["detail"]["choice"]) != modal]
        # A run fits when it reads the gold's tables, or (from an evaluation report) its
        # answer matched the gold's: other tables can hold the same figures.
        fits = [
            bool(r["detail"].get("match"))
            or (
                bool(gold)
                and set(r["detail"].get("choice_tables") or []) <= gold
                and bool(r["detail"].get("choice_tables"))
            )
            for r in shifted
        ]
        case_away = sum(1 for f in fits if base_fits and not f)
        case_toward = sum(1 for f in fits if f and not base_fits)
        # Moved to other tables yet matched the gold: not away, but shown, for a gold
        # compared leniently can match on a table that only happens to agree.
        case_matched = sum(1 for r in shifted if r["detail"].get("match"))
        matched_moves += case_matched
        moved += len(shifted)
        away += case_away
        toward += case_toward
        if not gold and _modal(mine) != modal:
            moved_questions.append(case)
        now = _modal(mine)
        if gold and now != modal and base_fits:
            now_tables = {
                t
                for r in mine
                if tuple(r["detail"]["choice"]) == now
                for t in r["detail"].get("choice_tables") or []
            }
            matched = any(
                r["detail"].get("match") for r in mine if tuple(r["detail"]["choice"]) == now
            )
            if not matched and not (now_tables and now_tables <= gold):
                away_questions.append(case)
        by_case[case] = {
            "base": list(modal),
            "candidate": list(_modal(mine) or ()),
            "moved": len(shifted),
            "away": case_away,
            "toward": case_toward,
            "matched": case_matched,
        }
    return {
        "moved": moved,
        "away": away,
        "toward": toward,
        "moved_matched": matched_moves,
        "moved_questions": moved_questions,
        "away_questions": away_questions,
        "by_case": by_case,
    }


# Questions and calls a run may take: a narrow change is asked on a sample of the
# questions; one touching the whole catalog on every question (a 3-run sample of 12 can
# miss a 3/3 move).
NARROW_QUESTIONS, NARROW_CALLS, WIDE_CALLS = 12, 180, 600


def budget(
    wide: bool, questions: int | None, calls: int | None, local: bool
) -> tuple[int | None, int]:
    """(at most this many questions, at most this many model calls) for a run."""
    if wide:
        return questions, calls or WIDE_CALLS
    return questions or (NARROW_QUESTIONS if local else None), calls or NARROW_CALLS


_IRI_TABLE = re.compile(r"<[^<>\s]*:(?:table|column)/([^/<>\s]+?)__([^/<>\s]+?)(?:/[^<>\s]*)?>")


def sparql_tables(sparql: str) -> list[str]:
    """The tables a SPARQL reads, from its class and column IRIs (knowledge/rdf.py writes
    a table as <db>__<table>): its choice as a direct answer's is the tables it reads.
    Which properties of them it names varies run to run, and is not judged: as sets of
    IRIs, two releases of one vocabulary moved on 9 of 30 questions. Only the full <...>
    form is read; a PREFIX form names no table and so counts as moved (conservative)."""
    return sorted({f"{db}.{name}" for db, name in _IRI_TABLE.findall(sparql)})


def report_runs(reports: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    """Evaluation reports' QuerySpecs as runs of the intent path (their choice), and the
    tables each case's gold SQL reads."""
    from core.query.spec import QuerySpec

    runs, expected = [], {}
    for report in reports:
        for case in report.get("cases", []):
            if case.get("gold_sql"):
                expected[case["id"]] = tables_read(case["gold_sql"])
            sparql = (case.get("ontop") or {}).get("sparql")
            if sparql:
                tables = sparql_tables(sparql)
                runs.append(
                    {
                        "case": case["id"],
                        "path": "sparql",
                        "detail": {
                            "choice": tables,
                            "choice_tables": tables,
                            "match": bool((case.get("ontop") or {}).get("match")),
                        },
                    }
                )
            if not case.get("spec"):
                continue
            spec = QuerySpec.model_validate(case["spec"])
            if not spec.answerable:
                continue
            choice, tables = intent_choice(spec)
            runs.append(
                {
                    "case": case["id"],
                    "path": "intent",
                    "detail": {
                        "choice": choice,
                        "choice_tables": tables,
                        "match": bool(case.get("match")),
                    },
                }
            )
    return runs, expected


def report_choices(
    before: list[dict[str, Any]], after: list[dict[str, Any]], path: str = "intent"
) -> dict[str, Any]:
    """How two releases' evaluations chose (the specs' figures, or the tables the SPARQL
    reads), on real runs, each judged against the tables its gold reads."""
    base, expected = report_runs(before)
    candidate, later = report_runs(after)
    base = [r for r in base if r["path"] == path]
    candidate = [r for r in candidate if r["path"] == path]
    return choices(base, candidate, expected | later)


def unnamed(meaning: Any) -> tuple[list[str], list[str]]:
    """What an interpretation leaves unnamed (an empty label) and names by its
    description again: the table and each column, as the model answered."""
    names = [("table", meaning.label, meaning.description)]
    names += [(c.column, c.label, c.description) for c in meaning.columns]
    empty = [what for what, label, _ in names if not label.strip()]
    described = [what for what, label, said in names if label.strip() and label == said]
    return empty, described


# The verdict.


def limit(runs: int, share: float = SHARE) -> float:
    """How far a bad count may rise before it is worse: one run, or a share of the runs."""
    return max(1, round(share * runs, 6))


def worse(base: int, candidate: int, runs: int, share: float = SHARE) -> bool:
    return candidate - base > limit(runs, share)


def verdict(measured: dict[str, dict[str, Any]], share: float = SHARE) -> tuple[bool, list[str]]:
    """measured: path -> {runs, base: {metric: count}, candidate: {metric: count}}."""
    reasons = []
    for path, found in measured.items():
        runs = found["runs"]
        for metric in BAD[path]:
            before = found["base"].get(metric, 0)
            after = found["candidate"].get(metric, 0)
            if metric == "axis_invalid" and after:
                reasons.append(f"{path} axis_invalid {after} (required 0)")
            elif worse(before, after, runs, share):
                reasons.append(
                    f"{path} {metric} {before} -> {after} (limit {limit(runs, share):g})"
                )
        chose = found.get("choice")
        if chose and chose.get("away_questions"):
            # A question whose usual choice moved off the tables its gold reads.
            reasons.append(
                f"{path} choice moved away from the gold's tables on"
                f" {', '.join(chose['away_questions'])}"
            )
        elif chose and chose["away"] > limit(runs, share):
            reasons.append(
                f"{path} choice moved away from the gold's tables in {chose['away']} runs"
                f" (limit {limit(runs, share):g})"
            )
        if chose and len(chose["moved_questions"]) > 1:
            reasons.append(
                f"{path} choice moved on {len(chose['moved_questions'])} questions without a"
                f" gold: {', '.join(chose['moved_questions'])}"
            )
        if contract := found.get("membership_contract"):
            if contract["candidate"]["errors"]:
                reasons.append(
                    f"{path} membership_contract_error {contract['candidate']['errors']}"
                    " (required 0)"
                )
            if contract["candidate"]["checked"] != contract["cases"]:
                reasons.append(f"{path} membership contract was not checked for every candidate")
    return bool(reasons), reasons


def _same(request: dict[str, Any]) -> str:
    kept = {k: v for k, v in request.items() if k != "modelId"}
    return json.dumps(kept, sort_keys=True, ensure_ascii=False, default=str)


def changed_paths(base: dict[str, list[Any]], candidate: dict[str, list[Any]]) -> list[str]:
    """The paths whose requests (system prompt, catalog, tool schema, messages) differ."""
    changed = []
    for path in sorted(set(base) | set(candidate)):
        before = [_same(r) for r in base.get(path, [])] if path in base else None
        after = [_same(r) for r in candidate.get(path, [])] if path in candidate else None
        if before != after:
            changed.append(path)
    return changed


def digests(built: dict[str, list[Any]]) -> dict[str, str]:
    """Each path's requests as one digest: what a report measured, for the hook."""
    return {
        path: hashlib.sha256("\n".join(_same(r) for r in found).encode()).hexdigest()
        for path, found in built.items()
    }


def role_changes(base: list[dict[str, Any]], candidate: list[dict[str, Any]]) -> tuple[int, int]:
    """Runs whose roles (the table's and each column's) differ from the base's most
    common ones for the same table: base's own spread, then the candidate's."""
    usual = {}
    for case in dict.fromkeys(r["case"] for r in base):
        seen = Counter(r["roles"] for r in base if r["case"] == case and r.get("roles"))
        if seen:
            usual[case] = seen.most_common(1)[0][0]

    def off(runs: list[dict[str, Any]]) -> int:
        return sum(
            1
            for r in runs
            if r.get("roles") and r["case"] in usual and r["roles"] != usual[r["case"]]
        )

    return off(base), off(candidate)


# Inputs, requests and the reading of answers: run inside a worker whose core is
# one side's (the imports are in the functions for that).


@dataclass
class Inputs:
    snapshot: Any
    today: date
    questions: list[dict[str, Any]]
    reviews: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    linked: bool = False
    intent_engine: str = "llm"

    def cases(self, path: str) -> list[dict[str, Any]]:
        if path == "review":
            return self.reviews
        if path == "interpret":
            return self.tables
        return self.questions


def read_cases(
    cases: Path, questions: Path | None = None, limit: int | None = None
) -> dict[str, Any]:
    """The fixture's cases, its questions replaced by eval questions (JSONL with
    `question`, and `id`) when given; at most `limit` questions."""
    found: dict[str, Any] = json.loads(cases.read_text(encoding="utf-8"))
    if questions is not None:
        lines = [json.loads(line) for line in questions.read_text(encoding="utf-8").splitlines()]
        found["questions"] = [
            {
                "id": q.get("id") or f"q{i}",
                "question": q["question"],
                **({"as_of": q["as_of"]} if q.get("as_of") else {}),
                **(
                    {"membership_contract": q["membership_contract"]}
                    if "membership_contract" in q
                    else {}
                ),
                # The tables a right answer reads: the choice a moved answer is judged by;
                # its SQL, the shape an answer's time is judged by.
                **(
                    {"expected_tables": tables_read(q["gold_sql"]), "gold_sql": q["gold_sql"]}
                    if q.get("gold_sql")
                    else {}
                ),
            }
            for i, q in enumerate(lines)
            if q.get("question")
        ]
    if limit:
        found["questions"] = found["questions"][:limit]
    for case in found["questions"]:
        if "membership_contract" in case:
            membership_contract(case["membership_contract"])
    return found


def membership_contract(value: Any) -> dict[str, Any]:
    """An explicit, pre-run fixture contract; never infer an expected role from prose."""
    if not isinstance(value, dict) or value.get("kind") not in {
        "current",
        "history",
        "unsupported",
    }:
        raise ValueError("membership_contract requires current, history or unsupported")
    versioned = "version" in value
    if versioned and (not isinstance(value["version"], int) or value["version"] != 2):
        raise ValueError("membership_contract supports the unversioned v1 or explicit version 2")
    version_keys = {"version"} if versioned else set()
    kind = value["kind"]
    if kind == "current":
        if set(value) != {"kind", "spec"} | version_keys or not isinstance(value["spec"], dict):
            raise ValueError("current membership_contract requires an exact spec")
        dimensions = value["spec"].get("dimensions")
        if (
            not value["spec"].get("answerable")
            or not isinstance(dimensions, list)
            or len(dimensions) != 1
            or not isinstance(dimensions[0], dict)
            or not isinstance(dimensions[0].get("membership"), dict)
            or dimensions[0]["membership"].get("time_basis") != "current"
        ):
            raise ValueError("current membership_contract requires one explicit membership")
        from core.query.spec import ColumnRef, QuerySpec

        if versioned and (period := value["spec"].get("period")) is not None:
            # v1 keeps its historical defaults and exact-spec grading. A v2 gold
            # must state its time meaning and date reference before defaults fill
            # them; this does not relax the model answer's comparison.
            if value["spec"].get("time_sense") not in ("period", "day_state", "to_date"):
                raise ValueError(
                    "membership_contract v2 period requires explicit time_sense: "
                    "period, day_state or to_date"
                )
            if not isinstance(period, dict) or period.get("column") is None:
                raise ValueError("membership_contract v2 period requires an explicit column")
            try:
                column = ColumnRef.model_validate(period["column"])
            except ValueError as error:
                raise ValueError(
                    "membership_contract v2 period requires a valid explicit column reference"
                ) from error
            if not column.table.strip() or not column.column.strip():
                raise ValueError(
                    "membership_contract v2 period requires a nonempty table and column"
                )

        # Validate before building requests or spending a call, while retaining the raw
        # contract for the base reader (which may not support this field).
        QuerySpec.model_validate(value["spec"])
    else:
        codes = value.get("codes")
        allowed = (
            {"membership.time"}
            if kind == "history"
            else {
                "membership.unsupported",
                "membership.unverified",
                "membership.invalid",
                "path.invalid",
            }
        )
        if (
            set(value) != {"kind", "codes"} | version_keys
            or not isinstance(codes, list)
            or not codes
            or any(not isinstance(code, str) or code not in allowed for code in codes)
        ):
            raise ValueError("membership_contract requires explicit supported refusal codes")
    return value


def load_inputs(
    snapshot: Path,
    cases: Path,
    questions: Path | None = None,
    limit: int | None = None,
    today: str | None = None,
    source_context: Path | None = None,
    linked: bool = False,
    intent_engine: str = "llm",
) -> Inputs:
    from core.knowledge import model

    data = json.loads(snapshot.read_text(encoding="utf-8"))
    data = data.get("snapshot", data) if "tables" not in data else data
    known = model.KnowledgeSnapshot.model_validate(data, context=getattr(model, "STORED", None))
    if source_context:
        from core.source_context.model import Revision
        from core.source_context.project import runtime_view

        revision = Revision.model_validate_json(source_context.read_text())
        if (
            revision.project_id != known.project_id
            or known.source_context.get(revision.source_id) != revision.id
        ):
            raise ValueError("Source context does not belong to the selected knowledge version")
        known._source_context = runtime_view(known, [revision], whole=True)
    found = read_cases(cases, questions, limit)
    return Inputs(
        snapshot=known,
        today=date.fromisoformat(today or found["today"]),
        questions=found["questions"],
        reviews=found.get("reviews", []),
        tables=found.get("interpret", []),
        linked=linked,
        intent_engine=intent_engine,
    )


EMPTY = {"output": {"message": {"role": "assistant", "content": []}}, "usage": {}}


class Recorder:
    """A Converse client that keeps each request and answers with no content."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(copy.deepcopy(kwargs))
        return copy.deepcopy(EMPTY) | {"stopReason": "end_turn"}


class Replay:
    """A Converse client answering with one response: the path reads it its own way."""

    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response

    def converse(self, **_: Any) -> dict[str, Any]:
        return copy.deepcopy(self.response)


def _review_read(case: dict[str, Any], inputs: Inputs) -> dict[str, Any]:
    from core.query import review
    from core.query.spec import QuerySpec

    if not case.get("spec"):
        return {}
    read_by = None
    if case.get("read"):
        from core.query.read import Read

        read_by = Read.model_validate(case["read"])
    try:
        return review.read_of(QuerySpec.model_validate(case["spec"]), inputs.snapshot, read_by)
    except TypeError:  # a base from before the read's rules were told
        return review.read_of(QuerySpec.model_validate(case["spec"]), inputs.snapshot)


def _interpreted(case: dict[str, Any]) -> tuple[Any, Any]:
    from core.analysis.profile import TableProfile
    from core.sources.catalog import Table

    return Table.model_validate(case["table"]), TableProfile.model_validate(case["profile"])


def as_asked(snapshot: Any, question: str) -> Any:
    """The knowledge as the answer path reads it for `question` (core.query.answer.answer):
    a question in another of its languages reads each item's form in it beside the base
    words (core.knowledge.forms.asked_in). A tree from before the forms reads it as it is."""
    try:
        from core.knowledge.forms import asked_in
    except ImportError:
        return snapshot
    return asked_in(snapshot, question)


def prompt_snapshot(inputs: Inputs, question: str, path: str) -> Any:
    snapshot = as_asked(inputs.snapshot, question)
    if inputs.linked and path in {"intent", "direct", "sparql"}:
        from core.query import linking

        seeds = [id for id, _ in linking.index_for(snapshot).rank(question)[: linking.MOST]]
        try:
            from core.query.prompt_knowledge import needed_tables
        except ImportError:
            tables = linking.expanded(snapshot, seeds, question, joined="both")
            choice = linking.Linked(frozenset(tables), linking.tier0(snapshot), linking.MOST)
        else:
            tables = needed_tables(snapshot, seeds, question)
            choice = linking.Linked(
                frozenset(tables), linking.tier0(snapshot), linking.MOST, question=question
            )
        snapshot = linking.linked(snapshot, choice)
    return snapshot


def case_day(inputs: Inputs, case: dict[str, Any]) -> date:
    return date.fromisoformat(case["as_of"]) if case.get("as_of") else inputs.today


def ask(path: str, case: dict[str, Any], inputs: Inputs, client: Any, model: str) -> Any:
    """The path's own call for one case, with `client` as its model."""
    from core.analysis import interpret
    from core.query import direct, intent, review, sparql

    snapshot, today = (
        prompt_snapshot(inputs, case.get("question", ""), path),
        case_day(inputs, case),
    )
    if path == "intent":
        if inputs.intent_engine == "llm_membership":
            from core.query.engines import SpecRequest, spec_engine

            authored = spec_engine("llm_membership", client=client, model_id=model).author(
                SpecRequest(case["question"], snapshot, today)
            )
            return authored.spec, authored.tokens
        return intent.to_spec(case["question"], snapshot, client, model, today)
    if path == "direct":
        return direct.write_sql(
            case["question"], snapshot, client, model, today, **_stated(direct.write_sql, case)
        )
    if path == "sparql":
        return sparql.to_sparql(
            case["question"], snapshot, client, model, today, **_stated(sparql.to_sparql, case)
        )
    if path == "review":
        return review.review(
            case["question"],
            _review_read(case, inputs),
            case["sql"],
            case.get("notes", []),
            case["columns"],
            case["rows"],
            client=client,
            model_id=model,
        )
    table, profile = _interpreted(case)
    return interpret.interpret(
        table, profile, [], {}, interpret.bedrock_invoke(client, model), model
    )


def _stated(writer: Callable[..., Any], case: dict[str, Any]) -> dict[str, Any]:
    """The case's relative periods with the days code found, for a writer that is told
    them (a tree before path.StatedPeriod tells none: its model reads the words itself)."""
    import inspect

    if not case.get("periods") or "periods" not in inspect.signature(writer).parameters:
        return {}
    from core.query.path import StatedPeriod

    return {
        "periods": tuple(
            StatedPeriod(p["said"], date.fromisoformat(p["start"]), date.fromisoformat(p["end"]))
            for p in case["periods"]
        )
    }


def stated_missed(case: dict[str, Any], written: str) -> int:
    """1 when a case of stated days is answered by SQL or SPARQL not bounded by them: its
    first day, and its last or the day after it (an exclusive bound), as written or as
    yyyymmdd."""

    def says(*days: str) -> bool:
        return any(d in written or d.replace("-", "") in written for d in days)

    for p in case.get("periods") or ():
        after = (date.fromisoformat(p["end"]) + timedelta(days=1)).isoformat()
        if not says(p["start"]) or not says(p["end"], after):
            return 1
    return 0


def request(path: str, case: dict[str, Any], inputs: Inputs) -> dict[str, Any]:
    """The first request the path sends for the case, as it sends it."""
    recorder = Recorder()
    # An empty answer is not one every path can finish on.
    with contextlib.suppress(Exception):
        ask(path, case, inputs, recorder, "prompt-ab")
    if not recorder.calls:
        raise RuntimeError(f"{path} sent no request for {case.get('id')}")
    return recorder.calls[0]


def rewrite_request(case: dict[str, Any], inputs: Inputs, sql: str, refusal: str) -> dict[str, Any]:
    """The request direct.answer_directly sends after the SQL it wrote did not run: the same
    question, with that SQL and why, to write again once."""
    from core.query import direct

    recorder = Recorder()
    with contextlib.suppress(Exception):
        direct.write_sql(
            case["question"],
            prompt_snapshot(inputs, case["question"], "direct"),
            recorder,
            "prompt-ab",
            case_day(inputs, case),
            failed=(sql, run_failed(refusal)),
        )
    return recorder.calls[0]


def requests(inputs: Inputs, paths: tuple[str, ...] | list[str]) -> dict[str, list[dict[str, Any]]]:
    return {p: [request_or_error(p, c, inputs) for c in inputs.cases(p)] for p in paths}


def request_or_error(path: str, case: dict[str, Any], inputs: Inputs) -> dict[str, Any]:
    try:
        return request(path, case, inputs)
    except Exception as error:
        return {"_build_error": f"{type(error).__name__}: {error}"[:500]}


def _tool_input(response: dict[str, Any]) -> Any:
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    return None if tool is None else tool.get("input")


def _partitioned(snapshot: Any) -> dict[str, str]:
    return {
        f"{t.database}.{t.name}": t.temporal_partition_keys[0]
        for t in snapshot.tables
        if t.role != "snapshot" and t.temporal_partition_keys
    }


def _read_intent(
    case: dict[str, Any], response: dict[str, Any], inputs: Inputs, model: str, out: dict[str, Any]
) -> None:
    from core.query import intent

    enabled = inputs.intent_engine == "llm_membership"
    try:
        spec, _ = ask("intent", case, inputs, Replay(response), model)
    except intent.IntentError as error:
        out["invalid"] = 1
        held = None
        if enabled:
            from core.query.membership_intent import failed_authoring

            held = failed_authoring(case["question"], error.code, membership_writer=True)
            out["detail"]["raw_authoring_error"] = error.code
        if held is None:
            out["detail"]["error"] = str(error)[:400]
            return
        spec = held
    else:
        if enabled:
            out["detail"]["raw_spec"] = spec.model_dump(mode="json")
    if enabled:
        from core.query.membership_intent import historical, protected, refused, requested_time

        spec = requested_time(case["question"], spec, membership_writer=True)
        out["detail"]["guarded_spec"] = spec.model_dump(mode="json")
        out["detail"]["membership_protected"] = protected(spec)
        if refused(spec):
            out["refused"] = 1
            out["detail"]["membership_outcome"] = {
                "status": "refused",
                "code": "membership.time" if historical(spec) else "membership.unsupported",
                "stage": "parse_guard"
                if "raw_authoring_error" in out["detail"]
                else "time_guard"
                if historical(spec)
                else "membership_guard",
            }
            return
    out["detail"]["spec"] = spec.model_dump(mode="json", exclude_defaults=True)
    if spec.answerable and spec.clarify is not None:
        # Answered and asking back at once: the compiler refuses it as a contradiction
        # (compiler.fields.refuse_contradictions), so it is counted where the compiler
        # counts it, never also as an answer nor as a choice of figures.
        out["compile_error"] = 1
        out["detail"]["compile_error"] = "answerable with a clarify (a contradiction)"
        out["detail"]["contradictory"] = True
        return
    if not spec.answerable:
        out["split" if len(spec.parts) >= 2 else "asked" if spec.clarify else "refused"] = 1
        if enabled:
            out["detail"]["membership_outcome"] = {
                "status": "split"
                if len(spec.parts) >= 2
                else "asked"
                if spec.clarify
                else "refused",
                "code": spec.unsupported,
                "stage": "declaration",
            }
        return
    out["answered"] = 1
    chosen = []
    for measure in spec.measures:
        if measure.metric:
            out["metric_measures"] += 1
            chosen.append(f"metric {measure.metric}")
        elif measure.derive:
            out["derived_measures"] += 1
            chosen.append(f"derive {measure.derive.op}")
        else:
            out["raw_measures"] += 1
            chosen.append(f"{measure.aggregation}({measure.table}.{measure.column or '*'})")
    out["detail"]["measures"] = chosen
    out["detail"]["choice"], out["detail"]["choice_tables"] = intent_choice(spec)
    out["detail"]["dimensions"] = [
        f"{d.table}.{d.column}" + (f"/{d.time_grain}" if d.time_grain else "")
        for d in spec.dimensions
    ]
    by_time = gold_by_time(case["gold_sql"], inputs.snapshot) if case.get("gold_sql") else None
    broken = any(d.time_grain for d in spec.dimensions)
    if by_time is None:
        out["time_unjudged"] = 1
    else:
        out["time_unasked"] = int(broken and not by_time)
        out["time_dropped"] = int(by_time and not broken)
    try:
        from core.query.settle import settle
    except ImportError:  # a base from before specs were settled

        def settle(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
            return spec

    try:
        from core.query.relative_days import resolved
    except ImportError:  # a base from before relative periods were found by code
        resolved = None  # type: ignore[assignment]
    try:
        from core.query.relative_days import unheld_periods
    except ImportError:  # a base from before the writer listed the question's periods
        unheld_periods = None  # type: ignore[assignment]
    from core.query.plan import compile_plan
    from core.query.plan_only import plan_only
    from core.query.settle import by_sense

    if unheld_periods is not None and unheld_periods(case["question"], spec):
        # Days the model wrote beside a period of the question it listed and they do not
        # hold: the answer path reads it once more (relative_days).
        out["days_written"] = 1
    out["days_unstated"] = int(days_unstated(case["question"], spec))
    out["detail"]["period"] = spec.period.model_dump(mode="json") if spec.period else None
    out["detail"]["period_relative"] = (
        spec.period_relative.model_dump(mode="json", exclude_none=True)
        if spec.period_relative
        else None
    )
    try:
        if resolved is not None:
            spec, _ = resolved(inputs.snapshot, spec, case_day(inputs, case))
        settled = settle(inputs.snapshot, spec)
        if key := plan_only(settled):
            out["detail"]["plan_only"] = key
        # Compiled as an answer compiles it: each metric read by the question's sense of
        # time first.
        sense = by_sense(inputs.snapshot, settled)
        if sense.refused:
            raise ValueError(sense.refused)
        compile_plan(
            inputs.snapshot, sense.spec, today_is=case_day(inputs, case), sense_read=sense.read
        )
        if enabled:
            out["detail"]["membership_outcome"] = {"status": "compiled", "stage": "compiler"}
            out["detail"]["compiled_spec"] = sense.spec.model_dump(mode="json")
    except Exception as error:
        out["compile_error"] = 1
        out["detail"]["compile_error"] = str(error)[:400]
        if enabled:
            out["detail"]["membership_outcome"] = {
                "status": "refused" if getattr(error, "code", None) else "error",
                "code": getattr(error, "code", None),
                "stage": "compiler",
            }


def _membership_semantics(spec: Any) -> Any:
    """Ignore display labels/reason, but compare every computational field and reference."""
    value = spec.model_dump(mode="json")
    value.pop("reason", None)
    # Quote wording is checked separately by days_unstated; dates and their column stay.
    if isinstance(value.get("period"), dict):
        value["period"].pop("quote", None)

    def plain(item: Any) -> Any:
        if isinstance(item, dict):
            return {key: plain(child) for key, child in item.items() if key != "label"}
        if isinstance(item, list):
            return [plain(child) for child in item]
        return item

    return plain(value)


def _membership_grade(case: dict[str, Any], inputs: Inputs, out: dict[str, Any]) -> None:
    """Only explicitly marked fixtures have a separate required-zero activation contract."""
    if "membership_contract" not in case:
        return
    contract = membership_contract(case["membership_contract"])
    out["membership_contract_case"] = 1
    detail = out["detail"]
    detail["membership_contract_sha256"] = hashlib.sha256(
        json.dumps(contract, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if inputs.intent_engine != "llm_membership":
        detail["membership_contract"] = {"status": "not_enabled", "kind": contract["kind"]}
        return
    out["membership_contract_checked"] = 1
    outcome = detail.get("membership_outcome") or {}
    matched = False
    if contract["kind"] == "current" and outcome.get("status") == "compiled":
        from core.query.spec import QuerySpec

        wanted = QuerySpec.model_validate(contract["spec"])
        actual = QuerySpec.model_validate(detail["compiled_spec"])
        matched = (
            bool(detail.get("membership_protected"))
            and not out.get("days_unstated")
            and not out.get("days_written")
            and _membership_semantics(actual) == _membership_semantics(wanted)
        )
    elif contract["kind"] != "current":
        matched = (
            bool(detail.get("membership_protected"))
            and outcome.get("status") == "refused"
            and outcome.get("code") in contract["codes"]
        )
    out["membership_contract_error"] = int(not matched)
    out["membership_expected_refusal"] = int(matched and contract["kind"] != "current")
    detail["membership_contract"] = {
        "kind": contract["kind"],
        "status": "matched" if matched else "mismatched",
    }


def days_unstated(question: str, spec: QuerySpec) -> bool:
    """Stated days whose quote is not the question's words naming their year (the answer
    path's relative_days.days_not_stated), on either side's spec."""
    import inspect

    from core.query.plan.periods import states_year

    period = spec.period
    if not spec.answerable or period is None or spec.period_relative is not None:
        return False
    quote = getattr(period, "quote", None)
    unspaced = "".join(question.split())
    if not quote or "".join(quote.split()) not in unspaced:
        return True
    # A base from before the year was read off the period's own days reads the quote alone.
    reads_quote = "quote" in inspect.signature(states_year).parameters
    return not states_year(quote if reads_quote else period)


def axis_failure(path: str, written: Any, snapshot: Any) -> str:
    """Validate an explicit host-window claim with this side's production code.

    A base release without this field needs neither the new module nor its imports.
    SPARQL is checked before translation here; actual head/native validation belongs
    to the separate translator/warehouse gate.
    """
    axis = getattr(written, "time_axis", None)
    if axis is None:
        return ""
    try:
        if path == "direct":
            from core.query.direct_order import UnprovedOrder, prove_order

            try:
                prove_order(written.sql, snapshot, time_axis=axis)
            except UnprovedOrder as error:
                # A valid axis with its own unordered slice is the separate cap
                # guard's concern. It is not an invalid axis declaration.
                if str(error) != "authored_slice_without_order":
                    raise
        elif path == "sparql":
            from core.query.ontop_order import _keys

            analysis = _keys(written.sparql, snapshot, axis)
            if analysis.status != "supported":
                return analysis.invalid_reason or analysis.unsupported_reason or analysis.status
        else:
            raise ValueError("unknown_axis_path")
    except Exception as error:
        return f"{type(error).__name__}: {error}"[:200]
    return ""


def invalid_axis_type(schema: Any, value: Any, *, decode: bool = False) -> bool:
    """A malformed new field must not escape the axis contract via schema failure."""
    if "time_axis" not in getattr(schema, "model_fields", {}):
        return False
    if decode:
        from core.query.tooluse import decoded

        value = decoded(value)
    return (
        isinstance(value, dict)
        and value.get("time_axis") is not None
        and not isinstance(value["time_axis"], str)
    )


def _read_direct(
    case: dict[str, Any], response: dict[str, Any], inputs: Inputs, model: str, out: dict[str, Any]
) -> None:
    from core.query import direct

    try:
        written, _ = direct.write_sql(
            case["question"],
            prompt_snapshot(inputs, case["question"], "direct"),
            Replay(response),
            model,
            case_day(inputs, case),
        )
    except direct.DirectError as error:
        out["invalid"] = 1
        out["detail"]["error"] = str(error)[:400]
        if invalid_axis_type(direct.WrittenSql, _tool_input(response), decode=True):
            out["axis_invalid"] = 1
            out["detail"]["axis_failure"] = "invalid_time_axis_type"
        return
    out["detail"]["reason"] = written.reason
    if not written.answerable:
        out["refused"] = 1
        return
    out["answered"] = 1
    sql = written.sql.strip().rstrip(";")
    out["detail"]["sql"] = sql
    out["stated_missed"] = stated_missed(case, sql)
    if not parses(sql):
        out["unparsed"] = 1
        return
    read = tables_read(sql)
    out["detail"]["choice"], out["detail"]["choice_tables"] = read, read
    out["cumulative_dropped"] = int(asks_to_date(case["question"]) and not expanding_sql(sql))
    pinned = newest_only(sql, _partitioned(inputs.snapshot))
    refusal = firewall_refusal(sql, inputs.snapshot)
    out["newest_only"] = int(bool(pinned))
    out["firewall_refused"] = out["firewall_refused_final"] = int(bool(refusal))
    out["detail"] |= {"newest_only": pinned, "firewall_refusal": refusal}
    axis = getattr(written, "time_axis", None)
    if axis is not None:
        problem = axis_failure("direct", written, inputs.snapshot)
        out["axis_invalid"] = int(bool(problem))
        out["detail"] |= {"time_axis": axis, "axis_failure": problem}
        if problem:
            out["answered"] = 0


def _read_sparql(
    case: dict[str, Any], response: dict[str, Any], inputs: Inputs, model: str, out: dict[str, Any]
) -> None:
    # All parser-based checks of this response share one reentrant outer lock.
    # Production validators use their own parser lock; their calls must not race
    # the legacy expanding_sparql parser in another worker.
    with _SPARQL_PARSE:
        _read_sparql_locked(case, response, inputs, model, out)


def _read_sparql_locked(
    case: dict[str, Any], response: dict[str, Any], inputs: Inputs, model: str, out: dict[str, Any]
) -> None:
    from rdflib.plugins.sparql import prepareQuery

    from core.query import sparql

    found = _tool_input(response)
    try:
        answer = sparql.SparqlAnswer.model_validate(found)
    except Exception as error:
        out["invalid"] = 1
        out["detail"]["error"] = str(error)[:400]
        if invalid_axis_type(sparql.SparqlAnswer, found):
            out["axis_invalid"] = 1
            out["detail"]["axis_failure"] = "invalid_time_axis_type"
        return
    out["detail"] |= {"reason": answer.reason, "sparql": answer.sparql}
    if not answer.answerable:
        out["contradictory" if answer.sparql.strip() else "refused"] = 1
        return
    out["answered"] = 1
    out["stated_missed"] = stated_missed(case, answer.sparql)
    if not answer.sparql.strip():
        out["empty"] = 1
        return
    out["detail"]["choice"] = out["detail"]["choice_tables"] = sparql_tables(answer.sparql)
    try:
        # rdflib's SPARQL parser is not thread-safe: parsed from several workers at once,
        # every query fails ("postParse2() missing … tokenList").
        if parser := getattr(sparql, "parse", None):
            parser(answer.sparql)
        else:
            with _SPARQL_PARSE:
                prepareQuery(answer.sparql)
    except Exception as error:  # the parser raises several kinds
        out["unparsed"] = 1
        out["detail"]["error"] = str(error)[:400]
        return
    dropped = asks_to_date(case["question"]) and not expanding_sparql(answer.sparql)
    out["cumulative_dropped"] = int(dropped)
    # What the path would send back for repair, as it checks it (to_sparql); each check
    # parses under the path's own lock.
    wrong = [
        *sparql.classes_as_properties(inputs.snapshot, answer.sparql),
        *sparql.literal_mismatches(inputs.snapshot, answer.sparql),
    ]
    if wrong:
        out["mismatched"] = 1
        out["detail"]["mismatched"] = wrong[:3]
    axis = getattr(answer, "time_axis", None)
    if axis is not None:
        problem = axis_failure("sparql", answer, inputs.snapshot)
        out["axis_invalid"] = int(bool(problem))
        out["detail"] |= {
            "time_axis": axis,
            "axis_failure": problem,
            "axis_validation_scope": "SPARQL structure before Ontop head/native translation",
        }
        if problem:
            out["answered"] = 0


def _read_review(
    case: dict[str, Any], response: dict[str, Any], inputs: Inputs, model: str, out: dict[str, Any]
) -> None:
    from core.query import review

    if _tool_input(response) is None:
        out["invalid"] = 1
        return
    found, _ = review.review(
        case["question"],
        _review_read(case, inputs),
        case["sql"],
        case.get("notes", []),
        case["columns"],
        case["rows"],
        client=Replay(response),
        model_id=model,
    )
    doubt = not found.answers
    kind = getattr(found, "kind", None)  # a base from before the doubt's kind was said
    out["doubts"] = int(doubt)
    out["doubted"] = int(doubt and case["answers"])
    out["missed"] = int(not doubt and not case["answers"])
    refused: frozenset[str] = getattr(review, "REFUSED_KINDS", frozenset())
    out["false_refusal"] = int(doubt and case["answers"] and kind in refused)
    out["kind_missing"] = int(doubt and kind is None)
    column = getattr(found, "column", "")
    on_condition = kind in ("condition_missing", "condition_extra")
    out["column_missing"] = int(doubt and on_condition and not column)
    out["detail"] |= {
        "problem": found.problem,
        "kind": kind,
        "stated": getattr(found, "stated", ""),
        "column": column,
    }


def _read_interpret(
    case: dict[str, Any], response: dict[str, Any], inputs: Inputs, model: str, out: dict[str, Any]
) -> None:
    from core.analysis import interpret

    table, profile = _interpreted(case)
    prompt = interpret.evidence(table, profile, [], {})
    result = interpret._attempt(table, profile, prompt, lambda _: response, model)
    if result.status != "interpreted" or result.interpretation is None:
        out["invalid"] = 1
        out["detail"]["error"] = result.error[:400]
        return
    meaning = result.interpretation
    empty, described = unnamed(meaning)
    out["unnamed"] = int(bool(empty or described))
    out["issues"] = len(result.issues)
    out["roles"] = f"{meaning.role}|" + ",".join(
        f"{c.column}:{c.role}" for c in sorted(meaning.columns, key=lambda c: c.column)
    )
    out["detail"] |= {"label": meaning.label, "unnamed": empty, "described": described}


READERS: dict[
    str, Callable[[dict[str, Any], dict[str, Any], Inputs, str, dict[str, Any]], None]
] = {
    "intent": _read_intent,
    "direct": _read_direct,
    "sparql": _read_sparql,
    "review": _read_review,
    "interpret": _read_interpret,
}


def read_answer(
    path: str, case: dict[str, Any], response: dict[str, Any], inputs: Inputs, model: str
) -> dict[str, Any]:
    """The counts of one answer (each 0 or 1 but the measure counts), and its detail."""
    out: dict[str, Any] = dict.fromkeys(BAD[path] + INFO[path], 0) | {"detail": {}}
    if case.get("expected_tables"):
        out["detail"]["expected_tables"] = case["expected_tables"]
    try:
        READERS[path](case, response, inputs, model, out)
        if path == "intent":
            _membership_grade(case, inputs, out)
    except Exception as error:  # an answer the path cannot read at all
        out["invalid"] = 1
        out["detail"]["error"] = f"{type(error).__name__}: {error}"[:400]
        if path == "intent" and "membership_contract" in case:
            out["membership_contract_case"] = 1
            if inputs.intent_engine == "llm_membership":
                out.update(membership_contract_checked=1, membership_contract_error=1)
    return out


def captured_response(response: dict[str, Any]) -> dict[str, Any]:
    """The response body needed to reproduce grading, including a rewrite's fields."""
    return {
        "output": {
            "message": {
                "role": "assistant",
                "content": [
                    copy.deepcopy(block)
                    for block in response.get("output", {}).get("message", {}).get("content", [])
                    if "toolUse" in block or "text" in block
                ],
            }
        },
        "usage": response.get("usage"),
        "stopReason": response.get("stopReason"),
    }


def _client(workers: int) -> Any:
    from botocore.config import Config
    from model_account import as_profile

    from adapters.models.bedrock import model_client

    as_profile()  # said where the model is asked: --reports and --detect-only ask none
    config = Config(
        read_timeout=300,
        max_pool_connections=workers,
        retries={"total_max_attempts": 1, "mode": "standard"},
    )
    return model_client(config)


def measure(
    inputs: Inputs,
    paths: list[str],
    runs: int,
    model: str,
    workers: int,
    max_usd: float | None = None,
    audit: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], float | None]:
    """Each case of each path asked `runs` times, its answers read, and what they cost
    (None: not counted); within `max_usd` (a side's share of the ceiling,
    model_budget.Budgeted): a call that would pass it is not made, its run marked
    unasked."""
    client = _client(workers)
    budgeted = Budgeted(client, max_usd, conservative=True) if max_usd is not None else None
    if budgeted is not None:
        client = budgeted
    jobs = [
        (path, case, run, request_or_error(path, case, inputs))
        for path in paths
        for case in inputs.cases(path)
        for run in range(runs)
    ]

    def one(job: tuple[str, dict[str, Any], int, dict[str, Any]]) -> dict[str, Any]:
        path, case, run, sent = job
        head = {"path": path, "case": case.get("id", ""), "run": run}
        if path == "intent" and "membership_contract" in case:
            head["membership_contract_case"] = 1
            if inputs.intent_engine == "llm_membership":
                # Build/provider failures must not disappear from the contract denominator.
                head.update(membership_contract_checked=1, membership_contract_error=1)
        if "_build_error" in sent:
            return (
                head
                | dict.fromkeys(BAD[path] + INFO[path], 0)
                | {
                    "invalid": 1,
                    "unasked": True,
                    "detail": {"error": sent["_build_error"]},
                }
            )
        try:
            response = client.converse(**(sent | {"modelId": model}))
        except BudgetSpent:
            return head | {"unasked": True}
        except Exception as error:
            out = dict.fromkeys(BAD[path] + INFO[path], 0) | {"invalid": 1}
            return head | out | {"detail": {"error": str(error)[:400]}}
        read = read_answer(path, case, response, inputs, model)
        read["model_response"] = captured_response(response)
        if path == "direct" and read["firewall_refused"]:
            read = rewritten(case, read, client, model, inputs)
        return head | read

    # Each path's prefix (its system blocks, tools and catalog) is the same for all its
    # calls: its first call is made alone, so it writes the cache once and every call
    # after reads it. Fanned out cold, each worker's first call wrote it again.
    first = {job[0]: i for i, job in reversed(list(enumerate(jobs)))}
    warm = sorted(first.values())
    answers: list[dict[str, Any]] = [{} for _ in jobs]
    for i in warm:
        answers[i] = one(jobs[i])
    rest = [i for i in range(len(jobs)) if i not in first.values()]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, found in zip(rest, pool.map(one, [jobs[i] for i in rest]), strict=True):
            answers[i] = found
    if audit is not None:
        audit["unknown_usd"] = budgeted.unknown if budgeted is not None else None
    return answers, budgeted.spent if budgeted is not None else None


def rewritten(
    case: dict[str, Any], first: dict[str, Any], client: Any, model: str, inputs: Inputs
) -> dict[str, Any]:
    """A direct answer the firewall refused, written again once as the product writes it:
    firewall_refused_final is the second SQL's refusal (or that it was not written)."""
    detail = first["detail"]
    sent = rewrite_request(case, inputs, detail["sql"], detail["firewall_refusal"])
    try:
        response = client.converse(**(sent | {"modelId": model}))
    except BudgetSpent:
        return first | {"detail": detail | {"rewrite": "unasked"}}
    except Exception as error:
        return first | {"detail": detail | {"rewrite": f"failed: {str(error)[:200]}"}}
    again = read_answer("direct", case, response, inputs, model)
    final = int(not again["answered"] or bool(again["firewall_refused"]))
    axis_bad = max(first.get("axis_invalid", 0), again.get("axis_invalid", 0))
    said = (
        again["detail"].get("axis_failure")
        or again["detail"].get("firewall_refusal")
        or again["detail"].get("reason", "")
    )
    saved = captured_response(response)
    return first | {
        "firewall_refused_final": final,
        "axis_invalid": axis_bad,
        "answered": 0 if axis_bad else first["answered"],
        "rewrite_model_response": saved,
        "rewrite_model_response_sha256": hashlib.sha256(
            json.dumps(saved, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "detail": detail
        | {
            "rewrite_sql": again["detail"].get("sql", ""),
            "rewrite": said,
            "rewrite_axis_invalid": again.get("axis_invalid", 0),
        },
    }


def worker(args: argparse.Namespace) -> int:
    import core

    inputs = load_inputs(
        Path(args.snapshot),
        Path(args.cases),
        Path(args.questions) if args.questions else None,
        args.limit,
        args.today,
        Path(args.source_context) if args.source_context else None,
        args.linked,
        getattr(args, "intent_engine", "llm"),
    )
    paths = [p for p in args.paths.split(",") if p]
    if args.mode == "requests":
        found: dict[str, Any] = {}
        for path in paths:
            try:
                found[path] = requests(inputs, [path])[path]
            except (
                Exception
            ) as error:  # a side that cannot build the path differs from one that can
                found[path] = [{"error": f"{type(error).__name__}: {error}"}]
        out: dict[str, Any] = {"requests": found}
    else:
        audit: dict[str, Any] = {}
        runs, spent = measure(
            inputs, paths, args.runs, args.model, args.workers, args.max_usd, audit
        )
        out = {"runs": runs, "spent": spent, **audit}
    out["core"] = str(Path(core.__file__).parent)
    if getattr(args, "intent_engine", "llm") != "llm":
        out["intent_engine"] = args.intent_engine
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, default=str), encoding="utf-8")
    return 0


# The two sides, run and compared.


def git(*args: str, root: Path = ROOT) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def agent_source_changes(base: str, candidate: str | None = None, root: Path = ROOT) -> list[str]:
    """Changed agent-related source paths, not request or quality fingerprints."""
    paths = sorted(AGENT_SOURCES)
    compared = [base, candidate] if candidate is not None else [base]
    changed = git("diff", "--name-only", "--no-renames", *compared, "--", *paths, root=root)
    found = changed.splitlines()
    if candidate is None:
        found += git(
            "ls-files", "--others", "--exclude-standard", "--", *paths, root=root
        ).splitlines()
    return agent_sources(found)


def core_of(tree: str, into: Path, root: Path = ROOT) -> Path:
    """The core sources of a commit or tree, from git, in `into`: the folder to put on the
    path for `import core` (packages/), or for a tree of the older layout its
    packages/core/src, which the worker reads as `core`."""
    flat = subprocess.run(
        ["git", "cat-file", "-e", f"{tree}:{CORE}/__init__.py"], cwd=root, capture_output=True
    )
    taken = [CORE, f":(exclude){CORE}/tests"] if flat.returncode == 0 else [OLD_CORE]
    archive = subprocess.run(
        ["git", "archive", "--format=tar", tree, *taken], cwd=root, capture_output=True, check=True
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(into, filter="data")
    return into / "packages" if flat.returncode == 0 else into / OLD_CORE


@dataclass
class Side:
    name: str
    core: Path
    intent_engine: str = "llm"


def run_sides(
    sides: list[Side],
    mode: str,
    common: list[str],
    folder: Path,
    budgets: dict[str, float] | None = None,
) -> dict[str, dict[str, Any]]:
    """The worker on each side at once; each side's JSON output."""
    started = {}
    for side in sides:
        out = folder / f"{side.name}-{mode}.json"
        env = os.environ | {"PYTHONPATH": str(side.core)}
        command = [sys.executable, str(Path(__file__).resolve()), "_worker", "--mode", mode]
        extra = ["--max-usd", str(budgets[side.name])] if budgets else []
        if side.intent_engine != "llm":
            extra += ["--intent-engine", side.intent_engine]
        started[side.name] = (
            subprocess.Popen([*command, *common, *extra, "--out", str(out)], cwd=ROOT, env=env),
            out,
        )
    results = {}
    for name, (process, out) in started.items():
        if process.wait():
            raise SystemExit(f"prompt-ab: the {name} worker failed ({mode})")
        results[name] = json.loads(out.read_text(encoding="utf-8"))
    return results


FIXTURE_ARGS = ["--snapshot", str(FIXTURE_SNAPSHOT), "--cases", str(FIXTURE_CASES)]


def fixture_digests(sides: list[Side], folder: Path) -> dict[str, dict[str, str]]:
    """Each side's request digests on the fixture, per path; no model is called."""
    built = run_sides(sides, "requests", [*FIXTURE_ARGS, "--paths", ",".join(PATHS)], folder)
    return {name: digests(found["requests"]) for name, found in built.items()}


def detect(base: str, candidate: str | None = None, root: Path = ROOT) -> dict[str, str]:
    """The paths whose requests on the fixture differ between two commits or trees of
    `root` (candidate None: this working tree), each with the candidate's digest."""
    with tempfile.TemporaryDirectory(prefix="prompt-ab-") as temp:
        folder = Path(temp)
        sides = [
            Side("base", core_of(base, folder / "base", root)),
            Side(
                "candidate",
                core_of(candidate, folder / "candidate", root) if candidate else ROOT / "packages",
            ),
        ]
        found = fixture_digests(sides, folder)
    before, after = found["base"], found["candidate"]
    return {p: after[p] for p in PATHS if before.get(p) != after.get(p)}


def staged_changes(root: Path = ROOT) -> dict[str, str]:
    """The paths whose requests the staged change alters, against HEAD."""
    return detect("HEAD", git("write-tree", root=root), root)


def totals(
    path: str, base: list[dict[str, Any]], candidate: list[dict[str, Any]]
) -> dict[str, Any]:
    contract_runs = {
        side: [r for r in rows if r.get("membership_contract_case")]
        for side, rows in (("base", base), ("candidate", candidate))
    }
    base, candidate = (
        [r for r in rows if not r.get("membership_contract_case")] for rows in (base, candidate)
    )
    metrics = BAD[path] + INFO[path]

    def summed(runs: list[dict[str, Any]]) -> dict[str, int]:
        return {m: sum(int(r.get(m, 0)) for r in runs) for m in metrics}

    found: dict[str, Any] = {
        "runs": len(candidate),
        "base": summed(base),
        "candidate": summed(candidate),
    }
    if contract_runs["base"] or contract_runs["candidate"]:
        found["membership_contract"] = {
            "cases": len(contract_runs["candidate"]),
            **{
                side: {
                    "checked": sum(r.get("membership_contract_checked", 0) for r in rows),
                    "errors": sum(r.get("membership_contract_error", 0) for r in rows),
                    "expected_refusals": sum(r.get("membership_expected_refusal", 0) for r in rows),
                    "raw_counts": summed(rows),
                    "by_case": {
                        case: {
                            "runs": sum(r["case"] == case for r in rows),
                            "errors": sum(
                                r.get("membership_contract_error", 0)
                                for r in rows
                                if r["case"] == case
                            ),
                        }
                        for case in sorted({r["case"] for r in rows})
                    },
                }
                for side, rows in contract_runs.items()
            },
        }
    if path == "interpret":
        found["base"]["role_changes"], found["candidate"]["role_changes"] = role_changes(
            base, candidate
        )
    by_case: dict[str, dict[str, list[int]]] = {}
    for side, runs in (("base", base), ("candidate", candidate)):
        for r in runs:
            counts = by_case.setdefault(r["case"], {m: [0, 0] for m in BAD[path]})
            for m in BAD[path]:
                counts[m][side == "candidate"] += int(r.get(m, 0))
    found["by_case"] = by_case
    if path in ("intent", "direct", "sparql"):
        expected = {
            r["case"]: r["detail"]["expected_tables"]
            for r in base + candidate
            if r.get("detail", {}).get("expected_tables")
        }
        found["choice"] = choices(base, candidate, expected)
    return found


def show(measured: dict[str, dict[str, Any]], share: float) -> None:
    for path, found in measured.items():
        runs = found["runs"]
        print(f"\n{path} ({runs} runs a side, limit {limit(runs, share):g})")
        print(f"  {'':24} {'base':>5} {'cand':>5}")
        if contract := found.get("membership_contract"):
            candidate = contract["candidate"]
            print(
                f"  membership activation contract: {candidate['checked']}/{contract['cases']}"
                f" checked, {candidate['errors']} errors (required 0),"
                f" {candidate['expected_refusals']} expected refusals"
            )
            print("  Contract cases are separate; their unadjusted counts remain in the report.")
        for metric in BAD[path] + INFO[path]:
            before, after = found["base"].get(metric, 0), found["candidate"].get(metric, 0)
            bad = metric in BAD[path]
            violated = after > 0 if metric == "axis_invalid" else worse(before, after, runs, share)
            mark = (
                ("  WORSE (required 0)" if metric == "axis_invalid" else "  WORSE")
                if bad and violated
                else ""
            )
            print(f"  {metric + ('' if bad else ' (info)'):24} {before:>5} {after:>5}{mark}")
            if mark:
                for case, counts in found["by_case"].items():
                    b, c = counts[metric]
                    if b or c:
                        print(f"      {case}: {b} -> {c}")
        chose = found.get("choice")
        if chose:
            print(
                f"  choice: moved {chose['moved']} runs, away from the gold {chose['away']},"
                f" toward it {chose['toward']}, questions moved without a gold"
                f" {len(chose['moved_questions'])}"
            )
            for case, c in chose["by_case"].items():
                if c["moved"]:
                    print(
                        f"      {case}: {c['moved']} moved ({c['away']} away, {c['toward']} toward)"
                    )
                    print(f"        base      {', '.join(c['base']) or '-'}")
                    print(f"        candidate {', '.join(c['candidate']) or '-'}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", default="main", help="the ref compared against (its merge-base)")
    parser.add_argument("--runs", type=int, default=3, help="times each case is asked, a side")
    parser.add_argument("--paths", default="", help="comma-separated paths, run changed or not")
    parser.add_argument(
        "--base-intent-engine",
        choices=INTENT_ENGINES,
        default="llm",
        help="base intent writer; set with the candidate writer to compare two revisions of it",
    )
    parser.add_argument(
        "--candidate-intent-engine",
        choices=INTENT_ENGINES,
        default="llm",
        help="candidate intent writer; other paths are unchanged (base defaults to llm)",
    )
    parser.add_argument("--model", default=os.environ.get("KNORIA_LLM_MODEL_ID", MODEL))
    parser.add_argument("--share", type=float, default=SHARE, help="a rise's limit, of the runs")
    parser.add_argument("--max-calls", type=int, help="model calls a run may make")
    parser.add_argument(
        "--wide",
        action="store_true",
        help="a change to the whole catalog (names, labels, vocabulary, rules shown): every"
        " question, and a larger call budget",
    )
    parser.add_argument("--snapshot", help="a local knowledge snapshot (JSON), with --cases")
    parser.add_argument("--source-context", help="the approved source revision of this snapshot")
    parser.add_argument(
        "--linked",
        action="store_true",
        help="compare projected prompts with fixed BM25 seeds; no selection model",
    )
    parser.add_argument("--expect-project", help="refuse a --snapshot of another project")
    parser.add_argument("--expect-version", type=int, help="refuse a --snapshot of another version")
    parser.add_argument("--cases", help="local eval questions (JSONL with `question`)")
    parser.add_argument(
        "--reviews",
        help="answers for the review path, in the fixture's shape (JSON with `reviews`)",
    )
    parser.add_argument("--limit", type=int, help="at most this many questions")
    parser.add_argument("--today", help="the date the questions are asked on (YYYY-MM-DD)")
    parser.add_argument(
        "--reports",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        help="compare two releases' evaluation reports' choices instead (comma-separated"
        " report files each; no model call)",
    )
    parser.add_argument("--workers", type=int, default=6, help="model calls at once, a side")
    parser.add_argument("--base-budget-share", type=float, default=0.5)
    parser.add_argument(
        "--max-usd",
        type=float,
        help="what the run may cost, both sides (default $5, --wide $25), at list prices",
    )
    parser.add_argument(
        "--detect-only", action="store_true", help="say which paths' requests changed, no model"
    )
    args = parser.parse_args()
    for side in ("base", "candidate"):
        if getattr(args, f"{side}_intent_engine") != "llm":
            if args.reports:
                parser.error(f"--{side}-intent-engine cannot be used with --reports")
            if args.paths and "intent" not in args.paths.split(","):
                parser.error(f"--{side}-intent-engine requires the intent path")
    if not 0 < args.base_budget_share < 1:
        parser.error("--base-budget-share must be between 0 and 1")
    args.limit, args.max_calls = budget(args.wide, args.limit, args.max_calls, bool(args.cases))
    if args.max_usd is None:
        args.max_usd = 25.0 if args.wide else 5.0
    if args.reports:
        before, after = (
            [json.loads(Path(f).read_text(encoding="utf-8")) for f in side.split(",") if f]
            for side in args.reports
        )
        runs = sum(len(r.get("cases", [])) for r in after)
        measured = {}
        for path in ("intent", "sparql"):
            found = report_choices(before, after, path)
            measured[path] = {"runs": runs, "base": {}, "candidate": {}, "choice": found}
            print(
                f"{path} choice: moved {found['moved']}, away from the gold {found['away']},"
                f" toward it {found['toward']}, questions moved without a gold"
                f" {len(found['moved_questions'])}"
            )
            print(f"  moved, matched gold: {found['moved_matched']}")
            for case, c in found["by_case"].items():
                if c["away"] or c["toward"] or c["matched"] or case in found["moved_questions"]:
                    print(
                        f"  {case}: {c['away']} away, {c['toward']} toward,"
                        f" {c['matched']} moved and matched gold"
                    )
                    print(f"    before {', '.join(c['base'])}")
                    print(f"    after  {', '.join(c['candidate'])}")
        bad, reasons = verdict(measured, args.share)
        print(f"verdict: {'WORSE' if bad else 'OK'}" + (f" ({'; '.join(reasons)})" if bad else ""))
        return 1 if bad else 0
    print(
        f"intent engines: base={args.base_intent_engine}, candidate={args.candidate_intent_engine}"
    )
    ordinary_writers = args.base_intent_engine == args.candidate_intent_engine == "llm"
    if args.detect_only and not args.snapshot and ordinary_writers:
        base = git("merge-base", args.base, "HEAD")
        detected = detect(base)
        print(f"requests changed: {', '.join(detected) or 'none'} (measured paths only)")
        if advisory := agent_coverage_advisory(agent_source_changes(base)):
            print(advisory)
        return 0
    if bool(args.snapshot) != bool(args.cases or args.reviews):
        parser.error("--snapshot goes with --cases or --reviews")
    unknown = [p for p in args.paths.split(",") if p and p not in PATHS]
    if unknown:
        parser.error(f"unknown paths {unknown}; the paths are {', '.join(PATHS)}")
    selected_cases = read_cases(FIXTURE_CASES, Path(args.cases) if args.cases else None, args.limit)
    has_contract = any("membership_contract" in case for case in selected_cases["questions"])
    if has_contract and (
        args.candidate_intent_engine != "llm_membership" or args.paths != "intent"
    ):
        parser.error(
            "membership contract cases require --candidate-intent-engine llm_membership"
            " --paths intent"
        )

    started = time.monotonic()
    head = git("rev-parse", "HEAD")
    base = git("merge-base", args.base, "HEAD")
    if args.snapshot:
        # Said and checked once, here: the sides' workers read it on a core of their own.
        load_snapshot_file(
            args.snapshot, expect_project=args.expect_project, expect_version=args.expect_version
        )
    common = worker_inputs(args)
    report: dict[str, Any] = {
        "head": head,
        "base": base,
        "base_ref": args.base,
        "dirty": bool(git("status", "--porcelain")),
        "model": args.model,
        "inputs": {
            "snapshot": common[common.index("--snapshot") + 1],
            "cases": args.cases or str(FIXTURE_CASES),
            "base_intent_engine": args.base_intent_engine,
            "candidate_intent_engine": args.candidate_intent_engine,
            **({"reviews": args.reviews} if args.reviews else {}),
            "linked": args.linked,
            **({"source_context": args.source_context} if args.source_context else {}),
        },
        "compared": list(PATHS),
        "unmeasured_changes": {"agent_chat": agent_source_changes(base)},
    }
    if advisory := agent_coverage_advisory(report["unmeasured_changes"]["agent_chat"]):
        print(advisory)
    with tempfile.TemporaryDirectory(prefix="prompt-ab-") as temp:
        folder = Path(temp)
        sides = [
            Side("base", core_of(base, folder / "base"), args.base_intent_engine),
            Side("candidate", ROOT / "packages", args.candidate_intent_engine),
        ]
        built = run_sides(sides, "requests", [*common, "--paths", ",".join(PATHS)], folder)
        changed = changed_paths(built["base"]["requests"], built["candidate"]["requests"])
        # What the commit hook compares: the requests on the fixture, whatever was asked.
        if ordinary_writers:
            report["digests"] = (
                fixture_digests(sides[1:], folder)["candidate"]
                if args.snapshot
                else digests(built["candidate"]["requests"])
            )
        else:
            # Either opt-in side makes this a writer comparison, not an attestation
            # of the ordinary writer's commit gate.
            report["digests"] = {}
            report["base_writer_digests"] = digests(built["base"]["requests"])
            report["candidate_writer_digests"] = digests(built["candidate"]["requests"])
        chosen = [p for p in args.paths.split(",") if p] or changed
        if args.detect_only:
            print(f"requests changed: {', '.join(changed) or 'none'} (measured paths only)")
            return 0
        report |= {
            "changed": changed,
            "paths": chosen,
            "cores": {s: built[s]["core"] for s in built},
        }
        print(f"prompt-ab: {head[:12]} against {args.base} ({base[:12]}), model {args.model}")
        if not chosen:
            print(f"no measured prompt changed ({', '.join(PATHS)} compared)")
            write(report | {"verdict": "no prompt changed", "calls": 0})
            return 0
        print(f"changed: {', '.join(changed) or 'none'}; asking: {', '.join(chosen)}")
        cases = read_cases(FIXTURE_CASES, Path(args.cases) if args.cases else None, args.limit)
        count = {
            "review": len(cases.get("reviews", [])),
            "interpret": len(cases.get("interpret", [])),
        }
        per_run = sum(count.get(p, len(cases["questions"])) for p in chosen) * 2
        runs = min(args.runs, args.max_calls // per_run) if per_run else 0
        if runs < 1:
            print(
                f"prompt-ab: {per_run} calls for one run a case, above --max-calls {args.max_calls}"
            )
            return 2
        if runs < args.runs:
            print(
                f"runs lowered to {runs} a case: {args.runs} would make {per_run * args.runs} calls"
            )
        measured_runs = run_sides(
            sides,
            "run",
            [
                *common,
                "--paths",
                ",".join(chosen),
                "--runs",
                str(runs),
                "--workers",
                str(args.workers),
                "--max-usd",
                str(args.max_usd / 2),  # each side's share
            ],
            folder,
            budgets={
                "base": args.max_usd * args.base_budget_share,
                "candidate": args.max_usd * (1 - args.base_budget_share),
            },
        )
        stopped = sum(
            r.get("unasked", False) for side in measured_runs.values() for r in side["runs"]
        )
        if stopped:
            print(
                f"prompt-ab: stopped at the cost ceiling (${args.max_usd:.2f}):"
                f" {stopped} calls not made, no verdict"
            )
            kept = write(partial(report, measured_runs, stopped, runs))
            print(f"report (partial, no verdict): {shown(kept)}")
            return 2
    report["spent"] = {side: measured_runs[side].get("spent") for side in ("base", "candidate")}
    report["unknown_usd"] = {
        side: measured_runs[side].get("unknown_usd") for side in ("base", "candidate")
    }
    measured = {
        p: totals(
            p,
            [r for r in measured_runs["base"]["runs"] if r["path"] == p],
            [r for r in measured_runs["candidate"]["runs"] if r["path"] == p],
        )
        for p in chosen
    }
    bad, reasons = verdict(measured, args.share)
    seconds = round(time.monotonic() - started)
    show(measured, args.share)
    calls = per_run * runs
    spent = report["spent"]
    cost = (
        f", ${sum(v or 0 for v in spent.values()):.2f} at list prices"
        f" (base ${spent['base'] or 0:.2f}, candidate ${spent['candidate'] or 0:.2f})"
        if any(v is not None for v in spent.values())
        else ""
    )
    print(f"\n{calls} model calls, {seconds}s{cost}")
    print(f"verdict: {'WORSE' if bad else 'OK'}" + (f" ({'; '.join(reasons)})" if bad else ""))
    written = write(
        report
        | {
            "verdict": "WORSE" if bad else "OK",
            "reasons": reasons,
            "runs_per_case": runs,
            "share": args.share,
            "calls": calls,
            "seconds": seconds,
            "measured": measured,
            "answers": {s: measured_runs[s]["runs"] for s in measured_runs},
        }
    )
    print(f"report: {shown(written)}")
    return 1 if bad else 0


def partial(
    report: dict[str, Any], measured_runs: dict[str, Any], stopped: int, runs: int
) -> dict[str, Any]:
    """A run the ceiling stopped, kept for what it paid for: its answers and its spend,
    marked partial with no verdict and no digests, so it never stands for a measurement
    (the commit hook's warning reads digests) and its answers are read, never totalled."""
    return {k: v for k, v in report.items() if k != "digests"} | {
        "verdict": "partial",
        "partial": True,
        "unasked": stopped,
        "runs_per_case": runs,
        "spent": {side: measured_runs[side].get("spent") for side in measured_runs},
        "answers": {side: measured_runs[side]["runs"] for side in measured_runs},
    }


def write(report: dict[str, Any]) -> Path:
    folder = reports()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = folder / f"{stamp}-{report['head'][:12]}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return path


def worker_inputs(args: argparse.Namespace) -> list[str]:
    """What each side's worker reads: the snapshot, the cases (the answers the review path
    reads: the fixture's, or a local run's in its shape), the questions, the day."""
    snapshot = Path(args.snapshot).resolve() if args.snapshot else FIXTURE_SNAPSHOT
    reviews = Path(args.reviews).resolve() if args.reviews else FIXTURE_CASES
    common = ["--snapshot", str(snapshot), "--cases", str(reviews), "--model", args.model]
    if args.cases:
        common += ["--questions", str(Path(args.cases).resolve())]
    if args.limit:
        common += ["--limit", str(args.limit)]
    if args.today:
        common += ["--today", args.today]
    if getattr(args, "source_context", None):
        common += ["--source-context", str(Path(args.source_context).resolve())]
    if getattr(args, "linked", False):
        common += ["--linked"]
    return common


def _worker_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["requests", "run"], required=True)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--cases", required=True)
    parser.add_argument("--questions")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--today")
    parser.add_argument("--source-context")
    parser.add_argument("--linked", action="store_true")
    parser.add_argument("--intent-engine", choices=INTENT_ENGINES, default="llm")
    parser.add_argument("--paths", required=True)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--max-usd", type=float)
    parser.add_argument("--out", required=True)
    return parser.parse_args(argv)


if __name__ == "__main__":
    if sys.argv[1:2] == ["_worker"]:
        sys.exit(worker(_worker_args(sys.argv[2:])))
    sys.exit(main())
