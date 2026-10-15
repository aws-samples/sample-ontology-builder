# 범위를 고정한 전수 이관 검증과 참조 판단

검증 계약은 그대로다. 모든 테이블에서 기준 → 후보 → 기준을 실제 실행하며,
하나라도 실행되지 않거나 새로운 읽기 오류·스키마 차이·행 수 차이가 있으면 통과하지 않는다.
아래의 엄격한 기존 실패 보존 규칙을 만족하는 테이블은 별도로 표시해 통과시킨다.
지표의 값 비교는 기존 SQL/QuerySpec 검증 경로에 남긴다.

## 테이블별 계획

```sh
env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/identifier_migrate.py \
  scan-plan PROJECT --by OPERATOR --out docs/local/identifiers/PROJECT-scan-plan.json
```

캡처한 카탈로그는 허용된 테이블 이름 확인에만 쓴다. 현재 Glue의 StorageDescriptor·컬럼·
파티션 구조와 S3 inventory로 테이블별 입력 바이트 수와 파티션을 먼저 기록한다.
전체 descriptor와 실행 카탈로그의 digest도 계획에 넣어 위치·SerDe·형식이 달라지면
같은 크기여도 거절한다. 현재 물리 입력을 확인할 수 있는 `AwsDataCatalog`만 지원한다.
소스에 지정한 다른 Athena 카탈로그·S3 Tables는 기본 Glue로 대신 계산하지 않고 거절한다.
실행 워커도 같은 소스의 현재 실행 카탈로그를 질의 직전에 확인한다.
메타데이터가 크면 워커가 전체 응답을 gzip으로 압축해 전송한다. CLI는 크기와 checksum을
검사하고 원래 내용으로 복원한 뒤 동일한 descriptor·테이블·입력 크기 검사를 수행한다.
파티션이나 컬럼을 생략하지 않는다. 압축 후에도 응답 한도를 넘으면 계획을 거절한다.
SQL이나 모델을 실행하지 않는다.

- 날짜 파티션은 구분자 유무와 관계없이 달력 순서로 비교한 최신 값의 물리 파티션 하나를 선택하고 모든 파티션 키를 고정한다.
- 날짜가 없는 분류 파티션은 파일이 있는 작은 파티션 하나를 선택하고
  `partition_selection: representative`로 명시한다. 이를 최신 날짜라고 부르지 않는다.
- 비파티션 테이블은 전체 파일 크기를 입력 상한으로 사용한다.
- 읽을 수 없거나 크기를 확정하지 못한 입력, 지원하지 않는 형식, 5GB를 넘는 단일 입력은
  `blocked`에 남는다. 일부 테이블만으로 전수 검증을 통과시키지 않는다.

`LIMIT 1`은 반환 행 수의 제한이며 파일 스캔량의 상한이 아니다. 질의당 최소 과금액을
실제 스캔 비용의 상한으로 사용하지 않는다. 284개 테이블이면 최대 실행 수는 284가 아니라
기준·후보·기준을 합친 852회다.

## 실행

검증 코드를 먼저 배포한다. CLI는 배포된 코드의 `BOUNDED_TABLE_PROBES`를 확인한다.
계획을 검토한 뒤 다음처럼 실행한다.

```sh
env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/identifier_migrate.py \
  verify PROJECT --by OPERATOR --manifest MANIFEST \
  --scan-plan docs/local/identifiers/PROJECT-scan-plan.json \
  --budget-file docs/local/identifiers/verification-budget.json \
  --max-scan-bytes 50000000000 --workers 4 \
  --out docs/local/identifiers/PROJECT-verification.json
```

여러 프로젝트에 **같은 budget-file**을 사용한다. 이미 사용한 스캔량이 있으면 파일을
처음 만들 때 `--initial-spent-bytes N`으로 이월한다. 기존 파일의 사용량은 다음 호출에서
초기화하지 않는다. 작업이 중단돼 과금이 불명확하면 같은 예산으로 자동 재시도하지 않는다.
실제 질의 요청 직전에 pending을 기록하고, 종료가 확인되면 사용량을 즉시 저장한다.
workers 범위 오류 등 실행 전 실패는 예약을 남기지 않는다. 종료가 확인된 SQL 실패와
후속 예약 거절은 실제 사용량만 차감한다. 응답 유실·종료 미확인·프로세스 중단 때는
pending을 남기므로 실행 내역을 확인해 정산해야 한다. 과금이 불명확하면 현재 실행의
예약 정산과 대기 작업 중단을 같은 잠금에서 처리하여 새 질의가 시작되지 않게 한다. 보고서 저장 실패도 이미 기록한
사용량을 초기화하지 않는다. 성공한 질의도 Athena의 스캔 통계가 없으면 확정된 0으로
처리하지 않는다. 성공·실패 모두 이전 워커가 확정 여부를 보내지 않으면 과금 불명으로
취급하고 검증을 중단한다. 명시적인 0바이트 통계는 확정 사용량으로 인정한다.

