"""Making and removing a managed connection (adapters.warehouse.connection_provisioner),
against fake AWS clients that hold what was made: each step makes its thing once, a
failure undoes what was made, and removal removes what the record says and nothing else."""

import json
from typing import Any

import pytest
from botocore.exceptions import ClientError

from adapters.warehouse.connection_provisioner import Install, Provisioner
from application.projects.managed_connections import (
    ConnectedDatabase,
    Consent,
    InMemoryManagedConnections,
    ManagedConnection,
)
from core.sources.managed_connection import Change

INSTALL = Install(
    install="apne2",
    region="ap-northeast-2",
    account="111122223333",
    worker_role_arn="arn:aws:iam::111122223333:role/Knoria-apne2-Worker",
    boundary_arn="arn:aws:iam::111122223333:policy/knoria-apne2-conn-boundary",
    bucket="knoria-apne2-conn-111122223333",
    workgroup="knoria-apne2-conn",
)


def error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "op")


class World:
    """The account, as the fakes hold it."""

    def __init__(self) -> None:
        self.groups: dict[str, dict[str, Any]] = {"sg-db": {"name": "customer-db", "rules": {}}}
        self.roles: dict[str, dict[str, Any]] = {}
        self.connections: dict[str, dict[str, Any]] = {}
        self.catalogs: dict[str, dict[str, Any]] = {}
        self.endpoints: dict[str, dict[str, Any]] = {}
        self.secrets: dict[str, str] = {}
        self.calls: list[str] = []
        self.fail: str = ""  # an operation that raises AccessDenied
        self.unseen = 0  # looks at a catalog just made that do not find it yet
        self.rolled = False  # Athena's stack rolled back (the catalog never made)
        self.n = 0

    def id(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}-{self.n:04d}"

    def call(self, name: str) -> None:
        self.calls.append(name)
        if name == self.fail:
            raise error("AccessDenied")


class Ec2:
    def __init__(self, w: World) -> None:
        self.w = w

    def describe_security_groups(self, Filters):
        name = next(f["Values"][0] for f in Filters if f["Name"] == "group-name")
        return {
            "SecurityGroups": [
                {"GroupId": g} for g, v in self.w.groups.items() if v["name"] == name
            ]
        }

    def create_security_group(self, GroupName, Description, VpcId, TagSpecifications):
        self.w.call("ec2.create_security_group")
        group = self.w.id("sg")
        self.w.groups[group] = {"name": GroupName, "rules": {}}
        return {"GroupId": group}

    def revoke_security_group_egress(self, **_):
        self.w.call("ec2.revoke_security_group_egress")

    def authorize_security_group_egress(self, **_):
        self.w.call("ec2.authorize_security_group_egress")

    def authorize_security_group_ingress(self, GroupId, IpPermissions, TagSpecifications=None):
        self.w.call("ec2.authorize_security_group_ingress")
        rules = self.w.groups[GroupId]["rules"]
        key = json.dumps(IpPermissions, sort_keys=True)
        if key in [r["key"] for r in rules.values()]:
            raise error("InvalidPermission.Duplicate")
        rule = self.w.id("sgr")
        tags = {t["Key"]: t["Value"] for s in TagSpecifications or [] for t in s["Tags"]}
        rules[rule] = {"key": key, "tags": tags}
        return {"SecurityGroupRules": [{"SecurityGroupRuleId": rule}]}

    def describe_security_group_rules(self, Filters):
        group = next(f["Values"][0] for f in Filters if f["Name"] == "group-id")
        connection = next(f["Values"][0] for f in Filters if f["Name"] == "tag:knoria:connection")
        rules = self.w.groups[group]["rules"]
        return {
            "SecurityGroupRules": [
                {"SecurityGroupRuleId": r}
                for r, v in rules.items()
                if v["tags"].get("knoria:connection") == connection
            ]
        }

    def revoke_security_group_ingress(self, GroupId, SecurityGroupRuleIds):
        self.w.call("ec2.revoke_security_group_ingress")
        for r in SecurityGroupRuleIds:
            if r not in self.w.groups[GroupId]["rules"]:
                raise error("InvalidSecurityGroupRuleId.NotFound")
            del self.w.groups[GroupId]["rules"][r]

    def delete_security_group(self, GroupId):
        self.w.call("ec2.delete_security_group")
        if GroupId not in self.w.groups:
            raise error("InvalidGroup.NotFound")
        del self.w.groups[GroupId]

    def describe_vpc_endpoints(self, Filters=None, VpcEndpointIds=None):
        if VpcEndpointIds:
            return {"VpcEndpoints": [{"State": "available"} for _ in VpcEndpointIds]}
        service = next(f["Values"][0] for f in Filters if f["Name"] == "service-name")
        return {
            "VpcEndpoints": [
                {"VpcEndpointId": e} for e, v in self.w.endpoints.items() if v["service"] == service
            ]
        }

    def create_vpc_endpoint(self, ServiceName, **_):
        self.w.call("ec2.create_vpc_endpoint")
        endpoint = self.w.id("vpce")
        self.w.endpoints[endpoint] = {"service": ServiceName}
        return {"VpcEndpoint": {"VpcEndpointId": endpoint}}

    def delete_vpc_endpoints(self, VpcEndpointIds):
        self.w.call("ec2.delete_vpc_endpoints")
        for e in VpcEndpointIds:
            self.w.endpoints.pop(e)


