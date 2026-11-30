import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws
from pydantic import ValidationError

from adapters.warehouse.athena_glue import (
    assume,
    capture_catalog,
    capture_catalog_metadata,
    list_catalog_databases,
    list_databases,
    require_bound,
)
from core.sources.athena_glue import (
    AthenaGlueAccess,
    AthenaGlueConfig,
    SourceUnreachable,
    external_id,
)

ROLE = "arn:aws:iam::123456789012:role/CustomerDataAccess"
ACCESS = AthenaGlueAccess(role_arn=ROLE, region="ap-northeast-2")


@pytest.fixture
def aws(monkeypatch):
    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        glue = boto3.client("glue", region_name="ap-northeast-2")
        for database in ("game_dw", "game_meta", "unrelated"):
            glue.create_database(DatabaseInput={"Name": database})
        glue.create_table(
            DatabaseName="game_dw",
            TableInput={
                "Name": "sales_txn",
                "Description": "결제 건별 적재",
                "TableType": "EXTERNAL_TABLE",
                "StorageDescriptor": {
                    "Location": "s3://lake/sales/",
                    "Columns": [
                        {"Name": "guid", "Type": "string", "Comment": "플랫폼 유저 ID"},
                        {"Name": "payment_amount", "Type": "decimal(18,2)"},
                    ],
                },
                "PartitionKeys": [{"Name": "base_dt", "Type": "string", "Comment": "기준일"}],
            },
        )
        glue.create_table(
            DatabaseName="game_meta",
            TableInput={
                "Name": "country_bas",
                "Parameters": {"comment": "국가 코드"},
                "StorageDescriptor": {"Columns": [{"Name": "country_cd", "Type": "string"}]},
            },
        )
        yield


def test_lists_databases_through_the_customer_role(aws):
    assert list_databases(assume(ACCESS, "project-1")) == ["game_dw", "game_meta", "unrelated"]


def test_captures_only_selected_databases_with_descriptions(aws):
    catalog = capture_catalog(assume(ACCESS, "project-1"), ["game_meta", "game_dw"])

    assert catalog.databases == ["game_dw", "game_meta"]
    assert [t.qualified_name for t in catalog.tables] == [
        "game_dw.sales_txn",
        "game_meta.country_bas",
    ]
    sales = catalog.tables[0]
    assert sales.description == "결제 건별 적재"
    assert [(c.name, c.type, c.description) for c in sales.columns] == [
        ("guid", "string", "플랫폼 유저 ID"),
        ("payment_amount", "decimal(18,2)", ""),
    ]
    assert [c.name for c in sales.partition_keys] == ["base_dt"]
    # Athena/Hive tables often keep the description in Parameters.comment.
    assert catalog.tables[1].description == "국가 코드"


def test_a_missing_database_is_reported_not_skipped(aws):
    with pytest.raises(SourceUnreachable, match="테이블 목록을 읽지 못했습니다"):
        capture_catalog(assume(ACCESS, "project-1"), ["does_not_exist"])


def test_session_name_satisfies_the_customer_trust(aws, monkeypatch):
    seen = {}
    real = boto3.client

    def spy(service, **kwargs):
        client = real(service, **kwargs)
        if service == "sts":
            original = client.assume_role

            def assume_role(**request):
                seen.update(request)
                return original(**request)

            client.assume_role = assume_role
        return client

    monkeypatch.setattr(boto3, "client", spy)
    assume(ACCESS, "project-" + "x" * 80)

    assert seen["RoleSessionName"].startswith("text2sql-")
    assert len(seen["RoleSessionName"]) <= 64
    # Knoria names the External ID, from the project: nobody connecting chooses it.
    assert seen["ExternalId"] == external_id("project-" + "x" * 80)


class _Sts:
    def __init__(self, checks_external_id: bool):
        self.checks = checks_external_id
        self.asked: list[dict] = []

    def assume_role(self, **request):
        self.asked.append(request)
        if self.checks:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "AssumeRole")
        return {"Credentials": {}}


