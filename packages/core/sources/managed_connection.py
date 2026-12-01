"""A JDBC connection Knoria makes in the account it is installed in (way B): what it is
called, what it may do, and whether the network lets it work, all without AWS.

The connection is an Athena FEDERATED catalog on a Glue connection (docs: Athena
CreateDataCatalog FEDERATED): Athena makes the connector Lambda through a CloudFormation
stack named after the catalog, so a catalog named `knoria_<install>_<id>` puts that stack
and Lambda under Knoria's own prefix too, and every grant below names a prefix or an exact
resource. The connector's role and the project's reader role are Knoria's, made with the
install's permission boundary; the connector role is passed to Athena (lambda-role-arn),
so the stack makes no role of its own.

What a DB's network needs (measured 2026-12-01): the connector Lambda, in one of the DB
VPC's subnets, reaches the DB's port, Secrets Manager (its credentials), S3 (spill) and
Glue (it reads its own connection at start; without it every call times out).
"""

import ipaddress
import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

Engine = Literal["postgresql", "mysql", "sqlserver", "redshift"]
# The Glue connection type each engine is read through (glue describe-connection-type).
GLUE_TYPE: dict[str, str] = {
    "postgresql": "POSTGRESQL",
    "mysql": "MYSQL",
    "sqlserver": "SQLSERVER",
    "redshift": "REDSHIFT",
}
DEFAULT_PORT: dict[str, int] = {
    "postgresql": 5432,
    "mysql": 3306,
    "sqlserver": 1433,
    "redshift": 5439,
}
# What the connector reaches besides the DB, and the VPC endpoint service of each.
SERVICES: tuple[str, ...] = ("secretsmanager", "s3", "glue")
# A catalog name of a FEDERATED catalog: 64 less Athena's 23-character prefix.
CATALOG_MAX = 41
_ID = re.compile(r"^[a-z0-9]{8,32}$")
_INSTALL = re.compile(r"^[a-z0-9]{1,12}$")


@dataclass(frozen=True)
class Names:
    """Every name a connection's resources take, from the install and the connection id."""

    install: str
    connection: str

    def __post_init__(self) -> None:
        if not _INSTALL.match(self.install):
            raise ValueError(f"install id {self.install!r} is not lowercase letters and digits")
        if not _ID.match(self.connection):
            raise ValueError(f"connection id {self.connection!r} is not 8-32 letters and digits")

    @property
    def short(self) -> str:
        return self.connection[:8]

    @property
    def prefix(self) -> str:
        """The prefix of every IAM, Glue, SG and secret name of the install's connections."""
        return f"knoria-{self.install}-conn"

    @property
    def catalog(self) -> str:
        name = f"knoria_{self.install}_{self.short}"
        assert len(name) <= CATALOG_MAX
        return name

    @property
    def stack(self) -> str:
        """The stack Athena makes for the catalog (its name, `_` as `-`)."""
        return "athenafederatedcatalog-" + self.catalog.replace("_", "-")

    @property
    def function(self) -> str:
        """The connector Lambda Athena makes for the catalog."""
        return f"athenafederatedcatalog_{self.catalog}"

    @property
    def glue_connection(self) -> str:
        return f"{self.prefix}-{self.short}"

    @property
    def connector_role(self) -> str:
        return f"{self.prefix}-{self.short}-connector"

    @property
    def reader_role(self) -> str:
        return f"{self.prefix}-{self.short}-reader"

    @property
    def security_group(self) -> str:
        return f"{self.prefix}-{self.short}"

    @property
    def secret(self) -> str:
        return f"{self.prefix}-{self.short}"

    @property
    def boundary(self) -> str:
        return f"{self.prefix}-boundary"

    def tags(self, project_id: str) -> dict[str, str]:
        return {
            "knoria:install": self.install,
            "knoria:connection": self.connection,
            "knoria:project": project_id,
        }


# ======================================================================================
# What the account holds, as discovery reads it (read-only calls; no secret's value).
# ======================================================================================


class SecretCandidate(BaseModel):
    arn: str
    name: str
    # managed: the DB service's own (RDS MasterUserSecret, Redshift's admin); found: one
    # whose host or name points at the DB.
    origin: Literal["managed", "found"]
    kms_key_id: str | None = None


