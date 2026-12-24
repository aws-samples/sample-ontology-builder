"""Operator commands against the deployed stack, using the same code paths as the API.

    uv run python scripts/knoria_ops.py sources
    uv run python scripts/knoria_ops.py analyze <project_id> <source_id> [--wait] [--candidate]
    uv run python scripts/knoria_ops.py run <project_id> <run_id>
    uv run python scripts/knoria_ops.py republish <project_id> <run_id>
    uv run python scripts/knoria_ops.py scope-probe <project_id> <source_id> <inside> <outside>
        [--partition KEY=VALUE ...]
    uv run python scripts/knoria_ops.py ask <project_id> "<question>" ["<question>" ...]
    uv run python scripts/knoria_ops.py live-env   # env for a local API over deployed data
    uv run python scripts/knoria_ops.py evaluate <project_id> <cases.jsonl> [--out results.json]
        [--version <n>]
    uv run python scripts/knoria_ops.py probe <project_id> [--out r.json] [--version <n>]
    uv run python scripts/knoria_ops.py replay <report.json> [--version <n>] [--cases c.jsonl]
        [--out replay.json]
    uv run python scripts/knoria_ops.py versions <project_id>
    uv run python scripts/knoria_ops.py diff-versions <project_id> <a> <b>
    uv run python scripts/knoria_ops.py compare-versions <project_id> <active> <candidate>
    uv run python scripts/knoria_ops.py promote <project_id> <version> --reason "<why>"
        [--evaluation <key> ...] [--compare <active-key> <candidate-key>] [--by <who>]
        [--force]
    uv run python scripts/knoria_ops.py discard <project_id> <version> --reason "<why>"
    uv run python scripts/knoria_ops.py carried <project_id> <active> <candidate>
    uv run python scripts/knoria_ops.py gold-sheet <questions.json|jsonl> --out <cases.jsonl>
    uv run python scripts/knoria_ops.py accept-proposal <project_id> <metric_id> [--by <who>]
    uv run python scripts/knoria_ops.py apply-edits <project_id> <edits.json> --title "<why>"
        [--by <who>] [--check]   # a person's edits (terms, joins ...), as the API applies them
    uv run python scripts/knoria_ops.py partitions <project_id> [--budget-gib 2] [--propose]
        [--by <who>]   # whether each family is one population in parts; --propose: review
    uv run python scripts/knoria_ops.py same-rows <project_id> [--budget-gib 2] [--apply]
        [--by <who>]   # which relationships reach one row; --apply: a version that knows it
    uv run python scripts/knoria_ops.py golden-capture <project_id>... --out <capture.jsonl>
    uv run python scripts/knoria_ops.py document <project_id> <file> [--by <sub>]
    uv run python scripts/knoria_ops.py csp-reports [--hours 24]   # read-only: Logs Insights
    uv run python scripts/knoria_ops.py cost [--days 7]   # read-only: questions' spend by day
    uv run python scripts/knoria_ops.py hold-conversations [--apply]  # counts; --apply writes
    uv run python scripts/knoria_ops.py index-pending [--apply]       # counts; --apply writes
    uv run python scripts/knoria_ops.py search-backfill [--project <id>] [--apply]  # likewise
    uv run python scripts/knoria_ops.py search-cards [--project <id>] [--apply]  # likewise
    uv run python scripts/knoria_ops.py about-backfill [--project <id>] [--apply]  # likewise
    uv run python scripts/knoria_ops.py search-smoke   # writes and deletes a synthetic two
    uv run python scripts/knoria_ops.py search-retokenize [--project <id>] [--apply]  # LanceDB:
        keywords cut again from each record's text after a tokenizer change (no embedding)
    uv run python scripts/knoria_ops.py knowledge-index [--project <id>] [--apply]  # counts;
        --apply has the operator worker bring each project's knowledge index up to date
    uv run python scripts/knoria_ops.py cases-index [--project <id>] [--apply]  # counts;
        --apply has the operator worker prepare each confirmed case's missing words and records
    uv run python scripts/knoria_ops.py texts-backfill [--project <id>] [--apply]  # counts;
        --apply asks the project's model for words missing in its languages and writes them
    uv run python scripts/knoria_ops.py formulas-backfill [--project <id>] [--apply]  # counts;
        --apply carries the formulas documents write (read by code) onto their definitions
    uv run python scripts/knoria_ops.py document-words [--project <id>] [--apply]  # counts;
        --apply says which documents gave each text of the knowledge each project is on
    uv run python scripts/knoria_ops.py knowledge-readiness [--project <id>]  # read-only: what
        each project's knowledge lacks that the deployed code expects, and the step for it
    uv run python scripts/knoria_ops.py fallthroughs [<project_id>] [--since 7d|24h|<iso>]
        [--code 'plan.*'] [--merge]   # read-only: why the QuerySpec passed questions on
    uv run python scripts/knoria_ops.py leftovers [--out docs/local/deletion-dryrun-<date>.txt]
    uv run python scripts/knoria_ops.py delete-leftovers --from <dry-run .txt|.json> [--confirm]
    uv run python scripts/knoria_ops.py inventory <project_id> <source_id> --out <tables.json>
    uv run python scripts/knoria_ops.py warehouse-copy <step> <import_id> [...]
    uv run python scripts/knoria_ops.py file-import attach <project_id> --plan <plan.json>
        --state <state.json> [--only <name> ...] [--parallel 2] [--retry]
    uv run python scripts/knoria_ops.py file-import source <project_id> --state <state.json>
        --name "<source>" [--check] [--by <who>]
    uv run python scripts/knoria_ops.py web-probe <start_url> --out docs/local/web-probe/<host>/
        [--sections a,b] [--max-pages N] [--preview-only]   # no AWS, no model call

`leftovers` only reads: what projects that are not active left in each store, written
as a report (.txt) and the exact list the deletion takes (.json beside it), both under
a gitignored folder since they name the customer's files and tables.
`delete-leftovers --confirm` deletes exactly what that list names, nothing it does not.

replay compiles the QuerySpecs an evaluation (or probe) report kept with the deployed
code, over the knowledge version the report read (or --version), runs them read-only
within the question scan limit, and compares each with the recorded answer and the gold
run now: "same spec, different result" is what changed since the report. A report that
kept no gold SQL takes it from --cases.

A candidate (analyze --candidate) is published beside the active version: questions keep
the active one while evaluate/probe --version read the candidate. promote makes it active
and keeps the version it replaced, which promoting again rolls back to; it refuses when a
version was published since the candidate was made (republish its run first), unless
--force. discard marks it discarded; its files stay. compare-versions scores the active
version's evaluation and the candidate's under one condition (the paths both ran for
every case, Ontop among them: it serves a candidate's mapping too), each answer judged by
the comparison by type (match_v2) where its report read it so, from report files or
their S3 keys; promote --compare keeps that comparison, its condition included, in the
promotion record.

An evaluation case is one JSON line: {"id", "question", "gold_sql", "gold_by", "as_of",
"tags", "notes"} (docs/engineering/evaluation.md). A case without gold_sql is listed, not scored.

Settings are read from the deployed API function's environment, so the script acts
on exactly what the API sees. Runs with the operator's AWS credentials (AWS_PROFILE).

Each group of commands is a module of ops/ (its docstring lists them), each command a
function of its own; main() only parses and runs the one named. The helpers here reach
the deployed stack (its functions and log groups by name, its settings, an invocation
synchronous or not, a scan to its last page): the commands, and other scripts, use them.
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from ops import (
    analysis,
    copying,
    evaluation,
    files,
    knowledge,
    leftovers,
    prompts,
    questions,
    stack,
    versions,
    web,
)

# Importable from here, as before the commands had modules of their own (tests read them).
from ops.copying import _copy_run as _copy_run
from ops.copying import count_differences as count_differences
from ops.copying import differing as differing
from ops.evaluation import billing_lines as billing_lines
from ops.evaluation import independence_lines as independence_lines
from ops.evaluation import replay_lines as replay_lines
from ops.evaluation import write_report as write_report
from ops.knowledge import stamped_edits as stamped_edits
from ops.questions import since_ms as since_ms
from ops.versions import version_line as version_line

if TYPE_CHECKING:
    from application.settings import Settings

# Each group's commands, added to the parser in this order.
GROUPS = (
    analysis,
    questions,
    evaluation,
    knowledge,
    leftovers,
    versions,
    copying,
    files,
    stack,
    web,
    prompts,
)


def deployed_function(prefix: str) -> str:
    from stack_resources import stack_resource

    return stack_resource("AWS::Lambda::Function", prefix)


def invoke(function: str, payload: dict[str, Any]) -> dict[str, Any]:
    # A synchronous run lasts up to the worker's 15 minutes; a retry would start it again.
    config = Config(read_timeout=900, retries={"total_max_attempts": 1})
    response = boto3.client("lambda", config=config).invoke(
        FunctionName=function, Payload=json.dumps(payload).encode()
    )
    body: dict[str, Any] = json.loads(response["Payload"].read())
    if "FunctionError" in response:
        sys.exit(f"{function} failed: {body}")
    return body


# What an asynchronous invocation may carry (Lambda's limit is 256 KB), and how long it is
# waited for: the worker's 15 minutes, its queue, and a margin.
ASYNC_PAYLOAD = 250_000
ASYNC_WAIT = 1500


def invoke_async(function: str, payload: dict[str, Any], *, poll: float = 10.0) -> dict[str, Any]:
    """The worker run as invoke does, without holding a connection open while it runs: an
    asynchronous invocation, its result kept by the worker under ops-results/ and polled
    for (a synchronous response held ten minutes open can be lost with the worker done)."""
    import uuid

    from adapters.persistence.artifacts import S3ArtifactStore
    from application.artifacts import ArtifactNotFound

    key = f"ops-results/{datetime.now(UTC):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:8]}.json"
    body = json.dumps({**payload, "result_key": key}).encode()
    if len(body) > ASYNC_PAYLOAD:  # too large to queue: run synchronously, as before
        print(f"{len(body)} bytes: over {ASYNC_PAYLOAD}, invoked synchronously", file=sys.stderr)
        return invoke(function, payload)
    lambdas = boto3.client("lambda")
    # Where the invoked function keeps it: its own bucket, read from its configuration (no
    # Settings here: a command may run before load_deployed_settings).
    config = lambdas.get_function_configuration(FunctionName=function)
    store = S3ArtifactStore(config["Environment"]["Variables"]["KNORIA_ARTIFACT_BUCKET"])
    lambdas.invoke(FunctionName=function, InvocationType="Event", Payload=body)
    waited = 0.0
    while waited < ASYNC_WAIT:
        time.sleep(poll)
        waited += poll
        try:
            kept: dict[str, Any] = json.loads(store.get_json(key))
        except ArtifactNotFound:
            continue  # not done yet
        store.delete(key)
        if kept.get("raised"):
            sys.exit(f"{function} failed: {kept['failed']}")
        return kept
    sys.exit(f"{function}: no result under {key} after {ASYNC_WAIT}s")


def load_deployed_settings() -> None:
    function = deployed_function("ApiFunction")
    env = boto3.client("lambda").get_function_configuration(FunctionName=function)["Environment"][
        "Variables"
    ]
    os.environ.update({k: v for k, v in env.items() if k.startswith("KNORIA_")})


def deployed_settings() -> Settings:
    """The settings as the deployed API reads them: its KNORIA_* environment, loaded."""
    from application.settings import get_settings

    load_deployed_settings()
    return get_settings()


def asked_questions(project: str | None, since: int) -> list[Any]:
    """The deployed store's questions asked since `since` (epoch ms): of one project, or
    of every project (read only)."""
    from boto3.dynamodb.conditions import Attr

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.question_store import DynamoQuestionRepository
    from application.settings import get_settings as deployed_settings

    load_deployed_settings()
    kept_in = deployed_settings()
    stored = DynamoQuestionRepository(kept_in.table_name, S3ArtifactStore(kept_in.artifact_bucket))
    if project:
        projects = [project]
    else:
        table = boto3.resource("dynamodb").Table(kept_in.table_name)
        metas = scan_all(table, FilterExpression=Attr("SK").eq("META"), ProjectionExpression="PK")
        projects = [m["PK"].removeprefix("PROJECT#") for m in metas]
    return [
        q for p in projects for q in stored.list(p, 5000) if q.asked_at.timestamp() * 1000 >= since
    ]


def scan_all(table: Any, **scan: Any) -> list[dict[str, Any]]:
    """Every item a DynamoDB scan returns, page after page: one call reads one page (up to
    1 MB), and a table grown past it holds items no single page lists."""
    items: list[dict[str, Any]] = []
    while True:
        page = table.scan(**scan)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return items
        scan = {**scan, "ExclusiveStartKey": page["LastEvaluatedKey"]}


def deployed_log_group(prefix: str) -> str:
    from stack_resources import stack_resource

    return stack_resource("AWS::Logs::LogGroup", prefix)


def build_parser() -> argparse.ArgumentParser:
    """Every command, each with the function that runs it (its `handler`)."""
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    for group in GROUPS:
        group.add(commands)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    handler: Callable[[argparse.Namespace], None] = args.handler
    handler(args)


if __name__ == "__main__":
    # The commands import their helpers from knoria_ops where they run: run as a script,
    # that is this module (__main__), not a second copy of it.
    sys.modules.setdefault("knoria_ops", sys.modules[__name__])
    main()
