"""Every AWS operation the code makes is in docs/aws-calls.txt, with the IAM actions it
needs and the roles that make it, so that a new call is matched to a permission on
purpose (moto enforces no IAM: a test cannot see a permission missing; the infra test
checks each line against the synthesized policies)."""

import re
import sys
from pathlib import Path

import botocore.session
from botocore import xform_name

ROOT = Path(__file__).parents[3]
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
    "sqs",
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


def listed() -> dict[str, tuple[str, str]]:
    found = {}
    for line in (ROOT / "docs/aws-calls.txt").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            call, actions, roles = (part.strip() for part in line.split("|"))
            found[call] = (actions, roles)
    return found


def _reads_a_version(text: str) -> bool:
    """A get_object given a VersionId by name, or spreading a dict (`**options`) assigned
    with a "VersionId" key in it (csv_warehouse.open_object)."""
    if re.search(r"\.get_object\([^)]*VersionId=", text):
        return True
    return any(
        re.search(rf"\b{name}\s*=\s*\(?\s*\{{[^}}]*[\"']VersionId[\"']", text)
        for name in re.findall(r"\.get_object\([^)]*\*\*(\w+)", text)
    )


def called() -> dict[str, set[str]]:
    """The operations the code makes: a method of a client the file makes (by name), a
    paginator's, and a model's converse wherever it is called."""
    models = botocore.session.get_session()
    operations = {
        s: {xform_name(o): o for o in models.get_service_model(s).operation_names} for s in SERVICES
    }
    found: dict[str, set[str]] = {}
    for root in aws_sites.SOURCES:
        for file, _ in aws_sites.python_files(root):
            text = file.read_text()
            here = {s for s in SERVICES if re.search(rf'client\(\s*"{s}"', text)}
            if 'resource("dynamodb")' in text or "self._table" in text:
                here.add("dynamodb")
            # A call (`.put_object(`), a paginator's, or a client's method handed to a
            # runner (`client.query_vectors,`: s3vectors_search names each so).
            names = (
                re.findall(r"\.([a-z][a-z0-9_]+)\(", text)
                + re.findall(r'get_paginator\("([a-z_]+)"\)', text)
                + re.findall(r"\.client\.([a-z][a-z0-9_]+)\b", text)
            )
            for name in names:
                for service in here:
                    if name in operations[service]:
                        found.setdefault(f"{service} {operations[service][name]}", set()).add(
                            file.name
                        )
            if ".converse(" in text:
                found.setdefault("bedrock-runtime Converse", set()).add(file.name)
            if ".converse_stream(" in text:
                found.setdefault("bedrock-runtime ConverseStream", set()).add(file.name)
            if "s3" in here and _reads_a_version(text):
                found.setdefault("s3 GetObjectVersion", set()).add(file.name)
    return found


def test_every_aws_call_the_code_makes_is_listed_with_its_permission():
    missing = {call: sorted(files) for call, files in called().items() if call not in listed()}
    assert not missing, f"not in docs/aws-calls.txt: {missing}"


def test_every_listed_line_names_its_actions_and_known_roles():
    for call, (actions, roles) in listed().items():
        assert set(roles.split()) <= aws_sites.ROLES, call
        assert actions == "-" or all(":" in a for a in actions.split()), call


# Who runs each call (aws_sites.py): each top-level class or function making one says so in
# its module's RUNS_AS, and the list's roles are what those say, both ways.
sys.path.insert(0, str(Path(__file__).parent))
import aws_sites  # noqa: E402

EVERY = aws_sites.modules()
SITES = aws_sites.sites(EVERY)
# Our own roles; customer is a customer's session.
RUN = ("worker", "api", "steward", "answerer", "evaluator", "mcp", "realtime")


def declared(site: tuple[str, str]) -> set[str]:
    return aws_sites.declared(EVERY, site)