입력 inventory를 실행 전에 다시 읽어 계획과 대조한다. 바뀌었거나 만료된 계획은 실행하지
않는다. 각 버전의 테이블 ID를 독립적으로 물리 위치에 풀어 계획의 소스·DB·테이블과 대조하고,
`SELECT * ... LIMIT 1`을 실행한다. 파티션 조건을 생략하거나 원래 SQL로 덮어쓸 수 없다.

결과는 **컬럼 이름·순서·타입과 행 수**를 비교한다. LIMIT 1의 임의 행 값은 비교하지 않는다.
2행 이상을 돌려주거나 잘린 결과는 성공으로 보지 않는다. 스키마 차이를 expected_change로
면제할 수도 없다.

테이블별 작업을 최대 8개까지 병렬 실행할 수 있다. 입력 파일 합계는 시작에 필요한 최소
예약 조건이며 Athena의 측정 바이트와 정확히 같은 값이라고 가정하지 않는다. 질의당 5GB와
남은 전체 예산 안에서 여유분까지 예약하고, 종료 후 실제 사용량을 반영한다.
동시에 예약한 합계와 이미 쓴 양이 전체 한도를 넘지 않는다. 프로젝트 사이에서는
예산 파일 잠금을 공유하며 프로젝트별 검증을 직렬화한다. 실행 중 바이트 cutoff는 보조 수단이다.

현재 Glue 조회와 질의별 예산 기록을 지원하는 `BOUNDED_TABLE_PROBES = 6` 코드가 배포돼야 CLI가 실행된다.
파일 합계보다 스캔량이 조금 큰 것과 실제 질의/전체 예산 초과를 구분한다.

## 기존 실패 보존

고객사 원본 설정을 검증 도구가 변경하지 않는다. 범위를 고정한 테이블 probe에서만
활성 → 후보 → 활성 재확인 세 번 모두 같은 오류이면 `preserved_failure`로 기록한다.
정상 행·스키마 비교 성공인 `equal`과 구별하고 CLI의 `preserved_failures`에도 따로 표시한다.
각 읽기의 버전, 오류 코드·컬럼·원인과 원문 메시지를 증명에 남긴다.

현재 인정하는 오류는 실제 확인한 `HIVE_BAD_DATA`의 ORC 컬럼 타입 충돌이다.
오류 코드와 컬럼 외에 SQL/ORC 타입 및 속성으로 이루어진 원인도 같아야 한다.
같은 파티션에서 먼저 읽은 파일이 달라질 수 있으므로 파일 경로는 비교에서 제외하되
원문 증거에 보존한다. 알 수 없는 오류 문구는 추측해 동일하다고 처리하지 않는다.

후보에서만 실패하거나, 성공/실패가 섞이거나, 코드·컬럼·원인이 다르거나,
활성 재확인 결과가 바뀌면 실패다. 일시 장애·권한 문제·시간 초과·과금 불명·상한 초과는
기존 실패 보존으로 통과시키지 않는다. 실패한 읽기도 사용량이 확정돼야 하며 실제 사용량을
모두 장부에 남긴다. SQL/QuerySpec 벤치마크에는 이 예외를 적용하지 않는다.

기존 실패 보존을 담는 증명은 format=2다. 일반 비교는 format=1을 그대로 사용한다.
이전 릴리스는 format=2 증명을 거절하므로 새 기준을 모르는 코드로 승격할 수 없다.
지식 스냅샷 형식은 바꾸지 않는다. 롤백 검사는 기존 지식 읽기와 새 증명의 거절을 모두 확인한다.
증명 만료 시간은 여전히 1시간이며, 과거 실패 보고서를 새 성공 증명으로 바꾸지 않는다.

