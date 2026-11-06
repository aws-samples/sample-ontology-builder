"""SQL requirements must not be inferred from previous model-authored answers."""

import copy
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from real_gold_retrieval import (
    UnmeasurableGold,
    file_hash,
    main,
    requirements_from_sql,
    run,
    summarize_rows,
)
from retrieval_audit import _id, audit

from core.knowledge.model import JoinKnowledge
from core.tests.test_linking import KNOWLEDGE


def test_gold_tracks_cte_lineage_and_column_scoped_values():
    requirements, coverage = requirements_from_sql(
        """WITH sales AS (
            SELECT country_cd AS nation, platform, amt FROM dw.sales
        )
        SELECT SUM(amt) FROM sales WHERE nation = 'KR' AND platform IN ('MOBILE', 'PC')""",
        KNOWLEDGE,
    )
    assert {"kind": "table", "id": "dw.sales"} in requirements
    assert {"kind": "column", "table": "dw.sales", "column": "country_cd"} in requirements
    assert {
        "kind": "code",
        "table": "dw.sales",
        "column": "country_cd",
        "domain": "C1",
        "value": "KR",
    } in requirements
    literals = {row["value"] for row in requirements if row["kind"] == "literal"}
    assert literals == {"MOBILE", "PC"}
    assert coverage.get("unresolved_literal_occurrences", 0) == 0


def test_same_literal_on_wrong_column_is_not_credited():
    requirements, coverage = requirements_from_sql(
        "SELECT SUM(amt) FROM dw.sales WHERE country_cd = 'MOBILE' AND platform = 'KR'",
        KNOWLEDGE,
    )
    assert not any(row["kind"] in {"code", "literal"} for row in requirements)
    assert coverage["literals_without_catalog_value"] == 2


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM nowhere.secret",
        "SELECT * FROM another_catalog.dw.sales",
        "SELECT * FROM dw.sales; SELECT * FROM dw.events",
        "DELETE FROM dw.sales",
    ],
)
def test_unresolved_or_non_query_sources_do_not_become_partial_successes(sql):
    with pytest.raises(UnmeasurableGold):
        requirements_from_sql(sql, KNOWLEDGE)


def test_unresolved_derived_expression_is_explicit_and_base_columns_remain():
    requirements, coverage = requirements_from_sql(
        "WITH x AS (SELECT SUM(amt) AS total FROM dw.sales) SELECT total FROM x",
        KNOWLEDGE,
    )
    assert coverage["unresolved_column_occurrences"] == 1
    assert {"kind": "column", "table": "dw.sales", "column": "amt"} in requirements


def role_snapshot():
    snapshot = KNOWLEDGE.model_copy(deep=True)
    snapshot.joins = [
        JoinKnowledge(
            id="country",
            child_table="dw.sales",
            parent_table="meta.codes",
            pairs=[("country_cd", "cd")],
            parent_conditions=[("cd", "KR")],
            cardinality="N:1",
            inner_safe=True,
        ),
        JoinKnowledge(
            id="another_role",
            child_table="dw.sales",
            parent_table="meta.codes",
            pairs=[("country_cd", "cd")],
            parent_conditions=[("cd", "US")],
            cardinality="N:1",
            inner_safe=True,
        ),
    ]
    return snapshot


def test_join_requires_exact_pairs_and_mandatory_parent_conditions():
    snapshot = role_snapshot()
    sql = "SELECT s.amt FROM dw.sales s JOIN meta.codes c ON s.country_cd=c.cd WHERE c.cd='KR'"
    requirements, coverage = requirements_from_sql(sql, snapshot)
    assert {"kind": "join", "id": "country"} in requirements
    assert coverage["resolved_join_groups"] == 1
    requirements, coverage = requirements_from_sql(sql + " OR s.amt > 0", snapshot)
    assert not any(row["kind"] == "join" for row in requirements)
    assert coverage["unmapped_join_groups"] == 1