class Route(BaseModel):
    """One route of a subnet's route table: its destination and its target."""

    destination: str = ""  # a CIDR, or a prefix list (pl-…)
    target: str = ""  # nat-…, igw-…, vpce-…, local, …


class Rule(BaseModel):
    """One inbound rule of a security group, as it admits traffic."""

    protocol: str = "tcp"  # "-1": all
    from_port: int | None = None
    to_port: int | None = None
    cidr: str | None = None
    group: str | None = None


class Endpoint(BaseModel):
    service: str  # secretsmanager, glue, s3
    kind: Literal["Interface", "Gateway"]
    id: str
    private_dns: bool = False
    route_tables: list[str] = []
    security_groups: list[str] = []
    subnets: list[str] = []


class Subnet(BaseModel):
    id: str
    cidr: str
    availability_zone: str
    routes: list[Route] = []
    route_table: str = ""


class Network(BaseModel):
    vpc: str
    vpc_cidrs: list[str] = []
    subnets: list[Subnet] = []
    endpoints: list[Endpoint] = []
    # Each group's inbound rules: the DB's, and the endpoints'.
    group_rules: dict[str, list[Rule]] = {}


class Database(BaseModel):
    """A DB found in the account: what a person picks, and what connecting it needs."""

    engine: Engine
    kind: Literal["aurora", "rds", "redshift", "redshift-serverless"]
    identifier: str
    label: str = ""
    version: str = ""
    status: str = ""
    host: str
    port: int
    database: str = ""
    security_groups: list[str] = []
    network: Network
    secrets: list[SecretCandidate] = []


# ======================================================================================
# The checklist: what the connection needs, and what Knoria would change with consent.
# ======================================================================================


class Change(BaseModel):
    """A change Knoria makes in the account only after the person agrees to it."""

    kind: Literal["db_rule", "endpoint", "endpoint_rule", "secret_read"]
    target: str  # the group, the VPC or the secret it changes or reads
    service: str = ""  # endpoint: secretsmanager, glue, s3
    port: int | None = None
    # The exact change, as the person agrees to it (shown, then kept with the consent).
    detail: dict[str, Any] = {}


class Check(BaseModel):
    code: Literal["db_port", "reach.secretsmanager", "reach.s3", "reach.glue", "secret"]
    ok: bool
    change: Change | None = None
    # How it holds or what is missing, for the person (a code; the screen says it).
    reason: str = ""


class Plan(BaseModel):
    """Where the connector is placed and what the connection needs."""

    subnet: str
    availability_zone: str
    checks: list[Check] = Field(default_factory=list)

    @property
    def changes(self) -> list[Change]:
        return [c.change for c in self.checks if c.change is not None]


def _covers(cidr: str | None, inner: str) -> bool:
    if not cidr:
        return False
    try:
        return ipaddress.ip_network(inner).subnet_of(ipaddress.ip_network(cidr))  # type: ignore[arg-type]
    except ValueError, TypeError:
        return False


def _admits(rules: list[Rule], port: int, subnet_cidr: str) -> bool:
    """Whether inbound rules admit TCP `port` from the subnet (by a CIDR holding it). A
    rule naming a group admits only that group: the connector's group is new, so none
    of them admits it yet."""
    for r in rules:
        ports = r.protocol == "-1" or (
            r.protocol in ("tcp", "6")
            and r.from_port is not None
            and r.to_port is not None
            and r.from_port <= port <= r.to_port
        )
        if ports and _covers(r.cidr, subnet_cidr):
            return True
    return False


def _nat(subnet: Subnet) -> bool:
    return any(r.destination == "0.0.0.0/0" and r.target.startswith("nat-") for r in subnet.routes)


def choose_subnet(db: Database) -> Subnet:
    """The subnet the connector is placed in: one of the DB VPC's that reaches a NAT, else
    the first of them (the endpoints make it reach the rest). A subnet with a route to an
    internet gateway is skipped when another exists: a Lambda there has no public address,
    so it reaches nothing outside."""
    subnets = db.network.subnets
    if not subnets:
        raise ValueError(f"no subnet of {db.network.vpc} is known")
    private = [s for s in subnets if not any(r.target.startswith("igw-") for r in s.routes)]
    pool = private or subnets
    return next((s for s in pool if _nat(s)), pool[0])


