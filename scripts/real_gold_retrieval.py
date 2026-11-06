"""Replay local SQL gold through fitted retrieval without any network or model calls.

The private manifest pins each explicitly paired snapshot and gold file by SHA-256.
Public output is a compact summary tied to a local full report by SHA-256.
Both contain hashes/counts only. SQL supplies physical dependencies, never a
saved model-authored QuerySpec. Unresolvable references and absent catalog information
are reported separately, not silently counted as preserved.
"""

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

sys.path.insert(0, str(Path(__file__).parent))
from evaluation_artifacts import separate_paths, write_reports
from retrieval_audit import _id, audit, requirement_present

from core.knowledge.model import KnowledgeSnapshot
from core.query.intent import catalog


class UnmeasurableGold(ValueError):
    """The message is a fixed public reason code, never source text."""


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def code_hash() -> str:
    root = Path(__file__).resolve().parents[1]
    paths = [
        *sorted((root / "packages/core").rglob("*.py")),
        Path(__file__).resolve(),
        Path(__file__).resolve().with_name("ontology_mentions.py"),
        Path(__file__).resolve().with_name("retrieval_audit.py"),
        Path(__file__).resolve().with_name("evaluation_artifacts.py"),
    ]
    return _id([(path.relative_to(root).as_posix(), file_hash(path)) for path in paths])


def author_kind(value: Any) -> str:
    if not value:
        return "unspecified"
    prefix = str(value).split(":", 1)[0]
    return prefix if prefix in {"customer", "reviewer", "derived"} else "other"


def load_cases(path: Path) -> list[dict[str, Any]]:
    text = path.read_text()
    rows: Any
    if path.suffix == ".jsonl":
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        raw = json.loads(text)
        rows = raw.get("cases") if isinstance(raw, dict) else raw
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Gold source must be a case list, JSONL or report with cases")
    return rows


def gold_statements(row: dict[str, Any]) -> list[str]:
    """One statement as before, or all statements needed to answer one question."""
    if "gold_sqls" not in row:
        sql = row.get("gold_sql")
        return [sql] if isinstance(sql, str) and sql.strip() else []
    sqls = row["gold_sqls"]
    if (
        row.get("gold_sql") not in (None, "")
        or not isinstance(sqls, list)
        or not sqls
        or any(not isinstance(sql, str) or not sql.strip() for sql in sqls)
    ):
        raise UnmeasurableGold("invalid_gold_sqls")
    # Repeated statements do not add evidence or inflate extraction counts.
    return list(dict.fromkeys(sqls))


def _column_expr(value: exp.Expr) -> exp.Column | None:
    while isinstance(value, (exp.Paren, exp.Cast)):
        value = value.this
    return value if isinstance(value, exp.Column) and not value.is_star else None


def _literal(value: exp.Expr) -> str | None:
    if isinstance(value, exp.Literal):
        return str(value.this)
    if isinstance(value, exp.Neg) and isinstance(value.this, exp.Literal):
        return "-" + str(value.this.this)
    return None


def _conjuncts(value: exp.Expr | None) -> list[exp.Expr]:
    if isinstance(value, (exp.Where, exp.Paren)):
        return _conjuncts(value.this)
    if isinstance(value, exp.And):
        return [*_conjuncts(value.this), *_conjuncts(value.expression)]
    return [value] if value is not None else []


def _own_nodes(root: exp.Expr) -> list[exp.Expr]:
    return list(root.walk(prune=lambda node: node is not root and isinstance(node, exp.Query)))


