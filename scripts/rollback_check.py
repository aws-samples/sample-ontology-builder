"""Whether the release deployed before reads back everything this one stores.

This tree writes a representative object of every kind it keeps, through its own stores,
into a DynamoDB table and an S3 bucket that exist only in memory (moto: nothing reaches
AWS). The other release, archived from a git ref (the one deployed unless one is given:
the commit deploy-app stamped on the API function, which the deployed-app tag must agree
with, scripts/deployed_commit.py; read with the operator's credentials before anything
else runs offline), reads each back in a process of its own through its own read paths. A
rollback needs every one read: the check fails otherwise.

    uv run python scripts/rollback_check.py                # against the deployed release
    uv run python scripts/rollback_check.py rollback-base  # against another ref
    uv run python scripts/rollback_check.py --tree ../knoria-rollback
"""

import argparse
import importlib.util
import inspect
import io
import json
import os
import string
import subprocess
import sys
import tarfile
import tempfile
import traceback
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "project-rollback"
SOURCE = "source-rollback"
RUN = "run-rollback"
# A run whose record is over a DynamoDB item: kept whole in S3, the item its
# counts and status.
LARGE_RUN = "run-rollback-large"
LARGE_PAIRS = 1_500
QUESTION = "q-20260920-000001"
# A question too large for one DynamoDB item: its body kept in S3.
LARGE_QUESTION = "q-20260920-000002"
LARGE_ROWS = 6_000
# A question the plan compiler answered, on the answer path as a question is answered.
PLAN_QUESTION = "q-20260920-000003"
ROOT_QUESTION = "q-rollback-row-square-root"
AGENT_TURN = "q-20260920-000004"
AGENT_CHOICE = "q-20260920-000005"
CONVERSATION = "conv-rollback"
CHAT = "chat-rollback"
VERIFIED = "verified-rollback"
DOCUMENT = "document-rollback"
FAILED_DOCUMENT = "document-rollback-failed"
# A document waiting its turn in the analysis queue: processing, a ticket.
QUEUED_DOCUMENT = "document-rollback-queued"
WITHDRAWN_DOCUMENT = "document-rollback-withdrawn"
REMEMBERED_CHANGE = "change-rollback-remembered"
# A document collection: its records and a document of its own record kind.
COLLECTION = "collection-rollback"
COLLECTION_IMPORT = "import-rollback"
BUNDLE_DOCUMENT = "bundle-document-rollback"
# A web site as a document source: its record, and its collection's import
# made by the server (origin "web"), its document read by a tier (source.reading).
WEB_SOURCE = "web-rollback"
# Conversations deleted, in a project of their own: one finished, one stopped
# right after it was hidden, and one kept beside them; a question of the finished one kept
# for the example confirmed from it.
DELETING = "project-rollback-deleting"
KEPT_CONVERSATION = "conv-rollback-kept"
DELETED_CONVERSATION = "conv-rollback-deleted"
HIDDEN_CONVERSATION = "conv-rollback-hidden"
# Their project's owner: not USER, whose projects another read counts.
DELETER = "bea"
DELETED_QUESTION = "q-20260920-000101"
EXAMPLE_QUESTION = "q-20260920-000102"
HIDDEN_QUESTION = "q-20260920-000103"
KEPT_QUESTION = "q-20260920-000104"
DELETED_TURN = "q-20260920-000105"
USER = "alice"
TABLE = "knoria-rollback-check"
BUCKET = "knoria-rollback-check"
AT = datetime(2026, 9, 20, 9, 0, tzinfo=UTC)
# A shared placeholder said as a phrase of its own when the code stores one there.
PHRASES = {"later": ("later.month", {"n": 1}), "periods": ("periods.day", {"n": 7})}


def _offline() -> None:
    """No call may reach AWS: moto answers every one, with credentials of no account."""
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN"):
        os.environ.pop(name, None)
    os.environ.update(
        AWS_ACCESS_KEY_ID="testing",
        AWS_SECRET_ACCESS_KEY="testing",
        AWS_DEFAULT_REGION="us-east-1",
        AWS_REGION="us-east-1",
    )