def test_a_role_any_project_could_reach_is_refused(monkeypatch):
    open_trust = _Sts(checks_external_id=False)
    monkeypatch.setattr(boto3, "client", lambda *_a, **_k: open_trust)
    with pytest.raises(SourceUnreachable, match=external_id("project-1")):
        require_bound(ACCESS, "project-1")
    [asked] = open_trust.asked
    assert asked["ExternalId"] != external_id("project-1")
    assert asked["RoleSessionName"].startswith("text2sql-")
    # A role the deployment admits as it is (connected before the check) is not asked,
    # for the one project it was admitted for.
    require_bound(ACCESS, "project-1", trusted={ROLE: "project-1"})
    assert len(open_trust.asked) == 1
    # Named by another project, it is asked as any role: and refused.
    with pytest.raises(SourceUnreachable):
        require_bound(ACCESS, "project-attacker", trusted={ROLE: "project-1"})
    assert len(open_trust.asked) == 2

    checked = _Sts(checks_external_id=True)
    monkeypatch.setattr(boto3, "client", lambda *_a, **_k: checked)
    require_bound(ACCESS, "project-1")


@pytest.mark.parametrize(
    "field, value",
    [
        ("role_arn", "arn:aws:iam::123:role/x"),
        ("role_arn", "arn:aws:iam::123456789012:user/x"),
        ("region", "seoul"),
        ("output_location", "https://bucket/results"),
        ("databases", []),
    ],
)
def test_config_rejects_malformed_input(field, value):
    valid = {
        "role_arn": ROLE,
        "region": "ap-northeast-2",
        "databases": ["game_dw"],
        "output_location": "s3://results/athena",
    }
    with pytest.raises(ValidationError):
        AthenaGlueConfig(**(valid | {field: value}))


def test_output_location_is_normalized_to_a_prefix():
    config = AthenaGlueConfig(
        role_arn=f"  {ROLE} ",
        region="ap-northeast-2",
        databases=["game_dw"],
        output_location="s3://results/athena",
    )
    assert config.role_arn == ROLE
    assert config.output_location == "s3://results/athena/"


def test_an_s3_table_bucket_is_read_through_its_catalog():
    access = AthenaGlueAccess(
        role_arn=ROLE,
        region="ap-northeast-2",
        table_bucket="arn:aws:s3tables:ap-northeast-2:123456789012:bucket/game-lake",
    )
    assert access.table_bucket == "game-lake"
    assert access.glue_catalog_id == "123456789012:s3tablescatalog/game-lake"
    assert access.athena_catalog == "s3tablescatalog/game-lake"
    # Without a bucket: the account's own Glue Data Catalog.
    assert ACCESS.glue_catalog_id is None
    assert ACCESS.athena_catalog == "AwsDataCatalog"

    asked = []

    class Pages:
        def __init__(self, operation):
            self.operation = operation

        def paginate(self, **request):
            asked.append((self.operation, request))
            if self.operation == "get_databases":
                return [{"DatabaseList": [{"Name": "games"}]}]
            return [{"TableList": [{"Name": "sales", "StorageDescriptor": {"Columns": []}}]}]

    class Glue:
        def get_paginator(self, operation):
            return Pages(operation)

    class Session:
        def client(self, service):
            assert service == "glue"
            return Glue()

    assert list_databases(Session(), access.glue_catalog_id) == ["games"]
    catalog = capture_catalog(Session(), ["games"], access.glue_catalog_id)
    assert [t.qualified_name for t in catalog.tables] == ["games.sales"]
    assert asked == [
        ("get_databases", {"CatalogId": "123456789012:s3tablescatalog/game-lake"}),
        (
            "get_tables",
            {"DatabaseName": "games", "CatalogId": "123456789012:s3tablescatalog/game-lake"},
        ),
    ]


def test_a_malformed_table_bucket_is_rejected():
    with pytest.raises(ValidationError):
        AthenaGlueAccess(role_arn=ROLE, region="ap-northeast-2", table_bucket="Game_Lake")


