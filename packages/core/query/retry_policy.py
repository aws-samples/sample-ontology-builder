"""Only classified deterministic failures justify skipping an unchanged execution."""

import re

from core.analysis.athena import QueryFailed


class SelectionMismatch(QueryFailed):
    code = "scope.selection_mismatch"

    def __init__(self) -> None:
        super().__init__(
            "[scope.selection_mismatch] 선택한 범위와 실제 조회 테이블이 다릅니다. "
            "선택을 유지해 실행 명세를 수정해야 합니다.",
            transient=False,
        )


def semantic_failure(error: QueryFailed) -> bool:
    if error.transient:
        return False
    # Anchored engine/refusal codes, never arbitrary prose or a table/value name.
    return bool(
        re.match(
            r"^(?:SYNTAX_ERROR|TYPE_MISMATCH|COLUMN_NOT_FOUND|AMBIGUOUS_NAME|"
            r"\[scope\.selection_mismatch\])(?:[:\s]|$)",
            str(error),
        )
    )
