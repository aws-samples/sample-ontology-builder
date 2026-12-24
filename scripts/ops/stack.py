"""The deployed stack itself: the environment a local API runs in over its data, what
questions cost, the CSP reports browsers sent, and the once-only migrations around a
deploy (index-pending, hold-conversations, search-backfill, texts-backfill,
document-words, graph-refresh): counted, written with --apply;
and the check of the search collection after a deploy (search-smoke)."""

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
    loading = commands.add_parser("search-backfill")
    loading.add_argument("--apply", action="store_true", help="write; without, only count")
    loading.add_argument("--project", help="one project; every project without it")
    loading.set_defaults(handler=search_backfill)
    carding = commands.add_parser("search-cards")
    carding.add_argument("--apply", action="store_true", help="index; without, only count")
    carding.add_argument("--project", help="one project; every project without it")
    carding.set_defaults(handler=search_cards)
    saying = commands.add_parser("about-backfill")
    saying.add_argument("--apply", action="store_true", help="write; without, only count")
    saying.add_argument("--project", help="one project; every project without it")
    saying.set_defaults(handler=about_backfill)
    linking = commands.add_parser("links-backfill")
    linking.add_argument("--apply", action="store_true", help="judge; without, only count")
    linking.add_argument("--project", help="one project; every project without it")
    linking.add_argument(
        "--graph-only",
        action="store_true",
        help="write each graph again from the links kept; judge nothing",
    )
    linking.set_defaults(handler=links_backfill)
    naming = commands.add_parser("links-synonyms")
    naming.add_argument("--apply", action="store_true", help="propose; without, only list")
    naming.add_argument("--project", required=True, help="the project")
    naming.add_argument(
        "--only", choices=["synonyms", "terms"], help="one kind of proposal; both without it"
    )
    naming.set_defaults(handler=links_synonyms)
    layering = commands.add_parser("hierarchy-propose")
    layering.add_argument("--apply", action="store_true", help="propose; without, only list")
    layering.add_argument("--project", required=True, help="the project")
    layering.set_defaults(handler=hierarchy_propose)
    quality = commands.add_parser("graph-quality")
    quality.add_argument("--project", required=True, help="the project")
    quality.add_argument("--save", action="store_true", help="keep the report beside the version")
    quality.set_defaults(handler=graph_quality)
    commands.add_parser("search-smoke").set_defaults(handler=search_smoke)
    retokenizing = commands.add_parser("search-retokenize")
    retokenizing.add_argument("--apply", action="store_true", help="rewrite; without, only list")
    retokenizing.add_argument("--project", help="one project; every project without it")
    retokenizing.set_defaults(handler=search_retokenize)
    indexing = commands.add_parser("knowledge-index")
    indexing.add_argument("--apply", action="store_true", help="index; without, only count")
    indexing.add_argument("--project", help="one project; every project without it")
    indexing.set_defaults(handler=knowledge_index)
    cases = commands.add_parser("cases-index")
    cases.add_argument("--apply", action="store_true", help="prepare; without, only count")
    cases.add_argument("--project", help="one project; every project without it")
    cases.set_defaults(handler=cases_index)
    texts = commands.add_parser("texts-backfill")
    texts.add_argument("--apply", action="store_true", help="write; without, only count")
    texts.add_argument("--project", help="one project; every project without it")
    texts.set_defaults(handler=texts_backfill)
    formula = commands.add_parser(
        "formulas-backfill",
        help="carry the formulas documents write onto definitions registered before",
    )
    formula.add_argument("--apply", action="store_true", help="write; without, only count")
    formula.add_argument("--project", help="one project; every project without it")
    formula.set_defaults(handler=formulas_backfill)
    whose = commands.add_parser(
        "document-words",
        help="say which documents gave each text of the knowledge projects are on",
    )
    whose.add_argument("--apply", action="store_true", help="write; without, only count")
    whose.add_argument("--project", help="one project; every project without it")
    whose.set_defaults(handler=document_words)
    ready = commands.add_parser(
        "knowledge-readiness",
        help="read only: what each project's knowledge lacks that the deployed code expects",
    )
    ready.add_argument("--project", help="one project; every project without it")
    ready.set_defaults(handler=knowledge_readiness)
    graph = commands.add_parser(
        "graph-refresh",
        help="publish again the project graph's units whose heads keep no connections",
    )
    graph.add_argument("--apply", action="store_true", help="publish; without, only count")
    graph.add_argument("--project", help="one project; every project without it")
    graph.set_defaults(handler=graph_refresh)
    hold = commands.add_parser("hold-conversations")
    hold.add_argument("--apply", action="store_true")
    hold.set_defaults(handler=hold_conversations)
    csp = commands.add_parser("csp-reports")
    csp.add_argument("--hours", type=float, default=24)
    csp.add_argument("--top", type=int, default=15)
    csp.set_defaults(handler=csp_reports)


