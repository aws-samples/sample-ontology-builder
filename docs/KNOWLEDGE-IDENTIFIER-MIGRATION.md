# 식별자 호환 읽기와 이관

코드 검토는 지식 확장 잔여 묶음 전체를 대상으로 한다. 배포는 순서대로 한다.

1. 호환 읽기 커밋: schema 3·mapping 5를 읽으며 기존 형식만 발행한다.
2. 이관 쓰기 커밋: 새 형식을 후보로 발행하고 비교 후 승격한다.
3. 공통 후보·판단 및 후속 기능 커밋.

첫 번째 코드로 롤백해도 두 번째 코드의 지식과 후보를 읽는다. 첫 번째 코드에서 새 형식의
추가 발행은 거절한다. 계속 편집하려면 두 번째 코드로 복구하거나 검토한 옛 지식 버전으로
활성 포인터를 돌린다. 원래 지식 버전과 그래프, 제안 이력은 지우지 않는다.

## ID와 근거

테이블 ID는 프로젝트·소스·물리 위치별 registry에서 발급한다. 같은 `public.users`라도
소스가 다르면 다른 ID이다. 등록 재시도는 같은 ID를 돌려준다. 물리 이름 변경은 별도
registry 연산이며 ID를 바꾸지 않고 이전 위치를 재사용하지 않는다.

기존 지표·조인·코드 사전의 ID는 보존한다. 재분석에서는 등록된 정의의 ID를 다시 쓰고
새 소스의 정의에는 별도 ID를 발급한다. 정의 본문, 코드 값, 원문 인용과 SQL 문자열을
문자열 치환하지 않는다. 테이블 참조가 있는 모델 필드만 이전한다.

개체의 기본 식별 범위는 테이블과 순서 있는 키이다. 같은 개념과 같은 숫자, 측정된 조인이
있다는 이유로 독립된 키를 합치지 않는다. `ScopeApproval`로 사람이 확인한 대응만 공유한다.
옛 문서의 개체 IRI는 원래 해석의 기록으로 보존하며 다른 소스의 새 개체로 자동 재지정하지
않는다. 영향을 받는 원문은 inventory에 기록하고 새 범위의 연결이 필요하면 재분석한다.

## 운영 도구

아래 도구는 운영 API의 환경과 운영 배포 커밋을 확인한다. `preview`는 운영 데이터를 읽고
로컬 파일만 쓴다. 미리보기 ID는 예약되지 않았으므로 이후 `prepare`가 돌려준 실제 manifest를
비교와 승격에 사용한다. 출력은 고객 정보를 담을 수 있으므로 `docs/local/`처럼 추적하지 않는
위치에 둔다.

```sh
env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/identifier_migrate.py \
  preview PROJECT --by OPERATOR --out docs/local/identifiers/preview.json

env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/identifier_migrate.py \
  prepare PROJECT --by OPERATOR --out docs/local/identifiers/candidate.json

env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/identifier_migrate.py \
  verify PROJECT --by OPERATOR --manifest MANIFEST \
  --cases docs/local/identifiers/cases.json --max-scan-bytes 10737418240 \
  --out docs/local/identifiers/comparison.json

env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/identifier_migrate.py \
  promote PROJECT --by OPERATOR --manifest MANIFEST --verification VERIFICATION_KEY \
  --reason '대응표와 비교 결과 확인' --out docs/local/identifiers/promoted.json
```

비교 사례는 `BenchmarkCase` 배열이다. 사례마다 SQL 또는 QuerySpec 하나를 지정한다.
테이블 힌트는 실행 소스를 고르는 데 사용하며, 비교 범위는 실제 SQL·계획이 읽는 테이블에서
계산한다. 단순히 `tables` 목록에 이름을 추가해서 검증 범위를 늘릴 수 없다.