def plan(
    db: Database, secret: SecretCandidate | None, *, connector_group: str, own_prefix: str
) -> Plan:
    """The checklist of connecting `db` from a connector in `choose_subnet`: the DB's port
    from it, each service it reaches, and the secret it reads, each with the change that
    makes it hold, for the person to agree to. `connector_group` is the name the change
    says (the group is made with the connection); a secret is Knoria's own (read with no
    consent) only under `own_prefix`, the install's connections' (Names.prefix)."""
    subnet = choose_subnet(db)
    net = db.network
    checks: list[Check] = []
    db_rules = [r for g in db.security_groups for r in net.group_rules.get(g, [])]
    if _admits(db_rules, db.port, subnet.cidr):
        checks.append(Check(code="db_port", ok=True, reason="admitted"))
    else:
        target = db.security_groups[0] if db.security_groups else ""
        checks.append(
            Check(
                code="db_port",
                ok=False,
                reason="not_admitted",
                change=Change(
                    kind="db_rule",
                    target=target,
                    port=db.port,
                    detail={"protocol": "tcp", "port": db.port, "from_group": connector_group},
                ),
            )
        )
    nat = _nat(subnet)
    for service in SERVICES:
        code: Any = f"reach.{service}"
        if nat:
            checks.append(Check(code=code, ok=True, reason="nat"))
            continue
        found = [e for e in net.endpoints if e.service == service]
        if service == "s3":
            gateway = next(
                (e for e in found if e.kind == "Gateway" and subnet.route_table in e.route_tables),
                None,
            )
            interface = next((e for e in found if e.kind == "Interface" and e.private_dns), None)
            if gateway or interface:
                checks.append(Check(code=code, ok=True, reason="endpoint"))
                continue
            checks.append(
                Check(
                    code=code,
                    ok=False,
                    reason="no_endpoint",
                    change=Change(
                        kind="endpoint",
                        target=net.vpc,
                        service="s3",
                        detail={"type": "Gateway", "route_table": subnet.route_table},
                    ),
                )
            )
            continue
        interface = next((e for e in found if e.kind == "Interface" and e.private_dns), None)
        if interface is None:
            checks.append(
                Check(
                    code=code,
                    ok=False,
                    reason="no_endpoint",
                    change=Change(
                        kind="endpoint",
                        target=net.vpc,
                        service=service,
                        detail={"type": "Interface", "subnet": subnet.id, "private_dns": True},
                    ),
                )
            )
            continue
        rules = [r for g in interface.security_groups for r in net.group_rules.get(g, [])]
        if _admits(rules, 443, subnet.cidr):
            checks.append(Check(code=code, ok=True, reason="endpoint"))
        else:
            checks.append(
                Check(
                    code=code,
                    ok=False,
                    reason="endpoint_closed",
                    change=Change(
                        kind="endpoint_rule",
                        target=interface.security_groups[0] if interface.security_groups else "",
                        service=service,
                        port=443,
                        detail={"protocol": "tcp", "port": 443, "from_group": connector_group},
                    ),
                )
            )
    if secret is None:
        checks.append(Check(code="secret", ok=False, reason="none"))
    elif secret.origin == "managed" or not secret.name.startswith(f"{own_prefix}-"):
        checks.append(
            Check(
                code="secret",
                ok=False,
                reason="read_consent",
                change=Change(
                    kind="secret_read",
                    target=secret.arn,
                    detail={"kms_key_id": secret.kms_key_id} if secret.kms_key_id else {},
                ),
            )
        )
    else:
        checks.append(Check(code="secret", ok=True, reason="own"))
    return Plan(subnet=subnet.id, availability_zone=subnet.availability_zone, checks=checks)


# ======================================================================================
# The policies: each names a prefix of the install's or an exact resource.
# ======================================================================================

LAMBDA_TRUST = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Effect": "Allow",
            "Principal": {"Service": "lambda.amazonaws.com"},
            "Action": "sts:AssumeRole",
        }
    ],
}


