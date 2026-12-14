---
title: "빠른 배포 가이드"
description: "AWS CloudShell에서 deploy.sh와 CodeBuild 프로젝트로 Knoria를 AWS 계정에 배포합니다"
---

## 개요

Knoria는 AWS CloudShell에서 스크립트 `deploy.sh` 하나를 실행해 AWS 계정에 배포합니다. 이 스크립트는 Knoria의 모든 스택을 그 계정에 만들며, 이렇게 배포된 Knoria 한 벌을 설치라고 부릅니다. 스크립트는 비어 있는 새 계정에 처음 배포하는 경우에 맞춰 만들어졌고, 다시 실행하면 같은 설치를 업데이트합니다.

`deploy.sh`는 CloudShell에서 아무것도 빌드하지 않습니다. 소스와 설정 파일을 계정의 배포 버킷(배포에 쓸 파일을 올려 두는 S3 버킷)에 업로드하고, CloudFormation으로 CodeBuild 프로젝트를 만들고, 빌드 하나를 시작해 추적합니다. 빌드가 끝나면 이 CodeBuild 프로젝트의 스택(CodeBuild 스택)을 삭제합니다. 배포를 CloudShell이 아니라 CodeBuild 프로젝트에서 실행하는 이유는 세 가지입니다.

- **CloudShell은 빌드하기에 작습니다.** 빌드는 컨테이너 이미지를 여러 개 만듭니다. 세 에이전트(steward, evaluator, answerer)를 실행하는 AgentCore 런타임 세 개, OCR 함수와 문서 렌더러 함수(Office 파일을 변환합니다), 검색 백엔드로 LanceDB를 골랐을 때의 검색 서비스, 그리고 선택 사항인 Ontop(질문에 답할 때 SPARQL을 SQL로 바꾸는 변환기)을 켰을 때의 Ontop 이미지입니다. 반면 CloudShell 환경은 vCPU 1개와 메모리 2 GiB뿐이고, Docker 이미지를 둘 공간도 제한되어 있습니다.
- **CloudShell 세션은 도중에 끝납니다.** CloudShell 세션은 입력 없이 두면 끝납니다. CodeBuild 빌드는 세션이 끝나도 계속 실행됩니다.
- **이미지는 모두 arm64용입니다.** CodeBuild의 ARM 빌드 머신은 arm64 이미지를 에뮬레이션 없이 그대로 빌드합니다.

빌드는 다음 스택을 만듭니다. 이름의 `<id>`는 설치 ID(한 계정의 설치들을 구별하는 짧은 이름)이고, 표의 "앱의 리전"은 배포할 때 고르는 리전입니다.

| 스택 | 리전 | 내용 |
|---|---|---|
| `Knoria-<id>-Edge` | 항상 `us-east-1` | 앱의 CloudFront 배포(distribution) 앞에서 요청을 걸러 내는 WAF 웹 ACL |
| `Knoria-<id>-Data` | 앱의 리전 | DynamoDB 테이블, S3 버킷, 검색 인덱스, 원격 MCP(외부 에이전트가 연결하는 MCP 서버)가 토큰 서명과 암호화에 쓰는 KMS 키 |
| `Knoria-<id>-Graph` | 앱의 리전 | 인터넷 경로가 없는 VPC 안의 Neptune Serverless(지식 그래프) |
| `Knoria-<id>-Ontop` | 앱의 리전 | 선택 사항(`--with-ontop`): ECS Fargate에서 실행되는 Ontop 변환기 |
| `Knoria-<id>-App` | 앱의 리전 | 웹 앱(CloudFront), API, 워커(분석, 질문, 평가를 처리하는 함수), 상태 머신, AgentCore 런타임, Cognito 사용자 풀, 경보 |

`Knoria-<id>-Edge`는 항상 `us-east-1`에 배포됩니다. CloudFront에는 그 리전에 만든 웹 ACL만 연결할 수 있기 때문입니다. 검색에 쓰는 임베딩 모델도 `us-east-1`에서 호출합니다. 스택이 이 모델을 호출하는 리전을 그 리전으로 고정해 두었기 때문입니다. 나머지는 모두 선택한 리전에 있습니다.

:::note
첫 배포에는 60분에서 90분이 걸리는 것으로 추정됩니다. 아무도 쓰지 않아도 드는 고정 비용은 한 달에 약 $140에서 $160로 추정됩니다. 최소 용량 1 NCU(Neptune 용량 단위)를 유지하는 Neptune Serverless와 WAF의 비용입니다. Ontop을 더하면 한 달에 약 $100가 추가됩니다. 이 수치는 모두 정가를 기준으로 추정한 값이며 측정값이 아닙니다.
:::

---

## 사전 준비

