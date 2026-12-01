"""A connection Knoria makes (core.sources.managed_connection): its names, its checklist and
its grants, without AWS."""

import json

import pytest

from core.sources.managed_connection import (
    CATALOG_MAX,
    Database,
    Endpoint,
    Names,
    Network,
    Route,
    Rule,
    SecretCandidate,
    Subnet,
    choose_subnet,
    connector_policy,
    plan,
    reader_policy,
    reader_trust,
)

NAMES = Names(install="apne2", connection="c0ffee1234567890")


def test_every_name_is_under_the_installs_prefix_and_athenas_follow_the_catalog():
    assert NAMES.catalog == "knoria_apne2_c0ffee12" and len(NAMES.catalog) <= CATALOG_MAX
    assert NAMES.stack == "athenafederatedcatalog-knoria-apne2-c0ffee12"
    assert NAMES.function == "athenafederatedcatalog_knoria_apne2_c0ffee12"
    for name in (NAMES.glue_connection, NAMES.connector_role, NAMES.reader_role, NAMES.secret):
        assert name.startswith("knoria-apne2-conn-")
    assert NAMES.tags("p1") == {
        "knoria:install": "apne2",
        "knoria:connection": "c0ffee1234567890",
        "knoria:project": "p1",
    }
    longest = Names(install="a" * 12, connection="b" * 32)
    assert len(longest.catalog) <= CATALOG_MAX


@pytest.mark.parametrize(
    ("install", "connection"), [("Apne2", "c0ffee12"), ("apne2", "c0ffee"), ("a-b", "c0ffee12")]
)
def test_a_name_part_outside_letters_and_digits_is_refused(install, connection):
    with pytest.raises(ValueError):
        Names(install=install, connection=connection)


def subnet(ident, cidr, az="ap-northeast-2a", routes=(), table="rtb-1"):
    return Subnet(id=ident, cidr=cidr, availability_zone=az, routes=list(routes), route_table=table)


def database(*, subnets, endpoints=(), rules=None, port=5432):
    return Database(
        engine="postgresql",
        kind="aurora",
        identifier="dvd",
        host="dvd.cluster.example",
        port=port,
        database="dvd",
        security_groups=["sg-db"],
        network=Network(
            vpc="vpc-1",
            vpc_cidrs=["10.0.0.0/16"],
            subnets=list(subnets),
            endpoints=list(endpoints),
            group_rules=rules or {},
        ),
    )


NAT = Route(destination="0.0.0.0/0", target="nat-1")
IGW = Route(destination="0.0.0.0/0", target="igw-1")
MANAGED = SecretCandidate(
    arn="arn:aws:secretsmanager:r:1:secret:rds!cluster-x", name="rds!cluster-x", origin="managed"
)


def test_the_connector_goes_in_a_private_subnet_reaching_a_nat_first():
    public = subnet("subnet-pub", "10.0.0.0/24", routes=[IGW])
    isolated = subnet("subnet-iso", "10.0.1.0/24")
    natted = subnet("subnet-nat", "10.0.2.0/24", routes=[NAT])
    assert choose_subnet(database(subnets=[public, isolated, natted])).id == "subnet-nat"
    assert choose_subnet(database(subnets=[public, isolated])).id == "subnet-iso"
    assert choose_subnet(database(subnets=[public])).id == "subnet-pub"
    with pytest.raises(ValueError):
        choose_subnet(database(subnets=[]))


def by_code(found):
    return {c.code: c for c in found.checks}


def test_behind_a_nat_only_the_db_port_and_the_secret_ask_consent():
    found = plan(
        database(subnets=[subnet("s", "10.0.2.0/24", routes=[NAT])]),
        MANAGED,
        connector_group="knoria-g",
        own_prefix="knoria-apne2-conn",
    )
    checks = by_code(found)
    assert [checks[f"reach.{s}"].ok for s in ("secretsmanager", "s3", "glue")] == [True, True, True]
    db = checks["db_port"]
    assert not db.ok and db.change is not None and db.change.kind == "db_rule"
    assert db.change.target == "sg-db" and db.change.detail == {
        "protocol": "tcp",
        "port": 5432,
        "from_group": "knoria-g",
    }
    assert checks["secret"].change is not None and checks["secret"].change.kind == "secret_read"
    assert [c.kind for c in found.changes] == ["db_rule", "secret_read"]


