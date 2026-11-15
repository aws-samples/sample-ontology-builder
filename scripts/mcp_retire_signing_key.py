"""Permanently deny an old MCP signing kid. Dry-run by default; never deletes a KMS key."""

import argparse
import json
import time

import boto3

from adapters.persistence.mcp_oauth import DynamoOAuthState
from application.mcp_oauth.connections import AuditContext, audit_change
from application.mcp_oauth.key_policy import POLICY_KEY, KeyPolicy
from application.mcp_oauth.state import Change


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", required=True)
    parser.add_argument("--retire", required=True)
    parser.add_argument("--active-kid", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.retire == args.active_kid:
        parser.error("Switch the signing key before retiring it.")
    store = DynamoOAuthState(args.table)
    for _ in range(8):
        snapshot = store.read(POLICY_KEY)
        policy = KeyPolicy.model_validate(snapshot.value) if snapshot else KeyPolicy()
        if args.retire in policy.retired_kids:
            print(json.dumps({"already_retired": args.retire}))
            return
        proposed = KeyPolicy(retired_kids=tuple(sorted({*policy.retired_kids, args.retire})))
        if not args.apply:
            print(json.dumps({"dry_run": True, "retired_kids": proposed.retired_kids}))
            return
        actor = boto3.client("sts").get_caller_identity()["Arn"]
        if store.commit(
            [
                Change(
                    POLICY_KEY,
                    snapshot.version if snapshot else None,
                    proposed.model_dump(mode="json"),
                ),
                audit_change(
                    int(time.time()),
                    AuditContext(
                        actor_type="system", actor_id=actor, request_id=f"retire-{args.retire}"
                    ),
                    "key.retired",
                    None,
                    reason=args.retire,
                ),
            ]
        ):
            print(json.dumps({"retired": args.retire}))
            return
    raise RuntimeError("The signing-key policy changed concurrently.")


if __name__ == "__main__":
    main()
