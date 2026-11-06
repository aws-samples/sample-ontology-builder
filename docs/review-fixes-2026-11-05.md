# 프로젝트 리뷰 후 수정

## 검토 순서

1. [질의 계약](../packages/core/query/spec.py)과
   [분모 계산](../packages/core/query/plan/resolve_fields.py)
2. [조인 선택](../packages/core/query/plan/resolve_tables.py)과
   [질문 처리의 거절 경계](../packages/core/query/answer.py)
3. [운영자 진입점](../packages/apps/worker/src/knoria_worker/operator_worker.py)과
   [인프라 권한](../packages/infra/stacks/app-stack.ts)
4. [권한 변경 감사 기록](../packages/adapters/persistence/repository.py)
5. [로그인 복귀](../packages/apps/web/src/app/auth.tsx)와
   [병합 검사](../scripts/release/merge-one.sh)

## 숫자 정확성과 모델 입력

- `Measure.denominator_scope`에 `all_rows`와 `defined_rows`를 명시한다.
  컴파일러는 질문 원문의 `모든`·`전체`를 보고 분모를 변경하지 않는다.
- 모델에 보내는 계약과 설명에 모집단 선택을 포함한다. 기존 저장 spec의 읽기는
  유지하며, 필드가 없는 경우의 지표 정의 기반 호환 동작은 남겨 둔다.
- 독립 인터프리터도 명시된 모집단 선택을 계산한다. 회귀 테스트는 SQL과 인터프리터의
  일치뿐 아니라 사람이 적은 `1/4`, `1/3` 등 기대값을 확인한다.
- 오라클 생성기는 비율과 모집단을 실제로 생성한다. 세 모집단 모드, 네 분자 형태,
  세 분모 형태, 행 식별자와 전체 모집단 정의 유무의 144개 조합을 seed마다 검사한다.
  지원하지 않는 비율과 역할별 경로도 생성하며 기본 검사와 야간 조사에 연결했다.
- 서로 다른 최단 조인 경로가 있으면 커버리지의 미세한 차이로 역할을 고르지 않는다.
  데이터 도달률이 0인 경로도 다른 의미의 경로를 선택하는 근거가 되지 않는다.
- 다른 파트의 필터를 옮길 때는 물리 테이블뿐 아니라 `parent_conditions`가 같은
  논리적 부모를 찾는다. 등록된 Concept identity를 각 조인의 등식으로 보존하는
  유일한 경로가 있으면 그 근거로 범위를 좁힌다. 단순한 커버리지·기본키 우선순위는 없다.
- `Dimension`·`Condition`·`ColumnRef.via`로 관계 경로를 명시할 수 있다.
  진짜 역할 모호성은 선택지로 되묻고, 선택한 경로를 저장된 spec의 해당 참조에 적용해
  재실행한다. 관계 의미가 바뀐 오래된 선택은 거절하며, 선택을 다른 질문의 기본값이나
  공유 지식으로 저장하지 않는다. 선택지를 안전하게 특정할 수 없거나 후보가 8개를 넘으면
  추측하지 않고 거절한다. 후보 열거 상한에 도달했을 때도 유일한 경로라고 단정하지 않는다.
  재해석이나 직접 SQL로 모호성·명시된 역할을 우회하지 않는다.
- 모델 카탈로그는 각 조인의 ID·열 쌍·부모 조건을 전달하므로 모델도 명시적인 역할을
  `via`로 표현할 수 있다. 역할을 결정할 근거가 없는 질문은 서버가 되묻는다.
- 모델이 지정한 관계도 `join.selected` 노트로 표시한다. 사용자 선택과 같은 라벨을
  사용하며, 원래 권한 범위가 더 이상 허용되지 않으면 해당 라벨은 숨긴다.
  잘못된 `via`는 정확한 참조와 안전한 후보 2~8개를 확인할 수 있을 때 되묻기로 복구한다.
  웹과 서버의 `path.invalid`·`review.relationship_unconfirmed` 거절 문구는 모두
  “계산에 지정된 관계”로 표현해 사람이 선택했다는 가정을 하지 않는다.
  서버 원문을 받는 에이전트 도구 결과와 원격 MCP에도 같은 표현이 전달된다.
