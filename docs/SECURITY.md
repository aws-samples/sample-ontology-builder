# 보안 모델

Knoria가 무엇을 누구에게 허락하는지, 그것을 어디서 지키는지, 그리고 아직 열어 둔 선택지. 각 항목은 그것을 지키는 코드나 테스트를 가리킨다.

## 사람: 로그인과 역할

- **로그인:** Cognito 사용자 풀이다. 가입은 관리자만 받고, 사용자 이름이나 이메일로 로그인한다.
  - 사용자 풀에는 삭제 보호가 켜져 있다(`packages/infra/src/stacks/app-stack.ts`).
  - API는 Cognito 토큰을 검증한다. `KNORIA_AUTH_MODE=dev`는 명시할 때만 켜지고, 설정이 빠진 배포는 시작하지 않는다(`packages/api/src/knoria_api/settings.py`).
- **프로젝트 역할:** owner, editor, viewer. 라우트마다 필요한 역할을 요구한다(`access.py`).
- **데이터 스코프:** owner가 멤버의 스코프를 정한다. 두 벽이 지킨다.
  1. **SQL 방화벽(`knoria_core/query/firewall.py` `guard_sql`):** 쿼리가 읽는 테이블과 컬럼을 그 사람의 스코프와 대조한다. 모델이 보는 지식도 스코프만큼 좁힌다.
  2. **엔진(`knoria_core/sources/scope_policy.py`):** 테이블 스코프가 있는 사람의 쿼리는 그 테이블만 허락하는 STS 세션 정책으로 가정한 세션에서 돈다. 방화벽에 결함이 있어도 AWS가 스코프 밖 테이블을 거부한다.
     - 컬럼은 엔진이 지키지 못한다. Athena는 파일 전체를 읽기 때문이다. 컬럼 거부는 방화벽만 지킨다.
     - JDBC와 connector 소스는 방화벽만 지킨다. 화면에 그렇게 표시한다.
     - 운영 확인은 `knoria_ops scope-probe`로 한다.

## 고객 계정

- **접근 방식:** 워커만 고객 역할을 가정한다(`sts:AssumeRole`).
  - RoleSessionName은 `text2sql-*` 조건을 따른다.
  - 프로젝트마다 Knoria가 만든 External ID를 쓴다(`athena_glue.external_id`).
  - 신뢰 정책이 External ID를 검사하지 않는 역할은 거부한다. `KNORIA_TRUSTED_ROLES`에 적힌 옛 역할만 예외인데, 그 역할이 섬기는 한 프로젝트에 한해서다.
- **고객 쪽 정책:** Knoria는 고객 쪽 `assume-customer-db-role` 정책을 바꾸지 않는다. 엔진 스코프도 세션 정책으로 좁히기만 한다.
- **삭제:** 프로젝트나 소스를 지우면 Knoria가 만든 것만 지운다. 고객의 웨어하우스나 다른 계정의 리소스는 건드리지 않는다.
  - 삭제 대상은 우리 계정의 `knoria_*` Glue 데이터베이스, 우리 버킷의 프로젝트 접두사(모든 버전과 삭제 마커 포함), 우리 테이블의 항목이다(`project_deletion.py`, `test_erase_boundary.py`).

## 우리 계정의 권한

- **최소 권한:** API, 워커, steward는 각자 역할이 있다.
  - 모든 AWS 호출은 그 호출을 하는 코드 옆에 `RUNS_AS`로 누가 부르는지 적는다.
  - `docs/aws-calls.txt`는 호출마다 IAM 액션과 역할을 적는다.
- **양쪽 검사:**
  - `packages/api/tests/test_aws_calls.py`: 코드의 모든 호출이 목록에 있는지, 목록의 역할이 선언과 같은지 본다. 늦은 import도 잡는다.
  - `packages/infra/test/stacks.test.ts`: 목록의 모든 호출이 합성된 정책에 허락되는지 보고, 반대로 목록이 필요로 하지 않는 권한이 없는지도 본다.
- **엣지:**
  - CloudFront에 web ACL을 붙인다(평판 목록, IP별 요청 상한, 알려진 나쁜 입력, 일반 공격).
  - API 원점은 CloudFront가 붙이는 비밀 헤더 없이는 403이다(`lambda_handler.py`, `docs/RUNBOOK.md`).
  - API 예약 동시성과 스테이지 요청 상한이 있다.
  - 남는 위험: HTTP API에는 web ACL을 붙일 수 없어서, 위조 요청이 스테이지 요청 상한을 실제 사용자와 나눠 쓴다.

## 데이터

- **저장:**
  - DynamoDB: PITR과 삭제 보호가 켜져 있다.
  - 산출물, 데이터 레이크, 문서 버킷: 버전 관리. 문서의 이전 버전은 30일 뒤 만료된다. 사람이 지운 문서는 모든 버전이 곧바로 지워진다.
  - Neptune: 삭제 보호와 7일 백업.
- **모델에 보내는 것:** 고객 데이터(스키마, 표본, 질문)는 Claude 모델에만 보낸다. 다른 공급자나 다른 계열 모델은 사용자 승인이 있어야 한다.
- **로그:** 고객 데이터의 값은 로그에 남기지 않는다(`logs.py`).
- **저장소:**
  - 고객의 이름과 식별자는 커밋하지 않는다. 커밋 훅이 로컬 식별자 목록(`<git common dir>/knoria/identifiers.txt`)과 맞는 줄을 막는다.
  - 이력에는 아직 남아 있다. 이력을 다시 쓸지는 push할 때 사용자가 정한다.

## 빌드와 테스트

- 빌드는 검토된 것만 받는다. 이미지는 digest로, 내려받는 파일은 SHA-256으로, Python 패키지는 해시로 고정한다(`test_supply_chain.py`, 갱신 절차는 RUNBOOK).
- 테스트는 네트워크에 닿지 못한다. 가짜 AWS 자격 증명을 쓰고, 이 머신 밖으로의 연결은 막힌다(루트 `conftest.py`).
- 커밋 훅은 우회하지 않는다.

## 열어 둔 선택지 (사용자 결정)

| 선택지 | 무엇이 달라지나 | 상태 |
|---|---|---|
| 사용자 풀 MFA | 로그인 흐름이 바뀐다 | 선택하지 않음 |
| Lake Formation 세밀 권한 | 컬럼과 행까지 엔진이 지킨다. 고객 쪽 설정이 크다 | 요청하는 고객이 생기면 |
| 추론 프로필 global → apac | 고객 데이터가 리전 안에 머문다. 처리량과 가격이 바뀐다 | **할 수 없음(2026-09-30 확인):** Claude Sonnet 5와 Opus 5.5에는 apac 프로필이 없고, 리전 안 on-demand도 없다(`global.*` 추론 프로필뿐). apac 프로필이 있는 가장 새 Claude는 Sonnet 4다. 그래서 두 모델 모두 global을 쓰고, bedrock IAM도 global이 보내는 모든 리전의 foundation-model을 허락한다. apac 프로필이 나오면 다시 잰다(`aws bedrock list-inference-profiles`) |
| 비용 할당 태그 활성화 | 서비스 비용을 스택별로 나눠 본다 | 권장 |
| Renovate / Dependabot, ECR scan-on-push | 고정값 갱신을 PR로 받고, 이미지를 스캔한다 | 원격 저장소가 생긴 뒤 |
| 이력 다시 쓰기(filter-repo) | 이력에서 고객 식별자를 지운다 | push할 때 사용자 결정 |
