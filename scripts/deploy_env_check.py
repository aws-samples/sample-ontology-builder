"""Refuse a deploy that would drop what the running app is deployed with.

The app stack reads local.env at synth time (packages/infra/src/main.ts): the customer
roles trusted before the External ID check, and whether Ontop is wired in. A deploy from
a tree without local.env, or with it cut short, would take those away from the running
app: a customer project loses its access. A plan shape this tree does not name would stop
every question at the worker's settings: refused, whatever is allowed. This compares
local.env (as mise loads it) with the deployed worker's environment and prints only whether
each is there, never a value but the plan's shape names.
With no AWS profile (the machine's ~/.config/knoria/aws.env) it refuses before asking AWS.

    uv run python scripts/deploy_env_check.py
    (KNORIA_ALLOW_ENV_CHANGE=1 to drop one on purpose)
"""

import os
import sys

import boto3


def _worker_env() -> dict[str, str]:
    resources = boto3.client("cloudformation").describe_stack_resources(StackName="Knoria-App")
    [worker] = [
        r["PhysicalResourceId"]
        for r in resources["StackResources"]
        if r["ResourceType"] == "AWS::Lambda::Function"
        and r["LogicalResourceId"].startswith("AnalysisWorker")
    ]
    config = boto3.client("lambda").get_function_configuration(FunctionName=worker)
    variables: dict[str, str] = config.get("Environment", {}).get("Variables", {})
    return variables


def _pairs(value: str) -> set[str]:
    return {p.strip() for p in value.split(",") if p.strip()}


def _plan(deployed: dict[str, str]) -> tuple[str, list[str]]:
    """The plan compiler beside phase 1 (plan/shadow.py), said: its shadow, and the shapes
    it answers by name. Why the deploy cannot go (a shape this tree does not know), and
    what it would drop: the plan turned off altogether stops the shadow lines a shape's
    switch is decided on. Taking a shape out of local.env is how it is reverted."""
    from knoria_core.query.plan.shadow import named_shapes

    def plan_of(env: dict[str, str] | os._Environ[str]) -> tuple[bool, frozenset[str]]:
        return env.get("KNORIA_PLAN_SHADOW", "") not in ("", "0"), named_shapes(
            env.get("KNORIA_PLAN_SHAPES", "")
        )

    try:
        shadow_now, shapes_now = plan_of(os.environ)
    except ValueError as error:
        return f"KNORIA_PLAN_SHAPES in local.env: {error}", []
    try:
        shadow_was, shapes_was = plan_of(deployed)
    except ValueError:  # one this tree no longer names: said as it is
        shadow_was = deployed.get("KNORIA_PLAN_SHADOW", "") not in ("", "0")
        shapes_was = frozenset(s.strip() for s in deployed["KNORIA_PLAN_SHAPES"].split(","))
    on = {True: "on", False: "off"}
    print(f"KNORIA_PLAN_SHADOW: deployed {on[shadow_was]}, local.env {on[shadow_now]}")
    turned = [
        f"{how} {', '.join(sorted(these))}"
        for how, these in (("on", shapes_now - shapes_was), ("off", shapes_was - shapes_now))
        if these
    ]
    print(
        f"KNORIA_PLAN_SHAPES: deployed {', '.join(sorted(shapes_was)) or '-'},"
        f" local.env {', '.join(sorted(shapes_now)) or '-'}"
        + (f" (switches {'; '.join(turned)})" if turned else "")
    )
    if (shadow_was or shapes_was) and not (shadow_now or shapes_now):
        return "", ["the plan compiler is on in the deployed app but local.env turns it off"]
    return "", []


def main() -> int:
    if not os.environ.get("AWS_PROFILE"):
        print("deploy-env: AWS_PROFILE is not set (~/.config/knoria/aws.env, read by mise.toml)")
        return 1
    deployed = _worker_env()
    problems = []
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
    refused, plan_problems = _plan(deployed)
    if refused:
        # The worker reads its settings before every question: a shape this tree does not
        # name would stop them all, so no KNORIA_ALLOW_ENV_CHANGE lets it through.
        print(f"deploy-env: {refused}")
        return 1
    problems += plan_problems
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
    # The API's origin check, said: enforce unless local.env (or the first deploy) says report.
    print(
        f"KNORIA_ORIGIN_CHECK: deployed {deployed.get('KNORIA_ORIGIN_CHECK', 'none')},"
        f" this deploy {os.environ.get('KNORIA_ORIGIN_CHECK', 'enforce')}"
    )
    for name in ("KNORIA_SPEC_ENGINE", "KNORIA_ALARM_EMAIL"):
        print(f"{name}: local.env {'set' if os.environ.get(name) else 'not set'}")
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