- 조인 ID를 별칭으로 바꾸는 방법은 이득이 작아 적용하지 않았다. 실제 ID를 유지하고
  빈 부모 조건을 생략하며, 전송 직전 CATALOG JSON만 공백을 줄였다. 문자열 값과
  캐시 경계는 유지한다.
- 모델 작성 입력만 `extra="forbid"`로 검증한다. 중첩 조건의 잘못된 키도 거절한다.
  저장된 과거 spec을 읽는 경로의 전방 호환성은 유지한다.
- 재시도에서는 원문을 toolUse에, 필드 경로와 오류 코드를 toolResult에 따로 전달한다.
  진단과 로그에는 입력값을 포함하지 않고 건수·길이를 제한한다.
- API OpenAPI와 웹 생성 타입을 함께 갱신했다.

주요 회귀:
[분모](../packages/core/tests/test_defined_rows.py),
[조인](../packages/core/tests/test_join_path.py),
[모델 입력·실행 경로](../packages/core/tests/test_query.py).

## 실행·저장·감사

- 질문용 Bedrock 클라이언트는 `total_max_attempts=3`으로 초기 호출 포함 3회로 맞췄다.
  이 설정은 SDK의 연결·재시도 대기를 포함한 전체 wall-clock 기한을 보장하지 않는다.
- 스트림의 소문자 오류 코드를 정상적으로 분류한다. 성공과 실패 모두 확보된 사용량을
  한 번만 집계하고, 사용량을 받지 못하면 0달러로 취급하지 않고 `UnknownUsageUses`로 남긴다.
- JSON 로그에 응답 크기·경로·원점 검증 상태를 보존하고, 검증된 사용자·질문·Lambda 요청·
  X-Ray 식별자를 연결한다.
- 권한 범위 변경과 감사 기록을 같은 DynamoDB 트랜잭션으로 저장한다.
  변경자, 변경 시각, 이전/이후 범위가 남으며, 동시 변경은 revision 조건으로 다시 읽는다.
  감사 기록 저장에 실패하면 권한 변경도 적용되지 않는다.
- `ArtifactNotFound`를 저장소 포트의 공통 없음 계약으로 도입했다. S3 및 메모리 구현이
  이를 사용하며, application에서 공급자 오류 코드 문자열을 개별 해석하지 않도록 정리했다.
  접근 거부와 저장소 장애는 없음으로 바꾸지 않는다.

## 운영자 호출 경계

- 범용 AnalysisWorker에서 운영자 작업 16개와 `result_key` 입력을 거절한다.
- OperatorWorker는 운영자 작업 및 CLI 공용 작업을 명시적으로 허용한다.
  API·steward·일반 worker에 새 함수 호출 권한을 부여하지 않는다.
- 삭제 재시도 예약 작업과 운영 CLI를 새 진입점으로 옮겼다.
  승격 후 번역과 분할 질문은 기존 일반 worker로 이어진다.
- 새 Lambda, 로그, 알람이 추가된다. 상세 배포·롤백 조건은 [RUNBOOK](RUNBOOK.md)에 있다.

**경계:** 고객 계정이 신뢰하는 실행 역할은 여전히 공유한다. 이 수정은 운영자 호출 경계를
분리하며, 파서 프로세스 탈취 이후의 고객 데이터 접근 피해 범위를 완전히 분리하지 않는다.
완전한 역할 분리는 고객 trust와 파이프라인의 외부 호출 경계를 함께 바꾸는 별도 작업이다.

## 웹과 개발 흐름