def graph_refresh(args: argparse.Namespace) -> None:
    """Once, after the deploy that keeps each unit's connections beside its head
    (core.project_graph.connection_index): the project graph's units published before
    are published again by the graph's own refresh (no model call, no analysis), so the
    documents map and a document's connections are read off the gathered index; until
    then they are read whole, as before. Counted per project; published with --apply."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from knoria_api.app import create_app

    settings = deployed_settings()
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    from application.knowledge.project_graph import publication_unit

    graph = create_app(settings).state.project_graph
    for project in projects:
        # Of the documents read now: a replaced or deleted one's head is read by no one.
        current = {publication_unit(d) for d in graph.documents.list(project) if d.analysis_version}
        heads = [h for h in graph.repository.heads(project) if h.unit in current]
        lacking = [h for h in heads if not (h.connections or h.connections_ref)]
        print(f"{project}: {len(lacking)} of {len(heads)} current units keep no connections")
        if not args.apply or not lacking:
            continue
        offset, batch, written = 0, "", 0
        while True:
            done = graph.refresh(project, limit=16, offset=offset, batch=batch)
            written += done["completed"]
            if done["next"] is None:
                break
            offset, batch = done["next"], done["batch"]
        print(f"  published {written}")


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


def search_backfill(args: argparse.Namespace) -> None:
    """Once, after the deploy that searches documents in OpenSearch Serverless (Data first):
    each analyzed document whose current version is not in the search index has the chunks
    and vectors its shard files keep loaded into it, nothing embedded again, and its record
    marked while that version is still its current one. Again is free."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.search_backends import marker, search_index
    from application.documents.document_search import DocumentSearch

    settings = deployed_settings()
    written = search_index(settings, put=True, visible=True)
    if written is None:
        sys.exit("The deployed API names no search index: deploy Data, then App")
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
        written,
        indexed_as=marker(settings),
    )
    totals = backfill_search(documents, search, projects, apply=args.apply)
    print(json.dumps(totals), "" if args.apply else "(dry run)")


def search_cards(args: argparse.Namespace) -> None:
    """Once, after the deploy whose index gives each document version a card (what it is
    about, application.documents.document_search._card): each searched document indexed
    before has its current version indexed again from what it was analyzed into (no model
    reads it again; its chunks are embedded again with the card). Again is free."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.models.document_embeddings import DocumentEmbeddings
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.search_backends import marker, search_index
    from application.documents.document_search import DocumentSearch

    settings = deployed_settings()
    written = search_index(settings, put=True, visible=True)
    if written is None:
        sys.exit("The deployed API names no search index")
    documents = DynamoDocumentRepository(settings.table_name)
    search = DocumentSearch(
        documents,
        S3DocumentFiles(settings.document_bucket),
        DocumentEmbeddings(settings.document_embedding_model, settings.document_embedding_region),
        settings.document_embedding_model,
        written,
        indexed_as=marker(settings),
    )
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    totals = card_search(documents, search, projects, apply=args.apply)
    print(json.dumps(totals), "" if args.apply else "(dry run)")


def card_search(
    documents: DocumentRepository,
    search: DocumentSearch,
    projects: Iterable[str],
    *,
    apply: bool,
) -> dict[str, int]:
    """search-cards over these projects: a line per document to index again (or indexed),
    and how many were, already had the cards its analysis says now, and failed (the next
    run tries it again)."""
    totals = {"documents": 0, "carded": 0, "failed": 0}
    for project in projects:
        for document in documents.list(project):
            if not (
                document.status == "analyzed"
                and document.analysis_version
                and document.search_indexed
                and document.search_index == search.indexed_as
            ):
                continue
            where = f"{project} {document.id} v{document.analysis_version}"
            try:
                if search.cards_current(document):
                    totals["carded"] += 1
                    continue
                if not apply:
                    print(where, "to index again")
                    totals["documents"] += 1
                    continue
                search.reindex(document)
            except Exception as error:
                print(where, f"failed: {type(error).__name__}: {error}")
                totals["failed"] += 1
                continue
            print(where, "indexed with its card")
            totals["documents"] += 1
    return totals


def about_backfill(args: argparse.Namespace) -> None:
    """Once, after the deploy whose publish says what a document read by code is about
    (core.documents.about): each one published before has its current analysis's summary
    said so (one small model call), its record's summary with it, and its search records
    indexed again with it. Again is free: one said by the about prompt is left."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.models.document_embeddings import DocumentEmbeddings
    from adapters.models.document_pipeline import document_client
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.repository import DynamoProjectRepository
    from adapters.persistence.search_backends import marker, search_index
    from application.documents.document_search import DocumentSearch
    from application.projects.repository import knowledge_languages

    settings = deployed_settings()
    if not settings.document_about_model:
        sys.exit("The deployed settings name no about model")
    written = search_index(settings, put=True, visible=True)
    if written is None:
        sys.exit("The deployed API names no search index")
    documents = DynamoDocumentRepository(settings.table_name)
    files = S3DocumentFiles(settings.document_bucket)
    search = DocumentSearch(
        documents,
        files,
        DocumentEmbeddings(settings.document_embedding_model, settings.document_embedding_region),
        settings.document_embedding_model,
        written,
        indexed_as=marker(settings),
    )
    projects_store = DynamoProjectRepository(settings.table_name)
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    totals = say_about(
        documents,
        files,
        search,
        document_client().converse,
        settings.document_about_model,
        lambda project: knowledge_languages(projects_store, project),
        projects,
        apply=args.apply,
    )
    print(json.dumps(totals), "" if args.apply else "(dry run)")


