"""Where the code calls AWS and who runs it, read from the sources (no import of them):
each top-level class or function holding an AWS call (a site), the roles its module
declares for it (RUNS_AS), and which sites each role's entry points reach through the
names the code references, a lazy import inside a function included."""

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

import botocore.session
from botocore import xform_name

ROOT = Path(__file__).parents[3]
# Each folder of sources: an app's src/, or a package that is its folder (core).
SOURCES = [
    ROOT / "packages/apps/api/src",
    ROOT / "packages/apps/worker/src",
    ROOT / "packages/core",
    ROOT / "packages/application",
    ROOT / "packages/adapters",
    ROOT / "packages/mcp_contract",
    ROOT / "packages/apps/steward/src",
    ROOT / "packages/apps/answerer/src",
    ROOT / "packages/apps/evaluator/src",
    ROOT / "packages/apps/mcp/src",
    ROOT / "packages/apps/evaluation-worker/src",
]
SERVICES = [
    "kms",
    "secretsmanager",
    "cognito-idp",
    "bedrock-runtime",
    "athena",
    "dynamodb",
    "glue",
    "lambda",
    "s3",
    "stepfunctions",
    "sts",
    "apigatewaymanagementapi",
    "s3vectors",
    "ec2",
    "iam",
    "rds",
    "redshift",
    "redshift-serverless",
    "cloudformation",
]
# operator: code in the packages an operator's script runs with their own profile
# (knoria_ops), no role of ours; its lines in aws-calls.txt say it, not checked.
ROLES = {
    "mcp_auth",
    "mcp_audit",
    "mcp_identity_sync",
    "mcp_management",
    "worker",
    "api",
    "steward",
    "answerer",
    "evaluator",
    "mcp",
    "realtime",
    "customer",
    "provisioner",
    "discovery",
    "operator",
    "none",
}
# What each role runs first: the API's function (its app, its routes), the worker's.
ENTRY = {
    "mcp_management": ("knoria_mcp/oauth_management.py",),
    "mcp_auth": ("knoria_mcp/oauth_lambda.py",),
    "mcp_audit": ("knoria_mcp/oauth_audit.py",),
    "mcp_identity_sync": ("knoria_mcp/oauth_identity_sync.py",),
    "api": (
        "knoria_api/app.py",
        "knoria_api/lambda_handler.py",
    ),
    "worker": (
        "knoria_worker/analysis_worker.py",
        "knoria_worker/operator_worker.py",
        "knoria_worker/evaluation_worker.py",
        "knoria_evaluation_worker/handler.py",
        "knoria_worker/question_worker.py",
        "knoria_worker/json_worker.py",
    ),
    "steward": ("knoria_steward/main.py", "knoria_steward/agent.py"),
    "answerer": ("knoria_answerer/main.py",),
    "evaluator": ("knoria_evaluator/main.py",),
    "mcp": ("knoria_mcp/lambda_handler.py",),
    "realtime": ("knoria_worker/realtime_worker.py",),
    "provisioner": ("knoria_worker/connection_provisioner.py",),
    "discovery": ("knoria_worker/connection_discovery.py",),
}
MODULE = "<module>"
# boto3's S3 transfers: several operations each (a large upload in parts), listed by name.
# A GetObject of one version (VersionId) needs s3:GetObjectVersion, not s3:GetObject: its
# own line in aws-calls.txt, so a role reading only the newest is not granted it.
VERSION_READ = "s3 GetObjectVersion"
TRANSFERS = {
    "upload_file",
    "upload_fileobj",
    "download_file",
    "download_fileobj",
}  # a module's own statements, outside any class or function


@dataclass
class Module:
    path: str  # application/analysis/analysis.py
    name: str  # application.analysis.analysis
    tree: ast.Module
    text: str
    runs_as: dict[str, set[str]] | None = None
    router: bool = False
    # (def, the names it references: (module, name) or a local name)
    refs: dict[str, set[tuple[str, str]]] = field(default_factory=dict)


def _operations() -> dict[str, dict[str, str]]:
    models = botocore.session.get_session()
    return {
        s: {xform_name(o): o for o in models.get_service_model(s).operation_names} for s in SERVICES
    }


def python_files(root: Path) -> list[tuple[Path, str]]:
    """A source folder's modules and their paths as imported (knoria_api/app.py, or
    core/query/answer.py for a folder that is the package: named from its parent, its
    tests left out)."""
    if not (root / "__init__.py").exists():
        return [(f, f.relative_to(root).as_posix()) for f in sorted(root.rglob("*.py"))]
    return [
        (f, f.relative_to(root.parent).as_posix())
        for f in sorted(root.rglob("*.py"))
        if "tests" not in f.relative_to(root).parts
    ]


def modules() -> dict[str, Module]:
    found = {}
    for root in SOURCES:
        for file, path in python_files(root):
            name = path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
            text = file.read_text()
            tree = ast.parse(text)
            module = Module(path, name, tree, text, router="APIRouter(" in text)
            for node in tree.body:
                if isinstance(node, ast.Assign | ast.AnnAssign):
                    target = node.targets[0] if isinstance(node, ast.Assign) else node.target
                    if isinstance(target, ast.Name) and target.id == "RUNS_AS":
                        module.runs_as = {
                            k: set(v) for k, v in ast.literal_eval(node.value).items()
                        }
            found[name] = module
    for module in found.values():
        _references(module, found)
    return found


def _top(node: ast.AST) -> str | None:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return node.name
    return None


