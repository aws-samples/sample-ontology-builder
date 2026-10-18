"""Bounded source heads and immutable, source-scoped table specifications/states.

Runtime Source objects remain fully hydrated. Only persistence uses this envelope.
The first rollout reads both forms and maintains an existing envelope; a later
rollout enables creating envelopes from legacy records.
"""

import hashlib
import json
from typing import Any

from application.projects.source_store import CsvConfig, Source

FORMAT = "source-tables-v1"
LIMIT = 350_000
STATE_FIELDS = {"status", "lossy_rows", "error", "imported_at"}


def encoded(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


def prefix(project: str, source: str) -> str:
    if any(not value or "/" in value or value in {".", ".."} for value in (project, source)):
        raise ValueError("Invalid source artifact scope")
    return f"projects/{project}/sources/{source}/"


def is_external(value: dict) -> bool:
    return "source_storage" in value


def metadata(body: str) -> Source:
    """Identity/status for inventory and erasure, without requiring table artifacts."""
    value = json.loads(body)
    if not is_external(value):
        return Source.model_validate(value)
    data = value["source"]
    source = Source.model_validate({**data, "config": {**data["config"], "tables": []}})
    source.storage_unavailable = True
    source._storage_envelope = value
    return source


def head(source: Source, bucket: str, specifications: str, states: str) -> dict:
    return {
        "source_storage": FORMAT,
        "source": source.model_dump(mode="json", exclude={"config": {"tables"}}),
        "tables": {
            "bucket": bucket,
            "specifications": specifications,
            "states": states,
            "count": len(source.config.tables),
        },
    }


def projected_bytes(source: Source, bucket: str) -> int:
    root = prefix(source.project_id, source.id)
    return len(
        encoded(
            head(
                source,
                bucket,
                f"{root}table-specifications/{'0' * 64}.json",
                f"{root}table-states/{'0' * 64}.json",
            )
        ).encode()
    )


def pack(source: Source, bucket: str) -> tuple[str, dict[str, str]]:
    if not isinstance(source.config, CsvConfig):
        return source.model_dump_json(), {}
    uploads, tables, states = {}, [], {}
    for table in source.config.tables:
        if table.table_name in states:
            raise ValueError("Duplicate table in source")
        data = table.model_dump(mode="json")
        states[table.table_name] = {key: data.pop(key) for key in STATE_FIELDS}
        upload = {key: data.pop(key) for key in ("file_name", "encoding", "delimiter")}
        json_input = data.pop("json_input")
        if json_input is not None:
            data["json_table_key"] = json_input.pop("table_key")
            upload["json_input"] = json_input
        upload_key = digest(encoded([table.upload_id, upload]))
        uploads[upload_key] = upload
        data["upload_ref"] = upload_key
        tables.append(data)
    common = {"project_id": source.project_id, "source_id": source.id}
    specification_body = encoded(
        {
            **common,
            "format": FORMAT,
            "uploads": uploads,
            "tables": tables,
        }
    )
    state_body = encoded({**common, "format": FORMAT, "states": states})
    root = prefix(source.project_id, source.id)
    specification_key = f"{root}table-specifications/{digest(specification_body)}.json"
    state_key = f"{root}table-states/{digest(state_body)}.json"
    envelope = encoded(head(source, bucket, specification_key, state_key))
    if len(envelope.encode()) > LIMIT:
        raise ValueError("Source settings exceed the source head limit")
    return envelope, {specification_key: specification_body, state_key: state_body}


def unpack(body: str, read) -> Source:
    value = json.loads(body)
    if not is_external(value):
        return Source.model_validate(value)
    if value["source_storage"] != FORMAT:
        raise ValueError("A newer reader is required for this source storage format")
    source = value["source"]
    refs = value["tables"]
    root = prefix(source["project_id"], source["id"])

    def artifact(kind: str, folder: str) -> dict:
        key = refs[kind]
        if not isinstance(key, str) or not key.startswith(root + folder + "/"):
            raise ValueError("Table manifest belongs to another source")
        name = key.removeprefix(root + folder + "/")
        if (
            len(name) != 69
            or not name.endswith(".json")
            or any(c not in "0123456789abcdef" for c in name[:-5])
        ):
            raise ValueError("Invalid table manifest reference")
        raw = read(refs["bucket"], key)
        if digest(raw) != name[:-5]:
            raise ValueError("Table manifest content changed")
        found = json.loads(raw)
        if (
            found.get("project_id") != source["project_id"]
            or found.get("source_id") != source["id"]
            or found.get("format") != FORMAT
        ):
            raise ValueError("Table manifest scope or format does not match")
        return found

    specifications = artifact("specifications", "table-specifications")
    states = artifact("states", "table-states")["states"]
    names = [table["table_name"] for table in specifications["tables"]]
    if len(names) != refs["count"] or len(set(names)) != len(names) or set(names) != set(states):
        raise ValueError("Table manifest is incomplete")
    tables = []
    for table in specifications["tables"]:
        data = dict(table)
        upload = dict(specifications["uploads"][data.pop("upload_ref")])
        json_input = upload.pop("json_input", None)
        if json_input is not None:
            json_input = {**json_input, "table_key": data.pop("json_table_key")}
        tables.append({**data, **upload, **states[data["table_name"]], "json_input": json_input})
    restored = Source.model_validate(
        {
            **source,
            "config": {**source["config"], "tables": tables},
        }
    )
    restored._storage_envelope = value
    return restored