def say_about(
    documents: DocumentRepository,
    files: Any,
    search: DocumentSearch,
    converse: Any,
    model: str,
    languages: Any,
    projects: Iterable[str],
    *,
    apply: bool,
) -> dict[str, int]:
    """about-backfill over these projects: a line per document to say (or said), and how
    many were, were said already, changed meanwhile and failed (tried again next run)."""
    from application.documents.document_store import load_analysis, load_segment, save_analysis
    from core.documents import texts as analysis_texts
    from core.documents.about import PROMPT_VERSION, about
    from core.documents.model import DocumentOverview
    from core.web.structured import CODE_TIERS

    totals = {"documents": 0, "said": 0, "changed": 0, "failed": 0}
    for project in projects:
        for document in documents.list(project):
            if not (
                document.status == "analyzed"
                and document.analysis_version
                and document.source
                and document.source.reading in CODE_TIERS
            ):
                continue
            where = f"{project} {document.id} v{document.analysis_version}"
            try:
                analysis = load_analysis(files, project, document.id, document.analysis_version)
                if analysis.overview and analysis.overview.prompt_version == PROMPT_VERSION:
                    totals["said"] += 1
                    continue
                if not apply:
                    print(where, "to say")
                    totals["documents"] += 1
                    continue
                segments = [
                    load_segment(files, project, document.id, i, document.content_version)
                    for i in range(document.segments)
                ]
                summary = about(
                    document.source.title or document.name,
                    segments,
                    converse,
                    model,
                    languages(project)[0],
                )
                overview = (analysis.overview or DocumentOverview()).model_copy(
                    update={"model": model, "prompt_version": PROMPT_VERSION}
                )
                current = documents.get(project, document.id)
                if current is None or current.analysis_version != document.analysis_version:
                    print(where, "changed meanwhile: left to its new analysis")
                    totals["changed"] += 1
                    continue
                written = analysis.model_copy(update={"summary": summary, "overview": overview})
                # Its summary in the other languages is for the words before: those languages
                # are preparing again, filled by a document translation round.
                written = written.model_copy(
                    update={"texts": analysis_texts.readiness(written, languages(project))}
                )
                save_analysis(files, written)
                ready = dict(written.texts.languages) if written.texts else {}
                said = current.model_copy(update={"summary": summary[:1000], "texts": ready})
                if not documents.put_if_current(said):
                    print(where, "changed meanwhile: left to its new analysis")
                    totals["changed"] += 1
                    continue
                if said.search_indexed and said.search_index == search.indexed_as:
                    search.reindex(said)
            except Exception as error:
                print(where, f"failed: {type(error).__name__}: {error}")
                totals["failed"] += 1
                continue
            print(where, "said")
            totals["documents"] += 1
    return totals