def _imports(node: ast.AST, module: Module, every: dict[str, Module]) -> dict[str, tuple[str, str]]:
    """The names `node`'s imports bind: local name -> (module, name), '*' a module."""
    bound: dict[str, tuple[str, str]] = {}
    for n in ast.walk(node):
        if isinstance(n, ast.ImportFrom) and n.module:
            base = n.module
            if n.level:  # relative: from the module's own package
                base = ".".join([*module.name.split(".")[: -n.level], n.module])
            for alias in n.names:
                local = alias.asname or alias.name
                whole = f"{base}.{alias.name}"
                bound[local] = (whole, "*") if whole in every else (base, alias.name)
        elif isinstance(n, ast.Import):
            for alias in n.names:
                bound[alias.asname or alias.name.split(".")[0]] = (alias.name, "*")
    return bound


def _references(module: Module, every: dict[str, Module]) -> None:
    """Each top-level def's references to other defs, by the names its imports (the
    module's and its own, a lazy one inside a function included) bind."""
    at_top = {}
    for node in module.tree.body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            at_top |= _imports(node, module, every)
    for node in module.tree.body:
        owner = _top(node) or MODULE
        bound = at_top | _imports(node, module, every)
        refs = module.refs.setdefault(owner, set())
        for n in ast.walk(node):
            if isinstance(n, ast.Name):
                refs.add(bound.get(n.id, (module.name, n.id)))
            elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                base = bound.get(n.value.id)
                if base and base[1] == "*":
                    refs.add((base[0], n.attr))


def sites(every: dict[str, Module]) -> dict[tuple[str, str], set[str]]:
    """(module, def) -> the AWS operations it calls ('service Operation')."""
    operations = _operations()
    found: dict[tuple[str, str], set[str]] = {}
    for module in every.values():
        here = {s for s in SERVICES if re.search(rf'client\(\s*"{s}"', module.text)}
        if "model_client(" in module.text:  # the one bedrock-runtime factory's client
            here.add("bedrock-runtime")
        if 'resource("dynamodb")' in module.text or "self._table" in module.text:
            here.add("dynamodb")
        # OpenSearch Serverless's data API is HTTPS signed for `aoss` (no SDK client): a
        # public class of such a module that sends a request is a site of it.
        signs_aoss = "SigV4Auth(" in module.text and '"aoss"' in module.text
        for node in module.tree.body:
            owner = _top(node)
            if owner is None:
                continue
            if (
                signs_aoss
                and not owner.startswith("_")
                and any(
                    isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                    and n.func.attr in {"request", "ensure"}
                    for n in ast.walk(node)
                )
            ):
                found.setdefault((module.name, owner), set()).add("aoss APIAccessAll")
            for n in ast.walk(node):
                named = None
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
                    named = n.func.attr
                    if named == "get_paginator" and n.args and isinstance(n.args[0], ast.Constant):
                        named = n.args[0].value
                elif (
                    isinstance(n, ast.Attribute)
                    and isinstance(n.value, ast.Attribute)
                    and n.value.attr == "client"
                ):
                    # A client's method handed to a runner (s3vectors_search: `call(
                    # self.service.client.query_vectors, ...)`): made where it is named.
                    named = n.attr
                if named is None:
                    continue
                if named in {"converse", "converse_stream"}:
                    operation = "ConverseStream" if named == "converse_stream" else "Converse"
                    found.setdefault((module.name, owner), set()).add(
                        f"bedrock-runtime {operation}"
                    )
                for service in here:
                    if named in operations[service]:
                        call = f"{service} {operations[service][named]}"
                        if call == "s3 GetObject" and _reads_a_version(n, node):
                            call = VERSION_READ  # another permission than the newest's
                        found.setdefault((module.name, owner), set()).add(call)
                if "s3" in here and named in TRANSFERS:  # boto3's, no operation of its own
                    found.setdefault((module.name, owner), set()).add(f"s3 {named}")
    return found


def _reads_a_version(call: ast.Call, owner: ast.AST) -> bool:
    """A VersionId given by name, or in a dict the call spreads (`**options`) that its
    function assigns with a "VersionId" key in it (csv_warehouse.open_object)."""
    spread = set()
    for keyword in call.keywords:
        if keyword.arg == "VersionId":
            return True
        if keyword.arg is None and isinstance(keyword.value, ast.Name):
            spread.add(keyword.value.id)
    return any(
        isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id in spread for t in n.targets)
        and any(isinstance(c, ast.Constant) and c.value == "VersionId" for c in ast.walk(n.value))
        for n in ast.walk(owner)
    )


def reached(every: dict[str, Module], role: str) -> set[tuple[str, str]]:
    """Every (module, def) a role's entry points reach through the names referenced."""
    todo = [
        (m.name, d)
        for m in every.values()
        if m.path in ENTRY[role] or (role == "api" and m.router)
        for d in m.refs
    ]
    seen: set[tuple[str, str]] = set()
    while todo:
        at = todo.pop()
        if at in seen:
            continue
        seen.add(at)
        module = every.get(at[0])
        if module is None:
            continue
        for target in module.refs.get(at[1], set()):
            if target[0] in every and target[1] in every[target[0]].refs:
                todo.append(target)
    return seen


def declared(every: dict[str, Module], site: tuple[str, str]) -> set[str]:
    return (every[site[0]].runs_as or {}).get(site[1], set())


def crossings(every: dict[str, Module], found: dict[tuple[str, str], set[str]]) -> list[str]:
    """A caller that uses another caller (a lazy import inside a function included) with
    a role of ours the other does not declare: the list would miss that role's call."""
    ours = {"worker", "api", "steward", "answerer", "mcp"}
    outside = []
    for site in found:
        mine = declared(every, site) & ours
        for target in every[site[0]].refs.get(site[1], set()):
            if target in found and target != site and not mine <= declared(every, target):
                outside.append(
                    f"{site[0]}:{site[1]} {sorted(mine)} uses {target[0]}:{target[1]}"
                    f" {sorted(declared(every, target))}"
                )
    return outside
