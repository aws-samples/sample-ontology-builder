"""Refuse a deploy that would drop what the running app is deployed with.

The app stack reads local.env at synth time (packages/infra/main.ts): the customer
roles trusted before the External ID check, and whether Ontop is wired in. A deploy from
a tree without local.env, or with it cut short, would take those away from the running
app: a customer project loses its access. This compares local.env (as mise loads it) with
the deployed worker's environment and prints only whether each is there, never a value.
With no AWS profile (the machine's ~/.config/knoria/aws.env) it refuses before asking AWS.

    uv run python scripts/deploy_env_check.py
    (KNORIA_ALLOW_ENV_CHANGE=1 to drop one on purpose)
"""

import os
import sys

import boto3


def _ontop_protocol(function: str) -> bool:
    try:
        config = boto3.client("lambda").get_function_configuration(FunctionName=function)
        return bool(
            config.get("State") == "Active"
            and config.get("LastUpdateStatus") == "Successful"
            and config.get("Environment", {}).get("Variables", {}).get("KNORIA_ONTOP_PROTOCOL")
            == "1"
        )
    except Exception:
        return False


def _ontop_ready(wired: str) -> bool:
    """The translator and ECS router are one settled stack deployment.

    Before the first app wiring the worker has no function name. Resolve it from
    the already deployed Ontop stack. Existing wiring must name that same resource.
    """
    try:
        cloudformation = boto3.client("cloudformation")
        [stack] = cloudformation.describe_stacks(StackName="Knoria-Ontop")["Stacks"]
        if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
            return False
        translators = [
            item["PhysicalResourceId"]
            for page in cloudformation.get_paginator("list_stack_resources").paginate(
                StackName="Knoria-Ontop"
            )
            for item in page["StackResourceSummaries"]
            if item["ResourceType"] == "AWS::Lambda::Function"
            and item["LogicalResourceId"].startswith("Translator")
        ]
        if len(translators) != 1 or (wired and translators[0] != wired):
            return False
        return _ontop_protocol(translators[0])
    except Exception:
        return False


def _function_env(logical: str) -> dict[str, str]:
    from stack_resources import stack_resource

    function = stack_resource("AWS::Lambda::Function", logical)
    config = boto3.client("lambda").get_function_configuration(FunctionName=function)
    variables: dict[str, str] = config.get("Environment", {}).get("Variables", {})
    return variables


def _worker_env() -> dict[str, str]:
    return _function_env("AnalysisWorker")


def _api_env() -> dict[str, str]:
    """The API's: the file upload and source context flags are set on it alone (app-stack.ts)."""
    return _function_env("ApiFunction")


def _pairs(value: str) -> set[str]:
    return {p.strip() for p in value.split(",") if p.strip()}