def _create() -> None:
    import boto3

    boto3.client("dynamodb").create_table(
        TableName=TABLE,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[
            {"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "GSI1PK", "GSI1SK")
        ],
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "GSI1",
                "KeySchema": [
                    {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                    {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    )
    boto3.client("s3").create_bucket(Bucket=BUCKET)


# The writing side: this tree's code.


def _note_params(code: str, template: str) -> dict[str, Any]:
    from core.query.notes import KO, note

    params: dict[str, Any] = {}
    for _, name, _, _ in string.Formatter().parse(template):
        if not name or name in params:
            continue
        if name in PHRASES and PHRASES[name][0] in KO and code != PHRASES[name][0]:
            params[name] = note(PHRASES[name][0], **PHRASES[name][1])
        elif name in {"n", "limit", "low", "high"}:
            params[name] = 7
        elif name == "size":
            params[name] = 12.5
        else:
            params[name] = f"<{name}>"
    return params


def _notes() -> list[Any]:
    """A note of every code this tree says, each value filled, phrases held as notes."""
    from core.query.notes import KO, note

    said = [note(code, **_note_params(code, template)) for code, template in KO.items()]
    # A phrase stored inside the note that holds it, as the compiler says them.
    if {"period.snapshot_last", "period.each_bucket"} <= KO.keys():
        said.append(
            note(
                "period.snapshot_last",
                table="game.daily_users",
                each=note("period.each_bucket"),
            )
        )
    if "periods.week" in KO:
        said.append(
            note(
                "during.each",
                column="paid_at",
                whose=note("whose.same", subject="유저"),
                periods=note("periods.week", n=2),
                start="2026-07-01",
                end="2026-07-14",
            )
        )
    return said


def _snapshot() -> Any:
    from core.analysis.interpret import ColumnRole, Filter, TableRole
    from core.analysis.json_text import AS_JSON, JsonField
    from core.knowledge.model import (
        CodeDomain,
        ColumnKnowledge,
        Concept,
        ConceptBinding,
        JoinKnowledge,
        KnowledgeSnapshot,
        MetricComputation,
        MetricKnowledge,
        NameCollision,
        PartitionLag,
        SharedAxis,
        TableKnowledge,
        TermKnowledge,
        TermRef,
        UnconfirmedPair,
    )

    def column(name: str, type_: str, role: ColumnRole, **more: Any) -> ColumnKnowledge:
        return ColumnKnowledge(name=name, type=type_, role=role, label=name, **more)

    def table(name: str, role: TableRole, columns: list[ColumnKnowledge], **more: Any) -> Any:
        return TableKnowledge(
            id=f"game.{name}",
            source_id=SOURCE,
            database="game",
            name=name,
            label=name,
            role=role,
            columns=columns,
            **more,
        )

    def known(model: Any, **fields: Any) -> dict[str, Any]:
        """Those of the fields its model has: the release that reads builds this one too
        (square_root_question)."""
        return {name: value for name, value in fields.items() if name in model.model_fields}

    from core.knowledge.forms import basis
    from core.knowledge.model import TextForm

    def forms(label: str, *, edited: bool = False) -> dict[str, Any]:
        """A newer tree's words in other languages: a generated form, an edited one."""
        return {
            "en": TextForm(
                label=f"{label} (en)",
                synonyms=[f"{label} en"],
                origin="generated",
                basis=basis(label, "", []),
            ),
            "ja": TextForm(
                label=f"{label} (ja)",
                origin="edited" if edited else "generated",
                basis="0" * 16,
                needs_review=edited,
            ),
        }

    revenue = MetricKnowledge(
        id="game.payments.revenue",
        name="revenue",
        label="매출",
        table="game.payments",
        aggregation="sum",
        target_column="amount",
        time_column="paid_at",
        time_semantics="event",
        i18n=forms("매출", edited=True),
    )
    return KnowledgeSnapshot(
        project_id=PROJECT,
        version=1,
        created_at=AT,
        analysis_runs=[RUN],
        tables=[
            table(
                "users",
                "dimension",
                [
                    column("user_id", "bigint", "identifier"),
                    column("country", "string", "code", code_domain="game.countries.code"),
                    column(
                        "channel",
                        "string",
                        "dimension",
                        values=["ad", "organic"],
                        # Known to a newer tree only: a measured "no value" proposal.
                        proposed_no_value_marker="-",
                        proposed_no_value_share=0.25,
                        proposed_no_value_marker_by=RUN,
                        # And whom an exclusion is about, as the model proposed it.
                        proposed_exclusion_scope="row",
                        proposed_exclusion_scope_reason="행의 상태",
                        proposed_exclusion_scope_by=RUN,
                    ),
                    column("joined_at", "date", "time"),
                ],
                grain="유저 1명",
                grain_columns=["user_id"],
                # Known to a newer tree only: what its rows are in time.
                time_character="current_state",
                key_columns=["user_id"],
                key_verified=True,
                unique_sets=[["user_id"]],
                # Known to a newer tree only: a set counted not one value a row, and what
                # its files hold.
                counted_not_unique=[["joined_at"]],
                rows=1000,
                **known(TableKnowledge, files_digest="3" * 64),
            ),
            table(
                "payments",
                "event",
                [
                    column("payment_id", "bigint", "identifier"),
                    column("user_id", "bigint", "identifier"),
                    column("amount", "double", "measure", unit="원", i18n=forms("amount")),
                    column("status", "string", "code", values=["paid", "refunded", "test"]),
                    column(
                        "channel",
                        "string",
                        "dimension",
                        values=["ad", "organic"],
                        # Known to a newer tree only: a measured "no value" proposal.
                        proposed_no_value_marker="-",
                        proposed_no_value_share=0.25,
                        proposed_no_value_marker_by=RUN,
                        # And whom an exclusion is about, as the model proposed it.
                        proposed_exclusion_scope="row",
                        proposed_exclusion_scope_reason="행의 상태",
                        proposed_exclusion_scope_by=RUN,
                    ),
                    column(
                        "attrs",
                        "string",
                        "attribute",
                        # Known to a newer tree only: a field's values measured all, a
                        # field of numbers written as text, and fields beyond keys (a
                        # tuple's position, a JSON object written as text), kept apart.
                        json_beyond_keys_read=True,
                        json_fields=[
                            JsonField(
                                path=["tier"],
                                kind="text",
                                seen=4,
                                values=["high", "low"],
                                values_complete=True,
                            ),
                            JsonField(
                                path=["fee"],
                                kind="text",
                                seen=4,
                                values=["12.5", "3"],
                                values_complete=False,
                                numeric_text=True,
                            ),
                            JsonField(path=["point", 0], kind="number", seen=4),
                            JsonField(
                                path=["via", AS_JSON, "app"],
                                kind="text",
                                seen=3,
                                values=["ios", "web"],
                                values_complete=True,
                            ),
                        ],
                    ),
                    column("paid_at", "timestamp", "time"),
                    column("dt", "string", "time", partition_key=True),
                ],
                temporal_partition_keys=["dt"],
                latest_partition={"dt": "2026-09-19"},
                earliest_partition={"dt": "2025-01-01"},
                key_columns=["payment_id"],
                # Known to a newer tree only: the bytes of one partition, as profiled.
                partition_bytes=52_428_800,
                # Known to a newer tree only: kept as it was by one that does not know it.
                partition_lag={
                    "paid_at": PartitionLag(
                        min_days=-1, max_days=0, first="2026-09-06", last="2026-09-19", rows=4200
                    )
                },
            ),
            table(
                "daily_users",
                "snapshot",
                [
                    column("user_id", "bigint", "identifier"),
                    column("day", "date", "time"),
                    column("level", "bigint", "measure"),
                ],
                grain_columns=["user_id", "day"],
            ),
            table(
                "countries",
                "dictionary",
                [column("code", "string", "code"), column("name", "string", "attribute")],
            ),
        ],
        joins=[
            JoinKnowledge(
                id="payments_users",
                child_table="game.payments",
                parent_table="game.users",
                pairs=[("user_id", "user_id")],
                cardinality="N:1",
                inner_safe=True,
                coverage=0.98,
                # Known to a newer tree only, dropped by one that does not know it.
                parent_unique=True,
                # Known to a newer tree only: the share of a default filter's
                # scope the join meets (knowledge/scope_coverage.py).
                scope_coverage={"game.users.country=KR": 0.0},
            ),
            JoinKnowledge(
                id="daily_users_users",
                child_table="game.daily_users",
                parent_table="game.users",
                pairs=[("user_id", "user_id")],
                cardinality="N:1",
                inner_safe=True,
                coverage=1.0,
                parent_unique=True,
            ),
            *(
                JoinKnowledge(
                    id=f"users_countries_{by}",
                    child_table="game.users",
                    parent_table="game.countries",
                    pairs=[(by, "code")],
                    cardinality="N:1",
                    inner_safe=True,
                    coverage=1.0,
                    parent_unique=True,
                )
                for by in ("country", "channel")
            ),
        ],
        # Known to a newer tree only: the two of them read to reach one row from every row,
        # and of which source all were read. One that does not know it asks which is meant.
        **known(
            KnowledgeSnapshot,
            same_rows=[
                {
                    "table": "game.users",
                    "other_table": "game.countries",
                    "paths": [["users_countries_country"], ["users_countries_channel"]],
                    "read": ["0" * 16, "1" * 16],
                    "rows": 1000,
                    "met": 1000,
                    "held": "2" * 16,
                    "read_on": "2026-12-24",
                }
            ],
            same_rows_read={SOURCE: "same-rows-v1"},
        ),
        shared_axes=[
            SharedAxis(
                id="payments.channel~users.channel",
                table="game.payments",
                column="channel",
                other_table="game.users",
                other_column="channel",
                shared=2,
                overlap=1.0,
            )
        ],
        # Two tables' own row numbers holding the same values: not published.
        unconfirmed_pairs=[
            UnconfirmedPair(
                id="payments.id~users.id",
                table="game.payments",
                column="id",
                other_table="game.users",
                other_column="id",
                shared=40,
                overlap=1.0,
                reason="link.dense_keys",
            )
        ],
        code_domains=[
            CodeDomain(
                id="game.countries.code",
                table="game.countries",
                code_column="code",
                label_column="name",
                values={"KR": "한국", "JP": "일본"},
            )
        ],
        concepts=[
            Concept(
                name="user",
                label="유저",
                i18n=forms("유저"),
                identifiers=[
                    "game.users.user_id",
                    "game.payments.user_id",
                    "game.daily_users.user_id",
                ],
                bindings=[
                    ConceptBinding(table="game.users", columns=["user_id"], identity=True),
                    ConceptBinding(
                        table="game.payments", columns=["user_id"], join="payments_users"
                    ),
                ],
            )
        ],
        metrics=[
            revenue.model_copy(
                update={
                    "proposed": revenue.model_copy(
                        update={"filters": [Filter(column="status", op="=", value="paid")]}
                    ),
                    "proposed_by": "analysis",
                    "declined": [
                        MetricComputation(
                            aggregation="avg", target_column="amount", time_column="paid_at"
                        )
                    ],
                }
            ),
            MetricKnowledge(
                id="game.payments.payers",
                name="payers",
                label="결제 유저 수",
                table="game.payments",
                aggregation="count_distinct",
                target_column="user_id",
                time_column="paid_at",
            ),
        ],
        # Known to a newer tree only: a word naming metrics defined apart
        # (knowledge/name_collisions.py).
        name_collisions=[
            NameCollision(word="결제", metrics=["game.payments.payers", "game.payments.revenue"])
        ],
        terms=[
            TermKnowledge(
                term="주요 국가",
                meaning="한국과 일본",
                refers=[TermRef(table="game.users", column="country", values=["KR", "JP"])],
                source="question",
                added_by=USER,
                added_at=AT,
                i18n=forms("주요 국가"),
                # Known to a newer tree only: the business meaning it is one of.
                meaning_id=MEANING,
            ),
            # Known to a newer tree only: a person's default filter, the
            # asker's own scope (query/default_filter.py).
            TermKnowledge(
                term="우리 범위",
                meaning="이 프로젝트를 쓰는 사람들의 범위",
                refers=[TermRef(table="game.users", column="country", values=["KR"])],
                default_filter=True,
                source="question",
                added_by=USER,
                added_at=AT,
            ),
        ],
        # Known to a newer tree only: the language its words are written in.
        base_language="ko",
        # Known to a newer tree only: a family a person confirmed is one population in
        # parts (its measurement), and the edit that confirmed it, replayed by that tree.
        partitioned_families=[_partitioned()],
        # Known to a newer tree only: a meaning a person linked, its edit
        # replayed by that tree (an older one replays no kind it does not know).
        meanings=[_meaning()],
        edits=[
            {
                "kind": "family.partitioned",
                "members": _partitioned().members,
                "partitioned": True,
                "measured": _partitioned().model_dump(mode="json"),
            },
            {
                "kind": "meaning.link",
                "meaning": MEANING,
                "labels": {"ko": "주요 국가", "en": "Key countries"},
                "terms": ["주요 국가"],
                "evidence": ["rollback check"],
                "decided_by": USER,
                "decided_at": AT.isoformat(),
            },
        ],
    )


MEANING = "meaning_0123456789abcdef"
# The change-set kinds written only once their reader is the rollback target, and the
# titles their sets are written under here.
GATED_WRITES = ("KNORIA_FAMILY_PARTITIONS", "KNORIA_MEANING_WRITES", "KNORIA_JOIN_WRITES")
GATED_TITLES = ("합쳐 읽기 제안", "같은 의미 연결", "사람이 더한 조인")


def _meaning() -> Any:
    from core.knowledge.model import Meaning, MeaningDecision

    return Meaning(
        id=MEANING,
        labels={"ko": "주요 국가", "en": "Key countries"},
        decision=MeaningDecision(decided_by=USER, decided_at=AT, evidence=["rollback check"]),
    )


def _partitioned() -> Any:
    from core.knowledge.model import FamilyPartition

    return FamilyPartition(
        members=["game.daily_users", "game.payments"],
        key="user_id",
        held={"game.daily_users": 40, "game.payments": 35},
        shared=0,
        run=RUN,
    )


def _answer(notes: list[Any]) -> Any:
    from core.knowledge.model import TermRef
    from core.query.answer import Answer, Refusal
    from core.query.column_schema import ColumnRole, ColumnSchema
    from core.query.path import Fallthrough
    from core.query.read import (
        Read,
        ReadFilter,
        ReadJoin,
        ReadPeriod,
        ReadRule,
        ReadTable,
    )
    from core.query.spec import (
        AssumedTerm,
        ColumnRef,
        Condition,
        Dimension,
        Measure,
        Period,
        QuerySpec,
        RowsIn,
    )

    spec = QuerySpec(
        answerable=True,
        reason="주요 국가를 한국과 일본으로 읽었습니다",
        measures=[
            Measure(
                metric="game.payments.revenue",
                label="매출",
                rows_in=[RowsIn(table="game.daily_users", within="ever")],
            )
        ],
        dimensions=[Dimension(table="game.users", label="국가", column="country")],
        filters=[Condition(table="game.users", column="country", op="in", value=["KR", "JP"])],
        # A newer tree's fields: the period on a date column, rows in a table ever.
        period=Period(
            start=date(2026, 7, 1),
            end=date(2026, 7, 31),
            column=ColumnRef(table="game.users", column="joined_at"),
        ),
        rows_in=[RowsIn(table="game.payments", within="ever")],
        # A newer tree's field: a table read with its family's members (family.combined).
        combined=["game.payments"],
        # A newer tree's field: the default filters whose conditions the code added.
        defaulted=["우리 범위"],
        assumed_terms=[
            AssumedTerm(
                term="주요 국가",
                meaning="한국과 일본",
                refers=[TermRef(table="game.users", column="country", values=["KR", "JP"])],
            )
        ],
    )
    return Answer(
        question="7월 가입자 중 주요 국가의 매출",
        status="answered",
        spec=spec,
        spec_engine="ontology",
        sql="SELECT 1",
        sql_pretty="SELECT\n  1",
        columns=["국가", "매출"],
        column_types=["varchar", "decimal(38,2)"],
        column_schema=ColumnSchema(
            columns=(ColumnRole(role="dimension"), ColumnRole(role="measure"))
        ),
        rows=[["KR", "1000"], ["JP", None]],
        notes=notes,
        knowledge_version=2,
        elapsed_ms={"intent": 10, "query": 20},
        tokens={"input": 100, "output": 10},
        scanned_bytes=1024,
        fallthrough=[Fallthrough(engine="ontop", kind="not_answerable", reason="매핑에 없음")],
        # A newer tree's field: a compiler's refusal, its code and values.
        refusal=Refusal(code="column.unknown", params={"table": "game.users", "column": "x"}),
        # What it read (answer.read): a release before it drops it on write-back.
        read=Read(
            knowledge_version=2,
            tables=[ReadTable(id="game.payments", label="결제")],
            joins=[ReadJoin(child="game.payments.user_id", parent="game.users.id", join="j")],
            rules=[
                ReadRule(how="excluded", table="game.payments", column="test", value="Y"),
                ReadRule(how="hidden"),
            ],
            periods=[ReadPeriod(table="game.payments", key="dt", start="2026-07-01", how="")],
            filters=[
                ReadFilter(
                    table="game.users",
                    column="country",
                    column_label="국가",
                    op="in",
                    values=["KR", "JP"],
                )
            ],
        ),
    )


def _plan_answered() -> Any:
    """One spec answered on the answer path, by the plan compiler (the only one): what it
    stored must be read back as it was stored."""
    from core.analysis.athena import QueryResult
    from core.query.answer import answer
    from core.query.engines import ReplayEngine
    from core.query.spec import Dimension, Measure, Period, QuerySpec

    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="game.payments.revenue", label="매출")],
        dimensions=[Dimension(table="game.users", label="국가", column="country")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    rows = QueryResult(
        columns=["d0", "d0_name", "m0"],
        rows=[["KR", "한국", "1000"], ["JP", "일본", None]],
        scanned_bytes=1024,
        types=("varchar", "varchar", "double"),
    )
    said = answer(
        "7월 국가별 매출",
        _snapshot(),
        client=None,
        model_id="rollback",
        run_sql=lambda *_: rows,
        today=date(2026, 9, 20),
        engine=ReplayEngine(spec),
    )
    if said.status != "answered":
        raise SystemExit(f"rollback-check: the plan did not answer its question ({said.message})")
    return said


def _write() -> dict[str, Any]:
    """Every kind of object this tree keeps, stored as its stores store it."""
    from adapters.persistence.analysis_store import DynamoAnalysisRepository
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.chat_store import DynamoChatRepository
    from adapters.persistence.document_store import DynamoDocumentRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.analysis.analysis_store import (
        AnalysisRun,
        TableResult,
        interpretation_key,
        relationships_key,
        save_profile,
    )
    from application.knowledge.change_store import new_change_set
    from application.knowledge.chat_store import (
        ChatAbout,
        ChatMessage,
        ChatProposal,
        KnowledgeChat,
        save_transcript,
    )
    from application.knowledge.knowledge_store import (
        discard_version,
        load_snapshot,
        publish_version,
    )
    from application.questions.evaluation import CaseResult, EngineResult, EvaluationReport

    # The reader runs in the deployed release's tree too, from before questions.py was
    # split: its names are read from wherever that tree keeps them.
    try:
        from application.questions.pins import Pins, TablePin
        from application.questions.question_runner import QuestionRunner
    except ModuleNotFoundError:
        from knoria_api.questions import (  # type: ignore[attr-defined,no-redef]
            Pins,
            QuestionRunner,
            TablePin,
        )
    from adapters.persistence.agent_store import DynamoTurnRepository
    from adapters.persistence.question_store import (
        DynamoConversationRepository,
        DynamoQuestionRepository,
    )
    from adapters.persistence.source_store import DynamoSourceRepository
    from adapters.persistence.verified_store import DynamoVerifiedRepository
    from application.projects.source_store import Source, catalog_key, save_catalog
    from application.questions.agent_models import (
        AgentTurn,
        ChoiceGround,
        ChoiceInput,
        ClarifyInput,
        DocumentPassage,
    )
    from application.questions.agent_steps import close, note_ready
    from application.questions.question_store import (
        AnsweredScope,
        Conversation,
        KnowledgeAdded,
        OntopRun,
        Question,
        QuestionProgress,
    )
    from application.questions.verified_store import VerifiedQuery
    from core.analysis.interpret import (
        ColumnMeaning,
        InterpretationResult,
        Issue,
        TableInterpretation,
    )

    # Likewise from before link.py was split.
    try:
        from core.analysis.link_axes import Axis
        from core.analysis.link_relationships import (
            Evidence,
            Measurement,
            Pair,
            Relationship,
        )
    except ModuleNotFoundError:
        from core.analysis.link import (  # type: ignore[attr-defined,no-redef]
            Axis,
            Evidence,
            Measurement,
            Pair,
            Relationship,
        )
    from core.analysis.json_text import AS_JSON, JsonField
    from core.analysis.profile import ColumnProfile, FieldProfile, TableProfile, ValueCount
    from core.documents.model import (
        Document,
        DocumentKnowledgeBasis,
        DocumentPublication,
        DocumentQuality,
    )
    from core.knowledge.edit import (
        Change,
        ColumnUpdate,
        FamilyPartitioned,
        FormSet,
        MetricUpdate,
        ProposalAccept,
        TermAdd,
        TermUpdate,
        recorded,
    )
    from core.knowledge.model import TermKnowledge
    from core.knowledge.steward import Check, Choice
    from core.knowledge.steward import Question as StewardQuestion
    from core.query.column_schema import ColumnRole, ColumnSchema, unknown_schema
    from core.query.notes import KO
    from core.sources.athena_glue import AthenaGlueConfig
    from core.sources.catalog import Catalog, Column, Table

    artifacts = S3ArtifactStore(BUCKET)
    knowledge = DynamoKnowledgeRepository(TABLE)

    base = _snapshot()
    first = publish_version(
        artifacts, knowledge, base, origin="analysis", applied="auto", replaces=None
    )
    edited = recorded(
        base.model_copy(update={"version": 2}),
        [
            ProposalAccept(metric="game.payments.revenue"),
            ColumnUpdate(table="game.payments", column="amount", label="결제 금액"),
            ColumnUpdate(table="game.payments", column="status", no_value_marker="?"),
            TermUpdate(term="주요 국가", synonyms=["핵심 국가"]),
            # A person's words in another language: kept in the edits, never replayed.
            FormSet(target="table", id="game.users", lang="en", label="Users"),
        ],
    )
    active = publish_version(
        artifacts, knowledge, edited, origin="edit", applied=USER, replaces=first.version
    )
    # Candidates beside the active version: one an operator discarded, one waiting.
    for number, word in ((3, "버림"), (4, "후보")):
        found = TermKnowledge(term=word, meaning=word, source="ops", added_by=USER, added_at=AT)
        publish_version(
            artifacts,
            knowledge,
            edited.model_copy(update={"version": number, "terms": [*edited.terms, found]}),
            origin=RUN,
            applied="automatic",
            replaces=active.version,
            candidate=True,
        )
    discard_version(knowledge, PROJECT, 3, by=USER, reason="조인 회귀")

    from adapters.persistence.repository import DynamoProjectRepository
    from application.projects.repository import Project

    # A project with its knowledge languages (a newer tree's attribute).
    DynamoProjectRepository(TABLE).create(
        Project(
            id=PROJECT,
            name="롤백",
            description="",
            created_at=AT,
            updated_at=AT,
            knowledge_languages=("ko", "en", "ja"),
        ),
        USER,
    )

    notes = _notes()
    # The conversation first: a question is written with the conversation holding it
    # (conversation-read), which must be there.
    DynamoConversationRepository(TABLE).put(
        Conversation(
            id=CONVERSATION,
            project_id=PROJECT,
            title="7월 매출",
            created_by=USER,
            created_at=AT,
            updated_at=AT,
        )
    )
    questions = DynamoQuestionRepository(TABLE, artifacts)
    agent = AgentTurn(
        id=AGENT_TURN,
        project_id=PROJECT,
        user=USER,
        request_id="rollback-agent-request",
        conversation_id=CONVERSATION,
        question="매출 정의와 결과를 함께 알려줘",
        model_id="global.anthropic.claude-sonnet-5-5",
        created_at=AT + timedelta(minutes=3),
        deadline=AT + timedelta(minutes=18),
        scope=AnsweredScope(),
        status="completed",
        finished_at=AT + timedelta(minutes=4),
        text="확인한 정의에 따른 결과입니다.",
        question_ids=[QUESTION],
        # The passages its answer cites, for its result card (agent_evidence).
        document_evidence=[
            DocumentPassage(
                document_id=DOCUMENT,
                document_name="매출 정의.md",
                section="정의",
                segment=0,
                last_modified="2026-09-20",
                text="매출은 결제 완료 금액의 합입니다.",
                source_url="https://docs.example.com/revenue",
                via="get_document_evidence",
            )
        ],
    )
    agent.advance("understand")
    agent.advance("query", "rollback-query", stage="queryspec", step="query")
    # What the person was told while it worked, and its result shown before its words
    # (agent_steps): the release before reads past both.
    note_ready(
        agent,
        "rollback-query",
        {"status": "answered", "question_id": QUESTION},
        AT + timedelta(minutes=3, seconds=40),
    )
    close(agent, agent.finished_at)
    agent = DynamoTurnRepository(TABLE).create(agent)
    questions.put(agent.display())
    choice = agent.model_copy(
        update={
            "id": AGENT_CHOICE,
            "request_id": "rollback-agent-choice",
            "created_at": AT + timedelta(minutes=3, seconds=30),
            "question_ids": [],
            "text": "어느 서비스 기준으로 확인할까요?",
            "clarification": ClarifyInput(
                kind="choice",
                term="서비스",
                question="어느 서비스 기준으로 확인할까요?",
                options=[
                    ChoiceInput(
                        label="알파", description="알파 서비스의 지표", ref="game.alpha.au"
                    ),
                    ChoiceInput(label="베타", description="베타 서비스의 지표", ref="game.beta.au"),
                ],
            ).clarification(),
            # What each option stands for, kept on the turn alone (agent_choices).
            "choices": [
                ChoiceGround(ref="game.alpha.au", kind="metric", table="game.alpha"),
                ChoiceGround(ref="game.beta.au", kind="metric", table="game.beta"),
            ],
            # A word an earlier answer to one of its term clarifications taught.
            "knowledge_added": KnowledgeAdded(
                term="AU", meaning="일간 활성 사용자 수", change_id="change-rollback"
            ),
        }
    )
    choice = DynamoTurnRepository(TABLE).create(choice)
    questions.put(choice.display())
    questions.put(
        Question(
            id=QUESTION,
            project_id=PROJECT,
            conversation_id=CONVERSATION,
            question="7월 가입자 중 주요 국가의 매출",
            asked_by=USER,
            asked_at=AT,
            agent_turn_id=AGENT_TURN,
            reference_day=agent.reference_day,
            status="answered",
            stage="queryspec",
            progress=[QuestionProgress(sequence=1, stage="queryspec", step="query")],
            finished_at=AT + timedelta(seconds=5),
            answer=_answer(notes),
            applied_answer=KnowledgeAdded(term="주요 국가", meaning="한국과 일본", version=2),
            remembered=[0],
            ontop=OntopRun(
                status="answered",
                sql="SELECT 1",
                columns=["국가", "매출"],
                column_types=["varchar", "decimal(38,2)"],
                column_schema=ColumnSchema(
                    columns=(ColumnRole(role="dimension"), ColumnRole(role="measure"))
                ),
                rows=[["KR", "1000"]],
                # Stored beside it, never served (answer_scope).
                compared_within=AnsweredScope(tables=["game.payments"]),
            ),
            answered_within=AnsweredScope(tables=["game.payments"]),
        )
    )
    questions.put(
        Question(
            id=LARGE_QUESTION,
            project_id=PROJECT,
            conversation_id=CONVERSATION,
            question="모든 유저의 일별 매출",
            asked_by=USER,
            asked_at=AT + timedelta(minutes=1),
            status="answered",
            answer=_answer(notes).model_copy(
                update={
                    "engine": "direct",
                    "columns": ["유저", "일", "매출", "게임", "채널"],
                    "column_types": ["varchar", "date", "bigint", "varchar", ""],
                    "column_schema": unknown_schema(5),
                    "rows": [
                        [f"user-{i:08d}", "2026-09-01", str(i * 1234567), "게임", None]
                        for i in range(LARGE_ROWS)
                    ],
                }
            ),
        )
    )
    planned = _plan_answered()
    from core.analysis.athena import QueryResult
    from core.query.answer import answer as query_answer
    from core.query.engines import ReplayEngine
    from core.query.spec import ColumnRef, Expression, Measure, QuerySpec

    root_spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="game.payments",
                aggregation="avg",
                label="Mean square root of amount",
                expression=Expression(
                    sqrt=Expression(column=ColumnRef(table="game.payments", column="amount"))
                ),
            )
        ],
    )
    rooted = query_answer(
        "Show the mean of the square root of each payment amount.",
        _snapshot(),
        client=None,
        model_id="rollback",
        today=AT.date(),
        engine=ReplayEngine(root_spec),
        run_sql=lambda *_: QueryResult(
            columns=["m0"], rows=[["3.0"]], scanned_bytes=100, types=("double",)
        ),
    )
    assert rooted.status == "answered" and "SQRT(" in rooted.sql.upper()
    questions.put(
        Question(
            id=ROOT_QUESTION,
            project_id=PROJECT,
            question=rooted.question,
            asked_by=USER,
            asked_at=AT + timedelta(minutes=3),
            status="answered",
            stage="queryspec",
            answer=rooted,
        )
    )
    questions.put(
        Question(
            id=PLAN_QUESTION,
            project_id=PROJECT,
            question=planned.question,
            asked_by=USER,
            asked_at=AT + timedelta(minutes=2),
            status="answered",
            stage="queryspec",
            finished_at=AT + timedelta(minutes=2, seconds=5),
            answer=planned,
        )
    )
    term = TermKnowledge(
        term="고래",
        meaning="월 100만원 이상 결제한 유저",
        source="chat",
        added_by=USER,
        added_at=AT,
    )
    changes: list[Change] = [
        MetricUpdate(metric="game.payments.payers", label="결제자 수", clear_divide_by=True),
        ColumnUpdate(table="game.payments", column="channel", declined_no_value_marker="-"),
        TermAdd(term=term),
        # Known to a newer tree only: marking a term as the default filter.
        TermUpdate(term="주요 국가", default_filter=False),
    ]
    # A newer tree's proposal for review (knoria_ops partitions --propose): a change set of
    # a kind the release before does not know, so its change sets fail to read.
    # Written only once KNORIA_FAMILY_PARTITIONS=1 (partitions.writes_enabled), after the
    # release a rollback goes to reads it: checked here as it is set.
    from core.knowledge.partitions import writes_enabled

    if writes_enabled():
        DynamoChangeRepository(TABLE).put(
            new_change_set(
                PROJECT,
                [FamilyPartitioned(members=_partitioned().members, measured=_partitioned())],
                title="합쳐 읽기 제안",
                author=USER,
                base_version=active.version,
                origin="ops",
            )
        )
    # A meaning a person links: written only once KNORIA_MEANING_WRITES=1
    # (meanings.writes_enabled), after the release a rollback goes to reads it.
    from core.knowledge.meanings import writes_enabled as meaning_writes

    if meaning_writes():
        from core.knowledge.edit import MeaningLink

        DynamoChangeRepository(TABLE).put(
            new_change_set(
                PROJECT,
                [
                    MeaningLink(
                        meaning=MEANING,
                        metrics=["game.payments.payers"],
                        evidence=["rollback check"],
                        decided_by=USER,
                        decided_at=AT,
                    )
                ],
                title="같은 의미 연결",
                author=USER,
                base_version=active.version,
            )
        )
    # A join a person adds, measured: written only once KNORIA_JOIN_WRITES=1
    # (human_joins.writes_enabled), after the release a rollback goes to reads it.
    from core.knowledge.human_joins import writes_enabled as join_writes

    if join_writes():
        from core.knowledge.edit import JoinAdd, JoinMeasured

        DynamoChangeRepository(TABLE).put(
            new_change_set(
                PROJECT,
                [
                    JoinAdd(
                        child_table="game.payments",
                        parent_table="game.daily_users",
                        pairs=[("user_id", "user_id")],
                        measured=JoinMeasured(
                            cardinality="N:1",
                            inner_safe=True,
                            coverage=0.98,
                            child_rows=100,
                            matched_rows=98,
                            measured_at=AT,
                        ),
                    )
                ],
                title="사람이 더한 조인",
                author=USER,
                base_version=active.version,
            )
        )
    change = new_change_set(
        PROJECT, changes, title="용어와 지표", author=USER, base_version=active.version
    )
    DynamoChangeRepository(TABLE).put(change)
    chat = KnowledgeChat(
        id=CHAT,
        project_id=PROJECT,
        started_by=USER,
        started_at=AT,
        updated_at=AT,
        title="고래 정의",
        about=ChatAbout(kind="question", id=QUESTION, title="7월 매출"),
        messages=[
            ChatMessage(role="user", text="고래를 정의해 줘", at=AT),
            ChatMessage(
                role="assistant",
                text="이렇게 정의할까요?",
                at=AT,
                checks=[
                    Check(label="월 결제액 분포", sql="SELECT 1", columns=["n"], rows=[["3", None]])
                ],
                proposal=ChatProposal(summary="고래 추가", changes=changes, change_id=change.id),
                questions=[
                    StewardQuestion(
                        question="기준 금액은?",
                        options=[Choice(label="100만원"), Choice(label="50만원")],
                    )
                ],
            ),
        ],
        knowledge_version=active.version,
    )
    DynamoChatRepository(TABLE).put(chat)
    save_transcript(
        artifacts,
        chat,
        [
            {"role": "user", "content": [{"text": "고래를 정의해 줘"}]},
            {"role": "assistant", "content": [{"toolUse": {"name": "measure", "input": {}}}]},
        ],
    )
    DynamoDocumentRepository(TABLE).put(
        Document(
            id=DOCUMENT,
            project_id=PROJECT,
            name="운영 정책.pdf",
            media_type="application/pdf",
            size=2048,
            # The original's version its upload completed with (a newer tree's field).
            file_version="3HL4kqtJlcpXroDTDmJ.rmSpXd3dIbrHY",
            uploaded_by=USER,
            uploaded_at=AT,
            status="analyzed",
            segments=2,
            analysis_version=1,
            summary="운영 정책",
            concepts={"game": 1},
            failed_batches={1: "Task timed out"},
            # A pinned content version, its quality and its semantic index; a note of its
            # reading beside the issues.
            quality=DocumentQuality(
                state="partial",
                segments=2,
                described=1,
                issues=["표"],
                notes=["이미지 1개는 함께 올라오지 않아 alt 텍스트만 반영했습니다."],
            ),
            content_version=1,
            processing_version=1,
            processing_started_at=AT,
            search_indexed=True,
            # Its chunks in the search collection: a release before drops it on
            # write-back, which is what makes this one load the document again.
            search_index="opensearch-1",
        )
    )
    # One failed while summarizing (a step inside resolve), its published analysis kept to
    # fall back to.
    DynamoDocumentRepository(TABLE).put(
        Document(
            id=FAILED_DOCUMENT,
            project_id=PROJECT,
            name="요금표.xlsx",
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            size=4096,
            uploaded_by=USER,
            uploaded_at=AT - timedelta(days=1),
            status="failed",
            stage="resolve",
            step="summarize",
            error="Task timed out",
            segments=1,
            analysis_version=1,
            content_version=1,
            processing_version=2,
            processing_started_at=AT,
            previous_publication=DocumentPublication(
                analysis_version=1, content_version=1, segments=1, summary="요금표"
            ),
        )
    )
    DynamoDocumentRepository(TABLE).put(
        Document(
            id=QUEUED_DOCUMENT,
            project_id=PROJECT,
            name="대기.md",
            media_type="text/markdown",
            size=128,
            uploaded_by=USER,
            uploaded_at=AT - timedelta(days=2),
            status="processing",
            stage="prepare",
            started_at=AT,
            processing_started_at=AT,
            processing_version=1,
            queue_ticket=4,
            knowledge_basis=DocumentKnowledgeBasis(version=1),
        )
    )
    _document_content(artifacts)
    _document_index(artifacts)
    _collection(artifacts)
    _web_source()
    _withdrawn_document()
    _deleted_conversations(artifacts)
    _remembered_rejection()
    DynamoVerifiedRepository(TABLE).put(
        VerifiedQuery(
            id=VERIFIED,
            project_id=PROJECT,
            question="7월 매출",
            sql="SELECT 1",
            tables=["game.payments"],
            engine="queryspec",
            question_id=QUESTION,
            confirmed_by=USER,
            confirmed_at=AT,
            knowledge_version=active.version,
        )
    )

    catalog = Catalog(
        captured_at=AT,
        databases=["game"],
        tables=[
            Table(
                database="game",
                name=t.name,
                columns=[Column(name=c.name, type=c.type) for c in t.columns],
            )
            for t in base.tables
        ],
    )
    key = catalog_key(PROJECT, SOURCE, AT)
    save_catalog(artifacts, key, catalog)
    DynamoSourceRepository(TABLE).put(
        Source(
            id=SOURCE,
            project_id=PROJECT,
            kind="athena_glue",
            name="game",
            # As a managed connection (way B) saves it: its reader role, its FEDERATED
            # catalog, the install's workgroup; an older release reads it as any external
            # JDBC source.
            config=AthenaGlueConfig(
                role_arn="arn:aws:iam::000000000000:role/knoria-apne2-conn-c0ffee12-reader",
                region="ap-northeast-2",
                catalog="knoria_apne2_c0ffee12",
                connection="jdbc",
                databases=["game"],
                workgroup="knoria-apne2-conn",
                output_location="s3://results/",
            ),
            created_at=AT,
            updated_at=AT,
        )
    )
    # Its record, an item of its own beside the sources (MANAGED_CONNECTION#): never listed
    # as a source by any release (the read-back's source list holds the sources alone).
    from adapters.persistence.managed_connections import DynamoManagedConnections
    from application.projects.managed_connections import ConnectedDatabase, ManagedConnection

    DynamoManagedConnections(TABLE).put(
        ManagedConnection(
            id="c0ffee1234567890",
            project_id=PROJECT,
            created_by=USER,
            engine="postgresql",
            db=ConnectedDatabase(
                kind="aurora",
                identifier="game",
                host="game.example",
                port=5432,
                database="game",
                vpc="vpc-0",
            ),
            subnet="subnet-0",
            availability_zone="ap-northeast-2a",
            status="ready",
            source_id=SOURCE,
        )
    )
    # Legacy CSVs must remain readable. New file records are written by this gate
    # only when the deployment enables their writer, so the reader-first release can
    # still roll back; enabling the writer requires a ref with the new reader.
    from application.projects.source_store import CsvConfig, CsvTable
    from core.sources.csv_files import CsvColumn, CsvTableSpec

    csv_source = Source(
        id=SOURCE + "-csv",
        project_id=PROJECT,
        kind="csv_upload",
        name="CSV compatibility",
        config=CsvConfig(
            glue_database="knoria_compat_csv",
            tables=[
                CsvTable(
                    table_name="rows",
                    upload_id="upload-compat-csv",
                    file_name="rows.csv",
                    spec=CsvTableSpec(
                        table_name="rows", columns=[CsvColumn(name="id", type="string")]
                    ),
                    encoding="utf-8",
                    delimiter=",",
                    status="ready",
                )
            ],
        ),
        created_at=AT,
        updated_at=AT,
    )
    DynamoSourceRepository(TABLE, manifest_writes=False).put(csv_source)
    source_checks = [{"id": csv_source.id, "kind": csv_source.kind}]
    external_csv = csv_source.model_copy(update={"id": csv_source.id + "-external"})
    DynamoSourceRepository(
        TABLE,
        artifacts=artifacts,
        artifact_bucket=BUCKET,
        manifest_writes=True,
    ).put(external_csv)
    source_checks.append({"id": external_csv.id, "kind": external_csv.kind})
    import io

    from application.projects.source_store import FileConfig
    from core.sources.json_files import JsonImport, prepare_json

    prepared = prepare_json(
        io.BytesIO(b'[{"id":"one","items":[1]}]'),
        "rows.json",
        "compat",
        lambda _key, _row: None,
    )
    manifest_key = f"projects/{PROJECT}/file-imports/compat.json"
    artifacts.put_json(manifest_key, prepared.model_dump_json())
    file_source = Source(
        id=SOURCE + "-files",
        project_id=PROJECT,
        kind="file_upload",
        name="File compatibility",
        config=FileConfig(
            format_version=1,
            glue_database="knoria_compat_files",
            import_id="compat",
            tables=[
                CsvTable(
                    table_name=t.spec.table_name,
                    upload_id="upload-compat-json",
                    file_name="rows.json",
                    spec=t.spec,
                    encoding="utf-8",
                    delimiter="",
                    status="ready",
                    json_input=JsonImport(
                        table_key=t.key,
                        revision=prepared.revision(),
                        manifest_key=manifest_key,
                        prepared_prefix=f"json-prepared/{PROJECT}/compat/",
                    ),
                )
                for t in prepared.tables
            ],
        ),
        created_at=AT,
        updated_at=AT,
    )
    DynamoSourceRepository(
        TABLE,
        artifacts=artifacts,
        artifact_bucket=BUCKET,
        manifest_writes=True,
    ).put(file_source)
    source_checks.append({"id": file_source.id, "kind": file_source.kind})
    run = AnalysisRun(
        id=RUN,
        project_id=PROJECT,
        source_id=SOURCE,
        catalog_key=key,
        status="succeeded",
        stage="publish",
        budget_bytes=10**12,
        table_count=len(catalog.tables),
        tables=[
            TableResult(database="game", table="payments", status="profiled", scanned_bytes=10)
        ],
        relationships={"join": 2},
        knowledge_version=active.version,
        started_at=AT,
        finished_at=AT,
        # A newer tree's field, dropped by one that does not know it.
        skipped_edits=["지표 game.payments.gone: 없는 지표"],
        candidate=True,
    )
    analyses = DynamoAnalysisRepository(TABLE, artifacts)
    analyses.put(run)
    from core.knowledge.definitions import PairRead

    analyses.put(
        run.model_copy(
            update={
                "id": LARGE_RUN,
                "definition_pairs": [
                    PairRead(
                        metrics=(f"game.payments.m{i}", f"game.users.m{i}"),
                        bound_bytes=10**9,
                        outcome="pair.unmeasurable",
                        reason="pair.no_shared_day " + "x" * 200,
                    )
                    for i in range(LARGE_PAIRS)
                ],
            }
        )
    )
    save_profile(
        artifacts,
        run,
        TableProfile(
            database="game",
            table="payments",
            status="profiled",
            partition_rows=5000,
            # Known to a newer tree only: the bytes of one partition, from metadata.
            partition_bytes=52_428_800,
            sample_percent=10.0,
            sample_rows=500,
            columns=[
                ColumnProfile(
                    name="user_id",
                    type="bigint",
                    non_null=500,
                    distinct=300,
                    values_complete=False,
                    values=[ValueCount(value="1", count=2), ValueCount(value="2", count=1)],
                ),
                # Known to a newer tree only: fields beyond keys and their profiles, kept
                # apart from those of keys only.
                ColumnProfile(
                    name="attrs",
                    type="string",
                    non_null=500,
                    distinct=480,
                    values_complete=False,
                    values=[],
                    json_fields=[
                        JsonField(path=["tier"], kind="text", seen=4),
                        JsonField(path=["point", 0], kind="number", seen=4),
                        JsonField(path=["via", AS_JSON, "app"], kind="text", seen=3),
                    ],
                    json_beyond_keys_read=True,
                ),
            ],
            json_field_profiles=[
                FieldProfile(
                    name=f"attrs.{field.name}",
                    type="varchar",
                    path=field.path,
                    non_null=4,
                    distinct=2,
                    values_complete=True,
                    values=[ValueCount(value="1", count=2), ValueCount(value="2", count=2)],
                )
                for field in (
                    JsonField(path=["tier"], kind="text", seen=4),
                    JsonField(path=["point", 0], kind="number", seen=4),
                )
            ],
            scanned_bytes=10,
            queries=2,
        ),
    )
    relationship = Relationship(
        child_table="game.payments",
        parent_table="game.users",
        pairs=[Pair(child="user_id", parent="user_id")],
        evidence=[
            Evidence(
                child="user_id", parent="user_id", shared=300, containment=0.98, sketch_level=0
            )
        ],
        status="join",
        cardinality="N:1",
        inner_safe=True,
        measurement=Measurement(
            child_rows=5000,
            parent_rows=1000,
            child_matched_rows=4900,
            parent_matched_rows=300,
            joined_rows=4900,
            max_parent_rows_per_child_key=1,
            max_child_rows_per_parent_key=40,
            child_null_key_rows=0,
            max_rows_per_parent_key=1,
            parent_duplicate_keys=0,
        ),
        why="",
    )
    # As Pipeline.link writes it.
    artifacts.put_json(
        relationships_key(run),
        json.dumps(
            {
                "relationships": [
                    relationship.model_dump(),
                    # One the engine turned away (verify.carry_unverified holds its join).
                    relationship.model_copy(
                        update={"status": "failed", "turned_away": True, "measurement": None}
                    ).model_dump(),
                ],
                "shared_axes": [
                    Axis(
                        table="game.payments",
                        column="channel",
                        other_table="game.users",
                        other_column="channel",
                        shared=2,
                        overlap=1.0,
                    ).model_dump()
                ],
                "widespread_values": {},
                "errors": [],
                "dictionary_rows": {},
            },
            ensure_ascii=False,
        ),
    )
    artifacts.put_json(
        interpretation_key(run, "game", "payments"),
        InterpretationResult(
            database="game",
            table="payments",
            status="interpreted",
            interpretation=TableInterpretation(
                description="결제",
                role="event",
                grain="결제 1건",
                grain_columns=["payment_id"],
                concepts=[],
                columns=[
                    ColumnMeaning(
                        column="status",
                        label="상태",
                        description="결제 상태",
                        role="code",
                        excludes_rows_when="test",
                        exclusion_scope="row",
                        exclusion_scope_reason="행마다 붙는 상태",
                    )
                ],
            ),
            issues=[Issue(where="amount", problem="단위를 모름")],
        ).model_dump_json(),
    )

    # An evaluation report as the worker keeps it, each case with its spec for a replay.
    answer = _answer(notes)
    case = CaseResult(
        id="revenue",
        question="7월 매출",
        tags=["join"],
        gold_by="customer",
        status="answered",
        match=True,
        sql="SELECT 1",
        spec=answer.spec,
        spec_hash="0123456789abcdef",
        gold_sql="SELECT 1",
        answer_digest="fedcba9876543210",
        gold_digest="fedcba9876543210",
        pins=Pins(
            today=date(2026, 9, 20),
            tables={
                "game.payments": TablePin(latest_partition={"dt": "2026-09-19"}),
                "game.daily_users": TablePin(newest_date="2026-09-19", too_large=None),
            },
        ),
        gold_rows=1,
        answer_rows=1,
        gold_sample=[["1"]],
        answer_sample=[["1"]],
        direct=EngineResult(status="answered", match=True, sql="SELECT 1", answer_rows=1),
        cascade_engine="queryspec",
        cascade_match=True,
        cascade_answered=True,
    )
    evaluation = f"projects/{PROJECT}/evaluations/20260920T090000-v{active.version:04d}.json"
    artifacts.put_json(
        evaluation,
        EvaluationReport(
            project_id=PROJECT,
            knowledge_version=active.version,
            started_at=AT,
            cases=[case],
            paths=["queryspec", "direct"],
        ).model_dump_json(),
    )

    # newest.json as with_newest keeps it, the measurement itself stubbed.
    runner = object.__new__(QuestionRunner)
    runner.artifacts = artifacts
    measured = {
        # An unpartitioned table's first day, measured with its newest (TimeSpine).
        "game.daily_users": {
            "date": "2026-09-19",
            "earliest_date": "2026-03-02",
            "scanned_bytes": 2048,
        },
        "game.payments": {
            "partition": {"dt": "2026-09-19"},
            "earliest": {"dt": "2026-03-01"},
            "scanned_bytes": 0,
        },
    }

    def measure(*args: Any) -> dict[str, Any]:
        if len(args) == 1:
            # A release before newest.json measured each table's newest day, once a version.
            return {t: m["date"] for t, m in measured.items() if "date" in m}
        return {t: measured.get(t, {}) for t in args[1]}

    with mock.patch.object(runner, "_measure_newest", measure):
        newest = runner.with_newest(PROJECT, load_snapshot(artifacts, active))
    newest_dates = {t.id: t.newest_date for t in newest.tables if t.newest_date}

    context_revision = _source_context(artifacts, key)
    identifiers = _identifier_fixture()
    from evaluation_case_rollback_fixture import write as write_cases
    from evaluation_improvement_rollback_fixture import write as write_improvements
    from project_graph_rollback_fixture import write as write_project_graph

    return {
        "reference_restore": _reference_restore_fixture(),
        "analysis_progress": _analysis_progress(),
        "evaluation_improvements": write_improvements(TABLE, artifacts, AT),
        "evaluation_cases": write_cases(TABLE, artifacts, AT),
        "project_graph": write_project_graph(TABLE, BUCKET, AT, artifacts),
        "expansion": _expansion_fixture(),
        "metric_readings": _metric_readings_fixture(),
        "document_definitions": _document_definition_fixture(),
        "identifiers": identifiers,
        "first_scoped": _first_scoped_fixture(),
        "source_checks": source_checks,
        "large_run": True,
        "context_revision": context_revision,
        "codes": sorted(KO),
        "notes": [n.text for n in notes],
        "note_codes": [n.code for n in notes],
        "newest": newest_dates,
        "evaluation": evaluation,
        "plan": {"columns": planned.columns, "note_codes": [n.code for n in planned.notes]},
    }


