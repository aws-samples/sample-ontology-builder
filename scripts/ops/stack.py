"""The deployed stack itself: the environment a local API runs in over its data, what
questions cost, the CSP reports browsers sent, and the once-only migrations around a
deploy (index-pending, hold-conversations, vectors-backfill, texts-backfill,
mcp-owner-index): counted, written with --apply;
and the check of the document vector index after a deploy (vectors-smoke)."""

import argparse
import json
import os
import shlex
import sys
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import boto3

from ops import Commands

if TYPE_CHECKING:
    from application.documents.document_search import DocumentSearch
    from application.documents.document_store import DocumentRepository


def add(commands: Commands) -> None:
    commands.add_parser("live-env").set_defaults(handler=live_env)
    cost = commands.add_parser("cost")
    cost.add_argument("--days", type=int, default=7)
    cost.set_defaults(handler=question_cost)
    index = commands.add_parser("index-pending")
    index.add_argument("--apply", action="store_true", help="write; without, only count")
    index.set_defaults(handler=index_pending_changes)
    vectors = commands.add_parser("vectors-backfill")
    vectors.add_argument("--apply", action="store_true", help="write; without, only count")
    vectors.add_argument("--project", help="one project; every project without it")
    vectors.set_defaults(handler=vectors_backfill)
    commands.add_parser("vectors-smoke").set_defaults(handler=vectors_smoke)
    texts = commands.add_parser("texts-backfill")
    texts.add_argument("--apply", action="store_true", help="write; without, only count")
    texts.add_argument("--project", help="one project; every project without it")
    texts.set_defaults(handler=texts_backfill)
    owners = commands.add_parser("mcp-owner-index")
    owners.add_argument("--apply", action="store_true", help="write; without, only count")
    owners.set_defaults(handler=mcp_owner_index)
    hold = commands.add_parser("hold-conversations")
    hold.add_argument("--apply", action="store_true")
    hold.set_defaults(handler=hold_conversations)
    csp = commands.add_parser("csp-reports")
    csp.add_argument("--hours", type=float, default=24)
    csp.add_argument("--top", type=int, default=15)
    csp.set_defaults(handler=csp_reports)


def live_env(args: argparse.Namespace) -> None:
    """A local API (dev auth, localhost only) acting as the initial user on deployed data."""
    from knoria_ops import deployed_function

    function = deployed_function("ApiFunction")
    env = boto3.client("lambda").get_function_configuration(FunctionName=function)["Environment"][
        "Variables"
    ]
    user = boto3.client("cognito-idp").admin_get_user(
        UserPoolId=env["KNORIA_COGNITO_USER_POOL_ID"],
        Username=os.environ["KNORIA_INITIAL_USERNAME"],
    )
    sub = next(a["Value"] for a in user["UserAttributes"] if a["Name"] == "sub")
    live = {k: v for k, v in env.items() if k.startswith("KNORIA_")}
    live.update(KNORIA_AUTH_MODE="dev", KNORIA_DEV_SUB=sub)
    for key, value in sorted(live.items()):
        print(f"export {key}={shlex.quote(value)}")