```json
[
  {
    "id": "customer-count",
    "title": "고객 수",
    "spec": {
      "answerable": true,
      "measures": [
        {"table": "public.users", "aggregation": "count_distinct", "column": "id", "label": "고객 수"}
      ]
    },
    "tables": ["public.users"],
    "as_of": "2026-10-14"
  }
]
```

각 사례는 기준→후보→기준 순서로 읽어 비교 중 데이터 변화를 식별한다. 잘린 결과, 오류,
예상하지 않은 차이, 읽지 않은 테이블이 남으면 승격을 거절한다. 식별자 문자열의 선행 0과
큰 정수의 차이를 없애지 않는다. 의도한 결과 변화는 기대 digest와 이유를 사례에 명시한다.

승격은 확인한 manifest와 비교 파일에 묶인다. 활성 지식·출처 revision·참조 inventory가
바뀌거나 비교 유효기간이 끝나면 다시 준비 또는 비교해야 한다. 일반 버전 승격과 `force`로
이관 검사를 우회할 수 없다. 운영 6개 프로젝트의 실제 승격은 결과를 제시하고 사용자 확인을
받은 뒤 진행한다.

## 검증

새 candidate fixture를 이전 읽기 커밋으로 여는 `rollback_check` 항목을 추가했다.
registry 등록·소스 격리·잠금 소유권·조건부 저장은 메모리와 DynamoDB 어댑터에서 확인한다.
재분석 ID 유지, 다른 소스의 동일 물리 이름, 후보 멱등성, 비교 범위와 승격 차단,
원문 문자열 보존을 회귀 검사한다. 이 코드 작업에서 운영 승격은 실행하지 않는다.

## 검토 후 추가한 준비·롤백 조건

첫 운영 `prepare`가 schema 3 후보 기록을 만든 뒤에는 `rollback_to.py`가 `d2f9d7a3`으로의
롤백을 차단한다. 그 릴리스는 새 후보를 읽지 못한다. 후보를 버린다고 reader 배포 전 단계로
돌아갈 수 있다고 가정하지 말고, 최소 호환 reader를 롤백 대상으로 유지한다.

진행 중인 소스 분석은 inventory blocker다. 소스 분석 시작은 실행 잠금과 source revision을
함께 갱신하므로, 검증 후 새 분석이 시작되면 활성 포인터 전환이 거절된다. 승격 전에 이 fence를
지원하는 writer가 운영에 있어야 한다. 기존 분석은 완료시킨 뒤 이관을 다시 검증한다.

폐기한 후보의 manifest는 이력으로 남고, 같은 입력의 재시도는 새 시도 notice를 포함한 manifest와
후보로 분리된다. 한 시도는 후보 버전 번호를 먼저 예약한다. lease 또는 산출물 저장이 중단돼도
그 번호에서 준비를 복구하며 후보를 두 개 만들지 않는다. 준비가 끝나지 않은 예약은 검증·승격할 수 없다.
번호를 실제로 차지하기 전에 일반 발행이 선점한 경우는 예외다. 그 후보와 파일을 그대로 보존하고,
lease 안에서 이관 예약을 새 번호로 옮긴다. 재시도 시 origin과 기준 버전을 확인하므로 다른 후보를
이관 결과로 반환하지 않는다.

준비 완료에는 스냅샷·ontology·mapping뿐 아니라 `ontop-metadata.json`과 명시적인
`mapping-format.json`도 필요하다. 메타데이터와 형식은 후보 스냅샷과 대조한다.
누락된 파일은 준비 재시도로 복구하며, 비교 이후 누락돼도 일반·이관 승격 모두 거절한다.
검증된 후보의 파일을 복구한 경우 이전 비교 확인을 지우므로 다시 비교해야 한다.

재분석은 살아 있는 테이블의 과거 별칭과 승인된 개체 범위를 유지한다. 이미 scoped 형식인
프로젝트에서도 이관 origin의 후보를 일반 승격이나 force로 우회해 활성화할 수 없다.
숫자 비교는 고정 decimal 정밀도로 반올림하지 않는 계수·지수 표현을 사용한다.
