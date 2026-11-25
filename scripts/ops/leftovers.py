"""What projects that are not active left in each store: listed (leftovers, read only)
as a report (.txt) and the exact list the deletion takes (.json beside it), both under a
gitignored folder since they name the customer's files and tables; and deleted
(delete-leftovers --confirm), exactly what that list names, nothing it does not."""

import argparse
import json
import os
import subprocess
import sys
import time
from typing import TYPE_CHECKING, Any

import boto3

from ops import Commands

if TYPE_CHECKING:
    from application.settings import Settings


def add(commands: Commands) -> None:
    leftovers = commands.add_parser("leftovers")
    leftovers.add_argument(
        "--out", default=time.strftime("docs/local/deletion-dryrun-%Y-%m-%d.txt")
    )
    leftovers.set_defaults(handler=list_leftovers)
    delete_leftovers = commands.add_parser("delete-leftovers")
    delete_leftovers.add_argument("--from", dest="listed", required=True)
    delete_leftovers.add_argument("--confirm", action="store_true")
    delete_leftovers.add_argument(
        "--log", default=time.strftime("docs/local/deletion-log-%Y%m%dT%H%M%S.jsonl")
    )
    delete_leftovers.set_defaults(handler=delete_listed)


def ignored(path: str) -> None:
    """The listing names the customer's files and tables: never where git would take it."""
    if subprocess.run(["git", "check-ignore", "-q", path], check=False).returncode != 0:
        sys.exit(f"{path} is not ignored by git: write it under docs/local/")


def _stores() -> tuple[Settings, str, Any]:
    """The deployed settings, the account, and the table, as both commands read them."""
    from knoria_ops import deployed_settings

    settings = deployed_settings()
    account = boto3.client("sts").get_caller_identity()["Account"]
    table = boto3.resource("dynamodb").Table(settings.table_name)
    return settings, account, table


def list_leftovers(args: argparse.Namespace) -> None:
    from adapters.persistence.leftovers import Stores, discover, render
    from adapters.warehouse.project_deletion import athena_executions
    from application.projects.project_deletion import Place, project_places, split_s3

    settings, account, table = _stores()
    stores = Stores(
        account=account,
        region=boto3.session.Session().region_name or "",
        table=settings.table_name,
        artifact_bucket=settings.artifact_bucket,
        document_bucket=settings.document_bucket,
        datalake_bucket=settings.datalake_bucket,
        csv_query_output=settings.csv_query_output,
        workgroup=settings.csv_workgroup,
    )
    output = Place(*split_s3(settings.csv_query_output)) if settings.csv_query_output else None
    manifest = discover(
        stores,
        project_places(
            settings.artifact_bucket,
            settings.document_bucket,
            settings.datalake_bucket,
            settings.csv_query_output,
        ),
        output,
        boto3.client("s3"),
        table,
        boto3.client("glue"),
        athena_executions(settings.csv_workgroup),
    )
    listing = args.out.removesuffix(".txt") + ".json"
    for path in (args.out, listing):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        ignored(path)
    with open(listing, "w", encoding="utf-8") as out:
        json.dump(manifest, out, ensure_ascii=False, indent=1)
    report = render(manifest, listing)
    with open(args.out, "w", encoding="utf-8") as out:
        out.write(report)
    print(report)
    print(f"report -> {args.out}\nlist   -> {listing}")


def delete_listed(args: argparse.Namespace) -> None:
    from adapters.execution import lambdas
    from adapters.persistence.leftovers import Deleter, load_manifest, render

    settings, account, table = _stores()
    manifest = load_manifest(args.listed)
    print(render(manifest, args.listed))
    if not args.confirm:
        sys.exit("nothing deleted: run again with --confirm to delete exactly the list above")
    ignored(args.log)
    os.makedirs(os.path.dirname(args.log) or ".", exist_ok=True)
    graph = settings.graph_loader_function_name
    with open(args.log, "a", encoding="utf-8") as log:

        def write(line: dict[str, Any]) -> None:
            log.write(json.dumps(line, ensure_ascii=False) + "\n")
            log.flush()
            print(line)

        Deleter(
            account,
            boto3.client("s3"),
            table,
            boto3.client("glue"),
            write,
            drop_graphs=(
                # A leftover's records may be gone: its graphs are found by reading Neptune.
                (
                    lambda p: lambdas.call(
                        graph, {"project_id": p, "drop": [], "scan": True}, read_timeout=900
                    )
                )
                if graph
                else None
            ),
        ).run(manifest)
    print(f"log -> {args.log}")
