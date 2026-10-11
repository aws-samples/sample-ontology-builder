"""A synthetic data dictionary and raw files in the shape a live source takes, no one's data.

Three services' 39 collections, named without their service; 44 JSONL files named
`aiready_<service>_<collection>`, each holding most of its collection's fields and some
the dictionary does not declare. Among them: namesakes that no file name tells apart, a
file whose fields fit two collections alike, files the dictionary does not describe
(one named like another service's collection), and names one collection's name ends.
`EXPECTED` is the collection each file is (None: no collection describes it), and
`AMBIGUOUS` the files only a person can decide.
"""

import io
import json
import random

from openpyxl import Workbook

from core.source_context.model import Dataset, MaterialRef
from core.source_context.schema_sheet import read_schema
from core.sources.catalog import Column, Table
from core.sources.json_files import prepare_json
from core.sources.json_lineage import from_manifest

HEAD = ["그룹", "서비스", "컬렉션", "필드 경로", "물리 필드명", "타입", "설명", "조인키"]
TERMS = ["그룹", "서비스", "컬렉션", "용어", "설명", "동의어"]
GENERIC = [("id", "String"), ("createdAt", "Date"), ("updatedAt", "Date"), ("tenantId", "String")]
DEVICE = [
    ("deviceId", "String"),
    ("platform", "String"),
    ("osVersion", "String"),
    ("appVersion", "String"),
    ("model", "String"),
    ("pushToken", "String"),
]
ACCOUNT = [
    ("accountId", "String"),
    ("email", "String"),
    ("plan", "String"),
    ("status", "String"),
    ("seats", "Number"),
    ("country", "String"),
]
LOG = [
    ("logId", "String"),
    ("actorId", "String"),
    ("action", "String"),
    ("resource", "String"),
    ("ip", "String"),
    ("userAgent", "String"),
    ("result", "String"),
    ("latencyMs", "Number"),
]
# service -> collection -> its own fields beyond the shared ones.
SERVICES: dict[str, dict[str, list[tuple[str, str]]]] = {
    "JAI": {
        "agent_errors": [
            ("errorCode", "String"),
            ("errorMessage", "String"),
            ("agentId", "String"),
            ("sessionId", "String"),
            ("stepIndex", "Number"),
            ("retryable", "Boolean"),
            ("stack", "String"),
            ("severity", "String"),
        ],
        "agent_sessions": [
            ("sessionId", "String"),
            ("agentId", "String"),
            ("userId", "String"),
            ("startedAt", "Date"),
            ("endedAt", "Date"),
            ("turns", "Number"),
            ("steps", "List"),
            ("steps[].name", "String"),
            ("steps[].durationMs", "Number"),
        ],
        "agent_steps": [
            ("stepId", "String"),
            ("sessionId", "String"),
            ("tool", "String"),
            ("inputTokens", "Number"),
            ("outputTokens", "Number"),
            ("durationMs", "Number"),
        ],
        "prompts": [
            ("promptId", "String"),
            ("title", "String"),
            ("ownerId", "String"),
            ("visibility", "String"),
            ("tags", "String"),
        ],
        "prompt_versions": [
            ("versionId", "String"),
            ("promptId", "String"),
            ("body", "String"),
            ("version", "Number"),
            ("publishedAt", "Date"),
        ],
        "tool_calls": [
            ("callId", "String"),
            ("tool", "String"),
            ("stepId", "String"),
            ("ok", "Boolean"),
            ("durationMs", "Number"),
            ("errorCode", "String"),
        ],
        "feedback": [
            ("feedbackId", "String"),
            ("sessionId", "String"),
            ("rating", "Number"),
            ("comment", "String"),
            ("userId", "String"),
        ],
        "users": [
            ("userId", "String"),
            ("displayName", "String"),
            ("role", "String"),
            ("locale", "String"),
            ("lastSeenAt", "Date"),
        ],
        "devices": DEVICE,
        "events": [("name", "String")],
        "session_events": [
            ("eventId", "String"),
            ("sessionId", "String"),
            ("name", "String"),
            ("payload", "String"),
            ("seq", "Number"),
        ],
        "accounts": ACCOUNT,
        "model_usage": [
            ("usageId", "String"),
            ("modelId", "String"),
            ("inputTokens", "Number"),
            ("outputTokens", "Number"),
            ("costUsd", "Number"),
            ("day", "Date"),
        ],
        "evaluations": [
            ("evaluationId", "String"),
            ("suite", "String"),
            ("score", "Number"),
            ("passed", "Boolean"),
            ("modelId", "String"),
        ],
    },
    "MOA": {
        "orders": [
            ("orderId", "String"),
            ("buyerId", "String"),
            ("total", "Number"),
            ("currency", "String"),
            ("status", "String"),
            ("placedAt", "Date"),
            ("items", "List"),
            ("items[].sku", "String"),
            ("items[].qty", "Number"),
        ],
        "order_items": [
            ("orderItemId", "String"),
            ("orderId", "String"),
            ("sku", "String"),
            ("qty", "Number"),
            ("price", "Number"),
        ],
        "payments": [
            ("paymentId", "String"),
            ("orderId", "String"),
            ("method", "String"),
            ("amount", "Number"),
            ("capturedAt", "Date"),
            ("status", "String"),
        ],
        "refunds": [
            ("refundId", "String"),
            ("paymentId", "String"),
            ("amount", "Number"),
            ("reason", "String"),
        ],
        "carts": [
            ("cartId", "String"),
            ("buyerId", "String"),
            ("itemCount", "Number"),
            ("abandoned", "Boolean"),
        ],
        "products": [
            ("sku", "String"),
            ("title", "String"),
            ("price", "Number"),
            ("category", "String"),
            ("sellerId", "String"),
            ("active", "Boolean"),
        ],
        "coupons": [
            ("code", "String"),
            ("discount", "Number"),
            ("expiresAt", "Date"),
            ("usageLimit", "Number"),
        ],
        "devices": DEVICE,
        "accounts": ACCOUNT,
        "shipments": [
            ("shipmentId", "String"),
            ("orderId", "String"),
            ("carrier", "String"),
            ("trackingNo", "String"),
            ("shippedAt", "Date"),
            ("deliveredAt", "Date"),
        ],
        "reviews": [
            ("reviewId", "String"),
            ("sku", "String"),
            ("rating", "Number"),
            ("body", "String"),
            ("buyerId", "String"),
        ],
        "inventory": [
            ("sku", "String"),
            ("warehouse", "String"),
            ("onHand", "Number"),
            ("reserved", "Number"),
        ],
        "sellers": [
            ("sellerId", "String"),
            ("name", "String"),
            ("rating", "Number"),
            ("joinedAt", "Date"),
            ("country", "String"),
        ],
    },
    "LUMI": {
        "documents": [
            ("documentId", "String"),
            ("title", "String"),
            ("mime", "String"),
            ("bytes", "Number"),
            ("sourceId", "String"),
        ],
        "chunks": [
            ("chunkId", "String"),
            ("documentId", "String"),
            ("ordinal", "Number"),
            ("text", "String"),
            ("tokens", "Number"),
        ],
        "embeddings": [
            ("chunkId", "String"),
            ("modelId", "String"),
            ("dimensions", "Number"),
            ("norm", "Number"),
        ],
        "search_logs": [
            ("queryId", "String"),
            ("query", "String"),
            ("hits", "Number"),
            ("latencyMs", "Number"),
            ("userId", "String"),
            ("clicked", "Boolean"),
        ],
        # Two kinds of log, alike but for one field each.
        "access_logs": [*LOG, ("sessionId", "String")],
        "audit_logs": [*LOG, ("before", "String")],
        "collections": [
            ("collectionId", "String"),
            ("name", "String"),
            ("ownerId", "String"),
            ("documentCount", "Number"),
        ],
        "sources": [
            ("sourceId", "String"),
            ("kind", "String"),
            ("uri", "String"),
            ("lastSyncAt", "Date"),
        ],
        "sync_jobs": [
            ("jobId", "String"),
            ("sourceId", "String"),
            ("state", "String"),
            ("startedAt", "Date"),
            ("finishedAt", "Date"),
            ("documents", "Number"),
        ],
        "quotas": [
            ("quotaId", "String"),
            ("metric", "String"),
            ("limit", "Number"),
            ("used", "Number"),
        ],
        "alerts": [
            ("alertId", "String"),
            ("rule", "String"),
            ("severity", "String"),
            ("firedAt", "Date"),
            ("acked", "Boolean"),
        ],
        "errors": [
            ("errorCode", "String"),
            ("errorMessage", "String"),
            ("component", "String"),
            ("severity", "String"),
        ],
    },
}
GROUP = {"JAI": "Agent", "MOA": "Commerce", "LUMI": "Search"}