- 두 검색 선택기는 IME 조합 확정 Enter로 항목을 선택하지 않는다.
- 재로그인 후 안전하게 검증한 내부 프로젝트 주소·쿼리·해시로 복귀한다.
  외부 주소와 URL 정규화 우회는 거절하고 인증 콜백 파라미터는 제거한다.
- 누락된 한국어·영어·일본어 오류 번역을 추가하고, 사용자 안내에 모델 전용 필드명이
  노출되던 날짜·조인 문구를 자연어로 바꿨다.
- 번역 검사는 정적 문자열 별칭과 키워드 인자도 추적한다.
- 커밋 테스트 선택기는 테스트 간 전이 의존과 `conftest.py`의 암묵적 의존을 따른다.
- 병합 도구는 기존 흐름(훅 → lint·mypy → rollback-check → push)을 그대로 유지한다.
  push 전 전체 CI 안은 suite 잠금을 40분 넘게 잡아 다른 병합과 큰 검사를 막고, 배포는
  이미 대상 커밋의 CI 성공을 요구하므로 되돌렸다.
  일반 CI에도 200개 사례 규모의 독립 오라클 비교와 비율·역할 생성 검사를 추가했다.
- 루트 README, 문서 색인, MCP 환경변수 예시를 추가했다.

## 배포와 후속 범위

이 변경은 코드 검토용이며 커밋·배포하지 않았다. 새 운영자 Lambda가 없는 배포에 새 CLI를
사용하면 실패하므로 코드와 인프라의 배포 순서를 RUNBOOK대로 맞춰야 한다.

큰 질문 처리 함수의 전면 분해, application 전체 strict 적용, worker 실행 역할의 완전 분리,
실모델 prompt A/B 의무화, 전체 API 응답의 런타임 검증은 이번 변경에 포함하지 않았다.
Athena 스캔 제한도 실행 후 중지하는 soft limit이라는 특성은 남는다.
긴 분석·문서 생성의 `max_attempts=10`, 번역의 `max_attempts=4`는 이번 질문 경로 수정에서
바꾸지 않았다. 이 설정은 각각 초기 호출 외의 재시도 횟수이며 별도 실행 기한 검토 대상이다.
감사 기록은 프로젝트 삭제 시 함께 삭제되고, API 실행 역할에 대해 변조 불가능한 보관소는
아니다. 장기 보관·변조 방지 요구는 별도 정책 결정이 필요하다.

비율·역할 문항의 실모델 prompt A/B와 실제 배포 스택의 권한 차이 확인은 완료했다.
최종 배포 커밋의 전체 model-smoke와 사용자 승인 기록은 별도로 필요하다. 현재
PROGRESS의 요약은 그 승인 기록을 대신하지 않는다. 저장 형식을 읽을 수 있어도 구형 컴파일러는 새
`via` 의미를 알지 못하므로, 구형 코드로 되돌린 상태에서 새 spec을 재계산하지 않는다.
`rollback_to.py`도 역할 선택을 지원하지 않는 대상에 대기 선택·진행 중 응답이 남아 있으면
후보 폐기 전에 중단한다. 본문이나 선행 질문을 읽지 못해도 중단하며, 자동 취소·삭제는 없다.
검사와 실제 배포 사이의 신규 접수는 운영 절차로 통제해야 한다.
지원 여부는 구현 이름 검색 대신 `application/reader_features.py`의 명시적 v1 지원 선언으로
확인한다. 대상 코드를 실행하지 않고 AST의 리터럴만 읽는다. 선언이 없는 과거 버전은
미지원으로 취급하며, 미완료 역할 선택이 없으면 기존대로 롤백할 수 있다.

실모델 호출에는 합성 fixture만 사용했다. 실서비스 고객 데이터 조회·배포된 AWS 리소스
변경은 수행하지 않았다. 배포 템플릿·설정은 읽기 전용으로 확인했고, 로컬에 이미 있는
고객 golden fixture는 기존 회귀 테스트로만 실행했다.

