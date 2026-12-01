"""The DBs of the account Knoria is installed in, as a person picks one to connect: RDS and
Aurora (PostgreSQL, MySQL, SQL Server), Redshift provisioned and Serverless, each with its
network (VPC, subnets and their routes, endpoints, the groups' inbound rules) and the
secrets that may be its credentials. Read-only calls only, run as the discovery role: no
secret's value is read, nothing is changed (core.sources.managed_connection.plan reads it).
"""

import logging
from collections.abc import Iterable
from typing import Any

import boto3

from core.sources.managed_connection import (
    Database,
    Endpoint,
    Engine,
    Network,
    Route,
    Rule,
    SecretCandidate,
    Subnet,
)

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "Discovery": ("discovery",),
}

log = logging.getLogger(__name__)

# RDS engine names → the engine Knoria reads them as; others are not offered.
_RDS_ENGINES: dict[str, Engine] = {
    "postgres": "postgresql",
    "aurora-postgresql": "postgresql",
    "mysql": "mysql",
    "aurora-mysql": "mysql",
    "mariadb": "mysql",
    "sqlserver-ex": "sqlserver",
    "sqlserver-web": "sqlserver",
    "sqlserver-se": "sqlserver",
    "sqlserver-ee": "sqlserver",
}


def _pages(paginator: Any, key: str, **args: Any) -> list[Any]:
    """Every page's `key` of a paginated describe or list call (each site names its
    operation to get_paginator, so the call scan sees it)."""
    found: list[Any] = []
    for page in paginator.paginate(**args):
        found += page.get(key, [])
    return found