@pytest.mark.parametrize(
    ("rule", "admitted"),
    [
        (Rule(from_port=5432, to_port=5432, cidr="10.0.0.0/16"), True),  # the VPC
        (Rule(from_port=5400, to_port=5500, cidr="10.0.2.0/24"), True),  # the subnet, a range
        (Rule(protocol="-1", cidr="0.0.0.0/0"), True),
        (Rule(from_port=5432, to_port=5432, cidr="10.0.3.0/24"), False),  # another subnet
        (Rule(from_port=3306, to_port=3306, cidr="10.0.0.0/16"), False),  # another port
        (Rule(from_port=5432, to_port=5432, group="sg-app"), False),  # another group
    ],
)
def test_the_db_port_holds_only_for_a_rule_admitting_the_connectors_subnet(rule, admitted):
    db = database(subnets=[subnet("s", "10.0.2.0/24", routes=[NAT])], rules={"sg-db": [rule]})
    check = by_code(plan(db, MANAGED, connector_group="g", own_prefix="knoria-apne2-conn"))[
        "db_port"
    ]
    assert check.ok is admitted and (check.change is None) is admitted


def test_without_a_nat_each_service_needs_an_endpoint_that_admits_the_subnet():
    isolated = subnet("s", "10.0.1.0/24", table="rtb-9")
    endpoints = [
        Endpoint(service="s3", kind="Gateway", id="vpce-s3", route_tables=["rtb-9"]),
        Endpoint(
            service="secretsmanager",
            kind="Interface",
            id="vpce-sm",
            private_dns=True,
            security_groups=["sg-ep"],
        ),
        Endpoint(
            service="glue",
            kind="Interface",
            id="vpce-glue",
            private_dns=True,
            security_groups=["sg-closed"],
        ),
    ]
    rules = {"sg-ep": [Rule(from_port=443, to_port=443, cidr="10.0.0.0/16")]}
    checks = by_code(
        plan(
            database(subnets=[isolated], endpoints=endpoints, rules=rules),
            MANAGED,
            connector_group="g",
            own_prefix="knoria-apne2-conn",
        )
    )
    assert checks["reach.s3"].ok and checks["reach.secretsmanager"].ok
    glue = checks["reach.glue"]
    assert not glue.ok and glue.reason == "endpoint_closed"
    assert (
        glue.change is not None
        and glue.change.kind == "endpoint_rule"
        and glue.change.target == "sg-closed"
    )
    # None at all: each one is a change to make.
    bare = by_code(
        plan(
            database(subnets=[isolated]),
            MANAGED,
            connector_group="g",
            own_prefix="knoria-apne2-conn",
        )
    )
    assert {bare[f"reach.{s}"].change.service for s in ("secretsmanager", "s3", "glue")} == {
        "secretsmanager",
        "s3",
        "glue",
    }
    assert bare["reach.s3"].change.detail == {"type": "Gateway", "route_table": "rtb-9"}
    # A gateway of another route table does not reach this subnet.
    other = [Endpoint(service="s3", kind="Gateway", id="vpce-s3", route_tables=["rtb-1"])]
    assert not by_code(
        plan(
            database(subnets=[isolated], endpoints=other),
            MANAGED,
            connector_group="g",
            own_prefix="knoria-apne2-conn",
        )
    )["reach.s3"].ok


