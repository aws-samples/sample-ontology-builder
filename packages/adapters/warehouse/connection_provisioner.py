"""Making and removing a managed connection's resources in the account (way B), run as the
provisioner role: each step looks for what it would make before it makes it (a run again
makes nothing twice), records what it made on the connection, and a failure undoes what
was made, last first. Removal is the same, from the record: what Knoria made, nothing else
(a DB group's rule is the rule Knoria added, by its id).

The steps (application.projects.managed_connections.STEPS): the connector's security group,
the DB group's rule and the endpoints the person agreed to, the connector's role (the
install's boundary, passed to Athena so its stack makes no role), the Glue connection, the
FEDERATED catalog (Athena makes the connector Lambda, 2-4 min), the project's reader role
(the worker's trust: core.sources.managed_connection.reader_trust), and a check that the
catalog lists its databases through the connector.
"""

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import boto3
from botocore.exceptions import ClientError

from application.projects.managed_connections import (
    Made,
    ManagedConnection,
    ManagedConnectionRepository,
    StepName,
)
from core.sources.managed_connection import (
    GLUE_TYPE,
    LAMBDA_TRUST,
    Names,
    connector_policy,
    reader_policy,
    reader_trust,
)

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "Provisioner": ("provisioner",),
}

log = logging.getLogger(__name__)

# Schemas every engine has of its own: never offered to be read.
SYSTEM_SCHEMAS = frozenset(
    {
        "pg_catalog",
        "information_schema",
        "pg_internal",
        "pg_toast",
        "mysql",
        "performance_schema",
        "sys",
        "guest",
        "db_owner",
        "db_accessadmin",
        "db_securityadmin",
        "db_ddladmin",
        "db_backupoperator",
        "db_datareader",
        "db_datawriter",
        "db_denydatareader",
        "db_denydatawriter",
    }
)
CATALOG_WAIT = 600  # s: Athena's stack took 131-201 s (2026-12-01)
CATALOG_SEEN = 120  # s: a catalog just made is not found by its name for a moment
ROLE_SETTLE = 10  # s: a new role is seen by Lambda and Athena after a few seconds


@dataclass(frozen=True)
class Install:
    """What the provisioner is given of the install (its environment)."""

    install: str
    region: str
    account: str
    worker_role_arn: str
    boundary_arn: str
    bucket: str  # results/ and spill/
    workgroup: str


class StepFailed(Exception):
    def __init__(self, step: StepName, code: str) -> None:
        super().__init__(f"{step}: {code}")
        self.step, self.code = step, code


def _code(error: Exception) -> str:
    """What failed, as a code the screen says: never an AWS message (it names ARNs)."""
    if isinstance(error, StepFailed):
        return error.code
    if isinstance(error, ClientError):
        code = error.response.get("Error", {}).get("Code", "")
        if code in ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation"):
            return "access_denied"
        if "Limit" in code or code == "ServiceQuotaExceededException":
            return "limit"
        return f"aws.{code or 'error'}"
    return type(error).__name__


def _absent(error: ClientError) -> bool:
    code = error.response.get("Error", {}).get("Code", "")
    return code in (
        "NoSuchEntity",
        "EntityNotFoundException",
        "InvalidGroup.NotFound",
        "InvalidPermission.NotFound",
        "InvalidVpcEndpointId.NotFound",
        "ResourceNotFoundException",
        "InvalidSecurityGroupRuleId.NotFound",
    ) or (code == "InvalidRequestException" and "not found" in str(error).lower())


