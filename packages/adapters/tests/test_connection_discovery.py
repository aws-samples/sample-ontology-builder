"""The account's DBs as discovery reads them (adapters.warehouse.connection_discovery), from
fake read-only clients: each kind found with its network and secret candidates, nothing
else of the account called, a failing service leaving the others listed."""

from typing import Any

from adapters.warehouse.connection_discovery import Discovery


class Paged:
    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self.pages = pages

    def paginate(self, **_: Any):
        return iter(self.pages)


class Client:
    def __init__(
        self,
        pages: dict[str, dict[str, Any]],
        calls: dict[str, Any] | None = None,
        fail: bool = False,
    ):
        self._pages, self._calls, self._fail = pages, calls or {}, fail

    def get_paginator(self, name: str) -> Paged:
        if self._fail:
            raise RuntimeError("down")
        return Paged([self._pages.get(name, {})])

    def __getattr__(self, name: str):
        if name in self._calls:
            return lambda **_: self._calls[name]
        raise AttributeError(name)


SUBNETS = [
    {
        "SubnetId": "subnet-a",
        "CidrBlock": "10.0.1.0/24",
        "AvailabilityZone": "ap-northeast-2a",
        "VpcId": "vpc-1",
    },
    {
        "SubnetId": "subnet-c",
        "CidrBlock": "10.0.2.0/24",
        "AvailabilityZone": "ap-northeast-2c",
        "VpcId": "vpc-1",
    },
]


def session(*, redshift_down: bool = False) -> Any:
    clients = {
        "rds": Client(
            {
                "describe_db_subnet_groups": {
                    "DBSubnetGroups": [
                        {
                            "DBSubnetGroupName": "dbs",
                            "VpcId": "vpc-1",
                            "Subnets": [
                                {"SubnetIdentifier": "subnet-a"},
                                {"SubnetIdentifier": "subnet-c"},
                            ],
                        }
                    ]
                },
                "describe_db_clusters": {
                    "DBClusters": [
                        {
                            "DBClusterIdentifier": "dvd",
                            "Engine": "aurora-postgresql",
                            "EngineVersion": "16.15",
                            "Status": "available",
                            "Endpoint": "dvd.cluster.example",
                            "Port": 5432,
                            "DatabaseName": "dvd",
                            "DBSubnetGroup": "dbs",
                            "VpcSecurityGroups": [{"VpcSecurityGroupId": "sg-db"}],
                            "MasterUserSecret": {
                                "SecretArn": "arn:aws:secretsmanager:r:1:secret:rds!cluster-x",
                                "KmsKeyId": "k1",
                            },
                        },
                        {
                            "DBClusterIdentifier": "docs",
                            "Engine": "docdb",
                            "Endpoint": "x",
                            "Port": 27017,
                        },
                    ]
                },
                "describe_db_instances": {
                    "DBInstances": [
                        {
                            "DBInstanceIdentifier": "dvd-1",
                            "DBClusterIdentifier": "dvd",
                            "Engine": "aurora-postgresql",
                            "Endpoint": {"Address": "i", "Port": 5432},
                        },
                        {
                            "DBInstanceIdentifier": "shop",
                            "Engine": "sqlserver-ex",
                            "DBInstanceStatus": "available",
                            "Endpoint": {"Address": "shop.example", "Port": 1433},
                            "VpcSecurityGroups": [{"VpcSecurityGroupId": "sg-shop"}],
                            "DBSubnetGroup": {
                                "VpcId": "vpc-1",
                                "Subnets": [{"SubnetIdentifier": "subnet-c"}],
                            },
                        },
                    ]
                },
            }
        ),
        "redshift": Client({}, fail=redshift_down),
        "redshift-serverless": Client(
            {
                "list_workgroups": {
                    "workgroups": [
                        {
                            "workgroupName": "wg",
                            "namespaceName": "ns",
                            "status": "AVAILABLE",
                            "endpoint": {"address": "wg.example", "port": 5439},
                            "subnetIds": ["subnet-a"],
                            "securityGroupIds": ["sg-db"],
                        }
                    ]
                }
            },
            {
                "get_namespace": {
                    "namespace": {
                        "dbName": "dev",
                        "adminPasswordSecretArn": "arn:aws:secretsmanager:r:1:secret:redshift!ns",
                    }
                }
            },
        ),
        "ec2": Client(
            {
                "describe_route_tables": {
                    "RouteTables": [
                        {
                            "RouteTableId": "rtb-1",
                            "VpcId": "vpc-1",
                            "Associations": [{"Main": True}],
                            "Routes": [
                                {"DestinationCidrBlock": "10.0.0.0/16", "GatewayId": "local"},
                                {"DestinationCidrBlock": "0.0.0.0/0", "NatGatewayId": "nat-1"},
                            ],
                        }
                    ]
                },
                "describe_vpc_endpoints": {
                    "VpcEndpoints": [
                        {
                            "VpcEndpointId": "vpce-1",
                            "VpcId": "vpc-1",
                            "State": "available",
                            "VpcEndpointType": "Gateway",
                            "ServiceName": "com.amazonaws.ap-northeast-2.s3",
                            "RouteTableIds": ["rtb-1"],
                        }
                    ]
                },
                "describe_subnets": {"Subnets": SUBNETS},
                "describe_security_group_rules": {
                    "SecurityGroupRules": [
                        {
                            "GroupId": "sg-db",
                            "IsEgress": False,
                            "IpProtocol": "tcp",
                            "FromPort": 5432,
                            "ToPort": 5432,
                            "CidrIpv4": "10.0.0.0/16",
                        },
                        {
                            "GroupId": "sg-db",
                            "IsEgress": True,
                            "IpProtocol": "-1",
                            "FromPort": -1,
                            "ToPort": -1,
                            "CidrIpv4": "0.0.0.0/0",
                        },
                    ]
                },
            },
            {
                "describe_vpcs": {
                    "Vpcs": [
                        {
                            "VpcId": "vpc-1",
                            "CidrBlockAssociationSet": [{"CidrBlock": "10.0.0.0/16"}],
                        }
                    ]
                },
                "describe_subnets": {"Subnets": SUBNETS[:1]},
            },
        ),
        "secretsmanager": Client(
            {
                "list_secrets": {
                    "SecretList": [
                        {
                            "ARN": "arn:aws:secretsmanager:r:1:secret:rds!cluster-x",
                            "Name": "rds!cluster-x",
                        },
                        {
                            "ARN": "arn:s:shop-reader",
                            "Name": "shop-reader",
                            "Description": "reader of shop.example",
                        },
                        {"ARN": "arn:s:other", "Name": "other-app"},
                    ]
                }
            }
        ),
    }

    class Session:
        def client(self, name: str) -> Any:
            return clients[name]

    return Session()