def _reference_restore_fixture() -> dict[str, Any]:
    """An old version with stale comparisons can still be restored without rewriting it."""
    import hashlib

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.knowledge_store import (
        load_snapshot,
        promote_version,
        publish_version,
    )
    from core.knowledge.model import DefinitionPair

    project = "project-reference-restore"
    artifacts = S3ArtifactStore(BUCKET)
    knowledge = DynamoKnowledgeRepository(TABLE)
    basis = _snapshot().model_copy(update={"project_id": project, "version": 1}, deep=True)
    old = publish_version(
        artifacts, knowledge, basis, origin="fixture", applied="approved", replaces=None
    )
    historical = load_snapshot(artifacts, old)
    historical.definition_pairs = [
        DefinitionPair(metrics=(historical.metrics[0].id, "removed-metric"), agree=False)
    ]
    # Seed a legacy artifact, as written before publication normalization existed.
    original = historical.model_dump_json()
    artifacts.put_json(old.snapshot_key, original)
    newer = basis.model_copy(update={"version": 2}, deep=True)
    newer.metrics[0].label += " revised"
    publish_version(artifacts, knowledge, newer, origin="fixture", applied="approved", replaces=1)
    restored = promote_version(
        artifacts, knowledge, project, 1, by=USER, reason="Restore a legacy comparison version"
    )
    assert restored.version > 2
    assert knowledge.pointer(project) == restored.version
    clean = load_snapshot(artifacts, restored)
    assert not clean.definition_pairs
    assert clean.metrics == historical.metrics
    assert artifacts.get_json(old.snapshot_key) == original
    return {
        "project": project,
        "old": old.version,
        "restored": restored.version,
        "original_sha256": hashlib.sha256(original.encode()).hexdigest(),
    }


