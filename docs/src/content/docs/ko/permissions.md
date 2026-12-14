---
title: "필요 권한"
description: "CloudShell에서 Knoria를 배포하는 데 필요한 IAM 권한과 서비스 할당량, 그리고 스택이 만드는 역할"
---

## 개요

이 페이지는 Knoria를 배포하는 데 필요한 AWS 권한을 정리합니다. 배포에는 보안 주체(권한을 받아 AWS 작업을 수행하는 사람이나 역할) 셋이 차례로 참여합니다. 스크립트를 실행하는 사람, 빌드가 쓰는 CodeBuild 역할, CDK 부트스트랩 역할입니다. 아래에서는 각 보안 주체가 할 수 있는 일, 사전 점검(배포 전에 계정을 점검하는 스크립트)이 그 권한을 확인하는 방법, 배포 뒤에 제품이 동작할 때 쓰도록 스택이 만드는 역할, 미리 요청해야 하는 서비스 할당량을 차례로 설명합니다. 배포 단계는 [빠른 배포 가이드](./deployment.md)에 있습니다. 프로젝트 안에서 사람이 갖는 역할(소유자, 편집자, 보기 전용)은 IAM 권한이 아니며, [보안](./security.md)에서 설명합니다.

```
스크립트를 실행하는 사람  → CloudFormation →   CodeBuild 역할          → cdk deploy →   CDK 부트스트랩 역할
deploy-user-policy.json                        codebuild-policy.json                    cdk-hnb659fds-*
```

| 보안 주체 | 정책 | 하는 일 |
|---|---|---|
| `deploy.sh`, `destroy.sh` 또는 `preflight.sh`를 실행하는 사람 | `docs/deployment/iam/deploy-user-policy.json` 또는 관리자 권한 | 소스를 업로드하고, CodeBuild 스택을 만들고, 빌드를 시작해 추적하고, 사전 점검을 실행합니다 |
| CodeBuild 역할(빌드가 쓰는 IAM 역할) | `docs/deployment/iam/codebuild-policy.json`. 같은 내용이 CodeBuild 스택의 템플릿 `deploy-codebuild.yml`과 `destroy-codebuild.yml`에 인라인 정책으로 들어 있습니다 | 배포 빌드에서는 CDK 부트스트랩과 워커 역할 만들기(각각 없을 때만), 모델 스모크 점검, `cdk deploy --all`, 첫 로그인 계정 만들기를 합니다. 삭제 빌드에서는 스택과, 스택을 삭제해도 남는 리소스를 삭제합니다 |
| CDK 부트스트랩 역할(`cdk-hnb659fds-*`) | `cdk bootstrap`이 만듭니다 | `cdk deploy`가 이 가운데 배포 역할을 수임(assume)해 실행되고, CloudFormation이 실행 역할로 스택의 리소스를 만듭니다 |

:::caution
스크립트를 실행하는 사람에게 주는 정책은 좁아 보이지만, 이 정책이 있으면 CodeBuild 역할을 만들고 그 역할로 빌드를 실행할 수 있습니다. 따라서 이 정책을 가진 사람은 `codebuild-policy.json`이 허용하는 범위까지 계정을 바꿀 수 있고, 그 이상도 할 수 있습니다. 이 정책은 `knoria-*-codebuild-*`라는 이름의 역할에 어떤 인라인 정책을 넣는지는 제한하지 않기 때문입니다. 이 점을 알고 부여하세요.
:::

---

## 스크립트를 실행하는 사람

스크립트를 실행하는 사람에게는 아래 표의 정책이 필요합니다. `<ACCOUNT_ID>`를 대상 계정의 ID로 바꾼 뒤, CloudShell을 여는 IAM 사용자나 역할에 `docs/deployment/iam/deploy-user-policy.json`을 연결합니다. 표의 각 행은 이 정책의 정책 문(Statement)입니다. 마지막 세 정책 문을 제외하면, 허용하는 리소스가 Knoria가 쓰는 이름으로 한정되어 있습니다.