## 측정의 한계와 롤백 의미

- 저장 입력 3,589개 비교는 컴파일 단계에 한정된 근거다. 무작위 표본이 아니며, spec 발생
  33,597건 중 25,190건이 snapshot 충돌로 빠져 snapshot 11개 범위의 결과다. 모델이 spec을
  쓰는 방식의 변화는 별도의 기본 22문항 A/B가 받친다.
- 롤백 검사의 reader 버전은 역할 선택(`via`, `join_path`)만 막는다. `denominator_scope`는
  구버전이 읽되 무시하므로, 롤백하면 비율 분모가 질문 원문 규칙의 예전 의미로 돌아간다.
- 배포 뒤 역할 되묻기의 빈도는 `Knoria` 지표 `RelationshipAsked`(관계를 되물은 실행)와
  `RelationshipChosen`(그중 선택된 응답)으로 본다.

## 검증

- 초기 전체 core 실행: 6,224 통과, 5 실패, 56 건너뜀, 2 예상 실패.
  실패 다섯 건 중 네 건은 실행 도중 바뀐 재시도 설정·검사 선택기·프롬프트 해시의
  이전 기대값이었다. 최신 코드로 관련 검사를 다시 실행해 각각 25개, 9개, 14개가
  통과했다. 나머지 r6 한 건은 아래의 논리적 부모 수정으로 원래 기대값 그대로 통과했다.
- 후속 plan·역할·논리적 부모·필터·시간 창 회귀 756개, 원 r6 사례 1개 통과.
  기본 오라클 생성 검사 118개와 신규 야간 조사 세 검사 통과.
- 명시적 역할을 SQL 실패·review 불확실성·스캔 제한 이후에도 유지하는 경로를 포함해
  추가 172개 통과(기존 예상 실패 2개). 후보 열거 상한의 유일성 오판 회귀도 통과했다.
- 선택→저장 spec 재실행과 대화·권한·기존 질문 경로 검사 179개 통과.
  역할 선택 UI 37개, 형식 오류 진단 12개, 실제 suite 잠금을 포함한 릴리스 검사 46개 통과.
- 마지막 분모 의미 보강은 별도 표적 검사 150개와 분모 검사 38개로 재검증했다.
  독립 재검토에서도 고유 사용자 수 분모 `2/3`, 동등·포함 조건의 `1/3`,
  기준값이 없는 명시적 범위의 거절을 실제 SQL로 확인했다.
- API 생성 타입 일치 검사, 전체 설정 범위의 strict mypy(218개 파일), Ruff·포맷,
  웹·인프라 TypeScript 및 린트 검사 통과.
- 수정 전 HEAD의 reader로 저장 형식 호환성 확인: 44/44 통과.
  이는 저장 데이터를 읽는 호환성 검사이며, 이전 코드의 계산 의미가 새 코드와 같다는
  보장은 아니다.
- 독립 오라클의 200개 사례 규모 조사 및 기간·모집단 비교 세 검사 통과.
- Chromium의 메모리 API 기반 기본 시나리오 4개 통과.
- 웹 전체 실행에서 1,196/1,199 통과. 나머지 세 건은 로그인 후 `/`로 복귀하던 이전
  정책의 기대값이었다. 현재 주소 복원 정책으로 테스트를 갱신한 뒤 관련 29개 통과.
- 운영자 worker·운영 CLI·AWS 호출 검사 218개, 운영 도구 관련 검사 113개,
  CDK 합성·IAM·스케줄 검사 116개 통과.
- 런타임 오류·비용·권한 변경·감사 기록 관련 검사 183개 통과.
- 저장소 없음 계약·테스트 선택기 검사 28개 통과. 해당 영역과 병합/CI 검사도 별도로
  실행했다.