class Discovery:
    def __init__(self, session: boto3.Session | None = None) -> None:
        self._session = session or boto3.Session()
        self._rds = self._session.client("rds")
        self._redshift = self._session.client("redshift")
        self._serverless = self._session.client("redshift-serverless")
        self._ec2 = self._session.client("ec2")
        self._secrets = self._session.client("secretsmanager")

    # The DBs ---------------------------------------------------------------------------

    def databases(self) -> list[Database]:
        """Every DB Knoria can connect, the newest-looking first by kind; one a call fails
        for is left out (said in the log), never the whole list."""
        rows: list[dict[str, Any]] = []
        for read in (self._aurora, self._rds_instances, self._redshift_clusters, self._workgroups):
            try:
                rows += read()
            except Exception as error:
                log.warning("discovery.%s failed (%s)", read.__name__, type(error).__name__)
        networks = self._networks({r["vpc"] for r in rows}, {g for r in rows for g in r["groups"]})
        secrets = self._secret_list()
        found = []
        for r in rows:
            net = networks.get(r["vpc"])
            if net is None:
                continue
            subnets = [s for s in net.subnets if s.id in set(r["subnets"])] or net.subnets
            found.append(
                Database(
                    engine=r["engine"],
                    kind=r["kind"],
                    identifier=r["identifier"],
                    label=r.get("label", r["identifier"]),
                    version=r.get("version", ""),
                    status=r.get("status", ""),
                    host=r["host"],
                    port=r["port"],
                    database=r.get("database", ""),
                    security_groups=r["groups"],
                    network=net.model_copy(update={"subnets": subnets}),
                    secrets=self._candidates(r, secrets),
                )
            )
        return found

    def _aurora(self) -> list[dict[str, Any]]:
        rows = []
        subnet_groups = _pages(
            self._rds.get_paginator("describe_db_subnet_groups"), "DBSubnetGroups"
        )
        groups = {
            g["DBSubnetGroupName"]: [s["SubnetIdentifier"] for s in g["Subnets"]]
            for g in subnet_groups
        }
        vpcs = {g["DBSubnetGroupName"]: g["VpcId"] for g in subnet_groups}
        for c in _pages(self._rds.get_paginator("describe_db_clusters"), "DBClusters"):
            engine = _RDS_ENGINES.get(c.get("Engine", ""))
            if engine is None or not c.get("Endpoint"):
                continue
            group = c.get("DBSubnetGroup", "")
            rows.append(
                {
                    "engine": engine,
                    "kind": "aurora",
                    "identifier": c["DBClusterIdentifier"],
                    "version": c.get("EngineVersion", ""),
                    "status": c.get("Status", ""),
                    "host": c["Endpoint"],
                    "port": int(c.get("Port") or 0),
                    "database": c.get("DatabaseName", ""),
                    "groups": [g["VpcSecurityGroupId"] for g in c.get("VpcSecurityGroups", [])],
                    "vpc": vpcs.get(group, ""),
                    "subnets": groups.get(group, []),
                    "managed_secret": (c.get("MasterUserSecret") or {}).get("SecretArn", ""),
                    "managed_key": (c.get("MasterUserSecret") or {}).get("KmsKeyId", ""),
                }
            )
        return rows

    def _rds_instances(self) -> list[dict[str, Any]]:
        rows = []
        for i in _pages(self._rds.get_paginator("describe_db_instances"), "DBInstances"):
            engine = _RDS_ENGINES.get(i.get("Engine", ""))
            # An Aurora instance is its cluster's: the cluster is the one offered.
            if engine is None or i.get("DBClusterIdentifier") or not i.get("Endpoint"):
                continue
            group = i.get("DBSubnetGroup") or {}
            rows.append(
                {
                    "engine": engine,
                    "kind": "rds",
                    "identifier": i["DBInstanceIdentifier"],
                    "version": i.get("EngineVersion", ""),
                    "status": i.get("DBInstanceStatus", ""),
                    "host": i["Endpoint"]["Address"],
                    "port": int(i["Endpoint"].get("Port") or 0),
                    "database": i.get("DBName", ""),
                    "groups": [g["VpcSecurityGroupId"] for g in i.get("VpcSecurityGroups", [])],
                    "vpc": group.get("VpcId", ""),
                    "subnets": [s["SubnetIdentifier"] for s in group.get("Subnets", [])],
                    "managed_secret": (i.get("MasterUserSecret") or {}).get("SecretArn", ""),
                    "managed_key": (i.get("MasterUserSecret") or {}).get("KmsKeyId", ""),
                }
            )
        return rows

    def _redshift_clusters(self) -> list[dict[str, Any]]:
        rows = []
        for c in _pages(self._redshift.get_paginator("describe_clusters"), "Clusters"):
            endpoint = c.get("Endpoint") or {}
            if not endpoint.get("Address"):
                continue
            subnets: list[str] = []
            if c.get("ClusterSubnetGroupName"):
                groups = self._redshift.describe_cluster_subnet_groups(
                    ClusterSubnetGroupName=c["ClusterSubnetGroupName"]
                )["ClusterSubnetGroups"]
                subnets = [s["SubnetIdentifier"] for g in groups for s in g.get("Subnets", [])]
            rows.append(
                {
                    "engine": "redshift",
                    "kind": "redshift",
                    "identifier": c["ClusterIdentifier"],
                    "version": c.get("ClusterVersion", ""),
                    "status": c.get("ClusterStatus", ""),
                    "host": endpoint["Address"],
                    "port": int(endpoint.get("Port") or 5439),
                    "database": c.get("DBName", ""),
                    "groups": [g["VpcSecurityGroupId"] for g in c.get("VpcSecurityGroups", [])],
                    "vpc": c.get("VpcId", ""),
                    "subnets": subnets,
                    "managed_secret": c.get("MasterPasswordSecretArn", ""),
                    "managed_key": c.get("MasterPasswordSecretKmsKeyId", ""),
                }
            )
        return rows

    def _workgroups(self) -> list[dict[str, Any]]:
        rows = []
        for w in _pages(self._serverless.get_paginator("list_workgroups"), "workgroups"):
            endpoint = w.get("endpoint") or {}
            if not endpoint.get("address"):
                continue
            namespace = self._serverless.get_namespace(namespaceName=w["namespaceName"])[
                "namespace"
            ]
            subnets = list(w.get("subnetIds", []))
            vpc = ""
            if subnets:
                vpc = self._ec2.describe_subnets(SubnetIds=subnets[:1])["Subnets"][0]["VpcId"]
            rows.append(
                {
                    "engine": "redshift",
                    "kind": "redshift-serverless",
                    "identifier": w["workgroupName"],
                    "status": w.get("status", ""),
                    "host": endpoint["address"],
                    "port": int(endpoint.get("port") or 5439),
                    "database": namespace.get("dbName", ""),
                    "groups": list(w.get("securityGroupIds", [])),
                    "vpc": vpc,
                    "subnets": subnets,
                    "managed_secret": namespace.get("adminPasswordSecretArn", ""),
                    "managed_key": namespace.get("adminPasswordSecretKmsKeyId", ""),
                }
            )
        return rows

    # The networks ------------------------------------------------------------------------

    def _networks(self, vpcs: Iterable[str], groups: Iterable[str]) -> dict[str, Network]:
        vpcs = sorted(v for v in vpcs if v)
        if not vpcs:
            return {}
        cidrs = {
            v["VpcId"]: [a["CidrBlock"] for a in v.get("CidrBlockAssociationSet", [])]
            for v in self._ec2.describe_vpcs(VpcIds=vpcs)["Vpcs"]
        }
        filters = [{"Name": "vpc-id", "Values": vpcs}]
        tables = _pages(
            self._ec2.get_paginator("describe_route_tables"), "RouteTables", Filters=filters
        )
        main = {
            t["VpcId"]: t for t in tables if any(a.get("Main") for a in t.get("Associations", []))
        }
        by_subnet = {
            a["SubnetId"]: t for t in tables for a in t.get("Associations", []) if a.get("SubnetId")
        }
        endpoints = _pages(
            self._ec2.get_paginator("describe_vpc_endpoints"), "VpcEndpoints", Filters=filters
        )
        endpoint_groups = {g["GroupId"] for e in endpoints for g in e.get("Groups", [])}
        rules = self._rules({*groups, *endpoint_groups})
        found: dict[str, Network] = {v: Network(vpc=v, vpc_cidrs=cidrs.get(v, [])) for v in vpcs}
        for s in _pages(self._ec2.get_paginator("describe_subnets"), "Subnets", Filters=filters):
            table = by_subnet.get(s["SubnetId"]) or main.get(s["VpcId"]) or {}
            found[s["VpcId"]].subnets.append(
                Subnet(
                    id=s["SubnetId"],
                    cidr=s["CidrBlock"],
                    availability_zone=s["AvailabilityZone"],
                    route_table=table.get("RouteTableId", ""),
                    routes=[
                        Route(
                            destination=r.get("DestinationCidrBlock")
                            or r.get("DestinationPrefixListId", ""),
                            target=r.get("NatGatewayId")
                            or r.get("GatewayId")
                            or r.get("VpcEndpointId")
                            or r.get("TransitGatewayId")
                            or "",
                        )
                        for r in table.get("Routes", [])
                    ],
                )
            )
        for e in endpoints:
            service = e["ServiceName"].rsplit(".", 1)[-1]
            if e.get("State", "").lower() not in ("available", "pending"):
                continue
            found[e["VpcId"]].endpoints.append(
                Endpoint(
                    service=service,
                    kind=e["VpcEndpointType"],
                    id=e["VpcEndpointId"],
                    private_dns=bool(e.get("PrivateDnsEnabled")),
                    route_tables=list(e.get("RouteTableIds", [])),
                    security_groups=[g["GroupId"] for g in e.get("Groups", [])],
                    subnets=list(e.get("SubnetIds", [])),
                )
            )
        for net in found.values():
            net.group_rules = {g: rules.get(g, []) for g in rules}
        return found

    def _rules(self, groups: Iterable[str]) -> dict[str, list[Rule]]:
        ids = sorted(g for g in groups if g)
        if not ids:
            return {}
        found: dict[str, list[Rule]] = {g: [] for g in ids}
        for r in _pages(
            self._ec2.get_paginator("describe_security_group_rules"),
            "SecurityGroupRules",
            Filters=[{"Name": "group-id", "Values": ids}],
        ):
            if r.get("IsEgress"):
                continue
            found.setdefault(r["GroupId"], []).append(
                Rule(
                    protocol=str(r.get("IpProtocol", "tcp")),
                    from_port=r.get("FromPort") if r.get("FromPort", -1) != -1 else None,
                    to_port=r.get("ToPort") if r.get("ToPort", -1) != -1 else None,
                    cidr=r.get("CidrIpv4"),
                    group=(r.get("ReferencedGroupInfo") or {}).get("GroupId"),
                )
            )
        return found

    # The secrets -------------------------------------------------------------------------

    def _secret_list(self) -> list[dict[str, Any]]:
        try:
            return _pages(self._secrets.get_paginator("list_secrets"), "SecretList")
        except Exception as error:
            log.warning("discovery.list_secrets failed (%s)", type(error).__name__)
            return []

    @staticmethod
    def _candidates(row: dict[str, Any], secrets: list[dict[str, Any]]) -> list[SecretCandidate]:
        """The DB service's own secret first, then those whose tags or name point at the DB
        (its identifier or host); a secret's value is never read."""
        found: list[SecretCandidate] = []
        by_arn = {s["ARN"]: s for s in secrets}
        if row.get("managed_secret"):
            listed = by_arn.get(row["managed_secret"], {})
            found.append(
                SecretCandidate(
                    arn=row["managed_secret"],
                    name=listed.get("Name", row["managed_secret"].rsplit(":", 1)[-1]),
                    origin="managed",
                    kms_key_id=row.get("managed_key") or listed.get("KmsKeyId") or None,
                )
            )
        ident, host = row["identifier"].lower(), row["host"].lower()
        for s in secrets:
            if s["ARN"] == row.get("managed_secret"):
                continue
            words = " ".join(
                [s.get("Name", ""), s.get("Description", "")]
                + [f"{t.get('Key')}={t.get('Value')}" for t in s.get("Tags", [])]
            ).lower()
            if ident in words or host in words:
                found.append(
                    SecretCandidate(
                        arn=s["ARN"], name=s["Name"], origin="found", kms_key_id=s.get("KmsKeyId")
                    )
                )
        return found