class Provisioner:
    def __init__(
        self,
        install: Install,
        connections: ManagedConnectionRepository,
        session: boto3.Session | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._install = install
        self._connections = connections
        self._session = session or boto3.Session(region_name=install.region)
        self._sleep = sleep
        self._ec2 = self._session.client("ec2")
        self._iam = self._session.client("iam")
        self._glue = self._session.client("glue")
        self._athena = self._session.client("athena")

    def _names(self, c: ManagedConnection) -> Names:
        return Names(install=self._install.install, connection=c.id)

    def _tags(self, c: ManagedConnection) -> dict[str, str]:
        return self._names(c).tags(c.project_id)

    def _save(self, c: ManagedConnection) -> None:
        c.updated_at = datetime.now(UTC)
        self._connections.put(c)

    def _mark(self, c: ManagedConnection, step: StepName, status: Any, error: str = "") -> None:
        s = c.step(step)
        s.status, s.error, s.at = status, error, datetime.now(UTC)
        self._save(c)

    def _made(self, c: ManagedConnection, made: Made) -> None:
        if not any(m.kind == made.kind and m.id == made.id for m in c.made):
            c.made.append(made)
        self._save(c)

    def _agreed(self, c: ManagedConnection, kind: str) -> list[Any]:
        return [k.change for k in c.consents if k.change.kind == kind]

    # Making ------------------------------------------------------------------------------

    def make_secret(self, c: ManagedConnection, username: str, password: str) -> ManagedConnection:
        """A new secret of the DB user the person gave (a reader, as the screen advises):
        Knoria's (its prefix, removed with the connection); its value is never kept
        elsewhere nor logged."""
        names = self._names(c)
        secrets = self._session.client("secretsmanager")
        value = json.dumps(
            {
                "username": username,
                "password": password,
                "engine": c.engine,
                "host": c.db.host,
                "port": c.db.port,
                "dbname": c.db.database,
            }
        )
        try:
            arn = secrets.create_secret(
                Name=names.secret,
                SecretString=value,
                Description="Knoria managed JDBC connection: the DB user it reads as",
                Tags=[{"Key": k, "Value": v} for k, v in self._tags(c).items()],
            )["ARN"]
        except ClientError as error:
            if error.response["Error"]["Code"] != "ResourceExistsException":
                raise
            arn = secrets.put_secret_value(SecretId=names.secret, SecretString=value)["ARN"]
        c.secret_arn, c.secret_kms_key = arn, ""
        self._made(c, Made(kind="secret", id=arn))
        self._mark(c, "secret", "done")
        return c

    def provision(self, c: ManagedConnection) -> ManagedConnection:
        """Every step in order; on a failure, what was made is undone and the connection
        says which step failed and why (a code)."""
        steps: list[tuple[StepName, Callable[[ManagedConnection], bool]]] = [
            ("security_group", self._security_group),
            ("db_rule", self._db_rule),
            ("endpoints", self._endpoints),
            ("secret", lambda _c: False),  # made before (application: a new secret's value)
            ("connector_role", self._connector_role),
            ("glue_connection", self._glue_connection),
            ("catalog", self._catalog),
            ("reader_role", self._reader_role),
            ("verify", self._verify),
        ]
        for name, run in steps:
            if c.step(name).status in ("done", "skipped"):
                continue
            self._mark(c, name, "running")
            try:
                did = run(c)
            except Exception as error:
                code = _code(error)
                log.warning("provision.failed step=%s code=%s connection=%s", name, code, c.id)
                self._mark(c, name, "failed", code)
                c.status, c.error = "failed", f"{name}:{code}"
                self._save(c)
                self.remove(c, final_status="failed")
                return c
            self._mark(c, name, "done" if did else "skipped")
        c.status, c.error = "ready", ""
        self._save(c)
        return c

    def _security_group(self, c: ManagedConnection) -> bool:
        names = self._names(c)
        found = self._ec2.describe_security_groups(
            Filters=[
                {"Name": "vpc-id", "Values": [c.db.vpc]},
                {"Name": "group-name", "Values": [names.security_group]},
            ]
        )["SecurityGroups"]
        if found:
            group = found[0]["GroupId"]
        else:
            group = self._ec2.create_security_group(
                GroupName=names.security_group,
                Description="Knoria JDBC connector: its DB and AWS APIs only",
                VpcId=c.db.vpc,
                TagSpecifications=[
                    {
                        "ResourceType": "security-group",
                        "Tags": [
                            {"Key": k, "Value": v}
                            for k, v in {**self._tags(c), "Name": names.security_group}.items()
                        ],
                    }
                ],
            )["GroupId"]
            # Out: the DB's port to its groups, and HTTPS (Secrets Manager, S3, Glue);
            # in: HTTPS from itself (an endpoint it makes uses this group).
            self._ec2.revoke_security_group_egress(
                GroupId=group,
                IpPermissions=[{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}],
            )
            self._ec2.authorize_security_group_egress(
                GroupId=group,
                IpPermissions=[
                    {
                        "IpProtocol": "tcp",
                        "FromPort": c.db.port,
                        "ToPort": c.db.port,
                        "UserIdGroupPairs": [{"GroupId": g} for g in c.db.security_groups],
                    },
                    {
                        "IpProtocol": "tcp",
                        "FromPort": 443,
                        "ToPort": 443,
                        "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
                    },
                ],
            )
            self._ec2.authorize_security_group_ingress(
                GroupId=group,
                IpPermissions=[
                    {
                        "IpProtocol": "tcp",
                        "FromPort": 443,
                        "ToPort": 443,
                        "UserIdGroupPairs": [{"GroupId": group}],
                    }
                ],
            )
        self._made(c, Made(kind="security_group", id=group, detail={"vpc": c.db.vpc}))
        return True

    def _group(self, c: ManagedConnection) -> str:
        return c.made_of("security_group")[0].id

    def _rule(self, c: ManagedConnection, target: str, port: int, kind: Any) -> None:
        """An inbound rule on a group of the customer's, from the connector's group: added
        once (an existing one is taken as it is), recorded by its rule id."""
        group = self._group(c)
        permission = {
            "IpProtocol": "tcp",
            "FromPort": port,
            "ToPort": port,
            "UserIdGroupPairs": [{"GroupId": group}],
        }
        try:
            made = self._ec2.authorize_security_group_ingress(
                GroupId=target,
                IpPermissions=[permission],
                TagSpecifications=[
                    {
                        "ResourceType": "security-group-rule",
                        "Tags": [{"Key": k, "Value": v} for k, v in self._tags(c).items()],
                    }
                ],
            )["SecurityGroupRules"]
            rule = made[0]["SecurityGroupRuleId"]
        except ClientError as error:
            if error.response["Error"]["Code"] != "InvalidPermission.Duplicate":
                raise
            # Already there: Knoria's own from an earlier run (tagged), else the customer's
            # (then not Knoria's to remove).
            rules = self._ec2.describe_security_group_rules(
                Filters=[
                    {"Name": "group-id", "Values": [target]},
                    {"Name": "tag:knoria:connection", "Values": [c.id]},
                ]
            )["SecurityGroupRules"]
            if not rules:
                return
            rule = rules[0]["SecurityGroupRuleId"]
        self._made(c, Made(kind=kind, id=rule, detail={"group": target, "port": str(port)}))

    def _db_rule(self, c: ManagedConnection) -> bool:
        agreed = self._agreed(c, "db_rule")
        for change in agreed:
            self._rule(c, change.target, int(change.port or c.db.port), "db_rule")
        return bool(agreed)

    def _endpoints(self, c: ManagedConnection) -> bool:
        group, did = self._group(c), False
        for change in self._agreed(c, "endpoint_rule"):
            self._rule(c, change.target, 443, "endpoint_rule")
            did = True
        for change in self._agreed(c, "endpoint"):
            service = f"com.amazonaws.{self._install.region}.{change.service}"
            existing = self._ec2.describe_vpc_endpoints(
                Filters=[
                    {"Name": "vpc-id", "Values": [c.db.vpc]},
                    {"Name": "service-name", "Values": [service]},
                    {"Name": "tag:knoria:connection", "Values": [c.id]},
                ]
            )["VpcEndpoints"]
            tags = [
                {
                    "ResourceType": "vpc-endpoint",
                    "Tags": [{"Key": k, "Value": v} for k, v in self._tags(c).items()],
                }
            ]
            if existing:
                endpoint = existing[0]["VpcEndpointId"]
            elif change.detail.get("type") == "Gateway":
                endpoint = self._ec2.create_vpc_endpoint(
                    VpcId=c.db.vpc,
                    ServiceName=service,
                    VpcEndpointType="Gateway",
                    RouteTableIds=[change.detail["route_table"]],
                    TagSpecifications=tags,
                )["VpcEndpoint"]["VpcEndpointId"]
            else:
                endpoint = self._ec2.create_vpc_endpoint(
                    VpcId=c.db.vpc,
                    ServiceName=service,
                    VpcEndpointType="Interface",
                    SubnetIds=[c.subnet],
                    SecurityGroupIds=[group],
                    PrivateDnsEnabled=True,
                    TagSpecifications=tags,
                )["VpcEndpoint"]["VpcEndpointId"]
            self._made(c, Made(kind="endpoint", id=endpoint, detail={"service": change.service}))
            did = True
        for made in c.made_of("endpoint"):
            self._available(made.id)
        return did

    def _available(self, endpoint: str) -> None:
        for _ in range(60):
            state = self._ec2.describe_vpc_endpoints(VpcEndpointIds=[endpoint])["VpcEndpoints"][0]
            if state["State"].lower() == "available":
                return
            if state["State"].lower() in ("failed", "rejected", "deleted"):
                raise StepFailed("endpoints", "endpoint_failed")
            self._sleep(10)
        raise StepFailed("endpoints", "endpoint_timeout")

    def _put_role(
        self, c: ManagedConnection, name: str, trust: dict, policy: dict, kind: Any
    ) -> str:
        try:
            arn = self._iam.create_role(
                RoleName=name,
                AssumeRolePolicyDocument=json.dumps(trust),
                PermissionsBoundary=self._install.boundary_arn,
                Description="Knoria managed JDBC connection",
                Tags=[{"Key": k, "Value": v} for k, v in self._tags(c).items()],
            )["Role"]["Arn"]
            self._sleep(ROLE_SETTLE)
        except ClientError as error:
            if error.response["Error"]["Code"] != "EntityAlreadyExists":
                raise
            arn = self._iam.get_role(RoleName=name)["Role"]["Arn"]
            self._iam.update_assume_role_policy(RoleName=name, PolicyDocument=json.dumps(trust))
        self._iam.put_role_policy(
            RoleName=name, PolicyName="connection", PolicyDocument=json.dumps(policy)
        )
        self._made(c, Made(kind=kind, id=arn))
        return arn

    def _connector_role(self, c: ManagedConnection) -> bool:
        i, names = self._install, self._names(c)
        policy = connector_policy(
            names,
            region=i.region,
            account=i.account,
            secret_arn=c.secret_arn,
            kms_key_arn=c.secret_kms_key or None,
            bucket=i.bucket,
        )
        self._put_role(c, names.connector_role, LAMBDA_TRUST, policy, "connector_role")
        return True

    def _glue_connection(self, c: ManagedConnection) -> bool:
        names, i = self._names(c), self._install
        try:
            self._glue.create_connection(
                ConnectionInput={
                    "Name": names.glue_connection,
                    "ConnectionType": GLUE_TYPE[c.engine],
                    "ConnectionProperties": {
                        "HOST": c.db.host,
                        "PORT": str(c.db.port),
                        "DATABASE": c.db.database,
                    },
                    "AthenaProperties": {
                        "spill_bucket": i.bucket,
                        "spill_prefix": f"spill/{c.id}",
                    },
                    "PhysicalConnectionRequirements": {
                        "SubnetId": c.subnet,
                        "SecurityGroupIdList": [self._group(c)],
                        "AvailabilityZone": c.availability_zone,
                    },
                    "AuthenticationConfiguration": {
                        "AuthenticationType": "BASIC",
                        "SecretArn": c.secret_arn,
                    },
                    # Athena only: otherwise Glue asks for a job role (ROLE_ARN).
                    "ValidateForComputeEnvironments": ["ATHENA"],
                },
                Tags=self._tags(c),
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "AlreadyExistsException":
                raise
        arn = f"arn:aws:glue:{i.region}:{i.account}:connection/{names.glue_connection}"
        self._made(c, Made(kind="glue_connection", id=arn, detail={"name": names.glue_connection}))
        return True

    def _catalog(self, c: ManagedConnection) -> bool:
        names = self._names(c)
        connector = c.made_of("connector_role")[0].id
        connection = c.made_of("glue_connection")[0].id
        try:
            self._athena.create_data_catalog(
                Name=names.catalog,
                Type="FEDERATED",
                Parameters={"connection-arn": connection, "lambda-role-arn": connector},
                Tags=[{"Key": k, "Value": v} for k, v in self._tags(c).items()],
            )
        except ClientError as error:
            if "already exists" not in str(error).lower():
                raise
        self._made(c, Made(kind="catalog", id=names.catalog, detail={"stack": names.stack}))
        started = time.monotonic()
        while True:
            try:
                got = self._athena.get_data_catalog(Name=names.catalog)["DataCatalog"]
            except ClientError as error:
                # Just made, it is not found for a moment (2026-12-01: at once, then made).
                if not _absent(error) or time.monotonic() - started > CATALOG_SEEN:
                    raise
                if self._stack_failed(names.stack):
                    raise StepFailed("catalog", "stack_failed") from error
                self._sleep(5)
                continue
            status = got.get("Status", "")
            if status == "CREATE_COMPLETE" or (not status and got.get("Type") == "FEDERATED"):
                break
            if status.endswith("FAILED"):
                log.warning("provision.catalog_failed %s", (got.get("Error") or "")[:300])
                raise StepFailed("catalog", "catalog_failed")
            if self._stack_failed(names.stack):
                raise StepFailed("catalog", "stack_failed")
            if time.monotonic() - started > CATALOG_WAIT:
                raise StepFailed("catalog", "catalog_timeout")
            self._sleep(10)
        c.catalog = names.catalog
        return True

    def _stack_failed(self, stack: str) -> bool:
        """Whether Athena's stack for the catalog rolled back (the catalog then waits on,
        unmade): its first failure's reason logged, a permission it named among them."""
        cfn = self._session.client("cloudformation")
        try:
            status = cfn.describe_stacks(StackName=stack)["Stacks"][0]["StackStatus"]
        except ClientError:
            return False  # not made yet
        if not (status.endswith("FAILED") or "ROLLBACK" in status):
            return False
        events = cfn.describe_stack_events(StackName=stack)["StackEvents"]
        reason = next(
            (
                e.get("ResourceStatusReason", "")
                for e in reversed(events)
                if "FAILED" in e["ResourceStatus"]
                or "not authorized" in e.get("ResourceStatusReason", "")
            ),
            status,
        )
        log.warning("provision.stack_failed status=%s reason=%s", status, reason[:400])
        return True

    def _reader_role(self, c: ManagedConnection) -> bool:
        i, names = self._install, self._names(c)
        policy = reader_policy(
            names,
            region=i.region,
            account=i.account,
            workgroup=i.workgroup,
            bucket=i.bucket,
            project_id=c.project_id,
        )
        trust = reader_trust(i.worker_role_arn, c.project_id)
        c.reader_role_arn = self._put_role(c, names.reader_role, trust, policy, "reader_role")
        c.workgroup = i.workgroup
        c.output_location = f"s3://{i.bucket}/results/{c.project_id}/"
        return True

    def _verify(self, c: ManagedConnection) -> bool:
        """The catalog lists its databases through the connector (it reached the DB with
        its secret). The worker's path through the reader role is checked when the source
        is saved (its own databases call)."""
        try:
            found = self._athena.list_databases(CatalogName=self._names(c).catalog)["DatabaseList"]
        except ClientError as error:
            raise StepFailed("verify", "unreachable_db") from error
        c.databases = sorted(d["Name"] for d in found if d["Name"].lower() not in SYSTEM_SCHEMAS)
        return True

    # Removing ----------------------------------------------------------------------------

    def remove(self, c: ManagedConnection, *, final_status: Any = "deleted") -> ManagedConnection:
        """What the record says was made, last first; each gone thing leaves the record. A
        thing that will not go yet (the connector's group while its ENIs linger) is left
        on the record and said: removing again takes up from there."""
        if final_status == "deleted":
            c.status = "deleting"
            self._save(c)
        order = [
            "reader_role",
            "catalog",
            "glue_connection",
            "connector_role",
            "endpoint",
            "endpoint_rule",
            "db_rule",
            "secret",
            "security_group",
        ]
        left = ""
        for kind in order:
            for made in list(c.made_of(kind)):  # type: ignore[arg-type]
                try:
                    getattr(self, f"_remove_{kind}")(c, made)
                except ClientError as error:
                    if not _absent(error):
                        left = left or f"{kind}:{_code(error)}"
                        log.warning("remove.failed kind=%s code=%s", kind, _code(error))
                        continue
                except StepFailed as error:
                    left = left or f"{kind}:{error.code}"
                    continue
                c.made = [m for m in c.made if not (m.kind == made.kind and m.id == made.id)]
                self._save(c)
        if left:
            c.status = "deleting" if final_status == "deleted" else "failed"
            c.error = c.error or f"remove:{left}"
        elif final_status == "deleted":
            # Nothing of it is left in the account: nor of its record.
            c.status = "deleted"
            self._connections.delete(c.project_id, c.id)
            return c
        else:
            c.status = final_status
        self._save(c)
        return c

    def _remove_reader_role(self, c: ManagedConnection, made: Made) -> None:
        self._drop_role(made.id.rsplit("/", 1)[-1])

    def _remove_connector_role(self, c: ManagedConnection, made: Made) -> None:
        self._drop_role(made.id.rsplit("/", 1)[-1])

    def _drop_role(self, name: str) -> None:
        for policy in self._iam.list_role_policies(RoleName=name)["PolicyNames"]:
            self._iam.delete_role_policy(RoleName=name, PolicyName=policy)
        self._iam.delete_role(RoleName=name)

    def _remove_catalog(self, c: ManagedConnection, made: Made) -> None:
        """The catalog and what Athena made for it (its stack, the Lambda); the Glue
        connection, made before it, is removed on its own."""
        self._athena.delete_data_catalog(Name=made.id, DeleteCatalogOnly=False)
        started = time.monotonic()
        while time.monotonic() - started < CATALOG_WAIT:
            try:
                status = self._athena.get_data_catalog(Name=made.id)["DataCatalog"].get(
                    "Status", ""
                )
            except ClientError as error:
                if _absent(error):
                    return
                raise
            if status == "DELETE_COMPLETE":
                return
            if status.endswith("FAILED"):
                raise StepFailed("catalog", "catalog_delete_failed")
            self._sleep(10)
        raise StepFailed("catalog", "catalog_delete_timeout")

    def _remove_glue_connection(self, c: ManagedConnection, made: Made) -> None:
        self._glue.delete_connection(
            ConnectionName=made.detail.get("name") or made.id.rsplit("/", 1)[-1]
        )

    def _remove_endpoint(self, c: ManagedConnection, made: Made) -> None:
        self._ec2.delete_vpc_endpoints(VpcEndpointIds=[made.id])

    def _remove_endpoint_rule(self, c: ManagedConnection, made: Made) -> None:
        self._ec2.revoke_security_group_ingress(
            GroupId=made.detail["group"], SecurityGroupRuleIds=[made.id]
        )

    def _remove_db_rule(self, c: ManagedConnection, made: Made) -> None:
        self._ec2.revoke_security_group_ingress(
            GroupId=made.detail["group"], SecurityGroupRuleIds=[made.id]
        )

    def _remove_secret(self, c: ManagedConnection, made: Made) -> None:
        self._session.client("secretsmanager").delete_secret(
            SecretId=made.id, RecoveryWindowInDays=7
        )

    def _remove_security_group(self, c: ManagedConnection, made: Made) -> None:
        """Deleted once no ENI uses it: the connector Lambda's linger for minutes after it
        is gone (0 at 171 s in the spike), so it is tried for up to ten."""
        started = time.monotonic()
        while True:
            try:
                self._ec2.delete_security_group(GroupId=made.id)
                return
            except ClientError as error:
                if error.response["Error"]["Code"] != "DependencyViolation":
                    raise
                if time.monotonic() - started > 600:
                    raise StepFailed("security_group", "in_use") from error
                self._sleep(30)