class Iam:
    def __init__(self, w: World) -> None:
        self.w = w

    def create_role(
        self, RoleName, AssumeRolePolicyDocument, PermissionsBoundary, Description, Tags
    ):
        self.w.call("iam.create_role")
        if RoleName in self.w.roles:
            raise error("EntityAlreadyExists")
        arn = f"arn:aws:iam::111122223333:role/{RoleName}"
        self.w.roles[RoleName] = {
            "arn": arn,
            "trust": json.loads(AssumeRolePolicyDocument),
            "boundary": PermissionsBoundary,
            "policies": {},
        }
        return {"Role": {"Arn": arn}}

    def get_role(self, RoleName):
        return {"Role": {"Arn": self.w.roles[RoleName]["arn"]}}

    def update_assume_role_policy(self, RoleName, PolicyDocument):
        self.w.roles[RoleName]["trust"] = json.loads(PolicyDocument)

    def put_role_policy(self, RoleName, PolicyName, PolicyDocument):
        self.w.call("iam.put_role_policy")
        self.w.roles[RoleName]["policies"][PolicyName] = json.loads(PolicyDocument)

    def list_role_policies(self, RoleName):
        if RoleName not in self.w.roles:
            raise error("NoSuchEntity")
        return {"PolicyNames": list(self.w.roles[RoleName]["policies"])}

    def delete_role_policy(self, RoleName, PolicyName):
        del self.w.roles[RoleName]["policies"][PolicyName]

    def delete_role(self, RoleName):
        self.w.call("iam.delete_role")
        del self.w.roles[RoleName]


class Glue:
    def __init__(self, w: World) -> None:
        self.w = w

    def create_connection(self, ConnectionInput, Tags):
        self.w.call("glue.create_connection")
        if ConnectionInput["Name"] in self.w.connections:
            raise error("AlreadyExistsException")
        self.w.connections[ConnectionInput["Name"]] = ConnectionInput

    def delete_connection(self, ConnectionName):
        self.w.call("glue.delete_connection")
        if ConnectionName not in self.w.connections:
            raise error("EntityNotFoundException")
        del self.w.connections[ConnectionName]


class Athena:
    def __init__(self, w: World) -> None:
        self.w = w

    def create_data_catalog(self, Name, Type, Parameters, Tags):
        self.w.call("athena.create_data_catalog")
        if Name in self.w.catalogs:
            raise error("InvalidRequestException")
        self.w.catalogs[Name] = {
            "Type": Type,
            "Parameters": Parameters,
            "Status": "CREATE_IN_PROGRESS",
        }

    def get_data_catalog(self, Name):
        if self.w.unseen:  # just made: not found for a moment
            self.w.unseen -= 1
            raise ClientError(
                {
                    "Error": {
                        "Code": "InvalidRequestException",
                        "Message": f"DataCatalog {Name} was not found.",
                    }
                },
                "op",
            )
        if Name not in self.w.catalogs:
            raise ClientError(
                {"Error": {"Code": "InvalidRequestException", "Message": "Catalog not found"}}, "op"
            )
        catalog = self.w.catalogs[Name]
        if catalog["Status"] == "CREATE_IN_PROGRESS":
            catalog["Status"] = "CREATE_COMPLETE"  # the next look sees it made
            return {"DataCatalog": {**catalog, "Status": "CREATE_IN_PROGRESS"}}
        return {"DataCatalog": catalog}

    def list_databases(self, CatalogName):
        self.w.call("athena.list_databases")
        return {"DatabaseList": [{"Name": "public"}, {"Name": "pg_catalog"}, {"Name": "sales"}]}

    def delete_data_catalog(self, Name, DeleteCatalogOnly):
        self.w.call("athena.delete_data_catalog")
        assert DeleteCatalogOnly is False
        del self.w.catalogs[Name]