| 정책 문 | 작업 | 리소스 | 용도 |
|---|---|---|---|
| `CodeBuildStacks` | CloudFormation: 스택 생성, 업데이트, 삭제, 조회, 그리고 변경 세트 | 스택 `knoria-*-codebuild-*` | 배포용 또는 삭제용 CodeBuild 스택 |
| `ReadKnoriaStacks` | `cloudformation:DescribeStacks`, `cloudformation:ListStackResources` | 스택 `Knoria-*` | 설치의 상태와 출력 읽기 |
| `CodeBuildProjects` | CodeBuild: 프로젝트 생성, 업데이트, 삭제, 읽기, 그리고 빌드 시작, 중지, 읽기 | 프로젝트 `knoria-*-codebuild-*` | 빌드 시작과 추적 |
| `CodeBuildRoles`, `PassCodeBuildRoles` | IAM: 역할 생성, 태그 지정, 읽기, 삭제, 인라인 정책 넣기와 삭제, 그리고 `codebuild.amazonaws.com`에만 넘길 수 있는 `iam:PassRole` | 역할 `knoria-*-codebuild-*` | 스택이 만드는 CodeBuild 역할 |
| `DeployBucket` | S3: 버킷 생성과 삭제, 퍼블릭 액세스 차단, 객체와 버전의 나열, 넣기, 가져오기, 삭제 | `knoria-deploy-src-<ACCOUNT_ID>-*` | 소스 zip, 설정 파일, 삭제 스크립트 |
| `BuildLogs` | Logs: 이벤트와 스트림 읽기, 보존 기간 설정, 로그 그룹 삭제 | `/aws/codebuild/knoria-*-codebuild-*` | 실패한 빌드의 로그 보여 주기, 로그 보존 기간을 30일로 설정하기 |
| `InitialUser` | `cognito-idp:AdminGetUser`, `cognito-idp:AdminCreateUser` | 계정의 사용자 풀 | 첫 로그인 계정. 지금은 빌드가 이 계정을 만들지만, 사전 점검은 스크립트를 실행하는 사람에게도 이 두 작업의 권한이 있는지 여전히 점검합니다 |
| `PreflightReads` | `iam:SimulatePrincipalPolicy`, `iam:GetRole`, Service Quotas 읽기, `lambda:GetAccountSettings`, `bedrock:GetInferenceProfile`, SSM 파라미터 읽기, `ec2:DescribeRegions`, `rds:DescribeOrderableDBInstanceOptions`, `athena:GetWorkGroup`, `cognito-idp:DescribeUserPoolDomain`, `logs:DescribeLogGroups` | `*` | 사전 점검이 계정을 읽는 호출 |
| `PreflightModelCalls` | `bedrock:InvokeModel` | Claude 모델과 추론 프로파일, Nova 임베딩 모델 | 사전 점검의 모델 호출 네 번 |

:::note
사전 점검이 스크립트를 실행하는 사람의 권한으로 시뮬레이션하는 작업은 모두 이 정책에 들어 있습니다. 다만 스크립트는 정책 파일에 없는 다음 호출도 합니다.

- 스택 이름 없이 호출하는 `cloudformation describe-stacks`. 리전의 설치를 찾는 데 씁니다. 정책은 Knoria의 스택 이름을 지정한 `DescribeStacks`만 허용합니다.
- 워커 역할에 대한 `iam list-role-tags`. 설치 ID가 속한 리전을 찾는 데 씁니다. 거절되면 스크립트는 대신 설치의 엣지 스택 태그를 읽습니다.
- `cloudformation describe-stack-resources`. 배포된 설치의 검색 백엔드를 읽는 데 씁니다(`deploy.sh`). 거절되면 `s3vectors`가 미리 선택됩니다.
- 검색 백엔드로 `lancedb`를 고를 때: `ec2 describe-availability-zones`, 그리고 시험용 디렉터리 버킷의 생성과 삭제.
- `--source`로 준 S3 객체가 배포 버킷 밖에 있을 때, 그 객체 읽기.

스크립트가 이 가운데 하나에서 멈추면 그 호출을 추가로 허용하거나 관리자 권한으로 스크립트를 실행하세요.
:::

---

## CodeBuild 역할

CodeBuild 역할은 배포 빌드와 삭제 빌드가 AWS 작업을 수행할 때 쓰는 IAM 역할입니다. CodeBuild 스택(`deploy.sh`와 `destroy.sh`가 빌드를 위해 만드는 CloudFormation 스택)이 이 역할을 만듭니다. 두 스크립트는 빌드가 끝나면 각자의 CodeBuild 스택을 삭제하므로, 이 역할도 그때 스택과 함께 삭제됩니다. 이 역할의 인라인 정책에는 다음 정책 문이 있습니다.