def links_backfill(args: argparse.Namespace) -> None:
    """Each analyzed document's entities linked to its project's active knowledge
    (DocumentPipeline.link_entities, as a publish starts it): judged by the documents'
    model among the knowledge index's nearest items, kept beside the analysis and written
    into its graph. Again judges again (the knowledge may have changed)."""
    from concurrent.futures import ThreadPoolExecutor

    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.execution.document_pipeline import lambda_graph_loader
    from adapters.models.document_embeddings import DocumentEmbeddings
    from adapters.models.document_pipeline import document_client
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.repository import DynamoProjectRepository
    from adapters.persistence.search_backends import backend, search_index
    from adapters.persistence.source_store import DynamoSourceRepository
    from adapters.warehouse.analysis import source_query
    from application.documents.document_pipeline import DocumentPipeline
    from application.knowledge.knowledge_search import KnowledgeSearch
    from application.projects.repository import knowledge_languages

    settings = deployed_settings()
    searched = search_index(settings, search=True)
    if searched is None:
        sys.exit("The deployed API names no search index")
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    lookup = KnowledgeSearch(
        artifacts,
        searched,
        DocumentEmbeddings(settings.document_embedding_model, settings.document_embedding_region),
        settings.document_embedding_model,
        backend=backend(settings),
    )
    documents = DynamoDocumentRepository(settings.table_name)
    project_store = DynamoProjectRepository(settings.table_name)
    pipeline = DocumentPipeline(
        documents,
        S3DocumentFiles(settings.document_bucket),
        artifacts,
        DynamoKnowledgeRepository(settings.table_name),
        settings.llm_model_id,
        graph_loader=lambda_graph_loader(settings.graph_loader_function_name),
        query_factory=source_query,
        model_client=document_client,
        languages=lambda project_id: knowledge_languages(project_store, project_id),
        knowledge_lookup=lambda snapshot, text, kinds: lookup.lookup(snapshot, text, kinds, size=8),
        sources=DynamoSourceRepository(settings.table_name),
    )
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    totals = {"documents": 0, "accepted": 0, "proposed": 0, "unjudged": 0, "failed": 0}
    for project in projects:
        analyzed = [d for d in documents.list(project) if d.status == "analyzed"]
        if not args.apply:
            print(project, len(analyzed), "documents to link")
            totals["documents"] += len(analyzed)
            continue

        def one(document: Any) -> dict[str, Any]:
            try:
                if args.graph_only:
                    return pipeline.rewrite_graph(document.project_id, document.id)
                return pipeline.link_entities(document.project_id, document.id)
            except Exception as error:
                return {"document": document.id, "failed": f"{type(error).__name__}: {error}"}

        with ThreadPoolExecutor(max_workers=4) as pool:
            for said in pool.map(one, analyzed):
                print(project, json.dumps(said, ensure_ascii=False))
                if "failed" in said:
                    totals["failed"] += 1
                    continue
                totals["documents"] += "skipped" not in said
                for k in ("accepted", "proposed", "unjudged"):
                    totals[k] += said.get(k, 0)
    print(json.dumps(totals), "" if args.apply else "(dry run)")


