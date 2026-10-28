"""A stand-in for the AWS CLI, for the CloudShell scripts' tests (test_cloudshell_deploy.py).

It answers the calls build-destroy.sh and region.sh make from a JSON state file
(FAKE_AWS_STATE) and appends each call that changes something to FAKE_AWS_LOG, one
"<service> <operation> <name> <region>" line. Nothing reaches AWS.

State: {"stacks": {"<region>/<name>": {"template": {...}}},
        "roles": {"<name>": {"tags": {"k": "v"}}},
        "log_groups": {"<region>": ["<name>", ...]},
        "regions": ["<region>", ...],
        "unreadable": ["<region>/<name>", ...]}
"""

import json
import os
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

    if service == "cloudformation":
        if key in state.get("unreadable", []):
            print("An error occurred (Throttling): Rate exceeded", file=sys.stderr)
            return 254
        if operation in ("describe-stacks", "list-stack-resources", "get-template"):
            if key not in stacks:
                return _missing(f"Stack with id {opt.get('stack-name')} does not exist")
            if operation == "describe-stacks":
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
            print(roles[name].get("tags", {}).get("knoria:created-by", "None"))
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
    if service in ("ecr", "resourcegroupstaggingapi", "s3vectors", "glue"):
        return 0
    print(f"fake aws: no answer for {' '.join(argv)}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