| 정책 문 | 작업 | 용도 |
|---|---|---|
| `CloudFormationAndBootstrap` | `cloudformation:*`, SSM 파라미터(읽기, 쓰기, 삭제, 태그 지정), `tag:GetResources` | 스택 배포와 삭제, 부트스트랩 버전 읽기, 엣지 스택의 값을 다른 리전에서 참조하기, 삭제된 스택이 남긴 리소스 찾기 |
| `AssumeCdkBootstrapRoles` | 역할 `cdk-hnb659fds-*`에 대한 `sts:AssumeRole` | `cdk deploy` |
| `ComputeAndStorage` | `lambda:*`, `s3:*`, `s3vectors:*`, `s3express:*`, `aoss:*`, `dynamodb:*`, `sqs:*`, `sns:*`, `states:*`, `events:*`, `logs:*`, `cloudwatch:*`, `secretsmanager:*`, `athena:*`, `glue:*`, `ecs:*`, `servicediscovery:*`, `route53:*` | 함수, 큐, 토픽, 상태 머신, 규칙, 로그, 경보. 버킷과 테이블. 각 백엔드의 검색 인덱스. Athena 워크그룹과 Glue 데이터베이스. Ontop의 서비스와 프라이빗 DNS |
| `Encryption` | KMS: 키 조회, 별칭 나열, 권한 부여 생성, 암호화, 복호화, 데이터 키 생성 | 키 사용. 이 정책 문에는 키를 만들거나 삭제하는 작업이 없습니다 |
| `ContainerImages` | `ecr:*`, `ecr-public:GetAuthorizationToken`, `sts:GetServiceBearerToken` | 빌드한 이미지 올리기, 퍼블릭 베이스 이미지 받기 |
| `GraphNetwork` | `ec2:Describe*`, 그리고 VPC, 서브넷, 경로, 보안 그룹, 네트워크 인터페이스, VPC 엔드포인트, 태그의 생성, 변경, 삭제 | 그래프와 Ontop이 들어가는 격리된 VPC |
| `Graph` | `rds:*`, `neptune-db:*` | Neptune Serverless 클러스터 |
| `Models` | Claude 모델과 추론 프로파일, Nova 임베딩 모델에 대한 `bedrock:InvokeModel`, `bedrock:InvokeModelWithResponseStream`, `bedrock:GetInferenceProfile`, `bedrock:GetFoundationModel` | 모델 스모크 점검 |
| `AgentRuntimes` | `bedrock-agentcore:*` | steward, evaluator, answerer 런타임 |
| `WebAndSignIn` | `cloudfront:*`, `wafv2:*`, `apigateway:*`, `execute-api:*`, `cognito-idp:*` | 웹 앱의 CloudFront 배포(distribution), 웹 ACL, HTTP API, 사용자 풀, 첫 로그인 계정 |
| `KnoriaAndBootstrapRoles` | 역할 `cdk-hnb659fds-*`와 `Knoria-*`에 대한 IAM 역할 작업(생성, 삭제, 태그 지정, 업데이트, 정책 연결과 분리, 인라인 정책 넣기와 삭제, `iam:PassRole`) | 워커 역할, 스택의 역할, 부트스트랩 역할 |
| `ServiceLinkedRoles` | `aws-service-role/*`에 대한 `iam:CreateServiceLinkedRole`, `iam:GetRole` | 서비스 연결 역할 |

이 역할의 권한이 넓은 이유는 빌드 하나가 CDK를 부트스트랩하고, 워커 역할을 만들고, 모델을 호출하고, 모든 스택을 배포하며, 삭제 빌드에서는 스택과 스택을 삭제해도 남는 리소스를 삭제하기 때문입니다. 그래도 정책은 AWS 관리형 정책 `PowerUserAccess`를 쓰는 대신 Knoria 스택이 쓰는 서비스만 나열하고, IAM 작업은 부트스트랩 역할, `Knoria-*`라는 이름의 역할, 서비스 연결 역할에 대해서만 허용합니다.

빌드는 앱의 리전과 `us-east-1` 가운데 부트스트랩이 없는 곳에서만 CDK의 기본 설정으로 `cdk bootstrap`을 실행하고, 기존 부트스트랩은 그대로 둡니다. 기본 부트스트랩의 CloudFormation 실행 역할(`cdk-hnb659fds-cfn-exec-role-*`)에는 `AdministratorAccess` 정책이 연결됩니다. 다른 실행 정책이 필요한 계정에서는 배포 전에 두 리전을 그 정책으로 직접 부트스트랩해 두세요.

---

## 사전 점검이 권한을 확인하는 방법

```bash
bash deploy.sh --preflight
```

