"""Every AWS operation the code makes is in docs/aws-calls.txt, with the IAM actions it
needs and the roles that make it, so that a new call is matched to a permission on
purpose (moto enforces no IAM: a test cannot see a permission missing; the infra test
checks each line against the synthesized policies)."""

import re
from pathlib import Path

import botocore.session
from botocore import xform_name

ROOT = Path(__file__).parents[3]
SOURCES = [ROOT / "packages/api/src", ROOT / "packages/core/src", ROOT / "packages/steward/src"]
SERVICES = ["athena", "dynamodb", "glue", "lambda", "s3", "stepfunctions", "sts"]


def listed() -> dict[str, tuple[str, str]]:
    found = {}
    for line in (ROOT / "docs/aws-calls.txt").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            call, actions, roles = (part.strip() for part in line.split("|"))
            found[call] = (actions, roles)
    return found


def called() -> dict[str, set[str]]:
    """The operations the code makes: a method of a client the file makes (by name), a
    paginator's, and a model's converse wherever it is called."""
    models = botocore.session.get_session()
    operations = {
        s: {xform_name(o): o for o in models.get_service_model(s).operation_names} for s in SERVICES
    }
    found: dict[str, set[str]] = {}
    for root in SOURCES:
        for file in root.rglob("*.py"):
            text = file.read_text()
            here = {s for s in SERVICES if re.search(rf'client\(\s*"{s}"', text)}
            if 'resource("dynamodb")' in text or "self._table" in text:
                here.add("dynamodb")
            names = re.findall(r"\.([a-z][a-z0-9_]+)\(", text) + re.findall(
                r'get_paginator\("([a-z_]+)"\)', text
            )
            for name in names:
                for service in here:
                    if name in operations[service]:
                        found.setdefault(f"{service} {operations[service][name]}", set()).add(
                            file.name
                        )
            if ".converse(" in text:
                found.setdefault("bedrock-runtime Converse", set()).add(file.name)
    return found


def test_every_aws_call_the_code_makes_is_listed_with_its_permission():
    missing = {call: sorted(files) for call, files in called().items() if call not in listed()}
    assert not missing, f"not in docs/aws-calls.txt: {missing}"


def test_every_listed_line_names_its_actions_and_known_roles():
    for call, (actions, roles) in listed().items():
        assert set(roles.split()) <= {"worker", "api", "customer", "operator", "none"}, call
        assert actions == "-" or all(":" in a for a in actions.split()), call