def test_ambiguous_physical_roles_and_repeated_aliases_are_not_guessed():
    snapshot = role_snapshot()
    snapshot.joins[1].parent_conditions = [("cd", "KR")]
    sql = "SELECT s.amt FROM dw.sales s JOIN meta.codes c ON s.country_cd=c.cd WHERE c.cd='KR'"
    requirements, coverage = requirements_from_sql(sql, snapshot)
    assert not any(row["kind"] == "join" for row in requirements)
    assert coverage["ambiguous_join_groups"] == 1
    requirements, coverage = requirements_from_sql(
        sql.replace("WHERE", "JOIN meta.codes other ON s.country_cd=other.cd WHERE"), snapshot
    )
    assert not any(row["kind"] == "join" for row in requirements)
    assert coverage["repeated_physical_join_groups_ungraded"] == 1


def test_production_mode_does_not_force_linking_below_threshold():
    cases = [
        {
            "question": "매출",
            "requirements": [{"kind": "table", "id": "dw.events"}],
        }
    ]
    production = audit(KNOWLEDGE, cases, most=1, catalog_mode="production")
    assert production["production_linking_needed"] is False
    assert all(row["complete"] for row in production["rows"])
    linked = audit(KNOWLEDGE, cases, most=1, catalog_mode="forced_linked")
    assert not next(row for row in linked["rows"] if row["retriever"] == "bm25")["complete"]


def test_manifest_is_pinned_deduplicated_and_public_output_has_no_source_text(tmp_path):
    snapshot = tmp_path / "private-customer-snapshot.json"
    cases = tmp_path / "private-customer-gold.jsonl"
    snapshot.write_text(KNOWLEDGE.model_dump_json())
    rows = [
        {
            "question": "PRIVATE CUSTOMER QUESTION",
            "gold_sql": "SELECT SUM(amt) FROM dw.sales",
            "gold_by": "reviewer:private-author",
            "spec": {"deliberately": "wrong"},
        },
        {"question": "missing", "gold_sql": None},
    ]
    cases.write_text("\n".join(json.dumps(row) for row in rows))
    entry = {
        "snapshot": str(snapshot),
        "snapshot_sha256": file_hash(snapshot),
        "cases": str(cases),
        "cases_sha256": file_hash(cases),
    }
    result = run({"cohorts": [entry, entry]}, most=1)
    assert result["counts"] == {
        "source_cases": 4,
        "measured_cases": 1,
        "excluded_no_gold_sql": 2,
        "excluded_duplicate": 1,
    }
    assert result["gold_authorship"] == {"reviewer": 1}
    rendered = json.dumps(result)
    for private in (
        "PRIVATE CUSTOMER",
        "private-author",
        "dw.sales",
        "private-customer",
        str(tmp_path),
    ):
        assert private not in rendered
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"cohorts": [entry, entry]}))
    full, output = tmp_path / "local" / "full.json", tmp_path / "public" / "summary.json"
    main(
        [
            "--manifest",
            str(manifest),
            "--full-out",
            str(full),
            "--summary-out",
            str(output),
            "--most",
            "1",
        ]
    )
    summary = json.loads(output.read_text())
    full_report = json.loads(full.read_text())
    assert summary["artifact_type"] == "real-gold-retrieval-summary"
    assert full_report["artifact_type"] == "real-gold-retrieval-full"
    assert summary["full_report"] == {
        "sha256": file_hash(full),
        "bytes": full.stat().st_size,
        "schema_version": 1,
    }
    assert summary["counts"] == result["counts"]
    assert summary["summary"] == result["summary"]
    assert full_report["cohorts"][0]["modes"]["production"]["rows"]
    assert "modes" not in summary["cohorts"][0]
    changed = copy.deepcopy(entry)
    changed["snapshot_sha256"] = "bad"
    with pytest.raises(ValueError, match="hash"):
        run({"cohorts": [changed]})


def test_summary_tracks_union_regression_not_only_average_preservation():
    rows = [
        {
            "case_hash": "a",
            "retriever": "bm25",
            "required": 3,
            "preserved": 3,
            "fit": True,
            "complete": True,
        },
        {
            "case_hash": "a",
            "retriever": "bm25+mentions",
            "required": 3,
            "preserved": 2,
            "fit": True,
            "complete": False,
        },
    ]
    result = summarize_rows(rows)
    assert result["bm25_to_union"]["complete_to_incomplete"] == 1
    assert result["bm25_to_union"]["net_preserved_count_decreases"] == 1