- 관계 표시·잘못된 경로 복구 보완은 인접 query/plan 검사 421개와 원 r6 사례로 검증했다.
  카탈로그 압축 관련 검사 130개, 비교 도구·채점기·권한 축소·롤백 관련 최종 검사
  110개가 통과했다.
- 롤백 기능 버전 선언 보완은 Python 58개, 중립적인 거절 문구는 웹 메시지 15개로 확인했다.
  별도 문항 파일을 받는 채점 도구는 기존 7개 검사와 짧은 표현 18회 결과의 실제 재채점으로 검증했다.
- 일반 A/B 공개 요약은 보관된 원본과 요청 감사본으로 재생성해 일치를 확인했다.
  fixture 밖 사례·미실행 사례·다른 경로 입력은 거절한다. `docs/evals/review-*.json`
  6개를 로컬 고객 식별자 목록으로 검사해 일치 0건을 확인했다.
  최종 Ruff·포맷·diff 검사와 변경된 Python 4개 파일의 mypy도 통과했다.
- 마지막 서버 거절 문구 수정은 위 측정 이후에 반영했다. 측정 JSON의 소스 해시는
  당시 값으로 유지한다. 거절·역할 선택·MCP 검사 80개가 통과했고, 두 거절의 직렬화된
  `Answer.message`가 웹 한국어 문구와 같은지 직접 확인했다. 거절 코드 목록 검사에서
  빠져 있던 `review.relationship_unconfirmed`의 기대값도 맞췄다.
  이미 저장된 답의 메시지는 소급 변경하지 않았다.

### r6 오탐 수정

로컬 고객 golden의 익명 케이스 `a8d76cbc186472fe:31d49e71ca0cb52f`는 논리적 부모와
식별자 의미를 보존하지 못해 잘못 거절한 경우였다. 컴파일러의 필터 전파를 수정하여
기존 행·노트·레이블·기준 테이블 기대값을 모두 그대로 통과한다.
고객 fixture, r6 기대값, corpus 버전은 변경하지 않았다.

### HEAD 대비 저장된 평가 spec 영향 측정

[익명 비교 결과](COMPILE-IMPACT.json)는
[재실행 도구](../scripts/compile_impact.py)로 HEAD와 현재 코드를 각각 고정한 뒤
동일한 원본 spec·snapshot·날짜·질문을 별도 프로세스에서 컴파일한 결과다.
모델과 SQL은 실행하지 않는다.

| HEAD → 현재 | 건수 |
| --- | ---: |
| 컴파일 성공 → 성공, 원문·정규화 SQL 해시 동일 | 3,539 |
| 컴파일 성공 → 역할 되묻기 | 5 |
| 거절 → 거절 | 45 |
| 컴파일 성공 → 최종 거절 | 0 |
| 양쪽 성공했지만 SQL 변경 | 0 |
| 합계 | 3,589 |

새 모호성 5건은 모두 참조 하나에 두 선택지를 제시할 수 있다. 메타데이터만으로
진짜 역할 차이인지 등가 경로인지 입증하지 못한 자동 분류는 `unknown`으로 남겼다.
별도로 원본 질문·지표·열 설명을 [수동 검토한 결과](evals/review-ambiguity-analysis.json),
**동일 질문 하나의 저장 spec 변형
5개**였다. 두 경로는 소유 관계와 상위 개체가 지정한 대표 하위 개체를 역으로 찾는
관계로, 서로 다른 역할이었다. 해당 질문은 소유자를 세므로 HEAD가 고른 소유 관계가
저장된 질문·지표 의미에 맞았다. 기존 오답 5개를 고친 사례가 아니라, 명시적 역할이
없는 저장 spec에 확인 절차가 추가된 사례다. 실제 데이터의 숫자 일치까지 실행 검증한
결론은 아니다.
1,675개 보고서의 spec 발생 33,597건 중, 원본 snapshot 내용이 충돌하거나
매핑되지 않는 자료를 제외했다. 이전 단일 컴파일 집계와 모집단이 다르므로
35건과 5건을 개선율로 비교하지 않는다. 전체 고객 질문에 대한 영향률도 아니다.