def requirements_from_sql(
    sql: str, snapshot: KnowledgeSnapshot
) -> tuple[list[dict[str, str]], dict[str, int]]:
    """Conservative physical lineage; no inference of metric intent from SQL shape."""
    try:
        statements = [tree for tree in sqlglot.parse(sql, dialect="trino") if tree is not None]
    except SqlglotError as error:
        raise UnmeasurableGold("sql_parse_error") from error
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise UnmeasurableGold("not_one_select")
    tree = statements[0]
    scopes = list(traverse_scope(tree))
    tables = {table.id: table for table in snapshot.tables}
    schema = {key: {column.name for column in table.columns} for key, table in tables.items()}
    physical: dict[int, str] = {}
    coverage: Counter[str] = Counter()
    requirements: dict[str, dict[str, str]] = {}
    full = catalog(snapshot)
    full_columns = {
        (table["id"], column["name"]): column
        for table in full["tables"]
        for column in table["columns"]
    }

    def add(requirement: dict[str, str]) -> None:
        requirements[_id(requirement)] = requirement

    for scope in scopes:
        for source in scope.sources.values():
            if not isinstance(source, exp.Table):
                continue
            reference = f"{source.db}.{source.name}" if source.db else source.name
            matches = [
                table.id
                for table in snapshot.tables
                if reference in {table.id, f"{table.database}.{table.name}", table.name}
            ]
            if len(matches) != 1 or source.catalog:
                raise UnmeasurableGold("unresolved_physical_table")
            physical[id(source)] = matches[0]
            add({"kind": "table", "id": matches[0]})
    if not physical:
        raise UnmeasurableGold("no_physical_tables")

    def resolve_source(
        source: exp.Expr | Scope, name: str, seen: frozenset[tuple[int, str]]
    ) -> tuple[str, str] | None:
        if isinstance(source, exp.Table):
            table = physical.get(id(source))
            return (table, name) if table and name in schema[table] else None
        if (
            not isinstance(source, Scope)
            or not isinstance(source.expression, exp.Query)
            or (id(source), name) in seen
        ):
            return None
        seen = seen | {(id(source), name)}
        selected = [item for item in source.expression.selects if item.alias_or_name == name]
        if len(selected) == 1:
            item = selected[0]
            item = item.this if isinstance(item, exp.Alias) else item
            column = _column_expr(item)
            return resolve(source, column, seen) if column is not None else None
        if not selected and any(item.is_star for item in source.expression.selects):
            return resolve(source, exp.column(name), seen)
        return None

    def resolve(
        scope: Scope, column: exp.Column, seen: frozenset[tuple[int, str]] = frozenset()
    ) -> tuple[str, str] | None:
        if column.table:
            source = scope.sources.get(column.table)
            if source is not None:
                return resolve_source(source, column.name, seen)
            # Explicitly qualified correlated columns may be resolved in a parent.
            return resolve(scope.parent, column, seen) if scope.parent else None
        matches = {
            found
            for source in scope.sources.values()
            if (found := resolve_source(source, column.name, seen)) is not None
        }
        return next(iter(matches)) if len(matches) == 1 else None

    def literal_requirement(ref: tuple[str, str], value: str) -> None:
        coverage["scoped_literal_occurrences"] += 1
        column = full_columns.get(ref)
        if column is None:
            coverage["literals_without_catalog_column"] += 1
            return
        domain = column.get("code_list")
        if domain and value in full.get("code_lists", {}).get(domain, {}):
            add(
                {
                    "kind": "code",
                    "table": ref[0],
                    "column": ref[1],
                    "domain": domain,
                    "value": value,
                }
            )
            coverage["catalog_scoped_literal_occurrences"] += 1
        elif value in column.get("values", []) or value in column.get("value_labels", {}):
            add({"kind": "literal", "table": ref[0], "column": ref[1], "value": value})
            coverage["catalog_scoped_literal_occurrences"] += 1
        else:
            # Dates, thresholds and unlisted codes cannot be graded as catalog recall.
            coverage["literals_without_catalog_value"] += 1

    for scope in scopes:
        coverage["star_expressions_ungraded"] += len(scope.stars)
        for column in scope.columns:
            if column.is_star:
                coverage["star_references_ungraded"] += 1
                continue
            coverage["column_occurrences"] += 1
            ref = resolve(scope, column)
            if ref is None:
                coverage["unresolved_column_occurrences"] += 1
            elif ref not in full_columns:
                coverage["columns_absent_from_catalog"] += 1
            else:
                coverage["resolved_column_occurrences"] += 1
                add({"kind": "column", "table": ref[0], "column": ref[1]})
        own = _own_nodes(scope.expression)
        for item in own:
            pairs: list[tuple[exp.Expr, exp.Expr]] = []
            if isinstance(item, (exp.EQ, exp.NEQ)):
                pairs = [(item.this, item.expression), (item.expression, item.this)]
            elif isinstance(item, exp.In) and not item.args.get("query"):
                pairs = [(item.this, expression) for expression in item.expressions]
            for left, right in pairs:
                col = left if isinstance(left, exp.Column) else None
                value = _literal(right)
                if col is not None and value is not None:
                    ref = resolve(scope, col)
                    if ref is not None:
                        literal_requirement(ref, value)
                    else:
                        coverage["unresolved_literal_occurrences"] += 1
        predicates = _conjuncts(scope.expression.args.get("where"))
        for join in scope.expression.args.get("joins", []):
            predicates += _conjuncts(join.args.get("on"))
        source_counts = Counter(
            physical[id(source)]
            for source in scope.sources.values()
            if isinstance(source, exp.Table)
        )
        edges: dict[frozenset[str], set[tuple[tuple[str, str], tuple[str, str]]]] = defaultdict(set)
        constants: set[tuple[tuple[str, str], str]] = set()
        for predicate in predicates:
            if not isinstance(predicate, exp.EQ):
                continue
            left_column = predicate.this if isinstance(predicate.this, exp.Column) else None
            right_column = (
                predicate.expression if isinstance(predicate.expression, exp.Column) else None
            )
            left_ref = resolve(scope, left_column) if left_column is not None else None
            right_ref = resolve(scope, right_column) if right_column is not None else None
            if left_ref and right_ref and left_ref[0] != right_ref[0]:
                edges[frozenset((left_ref[0], right_ref[0]))].add((left_ref, right_ref))
            for ref, expression in ((left_ref, predicate.expression), (right_ref, predicate.this)):
                value = _literal(expression)
                if ref and value is not None:
                    constants.add((ref, value))
        for endpoints, edge_pairs in edges.items():
            coverage["physical_join_groups"] += 1
            if any(source_counts[table] > 1 for table in endpoints):
                coverage["repeated_physical_join_groups_ungraded"] += 1
                continue
            join_matches = []
            both = edge_pairs | {(right, left) for left, right in edge_pairs}
            for join in snapshot.joins:
                if {join.child_table, join.parent_table} != endpoints:
                    continue
                expected = {
                    ((join.child_table, child), (join.parent_table, parent))
                    for child, parent in join.pairs
                }
                if expected == {pair for pair in both if pair[0][0] == join.child_table} and all(
                    ((join.parent_table, column), value) in constants
                    for column, value in join.parent_conditions
                ):
                    join_matches.append(join)
            if len(join_matches) == 1:
                add({"kind": "join", "id": join_matches[0].id})
                coverage["resolved_join_groups"] += 1
            else:
                coverage["ambiguous_join_groups" if join_matches else "unmapped_join_groups"] += 1
    extracted = sorted(requirements.values(), key=_id)
    if not all(requirement_present(full, full, requirement) for requirement in extracted):
        raise UnmeasurableGold("invalid_catalog_requirement")
    return extracted, dict(coverage)