def _analysis_progress() -> list[str]:
    """Every phase's step as a run's Reporter writes it (those it does not yet write left
    out: progress.UNWRITTEN), a query of each recorded: the phases written."""
    from adapters.persistence.analysis_progress import DynamoProgressRepository
    from application.analysis.progress import PHASES, UNWRITTEN, Reporter

    report = Reporter(DynamoProgressRepository(TABLE), PROJECT, RUN)
    for phase in PHASES:
        report.begin(phase)
        report.record(phase, "SELECT 1", "completed")
        report.finish(phase)
    return [p for p in PHASES if p not in UNWRITTEN]


def _expansion_fixture() -> dict[str, Any]:
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.expansion_store import DynamoExpansionRepository
    from application.knowledge.expansion_decisions import ExpansionDecisions
    from application.knowledge.expansion_models import ReviewedCandidate
    from application.knowledge.expansion_registry import ExpansionRegistry
    from application.knowledge.identifier_manifest import empty_snapshot
    from core.knowledge.edit import ConceptAdd

    project = PROJECT + "-expansion"
    registry = ExpansionRegistry(DynamoExpansionRepository(TABLE), S3ArtifactStore(BUCKET))
    candidate = registry.observe(
        project,
        ConceptAdd(name="customer", label="Customer", description="Account holder"),
        source_kind="person",
        source_id=USER,
        content_version="1",
        locator="definition",
        extractor="rollback",
        run_id="1",
        knowledge_version=0,
        review_basis="rollback-review-premise",
    )
    decision = ExpansionDecisions(registry).prepare(
        project,
        candidate.case_id,
        1,
        [ReviewedCandidate(id=candidate.id, semantic_revision=1, support_revision=1)],
        "adopt",
        "Prepared for review, not published",
        USER,
        "rollback",
        empty_snapshot(project),
        0,
    )
    return {
        "project": project,
        "changes": decision.changesets,
        "candidate": candidate.id,
        "review_basis": candidate.review_basis,
    }


def _metric_readings_fixture() -> dict[str, Any]:
    """An analysis's readings of its metrics, kept beside the knowledge
    (metric_readings): a run's rows written, its head recorded, the project's epoch."""
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.expansion_store import DynamoExpansionRepository
    from application.knowledge.metric_readings import EPOCH, MetricReadings, head_key, row_key
    from core.knowledge.model import MetricAnalysisObservation

    project = PROJECT + "-readings"
    artifacts = S3ArtifactStore(BUCKET)
    readings = MetricReadings(DynamoExpansionRepository(TABLE))
    locator = ("game", "payments", "revenue")
    key = readings.stage(
        artifacts,
        f"projects/{project}/analysis/{RUN}/metric-readings-v1.json",
        project,
        SOURCE,
        RUN,
        1,
        {
            locator: MetricAnalysisObservation(
                run_id=RUN,
                basis_key="published-computation",
                proposal_key="observed-computation",
                confirmations=[RUN],
            )
        },
        retried=False,
    )
    assert key is not None and readings.record(artifacts, key) == 0
    return {
        "project": project,
        "keys": [row_key(SOURCE, locator), head_key(SOURCE), EPOCH],
    }


def _document_definition_fixture() -> dict[str, Any]:
    """A document's definitions as they publish (document_definitions.register):
    one of a word a metric defines otherwise (its term candidate, its case classified a
    decision, the card's context with the definition beside its need), one of no metric's
    word (a source candidate, classified so), and two kept with what their reading leaves out:
    one read whole beside a remark, one read in part (partial)."""
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.expansion_store import DynamoExpansionRepository
    from application.knowledge.document_definitions import register
    from application.knowledge.expansion_registry import ExpansionRegistry
    from core.analysis.interpret import Filter
    from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
    from core.knowledge.forms import basis
    from core.knowledge.model import (
        ColumnKnowledge,
        KnowledgeSnapshot,
        MetricKnowledge,
        TableKnowledge,
        TextForm,
    )

    project = PROJECT + "-definitions"
    registry = ExpansionRegistry(DynamoExpansionRepository(TABLE), S3ArtifactStore(BUCKET))
    known = KnowledgeSnapshot(
        project_id=project,
        version=1,
        created_at=AT,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="shop.vendor",
                source_id=SOURCE,
                database="shop",
                name="vendor",
                columns=[
                    ColumnKnowledge(name="vendor_id", type="string"),
                    ColumnKnowledge(name="active_flag", type="string"),
                ],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[
            MetricKnowledge(
                id="shop.vendor.active_vendors",
                name="active_vendors",
                label="Active vendors",
                table="shop.vendor",
                aggregation="count_distinct",
                target_column="vendor_id",
                filters=[Filter(column="active_flag", op="=", value="Y")],
                time_column=None,
            )
        ],
    )
    said = [
        ("Active vendor", "A vendor with an approved purchase order in the last 90 days"),
        ("Approval band", "The amount range a role may approve"),
        # Read onto no structure: its comparison pending, kept apart (no card).
        ("Active vendors count", "Vendors the credit committee rated good this quarter"),
        ("Listed vendor", "A vendor whose active flag is Y, the ones buyers call first"),
        ("Trusted vendor", "A vendor whose active flag is Y and whom buyers trust"),
    ]
    document = Document(
        id="document-definitions",
        project_id=project,
        name="Purchasing policy.pdf",
        media_type="application/pdf",
        uploaded_by=USER,
        uploaded_at=AT,
        status="analyzed",
        analysis_version=1,
    )
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=document.id,
        version=1,
        created_at=AT,
        model="rollback",
        prompt_version="1",
        statements=[
            DocumentStatement(
                id=f"s{i}",
                kind="definition",
                term=term,
                text=text,
                evidence=Evidence(segment=i, quote=text, start=0, end=len(text)),
                # Its words prepared in another language: carried onto the
                # card's alternative and kept beside its candidate (DISPLAY_TEXT#).
                i18n={
                    "ja": TextForm(
                        label=f"{term} (ja)",
                        description=f"{text} (ja)",
                        origin="generated",
                        basis=basis(term, text, ()),
                    )
                },
            )
            for i, (term, text) in enumerate(said)
        ],
    )
    from application.knowledge.document_definitions import Comparer
    from core.knowledge.definition_structure import (
        DefinedCondition,
        LeftOut,
        RelatedRows,
        StructuredDefinition,
    )

    flagged = StructuredDefinition(
        mapped=True,
        table="shop.vendor",
        aggregation="count",
        conditions=[DefinedCondition(table="shop.vendor", column="active_flag", op="=", value="Y")],
        left_out=[LeftOut(words="the ones buyers call first", what="remark")],
    )
    trusted = LeftOut(words="whom buyers trust", what="condition")
    read_as = {
        # As the model reads the definition onto the catalog: a condition the metric lacks.
        "Active vendor": StructuredDefinition(
            mapped=True,
            table="shop.vendor",
            aggregation="count_distinct",
            column="vendor_id",
            related_rows=[RelatedRows(table="shop.vendor")],
        ),
        "Listed vendor": flagged,
        "Trusted vendor": flagged.model_copy(
            update={"mapped": False, "unmapped": [trusted.words], "left_out": [trusted]}
        ),
    }
    conflict, plain, waiting, whole, partly = register(
        registry,
        document,
        analysis,
        known,
        Comparer(structure=lambda _s, _t, word, _m: read_as.get(word)),
    )
    return {
        "project": project,
        "decision": [conflict, registry.candidate(project, conflict).case_id],
        "source": [plain, registry.candidate(project, plain).case_id],
        "pending": waiting,
        "read_whole": whole,
        "read_in_part": partly,
    }


def _identifier_fixture() -> dict[str, Any] | None:
    """The writer stage's real candidate, read by the separately deployed reader stage."""
    from core.knowledge.model import WRITE_SNAPSHOT_SCHEMA

    if WRITE_SNAPSHOT_SCHEMA < 3:
        return None
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.identifier_store import DynamoIdentifierRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.identifier_migration import IdentifierMigrations, ReferenceInventory
    from application.knowledge.knowledge_store import load_snapshot, publish_version
    from application.knowledge.reference_reviewing import cases_for_review
    from core.knowledge.model import (
        ColumnKnowledge,
        Concept,
        JoinKnowledge,
        KnowledgeSnapshot,
        TableKnowledge,
    )
    from core.knowledge.reference_reviews import ReferenceReview

    project = PROJECT + "-identifiers"
    artifacts = S3ArtifactStore(BUCKET)
    knowledge = DynamoKnowledgeRepository(TABLE)
    before = KnowledgeSnapshot(
        project_id=project,
        version=1,
        created_at=AT,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.users",
                source_id="source-ids",
                database="db",
                name="users",
                columns=[ColumnKnowledge(name="id", type="string", role="identifier")],
                key_columns=["id"],
                key_verified=True,
            )
        ],
        joins=[],
        code_domains=[],
        metrics=[],
        concepts=[Concept(name="customer", label="Customer", identifiers=["db.users.id"])],
    )
    before.tables.extend(
        [
            before.tables[0].model_copy(update={"id": "db.other_users", "name": "other_users"}),
            TableKnowledge(
                id="db.orders",
                source_id="source-ids",
                database="db",
                name="orders",
                columns=[ColumnKnowledge(name="customer_id", type="string")],
            ),
        ]
    )
    before.concepts[0].identifiers.append("db.other_users.id")
    before.joins = [
        JoinKnowledge(
            id=f"orders-{name}",
            child_table="db.orders",
            parent_table=f"db.{name}",
            pairs=[("customer_id", "id")],
            cardinality="N:1",
            inner_safe=True,
            parent_unique=True,
            coverage=1,
        )
        for name in ("users", "other_users")
    ]
    publish_version(artifacts, knowledge, before, origin="seed", applied="approved", replaces=None)
    service = IdentifierMigrations(
        artifacts,
        knowledge,
        DynamoIdentifierRepository(TABLE),
        lambda _project, _snapshot: ReferenceInventory(),
        lambda _project: {"source-ids": "Source"},
    )
    manifest, candidate = service.prepare(project, USER)
    [case] = cases_for_review(load_snapshot(artifacts, candidate))
    decision = service.identifiers.save_reference_review(
        project,
        ReferenceReview(
            concept=case.concept,
            table=case.table,
            source_id=case.source_id,
            columns=case.columns,
            basis=case.basis,
            outcome="unlinked",
            by=USER,
            reason="Reviewed: keep independent issuers apart",
            at=AT,
        ),
        0,
    )
    manifest, candidate = service.prepare(project, USER)
    from application.knowledge.identifier_verification import (
        BOUNDED_TABLE_PROBES,
        BenchmarkCase,
        TableProbe,
    )
    from core.analysis.athena import QueryFailed, QueryResult

    verification_key = ""
    if BOUNDED_TABLE_PROBES >= 6:
        cases = [
            BenchmarkCase(
                id=table.id,
                title=table.id,
                comparison="columns_and_rows",
                probe=TableProbe(
                    table=table.id,
                    source_id=table.source_id,
                    database=table.database,
                    name=table.name,
                    input_bytes=1,
                    inventory_digest="a" * 64,
                    checked_at=datetime.now(UTC),
                ),
            )
            for table in before.tables
        ]

        def existing_failure(*_args: Any) -> QueryResult:
            raise QueryFailed(
                "HIVE_BAD_DATA: Malformed ORC file. Cannot read SQL type 'varchar' "
                "from ORC stream '.id' of type LONG with attributes {} [s3://fixture/file]",
                billing_known=True,
            )

        report = service.verify(
            project, manifest.id, cases, USER, existing_failure, max_scan_bytes=100
        )
        assert report.passed and report.format == 2
        verification_key = report.key
    return {
        "project": project,
        "version": candidate.version,
        "table": manifest.table_map["db.users"],
        "manifest": manifest.key,
        "reference_review": decision.review.model_dump(mode="json"),
        "verification": verification_key,
    }


