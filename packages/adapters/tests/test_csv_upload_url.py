"""A CSV's upload is signed for the bucket's regional host (csv_warehouse.upload_url)."""

from urllib.parse import urlparse

from adapters.warehouse.csv_warehouse import AwsCsvWarehouse
from core.analysis.athena import AthenaTarget


def test_a_csv_upload_is_signed_for_the_regional_host(monkeypatch):
    # A bucket made lately answers its global host (bucket.s3.amazonaws.com) with a 307
    # a browser's upload does not follow: "the connection was lost" on a new install.
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    warehouse = AwsCsvWarehouse("lake", AthenaTarget("knoria", "s3://lake/athena-results/"))
    url = urlparse(warehouse.upload_url("uploads/a.csv", 60))
    assert url.hostname == "lake.s3.ap-northeast-2.amazonaws.com"
    assert url.path == "/uploads/a.csv" and "X-Amz-Signature=" in url.query