검증 직후 프로젝트별로 승격하는 실행은 별도 운영 승인 대상이다. 승인한 프로젝트 순서대로,
매 프로젝트의 새 검증이 통과한 직후 정확한 manifest와 verification key를 지정해 승격한다.
검증 또는 승격 하나라도 실패하면 다음 프로젝트를 시작하지 않는다.
예산 증액도 기존 used_bytes·이력·pending 상태를 보존한 별도 승인 작업이다.

이관 승격도 일반 발행과 같은 `after_publish`를 실행한다. 활성 버전과 이관 상태를
저장하고 lease를 해제한 뒤 그래프 적재를 요청하며, 프로젝트가 다국어이면 번역도 시작한다.
후속 작업은 비동기로 시작하므로 호출 성공이 그래프 적재 완료를 뜻하지는 않는다.
호출이 실패한 뒤 같은 승격을 재시도하면 이미 활성인 버전의 후속 작업을 다시 요청한다.
활성 포인터를 다시 바꾸거나 승격 이력을 중복 추가하지 않는다. 거절된 승격에서는
그래프 적재와 번역을 시작하지 않는다.


## 참조 판단

```sh
env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/identifier_migrate.py \
  references PROJECT --version CANDIDATE --by OPERATOR \
  --out docs/local/identifiers/PROJECT-references.json
```

기본 목록은 같은 전제로 이미 검토한 항목을 제외한다. `--include-reviewed`를 붙이면 과거
판단도 함께 볼 수 있다. 각 항목은 참조 키, 가능한 대상·순서·타입·scope에서 계산한 basis,
기존 판단의 revision을 제공한다.

판단 파일은 다음 구조의 배열이다. table에는 해당 후보의 내부 테이블 ID를 사용한다.

```json
[
  {
    "expected_revision": 0,
    "review": {
      "concept": "customer",
      "table": "table_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "source_id": "SOURCE",
      "columns": ["customer_id"],
      "basis": "검토 목록의 64자리 basis",
      "outcome": "unlinked",
      "scope": "",
      "by": "OPERATOR",
      "reason": "확인한 근거로는 유일한 대상 발급 주체를 정할 수 없어 미연결로 유지",
      "at": "2026-10-15T00:00:00Z"
    }
  }
]
```

연결을 선택하면 `outcome: linked`와 목록에 있는 대상 scope, 정확한 참조 키 순서를 지정한다.
근거 없는 scope나 바뀐 basis는 거절한다. 실행한 OPERATOR와 저장 시각은 서버 측 CLI가 기록한다.

```sh
env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/identifier_migrate.py \
  decide-references PROJECT --version CANDIDATE --by OPERATOR \
  --decisions docs/local/identifiers/PROJECT-decisions.json \
  --out docs/local/identifiers/PROJECT-recorded-decisions.json
```

이 명령도 `REFERENCE_REVIEW_FORMAT`을 지원하는 코드가 배포된 뒤에만 쓸 수 있다.
현재 판단과 변경 이력, source revision 증가는 한 트랜잭션이다. revision이 다른 갱신은
거절하며, 부분 저장 후 같은 파일의 재시도는 이미 같은 내용으로 기록된 항목을 재사용한다.
새 판단은 기존 이관 검증의 기준 revision을 무효화한다.

판단 저장 자체는 활성 지식을 바꾸지 않는다. 이후 새 이관 후보나 재분석에 반영한다.
미연결 판단은 후보·키 조건이 같으면 재사용하고, 여전히 모호한데 대상 집합이 달라졌으면
다시 검토 대상으로 표시한다. 이미 적용한 연결은 기존 identity_scopes의 명시적 승인처럼
유지하며, 새로운 판단이 그 승인을 변경한다.

스냅샷의 reference_reviews는 판단의 영수증이다. 실제 연결은 기존 identity_scopes에
저장하고, 미연결은 원래 모호해서 제외된 매핑을 유지한다. 빈 영수증은 직렬화하지 않는다.
이전 리더는 새 영수증을 이해하지 못하더라도 보존하며 실제 매핑은 기존 필드로 읽는다.
롤백한 코드가 새 판단 기능까지 제공하는 것은 아니다.

고객별 샘플·판단 파일·실행 기록은 원래 체크아웃의 docs/local/에 보관하며 커밋하지 않는다.
운영 승격, 문서 재분석은 계속 별도 확인 단계다.
