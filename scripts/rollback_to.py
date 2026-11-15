"""Roll the app back to an earlier release, with no knowledge candidate left waiting.

    mise run rollback-to <ref> <tree> [--dry-run]

A release before candidate versions reads a candidate as a version like any other, and
its analysis numbers a new version after the active one, where a candidate waits: it
must not meet one. So, in order:

0. The release deployed is known: the commit deploy-app stamped on the API function,
   the deployed-app tag agreeing (scripts/deployed_commit.py), or, for one deployed before
   the stamp, the operator's --running REF. <ref> must not be it.
1. <tree> must be a clean checkout of <ref> (a worktree made for it: `git worktree add
   <tree> <ref>`), or nothing happens: the deploy is of exactly that commit.
   A target without relationship-choice readers cannot meet a waiting choice or an
   unfinished reply to one. This is checked before any candidate is discarded.
2. Every project's active knowledge version must be of a form of the Ontop mapping the
   release rolled back to reads (scripts/mapping_format.py): otherwise its Ontop path
   would fail on every question. Refused, nothing touched, with the promote of each
   project to its newest earlier version of a form it reads.
3. No candidate analysis may be running (it would publish a candidate after step 3, and
   the release rolled back to would make it active): refused, nothing discarded.
4. Every waiting candidate of every project is discarded, recorded (by "rollback", the
   reason naming <ref>), and listed; its files are kept. Listed again: one still
   waiting refuses the rollback.
5. <ref>'s own deploy-app runs in <tree>, through its gates (the model smoke check on
   that commit, the deploy environment check, a clean HEAD).
   Once it has deployed, deployed-app is moved to <ref>'s commit.

--dry-run checks steps 0-3, lists what step 4 would discard and stops. Runs with the operator's AWS
credentials (AWS_PROFILE), the settings read from the deployed API function.
"""

import argparse
import ast
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr


class Refused(Exception):
    pass