- 앱을 실행할 리전과 이 설치에 붙일 설치 ID를 정합니다([리전과 설치 ID](#리전과-설치-id)).
- 스크립트를 실행하는 사람에게 `docs/deployment/iam/deploy-user-policy.json`의 정책(`<ACCOUNT_ID>`는 대상 계정의 ID로 바꿉니다)이나 관리자 권한을 부여합니다([필요 권한](./permissions.md)).
- 스크립트는 CloudShell이나 Bash 4 이상인 다른 셸에서 실행합니다. macOS의 기본 Bash 3.2는 지원하지 않습니다.

### 서비스 할당량

| 할당량 | 코드 | 필요한 값 |
|---|---|---|
| CodeBuild: concurrently running builds for ARM/Large environment | `L-596BEAB4` | 1 이상(배포 빌드) |
| CodeBuild: concurrently running builds for ARM/Small environment | `L-5ED1D25B` | 1 이상(삭제 빌드) |
| Lambda: concurrent executions | `L-B99A9384` | 200 이상 |

Lambda 할당량이 200 이상이어야 하는 이유는 이렇습니다. 스택은 일부 함수에 동시성을 예약하고, Lambda는 계정마다 동시성 100을 예약되지 않은 채로 남겨 둡니다. 배포 전에 계정을 점검하는 스크립트 `preflight.sh`(사전 점검)가 스택이 예약하는 동시성을 모두 더하며(현재 100), 여기에 100을 더한 200이 계정 한도의 최솟값입니다. 새 계정은 이 한도가 10일 수 있습니다. 또 새 계정은 CodeBuild 할당량이 1로 표시되어도 첫 빌드를 `Cannot have more than 0 builds in queue`로 거절할 수 있습니다([문제 해결](#문제-해결)).

### Bedrock 모델 접근

| 모델 ID | 호출 위치 | 용도 |
|---|---|---|
| `global.anthropic.claude-sonnet-5-5` | 앱의 리전 | 기본 모델 |
| `global.anthropic.claude-opus-5-5` | 앱의 리전 | 질문할 때 사람이 고를 수 있는 모델 |
| `global.anthropic.claude-haiku-5-5` | 앱의 리전 | 질문할 때 사람이 고를 수 있는 모델 |
| `amazon.nova-2-multimodal-embeddings-v1:0` | `us-east-1` | 문서 검색과 지식 검색에 쓰는 임베딩 |

앱이 호출하는 모델은 위 표의 추론 프로파일로 호출하는 Claude 모델과 임베딩 모델 하나뿐입니다. 새 계정에서 Anthropic 모델을 쓰려면 Bedrock 콘솔에서 사용 사례 양식을 한 번 제출해야 하며, 그 전에는 모델이 응답하지 않습니다. 사전 점검은 각 모델에 지어낸 짧은 메시지를 하나씩 보내 보므로, 양식을 제출하지 않았다면 사전 점검에서 드러납니다.

---

## 배포 단계

### 1단계. CloudShell에서 GitHub 저장소 복제

대상 AWS 계정의 콘솔에서 CloudShell을 열고 다음 명령을 실행합니다. 저장소가 비공개라면 먼저 CloudShell에서 저장소를 읽을 수 있는 GitHub 계정으로 Git 인증을 설정하세요.

```bash
git clone --depth 1 --branch main https://github.com/aws-samples/sample-ontology-builder.git
cd sample-ontology-builder
```

### 2단계. 사전 점검 실행

```bash
bash deploy.sh --preflight
```

사전 점검(`preflight.sh`)은 배포하기 전에 계정이 준비되었는지 확인합니다. 리전과 설치 ID를 물은 다음 계정을 읽기만 하며, 아무것도 만들거나 바꾸지 않습니다. 드는 비용은 짧은 모델 호출 네 번뿐입니다. 출력에 `[FAIL]` 줄이 있으면 모두 해결한 뒤 다시 실행합니다. `[info]` 줄은 참고 사항이며 실패가 아닙니다.

| 섹션 | 점검 내용 |
|---|---|
| 0. 리전 | 리전이 계정에서 활성화되어 있는지, 사전 점검이 목록으로 정해 둔 서비스 26개를 그 리전이 제공하는지(S3 Vectors와 Amazon Transcribe는 이 목록에 없습니다), 그래프 스택이 지정한 엔진 버전의 Neptune Serverless를 그 리전에서 만들 수 있는지 |
| 1. 실행한 사람의 권한 | 사전 점검을 실행한 사람에게 `deploy.sh`와 `destroy.sh`가 직접 수행하는 작업의 권한이 있는지([점검 방법](./permissions.md#사전-점검이-권한을-확인하는-방법)) |
| 2. 조직 정책 | CodeBuild 역할(빌드가 쓰는 IAM 역할)이 하는 작업을 거부하는 조직 정책(AWS Organizations의 SCP)이 없는지 |
| 3. Bedrock 모델 | 각 Claude 추론 프로파일이 활성 상태이고 응답하는지, 임베딩 모델이 `us-east-1`에서 응답하는지 |
| 4. 할당량 | 위 서비스 할당량 표의 세 가지 할당량이 필요한 값 이상인지 |
| 5. CDK 부트스트랩과 기존 이름 | 계정에 CDK 부트스트랩(CDK가 배포에 쓰는 버킷과 역할)이 되어 있는지, 설치가 어떤 이름을 쓰게 되는지, 같은 ID의 이전 설치가 Athena 워크그룹이나 Cognito 도메인을 남겨 두었는지 |

### 3단계. 배포 실행

`you@example.com`을 초대 이메일을 받을 주소로 바꾼 뒤 다음 명령을 실행합니다.

```bash
bash deploy.sh --source 'https://github.com/aws-samples/sample-ontology-builder.git#main' --admin-email you@example.com
```

`deploy.sh`는 실행 시점에 GitHub에서 `--source`로 지정한 `main` 브랜치를 다시 받아 그 커밋을 패키징합니다. 스크립트가 소스와 설정 파일을 대상 계정의 S3 배포 버킷에 올리면 CodeBuild가 이를 읽어 배포합니다. 배포된 커밋 ID는 함수의 환경 변수 `KNORIA_COMMIT`에서 확인할 수 있습니다.

스크립트는 리전, 설치 ID, 검색 백엔드를 묻습니다([검색 백엔드 선택](#검색-백엔드-선택)). `--admin-email`은 첫 로그인 계정의 이메일이며, 주지 않으면 스크립트가 이메일도 묻습니다. 새 설치에는 이 이메일이 꼭 필요합니다.

### 4단계. 확인

스크립트가 보여 주는 배포 내용을 검토하고 `y`로 답합니다. 아래 예시에서는 실제 출력에 있는 설정, 승인 안내, 비용 추정을 생략했습니다.

```
Deploying Knoria into account <account-id>:
  install:  apne2
  region:   ap-northeast-2 (chosen); the CloudFront web ACL (Knoria-apne2-Edge) in us-east-1
  stacks:   Knoria-apne2-Edge, Knoria-apne2-Data, Knoria-apne2-Graph, Knoria-apne2-App
  worker:   Knoria-apne2-Worker (customer roles trust it by name)
  search:   s3vectors
  first sign-in: you <you@example.com>

Deploy? (y/N): y
```

:::caution
빌드는 `cdk deploy`를 `--require-approval never`로 실행하므로, 어떤 변경도 다시 묻지 않고 배포합니다. 여기서 입력하는 `y`가 모든 스택의 IAM 역할, 정책, 보안 그룹을 한꺼번에 승인하는 것입니다.
:::

### 5단계. 초대 이메일 기다리기

스택이 모두 배포되면 빌드가 첫 로그인 계정을 만듭니다. 그 계정이 이미 있으면 그대로 두고 이메일을 보내지 않습니다. 초대 이메일은 Cognito가 보내며, 앱 주소, 사용자 이름, 그리고 처음 로그인할 때 바꿔야 하는 임시 비밀번호가 들어 있습니다. 그사이 CloudShell 세션이 끝났더라도 이메일은 도착합니다.

---

## 명령줄 옵션

`deploy.sh`에 줄 수 있는 옵션입니다. 기본값 열의 "묻습니다"는 옵션을 주지 않으면 스크립트가 터미널에서 값을 묻는다는 뜻입니다.

| 옵션 | 기본값 | 의미 |
|---|---|---|
| `--source LOCATION` | 묻습니다 | GitHub 저장소의 브랜치 또는 태그(예: `https://github.com/aws-samples/sample-ontology-builder.git#main`). 로컬 zip(`./knoria.zip`)이나 S3 객체(`s3://bucket/key.zip`)도 지정할 수 있습니다 |
| `--admin-email EMAIL` | 묻습니다. 새 설치에는 필요합니다 | 첫 로그인 계정의 이메일. 업데이트할 때는 생략할 수 있습니다 |
| `--admin-username NAME` | 이메일에서 `@` 앞부분 | 첫 로그인 계정의 사용자 이름. 영문자, 숫자, `.`, `_`, `-`를 쓸 수 있습니다 |
| `--env-file FILE` | 없음 | 기본 설정을 덮어쓸 `KNORIA_NAME=value` 줄을 적은 파일 |
| `--alarm-email EMAIL` | `--admin-email`과 같은 주소 | 경보 이메일을 받을 주소 |
| `--mcp-allowed-origins LIST` | 비어 있음 | 원격 MCP 엔드포인트를 호출하도록 허용할 브라우저 오리진 목록. 쉼표로 구분합니다. 비어 있으면 어떤 오리진도 허용하지 않습니다 |
| `--with-ontop` | 꺼짐 | `Knoria-<id>-Ontop`도 배포합니다(`KNORIA_ONTOP=1`) |
| `--search-backend NAME` | 묻습니다. `s3vectors`가 미리 선택됩니다 | 검색 백엔드. `s3vectors`, `lancedb`, `opensearch` 가운데 하나이며, 주면 묻지 않습니다 |
| `--skip-model-smoke WHY` | 점검을 실행합니다 | 모델 스모크 점검(배포 전에 빌드가 이 계정의 Bedrock에 시험 요청을 보내 보는 점검)을 건너뜁니다. 건너뛰는 이유를 반드시 적어야 합니다 |
| `--ci-skip-reason WHY` | `CloudShell install: no CI pipeline for this source` | CI 파이프라인을 기다리지 않고 배포하는 이유. 빌드 로그에 기록됩니다 |
| `--region REGION` | 묻습니다 | 앱의 리전. 주면 묻지 않습니다 |
| `--install-id ID` | 묻습니다. 리전 약칭이 미리 선택됩니다 | 설치 ID. 주면 묻지 않습니다 |
| `--preflight` | | 사전 점검(`preflight.sh`)만 실행하고 종료합니다. 사전 점검은 계정을 읽기만 합니다 |
| `--info` | | 배포된 설치의 ID, URL, 워커 역할, MCP 정보를 출력하고 종료합니다 |
| `--follow` | | 앞서 실행한 `deploy.sh`가 시작해 둔 빌드를 이어서 추적하고, 빌드가 끝나면 그 실행이 했을 것과 똑같이 CodeBuild 스택을 삭제하고 요약을 출력합니다 |
| `--yes` | 묻습니다 | 확인 질문을 하지 않고 진행합니다 |
| `--help`, `-h` | | 사용법을 보여 줍니다 |

스크립트가 질문을 할 터미널이 없는 환경에서 실행할 때는 `--source`와 `--yes`를 주고, 새 설치라면 `--admin-email`도 줍니다. 이때 묻지 못한 값은 기본값으로 정해집니다. 리전은 셸의 리전, 설치 ID는 리전 약칭, 검색 백엔드는 미리 선택된 값입니다.

---

## 기본 설정

설정은 `KNORIA_*` 형태의 이름을 가진 값이며, 설치의 기능을 켜고 끄거나 설치가 쓸 값을 정합니다. `deploy.sh`는 설정을 배포 버킷에 `settings.env` 파일로 쓰고, 빌드가 이 파일을 읽습니다. 빌드는 이 파일에서 `KNORIA_*` 이름만 읽으며, 파일 내용을 셸 코드로 실행하지 않습니다. `deploy.sh`는 첫 배포든 업데이트든 실행할 때마다, `--env-file`로 다른 값을 정하지 않는 한 아래 표의 스위치를 켠 값으로 씁니다.

| 설정 | 켜는 기능 |
|---|---|
| `KNORIA_SPLIT_QUESTIONS=1` | 서로 독립적인 계산 여러 개로 이루어진 질문을 계산별로 나누어 답하기 |
| `KNORIA_STOP_QUESTIONS=1` | 답을 만드는 도중에 질문 중지하기 |
| `KNORIA_ANSWER_STREAM=1` | 웹 앱의 답변 스트리밍(answerer 런타임이 답을 만드는 대로 보냅니다) |
| `KNORIA_REALTIME=1` | 열려 있는 화면에 보내는 변경 알림([실시간 알림](./realtime.md)) |
| `KNORIA_FILE_UPLOADS=1` | 파일을 업로드해 만드는 데이터 소스 |
| `KNORIA_SOURCE_CONTEXT=1` | 소스 설명 자료(데이터를 설명하는 문서를 소스에 첨부하는 기능)의 새 초안 |
| `KNORIA_AGENT_CHAT=1` | 에이전트 채팅(answerer 에이전트가 답하는 웹 채팅) |
| `KNORIA_SOURCE_MANIFEST_WRITES=1` | 소스 매니페스트 쓰기 |
| `KNORIA_MEMBERSHIP_WRITES=1` | 쿼리 계획의 새 소속 연산 |
| `KNORIA_MEANING_WRITES=1` | 업무 의미를 연결하거나 연결을 끊는 변경 묶음 |
| `KNORIA_JOIN_WRITES=1` | 사람이 지정하는 조인. 데이터가 뒷받침하면 유지됩니다 |

스크립트는 옵션과 질문의 답으로 정해진 값도 같은 파일에 씁니다. `KNORIA_INSTALL_ID`, `KNORIA_SEARCH_BACKEND`, `KNORIA_MCP_ALLOWED_ORIGINS`, `KNORIA_CI_SKIP`, `KNORIA_ALARM_EMAIL`, 첫 로그인 계정(`KNORIA_ADMIN_EMAIL`, `KNORIA_ADMIN_USERNAME`)이 그 값입니다. `--with-ontop`을 주면 `KNORIA_ONTOP=1`을, `--skip-model-smoke`를 주면 `KNORIA_SKIP_MODEL_SMOKE`를 씁니다. 검색 백엔드가 LanceDB이면 `KNORIA_SEARCH_AZ_ID`를 쓰고, 설치에 디렉터리 버킷이 이미 있으면 `KNORIA_SEARCH_BUCKET_NAME`도 씁니다. 스크립트가 쓰지 않는 설정은 기본값을 유지합니다.

설정을 바꾸려면 파일에 `KNORIA_NAME=value` 형식의 줄을 적고, `--env-file`로 그 파일을 지정합니다. 그 실행뿐 아니라 이후의 모든 실행에서도 지정해야 합니다. 설정은 실행할 때마다 새로 쓰이므로, 파일 없이 실행하면 기본값으로 돌아가기 때문입니다. 파일의 빈 줄과 `#` 주석은 건너뜁니다. `KNORIA_INITIAL_*`, `KNORIA_ADMIN_*`, `KNORIA_INSTALL_ID` 줄은 무시되며, `KNORIA_`로 시작하지 않는 이름이 있으면 스크립트가 멈춥니다. 예를 들어 원격 MCP 엔드포인트(`/api/mcp`)는 기본으로 켜져 있고, 파일에 `KNORIA_REMOTE_MCP=0` 줄을 넣으면 꺼집니다([MCP](./mcp.md)).

---

## 검색 백엔드 선택

검색 백엔드는 검색 인덱스를 저장하고 검색을 수행하는 서비스이며, 설치마다 아래 셋 가운데 하나를 씁니다. 검색 인덱스에는 모든 프로젝트의 지식 검색용 데이터와 문서 검색용 데이터가 들어 있습니다. 검색 인덱스는 원본이 아니라 사본이어서, 문서 버킷과 지식 버전에 있는 내용으로 다시 만들 수 있습니다.

| 백엔드 | 배포되는 것 | 비용 참고(추정) |
|---|---|---|
| `s3vectors`(기본값) | `Knoria-<id>-Data` 스택의 S3 벡터 버킷. 종류(문서, 지식)와 프로젝트마다 인덱스가 하나씩 있습니다 | 관리형 서비스. 사용한 만큼 과금되며 직접 운영할 것이 없습니다 |
| `lancedb` | S3 Express One Zone 디렉터리 버킷, 커밋 잠금용 DynamoDB 테이블, 검색 서비스 함수(컨테이너 이미지) | 시간당 요금이 없고, 저장량과 사용량만큼 과금됩니다 |
| `opensearch` | OpenSearch Serverless 벡터 검색 컬렉션 | 쓰이는 동안 시간당 약 $0.59. 쓰이지 않으면 용량이 0으로 줄어듭니다 |

`lancedb`를 고르면 `deploy.sh`는 4단계의 확인 질문을 하기 전에 S3 Express One Zone을 제공하는 가용 영역을 찾습니다. 리전의 가용 영역을 하나씩 시도하면서, 빈 시험용 버킷을 만들었다가 바로 삭제해 봅니다. 가용 영역을 직접 지정하려면 `--env-file`로 주는 파일에 `KNORIA_SEARCH_AZ_ID`를 적습니다. 업데이트할 때는 설치가 지금 쓰고 있는 백엔드가 미리 선택됩니다. 질문에서 다른 백엔드를 고르면 설치의 검색 인덱스가 바뀌므로 `deploy.sh`가 경고합니다. `--search-backend`로 지정했을 때는 경고하지 않습니다. 자세한 내용은 [검색](./search.md)을 참고하세요.

---

## 리전과 설치 ID

### 리전

여기서 리전은 앱을 실행할 리전, 곧 엣지 스택을 뺀 나머지 스택이 배포되는 리전입니다. `deploy.sh`, `destroy.sh`, `preflight.sh`는 같은 방식으로 이 리전을 정합니다. `--region`을 주면 그 값을 씁니다. 주지 않으면 터미널에 번호가 붙은 리전 메뉴가 나오고, Enter만 누르면 미리 선택된 리전을 씁니다. 미리 선택되는 리전은 셸의 리전(CloudShell에서는 콘솔에서 보고 있던 리전)이며, `destroy.sh`에서는 설치가 발견된 리전입니다. 질문을 할 터미널이 없으면 셸의 리전(`AWS_REGION`, 없으면 `AWS_DEFAULT_REGION`)을 쓰고, 둘 다 설정되어 있지 않으면 스크립트가 멈춥니다.

메뉴에는 이 목록을 확인한 날(2026-10-28)에 세 조건을 모두 갖추었던 리전이 나옵니다. 사전 점검이 확인하는 서비스가 모두 제공되고, Claude 추론 프로파일이 활성 상태이며, Neptune Serverless를 만들 수 있다는 조건입니다. 메뉴의 리전은 다음과 같습니다: `ap-northeast-2`, `ap-northeast-1`, `ap-south-1`, `ap-southeast-1`, `ap-southeast-2`, `us-east-1`, `us-east-2`, `us-west-2`, `ca-central-1`, `sa-east-1`, `eu-central-1`, `eu-west-1`, `eu-west-2`, `eu-west-3`, `eu-north-1`. 메뉴에 없는 리전 이름을 직접 입력할 수도 있으며, 그 리전이 조건을 갖추었는지는 사전 점검이 확인합니다. 계정에서 활성화되지 않은 리전을 고르면 스크립트가 아무것도 만들기 전에 멈춥니다.

### 설치 ID

설치 ID는 한 계정에 있는 설치들을 서로 구별하는 짧은 이름입니다. 한 계정에 설치를 여러 개 둘 수 있고, 같은 리전 안에도 여러 개 둘 수 있습니다. 그래서 설치가 만드는 리소스의 이름 가운데 다른 설치와 겹칠 수 있는 이름에는 모두 설치 ID가 들어갑니다.

| 규칙 | 내용 |
|---|---|
| 형식 | 영문 소문자와 숫자, 첫 글자는 영문자, 2자에서 12자 |
| 예약어 | `app`, `data`, `graph`, `ontop`, `edge`, `copy`, `worker`, `codebuild`, `deploy`, `login` |
| 거절 | `aws`, `amazon` 또는 `cognito`가 들어간 ID(Cognito가 이런 단어가 들어간 로그인 도메인을 거절하기 때문입니다) |
| 기본값 | 리전 약칭: `ap-northeast-2`는 `apne2`, `us-west-2`는 `usw2`, `eu-central-1`은 `euc1`, `us-east-1`은 `use1` |

같은 리전에 두 번째 설치를 만들려면 다른 ID를 입력합니다. 선택한 리전에 이미 배포된 ID를 입력하면 스크립트가 그 설치를 업데이트할지 묻습니다. 워커 역할(워커 함수들이 쓰는 IAM 역할)이나 엣지 스택이 다른 리전의 설치에 속한 ID는 거절됩니다. IAM 역할의 이름은 계정 전체에서 하나뿐이고 엣지 스택은 언제나 같은 리전에 배포되므로, 이 두 이름은 계정에 하나씩만 있을 수 있기 때문입니다.

| 대상 | 이름 |
|---|---|
| 스택 | `Knoria-<id>-Edge`, `-Data`, `-Graph`, `-Ontop`, `-App` |
| 워커 역할(데이터가 있는 계정의 고객 역할이 이 이름을 신뢰합니다) | `Knoria-<id>-Worker` |
| Cognito 로그인 도메인 접두사 | `knoria-login-<id>-<account>` |
| Athena 워크그룹 | `knoria-<id>`(업로드한 파일), `knoria-<id>-copy`(복사한 웨어하우스), `knoria-<id>-conn`(Knoria가 설치된 계정 안의 데이터베이스 연결) |
| AgentCore 런타임 | `knoria_<id>_steward`, `knoria_<id>_evaluator`, `knoria_<id>_answerer` |
| 제품을 쓰는 동안 만들어지는 Glue 데이터베이스 | `knoria<id>_*`(업로드), `kcopy<id>_*`(복사한 웨어하우스) |
| CodeBuild 스택, 프로젝트, 로그 | `knoria-<id>-codebuild-deploy`, `knoria-<id>-codebuild-destroy` |
| 배포 버킷(같은 리전의 설치들이 함께 씁니다) | `knoria-deploy-src-<account>-<region>`. 설치마다 `<id>/` 아래의 키를 씁니다 |

그 밖의 함수, 역할, 버킷, 테이블, 로그 그룹의 이름에도 설치 ID가 들어갑니다. CloudFormation이 스택 이름을 바탕으로 이름을 짓기 때문입니다. CDK 부트스트랩 스택(`CDKToolkit`)은 리전마다 하나이며 모든 설치가 함께 씁니다.

---

## 배포 모니터링

### CloudShell에서

빌드를 시작한 `deploy.sh`는 빌드 ID, CodeBuild 콘솔에서 그 빌드를 여는 링크, 로그를 실시간으로 이어서 보는 명령(`aws logs tail /aws/codebuild/knoria-<id>-codebuild-deploy --follow --region <region>`)을 출력합니다. 그런 다음 20초마다 빌드 상태를 읽고, 빌드가 새 단계(phase)에 들어갈 때마다 `02:15:31Z phase BUILD` 같은 줄을 출력합니다.

### CodeBuild 콘솔에서

빌드의 진행은 CodeBuild 콘솔에서도 볼 수 있습니다. 앱의 리전에서 CodeBuild 콘솔을 열고 `knoria-<id>-codebuild-deploy` 프로젝트를 엽니다. 이 프로젝트는 빌드가 끝나 `deploy.sh`가 CodeBuild 스택을 삭제할 때까지만 있습니다. `PRE_BUILD` 단계에서 빌드는 소스를 가져와 압축을 풉니다. `BUILD` 단계에서는 배포를 다음 순서로 실행합니다: 빌드 도구(툴체인) 설치, 모델 스모크 점검, 웹 앱 빌드, CDK 부트스트랩(없을 때), 워커 역할 만들기(없을 때), `cdk deploy --all`, 첫 로그인 계정 만들기. 모델 스모크 점검은 앱이 보내는 것과 같은 요청을 지어낸 작은 입력으로 이 계정의 Bedrock에 보내 보는 점검이며, 실패하면 어떤 스택도 배포하기 전에 빌드가 멈춥니다. `deploy.sh`는 빌드의 로그 그룹 `/aws/codebuild/knoria-<id>-codebuild-deploy`의 보존 기간을 30일로 설정합니다.

<!-- screenshot: the CodeBuild console on the running build of knoria-<id>-codebuild-deploy, phase details tab -->

### 세션이 끝나거나 중단했을 때

| 상황 | 일어나는 일 | 할 일 |
|---|---|---|
| CloudShell 세션이 끝났을 때(입력 없이 20분에서 30분이 지나면 끝납니다) | 빌드는 계속 실행되고 첫 로그인 계정도 만듭니다. 다만 CodeBuild 스택을 삭제할 스크립트가 끝났으므로 이 스택만 남습니다 | CloudShell을 다시 열고 `--follow`로 실행합니다. 이 실행이 빌드가 끝난 뒤 남은 스택을 삭제합니다 |
| Ctrl-C로 중단했을 때 | 빌드가 중지되고 CodeBuild 스택이 삭제됩니다. 그때 `cdk`가 배포하고 있던 스택은 혼자 계속 진행되어 완료되거나 롤백됩니다 | 그 스택의 배포나 롤백이 끝날 때까지 기다린 뒤 `deploy.sh`를 다시 실행합니다 |
| 빌드가 실행 중인데 `deploy.sh`를 다시 실행했을 때 | 아무것도 두 번 시작되지 않습니다. 스크립트는 멈추고 `--follow`로 실행하라고 알려 줍니다 | `--follow`로 실행합니다 |

```bash
cd sample-ontology-builder && bash deploy.sh --follow --region <region> --install-id <id>
```

### 설치 정보 다시 출력하기

`bash deploy.sh --info`는 이미 배포된 설치의 정보를 다시 보여 줍니다. 설치 ID, 리전, 앱 URL, 워커 역할 ARN, 사용자 풀 ID, 그리고 MCP URL과 클라이언트 ID(원격 MCP가 꺼져 있으면 꺼져 있다는 사실)를 출력하며, 비밀번호는 출력하지 않습니다. `--follow`와 마찬가지로 선택한 리전의 설치를 대상으로 하므로, 설치가 셸의 리전에 없다면 `--region`으로 리전을 지정합니다.

---

## 배포 후

빌드가 성공하면 `deploy.sh`가 CodeBuild 스택을 삭제하고 요약을 출력합니다. 아래 예시는 일부를 줄인 것이며, 실제 요약에는 스택 목록과 첫 로그인 계정도 나옵니다.

```
  Knoria deployed (1a2b3c4d)
  Install: apne2
  Region:  ap-northeast-2 (the CloudFront web ACL in us-east-1)
  Worker:  arn:aws:iam::<account-id>:role/Knoria-apne2-Worker
           a customer account's role trusts this ARN, with the project's External ID
  App:     https://<distribution>.cloudfront.net
  Alarms:  confirm the SNS subscription mailed to you@example.com
  Again:   ./deploy.sh --info --region ap-northeast-2 --install-id apne2
```

1. 요약의 **App** 줄에 있는 URL을 엽니다.
2. 사용자 이름(기본값은 이메일에서 `@` 앞부분) 또는 이메일과, 초대 이메일에 있는 임시 비밀번호로 로그인합니다.
3. 새 비밀번호를 정하라는 화면이 나오면 새 비밀번호를 설정합니다. 12자 이상이어야 하고 소문자, 대문자, 숫자, 기호가 들어가야 합니다.
4. SNS가 보낸 구독 확인 이메일에서 구독을 확인합니다. 확인하기 전에는 경보 이메일이 오지 않습니다.
5. 첫 데이터 소스를 연결합니다. 그러려면 데이터가 있는 계정의 역할이 요약의 **Worker** 줄에 있는 ARN을 신뢰해야 하며, 신뢰 조건에 프로젝트의 External ID가 들어가야 합니다. 방법은 [데이터 소스](./sources.md)를 참고하세요.

<!-- screenshot: the hosted sign-in page asking for a new password at the first sign-in -->

:::caution
임시 비밀번호는 모든 설치에서 같습니다. 그러므로 초대 이메일이 도착하면 바로 로그인하세요. 그 전까지는 앱 주소와 이메일을 아는 사람이 먼저 로그인할 수 있습니다. 한 번도 쓰지 않은 임시 비밀번호는 7일 뒤에 만료됩니다.
:::

---

## 설치 업데이트

CloudShell에서 앞서 복제한 `sample-ontology-builder` 디렉터리의 `main` 브랜치를 `git pull --ff-only origin main`으로 갱신합니다. 아래 명령을 실행하고 기존 설치와 같은 리전과 설치 ID를 선택합니다.

```bash
bash deploy.sh --source 'https://github.com/aws-samples/sample-ontology-builder.git#main'
```

스크립트는 그 설치가 이미 있다고 알리고, 업데이트할지, 다른 ID를 고를지, 중단할지 묻습니다. 업데이트할 때 `--admin-email`은 선택 사항입니다. 이메일을 묻는 질문에 아무것도 입력하지 않고 Enter를 누르면 설치의 로그인 계정이 그대로 유지됩니다. 업데이트에도 첫 배포와 마찬가지로 변경 내용을 검토하는 단계가 없습니다. 빌드는 이미 배포된 것과 아무것도 비교하지 않고(`cdk diff` 없음) `--require-approval never`로 실행합니다. 그러므로 사람들이 쓰고 있는 설치를 업데이트하기 전에 새 커밋이 무엇을 바꾸는지 직접 검토하세요.

---

## 설치 삭제

`destroy.sh`는 설치 하나를 계정에서 삭제합니다. 설치 전체를 삭제할 수도 있고, `--keep-data`로 데이터는 남기고 앱만 삭제할 수도 있습니다.

```bash
bash destroy.sh                     # one whole install (type its ID to confirm)
bash destroy.sh --keep-data         # the app only
```

`destroy.sh`는 먼저 리전을 묻고(설치가 발견된 리전이 미리 선택됩니다), 그 리전에서 삭제할 설치를 정합니다. 리전에 설치가 하나뿐이면 그 설치, 여러 개면 메뉴에서 고른 설치이며, `--install-id`를 주면 그 설치입니다. 이어서 그 설치의 스택을 나열하고, 같은 리전의 다른 설치는 이름을 보여 주며 건드리지 않는다고 알린 뒤, 확인을 위해 설치 ID를 직접 입력하게 합니다. 그런 다음 CodeBuild 프로젝트(`knoria-<id>-codebuild-destroy`)가 삭제 빌드를 실행합니다. 이 빌드에는 소스 zip이 필요하지 않습니다.

| 옵션 | 의미 |
|---|---|
| `--keep-data` | 앱만 삭제합니다. `-App`, `-Ontop`, `-Edge` 스택을 삭제하고, `-Data`와 `-Graph` 스택, 사용자 풀, Glue 데이터베이스, 워커 역할은 남깁니다 |
| `--purge-deploy-bucket` | 배포 버킷에 있는 이 설치의 파일도 삭제하고, 다른 설치의 파일이 남아 있지 않으면 버킷도 삭제합니다 |
| `--region`, `--install-id`, `--yes`, `--preflight`, `--help` | `deploy.sh`의 같은 옵션과 뜻이 같습니다. 다만 여기서 `--preflight`는 모델을 호출하지 않고 사전 점검을 실행합니다 |

삭제 빌드는 다음 순서로 삭제합니다. 스택은 그 스택의 태그가 이 설치와 이 리전을 가리킬 때만 삭제합니다.

| 순서 | 삭제되는 것 |
|---|---|
| 1 | `Knoria-<id>-App`, 다음으로 `Knoria-<id>-Ontop`, 그리고 앱 스택이 사라진 뒤 `us-east-1`의 `Knoria-<id>-Edge` |
| 2 | Neptune 클러스터(삭제 방지를 끄고 최종 스냅샷 없이 삭제합니다), 다음으로 `Knoria-<id>-Graph` |
| 3 | `Knoria-<id>-Data`, 다음으로 이 스택을 삭제해도 남는 리소스: DynamoDB 테이블, 모든 S3 버킷과 그 안 객체의 모든 버전, S3 벡터 버킷과 인덱스, S3 Express 디렉터리 버킷 |
| 4 | Cognito 사용자 풀과 그 안의 모든 로그인 계정(사용자 풀의 도메인을 먼저 삭제합니다) |
| 5 | Glue 데이터베이스 `knoria<id>_*`와 `kcopy<id>_*` |
| 6 | 설치의 이름 접두사로 시작하는 로그 그룹 |
| 7 | 워커 역할. 역할의 태그가 이 설치와 리전의 CloudShell 배포가 만든 역할임을 나타낼 때만 삭제합니다 |

`--keep-data`를 주면 위 표의 순서 2부터 5까지와 순서 7의 워커 역할은 건너뜁니다. 스크립트는 `CDKToolkit`과 그 자산, 다른 설치, 그 밖에 계정에 있는 어떤 것도 건드리지 않습니다. 배포 버킷은 `--purge-deploy-bucket`을 주지 않으면 남습니다. 다음 두 가지는 스크립트에 지우는 단계가 없어서 계정에 그대로 남습니다. Data 스택을 삭제해도 남는 KMS 키와, Knoria가 설치된 계정 안의 데이터베이스 연결이 제품을 쓰는 동안 만든 리소스(`knoria-<id>-conn-*`)입니다. 삭제하지 못한 것이 있으면 빌드가 그 이름을 알리고 실패합니다. 그때는 `destroy.sh`를 다시 실행하세요. 이미 삭제된 것은 건너뜁니다.

:::danger
설치 삭제는 되돌릴 수 없습니다. 그 설치의 모든 프로젝트, 문서, 업로드한 파일, 복사한 웨어하우스, 지식 그래프, 로그인 계정이 삭제되며 백업은 남지 않습니다. 워커 역할을 삭제했다가 같은 이름으로 다시 만들면, 그 역할은 더 이상 고객 역할이 신뢰하는 역할이 아닙니다. 고객 역할의 신뢰 정책에는 워커 역할의 이름을 적지만, IAM은 이름이 아니라 그 역할의 고유 ID를 기억합니다. 그래서 고객 계정과의 연결이 끊어집니다.
:::

---

## 문제 해결

| 증상 | 원인 | 할 일 |
|---|---|---|
| `Cannot have more than 0 builds in queue` | 새 계정의 CodeBuild 할당량 때문입니다. 사전 점검이 참고 사항으로 알려 주는 내용입니다 | 할당량 `L-596BEAB4`의 상향을 요청하거나 AWS Support에 문의합니다 |
| 사전 점검이나 모델 스모크 점검에서 `Model use case details have not been submitted` 또는 `AccessDeniedException` | Anthropic 사용 사례 양식을 제출하지 않았습니다. 새 계정은 이 양식을 한 번 제출해야 합니다 | Bedrock 콘솔에서 양식을 제출하고 몇 분 기다립니다 |
| `Specified ReservedConcurrentExecutions ... decreases account's UnreservedConcurrentExecution below its minimum value` | Lambda 동시성 한도가 200 미만입니다 | 할당량 `L-B99A9384`의 상향을 요청합니다 |
| Athena 워크그룹 `knoria-<id>` 또는 Cognito 도메인 `knoria-login-<id>-<account>`가 이미 있습니다 | 같은 ID를 쓰던 이전 설치의 스택은 없어졌지만 이 리소스가 남아 있습니다 | 먼저 `destroy.sh --install-id <id>`를 실행합니다. 이 명령은 도메인을 가진 사용자 풀을 삭제합니다. 워크그룹을 지우는 단계는 없으므로 남은 워크그룹은 직접 삭제합니다 |
| `install ID <id> is the install in <region>'s` | 그 ID의 워커 역할과 엣지 스택이 다른 리전의 설치에 속해 있습니다 | 다른 ID를 고릅니다 |
| 이미지를 받을 때 `toomanyrequests` | 베이스 이미지는 퍼블릭 ECR과 `ghcr.io`에서 받습니다. CodeBuild의 공유 IP 주소가 그곳의 익명 요청 한도에 걸렸습니다 | 조금 뒤에 다시 배포합니다 |
| `Your account must be verified before you can add new CloudFront resources` | 새 계정이 아직 CloudFront의 계정 확인을 거치지 않았습니다 | AWS Support에 문의한 뒤 다시 배포합니다. 이미 만들어진 스택은 업데이트만 됩니다 |
| `requires bootstrap stack version` | 계정에 이미 있는 CDK 부트스트랩이 오래되었습니다. 빌드는 기존 부트스트랩을 바꾸지 않습니다 | 계정 관리자가 `cdk bootstrap`을 실행합니다 |
| Neptune이나 VPC 안의 함수를 삭제하는 데 오래 걸립니다 | 이 리소스들의 네트워크 인터페이스가 해제되는 데 20분에서 40분이 걸릴 수 있습니다(추정) | 기다립니다. 삭제 빌드의 제한 시간은 180분입니다 |

빌드가 실패하면 `deploy.sh`가 빌드 로그의 끝부분을 보여 주고, 전체 로그를 읽는 명령도 출력합니다: `aws logs tail /aws/codebuild/knoria-<id>-codebuild-deploy --since 4h --region <region>`.

---

## 배포 아키텍처

아래 그림은 `deploy.sh`를 한 번 실행했을 때 일어나는 일을 순서대로 보여 줍니다.

```
deploy.sh (CloudShell)
  ├─ GitHub에서 배포할 소스 가져오기
  ├─ source.zip과 settings.env 업로드
  │   → s3://knoria-deploy-src-<account>-<region>/<id>/deploy/<timestamp>/
  ├─ knoria-<id>-codebuild-deploy 스택 생성
  ├─ 빌드를 시작하고 단계를 추적
  │   ↓
  │  CodeBuild (ARM, BUILD_GENERAL1_LARGE, privileged, 제한 시간 180분)
  │   ├─ PRE_BUILD: 소스를 가져와 압축 해제
  │   └─ BUILD: 배포 실행
  │       ├─ 빌드 도구 설치, 설정 읽기, 모델 스모크 점검, 웹 앱 빌드
  │       ├─ cdk bootstrap (앱의 리전과 us-east-1, 없을 때)
  │       ├─ 워커 역할 Knoria-<id>-Worker (없을 때)
  │       ├─ cdk deploy --all
  │       │   ├─ Knoria-<id>-Edge    (us-east-1)
  │       │   ├─ Knoria-<id>-Data
  │       │   ├─ Knoria-<id>-Graph
  │       │   ├─ Knoria-<id>-Ontop   (선택 사항)
  │       │   └─ Knoria-<id>-App
  │       └─ 첫 로그인 계정 → Cognito 초대 이메일
  └─ CodeBuild 스택을 삭제하고 요약 출력
```