def test_a_secret_of_knorias_own_needs_no_consent_and_none_is_no_connection():
    nat = [subnet("s", "10.0.2.0/24", routes=[NAT])]
    own = SecretCandidate(arn="arn:x", name="knoria-apne2-conn-c0ffee12", origin="found")
    assert by_code(
        plan(database(subnets=nat), own, connector_group="g", own_prefix="knoria-apne2-conn")
    )["secret"].ok
    # Another secret named knoria-… (a person's, another install's) is read only with consent.
    theirs = SecretCandidate(arn="arn:y", name="knoria-jdbc-test-reader", origin="found")
    assert (
        by_code(
            plan(database(subnets=nat), theirs, connector_group="g", own_prefix="knoria-apne2-conn")
        )["secret"].change
        is not None
    )
    missing = by_code(
        plan(database(subnets=nat), None, connector_group="g", own_prefix="knoria-apne2-conn")
    )["secret"]
    assert not missing.ok and missing.change is None and missing.reason == "none"
    keyed = SecretCandidate(
        arn="arn:s", name="db-reader", origin="found", kms_key_id="arn:aws:kms:r:1:key/k"
    )
    change = by_code(
        plan(database(subnets=nat), keyed, connector_group="g", own_prefix="knoria-apne2-conn")
    )["secret"].change
    assert change is not None and change.detail == {"kms_key_id": "arn:aws:kms:r:1:key/k"}


def resources(policy):
    return [
        r
        for s in policy["Statement"]
        for r in ([s["Resource"]] if isinstance(s["Resource"], str) else s["Resource"])
    ]


def test_the_connectors_grants_name_its_secret_its_logs_its_spill_and_its_connection():
    policy = connector_policy(
        NAMES,
        region="ap-northeast-2",
        account="111122223333",
        secret_arn="arn:aws:secretsmanager:s",
        kms_key_arn=None,
        bucket="knoria-apne2-conn-111122223333",
    )
    named = resources(policy)
    assert "arn:aws:secretsmanager:s" in named
    assert "arn:aws:s3:::knoria-apne2-conn-111122223333/spill/c0ffee1234567890/*" in named
    assert "arn:aws:glue:ap-northeast-2:111122223333:connection/knoria-apne2-conn-c0ffee12" in named
    assert not any("kms" in json.dumps(s) for s in policy["Statement"])
    # Only these two take any resource: Athena's own read of a query, and the ENIs a VPC
    # Lambda manages (they have no resource ARN before they exist).
    wide = {
        a
        for s in policy["Statement"]
        if s["Resource"] == "*"
        for a in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])
    }
    assert wide == {
        "athena:GetQueryExecution",
        "ec2:CreateNetworkInterface",
        "ec2:DeleteNetworkInterface",
        "ec2:DescribeNetworkInterfaces",
        "ec2:DetachNetworkInterface",
    }
    keyed = connector_policy(
        NAMES,
        region="r",
        account="1",
        secret_arn="s",
        kms_key_arn="arn:aws:kms:r:1:key/k",
        bucket="b",
    )
    [kms] = [s for s in keyed["Statement"] if s["Action"] == "kms:Decrypt"]
    assert kms["Resource"] == "arn:aws:kms:r:1:key/k"
    assert kms["Condition"] == {
        "StringEquals": {"kms:ViaService": "secretsmanager.r.amazonaws.com"}
    }


def test_the_reader_trusts_the_worker_for_its_project_and_reads_only_its_catalog():
    trust = reader_trust("arn:aws:iam::1:role/Knoria-apne2-Worker", "p1")
    [statement] = trust["Statement"]
    assert statement["Principal"] == {"AWS": "arn:aws:iam::1:role/Knoria-apne2-Worker"}
    assert statement["Condition"] == {
        "StringEquals": {"sts:ExternalId": "knoria-p1"},
        "StringLike": {"sts:RoleSessionName": "text2sql-knoria-*"},
    }
    policy = reader_policy(
        NAMES, region="r", account="1", workgroup="knoria-apne2-conn", bucket="b", project_id="p1"
    )
    named = resources(policy)
    assert "arn:aws:athena:r:1:datacatalog/knoria_apne2_c0ffee12" in named
    assert "arn:aws:athena:r:1:workgroup/knoria-apne2-conn" in named
    assert "arn:aws:lambda:r:1:function:athenafederatedcatalog_knoria_apne2_c0ffee12" in named
    assert {"arn:aws:s3:::b/results/p1/*", "arn:aws:s3:::b/spill/c0ffee1234567890/*"} <= set(named)
    assert "*" not in named