def links_synonyms(args: argparse.Namespace) -> None:
    """The other names the project's documents give its knowledge items (links taken as
    the same, application.knowledge.link_synonyms) and the things several of them name that
    it holds no item of (link_clusters), listed; with --apply, proposed as pending change
    sets an editor applies or not. Proposed again, a name already proposed is again."""
    from knoria_ops import deployed_settings

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.documents.document_store import load_analysis
    from application.documents.entity_links import load_links
    from application.knowledge.change_store import new_change_set
    from application.knowledge.knowledge_store import load_snapshot
    from application.knowledge.link_clusters import proposed_terms
    from application.knowledge.link_synonyms import proposed_synonyms

    settings = deployed_settings()
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    active = DynamoKnowledgeRepository(settings.table_name).active(args.project)
    if active is None:
        sys.exit("The project has no knowledge applied")
    snapshot = load_snapshot(artifacts, active)
    files = S3DocumentFiles(settings.document_bucket)
    read = []
    for document in DynamoDocumentRepository(settings.table_name).list(args.project):
        if document.status != "analyzed" or not document.analysis_version:
            continue
        links = load_links(files, args.project, document.id, document.analysis_version)
        if links is not None:
            analysis = load_analysis(files, args.project, document.id, document.analysis_version)
            read.append((analysis, links))
    proposals = [
        *(
            [("문서가 쓰는 다른 이름", *proposed_synonyms(snapshot, read))]
            if args.only != "terms"
            else []
        ),
        *(
            [("여러 문서가 함께 말하는 것", *proposed_terms(snapshot, read))]
            if args.only != "synonyms"
            else []
        ),
    ]
    said: dict[str, int | str] = {}
    for title, changes, evidence in proposals:
        for n, change in enumerate(changes):
            print(title, change.model_dump_json(exclude_none=True)[:300], evidence.get(n, []))
        said[title] = len(changes)
        if not args.apply or not changes:
            continue
        change_set = new_change_set(
            args.project,
            changes,
            title=title,
            author="operator",
            base_version=snapshot.version,
            origin="document-links",
            evidence_by_change={n: [f"document:{d}" for d in ds] for n, ds in evidence.items()},
        )
        DynamoChangeRepository(settings.table_name).put(change_set)
        said[title] = f"{len(changes)} {change_set.id}"
    print(json.dumps(said, ensure_ascii=False), "" if args.apply else "(dry run)")


def hierarchy_propose(args: argparse.Namespace) -> None:
    """The business layer of the project's ontology proposed (core.knowledge.hierarchy):
    the broader concepts over the analysis's record kinds, from its concepts and the kinds
    its documents speak of; listed, and with --apply one pending change set."""
    from knoria_ops import deployed_settings

    from adapters.models.bedrock import model_client
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.documents.document_store import load_analysis
    from application.knowledge.change_store import new_change_set
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.hierarchy import propose

    settings = deployed_settings()
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    active = DynamoKnowledgeRepository(settings.table_name).active(args.project)
    if active is None:
        sys.exit("The project has no knowledge applied")
    snapshot = load_snapshot(artifacts, active)
    files = S3DocumentFiles(settings.document_bucket)
    kinds = []
    for document in DynamoDocumentRepository(settings.table_name).list(args.project):
        if document.status != "analyzed" or not document.analysis_version:
            continue
        analysis = load_analysis(files, args.project, document.id, document.analysis_version)
        labels = {c.name: c.label for c in analysis.class_proposals}
        kinds += [
            (labels.get(e.concept, e.concept), e.name)
            for e in analysis.entities
            if e.proposed_concept
        ]
    changes, evidence = propose(snapshot, kinds, model_client().converse, settings.llm_model_id)
    for n, change in enumerate(changes):
        print(change.model_dump_json(exclude_none=True)[:300], evidence.get(n, [])[:2])
    if not args.apply or not changes:
        print(json.dumps({"changes": len(changes)}), "" if args.apply else "(dry run)")
        return
    change_set = new_change_set(
        args.project,
        changes,
        title="온톨로지의 업무 개념 층",
        author="operator",
        base_version=snapshot.version,
        origin="hierarchy",
        evidence_by_change=evidence,
    )
    DynamoChangeRepository(settings.table_name).put(change_set)
    print(json.dumps({"changes": len(changes), "change_set": change_set.id}))


def graph_quality(args: argparse.Namespace) -> None:
    """The project's whole graph (the active knowledge's ontology and every analyzed
    document's graph, links included) validated against its SHACL quality shapes
    (application.knowledge.graph_quality): each shape's findings and a few examples;
    with --save, the report kept beside the knowledge version."""
    from knoria_ops import deployed_settings

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.repository import DynamoProjectRepository
    from application.knowledge.graph_quality import project_quality, report_key, summary
    from application.knowledge.knowledge_store import load_snapshot
    from application.projects.repository import knowledge_languages

    settings = deployed_settings()
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    active = DynamoKnowledgeRepository(settings.table_name).active(args.project)
    if active is None:
        sys.exit("The project has no knowledge applied")
    snapshot = load_snapshot(artifacts, active)
    languages = list(
        knowledge_languages(DynamoProjectRepository(settings.table_name), args.project)
    )
    found = project_quality(
        snapshot,
        languages,
        DynamoDocumentRepository(settings.table_name).list(args.project),
        S3DocumentFiles(settings.document_bucket).get_json,
    )
    for finding in found.findings:
        print(finding.shape, finding.count, finding.message, finding.examples[:3])
    if args.save:
        artifacts.put_json(report_key(args.project, snapshot.version), found.model_dump_json())
    print(json.dumps(summary(found), ensure_ascii=False))