def _first_scoped_fixture() -> dict[str, Any] | None:
    """A new project's first analysis, written scoped from its first version (no
    migration, no manifest): what the release before reads of it."""
    try:
        from core.knowledge.identifiers import FIRST_VERSION_SCOPED
    except ImportError:
        return None  # A writer from before first versions were scoped.
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.identifier_store import DynamoIdentifierRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.identifier_source import registered_source
    from application.knowledge.knowledge_store import publish_version
    from core.knowledge.merge import replace_source
    from core.knowledge.model import (
        ColumnKnowledge,
        Concept,
        KnowledgeSnapshot,
        MetricKnowledge,
        TableKnowledge,
    )

    project = PROJECT + "-first-scoped"
    artifacts = S3ArtifactStore(BUCKET)
    knowledge = DynamoKnowledgeRepository(TABLE)
    # As the analysis builds it, in physical names: registered_source issues the ids.
    fresh = KnowledgeSnapshot(
        project_id=project,
        version=1,
        created_at=AT,
        analysis_runs=[RUN],
        tables=[
            TableKnowledge(
                id="db.users",
                source_id="source-first",
                database="db",
                name="users",
                columns=[ColumnKnowledge(name="id", type="string", role="identifier")],
                key_columns=["id"],
                key_verified=True,
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[Concept(name="customer", label="Customer", identifiers=["db.users.id"])],
        metrics=[
            MetricKnowledge(
                id="db.users.count",
                name="count",
                label="Customers",
                table="db.users",
                aggregation="count_distinct",
                target_column="id",
                time_column=None,
            )
        ],
    )
    scoped, held = registered_source(
        None, fresh, "source-first", "Source", DynamoIdentifierRepository(TABLE), frozenset()
    )
    first = replace_source(None, scoped, "source-first", held=held)
    version = publish_version(
        artifacts, knowledge, first, origin=RUN, applied="automatic", replaces=None
    )
    assert version.status == "published" and first.identifier_manifest == FIRST_VERSION_SCOPED
    return {
        "project": project,
        "version": version.version,
        "table": first.tables[0].id,
        "metric": first.metrics[0].id,
    }


def _document_content(artifacts: Any) -> None:
    """A document's segment and analysis as an Office reading keeps them: its cells, the
    vision's spans beside the native text, the region checks, and the document overview.
    The release before reads the compatibility keys (DocumentPipeline publishes there)."""
    from application.documents.document_store import save_analysis, save_segment
    from core.documents.model import (
        Box,
        DocumentAnalysis,
        DocumentCell,
        DocumentFinding,
        DocumentOverview,
        DocumentQuality,
        DocumentStatement,
        Evidence,
        GeneratedSpan,
        PageAnalysis,
        PageCheck,
        PreparedTexts,
        ReferencedImage,
        RegionTranscription,
        Segment,
    )
    from core.knowledge.forms import basis
    from core.knowledge.model import TextForm

    box = Box(left=0.1, top=0.1, width=0.5, height=0.2)
    native = "A1 매출\nB1 =SUM(B2:B3)"
    read = "[이미지의 글자 판독]\n7월 매출 12억"
    text = f"{native}\n\n{read}"
    save_segment(
        artifacts,
        PROJECT,
        DOCUMENT,
        Segment(
            index=0,
            kind="sheet",
            title="매출",
            text=text,
            source_text=native,
            origin="rendered",
            generated=[GeneratedSpan(start=len(native) + 2, end=len(text), box=box)],
            cells=[
                DocumentCell(address="A1", value="매출", start=0, end=5),
                DocumentCell(
                    address="B1",
                    formula="=SUM(B2:B3)",
                    cached_value="1200",
                    number_format="#,##0",
                    comment="억 단위",
                    start=6,
                    end=len(native),
                ),
            ],
            merged_ranges=["A1:A2"],
            issues=["차트의 시각적 배치는 렌더링이 필요합니다."],
            # A Markdown file's picture not uploaded with it, and what prepared its text:
            # kept on the same segment so one read covers both.
            referenced_images=[ReferencedImage(src="main.jpg", alt="매출 화면", start=0, end=5)],
            prepared_by="markdown-1",
            analysis=PageAnalysis(
                summary="7월 매출",
                status="partial",
                checks=[PageCheck(question="표 머리글은?", answer="매출", box=box, rotation=90)],
                transcriptions=[RegionTranscription(text="7월 매출 12억", box=box, uncertain=True)],
            ),
        ),
    )
    evidence = Evidence(segment=0, quote="매출", start=2, end=4, box=box, origin="rendered")
    save_analysis(
        artifacts,
        DocumentAnalysis(
            project_id=PROJECT,
            document_id=DOCUMENT,
            version=1,
            created_at=AT,
            model="rollback",
            prompt_version="rollback",
            summary="매출 집계표",
            statements=[
                DocumentStatement(
                    id="overview-0",
                    kind="fact",
                    text="매출을 집계한다",
                    evidence=evidence,
                    # Its words prepared in another language with the analysis
                    # (core.documents.texts).
                    i18n={
                        "en": TextForm(
                            description="Sales are totalled",
                            origin="generated",
                            basis=basis("", "매출을 집계한다", ()),
                        )
                    },
                )
            ],
            summary_i18n={
                "en": TextForm(
                    description="A sales tally",
                    origin="generated",
                    basis=basis("", "매출 집계표", ()),
                )
            },
            texts=PreparedTexts(base="ko", languages={"en": "ready", "ja": "preparing"}),
            overview=DocumentOverview(
                document_type="집계표",
                purpose="월 매출",
                topics=["매출"],
                findings=[DocumentFinding(text="매출을 집계한다", evidence=[evidence])],
                method="grounded",
                model="rollback",
                prompt_version="document-overview-2",
            ),
            quality=DocumentQuality(state="partial", segments=1, cells=2, notes=["이미지 1개는 …"]),
            content_version=1,
            search_indexed=True,
        ),
    )


def _embedding(text: str, _purpose: str) -> list[float]:
    """Both releases' stand-in for the model: what the index and its query are made of."""
    return [1.0, 0.0] if "매출" in text else [0.0, 1.0]


def _document_index(artifacts: Any) -> None:
    """The document's search index as this release writes it: its chunks in the search
    collection (here in memory) and its shard files and manifest."""
    from application.documents.document_search import DocumentSearch
    from application.documents.document_store import load_analysis, load_segment, save_segment
    from application.search.search_index import InMemorySearchIndex
    from core.documents.model import Document

    segment = load_segment(artifacts, PROJECT, DOCUMENT, 0)
    save_segment(artifacts, PROJECT, DOCUMENT, segment, 1)
    document = Document(
        id=DOCUMENT,
        project_id=PROJECT,
        name="운영 정책.pdf",
        media_type="application/pdf",
        uploaded_by=USER,
        uploaded_at=AT,
    )
    analysis = load_analysis(artifacts, PROJECT, DOCUMENT, 1)
    search = DocumentSearch(
        None,  # type: ignore[arg-type]  # indexing reads no record
        artifacts,
        _embedding,
        "rollback",
        InMemorySearchIndex(2).index(),
        2,
    )
    search.index(document, analysis, [segment])


def _withdrawn_document() -> None:
    """Deletion must remain deletion when the reader does not know withdrawal markers."""
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from application.documents.document_store import analysis_key, document_prefix, original_key
    from core.documents.model import Document

    document = Document(
        id=WITHDRAWN_DOCUMENT,
        project_id=PROJECT,
        name="withdrawn.md",
        media_type="text/markdown",
        uploaded_by=USER,
        uploaded_at=AT,
        status="analyzed",
        analysis_version=1,
        search_indexed=True,
        search_index="opensearch-1",
    )
    documents, files = DynamoDocumentRepository(TABLE), S3DocumentFiles(BUCKET)
    documents.put(document)
    files.write(original_key(document), b"withdrawn original", "text/markdown")
    files.put_json(analysis_key(PROJECT, document.id, 1), "{}")
    documents.withdraw(document)
    files.delete_prefix(document_prefix(PROJECT, document.id))
    assert documents.get(PROJECT, document.id) is None
    assert documents.withdrawn(PROJECT, document.id) is not None
    assert files.stat(original_key(document)) is None


def _deleted_conversations(artifacts: Any) -> None:
    """A conversation deleted as the API deletes one, and one stopped once hidden."""
    from adapters.persistence.agent_store import DynamoTurnRepository
    from adapters.persistence.conversation_deletion import DynamoConversationDeletions
    from adapters.persistence.evaluation_store import DynamoEvaluationRepository
    from adapters.persistence.project_deletion import S3Prefixes
    from adapters.persistence.question_store import (
        DynamoConversationRepository,
        DynamoQuestionRepository,
    )
    from adapters.persistence.repository import DynamoProjectRepository
    from adapters.persistence.verified_store import DynamoVerifiedRepository
    from application.projects.repository import Project
    from application.projects.source_store import CaptureSummary, Source, WarehouseCopyConfig
    from application.questions.agent_models import AgentTurn
    from application.questions.calculation_reuse import CalculationReuse
    from application.questions.conversation_deletion import (
        DeletedConversation,
        delete_conversation,
    )
    from application.questions.execution_trace import keep as keep_trace
    from application.questions.question_store import AnsweredScope, Conversation, Question
    from application.questions.verified_store import VerifiedQuery
    from core.analysis.athena import QueryResult
    from core.query.execution_trace import Trace

    projects = DynamoProjectRepository(TABLE)
    projects.create(
        Project(id=DELETING, name="삭제", description="", created_at=AT, updated_at=AT), DELETER
    )
    conversations = DynamoConversationRepository(TABLE)
    questions = DynamoQuestionRepository(TABLE, artifacts)
    turns = DynamoTurnRepository(TABLE)
    verified = DynamoVerifiedRepository(TABLE)
    deletions = DynamoConversationDeletions(TABLE, S3Prefixes(BUCKET).delete_prefix)
    made = {}
    for i, conversation_id in enumerate(
        (KEPT_CONVERSATION, DELETED_CONVERSATION, HIDDEN_CONVERSATION)
    ):
        made[conversation_id] = Conversation(
            id=conversation_id,
            project_id=DELETING,
            title=conversation_id,
            created_by=DELETER,
            created_at=AT + timedelta(minutes=i),
            updated_at=AT + timedelta(minutes=i),
        )
        conversations.put(made[conversation_id])
    for i, (question_id, conversation_id) in enumerate(
        (
            (DELETED_QUESTION, DELETED_CONVERSATION),
            (EXAMPLE_QUESTION, DELETED_CONVERSATION),
            (HIDDEN_QUESTION, HIDDEN_CONVERSATION),
            (KEPT_QUESTION, KEPT_CONVERSATION),
        )
    ):
        questions.put(
            Question(
                id=question_id,
                project_id=DELETING,
                conversation_id=conversation_id,
                question="7월 매출",
                asked_by=DELETER,
                asked_at=AT + timedelta(minutes=i),
                status="answered",
                answer=_answer([]),
            )
        )
        # Runtime writers, not hand-written fixture JSON. Old erasers must also remove
        # traces and calculation receipts under a deleted question's existing prefix.
        keep_trace(
            artifacts,
            Trace({"project_id": DELETING, "question_id": question_id}, id="rollback-trace"),
        )
        copied = Source(
            id="copy",
            project_id=DELETING,
            name="immutable",
            kind="warehouse_copy",
            created_at=AT,
            updated_at=AT,
            config=WarehouseCopyConfig(import_id="copy", glue_database="kcopy_rollback"),
            capture=CaptureSummary(captured_at=AT, table_count=1, catalog_key="immutable"),
        )

        def current_copy(copied: Source = copied) -> Source:
            return copied

        CalculationReuse(
            artifacts, DELETING, DELETER, question_id, "scope", "knowledge", lambda: True
        ).run("SELECT 1", current_copy, lambda: QueryResult(["n"], [["1"]], 0))
    turns.create(
        AgentTurn(
            id=DELETED_TURN,
            project_id=DELETING,
            user=DELETER,
            request_id="rollback-deleted-request",
            conversation_id=DELETED_CONVERSATION,
            question="7월 매출",
            model_id="global.anthropic.claude-sonnet-5-5",
            created_at=AT,
            deadline=AT + timedelta(minutes=15),
            scope=AnsweredScope(),
            status="completed",
            finished_at=AT + timedelta(minutes=1),
        )
    )
    verified.put(
        VerifiedQuery(
            id="verified-rollback-deleted",
            project_id=DELETING,
            question="7월 매출",
            sql="SELECT 1",
            tables=["game.payments"],
            engine="direct",
            question_id=EXAMPLE_QUESTION,
            confirmed_by=DELETER,
            confirmed_at=AT,
            knowledge_version=1,
        )
    )
    done = delete_conversation(
        projects,
        conversations,
        questions,
        turns,
        verified,
        DynamoEvaluationRepository(TABLE, artifacts),
        deletions,
        DELETING,
        DELETED_CONVERSATION,
        DELETER,
    )
    assert done.kept.questions == [EXAMPLE_QUESTION] and done.questions_deleted == 1
    deletions.hide(
        DeletedConversation(
            conversation=made[HIDDEN_CONVERSATION],
            question_ids=[HIDDEN_QUESTION],
            deleted_by=DELETER,
            deleted_at=AT,
        )
    )


def _remembered_rejection() -> None:
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.change_store import ReviewRejection, new_change_set

    knowledge, changes = DynamoKnowledgeRepository(TABLE), DynamoChangeRepository(TABLE)
    scope = f"document:{DOCUMENT}"
    change = new_change_set(
        PROJECT,
        [],
        title="Remembered document definition",
        author=USER,
        base_version=knowledge.pointer(PROJECT) or 0,
        origin=scope,
    ).model_copy(
        update={
            "id": REMEMBERED_CHANGE,
            "review_scope": scope,
            "review_key": "a" * 64,
            "review_sources": "b" * 64,
        }
    )
    changes.put(change)
    claim = changes.claim(PROJECT, change.id)
    decision = ReviewRejection(
        project_id=PROJECT,
        scope=scope,
        key=change.review_key,
        change_id=change.id,
        title=change.title,
        reason="Definition excluded explicitly",
        by=USER,
        at=AT,
        knowledge_version=knowledge.pointer(PROJECT) or 0,
        source_revision=knowledge.source_revision(PROJECT),
    )
    changes.put(
        change.model_copy(update={"status": "discarded", "rejection": decision}), claimed=claim
    )


def _collection(artifacts: Any) -> None:
    """A collection as an import publishes it: its head, its import in review, its plan,
    and one of its documents, which is kept under a record kind of its own
    (COLLECTION_DOCUMENT#) so that a release before lists none of them."""
    from adapters.persistence.document_collections import DynamoCollectionRepository
    from adapters.persistence.document_store import DynamoDocumentRepository
    from application.documents.collection_store import Collection, CollectionImport
    from application.documents.collections import prefix
    from core.documents.model import Document, DocumentSource

    records = DynamoCollectionRepository(TABLE)
    head = records.put(
        Collection(
            id=COLLECTION, project_id=PROJECT, name="지원 문서", created_at=AT, created_by=USER
        ),
        None,
    )
    imported = records.put_import(
        CollectionImport(
            id=COLLECTION_IMPORT,
            collection_id=COLLECTION,
            project_id=PROJECT,
            created_at=AT,
            created_by=USER,
            phase="review",
            started_at=AT,
            archive_version="3HL4kqtJlcpXroDTDmJ.rmSpXd3dIbrHY",
            archive_sha256="0" * 64,
            total=1,
            completed=1,
            cursor=1,
            attempt=1,
            run_token="token-rollback",
            finished_ids=[BUNDLE_DOCUMENT],
            warnings=["Referenced images are not fetched automatically."],
            origin="web",
            budget_usd=30.0,
            stopped="[job.budget_reached] stopped at its cap",
        ),
        None,
    )
    records.put(
        head.model_copy(
            update={
                "active_import": imported.id,
                "published_token": imported.run_token,
                "document_ids": [BUNDLE_DOCUMENT],
            }
        ),
        head.version,
    )
    source = DocumentSource(
        fingerprint="1" * 64,
        collection_id=COLLECTION,
        import_id=COLLECTION_IMPORT,
        path="guides/enrollment.md",
        inputs=["guides/enrollment.md"],
        title="등록 안내",
        document_type="document",
        metadata={"owner": "운영팀", "reviewed": "2026-01-02"},
        reading="B",
    )
    DynamoDocumentRepository(TABLE).put_new(
        Document(
            id=BUNDLE_DOCUMENT,
            project_id=PROJECT,
            name="enrollment.md",
            media_type="text/markdown",
            size=64,
            uploaded_by=USER,
            uploaded_at=AT,
            status="analyzed",
            segments=1,
            analysis_version=1,
            content_version=1,
            processing_version=1,
            search_indexed=True,
            search_index="opensearch-1",
            source=source,
        )
    )
    root = prefix(PROJECT, COLLECTION, COLLECTION_IMPORT)
    artifacts.put_json(
        root + "/manifest.json",
        json.dumps(
            {
                "units": [
                    {
                        "path": source.path,
                        "document_id": BUNDLE_DOCUMENT,
                        "sha256": "1" * 64,
                        "title": source.title,
                        "document_type": "document",
                        "metadata": source.metadata,
                        "change": "new",
                        "previous_id": "",
                    }
                ],
                "missing": [],
                "skipped": [{"path": "guides/old.zip", "reason": "archive"}],
                "warnings": [],
                "tables": [
                    {
                        "path": "records/events.csv",
                        "columns": ["Ref", "Hours"],
                        "rows": 2,
                        "sha256": "2" * 64,
                        "pages": 1,
                        "page_rows": 5000,
                        "prefix": root + "/tables/00001",
                        "grouping": {"rows": "2", "row_grouping": "Each row stands alone."},
                    }
                ],
                "files": [
                    {
                        "path": source.path,
                        "sha256": "1" * 64,
                        "bytes": 64,
                        "key": root + "/files/00000",
                        "version": None,
                    }
                ],
            },
            ensure_ascii=False,
        ),
    )


def _web_source() -> None:
    """A web source imported: its sections, caps and measurement, its collection's
    import (the collection fixture's)."""
    from adapters.persistence.import_spend import DynamoImportSpend
    from adapters.persistence.web_sources import DynamoWebSources
    from application.documents.web_store import Caps, WebSource

    # Its import's model spend, a record kind of its own (IMPORT_SPEND#).
    DynamoImportSpend(TABLE).add(PROJECT, COLLECTION_IMPORT, 12.5)
    DynamoWebSources(TABLE).put(
        WebSource(
            id=WEB_SOURCE,
            project_id=PROJECT,
            start_url="https://docs.example.com/guide/",
            created_at=AT,
            created_by=USER,
            phase="imported",
            run_token="token-web",
            sections=["admin"],
            caps=Caps(pages=100, tokens=1_000_000, usd=10),
            round=2,
            fetched=40,
            known=40,
            measured={"A": {"pages": 3, "calls": 4, "usd": 0.3}},
            measured_usd=0.3,
            measured_tokens=3000,
            collection_id=COLLECTION,
            import_id=COLLECTION_IMPORT,
        ),
        None,
    )


def _collection_read(repo: Any) -> str:
    """A release that knows collections reads this one's: its head, its import in review,
    its plan (generic metadata, tables by pages, files by key), and its document as a
    member."""
    from adapters.persistence.document_collections import DynamoCollectionReader
    from adapters.persistence.document_store import S3DocumentFiles
    from application.documents.collections import Collections

    service: Any = Collections(
        DynamoCollectionReader(TABLE),
        repo,
        S3DocumentFiles(BUCKET),
        cast(Any, None),
        None,
    )
    item = service.imported(PROJECT, COLLECTION_IMPORT)
    plan = service.manifest(item)
    [unit] = plan["units"]
    got = repo.get(PROJECT, BUNDLE_DOCUMENT)
    assert item.phase == "review" and unit["document_id"] == BUNDLE_DOCUMENT
    assert got is not None and got.status == "analyzed" and got.source is not None
    assert [d.id for d in service.visible(PROJECT) if d.source] == [BUNDLE_DOCUMENT]
    stored = _stored(f"COLLECTION_DOCUMENT#{BUNDLE_DOCUMENT}", "document")
    return f"read as a member; {len(plan['tables'])} table{_lost(stored, got)}"


CONTEXT_DRAFT = "context-rollback"


def _source_context(artifacts: Any, catalog: str) -> str:
    """A reviewed source-context draft as the service keeps it: its record, the bound body,
    how its collections were chosen (beside the body), and a confirmed revision."""
    from adapters.persistence.source_context_store import DynamoContextRepository
    from application.projects.source_context_objects import matches_key, revision_key
    from application.projects.source_context_store import ContextDraft
    from core.source_context.bind import bind_matched
    from core.source_context.model import (
        Citation,
        Claim,
        Collection,
        CollectionChoice,
        ContextMatches,
        Dataset,
        Material,
        MaterialInput,
        MaterialRef,
        PhysicalField,
        Revision,
        TableOrigin,
        digest,
    )

    ref = MaterialRef(document_id=DOCUMENT, purpose="schema", analysis_version=1, name="명세.xlsx")
    material = Material(
        ref=ref,
        collections=[Collection(id="payments", service="game", name="payments")],
        claims=[
            Claim(
                id="claim",
                collection="payments",
                path=["k:user_id"],
                declared_type="bigint",
                description="결제한 사용자",
                citation=Citation(document_id=DOCUMENT, segment=0, quote="결제", start=0, end=2),
            )
        ],
    )
    datasets = [
        Dataset(
            id=name,
            source_id=SOURCE,
            root_table=f"game.{name}",
            tables=[f"game.{name}"],
            file_name=name,
        )
        for name in ("game_payments", "users")
    ]
    origins = [
        TableOrigin(
            table=d.root_table,
            fields=[
                PhysicalField(
                    table=d.root_table, column="user_id", type="bigint", path=["k:user_id"]
                )
            ],
        )
        for d in datasets
    ]
    choices = [CollectionChoice(dataset="users", collection=None)]
    context, matched = bind_matched(SOURCE, catalog, [material], datasets, origins, choices)
    body = f"projects/{PROJECT}/source-context/drafts/{CONTEXT_DRAFT}/{context.digest()}.json"
    artifacts.put_json(body, context.model_dump_json())
    matches = ContextMatches(body_digest=body.rsplit("/", 1)[-1], choices=choices, datasets=matched)
    match = matches_key(PROJECT, CONTEXT_DRAFT, digest(matches.model_dump(mode="json")))
    artifacts.put_json(match, matches.model_dump_json())
    revision = digest({"draft": CONTEXT_DRAFT, "context": context.digest()})
    artifacts.put_json(
        revision_key(PROJECT, SOURCE, revision),
        Revision(
            id=revision,
            project_id=PROJECT,
            source_id=SOURCE,
            created_at=AT,
            created_by=USER,
            context=context,
        ).model_dump_json(),
    )
    DynamoContextRepository(TABLE).put(
        ContextDraft(
            id=CONTEXT_DRAFT,
            project_id=PROJECT,
            created_by=USER,
            created_at=AT,
            updated_at=AT,
            materials=[MaterialInput(document_id=DOCUMENT, purpose="schema")],
            material_refs=[ref],
            phase="confirmed",
            source_id=SOURCE,
            catalog_key=catalog,
            body_key=body,
            match_key=match,
            confirmed_revision=revision,
            confirmed_at=AT,
            confirmed_by=USER,
        ),
        None,
    )
    return revision


def _dump() -> dict[str, Any]:
    import boto3

    dynamo, s3 = boto3.client("dynamodb"), boto3.client("s3")
    items, query = [], {"TableName": TABLE}
    while True:
        page = dynamo.scan(**query)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    files = {
        o["Key"]: s3.get_object(Bucket=BUCKET, Key=o["Key"])["Body"].read().decode()
        for o in s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])
    }
    return {"items": items, "files": files}