def question_cost(args: argparse.Namespace) -> None:
    """What the model cost (the Knoria metrics, cost_metrics.py) by day, path and model,
    then by model: dollars at each model's price in core.bedrock; a model without one is
    said unpriced, its uses counted, its dollars not."""
    from application.questions.cost_metrics import spend

    rows = spend(args.days, boto3.client("cloudwatch"))

    def dollars(usd: float | None, unpriced: int, unknown: int = 0) -> str:
        said = f"${usd:.2f}" if usd is not None else "-"
        if unpriced:
            said += f" (+{unpriced} unpriced)"
        if unknown:
            said += f" (+{unknown} usage unknown)"
        return said

    print(f"{'day':10}  {'path':10} {'model':48} {'uses':>5} {'usd':>9} {'cache written':>14}")
    for row in rows:
        print(
            f"{row.day:10}  {row.engine:10} {row.model:48} {row.uses:>5}"
            f" {dollars(row.usd, row.unpriced, row.unknown):>9} {row.written:>14,}"
        )
    print(f"\nby model, the last {args.days} days:")
    for name in sorted({r.model for r in rows}):
        of = [r for r in rows if r.model == name]
        priced = [r.usd for r in of if r.usd is not None]
        total = sum(priced) if priced else None
        uses, unpriced = sum(r.uses for r in of), sum(r.unpriced for r in of)
        unknown_usage = sum(r.unknown for r in of)
        print(f"  {name:48} {uses:>5} uses  {dollars(total, unpriced, unknown_usage)}")
    known = [r.usd for r in rows if r.usd is not None]
    unknown = sum(r.unpriced for r in rows)
    unknown_usage = sum(r.unknown for r in rows)
    print(
        f"{sum(r.uses for r in rows)} uses, ${sum(known):.2f}"
        + (f" and {unknown} unpriced" if unknown else "")
        + (f" and {unknown_usage} usage unknown" if unknown_usage else "")
        + f" in the last {args.days} days"
    )


def index_pending_changes(args: argparse.Namespace) -> None:
    """Once, around the deploy that reads a person's pending change sets by GSI1
    (pending_by): the pending ones written before are given their entry."""
    from boto3.dynamodb.conditions import Attr as ChangeAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.persistence.change_store import index_pending

    change_table = boto3.resource("dynamodb").Table(deployed_settings().table_name)
    scan_changes: dict[str, Any] = {
        "FilterExpression": ChangeAttr("SK").begins_with("CHANGE#"),
        "ProjectionExpression": "PK",
    }
    changing = {i["PK"].removeprefix("PROJECT#") for i in scan_all(change_table, **scan_changes)}
    for change_project in sorted(changing):
        indexed = index_pending(change_table, change_project, apply=args.apply)
        print(change_project, json.dumps(indexed), "" if args.apply else "(dry run)")


def mcp_owner_index(args: argparse.Namespace) -> None:
    """Once, after the deploy that lists a person's project-limited MCP connections (and
    after any later deploy that follows a rollback past it): the grants written before are
    given their owner's listing entry. Again is free."""
    from boto3.dynamodb.conditions import Attr as GrantAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.persistence.mcp_connections import index_owners

    grant_table = boto3.resource("dynamodb").Table(deployed_settings().table_name)
    clients = scan_all(grant_table, FilterExpression=GrantAttr("PK").begins_with("MCP_CLIENT#"))
    counted = index_owners(grant_table, clients, apply=args.apply)
    print(json.dumps(counted), "" if args.apply else "(dry run)")


def hold_conversations(args: argparse.Namespace) -> None:
    """Once, around the deploy that reads conversations by the questions they hold
    (question_ids): the questions asked before are given to theirs. Again is free."""
    from boto3.dynamodb.conditions import Attr as HeldAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.persistence.question_store import hold_in_conversations

    conversation_table = boto3.resource("dynamodb").Table(deployed_settings().table_name)
    scan: dict[str, Any] = {
        "FilterExpression": HeldAttr("SK").begins_with("CONVERSATION#"),
        "ProjectionExpression": "PK",
    }
    holding = {i["PK"].removeprefix("PROJECT#") for i in scan_all(conversation_table, **scan)}
    for held_project in sorted(holding):
        held_counts = hold_in_conversations(conversation_table, held_project, apply=args.apply)
        print(held_project, json.dumps(held_counts), "" if args.apply else "(dry run)")


