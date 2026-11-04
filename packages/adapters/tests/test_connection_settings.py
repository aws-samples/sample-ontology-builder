import hashlib
import io
import json
import os

import pytest

from adapters.persistence import connection_settings as loader
from application.projects.current_account import grant
from application.settings import Settings
from core.sources.athena_glue import AthenaGlueAccess, AthenaGlueConfig, SourceUnreachable


def body(database):
    return json.dumps(
        {
            "project": [
                {
                    "account_mode": "current",
                    "region": "ap-northeast-2",
                    "databases": [database],
                    "workgroup": "wg",
                    "output_location": "s3://results/path/",
                }
            ]
        }
    ).encode()


def reference(content):
    digest = hashlib.sha256(content).hexdigest()
    return f"s3://deployment-assets/config/{digest}.json#{digest}"


@pytest.fixture(autouse=True)
def clear_cache(monkeypatch):
    for key in os.environ:
        if key.startswith("KNORIA_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    loader._read.cache_clear()
    yield
    loader._read.cache_clear()


def test_reference_changes_replace_grants_and_cached_reads_are_not_mutable(monkeypatch):
    one, two = body("allowed_one"), body("allowed_two")
    fetched = []

    class Client:
        def get_object(self, *, Bucket, Key):
            fetched.append(Key)
            content = one if hashlib.sha256(one).hexdigest() in Key else two
            return {"Body": io.BytesIO(content)}

    monkeypatch.setattr(loader.boto3, "client", lambda _: Client())
    settings = Settings(current_account_connections_ref=reference(one))
    resolved = loader.connection_settings(settings)
    resolved.current_account_connections["project"][0].databases.append("unintended")
    resolved = loader.connection_settings(settings)
    assert resolved.current_account_connections["project"][0].databases == ["allowed_one"]
    assert len(fetched) == 1
    newer = loader.connection_settings(
        settings.model_copy(update={"current_account_connections_ref": reference(two)})
    )
    assert newer.current_account_connections["project"][0].databases == ["allowed_two"]
    assert len(fetched) == 2
    access = AthenaGlueAccess(account_mode="current", region="ap-northeast-2")
    assert grant(access, "project", [], newer, region="ap-northeast-2").databases == ["allowed_two"]
    with pytest.raises(SourceUnreachable):
        grant(access, "other", [], newer, region="ap-northeast-2")


@pytest.mark.parametrize("failure", ["unavailable", "corrupt", "schema", "oversize"])
def test_bad_external_config_never_falls_back_to_inline_permissions(monkeypatch, failure):
    content = b'{"project":"bad"}' if failure == "schema" else body("allowed")
    if failure == "oversize":
        content = b" " * (loader._MAX_BYTES + 1)
    inline = AthenaGlueConfig(
        account_mode="current",
        region="ap-northeast-2",
        databases=["too_broad"],
        workgroup="wg",
        output_location="s3://results/",
    )
    settings = Settings(
        current_account_connections={"project": [inline]},
        current_account_connections_ref=reference(content),
    )

    class Client:
        def get_object(self, **kwargs):
            if failure == "unavailable":
                raise RuntimeError("private provider information")
            return {"Body": io.BytesIO(b"wrong bytes" if failure == "corrupt" else content)}

    monkeypatch.setattr(loader.boto3, "client", lambda _: Client())
    with pytest.raises(SourceUnreachable, match="접근 설정을 읽지 못했습니다"):
        loader.connection_settings(settings)
    assert loader._read.cache_info().currsize == 0


def test_no_reference_preserves_local_inline_configuration_without_aws(monkeypatch):
    monkeypatch.setattr(loader.boto3, "client", lambda _: pytest.fail("no AWS call expected"))
    settings = Settings()
    assert loader.connection_settings(settings) is settings