# The reading side: the other tree's code, in a process of its own.


def _load(stored: dict[str, Any]) -> None:
    import boto3

    dynamo, s3 = boto3.client("dynamodb"), boto3.client("s3")
    for item in stored["items"]:
        dynamo.put_item(TableName=TABLE, Item=item)
    for key, body in stored["files"].items():
        s3.put_object(Bucket=BUCKET, Key=key, Body=body.encode())


def _paths(value: Any, at: str = "") -> set[str]:
    """Every field path a stored JSON value holds, list items as one."""
    if isinstance(value, dict):
        found = set()
        for key, item in value.items():
            found |= {f"{at}{key}"} | _paths(item, f"{at}{key}.")
        return found
    if isinstance(value, list):
        return set().union(*(_paths(item, at) for item in value))
    return set()


def _lost(stored: str, read: Any, *, beside: str = "") -> str:
    """What the release would drop writing `read` back: fields it did not read."""
    gone = _paths(json.loads(stored)) - _paths(json.loads(read.model_dump_json()))
    gone = {g for g in gone if not (beside and g.startswith(beside))}
    return f"; drops on write-back: {', '.join(sorted(gone))}" if gone else ""


def _item(project: str, sk: str) -> dict[str, Any]:
    import boto3

    found: dict[str, Any] = boto3.client("dynamodb").get_item(
        TableName=TABLE, Key={"PK": {"S": f"PROJECT#{project}"}, "SK": {"S": sk}}
    )["Item"]
    return found


def _absent(project: str, sk: str) -> bool:
    import boto3

    return "Item" not in boto3.client("dynamodb").get_item(
        TableName=TABLE, Key={"PK": {"S": f"PROJECT#{project}"}, "SK": {"S": sk}}
    )


def _stored(sk: str, attribute: str) -> str:
    import boto3

    item = boto3.client("dynamodb").get_item(
        TableName=TABLE, Key={"PK": {"S": f"PROJECT#{PROJECT}"}, "SK": {"S": sk}}
    )["Item"]
    value: str = item[attribute]["S"]
    return value