def main() -> int:
    if not os.environ.get("AWS_PROFILE"):
        print("deploy-env: AWS_PROFILE is not set (~/.config/knoria/aws.env, read by mise.toml)")
        return 1
    deployed = _worker_env()
    problems = []
    required = []
    kept_roles = _pairs(deployed.get("KNORIA_TRUSTED_ROLES", ""))
    local_roles = _pairs(os.environ.get("KNORIA_TRUSTED_ROLES", ""))
    print(f"trusted roles: deployed {len(kept_roles)}, local.env {len(local_roles)}")
    if dropped := kept_roles - local_roles:
        problems.append(f"{len(dropped)} trusted role(s) deployed now are not in local.env")
    ontop_deployed = "KNORIA_ONTOP_FUNCTION_NAME" in deployed
    ontop_local = bool(os.environ.get("KNORIA_ONTOP") or os.environ.get("KNORIA_ONTOP_PROJECT"))
    on = {True: "on", False: "off"}
    print(f"ontop: deployed {on[ontop_deployed]}, local.env {on[ontop_local]}")
    if ontop_deployed and not ontop_local:
        problems.append("Ontop is wired into the deployed app but local.env does not turn it on")
    if ontop_local:
        translator = deployed.get("KNORIA_ONTOP_FUNCTION_NAME", "")
        if not _ontop_ready(translator):
            required.append(
                "Ontop readiness protocol 1 is not deployed and ready; deploy Knoria-Ontop "
                "before this app release"
            )
    # The erasure sweep's mode, said: dry_run unless local.env sets it.
    sweep = deployed.get("KNORIA_ERASE_REDRIVE", "dry_run")
    print(
        f"KNORIA_ERASE_REDRIVE: deployed {sweep},"
        f" local.env {os.environ.get('KNORIA_ERASE_REDRIVE', 'dry_run')}"
    )
    # Split questions: turned on in local.env (RUNBOOK); a tree without it would turn them off.
    split_was = deployed.get("KNORIA_SPLIT_QUESTIONS", "0") == "1"
    split_now = os.environ.get("KNORIA_SPLIT_QUESTIONS", "0") == "1"
    print(f"KNORIA_SPLIT_QUESTIONS: deployed {on[split_was]}, local.env {on[split_now]}")
    if split_was and not split_now:
        problems.append(
            "split questions are on in the deployed app but local.env does not turn them on"
        )
    # Stopping questions: turned on in local.env (RUNBOOK), as split questions are.
    stop_was = deployed.get("KNORIA_STOP_QUESTIONS", "0") == "1"
    stop_now = os.environ.get("KNORIA_STOP_QUESTIONS", "0") == "1"
    print(f"KNORIA_STOP_QUESTIONS: deployed {on[stop_was]}, local.env {on[stop_now]}")
    if stop_was and not stop_now:
        problems.append(
            "stopping questions is on in the deployed app but local.env does not turn it on"
        )
    # File uploads: turned on in local.env (docs/engineering/sources-and-documents.md), as split
    # questions are. On
    # only after the readers are deployed: an API that has the key at all was deployed
    # with them, one without it was not.
    api = _api_env()
    from membership_activation import WRITE_KEY, Unknown, switch
    from membership_release import problems as reader_problems

    try:
        membership_writes = switch(os.environ.get(WRITE_KEY, "0"))
        if os.environ.get("KNORIA_SPEC_ENGINE") == "llm_membership" and not membership_writes:
            raise Unknown("membership: llm_membership requires writes=1")
        required.extend(reader_problems(api, write_enabled=membership_writes))
    except Unknown as error:
        required.append(str(error))
    uploads_was = api.get("KNORIA_FILE_UPLOADS", "0") == "1"
    uploads_now = os.environ.get("KNORIA_FILE_UPLOADS", "0") == "1"
    print(f"KNORIA_FILE_UPLOADS: deployed {on[uploads_was]}, local.env {on[uploads_now]}")
    if uploads_was and not uploads_now:
        problems.append(
            "file uploads are on in the deployed app but local.env does not turn them on"
        )
    if uploads_now and "KNORIA_FILE_UPLOADS" not in api:
        problems.append(
            "local.env turns file uploads on but the deployed app cannot read file sources yet:"
            " deploy the release with them off first"
        )
    # Source context: turned on in local.env (docs/engineering/sources-and-documents.md), as
    # file uploads are. On
    # only after a release reading knowledge schema 2 is deployed with it off: an API that
    # has the key at all was deployed with those readers, one without it was not.
    context_was = api.get("KNORIA_SOURCE_CONTEXT", "0") == "1"
    context_now = os.environ.get("KNORIA_SOURCE_CONTEXT", "0") == "1"
    print(f"KNORIA_SOURCE_CONTEXT: deployed {on[context_was]}, local.env {on[context_now]}")
    if context_was and not context_now:
        problems.append(
            "source context is on in the deployed app but local.env does not turn it on"
        )
    if context_now and "KNORIA_SOURCE_CONTEXT" not in api:
        problems.append(
            "local.env turns source context on but the deployed app cannot read its knowledge"
            " yet: deploy the release with it off first"
        )
    # Realtime notifications: turned on in local.env (docs/engineering/realtime.md), as source
    # context is.
    # On only after a release with the WebSocket API, its readers and the data stream's
    # consumer is deployed with it off: an API that has the key at all was deployed with
    # them, one without it was not (the ticket route, the fanout, the answerer's waiter).
    realtime_was = api.get("KNORIA_REALTIME", "0") == "1"
    realtime_now = os.environ.get("KNORIA_REALTIME", "0") == "1"
    print(f"KNORIA_REALTIME: deployed {on[realtime_was]}, local.env {on[realtime_now]}")
    if realtime_was and not realtime_now:
        problems.append(
            "realtime notifications are on in the deployed app but local.env does not turn them on"
        )
    if realtime_now and "KNORIA_REALTIME" not in api:
        problems.append(
            "local.env turns realtime notifications on but the deployed app has no realtime"
            " endpoint yet: deploy the release with them off first"
        )
    # The API's origin check, said: enforce unless local.env (or the first deploy) says report.
    print(
        f"KNORIA_ORIGIN_CHECK: deployed {deployed.get('KNORIA_ORIGIN_CHECK', 'none')},"
        f" this deploy {os.environ.get('KNORIA_ORIGIN_CHECK', 'enforce')}"
    )
    for name in ("KNORIA_SPEC_ENGINE", "KNORIA_ALARM_EMAIL"):
        print(f"{name}: local.env {'set' if os.environ.get(name) else 'not set'}")
    if required:
        for problem in required:
            print(f"deploy-env: {problem}")
        print(
            "deploy-env: reader/protocol requirements cannot be bypassed by KNORIA_ALLOW_ENV_CHANGE"
        )
        return 1
    if not problems:
        print("deploy-env: nothing the running app is deployed with would be dropped")
        return 0
    for problem in problems:
        print(f"deploy-env: {problem}")
    if os.environ.get("KNORIA_ALLOW_ENV_CHANGE") == "1":
        print("deploy-env: allowed by KNORIA_ALLOW_ENV_CHANGE=1")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
