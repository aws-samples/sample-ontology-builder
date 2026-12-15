"""Check the role-specific grants in docs/operations/iam/narrow-roles.json.
Each AWS call their entry points reach through a name the code references needs actions
the role is granted, or a person has said it is not made. It may say too much, never too
little: a flagged call is decided, the action added or the call named not made."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import aws_sites
from test_aws_calls import listed

ROOT = Path(__file__).parents[3]
ROLE_FILE = ROOT / "docs/operations/iam/narrow-roles.json"
NARROW = {role: spec for role, spec in json.loads(ROLE_FILE.read_text()).items() if role != "_"}


def matches(pattern: str, action: str) -> bool:
    return pattern == action or (pattern.endswith("*") and action.startswith(pattern[:-1]))


def test_every_call_a_narrow_role_reaches_is_granted_or_said_not_made(monkeypatch):
    every = aws_sites.modules()
    sites = aws_sites.sites(every)
    calls = listed()
    missing = {}
    for role, spec in NARROW.items():
        monkeypatch.setitem(aws_sites.ENTRY, role, (spec["entry"],))
        reached = aws_sites.reached(every, role)
        for site, made in sites.items():
            if site not in reached:
                continue
            said = set(spec["not_made"].get(f"{site[0]}:{site[1]}", []))
            for call in sorted(made - said):
                needs = (
                    spec.get("call_actions", {})
                    .get(f"{site[0]}:{site[1]}", {})
                    .get(call, calls.get(call, ("?", ""))[0].split())
                )
                lacking = [a for a in needs if not any(matches(g, a) for g in spec["actions"])]
                if lacking:
                    missing.setdefault(role, []).append(f"{site[0]}:{site[1]} {call}: {lacking}")
    assert not missing, missing


def test_what_is_said_not_made_is_made_there_at_all():
    sites = aws_sites.sites(aws_sites.modules())
    for role, spec in NARROW.items():
        for where, calls in spec["not_made"].items():
            module, name = where.split(":")
            assert set(calls) <= sites.get((module, name), set()), f"{role}: {where}"


def test_role_specific_transaction_permissions_are_a_subset_of_the_recorded_operation():
    sites = aws_sites.sites(aws_sites.modules())
    calls = listed()
    for role, spec in NARROW.items():
        for where, overrides in spec.get("call_actions", {}).items():
            module, name = where.split(":")
            for call, needs in overrides.items():
                assert call == "dynamodb TransactWriteItems", (role, where, call)
                assert call in sites[(module, name)]
                assert set(needs) <= set(calls[call][0].split())
                assert call not in spec["not_made"].get(where, [])
