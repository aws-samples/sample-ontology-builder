"""A scoped person's session policy grants their tables alone, collapses a database to
`*` (and their data to the folder it shares) only when every table under it is theirs,
and is refused, never widened, past the size AWS takes."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from knoria_core.sources.scope_policy import FRESH_FOR, Located, PolicyRefused, session_policy

KNOWN = [
    Located("sales", "orders", "s3://lake/sales/orders/"),
    Located("sales", "refunds", "s3://lake/sales/refunds"),
    Located("users", "profiles", "s3://lake/users/profiles/"),
]


NOW = datetime.now(UTC)


def policy(readable, known=KNOWN, captured_at=NOW):
    return json.loads(
        session_policy(
            account="123456789012",
            region="ap-northeast-2",
            workgroup="primary",
            output_location="s3://results/athena/",
            readable=readable,
            known=known,
            captured_at=captured_at,
            now=NOW,
        )
    )


def resources(p, action):
    found = []
    for statement in p["Statement"]:
        if action in statement["Action"]:
            listed = statement["Resource"]
            found += [listed] if isinstance(listed, str) else listed
    return found


GLUE = "arn:aws:glue:ap-northeast-2:123456789012"


def test_it_grants_the_readable_tables_and_where_their_data_lies_alone():
    p = policy({"sales.orders"})

    glue = resources(p, "glue:GetTable")
    assert f"{GLUE}:table/sales/orders" in glue
    assert not [r for r in glue if "refunds" in r or "profiles" in r or r.endswith("/*")]
    places = resources(p, "s3:GetObject")
    assert "arn:aws:s3:::lake/sales/orders/*" in places
    assert not [r for r in places if "refunds" in r or r == "arn:aws:s3:::lake/sales/*"]
    assert "arn:aws:s3:::results/athena/*" in resources(p, "s3:PutObject")
    # A query naming a partition's values reads that partition by them (glue:GetPartition).
    assert resources(p, "glue:GetPartition") == glue


def test_a_database_is_collapsed_only_when_every_table_it_holds_is_readable():
    whole = policy({"sales.orders", "sales.refunds"})
    assert f"{GLUE}:table/sales/*" in resources(whole, "glue:GetTable")
    assert "arn:aws:s3:::lake/sales/*" in resources(whole, "s3:GetObject")

    part = policy({"sales.orders", "users.profiles"})
    glue = resources(part, "glue:GetTable")
    assert f"{GLUE}:table/sales/*" not in glue and f"{GLUE}:table/sales/orders" in glue
    assert f"{GLUE}:table/users/*" in glue  # its one table is readable: that is every table
    assert "arn:aws:s3:::lake/*" not in resources(part, "s3:GetObject")  # refunds lies under it


def test_a_folder_is_not_collapsed_when_a_table_not_readable_lies_under_it():
    secret = Located("sales", "secret", "s3://lake/sales/secret/")
    p = policy({"sales.orders", "sales.refunds"}, [*KNOWN, secret])

    places = resources(p, "s3:GetObject")
    assert "arn:aws:s3:::lake/sales/*" not in places
    assert set(places) >= {"arn:aws:s3:::lake/sales/orders/*", "arn:aws:s3:::lake/sales/refunds/*"}
    assert f"{GLUE}:table/sales/*" not in resources(p, "glue:GetTable")


def test_a_scope_too_fine_for_the_size_aws_takes_is_refused_not_widened():
    many = [Located("dw", f"table_{i:03d}", f"s3://lake/dw/table_{i:03d}/") for i in range(60)]
    readable = {t.id for t in many[:-1]}  # all but one: nothing collapses

    with pytest.raises(PolicyRefused) as refused:
        policy(readable, many)
    assert refused.value.code == "scope.policy_too_large"
    # Every table readable: the database and the folder their data shares collapse.
    whole = policy({t.id for t in many}, many)
    assert "arn:aws:s3:::lake/dw/*" in resources(whole, "s3:GetObject")


def test_a_readable_table_with_no_known_place_is_refused():
    with pytest.raises(PolicyRefused) as refused:
        policy({"x.y"}, [Located("x", "y", "")])
    assert refused.value.code == "scope.location_unknown"


def test_a_database_is_not_collapsed_on_a_capture_too_old_to_be_its_whole_list():
    stale = policy(
        {"sales.orders", "sales.refunds"}, captured_at=NOW - FRESH_FOR - timedelta(hours=1)
    )
    glue = resources(stale, "glue:GetTable")
    assert f"{GLUE}:table/sales/*" not in glue
    assert {f"{GLUE}:table/sales/orders", f"{GLUE}:table/sales/refunds"} <= set(glue)
    # With no capture time, none either.
    assert f"{GLUE}:table/sales/*" not in resources(
        policy({"sales.orders", "sales.refunds"}, captured_at=None), "glue:GetTable"
    )