def search_retokenize(args: argparse.Namespace) -> None:
    """LanceDB only: each project's records, documents' and knowledge's, given their keywords
    again from their own text after the search service's tokenizer changed (no embedding:
    the vectors stay). Without --apply, the projects it would rewrite."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.persistence.lance_search import LanceRetokenize
    from adapters.persistence.search_backends import backend
    from application.search.search_index import INDEXES

    settings = deployed_settings()
    if backend(settings) != "lancedb":
        sys.exit("The deployed search index is not LanceDB: nothing to retokenize")
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    retokenize = LanceRetokenize(settings.search_function_name)
    total = 0
    for project in projects:
        for name in INDEXES:
            if not args.apply:
                print(project, name, "(dry run)")
                continue
            count = retokenize(name, project)
            total += count
            print(project, name, count)
    print(json.dumps({"retokenized": total}), "" if args.apply else "(dry run)")


def knowledge_index(args: argparse.Namespace) -> None:
    """Each project's knowledge index against its active version: a line each (records to
    embed and put, to delete, already held). --apply: the operator worker brings each one
    behind to its active version (the worker's knowledge_index, as a question asks for)."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_function, deployed_settings, invoke_async, scan_all

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.search_backends import backend
    from application.knowledge.knowledge_search import KnowledgeSearch
    from application.knowledge.knowledge_store import load_snapshot
    from application.search.search_index import SearchIndex

    settings = deployed_settings()
    if not (backend(settings) and settings.knowledge_search):
        sys.exit("The deployed API searches no knowledge index (KNORIA_KNOWLEDGE_SEARCH)")
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)

    def no_embedding(_text: str, _purpose: str) -> list[float]:
        raise RuntimeError("Counted here; the worker embeds")

    search = KnowledgeSearch(
        artifacts,
        SearchIndex(),
        no_embedding,
        settings.document_embedding_model,
        backend=backend(settings),
    )
    worker = deployed_function("OperatorWorker") if args.apply else ""
    for project in projects:
        active = knowledge.active(project)
        if active is None:
            continue
        indexed = search.indexed_version(project)
        todo = search.pending(load_snapshot(artifacts, active))
        line = f"{project} v{active.version} indexed={indexed} {json.dumps(todo)}"
        if indexed == active.version and not todo["put"] and not todo["deleted"]:
            print(line, "up to date")
            continue
        if not args.apply:
            print(line, "(dry run)")
            continue
        done = invoke_async(worker, {"action": "knowledge_index", "project_id": project})
        print(line, "->", json.dumps(done))


