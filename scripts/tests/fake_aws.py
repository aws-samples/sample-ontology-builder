"""A stand-in for the AWS CLI, for the CloudShell scripts' tests (test_cloudshell_deploy.py).

It answers the calls build-destroy.sh and region.sh make from a JSON state file
(FAKE_AWS_STATE) and appends each call that changes something to FAKE_AWS_LOG, one
"<service> <operation> <name> <region>" line. Nothing reaches AWS.

State: {"stacks": {"<region>/<name>": {"template": {...}, "tags": {"k": "v"}}},
        "roles": {"<name>": {"tags": {"k": "v"}}},
        "log_groups": {"<region>": ["<name>", ...]},
        "glue": {"<region>": ["<database>", ...]},
        "regions": ["<region>", ...],
        "unreadable": ["<region>/<name>", ...]}

A --query naming one tag (Tags[?Key=='k']) is answered with that tag's value, or None.
"""

import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

STATE = Path(os.environ["FAKE_AWS_STATE"])
LOG = Path(os.environ["FAKE_AWS_LOG"])


def _options(args: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for i, arg in enumerate(args):
        if arg.startswith("--") and i + 1 < len(args) and not args[i + 1].startswith("--"):
            found[arg[2:]] = args[i + 1]
    return found


def _log(*words: str) -> None:
    with LOG.open("a") as out:
        out.write(" ".join(words) + "\n")


def _missing(message: str) -> int:
    print(f"An error occurred (ValidationError): {message}", file=sys.stderr)
    return 254


def _tag(query: str, tags: dict[str, str]) -> str:
    """The value of the tag a --query names (Tags[?Key=='k']), or None."""
    match = re.search(r"Key=='([^']+)'", query)
    return tags.get(match.group(1), "None") if match else "None"


def main(argv: list[str]) -> int:
    if argv[:1] == ["--version"]:
        print("aws-cli/2 fake")
        return 0
    service, operation, rest = argv[0], argv[1] if len(argv) > 1 else "", argv[2:]
    if operation == "help":
        return 0
    state: dict[str, Any] = json.loads(STATE.read_text())
    opt = _options(rest)
    region = opt.get("region", os.environ.get("AWS_REGION", ""))
    stacks: dict[str, Any] = state.setdefault("stacks", {})
    roles: dict[str, Any] = state.setdefault("roles", {})
    groups: dict[str, list[str]] = state.setdefault("log_groups", {})
    key = f"{region}/{opt.get('stack-name', '')}"

    def save() -> None:
        STATE.write_text(json.dumps(state))

    if service == "sts" and operation == "get-caller-identity":
        print("000000000000")
        return 0
    if "deploy_artifacts" in state:
        artifacts = Path(state["deploy_artifacts"])
        if (service, operation) == ("s3api", "head-bucket"):
            return 0
        if (service, operation) == ("s3", "cp"):
            source, target = rest[-2:]
            if source.startswith("s3://"):
                shutil.copyfile(artifacts / Path(source).name, target)
            else:
                shutil.copyfile(source, artifacts / Path(target).name)
            return 0
        if (service, operation) == ("cloudformation", "deploy"):
            shutil.copyfile(opt["template-file"], artifacts / "submitted.yml")
            # The source and the stack template have both reached the deploy boundary.
            return 42

    if service == "cloudformation":
        if key in state.get("unreadable", []):
            print("An error occurred (Throttling): Rate exceeded", file=sys.stderr)
            return 254
        if operation == "describe-stacks" and "stack-name" not in opt:
            # Every stack in the region: its name and the tag the query names.
            for name, stack in stacks.items():
                at, _, stack_name = name.partition("/")
                if at == region:
                    print(f"{stack_name}\t{_tag(opt.get('query', ''), stack.get('tags', {}))}")
            return 0
        if operation in ("describe-stacks", "list-stack-resources", "get-template"):
            if key not in stacks:
                return _missing(f"Stack with id {opt.get('stack-name')} does not exist")
            if operation == "describe-stacks" and "Tags[" in opt.get("query", ""):
                print(_tag(opt["query"], stacks[key].get("tags", {})))
            elif operation == "describe-stacks":
                print("CREATE_COMPLETE")
            elif operation == "get-template":
                print(json.dumps(stacks[key].get("template", {"Resources": {}})))
            return 0
        if operation == "delete-stack":
            _log("cloudformation", "delete-stack", opt["stack-name"], region)
            stacks.pop(key, None)
            save()
            return 0
        if operation in ("wait", "describe-stack-events"):
            return 0
    if service == "iam":
        name = opt.get("role-name", "")
        if operation == "get-role":
            return 0 if name in roles else _missing(f"The role {name} cannot be found")
        if operation == "list-role-tags":
            if name not in roles:
                return _missing(f"The role {name} cannot be found")
            print(_tag(opt.get("query", ""), roles[name].get("tags", {})))
            return 0
        if operation in ("list-role-policies", "list-attached-role-policies"):
            return 0
        if operation == "delete-role":
            _log("iam", "delete-role", name, "global")
            roles.pop(name)
            save()
            return 0
    if service == "logs":
        if operation == "describe-log-groups":
            prefix = opt.get("log-group-name-prefix", "")
            print("\t".join(g for g in groups.get(region, []) if g.startswith(prefix)))
            return 0
        if operation == "delete-log-group":
            _log("logs", "delete-log-group", opt["log-group-name"], region)
            groups[region].remove(opt["log-group-name"])
            save()
            return 0
    if service == "ec2" and operation == "describe-regions":
        print("\t".join(state.get("regions", [])))
        return 0
    if service == "glue":
        databases: list[str] = state.setdefault("glue", {}).setdefault(region, [])
        if operation == "get-databases":
            prefixes = re.findall(r"starts_with\(Name, '([^']+)'\)", opt.get("query", ""))
            print("\t".join(d for d in databases if d.startswith(tuple(prefixes))))
            return 0
        if operation == "delete-database":
            _log("glue", "delete-database", opt["name"], region)
            databases.remove(opt["name"])
            save()
            return 0
    if service in ("resourcegroupstaggingapi", "s3vectors"):
        return 0
    print(f"fake aws: no answer for {' '.join(argv)}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
