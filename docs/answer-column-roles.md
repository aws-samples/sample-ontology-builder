# 답변 열 역할 계약 v1

같은 답도 실행마다 헤더가 달라져 외부 검사기가 지표 열을 찾지 못했다.
검사기에 표시 이름 규칙과 Ontop 투영 해석을 복제하는 대신, 결과를 만든 코드가
각 출력 열의 역할을 답과 함께 보관한다. 역할은 계산된 숫자가 정답이라는 인증이 아니다.

## 공개 형식

`Answer.column_schema`와 비교 실행의 `OntopRun.column_schema`는 선택 필드다.
`columns`와 같은 길이·순서의 배열이며, 공개 정보는 버전과 역할, 같은 출력 안의
참조 인덱스뿐이다.

```json
{
  "version": 1,
  "columns": [
    {"role": "dimension"},
    {"role": "dimension_label", "of": 0},
    {"role": "measure"}
  ]
}
```

| 역할 | 의미 |
| --- | --- |
| `dimension` | 결과를 나누거나 행을 식별하는 출력 |
| `dimension_label` | 다른 차원의 표시 이름 |
| `dimension_kind` | 다른 차원의 대상 종류 |
| `measure` | 계산 결과인 지표 열 |
| `unknown` | 이 생성 경로가 역할을 증명하지 못한 열 |

`of`는 현재 출력의 0부터 시작하는 인덱스다. 이름·종류 열만 쓸 수 있고 반드시
`dimension`을 가리킨다. 지식의 테이블·열·지표·관계 ID, 계산식, 설명문은 들어가지 않는다.
지표의 업무상 정체를 구분하는 계약은 후속 범위다.

## 생성과 전달

- QuerySpec: 불변 계획의 최종 `Output`에 역할과 동반 차원의 출력 심벌을 붙인다.
  `_column_schema`가 출력 순서에 맞춰 인덱스로 바꾸고, `_render`가 표시 이름을
  삽입할 때 같은 열 배치를 적용한다. 파생 지표와 퍼널도 최종 출력에서 결정한다.
- Ontop: `core/query/ontop_order._keys`의 `ProjectionAnalysis`를 기본 정렬과
  역할 생성이 함께 읽는다. `ontop_head.projected_with_schema`가 실제 head의 변수와
  출력 열을 대응시킨다. 정렬 가능성의 제한과 역할 판정 가능성은 구분한다.
  직접 변수 그룹, 한 단계 COUNT/SUM/AVG/MIN/MAX 집계, 별칭·DISTINCT·ORDER·LIMIT를
  지원한다. 단순 시간 변수 그룹도 역할은 알 수 있다.
- 직접 SQL과 지원 밖 Ontop 구조는 `unknown`이다. Ontop 지표의 정체를 SQL의
  숫자 값이나 별칭으로 추정하지 않는다.
- 표시 이름 삽입·재집계·대체 경로는 실제 새 결과의 schema를 운반한다.
  실패한 이전 spec의 schema는 대체 경로에 상속하지 않는다.
- 역할을 얻으려고 모델이나 SQL을 추가 호출하지 않는다. 기존 SQL과 정렬·제한,
  모델 effort, 검색 후보, 숫자 검증은 그대로다.

셀 값, gold, 질문·답의 설명문, 헤더 표현은 역할을 정하는 근거가 아니다.
데이터 타입은 역할과 별도인 기존 `column_types`로 유지한다.

## 저장·공개 경계

구형 답의 필드 부재는 부재로 남는다. 읽는 시점에 spec이나 SQL로 역할을 재생성하지 않는다.
지원하지 않는 버전, 잘못된 인덱스·역할·배열 길이는 메타데이터만 제거하고 기존 답은 읽는다.
비답변 상태에는 schema를 붙이지 않는다.

권한 검사는 기존 답과 같다. 답 전체를 가리면 schema도 가린다. 읽을 수 있는 계산만 남기고
진단용 spec·설명을 지울 때는 지식 참조가 없는 역할 정보를 보존한다. 계산 미리보기도 같은
검사를 거친다.

