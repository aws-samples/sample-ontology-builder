"""A warehouse copied into our account is a source of its own kind (warehouse_copy): its
Glue database of ours (kcopy_*), read with our role and no customer role; a scoped member
reads as the copy reader, held to their session policy; its queries run in the copy
workgroup, their results under the project's folder."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from adapters.warehouse import source_access as warehouse_access
from application.install_names import install_names
from application.projects import source_access
from application.projects.source_store import CsvConfig, Source, WarehouseCopyConfig
from application.settings import get_settings


def _source(config) -> Source:
    now = datetime.now(UTC)
    return Source(
        id="s1", project_id="p1", kind="warehouse_copy", name="copy", config=config,
        created_at=now, updated_at=now,
    )  # fmt: skip


def test_its_config_is_a_database_of_ours_and_never_taken_for_another_kind():
    copy = _source({"import_id": "imp1", "glue_database": "kcopy_imp1"})
    assert isinstance(copy.config, WarehouseCopyConfig)
    with pytest.raises(ValidationError):
        _source({"import_id": "imp1", "glue_database": "knoria_csv"})  # not a copy's
    csv = Source.model_validate(
        {"id": "c", "project_id": "p1", "kind": "csv_upload", "name": "c",
         "config": {"glue_database": "knoria_p1", "tables": []},
         "created_at": datetime.now(UTC), "updated_at": datetime.now(UTC)}
    )  # fmt: skip
    assert isinstance(csv.config, CsvConfig)


def test_an_install_s_copy_is_a_database_under_its_own_prefix(monkeypatch):
    monkeypatch.setenv("KNORIA_COPY_DATABASE_PREFIX", "kcopyacme_")
    install_names.cache_clear()
    try:
        assert isinstance(
            _source({"import_id": "imp1", "glue_database": "kcopyacme_imp1"}).config,
            WarehouseCopyConfig,
        )
        with pytest.raises(ValidationError):  # the legacy install's
            _source({"import_id": "imp1", "glue_database": "kcopy_imp1"})
    finally:
        install_names.cache_clear()


def test_it_is_read_with_our_role_and_no_customer_role(monkeypatch):
    def assumed(*_a, **_k):
        raise AssertionError("no customer role is assumed for a copy")

    monkeypatch.setattr(warehouse_access.glue_access, "assume", assumed)
    copy = _source({"import_id": "imp1", "glue_database": "kcopy_imp1"})
    session = warehouse_access.session_for(copy)
    assert session.region_name is None or isinstance(session.region_name, str)
    assert source_access.databases_of(copy) == ["kcopy_imp1"]


def test_a_scoped_member_reads_it_as_the_copy_reader_held_to_their_policy(monkeypatch):
    calls = []

    class Sts:
        def assume_role(self, **kwargs):
            calls.append(kwargs)
            return {
                "Credentials": {"AccessKeyId": "a", "SecretAccessKey": "b", "SessionToken": "c"}
            }

    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.setenv("KNORIA_COPY_SCOPED_READER_ROLE_ARN", "arn:aws:iam::111122223333:role/copy")
    get_settings.cache_clear()
    monkeypatch.setattr(warehouse_access.boto3, "client", lambda name, **_: Sts())
    try:
        warehouse_access.session_for(_source({"import_id": "i", "glue_database": "kcopy_i"}), "{}")
    finally:
        get_settings.cache_clear()
    [call] = calls
    assert call["RoleArn"].endswith(":role/copy") and call["Policy"] == "{}"


def test_its_queries_run_in_the_copy_workgroup_their_results_under_the_project(monkeypatch):
    monkeypatch.setenv("KNORIA_AUTH_MODE", "dev")
    monkeypatch.setenv("KNORIA_COPIES_BUCKET", "copies")
    get_settings.cache_clear()
    try:
        target = source_access.target_for(
            _source({"import_id": "i", "glue_database": "kcopy_i"}), get_settings()
        )
    finally:
        get_settings.cache_clear()
    assert target.workgroup == "knoria-copy"
    assert target.output_location == "s3://copies/athena-results/p1/"
