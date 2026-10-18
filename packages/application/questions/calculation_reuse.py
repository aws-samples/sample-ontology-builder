"""Completed SQL within one logical request, only over immutable imported data.

Live Glue catalogs and 'latest partition' dates do not prove a data snapshot and are
never reused here. The normal SQL firewall and current membership checks still run.
An exact SQL fingerprint deliberately favors a safe miss over guessed equivalence.
"""

import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass

import sqlglot
from sqlglot import exp

from application.artifacts import ArtifactStore
from application.projects.source_store import CsvConfig, Source, WarehouseCopyConfig
from core.analysis.athena import QueryResult
from core.query.execution_trace import fingerprint, span
from core.query.firewall import Refused

log = logging.getLogger(__name__)


def deterministic(sql: str) -> bool:
    """Only understood deterministic functions; live clocks and unknown UDFs miss."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
        if tree.find(exp.TableSample) is not None:
            return False
        allowed = {
            "COUNT",
            "SUM",
            "AVG",
            "MIN",
            "MAX",
            "CAST",
            "TRY_CAST",
            "COALESCE",
            "NULLIF",
            "IF",
            "CASE",
            "DATE_TRUNC",
            "DATE_ADD",
            "DATE_DIFF",
            "EXTRACT",
            "ROUND",
            "ABS",
            "LOWER",
            "UPPER",
            "ROW_NUMBER",
            "RANK",
            "DENSE_RANK",
            "LAG",
            "LEAD",
        }
        return all(f.sql_name() in allowed for f in tree.find_all(exp.Func))
    except sqlglot.errors.SqlglotError:
        return False


def data_revision(source: Source) -> str | None:
    if source.status != "ready" or source.storage_unavailable or source.capture is None:
        return None
    config = source.config
    if isinstance(config, CsvConfig):
        if not config.tables or any(
            t.status != "ready" or t.imported_at is None for t in config.tables
        ):
            return None
    elif not isinstance(config, WarehouseCopyConfig):
        return None
    return fingerprint(
        [source.id, config.model_dump(mode="json"), source.capture.model_dump(mode="json")]
    )


@dataclass
class CalculationReuse:
    artifacts: ArtifactStore
    project: str
    user: str
    logical_task: str
    scope_hash: str
    knowledge_hash: str
    # Fresh authority/source checks both before serving and after executing.
    authorized: Callable[[], bool]

    def run(
        self,
        request: object,
        current_source: Callable[[], Source | None],
        execute: Callable[[], QueryResult],
    ) -> QueryResult:
        source = current_source()
        revision = data_revision(source) if source else None
        if revision is None:
            return execute()
        if not self.authorized():
            raise Refused("계산할 수 있는 접근 범위나 지식 기준이 바뀌었습니다.")
        basis = [
            self.project,
            self.user,
            self.logical_task,
            self.scope_hash,
            self.knowledge_hash,
            revision,
            request,
        ]
        digest = fingerprint(basis)
        key = f"projects/{self.project}/questions/{self.logical_task}/calculations/{digest}.json"
        with span("calculation", basis_hash=digest) as record:
            try:
                stored = json.loads(self.artifacts.get_json(key))
                payload = stored["result"]
                result = QueryResult(
                    **(payload | {"types": tuple(payload["types"]), "scanned_bytes": 0})
                )
                if (
                    stored["basis"] == digest
                    and stored["checksum"] == fingerprint(payload)
                    and not result.truncated
                    and self.authorized()
                    and (now := current_source()) is not None
                    and data_revision(now) == revision
                ):
                    record["reused"] = True
                    return result
            except KeyError, ValueError, TypeError:
                pass
            except Exception as error:
                code = getattr(error, "response", {}).get("Error", {}).get("Code")
                if code not in {"NoSuchKey", "404"}:
                    log.warning("calculation.cache_unavailable")
            if not self.authorized():
                raise Refused("계산할 수 있는 접근 범위나 지식 기준이 바뀌었습니다.")
            record["reused"] = False
            result = execute()
            if (
                not result.truncated
                and self.authorized()
                and (now := current_source()) is not None
                and data_revision(now) == revision
            ):
                payload = asdict(result)
                try:
                    self.artifacts.put_json(
                        key,
                        json.dumps(
                            {"basis": digest, "result": payload, "checksum": fingerprint(payload)}
                        ),
                    )
                except Exception:
                    log.warning("calculation.cache_write_failed")
            return result


_reuse: ContextVar[CalculationReuse | None] = ContextVar("calculation_reuse", default=None)


def current_reuse() -> CalculationReuse | None:
    return _reuse.get()


@contextmanager
def reusing(value: CalculationReuse | None) -> Iterator[None]:
    token = _reuse.set(value)
    try:
        yield
    finally:
        _reuse.reset(token)