class Secrets:
    def __init__(self, w: World) -> None:
        self.w = w

    def create_secret(self, Name, SecretString, Description, Tags):
        self.w.call("secretsmanager.create_secret")
        arn = f"arn:aws:secretsmanager:r:1:secret:{Name}-abc"
        self.w.secrets[arn] = SecretString
        return {"ARN": arn}

    def delete_secret(self, SecretId, RecoveryWindowInDays):
        self.w.call("secretsmanager.delete_secret")
        del self.w.secrets[SecretId]


class Cfn:
    """Athena's stack, as CloudFormation says it: not made, or rolled back (w.rolled)."""

    def __init__(self, w: World) -> None:
        self.w = w

    def describe_stacks(self, StackName):
        if not self.w.rolled:
            raise error("ValidationError")
        return {"Stacks": [{"StackStatus": "ROLLBACK_COMPLETE"}]}

    def describe_stack_events(self, StackName):
        reason = "User: x is not authorized to perform: cloudformation:CreateChangeSet"
        return {
            "StackEvents": [
                {"ResourceStatus": "CREATE_IN_PROGRESS", "ResourceStatusReason": reason}
            ]
        }


class Session:
    def __init__(self, w: World) -> None:
        self.clients = {
            "ec2": Ec2(w),
            "iam": Iam(w),
            "glue": Glue(w),
            "athena": Athena(w),
            "secretsmanager": Secrets(w),
            "cloudformation": Cfn(w),
        }

    def client(self, name: str) -> Any:
        return self.clients[name]


def connection(**changes) -> ManagedConnection:
    values: dict[str, Any] = {
        "id": "c0ffee1234567890",
        "project_id": "p1",
        "created_by": "owner",
        "engine": "postgresql",
        "db": ConnectedDatabase(
            kind="aurora",
            identifier="dvd",
            host="dvd.example",
            port=5432,
            database="dvd",
            vpc="vpc-1",
            security_groups=["sg-db"],
        ),
        "secret_arn": "arn:aws:secretsmanager:r:1:secret:rds!cluster-x",
        "subnet": "subnet-a",
        "availability_zone": "ap-northeast-2a",
    }
    return ManagedConnection(**(values | changes))


def agreed(*changes: Change) -> list[Consent]:
    from datetime import UTC, datetime

    return [Consent(change=c, agreed_by="owner", agreed_at=datetime.now(UTC)) for c in changes]


DB_RULE = Change(kind="db_rule", target="sg-db", port=5432, detail={})
GLUE_ENDPOINT = Change(
    kind="endpoint", target="vpc-1", service="glue", detail={"type": "Interface"}
)


def made(w: World | None = None):
    w = w or World()
    store = InMemoryManagedConnections()
    return w, store, Provisioner(INSTALL, store, Session(w), sleep=lambda _s: None)  # type: ignore[arg-type]


def test_every_step_makes_its_thing_once_and_the_record_says_what_was_made():
    w, store, provisioner = made()
    c = connection(consents=agreed(DB_RULE, GLUE_ENDPOINT))
    store.put(c)
    done = provisioner.provision(c)
    assert done.status == "ready", done.error
    assert [m.kind for m in done.made] == [
        "security_group",
        "db_rule",
        "endpoint",
        "connector_role",
        "glue_connection",
        "catalog",
        "reader_role",
    ]
    assert done.catalog == "knoria_apne2_c0ffee12"
    assert done.databases == ["public", "sales"]  # the engine's own schema not offered
    assert done.reader_role_arn.endswith("/knoria-apne2-conn-c0ffee12-reader")
    assert done.output_location == "s3://knoria-apne2-conn-111122223333/results/p1/"
    connector = w.roles["knoria-apne2-conn-c0ffee12-connector"]
    reader = w.roles["knoria-apne2-conn-c0ffee12-reader"]
    assert connector["boundary"] == reader["boundary"] == INSTALL.boundary_arn
    assert reader["trust"]["Statement"][0]["Condition"]["StringEquals"] == {
        "sts:ExternalId": "knoria-p1"
    }
    params = w.catalogs["knoria_apne2_c0ffee12"]["Parameters"]
    assert params["lambda-role-arn"] == connector["arn"]  # the stack makes no role
    glue = w.connections["knoria-apne2-conn-c0ffee12"]
    assert glue["ValidateForComputeEnvironments"] == ["ATHENA"]
    assert glue["AuthenticationConfiguration"]["SecretArn"] == c.secret_arn
    assert glue["AthenaProperties"] == {
        "spill_bucket": INSTALL.bucket,
        "spill_prefix": "spill/c0ffee1234567890",
    }
    # Run again: nothing is made twice.
    before = list(w.calls)
    again = provisioner.provision(store.get("p1", c.id))
    assert again.status == "ready" and w.calls == before