def cases_index(args: argparse.Namespace) -> None:
    """Each project's confirmed cases whose words or records are not prepared for every
    language the project offers (a language added, a case kept before records were): a
    line each. --apply: the operator worker prepares each (verified_prepare), adding its
    missing words and records only; nothing of another case is touched."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_function, deployed_settings, invoke_async, scan_all

    from adapters.persistence.repository import DynamoProjectRepository
    from adapters.persistence.search_backends import backend
    from adapters.persistence.verified_store import DynamoVerifiedRepository
    from application.projects.repository import knowledge_languages

    settings = deployed_settings()
    if not (backend(settings) and settings.knowledge_search):
        sys.exit("The deployed API searches no knowledge index (KNORIA_KNOWLEDGE_SEARCH)")
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    cases = DynamoVerifiedRepository(settings.table_name)
    owners = DynamoProjectRepository(settings.table_name)
    worker = deployed_function("OperatorWorker") if args.apply else ""
    for project in projects:
        languages = set(knowledge_languages(owners, project))
        for case in cases.list(project):
            missing = sorted(languages - set(case.texts))
            line = (
                f"{project} {case.id} format={case.format} status={case.status} "
                f"missing={','.join(missing) or '-'} records={len(case.indexed)}"
            )
            if not missing and case.indexed:
                print(line, "up to date")
                continue
            if not args.apply:
                print(line, "(dry run)")
                continue
            done = invoke_async(
                worker,
                {"action": "verified_prepare", "project_id": project, "verified_id": case.id},
            )
            print(line, "->", json.dumps(done))


def backfill_search(
    documents: DocumentRepository,
    search: DocumentSearch,
    projects: Iterable[str],
    *,
    apply: bool,
) -> dict[str, int]:
    """search-backfill over these projects: a line per document to load (or loaded), and
    how many were loaded, left (changed meanwhile: its new analysis indexes itself) and
    failed (said with why; the next run tries it again)."""
    marker = search.indexed_as
    totals = {"documents": 0, "chunks": 0, "changed": 0, "failed": 0}
    for project in projects:
        for document in documents.list(project):
            if not (
                document.status == "analyzed"
                and document.analysis_version
                and document.search_indexed
                and document.search_index != marker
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
                or not documents.put_if_current(current.model_copy(update={"search_index": marker}))
            ):
                print(where, "changed meanwhile: left to its new analysis")
                totals["changed"] += 1
                continue
            print(where, f"{loaded} chunks")
            totals["documents"] += 1
            totals["chunks"] += loaded
    return totals


def search_smoke(args: argparse.Namespace) -> None:
    """After a deploy, the search collection as the document search uses it, on a synthetic
    project of its own (no customer data): two versions' chunks put, found by words and by
    meaning under the search's filter with the other version left out, deleted, and asked
    again. Writes and removes what it wrote."""
    import uuid

    from knoria_ops import deployed_settings

    from adapters.persistence.search_backends import search_index
    from application.search.search_index import (
        DOCUMENTS,
        All,
        Eq,
        In,
        SearchQuery,
        SearchRecord,
    )

    index = search_index(deployed_settings(), put=True, delete=True, search=True, visible=True)
    if index is None:
        sys.exit("The deployed API names no search index")
    project = f"project-smoke-{uuid.uuid4().hex[:12]}"
    records = [
        SearchRecord(
            f"{project}#document-smoke#{version}#0",
            {
                "project_id": project,
                "document_id": "document-smoke",
                "document_version": f"document-smoke#{version}",
                "analysis_version": version,
                "segment": 0,
                "start": 0,
                "end": 5,
                "source_sha256": "0" * 64,
                "text": f"재방문율 측정 기준 버전 {version}",
                "context": "smoke",
            },
            [1.0 if n == version else 0.0 for n in range(1024)],
        )
        for version in (1, 2)
    ]
    keys = [r.key for r in records]
    scope = All((Eq("project_id", project), In("document_version", ("document-smoke#2",))))
    query = index.search
    index.put(DOCUMENTS, records)
    try:
        visible = index.visible
        for _ in range(60):  # the collection's refresh: seconds
            if visible(DOCUMENTS, [keys[1]], scope):
                break
            time.sleep(2)
        else:
            sys.exit("search-smoke: the written chunk was not found by a search in 120 s")
        found = query(
            DOCUMENTS,
            SearchQuery(
                filter=scope,
                text="재방문율",
                text_fields=("text", "context"),
                vector=records[1].vector,
                size=3,
            ),
        )
        print("words", [(h.key, round(h.score, 4)) for h in found.words])
        print("meaning", [(h.key, round(h.score, 4)) for h in found.meaning])
        assert [h.key for h in found.words] == [keys[1]], "the filter's one version, by words"
        assert [h.key for h in found.meaning] == [keys[1]], "the filter's one version, by meaning"
        assert found.words[0].fields["source_sha256"] == "0" * 64
        assert "embedding" not in found.words[0].fields, "vectors are never returned"
    finally:
        index.delete(DOCUMENTS, keys)
    gone = All((Eq("project_id", project),))
    for _ in range(60):
        if not query(
            DOCUMENTS, SearchQuery(filter=gone, text="재방문율", text_fields=("text",))
        ).words:
            print("search-smoke: ok, its chunks deleted")
            return
        time.sleep(2)
    sys.exit(f"search-smoke: {project}'s chunks still answer after their deletion")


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


def knowledge_readiness(args: argparse.Namespace) -> None:
    """Read only: per project, what its active knowledge lacks that the deployed code
    expects (application.knowledge.readiness: a JSON column never read beyond keys, a
    registered definition without the formula its document writes, a version that does not
    say which documents gave its texts), and the step that brings each. Nothing is asked of a
    model, nothing written."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.expansion_store import DynamoExpansionRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.documents.formulas_backfill import backfill
    from application.knowledge.evidence import says_whose
    from application.knowledge.knowledge_store import load_snapshot
    from application.knowledge.readiness import REFRESHES, lacking

    settings = deployed_settings()
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    versions = DynamoKnowledgeRepository(settings.table_name)
    documents = DynamoDocumentRepository(settings.table_name)
    files = S3DocumentFiles(settings.document_bucket)
    records = DynamoExpansionRepository(settings.table_name)
    steps = {r.name: r for r in REFRESHES}
    for project in projects:
        active = versions.active(project)
        snapshot = load_snapshot(artifacts, active) if active is not None else None

        def due(project: str = project) -> int:
            counts = backfill(
                [project], documents, files, records, lambda _: None, apply=False,
                say=lambda _: None,
            )  # fmt: skip
            return int(counts[project]["due"])

        said = active is not None and says_whose(artifacts, project, active.version)
        found = lacking(snapshot, due, said)
        version = f"v{snapshot.version}" if snapshot is not None else "no knowledge"
        print(f"{project} {version}: {'ready' if not found else ''}")
        for name, what in found.items():
            print(f"  {name} (since {steps[name].since}): {', '.join(what[:8])}")
            print(f"    step: {steps[name].step.format(project=project)}")