def connector_policy(
    names: Names,
    *,
    region: str,
    account: str,
    secret_arn: str,
    kms_key_arn: str | None,
    bucket: str,
) -> dict[str, Any]:
    """The connector Lambda's own grants (Athena's stack writes these for its own role:
    the secret it reads, its logs, ENIs, the spill prefix, its Glue connection), each
    resource named; a customer key decrypts only through Secrets Manager."""
    statements: list[dict[str, Any]] = [
        {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": secret_arn},
        {
            "Effect": "Allow",
            "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
            "Resource": [
                f"arn:aws:logs:{region}:{account}:log-group:/aws/lambda/{names.function}",
                f"arn:aws:logs:{region}:{account}:log-group:/aws/lambda/{names.function}:*",
            ],
        },
        {"Effect": "Allow", "Action": "athena:GetQueryExecution", "Resource": "*"},
        {
            "Effect": "Allow",
            "Action": [
                "ec2:CreateNetworkInterface",
                "ec2:DeleteNetworkInterface",
                "ec2:DescribeNetworkInterfaces",
                "ec2:DetachNetworkInterface",
            ],
            "Resource": "*",
        },
        {
            "Effect": "Allow",
            "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
            "Resource": f"arn:aws:s3:::{bucket}/spill/{names.connection}/*",
        },
        {
            "Effect": "Allow",
            "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
            "Resource": f"arn:aws:s3:::{bucket}",
        },
        {
            "Effect": "Allow",
            "Action": "glue:GetConnection",
            "Resource": [
                f"arn:aws:glue:{region}:{account}:catalog",
                f"arn:aws:glue:{region}:{account}:connection/{names.glue_connection}",
            ],
        },
    ]
    if kms_key_arn:
        statements.append(
            {
                "Effect": "Allow",
                "Action": "kms:Decrypt",
                "Resource": kms_key_arn,
                "Condition": {
                    "StringEquals": {"kms:ViaService": f"secretsmanager.{region}.amazonaws.com"}
                },
            }
        )
    return {"Version": "2012-10-17", "Statement": statements}


def reader_trust(worker_role_arn: str, project_id: str) -> dict[str, Any]:
    """The project's reader role trusts the install's worker, for that project only (the
    ExternalId and session name the worker sends: core.sources.athena_glue)."""
    from core.sources.athena_glue import SESSION_PREFIX, external_id

    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"AWS": worker_role_arn},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"sts:ExternalId": external_id(project_id)},
                    "StringLike": {"sts:RoleSessionName": f"{SESSION_PREFIX}*"},
                },
            }
        ],
    }


def reader_policy(
    names: Names, *, region: str, account: str, workgroup: str, bucket: str, project_id: str
) -> dict[str, Any]:
    """The project's reader: its catalog's metadata and queries in the install's workgroup,
    the connector it invokes, its own results prefix and its connection's spill. Nothing
    else of the account (the grants a hand-made reader was proven with, 2026-11-30)."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": [
                    "athena:GetDataCatalog",
                    "athena:ListDatabases",
                    "athena:GetDatabase",
                    "athena:ListTableMetadata",
                    "athena:GetTableMetadata",
                ],
                "Resource": f"arn:aws:athena:{region}:{account}:datacatalog/{names.catalog}",
            },
            {
                "Effect": "Allow",
                "Action": [
                    "athena:StartQueryExecution",
                    "athena:GetQueryExecution",
                    "athena:GetQueryResults",
                    "athena:StopQueryExecution",
                    "athena:GetWorkGroup",
                ],
                "Resource": f"arn:aws:athena:{region}:{account}:workgroup/{workgroup}",
            },
            {
                "Effect": "Allow",
                "Action": "lambda:InvokeFunction",
                "Resource": f"arn:aws:lambda:{region}:{account}:function:{names.function}",
            },
            {
                "Effect": "Allow",
                # Its results, and what the connector spilled (Athena reads it as the caller).
                "Action": ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"],
                "Resource": [
                    f"arn:aws:s3:::{bucket}/results/{project_id}/*",
                    f"arn:aws:s3:::{bucket}/spill/{names.connection}/*",
                ],
            },
            {
                "Effect": "Allow",
                "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
                "Resource": f"arn:aws:s3:::{bucket}",
            },
        ],
    }