열 투영은 `project_schema`로 적용한다. 제외된 차원을 가리키던 이름·종류 열은 `unknown`으로
바꾼다. MCP의 40열 미리보기와 평가 보고서의 40열 미리보기에도 적용한다. 에이전트 문맥에서
열과 행을 버리면 역할 정보도 버린다. 원 SQL을 다시 실행해 표시와 다른 원본 열을 얻었으면
이전 표시 열의 schema를 재사용하지 않는다.

웹은 생성된 API 타입과 수신 타입에 선택 필드를 추가한다. 기존 화면·CSV의 값 표시와
`column_readings` 처리는 바꾸지 않는다. v1에서 역할을 사용해 판정하는 소비자는 독립 검사기다.

## 독립 검사기와 사전 고정 평가

`scripts/check_answer_roles.py`는 제품 모듈을 import하지 않는다. 역할과 `of`를 읽고
유일한 숫자 지표 열, 유일한 차원 또는 그 이름 열을 찾는다. 두 지표나 두 이름처럼
확실히 고를 수 없는 경우는 `UNVERIFIED`다. 정답 숫자는 열 선택에 사용하지 않는다.
헤더 허용 목록, 고정된 내부 테이블 ID, QuerySpec 표시 이름 재현, SPARQL→SQL 역추적은 없다.
전체 응답만 채점하며, 값 표시가 바뀌거나 열이 잘릴 수 있는 MCP 미리보기는 받지 않는다.

실모델 호출 전에 질문·gold·지원 여부·검사 모드와 다음 기준을 manifest에 고정한다.

| 기준 | 허용 |
| --- | --- |
| 새 QuerySpec 표 결과의 schema 누락·unknown 역할 | 0 |
| 지원하는 단순 Ontop 결과의 schema 누락·unknown 역할 | 0 |
| 지원·측정 문항의 예상 밖 UNVERIFIED | 0 |
| 독립적으로 맞다고 확인한 기존 PASS의 회귀 | 0 |
| 독립적으로 틀린 답의 새 PASS | 0 |
| 검토하지 않은 구·신 판정 차이 | 0 |
| 메타데이터를 위한 추가 모델·SQL 호출 | 0 |

지원 문항을 직접 SQL이나 지원 밖 Ontop이 답하면 `route_not_measured`로 별도 집계한다.
문항을 제외 목록으로 옮기거나 위반으로 세지 않으며, 원시 PASS/FAIL/UNVERIFIED 표는 유지한다.
Ontop은 운영 생성부가 남긴 정확한 원인 기록으로만 이 예외를 인정한다. 사전에 정한 지원 밖
구조는 `computed_projection`, `computed_group`, `having`, `nested_select`, `union`,
`unsupported_aggregate`다. 파싱 실패, head 누락, 출력 불일치, schema 누락은 예외가 아니다.
날짜 리터럴만 바꾼 재계산은 같은 열과 유효한 schema를 보존한 경우에만 이전·이후 SQL 해시를
잇는 비공개 기록을 남긴다. 검사기는 같은 source·지식 버전의 유일한 연결로 최종 결과를 확인한다.

Ontop 최소 coverage는 저장된 실제 SPARQL·head·native SQL을 운영 역할 생성 함수에 넣는
고정 오프라인 사례로 채운다. 전체 snapshot이 없는 캡처는 역할 생성 검증으로만 기록하고,
전 경로 전달 검증용 합성 사례와 구분한다. 실모델 배치는 전체 흐름을 확인하며, Ontop이
선택되지 않았다는 이유로 배치를 반복하지 않는다. `model_smoke --path sparql.to_sparql`은
모델의 SPARQL 출력 검사이므로 head·SQL 역할 생성 coverage를 대신하지 못한다.

새 배치의 같은 응답을 구 검사기와 새 검사기에 각각 한 번 넣어 차이를 남긴다
(`scripts/compare_answer_role_graders.py`). 실행 코드·지식·입력·검사기·응답 해시를 보관한다.
차이를 맞추려고 실행 뒤 gold나 기준을 고치지 않는다. 비교와 독립 검토가 끝나기 전에는
기존 로컬 검사기를 제거하지 않는다. 전체 고객 산출물은 `docs/local`에 두고,
공개 기록에는 집계와 해시만 둔다.