def test_each_kind_is_found_with_its_network_and_its_secrets():
    found = {d.identifier: d for d in Discovery(session()).databases()}
    assert set(found) == {
        "dvd",
        "shop",
        "wg",
    }  # an Aurora instance is its cluster's; docdb is not offered
    dvd = found["dvd"]
    assert (dvd.engine, dvd.kind, dvd.host, dvd.port, dvd.database) == (
        "postgresql",
        "aurora",
        "dvd.cluster.example",
        5432,
        "dvd",
    )
    assert [s.id for s in dvd.network.subnets] == ["subnet-a", "subnet-c"]
    assert dvd.network.subnets[0].routes[1].target == "nat-1"
    assert dvd.network.endpoints[0].service == "s3"
    assert [r.cidr for r in dvd.network.group_rules["sg-db"]] == ["10.0.0.0/16"]  # inbound only
    assert [(s.name, s.origin, s.kms_key_id) for s in dvd.secrets] == [
        ("rds!cluster-x", "managed", "k1")
    ]
    shop = found["shop"]
    assert (shop.engine, shop.kind) == ("sqlserver", "rds")
    assert [s.name for s in shop.secrets] == ["shop-reader"]  # its host in the description
    wg = found["wg"]
    assert (wg.engine, wg.kind, wg.database) == ("redshift", "redshift-serverless", "dev")
    assert [s.origin for s in wg.secrets] == ["managed"]


def test_a_service_failing_leaves_the_others_listed():
    found = Discovery(session(redshift_down=True)).databases()
    assert {d.identifier for d in found} == {"dvd", "shop", "wg"}