def _reads(written: dict[str, Any]) -> list[tuple[str, Callable[[], str]]]:
    """(object, read) pairs: each read as the release's stores and screens read it."""
    from adapters.persistence.analysis_store import DynamoAnalysisRepository
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.chat_store import DynamoChatRepository
    from adapters.persistence.document_store import DynamoDocumentRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.analysis.analysis_store import (
        interpretation_key,
        profile_key,
        relationships_key,
    )
    from application.knowledge.chat_store import load_transcript
    from application.knowledge.knowledge_store import load_snapshot

    try:  # the deployed release's tree, from before the split (see above)
        from application.questions.question_runner import QuestionRunner
    except ModuleNotFoundError:
        from knoria_api.questions import QuestionRunner  # type: ignore[attr-defined]
    from adapters.persistence.question_store import (
        DynamoConversationRepository,
        DynamoQuestionRepository,
    )
    from adapters.persistence.source_store import DynamoSourceRepository
    from adapters.persistence.verified_store import DynamoVerifiedRepository
    from application.projects.source_store import load_catalog
    from core.analysis.interpret import InterpretationResult

    try:  # the deployed release's tree, from before link.py was split (see above)
        from core.analysis.link_axes import Axis
        from core.analysis.link_relationships import Relationship
    except ModuleNotFoundError:
        from core.analysis.link import Axis, Relationship  # type: ignore[attr-defined]
    from core.analysis.profile import TableProfile
    from core.knowledge.edit import replay
    from core.query.notes import CODES

    artifacts = S3ArtifactStore(BUCKET)
    added = sorted(set(written["codes"]) - CODES)

    def questions() -> DynamoQuestionRepository:
        # A release before bodies moved to S3 reads the item alone.
        takes = inspect.signature(DynamoQuestionRepository).parameters
        return DynamoQuestionRepository(TABLE, *([artifacts] if "bodies" in takes else []))

    def analyses() -> DynamoAnalysisRepository:
        # A release before run records moved to S3 reads the item alone.
        takes = inspect.signature(DynamoAnalysisRepository).parameters
        return DynamoAnalysisRepository(TABLE, *([artifacts] if "bodies" in takes else []))

    def large_run() -> str:
        got = analyses().get(PROJECT, LARGE_RUN)
        assert got is not None and got.status == "succeeded"
        assert got.knowledge_version is not None
        return f"status and version read, {len(got.definition_pairs)} pairs"

    def question() -> str:
        repo = questions()
        got = repo.get(PROJECT, QUESTION)
        assert got is not None and got.answer is not None
        assert [q.id for q in repo.list(PROJECT, 50)] == [
            ROOT_QUESTION,
            AGENT_CHOICE,
            AGENT_TURN,
            PLAN_QUESTION,
            LARGE_QUESTION,
            QUESTION,
        ]
        assert [q.id for q in repo.in_conversation(PROJECT, CONVERSATION)] == [
            QUESTION,
            LARGE_QUESTION,
            AGENT_TURN,
            AGENT_CHOICE,
        ]
        # Written back and sent to the screen; a note read as its words keeps only them.
        lost = _lost(_stored(f"QUESTION#{QUESTION}", "question"), got, beside="answer.notes.")
        # And what of the item beside its body a write-back keeps (rev, its writes' count):
        # written by this release's put, as a question of a project of its own.
        back = got.model_copy(update={"project_id": f"{PROJECT}-back", "conversation_id": ""})
        repo.put(back)
        dropped = sorted(
            set(_item(PROJECT, f"QUESTION#{QUESTION}"))
            - set(_item(back.project_id, f"QUESTION#{QUESTION}"))
        )
        beside = f"; item attributes dropped on write-back: {', '.join(dropped)}" if dropped else ""
        return (
            f"{len(got.answer.notes)} notes; codes this release lacks: {len(added)}{lost}{beside}"
        )

    def large_question() -> str:
        got = questions().get(PROJECT, LARGE_QUESTION)
        assert got is not None and got.status == "answered" and got.answer is not None
        # All its rows where the body is read from S3; none where only the item is read.
        assert len(got.answer.rows) in {0, LARGE_ROWS}
        return f"{len(got.answer.rows)} of {LARGE_ROWS} rows"

    def agent_turn() -> str:
        # No import of the new turn model: the prior release reads its ordinary Question
        # projection and result IDs, and writing that projection never erases checkpoints.
        repo = questions()
        got = repo.get(PROJECT, AGENT_TURN)
        assert got is not None and got.status == "chat" and got.answer is not None
        assert got.answer.message == "확인한 정의에 따른 결과입니다."
        assert got.parts == [QUESTION] and repo.get(PROJECT, got.parts[0]) is not None
        checkpoint = _item(PROJECT, f"AGENTTURN#{AGENT_TURN}")
        repo.put(got)
        assert _item(PROJECT, f"AGENTTURN#{AGENT_TURN}") == checkpoint
        choice = repo.get(PROJECT, AGENT_CHOICE)
        assert choice is not None and choice.status == "needs_clarification"
        assert choice.answer is not None and choice.answer.clarification is not None
        assert [option.label for option in choice.answer.clarification.options] == ["알파", "베타"]
        assert choice.knowledge_added is not None and choice.knowledge_added.term == "AU"
        return (
            "turn text, choices, a taught word and result reference read; "
            "private checkpoint preserved"
        )

    def plan_answered() -> str:
        got = questions().get(PROJECT, PLAN_QUESTION)
        assert got is not None and got.status == "answered" and got.answer is not None
        plan = written["plan"]
        assert got.answer.columns == plan["columns"]
        unknown = sorted(set(plan["note_codes"]) - CODES)
        # A code this release lacks is read as its stored words (Note's "text" fallback).
        read_as = ["text" if code in unknown else code for code in plan["note_codes"]]
        assert [n.code for n in got.answer.notes] in (plan["note_codes"], read_as)
        lost = _lost(_stored(f"QUESTION#{PLAN_QUESTION}", "question"), got, beside="answer.notes.")
        return (
            f"{len(got.answer.columns)} columns, {len(plan['note_codes'])} notes as stored"
            + (f"; codes this release lacks: {', '.join(unknown)}" if unknown else "")
            + lost
        )

    def square_root_question() -> str:
        from core.query.plan import compile_plan

        repo = questions()
        got = repo.get(PROJECT, ROOT_QUESTION)
        assert got is not None and got.answer is not None and got.answer.spec is not None
        assert got.answer.rows == [["3.0"]] and "SQRT(" in got.answer.sql.upper()
        spec = got.answer.spec
        assert "SQRT(" in compile_plan(_snapshot(), spec, today_is=AT.date()).sql.upper()
        copy = got.model_copy(update={"project_id": f"{PROJECT}-back", "conversation_id": ""})
        repo.put(copy)
        again = repo.get(copy.project_id, copy.id)
        assert again and again.answer and again.answer.spec == spec
        return "native operation, stored rows and executable spec preserved on write-back"

    def note_words() -> str:
        got = questions().get(PROJECT, QUESTION)
        assert got is not None and got.answer is not None
        said = [n.text for n in got.answer.notes]
        assert len(said) == len(written["notes"])
        differ = sorted(
            {
                code
                for code, ours, theirs in zip(
                    written["note_codes"], written["notes"], said, strict=True
                )
                if ours != theirs
            }
        )
        as_text = sum(
            n.code == "text" and c != "text"
            for n, c in zip(got.answer.notes, written["note_codes"], strict=True)
        )
        return (
            f"{len(said) - len(differ)}/{len(said)} say the same words; {as_text} read as text"
            + (f"; own words for {', '.join(differ)}" if differ else "")
        )

    def conversation() -> str:
        repo = DynamoConversationRepository(TABLE)
        assert repo.get(PROJECT, CONVERSATION) is not None
        assert [c.id for c in repo.of_user(PROJECT, USER)] == [CONVERSATION]
        return ""

    def deleted_conversation() -> str:
        import boto3

        repo = DynamoConversationRepository(TABLE)
        listed = [c.id for c in repo.of_user(DELETING, DELETER)]
        assert listed == [KEPT_CONVERSATION], f"a deleted conversation is listed: {listed}"
        for gone in (DELETED_CONVERSATION, HIDDEN_CONVERSATION):
            assert repo.get(DELETING, gone) is None, f"deleted {gone} is readable"
        held = questions()
        assert held.get(DELETING, DELETED_QUESTION) is None
        assert held.in_conversation(DELETING, DELETED_CONVERSATION) == []
        assert held.in_conversation(DELETING, HIDDEN_CONVERSATION) == []
        example = held.get(DELETING, EXAMPLE_QUESTION)
        assert example is not None and example.conversation_id == ""
        # Every question still there reads, the hidden one's not yet purged too.
        there = sorted(q.id for q in held.list(DELETING, 50))
        assert there == [EXAMPLE_QUESTION, HIDDEN_QUESTION, KEPT_QUESTION], there
        assert [v.question_id for v in DynamoVerifiedRepository(TABLE).list(DELETING)] == [
            EXAMPLE_QUESTION
        ]
        assert _absent(DELETING, f"AGENTTURN#{DELETED_TURN}")
        from adapters.persistence.conversation_deletion import DynamoConversationDeletions
        from adapters.persistence.project_deletion import S3Prefixes

        old_eraser = DynamoConversationDeletions(TABLE, S3Prefixes(BUCKET).delete_prefix)
        tombstone = old_eraser.deleted(DELETING, HIDDEN_CONVERSATION)
        assert tombstone is not None
        old_eraser.drop_question(DELETING, HIDDEN_QUESTION, HIDDEN_CONVERSATION)
        old_eraser.finish(tombstone)
        for erased in (DELETED_QUESTION, HIDDEN_QUESTION):
            files = boto3.client("s3").list_objects_v2(
                Bucket=BUCKET, Prefix=f"projects/{DELETING}/questions/{erased}/"
            )
            assert not files.get("Contents"), "question execution artifacts survived deletion"
        return "old reader preserves questions; old eraser removes execution artifacts too"

    def steward_chat() -> str:
        repo = DynamoChatRepository(TABLE)
        chat = repo.get(PROJECT, CHAT)
        assert chat is not None and [c.id for c in repo.list(PROJECT, USER)] == [CHAT]
        return f"transcript {len(load_transcript(artifacts, chat))} turns"

    def change_set() -> str:
        repo = DynamoChangeRepository(TABLE)
        # A release's history, as it reads it: paged since pending-index, whole before.
        paged = getattr(repo, "history", None)
        got = paged(PROJECT, 50)[0] if paged else repo.list(PROJECT)  # type: ignore[attr-defined]
        # Two, and one more for each kind written only once its reader is the rollback
        # target (family partitions, meaning links): set as the writing tree had it.
        gated = sum(os.environ.get(k) == "1" for k in GATED_WRITES)
        assert len(got) == 2 + gated and repo.get(PROJECT, got[0].id) is not None
        current = next(c for c in got if c.id != REMEMBERED_CHANGE and c.title not in GATED_TITLES)
        # What of the item beside its body a write-back keeps (a pending set's GSI1
        # entry): written by this release's put, as a change of a project of its own.
        back = current.model_copy(update={"project_id": f"{PROJECT}-back"})
        repo.put(back)
        sk = f"CHANGE#{back.id}"
        dropped = sorted(set(_item(PROJECT, sk)) - set(_item(back.project_id, sk)))
        beside = f"; item attributes dropped on write-back: {', '.join(dropped)}" if dropped else ""
        return f"{len(current.changes)} changes{beside}"

    def remembered_rejection() -> str:
        import hashlib

        repo = DynamoChangeRepository(TABLE)
        found = repo.get(PROJECT, REMEMBERED_CHANGE)
        assert found is not None and found.status == "discarded"
        assert REMEMBERED_CHANGE not in {c.id for c in repo.pending(PROJECT)}
        scope = f"document:{DOCUMENT}"
        key = "REVIEW_REJECTION#" + hashlib.sha256(scope.encode()).hexdigest() + "#" + "a" * 64
        decision = json.loads(_stored(key, "rejection"))
        assert decision["reason"] == "Definition excluded explicitly" and decision["active"]
        return "discarded history is readable; separate exclusion memory remains"

    def document() -> str:
        repo = DynamoDocumentRepository(TABLE)
        got = repo.get(PROJECT, DOCUMENT)
        # A release that knows collections lists their documents beside, unless asked not.
        alone = "standalone" in inspect.signature(repo.list).parameters
        listed = repo.list(PROJECT, standalone=True) if alone else repo.list(PROJECT)
        assert got is not None and [d.id for d in listed] == [
            DOCUMENT,
            FAILED_DOCUMENT,
            QUEUED_DOCUMENT,
        ]
        return _lost(_stored(f"DOCUMENT#{DOCUMENT}", "document"), got, beside="extracted")[2:]

    def queued_document() -> str:
        # The release before reads one waiting its turn as processing (its ticket not
        # known to it): shown working, past its own deadline read as failed.
        got = DynamoDocumentRepository(TABLE).get(PROJECT, QUEUED_DOCUMENT)
        assert got is not None and got.status == "processing"
        stored = _stored(f"DOCUMENT#{QUEUED_DOCUMENT}", "document")
        return f"processing{_lost(stored, got, beside='extracted')}"

    def withdrawn_document() -> str:
        import boto3

        from adapters.persistence.document_store import S3DocumentFiles
        from application.documents.document_search import DocumentSearch
        from application.documents.document_store import document_prefix

        repo = DynamoDocumentRepository(TABLE)
        assert repo.get(PROJECT, WITHDRAWN_DOCUMENT) is None, "deleted document is readable"
        assert WITHDRAWN_DOCUMENT not in {d.id for d in repo.list(PROJECT)}, (
            "deleted document is listed"
        )
        files = S3DocumentFiles(BUCKET)
        args: dict[str, Any] = {
            "documents": repo,
            "files": files,
            "embed": lambda *_: [1.0],
            "model": "rollback",
        }
        takes = inspect.signature(DocumentSearch).parameters
        if "vectors" in takes:
            args["vectors"] = None
        if "index_records" in takes:
            args["index_records"] = None
        search = DocumentSearch(**args)
        try:
            search.search(PROJECT, "withdrawn", document_id=WITHDRAWN_DOCUMENT)
        except LookupError:
            pass
        else:
            raise AssertionError("deleted document is searchable")
        assert (
            not boto3.client("s3")
            .list_objects_v2(
                Bucket=BUCKET, Prefix=document_prefix(PROJECT, WITHDRAWN_DOCUMENT) + "/"
            )
            .get("Contents")
        )
        return "absent from old detail, list and search; original and analysis purged"

    def failed_document() -> str:
        got = DynamoDocumentRepository(TABLE).get(PROJECT, FAILED_DOCUMENT)
        assert got is not None and got.status == "failed"
        stored = _stored(f"DOCUMENT#{FAILED_DOCUMENT}", "document")
        return f"stage {got.stage}{_lost(stored, got, beside='extracted')}"

    def document_content() -> str:
        from application.documents.document_store import (
            analysis_key,
            load_analysis,
            load_segment,
            segment_key,
        )

        segment = load_segment(artifacts, PROJECT, DOCUMENT, 0)
        analysis = load_analysis(artifacts, PROJECT, DOCUMENT, 1)
        lost = _lost(artifacts.get_json(segment_key(PROJECT, DOCUMENT, 0)), segment)
        lost += _lost(artifacts.get_json(analysis_key(PROJECT, DOCUMENT, 1)), analysis)
        return f"{len(segment.text)} chars, {len(analysis.statements)} statements{lost}"

    def document_index() -> str:
        try:
            from application.documents.document_search import DocumentSearch
        except ModuleNotFoundError:
            return "not read (no semantic search in this release)"
        takes = inspect.signature(DocumentSearch).parameters
        # A release since the vector index reads its index, not these shards.
        if "vectors" in takes:
            return "not read (this release searches the vector index)"
        if "index_records" in takes:
            return "not read (this release searches the search collection)"
        older: Any = DocumentSearch  # the release before's signature, not this one's
        search = older(
            documents=DynamoDocumentRepository(TABLE),
            files=artifacts,
            embed=_embedding,
            model="rollback",
            dimensions=2,
        )
        found = search.search(PROJECT, "매출")
        [hit] = found["matches"]
        assert hit["document_id"] == DOCUMENT and hit["analysis_version"] == 1
        # The one that failed mid-summary has nothing to search: said unavailable.
        assert hit["evidence"]["quote"] and DOCUMENT not in found["unavailable_documents"]
        return f"searched its shards: {hit['evidence']['quote'][:12]!r}"

    def collection() -> str:
        repo = DynamoDocumentRepository(TABLE)
        known = importlib.util.find_spec("application.documents.collections") is not None
        if known:
            return _collection_read(repo)
        # The release before knows no collection: its documents' list and lookups (the
        # screens, search, answers' evidence, the steward) never meet one of its documents,
        # and its change feed passes the new record kinds by, or maps them as this one does.
        assert BUNDLE_DOCUMENT not in [d.id for d in repo.list(PROJECT)]
        assert repo.get(PROJECT, BUNDLE_DOCUMENT) is None
        try:
            from adapters.persistence.realtime_events import changed
        except ModuleNotFoundError:
            return "hidden (no change feed in this release)"
        kinds = []
        for sk in (
            f"DOC_COLLECTION#{COLLECTION}",
            f"DOC_IMPORT#{COLLECTION_IMPORT}",
            f"COLLECTION_DOCUMENT#{BUNDLE_DOCUMENT}",
        ):
            stored_item = {k: v["S"] for k, v in _item(PROJECT, sk).items() if "S" in v}
            change = changed("event", stored_item)
            kinds.append(change.kind if change else "-")
        return f"hidden from its documents; change feed: {', '.join(kinds)}"

    def web_source() -> str:
        try:
            known = importlib.util.find_spec("application.documents.web_store") is not None
        except ModuleNotFoundError:
            known = False
        if known:
            from adapters.persistence.web_sources import DynamoWebSources

            found = DynamoWebSources(TABLE).get(PROJECT, WEB_SOURCE)
            assert found is not None and found.phase == "imported"
            assert found.import_id == COLLECTION_IMPORT and found.caps.pages == 100
            return "read"
        # The release before knows no web source: its record is a kind it never lists,
        # and its change feed passes it by.
        try:
            from adapters.persistence.realtime_events import changed
        except ModuleNotFoundError:
            return "hidden (no change feed in this release)"
        stored_item = {
            k: v["S"] for k, v in _item(PROJECT, f"WEB_SOURCE#{WEB_SOURCE}").items() if "S" in v
        }
        change = changed("event", stored_item)
        return f"unknown to it; change feed: {change.kind if change else '-'}"

    def verified_query() -> str:
        repo = DynamoVerifiedRepository(TABLE)
        assert repo.get(PROJECT, VERIFIED) is not None
        assert [v.id for v in repo.list(PROJECT)] == [VERIFIED]
        return ""

    def knowledge_version() -> str:
        repo = DynamoKnowledgeRepository(TABLE)
        active = repo.active(PROJECT)
        assert active is not None
        lost = _lost(_stored(f"KNOWLEDGE#v{active.version:06d}", "knowledge"), active)
        return f"active v{active.version}, {len(repo.list(PROJECT))} versions{lost}"

    def candidates() -> str:
        repo = DynamoKnowledgeRepository(TABLE)
        active = repo.active(PROJECT)
        assert active is not None and active.version == 2, "a candidate became active"
        waiting = [v for v in repo.list(PROJECT) if v.version > active.version]
        assert sorted(v.version for v in waiting) == [3, 4]
        for version in waiting:
            load_snapshot(artifacts, version)
        lost = _lost(_stored("KNOWLEDGE#v000004", "knowledge"), waiting[-1])
        return f"{len(waiting)} beside the active v{active.version}, their snapshots read{lost}"

    def evaluation_report() -> str:
        from application.questions.evaluation import EvaluationReport

        stored = artifacts.get_json(written["evaluation"])
        got = EvaluationReport.model_validate_json(stored)
        assert got.cases[0].spec is not None
        return f"{len(got.cases)} case, its spec read" + _lost(stored, got)

    def snapshot() -> str:
        active = DynamoKnowledgeRepository(TABLE).active(PROJECT)
        assert active is not None
        got = load_snapshot(artifacts, active)
        # A re-analysis replays people's edits over what it measured.
        _, skipped = replay(got)
        said = f"{len(got.edits)} edits replayed" + (f", skipped: {skipped}" if skipped else "")
        return said + _lost(artifacts.get_json(active.snapshot_key), got)

    def project() -> str:
        from adapters.persistence.repository import DynamoProjectRepository

        repo = DynamoProjectRepository(TABLE)
        got = repo.get(PROJECT)
        assert got is not None and [p.id for p, _ in repo.list_for(USER)] == [PROJECT]
        # A rename by this release keeps what it does not know of the record.
        repo.rename(PROJECT, "롤백 2", "", AT)
        kept = _item(PROJECT, "META").get("knowledge_languages")
        assert kept, "a rename dropped the project's knowledge languages"
        return "renamed, its knowledge languages kept"

    def source() -> str:
        repo = DynamoSourceRepository(TABLE, artifact_bucket=BUCKET, manifest_writes=False)
        got = repo.get(PROJECT, SOURCE)
        checks = written.get("source_checks", [])
        assert got is not None
        assert {s.id for s in repo.list(PROJECT)} == {SOURCE, *(c["id"] for c in checks)}
        for check in checks:
            added = repo.get(PROJECT, check["id"])
            assert added is not None and added.kind == check["kind"]
            from application.projects.source_store import CsvConfig

            assert isinstance(added.config, CsvConfig) and added.config.tables
            if check["kind"] == "file_upload":
                from core.sources.json_files import JsonManifest

                selection = added.config.tables[0].json_input
                assert selection is not None
                manifest = JsonManifest.model_validate_json(
                    artifacts.get_json(selection.manifest_key)
                )
                assert manifest.revision() == selection.revision
                assert selection.table_key in {table.key for table in manifest.tables}
        return ""

    def project_graph() -> str:
        from project_graph_rollback_fixture import read as read_project_graph

        return read_project_graph(TABLE, artifacts, written["project_graph"])

    def source_context() -> str:
        if "context_revision" not in written:
            return "not stored by this release"
        from adapters.persistence.source_context_store import DynamoContextRepository
        from application.projects.source_context_objects import read_revision
        from core.source_context.model import BoundContext

        draft = DynamoContextRepository(TABLE).get(PROJECT, "context-rollback")
        assert draft is not None and draft.confirmed_revision == written["context_revision"]
        body = BoundContext.model_validate_json(artifacts.get_json(draft.body_key))
        revision = read_revision(artifacts, PROJECT, SOURCE, draft.confirmed_revision)
        assert revision.context == body
        bound = [d.root_table for d in body.datasets if d.collection_id]
        return f"bound {bound}" + _lost(
            _stored("SOURCE_CONTEXT_DRAFT#context-rollback", "body"), draft
        )

    def catalog() -> str:
        run = analyses().get(PROJECT, RUN)
        assert run is not None
        return f"{len(load_catalog(artifacts, run.catalog_key).tables)} tables"

    def analysis_run() -> str:
        run = analyses().get(PROJECT, RUN)
        assert run is not None
        return _lost(_stored(f"ANALYSIS#{RUN}", "run"), run).removeprefix("; ")

    def table_profile() -> str:
        run = analyses().get(PROJECT, RUN)
        assert run is not None
        TableProfile.model_validate_json(artifacts.get_json(profile_key(run, "game", "payments")))
        return ""

    def relationships() -> str:
        run = analyses().get(PROJECT, RUN)
        assert run is not None
        linked = json.loads(artifacts.get_json(relationships_key(run)))
        found = [Relationship.model_validate(r) for r in linked["relationships"]]
        [Axis.model_validate(a) for a in linked.get("shared_axes", [])]
        lost = _lost(json.dumps(linked["relationships"][0]), found[0])
        return f"{len(found)} relationships{lost}"

    def analysis_progress() -> str:
        from adapters.persistence.analysis_progress import DynamoProgressRepository

        steps = DynamoProgressRepository(TABLE).steps(PROJECT, RUN)
        read = [s.phase for s in steps]
        missing = sorted(set(written["analysis_progress"]) - set(read))
        assert not missing, f"steps not read: {missing}"
        return f"{len(read)} steps"

    def interpretation() -> str:
        run = analyses().get(PROJECT, RUN)
        assert run is not None
        key = interpretation_key(run, "game", "payments")
        InterpretationResult.model_validate_json(artifacts.get_json(key))
        return ""

    def newest() -> str:
        active = DynamoKnowledgeRepository(TABLE).active(PROJECT)
        assert active is not None
        runner = object.__new__(QuestionRunner)
        runner.artifacts = artifacts
        measured: list[Any] = []

        def measure(*args: Any) -> dict[str, Any]:
            measured.append(args)
            return {}

        # create: set on a release without it, as an assignment would be.
        with mock.patch.object(runner, "_measure_newest", measure, create=True):
            got = runner.with_newest(PROJECT, load_snapshot(artifacts, active))
        dates = {t.id: t.newest_date for t in got.tables if t.newest_date}
        if dates == written["newest"]:
            return "read as written"
        assert measured, "neither read nor measured again"
        return "not read (this release keeps its own file per version): measured again"

    def identifier_snapshot() -> str:
        from application.knowledge.knowledge_store import load_snapshot, mapping_form
        from core.knowledge.rdf import KN, ontology_graph, table_class
        from core.query.plan import compile_plan
        from core.query.spec import Measure, QuerySpec

        info = written["identifiers"]
        repository = DynamoKnowledgeRepository(TABLE)
        version = repository.get(info["project"], info["version"])
        assert version is not None
        asset = load_snapshot(artifacts, version)
        assert asset.identifier_format == "scoped-v1"
        assert asset.table("db.users").id == info["table"]
        assert asset.concepts[0].bindings[0].identity_scope
        assert mapping_form(artifacts, version) == 5
        if info.get("reference_review"):
            assert asset.model_dump(mode="json").get("reference_reviews") == [
                info["reference_review"]
            ], "rollback must retain the reviewed-unlinked receipt"
        compiled = compile_plan(
            asset,
            QuerySpec(
                answerable=True,
                measures=[
                    Measure(
                        table=info["table"],
                        aggregation="count_distinct",
                        column="id",
                        label="Customers",
                    )
                ],
            ),
            today_is=AT.date(),
        )
        assert compiled.base_table == info["table"] and '"db"."users"' in compiled.sql
        graph = ontology_graph(asset)
        assert str(graph.value(table_class(asset, info["table"]), KN.physicalTable)) == "db.users"
        return "schema 3, mapping 5, scoped entities and physical SQL read; registry records remain"

    def first_scoped() -> str:
        from application.knowledge.knowledge_store import load_snapshot, mapping_form
        from core.knowledge.rdf import KN, ontology_graph, table_class
        from core.query.plan import compile_plan
        from core.query.spec import Measure, QuerySpec

        info = written["first_scoped"]
        repository = DynamoKnowledgeRepository(TABLE)
        version = repository.get(info["project"], info["version"])
        assert version is not None and repository.active(info["project"]) == version
        asset = load_snapshot(artifacts, version)
        assert asset.identifier_format == "scoped-v1" and asset.schema_version == 3
        assert [t.id for t in asset.tables] == [info["table"]]
        assert asset.concepts[0].bindings[0].identity_scope
        assert mapping_form(artifacts, version) == 5
        compiled = compile_plan(
            asset,
            QuerySpec(answerable=True, measures=[Measure(metric=info["metric"], label="n")]),
            today_is=AT.date(),
        )
        assert compiled.base_table == info["table"] and '"db"."users"' in compiled.sql
        graph = ontology_graph(asset)
        assert str(graph.value(table_class(asset, info["table"]), KN.physicalTable)) == "db.users"
        return "first version scoped without a manifest: schema 3, mapping 5, metric SQL read"

    def private_review() -> str:
        from adapters.persistence.change_store import DynamoChangeRepository

        data = written["expansion"]
        repo = DynamoChangeRepository(TABLE)
        assert repo.pending(data["project"]) == []
        assert all(repo.get(data["project"], id) is None for id in data["changes"])
        try:
            from adapters.persistence.expansion_store import DynamoExpansionRepository
            from application.knowledge.expansion_models import Candidate
        except ModuleNotFoundError:
            pass  # The writer/migration release has no registry UI.
        else:
            candidate = DynamoExpansionRepository(TABLE).get(
                data["project"], "CANDIDATE#" + data["candidate"]
            )
            assert candidate is not None
            read = Candidate.model_validate(candidate.data)
            assert read.model_dump().get("review_basis") == data["review_basis"]
        return "prepared review drafts are not exposed as legacy pending changes"

    def metric_readings() -> str:
        from adapters.persistence.artifacts import S3ArtifactStore
        from adapters.persistence.expansion_store import DynamoExpansionRepository
        from application.knowledge.expansion_registry import ExpansionRegistry

        data = written["metric_readings"]
        project = data["project"]
        repo = DynamoExpansionRepository(TABLE)
        assert all(repo.get(project, key) is not None for key in data["keys"])
        # The review lists read their own rows beside these as before.
        assert ExpansionRegistry(repo, S3ArtifactStore(BUCKET)).cases(project)[0] == []
        try:
            from application.knowledge.metric_readings import MetricReadings
        except ModuleNotFoundError:
            return "readings rows kept beside the review rows; this release reads none"
        kept = MetricReadings(repo).of_source(project, SOURCE)
        [found] = kept.newest({1}).values()
        assert found.run_id == RUN and found.confirmations == [RUN]
        assert kept.head is not None and kept.head["state"] == "recorded"
        return "a run's readings, its head recorded and the epoch read"

    def document_definitions() -> str:
        from adapters.persistence.artifacts import S3ArtifactStore
        from adapters.persistence.expansion_store import DynamoExpansionRepository
        from application.knowledge.expansion_models import Candidate, ReviewCase
        from application.knowledge.expansion_registry import ExpansionRegistry
        from core.knowledge.registration import DecisionNeed

        data = written["document_definitions"]
        project = data["project"]
        repo = DynamoExpansionRepository(TABLE)
        for candidate_id, case_id in (data["decision"], data["source"]):
            row = repo.get(project, "CANDIDATE#" + candidate_id)
            assert row is not None and Candidate.model_validate(row.data).status == "open"
            case = repo.get(project, "CASE#" + case_id)
            assert case is not None and ReviewCase.model_validate(case.data).state == "open"
        context = repo.get(project, "DECISION_CONTEXT#" + data["decision"][1])
        assert context is not None and context.data["disposition"] == "decision"
        need = DecisionNeed.model_validate(context.data["need"])
        assert need.affected and len(need.alternatives) >= 2
        assert repo.get(project, "DECISION_CONTEXT#" + data["source"][1]) is None
        # The pending comparison's row is one the release before never reads;
        # its candidate is an open candidate as any other.
        waiting = repo.get(project, "CANDIDATE#" + data.get("pending", data["source"][0]))
        assert waiting is not None and Candidate.model_validate(waiting.data).status == "open"
        try:
            from application.knowledge.registration_review import classification
        except ModuleNotFoundError:
            return "candidates, cases and the card's need read; no registry classes there"
        registry = ExpansionRegistry(repo, S3ArtifactStore(BUCKET))
        classes = [
            classification(registry, project, registry.review(project, case_id))
            for _, case_id in (data["decision"], data["source"])
        ]
        # The conflict stays a decision, the plain definition out of the review list.
        assert classes == ["decision", "source"], classes
        # What a reading leaves out is kept in fields a release before may not know: the
        # definition reads all the same, by its structure or as its words.
        from application.knowledge import document_definitions as definitions

        if hasattr(definitions, "pending"):
            kept = {d.candidate_id: d for d in definitions.pending(repo, project)}
            whole, partly = kept[data["read_whole"]], kept[data["read_in_part"]]
            assert whole.usable and whole.structure is not None
            [condition] = whole.structure["conditions"]
            assert (condition["column"], condition["value"]) == ("active_flag", "Y")
            assert not partly.usable and "whom buyers trust" in partly.meaning
        return "conflict a decision with its need, plain definition a source candidate"

    def improvement_review() -> str:
        from evaluation_improvement_rollback_fixture import read

        return read(TABLE, BUCKET, written["evaluation_improvements"])

    def evaluation_cases() -> str:
        from evaluation_case_rollback_fixture import read

        return read(TABLE, BUCKET, written["evaluation_cases"])

    def preserved_failure_proof() -> str:
        from pydantic import ValidationError

        from application.knowledge.identifier_verification import (
            BOUNDED_TABLE_PROBES,
            MigrationVerification,
        )

        key = written["identifiers"]["verification"]
        try:
            proof = MigrationVerification.model_validate_json(artifacts.get_json(key))
        except ValidationError:
            assert BOUNDED_TABLE_PROBES < 6
            return "older release refuses the new proof; knowledge remains readable"
        assert BOUNDED_TABLE_PROBES >= 6 and proof.passed and proof.format == 2
        return "preserved source failures and all three read receipts retained"

    def restored_references() -> str:
        import hashlib

        data = written["reference_restore"]
        repo = DynamoKnowledgeRepository(TABLE)
        old = repo.get(data["project"], data["old"])
        restored = repo.active(data["project"])
        assert old is not None and restored is not None
        assert restored.version == data["restored"]
        original = artifacts.get_json(old.snapshot_key)
        assert hashlib.sha256(original.encode()).hexdigest() == data["original_sha256"]
        assert load_snapshot(artifacts, old).definition_pairs
        assert not load_snapshot(artifacts, restored).definition_pairs
        return "legacy comparisons retained in history; clean restored version active"

    return [
        ("question", question),
        ("question kept in S3", large_question),
        ("question the plan answered", plan_answered),
        ("stored square-root question and replay", square_root_question),
        ("agent turn + result refs", agent_turn),
        ("question notes (words)", note_words),
        ("conversation", conversation),
        ("deleted conversation stays deleted", deleted_conversation),
        ("steward chat + transcript", steward_chat),
        ("change set", change_set),
        *(
            [("evaluation improvement drafts", improvement_review)]
            if written.get("evaluation_improvements")
            else []
        ),
        *(
            [("reference case accepting an ask-back", evaluation_cases)]
            if written.get("evaluation_cases")
            else []
        ),
        ("remembered exclusion", remembered_rejection),
        *(
            [("private review drafts stay private", private_review)]
            if written.get("expansion")
            else []
        ),
        *(
            [("document definitions: candidates and card", document_definitions)]
            if written.get("document_definitions")
            else []
        ),
        *(
            [("analysis metric readings beside the knowledge", metric_readings)]
            if written.get("metric_readings")
            else []
        ),
        ("verified query", verified_query),
        ("document", document),
        ("document failed mid-summary", failed_document),
        ("document waiting in the analysis queue", queued_document),
        ("deleted document stays deleted", withdrawn_document),
        ("document segment + analysis", document_content),
        ("document semantic index (shards)", document_index),
        ("document collection + its document", collection),
        ("web source", web_source),
        ("knowledge version", knowledge_version),
        ("knowledge snapshot + replay", snapshot),
        ("knowledge candidates", candidates),
        *(
            [("legacy comparison version restored", restored_references)]
            if written.get("reference_restore")
            else []
        ),
        ("evaluation report", evaluation_report),
        ("project", project),
        ("source", source),
        *(
            [("project graph + source access", project_graph)]
            if written.get("project_graph")
            else []
        ),
        ("source context", source_context),
        ("catalog", catalog),
        ("analysis run", analysis_run),
        *([("analysis run over an item", large_run)] if written.get("large_run") else []),
        ("table profile", table_profile),
        ("relationships", relationships),
        ("interpretation", interpretation),
        *(
            [("analysis progress steps", analysis_progress)]
            if written.get("analysis_progress")
            else []
        ),
        ("newest.json", newest),
        *(
            [("scoped identifier candidate", identifier_snapshot)]
            if written.get("identifiers")
            else []
        ),
        *(
            [("new project's first version, scoped", first_scoped)]
            if written.get("first_scoped")
            else []
        ),
        *(
            [("preserved migration failure proof", preserved_failure_proof)]
            if written.get("identifiers", {}).get("verification")
            else []
        ),
    ]