def manifest_for(tmp_path, row):
    snapshot, cases = tmp_path / "snapshot.json", tmp_path / "cases.json"
    snapshot.write_text(KNOWLEDGE.model_dump_json())
    cases.write_text(json.dumps([row]))
    return {
        "cohorts": [
            {
                "snapshot": str(snapshot),
                "snapshot_sha256": file_hash(snapshot),
                "cases": str(cases),
                "cases_sha256": file_hash(cases),
            }
        ]
    }


def test_multiple_statements_form_one_case_and_deduplicate_requirements(tmp_path):
    first = "SELECT amt, platform FROM dw.sales WHERE platform = 'MOBILE'"
    second = "SELECT amt, country_cd FROM dw.sales WHERE country_cd = 'KR'"
    manifest = manifest_for(
        tmp_path,
        {"question": "PRIVATE QUESTION", "gold_sqls": [first, second, first]},
    )
    result = run(manifest, most=1)
    expected, coverage = {}, Counter()
    for sql in (first, second):
        requirements, counts = requirements_from_sql(sql, KNOWLEDGE)
        expected.update((_id(requirement), requirement) for requirement in requirements)
        coverage.update(counts)
    assert result["counts"] == {"source_cases": 1, "measured_cases": 1}
    assert result["sql_extraction"] == dict(coverage)
    rows = result["cohorts"][0]["modes"]["production"]["rows"]
    assert all(row["required"] == len(expected) and row["complete"] for row in rows)
    assert "PRIVATE QUESTION" not in json.dumps(result)
    assert first not in json.dumps(result)


def test_single_statement_keeps_existing_case_identity_and_payload_hash(tmp_path):
    sql, question = "SELECT SUM(amt) FROM dw.sales", "PRIVATE QUESTION"
    manifest = manifest_for(
        tmp_path, {"question": question, "gold_sql": sql, "gold_by": "reviewer"}
    )
    result = run(manifest, most=1)
    requirements, _ = requirements_from_sql(sql, KNOWLEDGE)
    identity = _id([manifest["cohorts"][0]["snapshot_sha256"], question, sql])
    expected = [
        {
            "question": question,
            "identity": identity,
            "requirements": requirements,
            "gold_sql_hash": _id(sql),
            "gold_author": "reviewer",
        }
    ]
    production = result["cohorts"][0]["modes"]["production"]
    assert production["case_set_hash"] == _id(expected)
    assert all(row["case_hash"] == _id(identity) for row in production["rows"])
    singleton = run(
        manifest_for(tmp_path, {"question": question, "gold_sqls": [sql], "gold_by": "reviewer"}),
        most=1,
    )
    assert singleton["cohorts"][0]["modes"]["production"]["case_set_hash"] == _id(expected)


def test_one_unmeasurable_statement_excludes_the_whole_question(tmp_path):
    manifest = manifest_for(
        tmp_path,
        {
            "question": "PRIVATE QUESTION",
            "gold_sqls": ["SELECT amt FROM dw.sales", "SELECT * FROM nowhere.secret"],
        },
    )
    result = run(manifest, most=1)
    assert result["counts"] == {"source_cases": 1, "excluded_unresolved_physical_table": 1}
    assert result["sql_extraction"] == {}
    assert result["summary"] == {}
    assert result["cohorts"][0]["modes"] == {}


@pytest.mark.parametrize(
    "fields",
    [
        {"gold_sqls": []},
        {"gold_sqls": "SELECT amt FROM dw.sales"},
        {"gold_sqls": ["SELECT amt FROM dw.sales", ""]},
        {"gold_sqls": ["SELECT amt FROM dw.sales", 1]},
        {"gold_sqls": None},
        {
            "gold_sql": "SELECT amt FROM dw.sales",
            "gold_sqls": ["SELECT amt FROM dw.sales"],
        },
    ],
)
def test_invalid_multi_statement_input_is_not_partially_measured(tmp_path, fields):
    result = run(manifest_for(tmp_path, {"question": "PRIVATE QUESTION", **fields}), most=1)
    assert result["counts"] == {"source_cases": 1, "excluded_invalid_gold_sqls": 1}
    assert result["summary"] == {}