def test_no_consent_no_change_of_a_customer_group_or_endpoint():
    w, store, provisioner = made()
    c = connection()
    store.put(c)
    done = provisioner.provision(c)
    assert done.status == "ready"
    assert w.groups["sg-db"]["rules"] == {} and w.endpoints == {}
    assert done.step("db_rule").status == "skipped" and done.step("endpoints").status == "skipped"


def test_a_failed_step_undoes_what_was_made_and_says_where():
    w, store, provisioner = made()
    w.fail = "athena.create_data_catalog"
    c = connection(consents=agreed(DB_RULE))
    store.put(c)
    done = provisioner.provision(c)
    assert done.status == "failed" and done.error == "catalog:access_denied"
    assert done.step("catalog").status == "failed" and done.step("catalog").error == "access_denied"
    assert done.made == []
    assert w.roles == {} and w.connections == {} and w.catalogs == {}
    assert (
        list(w.groups) == ["sg-db"] and w.groups["sg-db"]["rules"] == {}
    )  # the rule, not the group


def test_removing_takes_away_what_was_made_and_the_rule_alone_of_the_customers_group():
    w, store, provisioner = made()
    w.groups["sg-db"]["rules"]["sgr-theirs"] = {"key": "theirs", "tags": {}}
    c = connection(consents=agreed(DB_RULE, GLUE_ENDPOINT))
    store.put(c)
    provisioner.provision(c)
    gone = provisioner.remove(store.get("p1", c.id))
    assert gone.status == "deleted"
    assert store.get("p1", c.id) is None  # nothing left of it, nor of its record
    assert w.roles == {} and w.connections == {} and w.catalogs == {} and w.endpoints == {}
    assert w.groups == {
        "sg-db": {"name": "customer-db", "rules": {"sgr-theirs": {"key": "theirs", "tags": {}}}}
    }
    # A secret the person chose is theirs: never deleted.
    assert "secretsmanager.delete_secret" not in w.calls


def test_a_new_secret_is_knorias_and_goes_with_the_connection():
    w, store, provisioner = made()
    c = connection(secret_arn="")
    store.put(c)
    c = provisioner.make_secret(c, "reader", "s3cret")
    assert c.secret_arn.startswith("arn:aws:secretsmanager:r:1:secret:knoria-apne2-conn-c0ffee12")
    assert json.loads(w.secrets[c.secret_arn])["username"] == "reader"
    assert "s3cret" not in c.model_dump_json()  # the record holds its ARN only
    provisioner.provision(c)
    provisioner.remove(store.get("p1", c.id))
    assert w.secrets == {}


def test_a_removal_cut_short_is_left_on_the_record_and_taken_up_again():
    w, store, provisioner = made()
    c = connection()
    store.put(c)
    provisioner.provision(c)
    w.fail = "glue.delete_connection"
    left = provisioner.remove(store.get("p1", c.id))
    assert left.status == "deleting" and left.error.startswith("remove:glue_connection")
    # When it stopped is kept: a removal not moved for long is started again.
    assert store.get("p1", c.id).updated_at is not None
    # What does not hang on it went on being removed; it alone is left.
    assert [m.kind for m in left.made] == ["glue_connection"]
    w.fail = ""
    assert provisioner.remove(store.get("p1", c.id)).status == "deleted"
    assert w.connections == {} and list(w.groups) == ["sg-db"]


@pytest.mark.parametrize(
    "engine,glue_type", [("mysql", "MYSQL"), ("sqlserver", "SQLSERVER"), ("redshift", "REDSHIFT")]
)
def test_each_engine_is_read_through_its_glue_connection_type(engine, glue_type):
    w, store, provisioner = made()
    c = connection(engine=engine)
    store.put(c)
    assert provisioner.provision(c).status == "ready"
    assert w.connections["knoria-apne2-conn-c0ffee12"]["ConnectionType"] == glue_type


def test_a_catalog_not_found_at_once_after_it_is_made_is_waited_for():
    w, store, provisioner = made()
    w.unseen = 2
    c = connection()
    store.put(c)
    assert provisioner.provision(c).status == "ready"


def test_a_stack_athena_rolled_back_fails_the_catalog_at_once_and_says_so(caplog):
    w, store, provisioner = made()
    w.unseen, w.rolled = 100, True  # the catalog never shows; its stack rolled back
    c = connection()
    store.put(c)
    done = provisioner.provision(c)
    assert done.status == "failed" and done.error == "catalog:stack_failed"
    assert "CreateChangeSet" in caplog.text