def _read(out: Path, tree: Path) -> None:
    sys.path.insert(0, str(Path(__file__).parent))
    from older_layouts import holds, missing_in, read_older_names

    read_older_names(missing_in(tree), lambda name: holds(tree, name))
    import core
    import knoria_api

    for module in (knoria_api, core):
        where = Path(module.__file__ or "").resolve()
        if tree.resolve() not in where.parents:
            raise SystemExit(f"{module.__name__} is read from {where}, not from {tree}")
    from moto import mock_aws

    written = json.loads((out / "written.json").read_text())
    results = []
    with mock_aws():
        _create()
        _load(json.loads((out / "stored.json").read_text()))
        for name, read in _reads(written):
            try:
                results.append({"object": name, "ok": True, "detail": read()})
            except Exception as error:  # every object is reported, the failures with why
                last = traceback.extract_tb(error.__traceback__)[-1]
                failed_at = f"{Path(last.filename).name}:{last.lineno}"
                message = " ".join(str(error).split())[:300]
                results.append(
                    {
                        "object": name,
                        "ok": False,
                        "detail": f"{type(error).__name__} at {failed_at}: {message}",
                    }
                )
    from core.query.notes import CODES

    report = {"codes": sorted(CODES), "results": results}
    (out / "read.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))


# The check.


def _archive(ref: str, into: Path) -> Path:
    tar = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", ref, "packages", "uv.lock"],
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as archive:
        archive.extractall(into, filter="data")
    return into


def source_paths(tree: Path) -> list[str]:
    """The Python source folders of a tree, in any of its layouts: a release from before the
    apps moved holds packages/api/src, one after packages/apps/api/src; core is
    packages/core/src/knoria_core in the older ones, packages/core (the folder is the
    package, found from packages/) after."""
    found = [*(tree / "packages").glob("*/src"), *(tree / "packages").glob("apps/*/src")]
    if (tree / "packages" / "core" / "__init__.py").exists():
        found.append(tree / "packages")
    return sorted(str(p) for p in found if p.is_dir())


def check(ref: str, tree: Path | None) -> int:
    with tempfile.TemporaryDirectory(prefix="rollback-check-") as tmp:
        work = Path(tmp)
        other = tree or _archive(ref, work / "tree")
        if (other / "uv.lock").read_text() != (ROOT / "uv.lock").read_text():
            print("warning: the other tree locks other dependencies; read with this tree's")
        from moto import mock_aws

        with mock_aws():
            _create()
            written = _write()
            (work / "stored.json").write_text(json.dumps(_dump(), ensure_ascii=False))
        (work / "written.json").write_text(json.dumps(written, ensure_ascii=False))
        env = os.environ | {
            "PYTHONPATH": os.pathsep.join(source_paths(other)),
            "PYTHONSAFEPATH": "1",
        }
        subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--read", str(work), str(other)],
            check=True,
            env=env,
            cwd=work,
        )
        read = json.loads((work / "read.json").read_text())
        # Read while the archived tree still exists: gone, it would read as form 1 alone.
        reads = _forms_read(other)
        from knowledge_schema import readable as knowledge_reader

        schema_read = knowledge_reader(other)
    results = read["results"]
    name = str(tree) if tree else ref
    added = sorted(set(written["codes"]) - set(read["codes"]))
    print(f"stored by {_writer()}, read by {name}")
    print(f"note codes {name} does not know ({len(added)}): {', '.join(added) or '-'}")
    width = max(len(r["object"]) for r in results)
    for r in results:
        print(f"  {r['object']:<{width}}  {'read  ' if r['ok'] else 'FAILED'}  {r['detail']}")
    failed = [r["object"] for r in results if not r["ok"]]
    print(
        f"{len(results) - len(failed)}/{len(results)} read"
        + (f"; failed: {failed}" if failed else "")
    )
    _mapping_form(reads, name)
    if schema_read < 2:
        print(
            f"WARN source-context uses knowledge schema 2; {name} reads schema {schema_read}. "
            "Keep KNORIA_SOURCE_CONTEXT=0 for the reader rollout. After source-context "
            "versions exist, rollback-to requires a release with the new reader, even "
            "if an earlier knowledge version is active."
        )
    return 1 if failed else 0


def _forms_read(other: Path) -> tuple[int, ...]:
    sys.path.insert(0, str(Path(__file__).parent))
    from mapping_format import readable

    return readable(other)


def _mapping_form(reads: tuple[int, ...], name: str) -> None:
    """Whether the other release answers through Ontop over a version this one publishes.
    A new form is made on purpose, so it warns rather than fails: once a version of it is
    active, rolling back needs that project promoted to an earlier one first (rollback-to
    refuses until it is)."""
    sys.path.insert(0, str(Path(__file__).parent))
    from mapping_format import written

    form = written(ROOT)
    if form in reads:
        print(f"Ontop mapping form {form}: read by {name}")
        return
    print(
        f"WARN Ontop mapping form {form}: {name} reads form {', '.join(map(str, reads))} only."
        " A version published by this release answers nothing through Ontop on it. To roll"
        " back once one is active: promote each such project to its earlier version first"
        " (mise run rollback-to lists the promotes and refuses until they are done), then"
        " roll back."
    )


def _writer() -> str:
    """The tree whose code stored the objects, and its commit when it is this one."""
    import core

    tree = Path(core.__file__ or "").resolve().parents[2]  # packages/core/__init__.py
    if tree != ROOT:
        return str(tree)
    found = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    )
    return f"{ROOT.name} ({found.stdout.strip() or '?'})"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ref", nargs="?", help="the release to read with (default: the deployed)")
    parser.add_argument("--tree", type=Path, help="a checked-out tree to read with, not a ref")
    parser.add_argument("--read", nargs=2, metavar=("DIR", "TREE"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.read:
        _offline()
        _read(Path(args.read[0]), Path(args.read[1]))
        return 0
    ref = args.ref
    if ref is None and args.tree is None:
        sys.path.insert(0, str(Path(__file__).parent))
        from deployed_commit import Unknown, deployed

        try:
            ref = deployed()
        except Unknown as error:
            print(f"rollback-check: {error}", file=sys.stderr)
            return 1
        print(f"reading with the deployed release {ref[:12]}")
    _offline()
    return check(ref or "", args.tree)


if __name__ == "__main__":
    sys.exit(main())
