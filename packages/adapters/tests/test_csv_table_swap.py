"""A CSV table imported again takes the new table's columns and files in one Glue change
(csv_warehouse.replace_table): its name stays, the old files' place is returned."""

import boto3
from moto import mock_aws

from adapters.warehouse.csv_warehouse import AwsCsvWarehouse
from core.analysis.athena import AthenaTarget

HIVE = "org.apache.hadoop.hive.ql.io.parquet"


def parquet(name: str, location: str, amount: str) -> dict:
    return {
        "Name": name,
        "TableType": "EXTERNAL_TABLE",
        "Parameters": {"classification": "parquet"},
        "StorageDescriptor": {
            "Columns": [{"Name": "id", "Type": "bigint"}, {"Name": "amount", "Type": amount}],
            "Location": location,
            "InputFormat": f"{HIVE}.MapredParquetInputFormat",
            "OutputFormat": f"{HIVE}.MapredParquetOutputFormat",
            "SerdeInfo": {"SerializationLibrary": f"{HIVE}.serde.ParquetHiveSerDe"},
        },
    }


def test_the_table_takes_the_new_one_s_columns_and_files_under_its_own_name(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        glue = boto3.client("glue")
        glue.create_database(DatabaseInput={"Name": "knoria_source_a"})
        old = "s3://lake/csv/p/source-a/tables/orders/run1/"
        new = "s3://lake/csv/p/source-a/tables/orders/run2/"
        glue.create_table(
            DatabaseName="knoria_source_a", TableInput=parquet("orders", old, "double")
        )
        glue.create_table(
            DatabaseName="knoria_source_a",
            TableInput=parquet("orders__next_run2", new, "decimal(6,3)"),
        )
        warehouse = AwsCsvWarehouse("lake", AthenaTarget("knoria", "s3://lake/athena-results/"))

        before = warehouse.replace_table("knoria_source_a", "orders", "orders__next_run2")
        warehouse.drop_table("knoria_source_a", "orders__next_run2")

        assert before == old
        [table] = warehouse.capture("knoria_source_a").tables
        assert table.name == "orders" and table.location == new
        assert [(c.name, c.type) for c in table.columns] == [
            ("id", "bigint"),
            ("amount", "decimal(6,3)"),
        ]