def requirements_from_statements(
    statements: list[str], snapshot: KnowledgeSnapshot
) -> tuple[list[dict[str, str]], dict[str, int]]:
    """Union dependencies only if every statement in the question is measurable."""
    requirements: dict[str, dict[str, str]] = {}
    coverage: Counter[str] = Counter()
    for statement in statements:
        extracted, counts = requirements_from_sql(statement, snapshot)
        requirements.update((_id(requirement), requirement) for requirement in extracted)
        coverage.update(counts)
    return sorted(requirements.values(), key=_id), dict(coverage)


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    methods: dict[str, Any] = {}
    for method in sorted({row["retriever"] for row in rows}):
        selected = [row for row in rows if row["retriever"] == method]
        kinds: dict[str, Counter[str]] = defaultdict(Counter)
        for row in selected:
            for kind, counts in row.get("by_kind", {}).items():
                kinds[kind].update(counts)
        methods[method] = {
            "cases": len(selected),
            "fits": sum(row["fit"] for row in selected),
            "all_extracted_requirements_preserved": sum(row["complete"] for row in selected),
            "required": sum(row["required"] for row in selected),
            "preserved": sum(row["preserved"] for row in selected),
            "by_kind": {kind: dict(counts) for kind, counts in sorted(kinds.items())},
            "tables_shown_total": sum(row.get("tables_shown", 0) for row in selected),
        }
    by_case: dict[str, dict[str, Any]] = defaultdict(dict)
    for row in rows:
        by_case[row["case_hash"]][row["retriever"]] = row
    changes: Counter[str] = Counter()
    for versions in by_case.values():
        before, after = versions["bm25"], versions["bm25+mentions"]
        changes[
            "complete_to_complete"
            if before["complete"] and after["complete"]
            else "incomplete_to_complete"
            if after["complete"]
            else "complete_to_incomplete"
            if before["complete"]
            else "incomplete_to_incomplete"
        ] += 1
        changes["net_preserved_count_increases"] += max(after["preserved"] - before["preserved"], 0)
        changes["net_preserved_count_decreases"] += max(before["preserved"] - after["preserved"], 0)
    return {"methods": methods, "bm25_to_union": dict(changes)}