def formulas_backfill(args: argparse.Namespace) -> None:
    """Once, after the deploy that keeps the formulas documents write (2026-12-08): each
    analyzed document's statements given the formula their segment writes, read by code,
    and its registered definitions the formula of theirs (application.documents.
    formulas_backfill). Without --apply it counts; nothing is asked of any model either way,
    and only definition rows are written."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.expansion_store import DynamoExpansionRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.documents.formulas_backfill import backfill
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.model import KnowledgeSnapshot

    settings = deployed_settings()
    if args.project:
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    versions = DynamoKnowledgeRepository(settings.table_name)

    def knowledge(project: str) -> KnowledgeSnapshot | None:
        active = versions.active(project)
        return load_snapshot(artifacts, active) if active is not None else None

    found = backfill(
        projects,
        DynamoDocumentRepository(settings.table_name),
        S3DocumentFiles(settings.document_bucket),
        DynamoExpansionRepository(settings.table_name),
        knowledge,
        apply=args.apply,
    )
    totals: dict[str, int] = {}
    for counts in found.values():
        for name, n in counts.items():
            totals[name] = totals.get(name, 0) + n
    print(json.dumps(totals), "" if args.apply else "(dry run)")


def document_words(args: argparse.Namespace) -> None:
    """Right before the deploy that keeps which documents gave each text of the knowledge
    (evidence.EvidenceLedger.words), and once more right after it: found again, for the version
    each project is on, in the changes it was made by. Until then a member kept to part of the
    data is shown no text a change ever wrote, a person's included. The next version published
    says it too, and so does an owner who saves a member's limits. No model is asked; again is
    free. One project that cannot be read is named, and the rest are done."""
    from boto3.dynamodb.conditions import Attr as MetaAttr
    from knoria_ops import deployed_settings, scan_all

    from adapters.persistence.repository import DynamoProjectRepository
    from application.knowledge.evidence import counted, says_whose
    from application.knowledge.knowledge_store import load_snapshot
    from ops.knowledge import evidence_review

    settings = deployed_settings()
    if args.project:
        if DynamoProjectRepository(settings.table_name).get(args.project) is None:
            sys.exit(f"there is no project {args.project}")
        projects = [args.project]
    else:
        table = boto3.resource("dynamodb").Table(settings.table_name)
        metas = scan_all(
            table, FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK"
        )
        projects = sorted(m["PK"].removeprefix("PROJECT#") for m in metas)
    review = evidence_review(settings)
    lacking, failed = 0, []
    for project in projects:
        try:
            active = review.knowledge.active(project)
            if active is None or says_whose(review.artifacts, project, active.version):
                continue
            lacking += 1
            snapshot = load_snapshot(review.artifacts, active)
            ledger = review.keep(active) if args.apply else review.kept(active, snapshot)
        except Exception as error:
            failed.append(project)
            print(f"{project}: {type(error).__name__}: {error}")
            continue
        texts, unnamed = counted(ledger, snapshot)
        print(
            f"{project} v{active.version}:",
            "said now," if args.apply else "does not say,",
            f"{texts} text(s) in documents' words, {unnamed} of a document nothing names",
        )
    print(f"{lacking} of {len(projects)} project(s)", "" if args.apply else "(dry run)")
    if failed:
        sys.exit(f"{len(failed)} project(s) could not be read: {', '.join(failed)}")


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