def _git(tree: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(tree), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


MCP_AUTHORIZATION_SERVER = "packages/apps/mcp/src/knoria_mcp/oauth_lambda.py"


def mcp_authorization_floor(tree: Path, running: str) -> None:
    """Refuse a target from before Knoria issued its own MCP tokens, once the running
    release does (2026-11-15). Such a target brings back Cognito MCP tokens, the shared
    Cognito MCP client and the API's Cognito client IAM (MCP-AUTHORIZATION-DESIGN §10)."""
    if not running or (tree / MCP_AUTHORIZATION_SERVER).is_file():
        return
    try:
        _git(tree, "cat-file", "-e", f"{running}^{{commit}}")
    except subprocess.CalledProcessError as error:
        raise Refused(
            f"Cannot verify the MCP authorization floor: {running[:12]} is not in "
            f"{tree}'s repository; nothing changed"
        ) from error
    try:
        _git(tree, "cat-file", "-e", f"{running}:{MCP_AUTHORIZATION_SERVER}")
    except subprocess.CalledProcessError:
        return
    raise Refused(
        "The running release issues Knoria's own MCP tokens; this target predates them and "
        "would accept Cognito MCP tokens again. Roll back to a release with the MCP "
        "authorization server; nothing changed."
    )


def check_tree(ref: str, tree: Path) -> str:
    """The commit `tree` holds, if it is a clean checkout of `ref`."""
    if not (tree / ".git").exists():
        raise Refused(f"{tree} is not a checkout: git worktree add {tree} {ref}")
    try:
        wanted = _git(tree, "rev-parse", "--verify", f"{ref}^{{commit}}")
    except subprocess.CalledProcessError as error:
        raise Refused(f"{ref} is not a commit of {tree}'s repository") from error
    head = _git(tree, "rev-parse", "HEAD")
    if head != wanted:
        raise Refused(f"{tree} holds {head[:12]}, not {ref} ({wanted[:12]})")
    if _git(tree, "status", "--porcelain", "--untracked-files=normal"):
        raise Refused(f"{tree} has uncommitted or untracked files")
    return head


def _items(table_name: str, prefix: str) -> list[dict[str, Any]]:
    table = boto3.resource("dynamodb").Table(table_name)
    query: dict[str, Any] = {
        "FilterExpression": Attr("SK").begins_with(prefix),
        "ConsistentRead": True,
    }
    items: list[dict[str, Any]] = []
    while True:
        page = table.scan(**query)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return items
        query["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def source_storage_reader(tree: Path) -> bool:
    serializer = tree / "packages/application/projects/source_serialization.py"
    reader = tree / "packages/adapters/persistence/source_store.py"
    return (
        serializer.exists()
        and reader.exists()
        and 'FORMAT = "source-tables-v1"' in serializer.read_text()
        and "source_serialization.unpack" in reader.read_text()
    )


def relationship_choice_reader(tree: Path) -> bool:
    """Read the release's explicit v1 reader promise without executing target code.

    An unversioned target is treated as unsupported even if old implementation names
    happen to match. It can still pass the rollback gate once no active choice uses v1.
    """
    return 1 in reader_versions(tree, "RELATIONSHIP_CHOICE_READER_VERSIONS")


def reader_versions(tree: Path, name: str, *, ref: str = "") -> tuple[int, ...]:
    """Read literal capabilities from a checkout or a git object, never importing it."""
    try:
        source = "packages/application/reader_features.py"
        text = _git(tree, "show", f"{ref}:{source}") if ref else (tree / source).read_text("utf-8")
        module = ast.parse(text)
        declarations: dict[str, Any] = {}
        value: ast.expr | None
        for node in module.body:
            if (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                continue  # module documentation, never executable expressions
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign):
                targets, value = [node.target], node.value
            else:
                return ()
            if value is None or any(not isinstance(target, ast.Name) for target in targets):
                return ()
            literal = ast.literal_eval(value)
            for target in targets:
                assert isinstance(target, ast.Name)
                if target.id in declarations:
                    return ()
                declarations[target.id] = literal
        versions = declarations.get(name)
    except OSError, UnicodeError, SyntaxError, ValueError, TypeError, subprocess.CalledProcessError:
        return ()
    if (
        not isinstance(versions, tuple)
        or not all(type(version) is int and version > 0 for version in versions)
        or len(set(versions)) != len(versions)
    ):
        return ()
    return versions


def membership_reader(tree: Path, *, ref: str = "") -> bool:
    return 1 in reader_versions(tree, "MEMBERSHIP_READER_VERSIONS", ref=ref)


QuestionBody = Callable[[str], str | bytes]


def s3_question_body(bucket: str) -> QuestionBody:
    """Read a complete question; absence and transport errors are never empty history."""
    s3 = boto3.client("s3")

    def read(key: str) -> bytes:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"]
        try:
            data: bytes = body.read()
            return data
        finally:
            body.close()

    return read


def _has_selected_path(value: Any) -> bool:
    if isinstance(value, dict):
        return bool(value.get("via")) or any(_has_selected_path(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_selected_path(v) for v in value)
    return False


def _has_relationship_choice(question: dict[str, Any]) -> bool:
    answer = question.get("answer") or {}
    if not isinstance(answer, dict):
        raise ValueError("unreadable answer")
    clarification = answer.get("clarification") or {}
    if not isinstance(clarification, dict):
        raise ValueError("unreadable clarification")
    options = clarification.get("options") or []
    if not isinstance(options, list) or any(not isinstance(option, dict) for option in options):
        raise ValueError("unreadable options")
    return (
        any(option.get("join_path") is not None for option in options)
        or _has_selected_path(answer.get("spec"))
        or _has_selected_path(question.get("planned"))
    )


def pending_relationship_choices(
    table_name: str, tree: Path, read_body: QuestionBody | None = None
) -> int:
    """Read raw records so an old model cannot silently discard new choice metadata."""
    if relationship_choice_reader(tree):
        return 0
    try:
        questions: dict[tuple[str, str], dict[str, Any]] = {}
        for row in _items(table_name, "QUESTION#"):
            project = str(row["PK"]).removeprefix("PROJECT#")
            ident = str(row["SK"]).removeprefix("QUESTION#")
            if "body_key" in row:
                key = row["body_key"]
                if read_body is None or not isinstance(key, str) or not key:
                    raise ValueError("no complete question reader")
                encoded = read_body(key)
            else:
                encoded = row["question"]
            value = json.loads(encoded)
            if (
                not isinstance(value, dict)
                or value.get("id") != ident
                or value.get("project_id") != project
                or value.get("status")
                not in {
                    "running",
                    "pending",
                    "queued",
                    "needs_clarification",
                    "split",
                    "answered",
                    "not_answerable",
                    "failed",
                    "chat",
                    "cancelled",
                    "clarified",
                }
            ):
                raise ValueError("unreadable question")
            questions[(project, ident)] = value
        active = {"running", "pending", "queued", "needs_clarification"}
        role_sources = {key for key, value in questions.items() if _has_relationship_choice(value)}

        def uses_role(key: tuple[str, str], seen: frozenset[tuple[str, str]]) -> bool:
            if key not in questions or key in seen:
                raise ValueError("reply history is missing or cyclic")
            if key in role_sources:
                return True
            question = questions[key]
            references = []
            reply = question.get("term_answer")
            if reply is not None:
                if not isinstance(reply, dict) or not isinstance(reply.get("question_id"), str):
                    raise ValueError("unreadable reply")
                references.append(reply["question_id"])
            parent = question.get("parent_id")
            if parent:
                if not isinstance(parent, str):
                    raise ValueError("unreadable split parent")
                references.append(parent)
            return any(uses_role((key[0], ref), seen | {key}) for ref in references)

        return sum(
            uses_role(key, frozenset())
            for key, question in questions.items()
            if question["status"] in active
        )
    except Exception as error:
        raise Refused(
            "Cannot verify pending relationship choices from complete question records; "
            "nothing changed. Restore readable history or use a "
            "relationship-choice-compatible target."
        ) from error


def unreadable_storage(table_name: str, tree: Path) -> list[str]:
    """Read raw inventory so missing S3 artifacts cannot bypass the rollback guard."""
    supported = {"source-tables-v1"} if source_storage_reader(tree) else set()
    problems = []
    for row in _items(table_name, "SOURCE#"):
        value = json.loads(row.get("source", "{}"))
        if value.get("source_storage") and value["source_storage"] not in supported:
            problems.append(
                f"{row['PK']}/{row['SK']}: {value['source_storage']} "
                "needs the compatible source reader"
            )
    eraser = tree / "packages/adapters/persistence/project_deletion.py"
    if not eraser.exists() or "PROJECT_GRAPH#" not in eraser.read_text():
        for row in [*_items(table_name, "HEAD#"), *_items(table_name, "JOB#")]:
            if str(row.get("PK", "")).startswith("PROJECT_GRAPH#"):
                problems.append(
                    "Project graph records require a rollback target that erases graph partitions"
                )
                break
    return problems


def waiting(table_name: str) -> list[Any]:
    """Every project's candidate versions still waiting."""
    from application.knowledge.knowledge_store import KnowledgeVersion

    found = [
        KnowledgeVersion.model_validate_json(i["knowledge"])
        for i in _items(table_name, "KNOWLEDGE#v")
    ]
    return sorted(
        (v for v in found if v.status == "candidate"), key=lambda v: (v.project_id, v.version)
    )


# (project, version) -> the form of its Ontop mapping.
FormatOf = Callable[[str, int], int]


def s3_format(bucket: str) -> FormatOf:
    """The form published beside a version's mapping; none published: the first."""
    import json

    from core.knowledge.ontop_rows import MAPPING_FORMAT_FILE

    s3 = boto3.client("s3")

    def format_of(project: str, version: int) -> int:
        key = f"projects/{project}/knowledge/v{version:04d}/{MAPPING_FORMAT_FILE}"
        try:
            body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        except s3.exceptions.NoSuchKey:
            return 1
        return int(json.loads(body)["format"])

    return format_of


def unreadable(table_name: str, reads: tuple[int, ...], format_of: FormatOf) -> list[str]:
    """For each project whose active version's mapping the release does not read, what
    to do first: promote its newest earlier published version of a form it reads."""
    from application.knowledge.knowledge_store import KnowledgeVersion

    versions = [
        KnowledgeVersion.model_validate_json(i["knowledge"])
        for i in _items(table_name, "KNOWLEDGE#v")
    ]
    todo = []
    for item in sorted(_items(table_name, "KNOWLEDGE#active"), key=lambda i: i["PK"]):
        project, active = item["PK"].removeprefix("PROJECT#"), int(item["version"])
        form = format_of(project, active)
        if form in reads:
            continue
        earlier = sorted(
            (
                v.version
                for v in versions
                if v.project_id == project
                and v.version < active
                and v.status == "published"
                and format_of(project, v.version) in reads
            ),
            reverse=True,
        )
        todo.append(
            f"{project} v{active} (mapping form {form}): "
            + (
                f"uv run python scripts/knoria_ops.py promote {project} {earlier[0]}"
                f' --reason "rollback: mapping form {form} not read by the release"'
                if earlier
                else "no earlier version of a form it reads: republish it with that release"
            )
        )
    return todo


def running_candidates(table_name: str) -> list[Any]:
    """Candidate analyses still running: each would publish a candidate later."""
    from datetime import UTC, datetime

    from application.analysis import deadlines
    from application.analysis.analysis_store import AnalysisRun
    from application.analysis.republish import PublicationJob

    runs = [AnalysisRun.model_validate_json(i["run"]) for i in _items(table_name, "ANALYSIS#")]
    # Read as the API reads it: one past its deadline stopped for certain and publishes
    # nothing later, so it does not hold the rollback (a stale record would, forever).
    now = datetime.now(UTC)
    analyses = [
        r for r in (deadlines.run(r, now) for r in runs) if r.candidate and r.status == "running"
    ]
    publications = [
        PublicationJob.model_validate_json(i["job"]) for i in _items(table_name, "PUBLICATION#")
    ]
    return [
        *analyses,
        *(
            j
            for j in publications
            if j.status == "running" and now - j.created_at < deadlines.PIPELINE_DEADLINE
        ),
    ]


def unreadable_knowledge(table_name: str, reader: int) -> list[str]:
    """Historical versions are also readable through the API. Restoring the active
    pointer alone cannot make an older reader safe for their context-dependent terms."""
    from datetime import UTC, datetime

    from application.knowledge.knowledge_store import KnowledgeVersion
    from application.projects.source_context import JOB_DEADLINE
    from application.projects.source_context_store import ContextDraft

    versions = [
        KnowledgeVersion.model_validate_json(i["knowledge"])
        for i in _items(table_name, "KNOWLEDGE#v")
    ]
    blocked = [
        f"{v.project_id} v{v.version} requires knowledge reader schema {v.schema_version}"
        for v in versions
        if v.schema_version > reader
    ]
    if reader < 2:
        for item in _items(table_name, "SOURCE_CONTEXT_DRAFT#"):
            draft = ContextDraft.model_validate_json(item["body"])
            if draft.phase == "analyzing" and datetime.now(UTC) - draft.updated_at < JOB_DEADLINE:
                blocked.append(
                    f"{draft.project_id}/{draft.id}: source context analysis is queued or running"
                )
    return sorted(blocked)


def discard_waiting(table_name: str, ref: str, *, dry_run: bool = False) -> list[Any]:
    """Every waiting candidate discarded (or, `dry_run`, only listed): the ones it found."""
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.knowledge_store import discard_version

    running = running_candidates(table_name)
    if running:
        names = ", ".join(f"{r.project_id}/{r.id}" for r in running)
        raise Refused(f"candidate analyses are running ({names}): wait for them, then again")
    found = waiting(table_name)
    if dry_run:
        return found
    knowledge = DynamoKnowledgeRepository(table_name)
    for version in found:
        discard_version(
            knowledge,
            version.project_id,
            version.version,
            by="rollback",
            reason=f"rollback to {ref}: the release rolled back to does not know candidates",
        )
    left = waiting(table_name)
    if left:
        names = ", ".join(f"{v.project_id} v{v.version}" for v in left)
        raise Refused(f"candidates still wait ({names}): not rolled back")
    return found


def deploy_app(tree: Path) -> int:
    """<ref>'s own deploy-app, in its tree, through its own gates."""
    # Going back on purpose: deploy_lineage lets a rollback past the running release.
    env = os.environ | {
        "MISE_TRUSTED_CONFIG_PATHS": str(tree / "mise.toml"),
        "KNORIA_ROLLBACK": "1",
    }
    return subprocess.run(["mise", "run", "deploy-app"], cwd=tree, env=env).returncode


def rollback(
    ref: str,
    tree: Path,
    table_name: str,
    *,
    dry_run: bool = False,
    format_of: FormatOf,
    deploy: Callable[[Path], int] = deploy_app,
    running: str = "",
    source_manifest_writes: bool = False,
    membership_activated: bool = False,
    question_body: QuestionBody | None = None,
) -> int:
    commit = check_tree(ref, tree)
    if running == commit:
        raise Refused(f"{ref} ({commit[:12]}) is the release deployed")
    mcp_authorization_floor(tree, running)
    if membership_activated and not membership_reader(tree):
        raise Refused(
            "Membership writes have been activated; the activation tag preserves the "
            "rollback floor. "
            "Completed answers and saved specs retain membership meaning; clearing pending "
            "questions is insufficient. Use a membership-compatible target; nothing changed."
        )
    pending = pending_relationship_choices(table_name, tree, question_body)
    if pending:
        raise Refused(
            f"{pending} pending relationship-choice question(s) or unfinished replies; "
            "nothing changed. "
            "Complete the choices and replies in the current app, or use a "
            "relationship-choice-compatible rollback target. No question was cancelled or deleted."
        )
    if source_manifest_writes and not source_storage_reader(tree):
        raise Refused(
            "Manifest source writers are enabled; use a compatible source reader rollback target"
        )
    storage_problems = unreadable_storage(table_name, tree)
    if storage_problems:
        raise Refused(
            "Rollback storage compatibility failed; nothing changed:\n  "
            + "\n  ".join(storage_problems)
        )
    from knowledge_schema import readable as knowledge_reader
    from mapping_format import readable

    incompatible = unreadable_knowledge(table_name, knowledge_reader(tree))
    if incompatible:
        raise Refused(
            "The target cannot read stored source meanings. Choose a reader-compatible "
            "release; changing only the active version is insufficient:\n  "
            + "\n  ".join(incompatible)
        )
    reads = readable(tree)
    todo = unreadable(table_name, reads, format_of)
    if todo:
        raise Refused(
            f"{ref} reads Ontop mappings of form {', '.join(map(str, reads))} only;"
            " first:\n  " + "\n  ".join(todo)
        )
    found = discard_waiting(table_name, ref, dry_run=dry_run)
    verb = "would discard" if dry_run else "discarded"
    print(f"{verb} {len(found)} waiting candidate(s)")
    for version in found:
        print(
            f"  {version.project_id} v{version.version}"
            f" (from v{version.base_version}, {version.origin})"
        )
    if dry_run:
        return 0
    print(f"deploying {ref} ({commit[:12]}) from {tree}, in place of {running[:12] or '?'}")
    done = deploy(tree)
    if done == 0:
        # An earlier release's deploy-app does not stamp or tag what it deployed.
        _git(tree, "tag", "-f", "deployed-app", commit)
        print(f"deployed-app moved to {commit[:12]}; it is unstamped: name it with --running")
    return done


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ref")
    parser.add_argument("tree", type=Path, help="a clean checkout of <ref>")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--running", default="", help="the release deployed, when its deploy did not stamp it"
    )
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).parent))
    from deployed_commit import Unknown, deployed, deployed_env
    from knoria_ops import load_deployed_settings

    try:
        running = deployed(args.running)
    except Unknown as error:
        print(f"rollback-to refused: {error}", file=sys.stderr)
        return 1
    load_deployed_settings()
    from application.settings import get_settings

    settings = get_settings()
    try:
        from membership_activation import Unknown as ActivationUnknown
        from membership_activation import activated

        environment = deployed_env()
        membership_version = environment.get("KNORIA_MEMBERSHIP_READER_VERSION", "")
        if membership_version not in ("", "1"):
            raise Refused("Cannot identify the deployed membership reader version; nothing changed")
        try:
            membership_activated = activated(environment)
        except ActivationUnknown as error:
            raise Refused(str(error)) from error
        return rollback(
            args.ref,
            args.tree.resolve(),
            settings.table_name,
            source_manifest_writes=settings.source_manifest_writes,
            membership_activated=membership_activated,
            dry_run=args.dry_run,
            format_of=s3_format(settings.artifact_bucket),
            question_body=s3_question_body(settings.artifact_bucket),
            running=running,
        )
    except Refused as error:
        print(f"rollback-to refused: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