def run(manifest: dict[str, Any], most: int = 8) -> dict[str, Any]:
    before = code_hash()
    cohorts = []
    all_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    counts: Counter[str] = Counter()
    authors: Counter[str] = Counter()
    coverage_total: Counter[str] = Counter()
    seen: set[str] = set()
    entries = manifest.get("cohorts")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Manifest requires explicit snapshot/gold cohort pairs")
    for entry in entries:
        snapshot_path, cases_path = Path(entry["snapshot"]), Path(entry["cases"])
        for key, path in (("snapshot", snapshot_path), ("cases", cases_path)):
            if entry.get(key + "_sha256") != file_hash(path):
                raise ValueError("Manifest input hash missing or changed")
        snapshot = KnowledgeSnapshot.model_validate_json(snapshot_path.read_text())
        cohort_counts: Counter[str] = Counter()
        cohort_authors: Counter[str] = Counter()
        cohort_coverage: Counter[str] = Counter()
        prepared = []
        for row in load_cases(cases_path):
            cohort_counts["source_cases"] += 1
            try:
                statements = gold_statements(row)
            except UnmeasurableGold as error:
                cohort_counts["excluded_" + str(error)] += 1
                continue
            if not statements:
                cohort_counts["excluded_no_gold_sql"] += 1
                continue
            question = row.get("question")
            if not isinstance(question, str) or not question.strip():
                cohort_counts["excluded_no_question"] += 1
                continue
            # Retain existing identities and hashes for single-statement cases.
            sql_input = statements[0] if len(statements) == 1 else statements
            identity = _id([entry["snapshot_sha256"], question, sql_input])
            if identity in seen:
                cohort_counts["excluded_duplicate"] += 1
                continue
            seen.add(identity)
            try:
                requirements, coverage = requirements_from_statements(statements, snapshot)
            except UnmeasurableGold as error:
                cohort_counts["excluded_" + str(error)] += 1
                continue
            cohort_coverage.update(coverage)
            cohort_counts["measured_cases"] += 1
            cohort_authors[author_kind(row.get("gold_by"))] += 1
            prepared.append(
                {
                    "question": question,
                    "identity": identity,
                    "requirements": requirements,
                    "gold_sql_hash": _id(sql_input),
                    "gold_author": author_kind(row.get("gold_by")),
                }
            )
        modes = {}
        for mode in ("production", "forced_linked"):
            if not prepared:
                continue
            result = audit(snapshot, prepared, most, catalog_mode=mode)
            modes[mode] = result
            all_rows[mode].extend(result["rows"])
        cohorts.append(
            {
                "snapshot_file_sha256": entry["snapshot_sha256"],
                "gold_file_sha256": entry["cases_sha256"],
                "tables": len(snapshot.tables),
                "counts": dict(cohort_counts),
                "gold_authorship": dict(cohort_authors),
                "sql_extraction": dict(cohort_coverage),
                "modes": modes,
            }
        )
        counts.update(cohort_counts)
        authors.update(cohort_authors)
        coverage_total.update(cohort_coverage)
    if code_hash() != before:
        raise ValueError("Source changed during the audit; rerun on a stable working tree")
    return {
        "schema": 1,
        "execution": "offline; no model, SQL execution, network or production mutations",
        "reference_source": "gold_sql physical dependencies, not saved QuerySpec",
        "manifest_sha256": _id(manifest),
        "code_sha256": before,
        "most": most,
        "counts": dict(counts),
        "gold_authorship": dict(authors),
        "sql_extraction": dict(coverage_total),
        "summary": {mode: summarize_rows(rows) for mode, rows in all_rows.items()},
        "cohorts": cohorts,
        "limitations": [
            "This is catalog dependency preservation, not answer or semantic accuracy.",
            "Reviewer/derived SQL is not customer-authored independent gold.",
            "Production mode follows the linking threshold but omits the model table selector.",
            "Forced-linked mode is explicitly counterfactual on below-threshold snapshots.",
            "Table preservation does not establish the correct metric, denominator or exclusions.",
            "Only resolvable columns, catalog-backed literals and unambiguous joins are graded.",
            "Absent catalog information and unresolved references are separately counted.",
            "Intent, negation, useful clarification and code precision need reviewed labels.",
            "No claims about large-snapshot quality follow from small-snapshot SQL gold.",
            "Timing fields are local one-pass preparation/fit measurements, not service latency.",
        ],
    }


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--full-out", type=Path, required=True)
    parser.add_argument("--summary-out", type=Path, required=True)
    parser.add_argument("--most", type=int, default=8)
    args = parser.parse_args(argv)
    separate_paths(args.full_out, args.summary_out)
    result = run(json.loads(args.manifest.read_text()), args.most)
    write_reports("real-gold-retrieval", result, args.full_out, args.summary_out)
    print(json.dumps({"counts": result["counts"], "summary": result["summary"]}))


if __name__ == "__main__":
    main()