사전 점검은 스크립트를 실행하는 사람에게 필요한 권한이 있는지를, 실제로는 아무것도 만들지 않고 확인합니다. `preflight.sh`의 섹션 1은 `deploy.sh`와 `destroy.sh`가 직접 하는 호출이 허용되는지를 `iam:SimulatePrincipalPolicy`로 IAM에 물어봅니다(시뮬레이션). 역할을 수임한 세션에서 실행했다면 그 역할을 대상으로 시뮬레이션합니다.

| 시뮬레이션하는 리소스 | 작업 |
|---|---|
| CodeBuild 스택 `knoria-<id>-codebuild-deploy` | `cloudformation:CreateChangeSet`, `ExecuteChangeSet`, `DescribeStacks`, `DeleteStack` |
| CodeBuild 프로젝트 | `codebuild:CreateProject`, `StartBuild`, `BatchGetBuilds`, `StopBuild` |
| CodeBuild 역할 | `iam:CreateRole`, `PutRolePolicy`, `DeleteRolePolicy`, `DeleteRole`, 그리고 `codebuild.amazonaws.com`에 대한 `iam:PassRole` |
| 배포 버킷과 그 안의 소스 객체 | `s3:CreateBucket`, `PutBucketPublicAccessBlock`, `ListBucket`, `PutObject` |
| 빌드의 로그 그룹 | `logs:FilterLogEvents`, `PutRetentionPolicy`, `DeleteLogGroup` |
| 리전의 사용자 풀 | `cognito-idp:AdminCreateUser`, `AdminGetUser` |

```
1. The caller's own permissions (deploy.sh, destroy.sh)
  [ok]   cloudformation:CreateChangeSet
  [FAIL] codebuild:StartBuild (implicitDeny)
```

- **`iam:SimulatePrincipalPolicy` 권한이 없으면** 사전 점검은 `[info] could not simulate (needs iam:SimulatePrincipalPolicy)`와 오류 내용을 출력하고, 이것이 배포 실패를 뜻하지는 않는다고 덧붙입니다. 그런 다음 나머지 시뮬레이션은 건너뛰고 다른 점검을 계속합니다.
- **섹션 2, 조직 정책.** CodeBuild 역할이 쓰는 작업 가운데 34개(서비스마다 1개에서 3개)를 같은 방법으로 시뮬레이션하되, 결과에서 조직 정책(AWS Organizations의 SCP)이 각 작업을 허용하는지만 읽습니다. 그래서 스크립트를 실행하는 사람에게 이 작업들의 권한이 없어도 됩니다. 조직 정책이 거부한 작업은 `[FAIL] <action> denied by an organization policy`로 보고됩니다. 시뮬레이션을 실행할 수 없으면 이 섹션은 건너뜁니다.
- **시뮬레이션의 한계.** 실패한 점검이 있으면 사전 점검은 마지막에, 거부의 원인이 권한 경계(permissions boundary)나 조직 정책일 수도 있다고 알려 줍니다. Bedrock 접근과 할당량은 시뮬레이션하지 않고 실제 호출로 점검합니다.

사전 점검의 종료 코드는 모든 점검을 통과하면 0, 실패한 점검이 있으면 2, 점검을 실행할 수 없었으면 1입니다.

---

## 스택이 만드는 역할

아래 표의 역할은 배포가 끝난 뒤 제품이 동작할 때 쓰는 IAM 역할이며, 스택이 정의합니다. API, 워커, 그래프 함수는 각각 다른 역할로 실행됩니다.