```sh
uv run python scripts/compile_impact.py --roots docs/local packages/core/tests/golden \
  --base HEAD --full-out docs/local/compile-impact.full.json \
  --summary-out /tmp/compile-impact-summary.json
```

### 실모델 비율·역할 A/B

[합성 fixture](../scripts/tests/fixtures/review_prompt_ab/cases.jsonl)의 11개 질문을
HEAD와 현재 프롬프트로 각각 3회씩, 총 66회 실행했다. 사용 모델은
`global.anthropic.claude-sonnet-5-5`다. 비용 상한은 5달러였고 기록된 사용량의
저장소 가격표 기준 비용은 약 0.60달러였다.

[결과 요약](evals/review-prompt-ab-summary.json):

- 기본 prompt-ab 형식 검사의 판정은 `OK`.
- [숫자·역할 채점 도구](../scripts/grade_review_prompt.py)로 각 버전의 spec을
  각 버전의 core에서 합성 데이터에 실행한 결과: HEAD 13/33, 현재 33/33.
- 현재 코드는 한국어·영어·일본어 비율 문항, 출발·도착·양 역할 문항을 맞혔고,
  역할이 명시되지 않은 문항은 되묻는다.
- 캐시 읽기·쓰기를 포함한 총 입력 토큰은 740,853 → 787,746으로 6.33% 증가했다.
  출력 토큰은 14,285 → 12,227이었다. 비용 차이를 카탈로그 압축 효과만으로 해석하지 않는다.
- 이는 작은 합성 표본이며 고객 EX나 통계적 품질 보증이 아니다. 채점에서는
  후속 모델·SQL 경로와 의미 검토 모델을 사용하지 않았다. 프롬프트와 각 버전의
  실행 엔진을 함께 비교한 결과이며, 프롬프트만의 개선 효과는 아니다.
  되묻기 문항은 `needs_clarification` 상태를 채점하며 선택지 문구까지 채점하지 않는다.
  재채점에 사용한 양쪽 소스와 합성 fixture의 해시도 요약에 기록했다.

```sh
uv run python scripts/prompt_ab.py --base HEAD \
  --snapshot scripts/tests/fixtures/review_prompt_ab/snapshot.json \
  --cases scripts/tests/fixtures/review_prompt_ab/cases.jsonl \
  --paths intent --runs 3 --limit 11 --max-calls 66 --max-usd 5 --workers 3
uv run python scripts/grade_review_prompt.py --report <생성된-report.json> \
  --out /tmp/review-prompt-graded.json
```

### 짧은 전체 모집단 표현

분모를 풀어 설명하지 않는 [별도 3문항](../scripts/tests/fixtures/review_prompt_ab/short_population_cases.jsonl)을
추가했다. “전체 운행 중 지연 비율”, “What percentage of all flights were delayed?”,
“全運航に占める遅延便の割合”를 각각 3회씩 같은 합성 데이터로 측정했다.
[결과](evals/review-short-population-summary.json)는 HEAD 6/9, 현재 9/9다.
현재 코드는 세 언어 모두 전체 4편 중 지연 1편인 25%를 계산했다.
HEAD는 일본어 3회에서 정의된 값 3개만 분모로 삼아 33.3%를 계산했다.
프롬프트 수정 없이 기존 규칙을 검증한 결과이며 작은 합성 표본이라는 한계는 같다.

완료한 실행은 18회, 저장소 가격표 기준 약 0.10달러다.
앞선 병렬 실행은 동시 호출 예약금이 상한에 걸려 4회 후 중단됐고 판정에서 제외했다.
그 실행의 약 0.14달러까지 포함하면 총 22회, 약 0.25달러다.
비용 상한을 높이지 않고 `workers=1`로 완전한 비교를 다시 실행했다.