def test_a_catalog_made_in_athena_is_read_through_athenas_metadata():
    access = AthenaGlueAccess(role_arn=ROLE, region="ap-northeast-2", catalog="game_postgres")
    assert access.athena_catalog == "game_postgres"
    assert access.glue_catalog_id is None
    # Naming the default catalog is naming none.
    assert (
        AthenaGlueAccess(role_arn=ROLE, region="ap-northeast-2", catalog="AwsDataCatalog").catalog
        == ""
    )

    asked = []

    class Pages:
        def __init__(self, operation):
            self.operation = operation

        def paginate(self, **request):
            asked.append((self.operation, request))
            if self.operation == "list_databases":
                return [{"DatabaseList": [{"Name": "public"}, {"Name": "billing"}]}]
            return [
                {
                    "TableMetadataList": [
                        {
                            "Name": "orders",
                            "TableType": "EXTERNAL_TABLE",
                            "Columns": [
                                {"Name": "order_id", "Type": "bigint", "Comment": "주문 번호"},
                                {"Name": "user_id", "Type": "varchar"},
                            ],
                            "PartitionKeys": [],
                            "Parameters": {"comment": "주문"},
                        }
                    ]
                }
            ]

    class Athena:
        def get_paginator(self, operation):
            return Pages(operation)

    class Session:
        def client(self, service):
            assert service == "athena"
            return Athena()

    assert list_catalog_databases(Session(), "game_postgres") == ["billing", "public"]
    catalog = capture_catalog_metadata(Session(), "game_postgres", ["public"])
    [orders] = catalog.tables
    assert orders.qualified_name == "public.orders"
    assert orders.description == "주문"
    assert [(c.name, c.type, c.description) for c in orders.columns] == [
        ("order_id", "bigint", "주문 번호"),
        ("user_id", "varchar", ""),
    ]
    assert asked == [
        ("list_databases", {"CatalogName": "game_postgres"}),
        ("list_table_metadata", {"CatalogName": "game_postgres", "DatabaseName": "public"}),
    ]


@pytest.mark.parametrize(
    "extra",
    [{"catalog": "bad name"}, {"catalog": "pg", "table_bucket": "game-lake"}],
)
def test_a_catalog_is_one_well_formed_name(extra):
    with pytest.raises(ValidationError):
        AthenaGlueAccess(role_arn=ROLE, region="ap-northeast-2", **extra)


# What an Athena connector (the PostgreSQL one, AWS SAR 2026.43.1) answered for a table of
# its catalog on 2026-11-30: no Parameters, and two virtual partition keys on every table.
CONNECTOR_PAYMENT = {
    "Name": "payment",
    "TableType": "EXTERNAL",
    "Columns": [
        {"Name": "payment_id", "Type": "int"},
        {"Name": "customer_id", "Type": "int"},
        {"Name": "staff_id", "Type": "int"},
        {"Name": "rental_id", "Type": "int"},
        {"Name": "amount", "Type": "decimal(5,2)"},
        {"Name": "payment_date", "Type": "timestamp"},
    ],
    "PartitionKeys": [
        {"Name": "partition_schema_name", "Type": "varchar"},
        {"Name": "partition_name", "Type": "varchar"},
    ],
}


def test_a_connector_table_has_no_partition_keys_and_its_profile_asks_glue_nothing():
    """2026-11-30: every table of a Postgres data source failed its profile with access
    denied on glue:GetPartitions, the profile asking Glue for the partitions of the
    connector's virtual keys; the table is not in Glue, so no grant would have helped."""
    from adapters.warehouse.profile import glue_partitions, pin_partition

    class Pages:
        def paginate(self, **_):
            return [{"TableMetadataList": [CONNECTOR_PAYMENT]}]

    class Athena:
        def get_paginator(self, operation):
            assert operation == "list_table_metadata"
            return Pages()

    class Session:
        def client(self, service):
            assert service == "athena", f"{service} asked of a connector's table"
            return Athena()

    [payment] = capture_catalog_metadata(Session(), "knoria_pg_test", ["public"]).tables
    assert payment.partition_keys == []
    # The virtual keys are no columns either: only the data's own.
    assert [c.name for c in payment.columns] == [
        "payment_id", "customer_id", "staff_id", "rental_id", "amount", "payment_date",
    ]  # fmt: skip
    assert (payment.description, payment.location) == ("", "")
    assert glue_partitions(Session(), payment) == []
    assert pin_partition(Session(), payment) is None


def test_a_connector_table_is_not_sized_by_asking_glue():
    """Its size was asked of Glue (get_table), which does not hold it: an access denied in
    the customer's trail for every table of every analysis."""
    from adapters.warehouse.size import partition_bytes

    class Pages:
        def paginate(self, **_):
            return [{"TableMetadataList": [CONNECTOR_PAYMENT]}]

    class Athena:
        def get_paginator(self, operation):
            return Pages()

    class Session:
        def client(self, service):
            assert service == "athena", f"{service} asked of a connector's table"
            return Athena()

    [payment] = capture_catalog_metadata(Session(), "knoria_pg_test", ["public"]).tables
    assert partition_bytes(Session(), payment, [], None) is None