def _key(service: str, name: str) -> str:
    return f"{service}.{name}"


# file stem -> (fields from these collections, the collection it is or None, extras)
_FILES: dict[str, tuple[list[str], str | None]] = {}
for _service, _collections in SERVICES.items():
    for _name in _collections:
        if _name in {"devices", "accounts"}:
            continue  # only the unprefixed namesake files below hold these
        _FILES[f"aiready_{_service.lower()}_{_name}"] = (
            [_key(_service, _name)],
            _key(_service, _name),
        )
_FILES |= {
    # A month's export and an archive of a collection are that collection.
    "aiready_moa_orders_2026_09": (["MOA.orders"], "MOA.orders"),
    "aiready_jai_agent_errors_archive": (["JAI.agent_errors"], "JAI.agent_errors"),
}
AMBIGUOUS = {
    # Two services' namesakes, the file naming neither.
    "aiready_devices": (["JAI.devices"], None),
    "aiready_accounts": (["MOA.accounts"], None),
    # Fields of both kinds of log, the name of neither.
    "aiready_lumi_logs": (["LUMI.access_logs", "LUMI.audit_logs"], None),
}
UNDESCRIBED = {
    "aiready_jai_tmp_export": ([], None),
    "aiready_lumi_debug_trace": ([], None),
    "aiready_moa_cache_dump": ([], None),
    # MOA's data named like JAI's collection: no MOA collection describes it.
    "aiready_moa_agent_errors": (["JAI.agent_errors"], None),
}
_FILES |= AMBIGUOUS | UNDESCRIBED
EXPECTED = {stem: expected for stem, (_, expected) in _FILES.items()}