def test_every_class_or_function_that_calls_aws_says_who_runs_it():
    missing = [f"{m}:{d}" for m, d in SITES if not declared((m, d))]
    assert not missing, f"not in its module's RUNS_AS: {missing}"
    for m, d in SITES:
        assert declared((m, d)) <= aws_sites.ROLES, f"{m}:{d}"
    stale = [
        f"{m.name}:{d}"
        for m in EVERY.values()
        for d in (m.runs_as or {})
        if (m.name, d) not in SITES
    ]
    assert not stale, f"RUNS_AS names what calls nothing: {stale}"


def test_the_list_s_roles_are_those_its_callers_declare_no_more_no_fewer():
    by_call: dict[str, set[str]] = {}
    for site, calls in SITES.items():
        for call in calls:
            by_call.setdefault(call, set()).update(declared(site) - {"none", "operator"})
    wrong = {}
    for call, (_, roles) in listed().items():
        if roles == "none":
            continue  # a name the scan matches that is no call (a site may make both)
        listed_roles = set(roles.split()) - {"operator"}
        if call in by_call and listed_roles != by_call[call]:
            wrong[call] = {"listed": sorted(listed_roles), "declared": sorted(by_call[call])}
    assert not wrong, f"docs/aws-calls.txt and RUNS_AS disagree: {wrong}"


def test_a_caller_reached_by_a_role_s_entry_points_is_declared_no_role_it_is_not():
    reached = {role: aws_sites.reached(EVERY, role) for role in RUN}
    unused = [
        f"{m}:{d} {role}"
        for (m, d) in SITES
        for role in declared((m, d)) & set(RUN)
        if (m, d) not in reached[role]
    ]
    assert not unused, f"declared for a role none of whose entry points reach it: {unused}"


def test_a_caller_that_uses_another_stays_within_the_roles_the_other_declares():
    # A lazy import inside a function included: that is how the API came to list object
    # versions through the eraser's S3Prefixes with the list saying worker.
    assert not aws_sites.crossings(EVERY, SITES)


def test_a_lazily_imported_caller_is_seen_by_the_check(tmp_path, monkeypatch):
    package = tmp_path / "knoria_api"
    package.mkdir()
    (package / "eraser.py").write_text(
        'import boto3\nRUNS_AS = {"Prefixes": ("worker",)}\n\n\nclass Prefixes:\n'
        '    def go(self):\n        boto3.client("s3").list_object_versions(Bucket="b")\n'
    )
    (package / "files.py").write_text(
        'import boto3\nRUNS_AS = {"Files": ("api",)}\n\n\nclass Files:\n'
        "    def gone(self):\n        from knoria_api.eraser import Prefixes\n\n"
        '        Prefixes().go()\n        boto3.client("s3").delete_object(Bucket="b", Key="k")\n'
    )
    monkeypatch.setattr(aws_sites, "SOURCES", [tmp_path])
    every = aws_sites.modules()
    [crossed] = aws_sites.crossings(every, aws_sites.sites(every))
    assert crossed == "knoria_api.files:Files ['api'] uses knoria_api.eraser:Prefixes ['worker']"


def test_a_version_read_through_a_spread_dict_is_seen(tmp_path, monkeypatch):
    """csv_warehouse.open_object reads one version by `**options`: both scans see it."""
    package = tmp_path / "knoria_api"
    package.mkdir()
    (package / "files.py").write_text(
        'import boto3\nRUNS_AS = {"Files": ("api",)}\n\n\nclass Files:\n'
        "    def read(self, version):\n"
        '        options = {"VersionId": version} if version else {"IfMatch": "e"}\n'
        '        return boto3.client("s3").get_object(Bucket="b", Key="k", **options)\n'
    )
    assert _reads_a_version((package / "files.py").read_text())
    assert not _reads_a_version('s3.get_object(Bucket="b", **options)\noptions = {"IfMatch": 1}')
    monkeypatch.setattr(aws_sites, "SOURCES", [tmp_path])
    every = aws_sites.modules()
    assert aws_sites.sites(every)[("knoria_api.files", "Files")] == {"s3 GetObjectVersion"}
    assert "s3 GetObjectVersion" in called()
    real = aws_sites.ROOT / "packages/adapters/warehouse/csv_warehouse.py"
    assert _reads_a_version(real.read_text())
