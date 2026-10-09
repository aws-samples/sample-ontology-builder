"""The same reference validation for manual input and reviewed import drafts."""

from application.knowledge.evaluation_models import ReferenceInput
from core.query.evaluate import read_only_tables


def validate_reference(body: ReferenceInput) -> ReferenceInput:
    tables = set(body.tables)
    if not any(
        c.required and c.kind not in {"latency", "scan_bytes", "not_contains"} for c in body.checks
    ):
        raise ValueError("답변 방식이나 기대 결과를 확인하는 필수 기준을 함께 등록하세요.")
    for check in body.checks:
        if check.kind == "sql_result":
            found = read_only_tables(check.value)
            if not found:
                raise ValueError("기준 SQL에는 프로젝트의 데이터베이스와 테이블을 명시하세요.")
            tables.update(found)
    if len(tables) > 40:
        raise ValueError("기준 SQL을 포함해 관련 테이블은 40개까지 지정할 수 있습니다.")
    result = body.model_copy(update={"tables": sorted(tables)})
    if len(result.model_dump_json().encode()) > 64_000:
        raise ValueError("기준 질문이 너무 큽니다. 여러 사례로 나누어 주세요.")
    return result