def workbook() -> bytes:
    book = Workbook()
    book.remove(book.active)
    for service, collections in SERVICES.items():
        sheet = book.create_sheet(service)
        sheet.append(HEAD)
        for name, own in collections.items():
            sheet.append([GROUP[service], service, name, "", "", "", f"{service} {name} 기록", ""])
            for path, kind in [*GENERIC, *own]:
                sheet.append(
                    [GROUP[service], service, name, path, "", kind, f"{name}의 {path}", ""]
                )
        terms = book.create_sheet(f"{service} 용어")
        terms.append(TERMS)
        first = next(iter(collections))
        terms.append([GROUP[service], service, first, f"{service} 활성", f"{service} 사용", ""])
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def _value(path: str, kind: str, rng: random.Random) -> object:
    if kind == "Number":
        return rng.randint(0, 900)
    if kind == "Boolean":
        return rng.random() < 0.5
    if kind == "Date":
        return f"2026-09-{rng.randint(1, 28):02d}T00:00:00Z"
    return f"{path}-{rng.randint(0, 99)}"


def _row(fields: list[tuple[str, str]], rng: random.Random) -> dict[str, object]:
    row: dict[str, object] = {}
    for path, kind in fields:
        if kind == "List":
            continue
        if "[]." in path:
            array, leaf = path.split("[].")
            items = row.setdefault(array, [{} for _ in range(2)])
            for item in items:  # type: ignore[union-attr]
                item[leaf] = _value(leaf, kind, rng)
        else:
            row[path] = _value(path, kind, rng)
    return row


def _fields(stem: str, sources: list[str], rng: random.Random) -> list[tuple[str, str]]:
    declared: dict[str, str] = {}
    for key in sources:
        service, name = key.split(".")
        declared |= dict([*GENERIC, *SERVICES[service][name]])
    if not sources:
        own = [(f"{stem.rsplit('_', 1)[-1]}Field{i}", "String") for i in range(6)]
        return [*GENERIC[:2], *own]
    paths = list(declared.items())
    # A few optional fields absent from the data, a few the dictionary does not declare.
    kept = [p for p in paths if p[0] in {"id", "createdAt"} or rng.random() > 0.12]
    return kept + [(f"extra{stem[-3:]}{i}", "String") for i in range(rng.randint(1, 3))]


def files(seed: int = 7) -> dict[str, bytes]:
    rng = random.Random(seed)
    result = {}
    for stem, (sources, _) in sorted(_FILES.items()):
        fields = _fields(stem, sources, rng)
        rows = [_row(fields, rng) for _ in range(3)]
        result[f"{stem}.jsonl"] = "\n".join(json.dumps(r) for r in rows).encode()
    return result


def case(seed: int = 7):
    """(material, datasets, origins) as a file source of these files presents them."""
    material = read_schema(
        workbook(),
        MaterialRef(document_id="dictionary", purpose="schema", analysis_version=1, sha256="d"),
    )[0]
    datasets, origins = [], []
    for name, body in files(seed).items():
        manifest = prepare_json(io.BytesIO(body), name, "upload", lambda *_: None)
        stem = name.removesuffix(".jsonl")
        names = {t.key: f"files.{stem}_{t.spec.table_name}" for t in manifest.tables}
        catalog = {
            names[t.key]: Table(
                database="files",
                name=names[t.key].split(".", 1)[1],
                columns=[Column(name=c.name, type=c.type) for c in t.spec.columns],
            )
            for t in manifest.tables
        }
        origins.extend(from_manifest(manifest, names, catalog))
        datasets.append(
            Dataset(
                id=f"upload-{stem}",
                source_id="files",
                upload_id=f"upload-{stem}",
                file_name=name,
                root_table=names[manifest.tables[0].key],
                tables=sorted(names.values()),
            )
        )
    return material, datasets, origins


def collection_key(material, collection_id: str) -> str:
    found = next(c for c in material.collections if c.id == collection_id)
    return _key(found.service, found.name)
