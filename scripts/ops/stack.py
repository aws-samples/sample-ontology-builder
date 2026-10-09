"""The deployed stack itself: the environment a local API runs in over its data, what
questions cost, the CSP reports browsers sent, and the once-only migrations around a
deploy (index-pending, hold-conversations): counted, written with --apply."""

import argparse
import json
import os
import shlex
import sys
import time
from typing import Any

import boto3

from ops import Commands


def add(commands: Commands) -> None:
    commands.add_parser("live-env").set_defaults(handler=live_env)
    cost = commands.add_parser("cost")
    cost.add_argument("--days", type=int, default=7)
    cost.set_defaults(handler=question_cost)
    index = commands.add_parser("index-pending")
    index.add_argument("--apply", action="store_true", help="write; without, only count")
    index.set_defaults(handler=index_pending_changes)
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

    def dollars(usd: float | None, unpriced: int) -> str:
        said = f"${usd:.2f}" if usd is not None else "-"
        return f"{said} (+{unpriced} unpriced)" if unpriced else said

    print(f"{'day':10}  {'path':10} {'model':48} {'uses':>5} {'usd':>9} {'cache written':>14}")
    for row in rows:
        print(
            f"{row.day:10}  {row.engine:10} {row.model:48} {row.uses:>5}"
            f" {dollars(row.usd, row.unpriced):>9} {row.written:>14,}"
        )
    print(f"\nby model, the last {args.days} days:")
    for name in sorted({r.model for r in rows}):
        of = [r for r in rows if r.model == name]
        priced = [r.usd for r in of if r.usd is not None]
        total = sum(priced) if priced else None
        uses, unpriced = sum(r.uses for r in of), sum(r.unpriced for r in of)
        print(f"  {name:48} {uses:>5} uses  {dollars(total, unpriced)}")
    known = [r.usd for r in rows if r.usd is not None]
    unknown = sum(r.unpriced for r in rows)
    print(
        f"{sum(r.uses for r in rows)} uses, ${sum(known):.2f}"
        + (f" and {unknown} unpriced" if unknown else "")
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