```sh
uv run python scripts/prompt_ab.py --base HEAD \
  --snapshot scripts/tests/fixtures/review_prompt_ab/snapshot.json \
  --cases scripts/tests/fixtures/review_prompt_ab/short_population_cases.jsonl \
  --paths intent --runs 3 --limit 3 --max-calls 18 --max-usd 1 --workers 1
uv run python scripts/grade_review_prompt.py --report <생성된-report.json> \
  --cases scripts/tests/fixtures/review_prompt_ab/short_population_cases.jsonl \
  --out /tmp/review-short-population.json
```

### 기본 22문항 비회귀 A/B

기본 합성 fixture의 렌더링 요청을 먼저 비교했다. `intent`의 system과 tool schema만
바뀌었고 다른 네 경로의 요청은 같아서 `intent`만 각 버전 3회씩, 총 132회 호출했다.
[결과 요약](evals/review-general-prompt-ab-summary.json)의 판정은 `OK`다.
양쪽 66회에서 형식 오류·거절·되묻기·컴파일 실패·잘못된 분할·시간 단위 검사 오류는
모두 0건이며, 문항별 새 검사 실패와 선택 테이블 이동도 없었다.

이 검사는 모델이 작성한 spec을 각 버전의 컴파일러로 검사하지만 SQL을 실행하지 않는다.
숫자의 정답률이 아니며, 시간 단위 gold가 없어 해당 항목을 채점하지 못한 실행도
각 버전 57/66회다. 합성 질문 22개를 반복한 결과를 독립된 고객 질문 66개로 해석하지 않는다.
캐시를 포함한 총 입력 토큰은 1,589,097 → 1,673,709, 출력은 21,604 → 22,432였다.
저장소 가격표 기준 비용은 약 1.02달러였다.

```sh
mise exec -- .venv/bin/python scripts/prompt_ab.py --base HEAD --paths intent \
  --runs 3 --limit 22 --max-calls 132 --max-usd 3 --workers 1
uv run python scripts/summarize_prompt_ab.py --report <생성된-report.json> \
  --request-audit docs/evals/review-general-prompt-ab-request-audit.json \
  --out /tmp/review-general-prompt-ab-summary.json
```

두 번째 명령은 보관된 실행의 요약을 다시 만드는 명령이다. 새로 측정한 실행은 그 실행의
요청·소스 해시를 담은 audit를 함께 사용해야 한다.

### 카탈로그와 실제 보안 diff

[카탈로그 크기 결과](evals/review-catalog-size-summary.json)와
[재실행 도구](../scripts/catalog_request_sizes.py)를 추가했다. 로컬 snapshot 8개의
전체 렌더링 요청은 긴 조인 객체 형식 대비 2.76~4.27% 줄었다.
233테이블 snapshot 두 개는 기본 예산을 초과하므로 전송하지 않고 측정만 했다.
크기 추정치와 위의 실제 provider token 사용량은 별도 지표다.

실제 배포 템플릿과 현재 CDK 합성 결과의 보안·전체 diff를 읽기 전용으로 확인했다.
권한 변화는 새 운영자 로그 그룹의 `logs:CreateLogStream`·`logs:PutLogEvents` 허용과,
기존 EventBridge 규칙의 호출 대상을 OperatorWorker로 옮기는 것으로 한정됐다.
새 STS·S3·DynamoDB·Athena·Glue 확대나 API의 OperatorWorker 호출 허용은 없었다.
전체 근거와 설정은 `docs/local/review-validation/security-review.md`에 있으며
**승인 대기** 상태다. 배포용 번들 검증이나 배포를 수행한 결과는 아니다.

전체 mutation 실행, 최종 커밋의 전체 model-smoke, 실제 Cognito 로그인 및 실제 AWS 배포
검증은 수행하지 않았다.