| 역할 | 사용하는 쪽 | 할 수 있는 일 |
|---|---|---|
| `Knoria-<id>-Worker`(워커 역할이며, 없으면 빌드가 만들고 앱 스택은 이 이름으로 역할을 가져다 씁니다) | 분석, 질문, 평가를 처리하는 워커 함수 | 데이터 소스를 읽습니다. 다른 계정의 역할을 수임할 때는 `text2sql-`로 시작하는 세션 이름만 쓸 수 있습니다. 고객 계정(데이터가 있는 계정)의 역할이 이 역할을 신뢰합니다 |
| 데이터 범위용 읽기 역할(`CsvScopedReader`, `CopyScopedReader`) | 워커 역할만 수임합니다. 세션은 최대 1시간입니다 | 설치에 업로드했거나 복사해 둔 데이터를 Athena로 읽고 쿼리 결과를 씁니다. 이때 데이터 범위가 제한된 구성원 한 명이 볼 수 있는 테이블만 적은 세션 정책이 함께 적용됩니다 |
| API 함수의 역할 | `/api/*` 요청을 받는 API | `sts:AssumeRole` 권한이 없고 그래프에 직접 접근할 수 없습니다. 워커, 상태 머신, 그래프 로더를 시작할 뿐이며, 이들은 각자의 역할로 실행됩니다 |
| 그래프 로더의 역할 | 그래프 로더 함수 | 지식 그래프에 쓸 수 있는 유일한 역할입니다 |
| 그래프 리더의 역할 | 그래프 리더 함수 | 그래프를 읽고 그 밖의 일은 하지 않습니다 |
| OCR 함수의 역할 | OCR 함수 | 페이지 이미지가 있는 문서 버킷을 읽고 그 밖의 일은 하지 않습니다 |
| 원격 MCP 엔드포인트의 역할 | `/api/mcp` | 다음 권한이 없습니다: Glue, Step Functions, Claude 모델 호출, 고객 역할 수임, 문서 객체와 지식 객체 쓰기 |
| `Knoria-<id>-App-McpAuth-<region>` | MCP 인가 함수 | MCP 토큰 서명 키(KMS 키)로 서명할 수 있는 유일한 보안 주체입니다 |
| 검색 서비스의 역할(LanceDB만) | 검색 서비스 함수 | 디렉터리 버킷의 세션과 커밋 잠금의 항목만 다룰 수 있습니다 |
| 관리형 JDBC 연결의 역할 | Knoria가 설치된 계정 안의 데이터베이스 연결. 제품을 쓰는 동안 만들어집니다 | 각 역할에 권한 경계 `knoria-<id>-conn-boundary`가 붙습니다(역할의 권한은 이 경계를 넘지 못합니다) |

AgentCore 런타임 세 개, 실시간 알림 함수, 그 밖의 MCP 인가 함수에도 각자의 역할이 있습니다. 이 역할들 가운데 삭제하지 말고 그대로 두어야 하는 것은 워커 역할 하나입니다. 워커 역할을 삭제했다가 같은 이름으로 다시 만들면, 그 역할은 더 이상 고객 역할이 신뢰하는 역할이 아닙니다. IAM이 신뢰하는 역할의 고유 ID를 기억하기 때문입니다.

---

## 요청할 서비스 할당량

배포하려면 계정의 다음 세 할당량이 필요한 값 이상이어야 합니다. 모자라면 배포 전에 상향을 요청합니다.

| 할당량 | 서비스 | 코드 | 필요한 값 |
|---|---|---|---|
| Concurrently running builds for ARM/Large environment | CodeBuild | `L-596BEAB4` | 1 이상, 배포 빌드용 |
| Concurrently running builds for ARM/Small environment | CodeBuild | `L-5ED1D25B` | 1 이상, 삭제 빌드용 |
| Concurrent executions | Lambda | `L-B99A9384` | 200 이상. 스택이 현재 동시성 100을 예약하고, Lambda는 계정마다 동시성 100을 예약되지 않은 채로 남겨 두기 때문입니다 |

사전 점검은 두 CodeBuild 할당량에 대해 계정에 적용된 값을 읽고, 적용된 값이 없으면 기본값을 읽습니다. Lambda 한도는 계정의 Lambda 설정에서 읽습니다. 스택이 예약하는 동시성은 스택에 선언된 값을 더해서 구하므로, Lambda에 필요한 수치는 릴리스에 따라 달라질 수 있습니다. Amazon Bedrock의 모델 접근은 할당량으로 요청하는 것이 아닙니다. [Bedrock 모델 접근](./deployment.md#bedrock-모델-접근)을 참고하세요.

---

## 고객이 부여하는 권한

Knoria가 설치된 계정이 아닌 다른 AWS 계정(고객 계정)에 있는 데이터 소스는, 데이터의 소유자가 그 계정에 만든 역할(고객 역할)을 통해 읽습니다. 고객 역할은 다음 조건을 갖추어야 합니다.

- 고객 역할은 설치의 워커 역할 `arn:aws:iam::<account-id>:role/Knoria-<id>-Worker`를 신뢰합니다. 이 ARN은 `deploy.sh --info`가 출력합니다.
- 신뢰 정책은 프로젝트의 External ID를 조건으로 요구합니다. 신뢰 정책이 External ID를 확인하지 않는 역할은 Knoria가 거절합니다.
- Knoria는 `text2sql-`로 시작하는 세션 이름으로 고객 역할을 수임합니다.

고객 역할이 데이터에 대해 허용해야 하는 권한은 [데이터 소스](./sources.md)에서, 두 계정을 서로 분리해 두는 방법은 [보안](./security.md)에서 설명합니다.
