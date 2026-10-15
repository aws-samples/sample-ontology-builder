"""Recognize deterministic, column-specific data failures for bounded comparisons."""

import re
from typing import Literal

from pydantic import BaseModel

from core.analysis.athena import QueryFailed, QueryTruncated, ScanStopped

type ProbePhase = Literal["base", "candidate", "base_again"]

# A file path can vary when LIMIT 1 reads a different file of the same pinned partition.
# Retain the full message as evidence; compare the code, column and complete type cause.
# Unknown messages, permission failures and service errors are never equivalent evidence.
_ORC_TYPE = re.compile(
    r"^HIVE_BAD_DATA: (?P<cause>Malformed ORC file\. Cannot read SQL type '[^']+' "
    r"from ORC stream '(?P<column>[^']+)' of type [A-Z0-9_]+ with attributes \{[^\r\n]*\})"
    r"(?: \[s3://[^\r\n]+\])?$"
)


class ProbeReadFailure(BaseModel):
    phase: ProbePhase
    version: int
    code: Literal["HIVE_BAD_DATA"]
    column: str
    cause: str
    message: str

    def same_error(self, other: ProbeReadFailure) -> bool:
        return (self.code, self.column, self.cause) == (other.code, other.column, other.cause)


def probe_failure(error: Exception, phase: ProbePhase, version: int) -> ProbeReadFailure | None:
    if (
        not isinstance(error, QueryFailed)
        or isinstance(error, (QueryTruncated, ScanStopped))
        or error.transient
        or error.asked_again
        or error.billing_known is not True
        or error.scanned_bytes < 0
    ):
        return None
    message = str(error)
    found = _ORC_TYPE.fullmatch(message)
    if found is None:
        return None
    return ProbeReadFailure(
        phase=phase,
        version=version,
        code="HIVE_BAD_DATA",
        column=found["column"].removeprefix("."),
        cause=found["cause"],
        message=message,
    )