def vectors_backfill(args: argparse.Namespace) -> None:
    """Once, after the deploy that searches documents in S3 Vectors (Data first): each
    analyzed document whose current version is only in the shard files the release before
    searched has the vectors stored there loaded into the index, nothing embedded again,
    and its record marked while that version is still its current one. Again is free."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.document_vectors import VectorPut
    from application.documents.document_search import DocumentSearch
    from application.documents.document_vectors import VectorIndex

    settings = deployed_settings()
    if not settings.document_vector_index_arn:
        sys.exit("The deployed API names no document vector index: deploy Data, then App")
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    documents = DynamoDocumentRepository(settings.table_name)

    def no_embedding(_text: str, _purpose: str) -> list[float]:
        raise RuntimeError("The backfill loads the stored vectors; it embeds nothing")

    search = DocumentSearch(
        documents,
        S3DocumentFiles(settings.document_bucket),
        no_embedding,
        settings.document_embedding_model,
        VectorIndex(put=VectorPut(settings.document_vector_index_arn)),
    )
    totals = backfill_vectors(documents, search, projects, apply=args.apply)
    print(json.dumps(totals), "" if args.apply else "(dry run)")


def backfill_vectors(
    documents: DocumentRepository,
    search: DocumentSearch,
    projects: Iterable[str],
    *,
    apply: bool,
) -> dict[str, int]:
    """vectors-backfill over these projects: a line per document to load (or loaded), and
    how many were loaded, left (changed meanwhile: its new analysis indexes itself) and
    failed (said with why; the next run tries it again)."""
    from application.documents.document_search import VECTORS

    totals = {"documents": 0, "vectors": 0, "changed": 0, "failed": 0}
    for project in projects:
        for document in documents.list(project):
            if not (
                document.status == "analyzed"
                and document.analysis_version
                and document.search_indexed
                and document.search_index != VECTORS
            ):
                continue
            where = f"{project} {document.id} v{document.analysis_version}"
            if not apply:
                print(where, "to load")
                totals["documents"] += 1
                continue
            try:
                loaded = search.backfill(document)
            except Exception as error:
                print(where, f"failed: {type(error).__name__}: {error}")
                totals["failed"] += 1
                continue
            current = documents.get(project, document.id)
            if (
                loaded is None
                or current is None
                or current.analysis_version != document.analysis_version
                or not documents.put_if_current(
                    current.model_copy(update={"search_index": VECTORS})
                )
            ):
                print(where, "changed meanwhile: left to its new analysis")
                totals["changed"] += 1
                continue
            print(where, f"{loaded} vectors")
            totals["documents"] += 1
            totals["vectors"] += loaded
    return totals


def vectors_smoke(args: argparse.Namespace) -> None:
    """After a deploy, the vector index as the search uses it, on a synthetic project of
    its own (no customer data): two vectors put, the search's filter asked, the other
    version left out, both deleted and asked again. Writes and removes what it wrote."""
    import uuid

    from knoria_ops import deployed_settings

    from adapters.persistence.document_vectors import VectorDelete, VectorPut, VectorQuery
    from application.documents.document_vectors import StoredVector

    arn = deployed_settings().document_vector_index_arn
    if not arn:
        sys.exit("The deployed API names no document vector index")
    project = f"project-smoke-{uuid.uuid4().hex[:12]}"
    meta = {"project_id": project, "document_id": "document-smoke", "segment": 0, "start": 0}
    vectors = [
        StoredVector(
            f"{project}#document-smoke#{version}#0",
            [1.0 if n == version else 0.0 for n in range(1024)],
            {**meta, "analysis_version": version, "end": 5, "source_sha256": "0" * 64},
        )
        for version in (1, 2)
    ]
    keys = [v.key for v in vectors]
    query = VectorQuery(arn)
    expression = {
        "$and": [
            {"project_id": project},
            {"$or": [{"$and": [{"document_id": "document-smoke"}, {"analysis_version": 2}]}]},
        ]
    }
    VectorPut(arn)(vectors)
    try:
        hits: list[Any] = []
        for _ in range(10):  # the index answers a put within seconds
            hits = query(vectors[1].data, expression, 3)
            if hits:
                break
            time.sleep(1)
        print("hits", [(h.key, round(h.distance, 4), h.metadata) for h in hits])
        assert [h.key for h in hits] == [keys[1]], "the filter's one version, alone"
        assert hits[0].distance < 1e-3, "cosine distance of the vector to itself"
        assert int(hits[0].metadata["analysis_version"]) == 2
        assert hits[0].metadata["source_sha256"] == "0" * 64
    finally:
        VectorDelete(arn)(keys)
    for _ in range(10):
        if not query(vectors[1].data, expression, 3):
            print("vectors-smoke: ok, its vectors deleted")
            return
        time.sleep(1)
    sys.exit(f"vectors-smoke: {project}'s vectors still answer after their deletion")


def csp_reports(args: argparse.Namespace) -> None:
    """CSP violations browsers reported (csp_reports.py): how many, and what was blocked."""
    from knoria_ops import deployed_log_group

    group = deployed_log_group("ApiLogs")
    seen = 'filter message = "csp-violation"'
    [total] = insights(group, f"{seen} | stats count(*) as reports", args.hours) or [{}]
    print(f"{total.get('reports', '0')} CSP violation reports in the last {args.hours:g} h")
    rows = insights(
        group,
        f"{seen} | stats count(*) as reports by blocked_origin, directive"
        f" | sort reports desc | limit {args.top}",
        args.hours,
    )
    for row in rows:
        print(f"{row['reports']:>6}  {row['directive']:<16} {row['blocked_origin']}")


def insights(group: str, query: str, hours: float) -> list[dict[str, str]]:
    """Rows of a Logs Insights query over the last `hours`: it reads, it writes nothing."""
    logs = boto3.client("logs")
    end = int(time.time())
    started = logs.start_query(
        logGroupName=group, startTime=end - int(hours * 3600), endTime=end, queryString=query
    )
    while True:
        result = logs.get_query_results(queryId=started["queryId"])
        if result["status"] not in {"Scheduled", "Running"}:
            break
        time.sleep(1)
    if result["status"] != "Complete":
        sys.exit(f"Logs Insights query {result['status']}")
    return [{f["field"]: f["value"] for f in row} for row in result["results"]]


def texts_backfill(args: argparse.Namespace) -> None:
    """Once, after the deploy that prepares words where they are made: the documents'
    analyses, their registered definitions and the open decisions of each project of more
    than one language that miss words in some language (application.documents.
    texts_backfill). Without --apply it counts, asking nothing of the model and writing
    nothing; with it, only words go to the project's model (the knowledge's translator),
    and only their forms are written."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.execution.document_pipeline import lambda_graph_loader
    from adapters.models.document_pipeline import document_client
    from adapters.models.translation import translate_with_bedrock
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.expansion_store import DynamoExpansionRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.repository import DynamoProjectRepository
    from adapters.warehouse.analysis import source_query
    from application.documents.document_pipeline import DocumentPipeline
    from application.documents.texts_backfill import backfill
    from application.knowledge.candidate_texts import CandidateTexts
    from application.knowledge.display_texts import TextPreparer
    from application.knowledge.document_definitions import with_texts
    from application.projects.repository import knowledge_languages

    settings = deployed_settings()
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    project_store = DynamoProjectRepository(settings.table_name)
    documents = DynamoDocumentRepository(settings.table_name)
    files = S3DocumentFiles(settings.document_bucket)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    records = DynamoExpansionRepository(settings.table_name)

    def languages(project_id: str) -> tuple[str, ...]:
        return knowledge_languages(project_store, project_id)

    preparer = (
        TextPreparer(translate_with_bedrock(settings.llm_model_id), settings.llm_model_id)
        if args.apply
        else None
    )
    pipeline = DocumentPipeline(
        documents,
        files,
        artifacts,
        DynamoKnowledgeRepository(settings.table_name),
        settings.llm_model_id,
        graph_loader=lambda_graph_loader(settings.graph_loader_function_name),
        query_factory=source_query,
        model_client=document_client,
        languages=languages,
        texts=preparer,
    )
    scope = backfill(
        projects,
        languages,
        documents,
        files,
        records,
        apply=args.apply,
        prepare_document=pipeline.prepare_texts,
        carry_definitions=lambda document, analysis: with_texts(records, document, analysis),
        decisions=CandidateTexts(preparer, languages) if preparer else None,
        payload=lambda key: json.loads(artifacts.get_json(key)),
    )
    print(json.dumps(scope.totals()), "" if args.apply else "(dry run)")
