# 배포 단계 나누기 (dev / prod): 제안

**상태: 결정됨(2026-09-30): 한 단계로 간다(선택지 C). 이 설계는 필요해질 때를 위해 남긴다.**
- 그동안 배포 뒤 연습은 스크래치 프로젝트로 한다. 합성 데이터만 쓰고, 끝나면 지우고 `leftovers` 0을 확인한다.
- dev가 없으니 그것이 운영 안의 시험 환경이다. 매번 뒷정리를 한다.

아래 사실은 코드에서 읽은 것이고, 비용은 정가 추정이다(Pricing API로 확인하지 않음).

## 지금

- 스택 id가 리터럴이다: `Knoria-Edge`(us-east-1), `Knoria-Data`, `Knoria-Graph`, `Knoria-Ontop`(선택), `Knoria-App` (`packages/infra/src/main.ts`). 단계 파라미터는 없다.
- 스크립트가 스택을 이름으로 찾는다: `knoria_ops`의 `deployed_function`·`deployed_log_group`, `deploy_env_check`, `deployed_commit`, `data_diff_check`, `gold_derive`.
- 배포 표시는 하나뿐이다: `deployed-app` 태그 하나, `cdk-outputs.json` 하나.
- 대부분의 리소스는 물리 이름이 없어(DynamoDB, S3, Lambda, Step Functions, 비밀, Neptune, VPC) 두 번째 단계와 부딪히지 않는다.

## 같은 계정·리전에 두 번째 단계를 두면 부딪히는 것

1. **이름이 고정된 리소스 4개:** Cognito 도메인 `knoria-login-${account}`, Athena 작업 그룹 `knoria`(settings의 기본값도), AgentCore `runtimeName: knoria_steward`와 `knoria_answerer`.
2. **`text2sql-api-role`을 이름으로 가져온다**(`Role.fromRoleName`, mutable). 두 단계의 정책이 한 역할에 쌓인다.
   - 고객은 이 역할을 **이름으로** 신뢰한다: 세션 이름 `text2sql-*`, External ID `knoria-<project>`. 둘 다 단계가 없다.
3. **Glue `knoria_*`:** IAM 허락이 다른 단계의 데이터베이스까지 덮는다. `leftovers`도 계정의 모든 `knoria_*`를 나열해, 한 단계가 다른 단계의 잔여물을 본다.
4. **CloudWatch `Knoria` 네임스페이스:** 차원이 Engine뿐이라 두 단계의 비용 지표가 섞인다.
5. **계정 단위로 나눠 쓰는 것:**
   - Bedrock 할당량: dev의 EX·prompt-ab가 prod의 TPM을 쓴다.
   - Lambda 동시성: 단계마다 예약 50, 계정 기본 1000.
   - CDK 부트스트랩: 두 리전.

## 한 단계의 고정 월 비용 (추정)

| 항목 | 월 |
|---|---|
| Neptune Serverless 최소 1 NCU(0으로 줄지 않음) | 약 $120–140 |
| Ontop Fargate 작업(1 vCPU, 4GB, 1개) | 약 $50–55 |
| Ontop 인터페이스 엔드포인트(ECR 2, Logs, AZ마다) | 약 $40–60 |
| WAF ACL과 규칙 | 약 $10 |
| 비밀, Cognito, dev 규모의 DynamoDB·S3 | 몇 달러 |
| **합계** | **약 $230–280 (dev에 Ontop이 없으면 약 $140–160)** |

모델 호출은 따로다. 같은 계정이면 할당량도 나눠 쓴다.

## 선택지

| | A. 같은 계정, 단계 접두사 | B. dev 계정을 따로 | C. 나누지 않음(지금) |
|---|---|---|---|
| 격리 | 약함: IAM이 한 계정이라 dev 배포 실수가 prod에 닿을 수 있다 | **강함:** 계정 경계, Bedrock 할당량도 따로 | 없음 |
| 코드 변경 | **큼**(아래) | **작음**(아래) | 없음 |
| 월 비용 | +$140–280 | +$140–280 (계정 자체는 무료) | $0 |

- **A의 변경:**
  - 단계 context에 따라 스택 id를 `Knoria-<Stage>-*`로 둔다.
  - 고정 이름 3개에 단계를 붙인다.
  - 단계별 역할 `text2sql-api-role-dev`를 만든다. 고객은 이 역할을 신뢰하지 않는다.
  - Glue 접두사를 `knoria_dev_*`로 하고 IAM, leftovers, csv_workgroup 기본값을 맞춘다.
  - 지표에 Stage 차원을 더한다.
  - 스크립트의 스택 이름, 배포 태그, cdk-outputs를 단계마다 둔다.
  - **역할과 Glue 접두사를 먼저 바꾼다.**
- **B의 변경:**
  - 단계 context는 태그와 이름 표시에만 쓴다.
  - dev는 RemovalPolicy DESTROY로 두고, 삭제 보호를 끄고, 백업을 짧게 한다.
  - 스크립트가 프로필과 단계를 받는다.
  - Cognito 접두사는 이미 계정을 포함한다.

두 선택지 모두 **제거와 보호 정책을 단계마다 둔다:** RETAIN과 삭제 보호는 prod에만.

## 사용자 결정

1. 두 번째 계정(Organizations와 청구, 누가 접근하나)인가, 같은 계정인가.
2. dev의 월 $140–280. dev에 Ontop을 넣나.
3. **dev는 고객 웨어하우스에 연결하지 않고 고객 데이터를 두지 않는다**(합성 CSV와 우리 Glue 표본만). 제안하는 기본값이다. dev 역할은 어느 고객 신뢰에도 없으니, 막는 것도 자연스럽다.
4. 나중에 prod를 누가 배포하나: CI(OIDC)인가, 로컬 mise인가.

**권고:** 계정을 만들 수 있으면 **B**다. 코드 변경이 가장 작고 격리가 가장 강하다. 안 되면 A로 하되, 역할과 Glue 접두사부터 바꾼다.
