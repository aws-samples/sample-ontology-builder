# CloudShell로 새 계정에 배포하기

Knoria를 **비어 있는 새 AWS 계정**에 AWS CloudShell에서 배포하고 지우는 절차다. 노트북의
배포(`mise run release:deploy`, `mise run deploy-app`, [RUNBOOK.md](RUNBOOK.md))와는 다른
경로다. 그쪽 게이트는 CI 파이프라인, `deployed-app` 태그, 운영 중인 릴리스를 읽는데, 새 계정에는
그 셋이 없다. 이 경로는 무엇을 건너뛰는지 대신 적는다(아래 "건너뛰는 게이트").

`deploy.sh`는 **Bash 4 이상**이 필요하다. macOS 기본 Bash 3.2에서는 실행하지 말고
CloudShell이나 별도로 준비한 Bash 4 이상을 사용한다. 지원하지 않는 Bash는 AWS 조회나
리소스 생성 전에 오류로 종료한다.

파일:

| 파일 | 하는 일 |
|---|---|
| `deploy.sh` | 소스 업로드, 설정 작성, CodeBuild 스택 생성, 빌드 추적, 스택 삭제, 첫 로그인 생성 |
| `deploy-codebuild.yml` | 배포 CodeBuild 프로젝트(ARM, LARGE, privileged, 180분) |
| `scripts/cloudshell/build-deploy.sh` | CodeBuild 안의 배포: 도구 설치, model smoke, 웹 빌드, bootstrap, worker 역할, `cdk deploy --all` |
| `destroy.sh`, `destroy-codebuild.yml` | 삭제 CodeBuild(ARM, SMALL) 생성과 추적 |
| `scripts/cloudshell/build-destroy.sh` | CodeBuild 안의 삭제: 스택과 스택이 남기는 리소스 |
| `preflight.sh` | 읽기 전용 점검(리전의 서비스, 권한, Bedrock, 할당량, bootstrap, 설치 ID의 이름과 남은 이름, 같은 리전의 다른 설치) |
| `scripts/cloudshell/region.sh` | 세 스크립트가 함께 쓰는 리전 고르기, 리전 메뉴, 리전에 필요한 서비스 목록, 설치 ID 묻기와 고르기 |
| `scripts/cloudshell/install.sh` | 설치 ID 규칙, 기본 ID(리전 약칭), 설치의 이름(`install_names`), 리전의 설치 찾기. 빌드 둘도 쓴다 |
| `docs/deployment/iam/` | 사람과 CodeBuild 역할의 IAM 정책, 그 근거 |

## 왜 CodeBuild인가

- CloudShell에는 Docker가 없다. AgentCore 런타임 3개(steward, evaluator, answerer)와 이미지
  Lambda 2개(OCR, 문서 변환), 선택한 Ontop 이미지를 빌드해야 한다. 모두 arm64라 ARM
  CodeBuild에서 그대로 빌드한다.
- `deploy.sh`가 GitHub에서 지정한 브랜치나 태그를 받아 해당 커밋을 압축하고 이 계정의
  S3 배포 버킷(`knoria-deploy-src-<계정>-<리전>`)에 올린다. CodeBuild는 여기서 소스를 읽는다.
- 첫 배포는 60–90분 걸린다. CloudShell 세션은 입력 없이 20–30분 지나면 끝나지만,
  CodeBuild 빌드는 계속 돈다(아래 "세션이 끊기면").

## 사전 준비 (새 계정)

1. **리전과 설치 ID.** 앱은 고른 리전 하나에 간다(아래 "리전 고르기"). 리전과 상관없이
   `us-east-1`에 가는 것은 둘이다: CloudFront용 WAF(`Knoria-<ID>-Edge`, CloudFront가
   us-east-1의 web ACL만 받는다)와 문서 임베딩 모델 Nova(us-east-1에만 있다). preflight가 고른 리전에
   스택이 쓰는 서비스가 다 있는지 확인한다. 설치 ID는 리전 다음에 묻는다(아래 "설치 ID").
2. **CodeBuild 할당량.** "Concurrently running builds for ARM/Large environment"
   (`L-596BEAB4`)와 ARM/Small(`L-5ED1D25B`)이 1 이상이어야 한다. 새 계정은 콘솔에 1로
   보여도 첫 빌드가 `Cannot have more than 0 builds in queue`로 거절되는 일이 있다. 그때는
   Service Quotas에서 ARM/Large 증가를 요청하거나 AWS Support에 연다.
3. **Lambda 동시 실행.** 스택이 함수들에 예약 동시성을 둔다(합계는 preflight가 소스에서
   센다, 지금 100). Lambda는 100을 예약하지 않고 남기므로 계정 한도가 그 합 + 100 이상이어야
   한다. 새 계정의 한도가 10인 경우가 있다: `L-B99A9384` 증가를 요청한다.
4. **Bedrock 모델.** 앱은 Claude만 쓴다: `global.anthropic.claude-sonnet-5-5`(기본),
   `global.anthropic.claude-opus-5-5`, `global.anthropic.claude-haiku-5-5`. 문서 임베딩은
   `amazon.nova-2-multimodal-embeddings-v1:0`(us-east-1)이다. 새 계정에서 Anthropic 모델은
   Bedrock 콘솔에서 **처음 사용 양식(use case)**을 한 번 제출해야 부를 수 있다. preflight가
   각 모델에 짧은 합성 문장을 한 번 보내 확인한다.
5. **IAM.** CloudShell을 쓰는 사람에게 `docs/deployment/iam/deploy-user-policy.json`(또는
   관리자 권한)을 준다. 그 정책이 사실상 넓은 이유는
   [iam/README.md](deployment/iam/README.md)에 있다.
6. **비용.** 쓰기 전 고정비는 Neptune Serverless(최소 1 NCU)와 WAF로 월 약 $140–160이다.
   Ontop을 켜면 약 $100가 더 든다([DEPLOY-STAGES.md](DEPLOY-STAGES.md)).

## 배포

1. 설치할 AWS 계정의 콘솔에서 CloudShell을 열고 Knoria 저장소를 복제한다. 비공개 저장소라면
   먼저 CloudShell에서 저장소를 읽을 수 있는 GitHub 계정으로 Git을 인증한다.

   ```bash
   git clone --depth 1 --branch main https://github.com/aws-samples/sample-ontology-builder.git
   cd sample-ontology-builder
   ```

2. 점검한다(읽기 전용, 모델 호출 4번). 리전과 설치 ID를 묻는다(아래 "리전 고르기", "설치 ID").

   ```bash
   bash deploy.sh --preflight
   ```

   `[FAIL]`이 있으면 고친 뒤 다시 돌린다. 시뮬레이션 권한(`iam:SimulatePrincipalPolicy`)이
   없으면 그 부분만 건너뛰고 나머지는 계속한다.

3. `you@example.com`을 첫 관리자의 이메일 주소로 바꿔 배포한다. 리전과 설치 ID를 묻고,
   설치 ID·리전·설정·스택 목록·worker 역할을 보여 준 뒤 `y`를 받으면 시작한다.

   ```bash
   bash deploy.sh --source 'https://github.com/aws-samples/sample-ontology-builder.git#main' --admin-email you@example.com
   ```

   끝나면 설치 ID, 리전, 스택 이름, 고객 역할이 신뢰할 worker 역할 ARN, 앱 URL, 첫
   로그인(사용자 이름과 임시 비밀번호)을 출력한다. `--admin-email`을 주지 않으면 물어본다(새
   설치는 꼭 받는다. 다시 배포할 때는 Enter로 건너뛴다). 첫 로그인은 빌드가 스택을 올린 뒤
   만들고(`scripts/cloudshell/build-deploy.sh` 8단계, 이미 있으면 그대로 둔다), Cognito가 그
   메일로 초대장(앱 주소, 사용자 이름, 임시 비밀번호)을 보낸다. 그래서 CloudShell 세션이
   중간에 끝나도 메일은 온다. 임시 비밀번호는 모든 설치에서 `TempPass123!`이고, 첫 로그인에서
   새 비밀번호로 바꿔야 들어간다. 쓰지 않으면 7일 뒤 만료된다. 앱 URL과 메일을 아는 사람이
   먼저 로그인할 수 있으니 메일이 오면 바로 로그인한다. 알람 메일(`KNORIA_ALARM_EMAIL`, 기본은 `--admin-email`)로 온 SNS 구독
   확인을 누른다.

위 명령은 배포 시점에 GitHub의 `main`을 다시 받아 배포한다. 빌드는 받은 커밋 ID를 함수의
`KNORIA_COMMIT`에 기록한다.

### 주요 옵션

| 옵션 | 기본 | 뜻 |
|---|---|---|
| `--source LOCATION` | 묻는다 | `https://github.com/aws-samples/sample-ontology-builder.git#main`처럼 배포할 GitHub URL과 브랜치 또는 태그를 지정한다. `git archive`로 만든 로컬 zip 파일이나 해당 파일의 S3 주소도 지원한다 |
| `--admin-email`, `--admin-username` | 묻는다, 메일의 `@` 앞 | 첫 로그인. 빌드가 만들고 Cognito가 초대 메일(앱 주소, 임시 비밀번호 `TempPass123!`)을 보낸다. 첫 로그인에서 바꾼다. 이미 있으면 그대로 둔다 |
| `--env-file FILE` | 없음 | `KNORIA_NAME=value` 줄로 기본 설정을 덮는다(local.env 형식, `KNORIA_INITIAL_*`는 무시) |
| `--mcp-allowed-origins` | 빈 값 | MCP 브라우저 origin. 빈 값은 모두 거절 |
| `--alarm-email` | `--admin-email` | 알람 메일 |
| `--with-ontop` | 끔 | `Knoria-Ontop`도 배포(`KNORIA_ONTOP=1`) |
| `--search-backend` | 묻는다(기본: `s3vectors`) | 검색 인덱스. `s3vectors`(S3 Vectors: 관리형, 쓴 만큼 과금, 띄워 둘 것 없음), `lancedb`(S3 Express One Zone, 쉬는 동안 비용 없음) 또는 `opensearch`(OpenSearch Serverless, 켜져 있는 동안 시간당 약 $0.59). 이미 배포된 설치는 지금 쓰는 쪽이 기본. 주면 묻지 않는다 |
| `--skip-model-smoke 이유` | 돌린다 | model smoke를 건너뛴다(이유 필수) |
| `--ci-skip-reason 이유` | 아래 | CI를 기다리지 않는 이유 |
| `--region` | 묻는다 | 앱 리전. 주면 묻지 않는다(터미널 없이 돌릴 때) |
| `--install-id` | 묻는다(기본: 리전 약칭) | 설치 ID. 주면 묻지 않는다(아래 "설치 ID") |
| `--yes` | 묻는다 | 확인 없이 진행 |

### 기본 설정

`deploy.sh`가 배포 버킷에 `settings.env`로 쓰고, 빌드가 `KNORIA_*` 이름만 읽어 환경에 넣는다
(평가하지 않는다). 기존 계정에서 한 릴리스씩 켜 온 스위치는 켠다. 새 계정에는 되돌아가 읽어야
할 이전 릴리스가 없기 때문이다.

```
KNORIA_SPLIT_QUESTIONS=1
KNORIA_STOP_QUESTIONS=1
KNORIA_ANSWER_STREAM=1
KNORIA_REALTIME=1
KNORIA_FILE_UPLOADS=1
KNORIA_SOURCE_CONTEXT=1
KNORIA_AGENT_CHAT=1
KNORIA_SOURCE_MANIFEST_WRITES=1
KNORIA_MEMBERSHIP_WRITES=1
KNORIA_MEANING_WRITES=1
KNORIA_JOIN_WRITES=1
KNORIA_MCP_ALLOWED_ORIGINS=
```

그 밖의 설정(`KNORIA_ERASE_REDRIVE`, `KNORIA_ORIGIN_CHECK`, `KNORIA_DOCUMENT_LANES`,
`KNORIA_KNOWLEDGE_REVIEW_MODE` 등)은 쓰지 않아 코드의 기본값을
따른다. `KNORIA_TRUSTED_ROLES`는 비어 있다: 새 계정의 고객 연결은 모두 External ID를 쓴다.
바꾸려면 `--env-file`을 쓴다.

웹 로그인 client의 callback과 logout URL은 앱 URL 하나다. 노트북 개발 서버
(`http://localhost:4400`)는 설치 ID가 없는 운영 설치에만 등록된다.

### 원격 MCP

원격 MCP(`/api/mcp`)는 기본으로 켜진다. 토큰은 Knoria가 직접 발급하고, 에이전트(Claude,
Codex 등)는 동적 등록(DCR)이나 client 문서(CIMD)로 자기 callback을 알리므로 설치에서 정할
callback은 없다. Knoria 로그인 뒤 돌아오는 주소는 앱 URL의 `/mcp/callback`이다.
끄려면 `--env-file`에 다음을 적고 다시 배포한다. 끄면 원격 엔드포인트(함수, 라우트, OAuth
client, `McpUrl` 등 출력)를 만들지 않고, 웹의 질문(같은 MCP를 서버 안에서 부른다)과 stdio
`knoria-mcp`는 그대로 쓴다.

```
KNORIA_REMOTE_MCP=0
```

`bash deploy.sh --info`가 켜져 있으면 MCP URL과 client ID를, 아니면 꺼져 있다고 출력한다.

### 건너뛰는 게이트

| 노트북 게이트 | 이 경로 | 이유 |
|---|---|---|
| CI 녹색(`deploy-release.sh`, `ci_status.py`) | 기다리지 않는다. `KNORIA_CI_SKIP`에 이유를 쓰고 빌드 로그에 `CI NOT AWAITED for <커밋>: <이유>`를 남긴다 | CloudShell 배포는 GitHub 소스의 CI 상태를 조회하지 않는다. 기본 이유는 `CloudShell install: no CI pipeline for this source` |
| `deploy_approval.py`(`broadening`, 또는 보안 diff 행이 있는 `never`) | `cdk deploy --require-approval never` | CodeBuild에는 터미널이 없고, 새 계정에는 비교할 `deployed-app` 태그가 없다. `deploy.sh`의 확인(`y`)이 모든 스택의 IAM 승인이다 |
| `deploy_env_check.py`, `deploy_lineage.py` | 돌리지 않는다 | 둘 다 배포된 Knoria-App을 읽는다. 새 계정에는 없다 |
| `cdk diff` 검사(분할 플래그, Cognito 교체) | 돌리지 않는다 | 새로 만드는 스택이다. 다시 배포할 때도 이 경로는 위 검사를 하지 않으니, 운영 중인 계정의 갱신은 노트북 경로로 한다 |
| model smoke | **돌린다**(`scripts/model_smoke.py`, 약 20회 호출, 1분 미만) | 이 계정의 Bedrock 접근을 실제 요청으로 확인한다. 실패하면 배포 전에 멈춘다 |

### 빌드가 하는 일

`scripts/cloudshell/build-deploy.sh`:

1. mise.toml의 node 메이저와 uv 버전, package.json의 pnpm 버전을 설치한다(node·uv는 공개
   SHA-256으로 확인).
2. 설정을 읽고, CI를 기다리지 않는다고 적는다.
3. model smoke(`uv sync --all-packages --frozen` 뒤). 컨테이너 자격 증명을
   `knoria-codebuild` 프로필로 읽는다(`scripts/model_account.py`가 프로필을 요구한다).
4. `pnpm install --frozen-lockfile`, 웹 빌드.
5. 이 리전과 us-east-1의 CDK bootstrap. 이미 있으면 그대로 둔다(다른 앱과 함께 쓸 수 있다).
6. worker 역할 `Knoria-<ID>-Worker`가 없으면 만든다(Lambda 신뢰, 태그
   `knoria:created-by=cloudshell-deploy`, `knoria:install=<ID>`, `knoria:region=<리전>`). App
   스택은 이 역할을 이름으로 가져온다. 고객 계정이 이 이름을 신뢰하기 때문이다. 정책은 모두
   스택이 붙인다. 이 역할이나 edge 스택이 다른 리전 설치의 것(태그)이면 아무것도 배포하지 않고
   멈춘다.
7. `cdk deploy --all`: Knoria-<ID>-Edge(us-east-1), Knoria-<ID>-Data, -Graph, (-Ontop),
   -App을 의존 순서대로, 동시 3개. 스택마다 태그 `knoria:install=<ID>`,
   `knoria:region=<리전>`이 붙고, 태그를 받는 리소스에 전파된다.

기존 설치를 갱신하려면 CloudShell에서 처음 복제한 `main` 체크아웃으로 이동해
`git pull --ff-only origin main`으로 배포 스크립트를 갱신한다. 변경 내용을 검토한 뒤
`bash deploy.sh --source 'https://github.com/aws-samples/sample-ontology-builder.git#main'`을
실행하고 처음과 같은 리전·설치 ID를 고른다.

### 리전 고르기

`deploy.sh`, `destroy.sh`, `preflight.sh`는 같은 방식으로 리전을 정한다
(`scripts/cloudshell/region.sh`):

1. `--region REGION`을 주면 그 리전이다. 묻지 않는다.
2. 아니고 터미널이면 번호 메뉴로 묻는다. 기본값(Enter)은 이 CloudShell 세션의 리전
   (`AWS_REGION`, 없으면 `AWS_DEFAULT_REGION`; CloudShell은 콘솔의 리전으로 둘 다 둔다)이다.
   `destroy.sh`는 메뉴의 리전에서 Knoria-App이나 Knoria-Data를 찾아 그 리전을 기본값으로 둔다.
   메뉴에 없는 리전은 이름을 쳐서 고른다(preflight가 확인한다).
3. 터미널이 없으면 세션의 리전이고, 그것도 없으면 `--region`을 달라며 멈춘다.

고른 리전은 확인 화면과 끝의 요약에 나온다. `--info`, `--follow`도 같은 방식이라, 다른
리전에 배포했으면 그 리전을 고르거나 `--region`으로 준다. 활성화하지 않은 opt-in 리전이면
아무것도 만들기 전에 멈춘다.

메뉴의 리전은 스택이 쓰는 서비스(`KNORIA_REGION_SERVICES`: AgentCore, OpenSearch Serverless, Neptune,
Bedrock, Athena, Glue, CodeBuild 등)가 모두 있고, 앱의 Claude 추론 프로파일이 활성이며,
Neptune Serverless(`graph-stack.ts`의 엔진 버전)를 만들 수 있는 곳이다(2026-10-28에 읽음):
ap-northeast-2, ap-northeast-1, ap-south-1, ap-southeast-1, ap-southeast-2, us-east-1,
us-east-2, us-west-2, ca-central-1, sa-east-1, eu-central-1, eu-west-1, eu-west-2, eu-west-3,
eu-north-1. preflight의 "0. The region"이 고른 리전에서 같은 것을 다시 확인하고, 빠진
서비스를 이름으로 적어 실패한다.

빌드는 CodeBuild 프로젝트가 있는 리전(고른 리전)의 `AWS_REGION`을 `CDK_DEFAULT_REGION`으로
넘기고, `packages/infra/main.ts`는 그 값으로 Knoria-Data·Graph·Ontop·App을 만든다. 인프라의
ARN, 엔드포인트, 추론 프로파일 ARN은 모두 스택의 리전에서 만든다. 고정된 리전은 edge 스택의
us-east-1과 Nova 임베딩의 us-east-1뿐이다. 노트북 경로(`mise run release:deploy`)는 mise.toml의
`AWS_REGION = "ap-northeast-2"`로 전과 똑같이 합성한다.

### 설치 ID

한 계정에 Knoria를 여러 개 설치할 수 있다. 한 리전에 여럿이어도 된다. 설치마다 **설치 ID**가
있고, 다른 설치와 겹칠 수 있는 이름은 모두 그 ID를 담는다(`packages/infra/stacks/install-names.ts`,
스크립트 쪽은 `scripts/cloudshell/install.sh`).

- **규칙.** 소문자와 숫자, 첫 글자는 소문자, 2–12자. `app`, `data`, `graph`, `ontop`, `edge`,
  `copy`, `worker`, `codebuild`, `deploy`, `login`은 쓰지 않는다(Knoria의 이름에 쓰는 말).
  Cognito가 `aws`, `amazon`, `cognito`가 든 로그인 도메인을 거절하므로 그런 ID도 거절한다.
- **기본값**은 리전 약칭이다: ap-northeast-2 `apne2`, us-west-2 `usw2`, eu-central-1 `euc1`,
  us-east-1 `use1`. 리전에 설치를 하나만 두면 Enter로 충분하다. 둘째부터는 다른 ID를 친다.
- **묻는 때.** `deploy.sh`와 `preflight.sh`는 리전 다음에 묻는다(`--install-id`를 주면 묻지
  않는다, 터미널이 없으면 기본값). 고른 리전에 그 ID의 스택이 이미 있으면 그렇다고 말하고
  "1) 이 설치를 갱신 2) 다른 ID 3) 그만"을 묻는다(`--yes`나 터미널 없음은 갱신). 그 ID의 worker
  역할이나 edge 스택이 다른 리전 설치의 것이면(태그 `knoria:region`) 거절한다. 둘은 계정에
  하나뿐인 이름이기 때문이다.
- `destroy.sh`, `deploy.sh --info`, `--follow`는 고른 리전에서 찾은 설치 중에서 고른다
  (하나면 그것, 여럿이면 메뉴, `--install-id`로 지정).
- **ID 없는 설치**는 노트북 경로(`mise run release:deploy`)의 운영 설치 하나뿐이다. 그 이름은
  전과 바이트 단위로 같다(`KNORIA_INSTALL_ID`가 없으면 합성한 템플릿이 같다). CloudShell
  스크립트는 이 설치를 배포하지도, 지우지도, 이름으로 고르지도 않는다(같은 리전에 있으면
  알려만 준다).

설치 ID `<id>`가 정하는 이름(ID 없는 운영 설치의 이름과 함께):

| 무엇 | 범위 | 설치 ID가 있을 때 | ID 없는 설치 |
|---|---|---|---|
| 스택 | 리전(Edge는 us-east-1) | `Knoria-<id>-Edge`, `-Data`, `-Graph`, `-Ontop`, `-App` | `Knoria-Edge`, `Knoria-Data`, … |
| worker 역할(고객 역할이 신뢰) | 계정 | `Knoria-<id>-Worker` | `text2sql-api-role` |
| CloudWatch 대시보드 | 계정 | `Knoria-<id>` | `Knoria` |
| CloudFront 응답 헤더 정책, origin access control | 계정 | CDK가 스택 이름으로 짓는다(`Knoria<id>App…`) | 같은 방식(`KnoriaApp…`) |
| Cognito 로그인 도메인 | 리전 전체(계정 너머) | `knoria-login-<id>-<계정>` | `knoria-login-<계정>` |
| Athena 작업 그룹 | 리전 | `knoria-<id>`, `knoria-<id>-copy` | `knoria`, `knoria-copy` |
| AgentCore 런타임 | 리전 | `knoria_<id>_steward`, `_evaluator`, `_answerer` | `knoria_steward`, … |
| 런타임이 만드는 Glue DB | 리전 | `knoria<id>_*`(CSV·파일), `kcopy<id>_*`(창고 복사) | `knoria_*`, `kcopy_*` |
| 앱 지표의 CloudWatch namespace(알람이 읽는다) | 리전 | `Knoria/<id>` | `Knoria` |
| Ontop의 private DNS namespace | VPC | `knoria-<id>.internal` | `knoria.internal` |
| 함수·역할·버킷·테이블·로그 그룹·state machine·SNS·알람·Neptune·OpenSearch Serverless 컬렉션 | | CloudFormation이 스택 이름으로 짓는다(`Knoria-<id>-App-…`, `knoria-<id>-data-…`) | 같은 방식 |
| cross-region export(SSM) | 리전 | CDK가 스택 이름으로 짓는다(`/cdk/exports/Knoria-<id>-App/…`) | 같은 방식 |
| CodeBuild 스택·프로젝트·로그 | 리전 | `knoria-<id>-codebuild-deploy`, `-destroy` | (없다: 노트북 경로) |
| 배포 버킷 | 계정·리전 | `knoria-deploy-src-<계정>-<리전>`(설치들이 함께 쓰고, 키는 `<id>/deploy/…`, `<id>/destroy/…`) | (없다) |

- Glue 접두사는 ID 없는 설치의 것(`knoria_`, `kcopy_`)으로 시작하지 않고, ID에 `_`가 없어 한
  설치의 접두사가 다른 설치의 접두사로 시작하지도 않는다. 그래서 어느 설치의 IAM 허용(Glue
  ARN)도, 삭제도 다른 설치의 DB에 닿지 않는다. 앱은 접두사와 namespace를 스택이 넣는 환경
  (`KNORIA_CSV_DATABASE_PREFIX`, `KNORIA_COPY_DATABASE_PREFIX`, `KNORIA_METRIC_NAMESPACE`,
  `application/install_names.py`)에서 읽는다. ID 없는 설치에는 이 셋이 없고 코드의 기본값이
  그 설치의 이름이다.
- **고객 역할의 신뢰.** 설치에 연결하는 고객 계정의 역할은 그 설치의 worker 역할
  `arn:aws:iam::<계정>:role/Knoria-<id>-Worker`를 신뢰한다. 다른 설치에 쓰던 신뢰는 거절된다.
  배포 요약과 `deploy.sh --info`가 이 ARN을 출력한다.
- CDK bootstrap(`CDKToolkit`)은 리전마다 하나이고 설치들이 함께 쓴다. 배포도 삭제도
  bootstrap은 건드리지 않는다.

## 정보 보기

```bash
bash deploy.sh --info
```

설치를 고르고(리전의 설치가 하나면 그것, `--install-id`) 설치 ID, 앱 URL, worker 역할 ARN,
사용자 풀, MCP URL과 client ID(원격 MCP가 꺼져 있으면 그렇다고)를 출력한다. 임시 비밀번호는
출력하지 않는다.

## 세션이 끊기면

- **Ctrl-C**: 빌드를 멈추고 CodeBuild 스택을 지운다. cdk가 배포하던 스택은 CloudFormation이
  스스로 마치거나 되돌린다. 가라앉은 뒤 다시 배포한다.
- **CloudShell 세션 종료**(입력 없이 20–30분): 빌드는 계속 돌고, 첫 로그인도 빌드가 만들어
  메일로 보낸다. 남는 것은 CodeBuild 스택뿐이다. CloudShell을 다시 열고 이어 받으면 빌드가
  끝난 뒤 그 스택을 지운다.

  ```bash
  cd sample-ontology-builder && bash deploy.sh --follow --region <리전> --install-id <ID>
  ```

- 빌드가 도는 동안 `deploy.sh`를 다시 실행하면 두 번 시작하지 않고 `--follow`를 안내한다.
- 빌드 로그는 `/aws/codebuild/knoria-<ID>-codebuild-deploy`에 30일 남는다.

## 삭제

```bash
bash destroy.sh                     # 설치 하나 전부 (설치 ID를 입력해 확인)
bash destroy.sh --keep-data         # 앱만. Data, Graph, 사용자 풀, Glue DB, worker 역할은 남는다
bash destroy.sh --install-id acme   # 고르지 않고 이 설치
```

리전을 묻고(Knoria 설치가 있는 리전이 기본값), 그 리전의 설치를 고른다(하나면 그것, 여럿이면
메뉴). 같은 리전의 다른 설치와 ID 없는 운영 설치는 "건드리지 않는다"고 알려 준다. 삭제
CodeBuild(`knoria-<ID>-codebuild-destroy`)가 `scripts/cloudshell/build-destroy.sh`를 돌린다.
소스는 필요 없다(`destroy.sh`가 그 파일과 `install.sh`를 배포 버킷의 `<ID>/destroy/…`에 올린다).
스택은 cdk destroy와 같은 역순으로 CloudFormation이 직접 지운다(합성하지 않으니 웹 빌드나 배포
때 설정이 필요 없다).

**고른 설치의 것만** 지운다. 스택은 이름(`Knoria-<ID>-…`)과 태그(`knoria:install=<ID>`,
`knoria:region=<리전>`)가 둘 다 맞을 때만 지우고, 태그가 다르면 남기고 실패로 알린다.

1. Knoria-<ID>-App, -Ontop, 그리고 앱이 지워지면 -Edge(us-east-1).
2. Neptune 클러스터(삭제 보호 해제, 최종 스냅샷 없음), -Graph. 클러스터는 Retain이고 그
   서브넷·보안 그룹이 Graph 스택의 것이라 먼저 지운다.
3. -Data, 그리고 스택이 남긴 것: DynamoDB 테이블(삭제 보호 해제), S3 버킷 4개(모든 버전과 삭제
   마커), 2026-11-17 이전 설치에 남은 S3 Vectors 버킷과 인덱스(기록이 없으면 이름 `knoria-<id>-data-`로).
   검색 컬렉션(OpenSearch Serverless)은 -Data와 함께 지워진다.
4. Cognito 사용자 풀(삭제 보호 해제, 도메인 먼저). 그 설치의 모든 로그인이 사라진다.
5. 런타임이 만든 Glue DB `knoria<ID>_*`, `kcopy<ID>_*`.
6. 로그 그룹(`Knoria-<ID>-*`, `/aws/lambda/Knoria-<ID>-*`, `/aws/bedrock-agentcore/runtimes/knoria_<ID>_*`,
   `/aws/codebuild/knoria-<ID>-codebuild-*` 등, 고른 리전), us-east-1에서는 지운 edge 스택의 함수
   로그(`/aws/lambda/Knoria-<ID>-Edge-*`)만. 접두사가 ID 뒤에서 `-`나 `_`로 끝나 ID가 이 ID로
   시작하는 다른 설치(`ab`와 `abc`)의 것에 닿지 않는다.
7. worker 역할 `Knoria-<ID>-Worker`: `deploy.sh`가 이 설치에 만든 것(태그 셋)일 때만,
   `--keep-data`가 아닐 때만. 고객 역할은 역할의 고유 ID를 신뢰하므로, 지웠다가 같은 이름으로
   다시 만든 역할은 그들의 신뢰를 잃는다.

Retain된 리소스는 그 설치 스택의 리소스 목록으로 찾고, 스택이 이미 지워졌으면 그
`aws:cloudformation:stack-name` 태그로 찾는다. CDKToolkit, bootstrap 이미지 저장소, 다른 설치,
다른 프로젝트는 건드리지 않는다. 실패한 것은 이름을 출력하고 종료 코드 1로 끝난다. 다시
돌리면 이미 지워진 것은 건너뛴다.

배포 버킷은 남는다(리전의 설치들이 함께 쓴다). `--purge-deploy-bucket`은 이 설치의 파일
(`<ID>/`)을 지우고, 다른 설치의 파일이 없으면 버킷도 지운다.

## 처음 실행에서 알려진 문제

- **`Cannot have more than 0 builds in queue`**: 새 계정의 CodeBuild 할당량. 위 사전 준비 2.
- **`Model use case details have not been submitted`, `AccessDeniedException`(preflight나 model
  smoke)**: Anthropic 처음 사용 양식. 제출 뒤 몇 분 기다린다.
- **`Specified ReservedConcurrentExecutions … decreases account's UnreservedConcurrentExecution
  below its minimum value`**: Lambda 동시 실행 한도. 사전 준비 3.
- **Athena 작업 그룹 `knoria-<ID>` 또는 Cognito 도메인 `knoria-login-<ID>-<계정>`이 이미 있다**:
  스택 없이 남은 같은 ID의 이전 설치. `destroy.sh --install-id <ID>`를 먼저 돌린다(preflight가
  알려 준다).
- **`install ID <ID> is the install in <리전>'s`**: 그 ID의 worker 역할과 edge 스택은 다른 리전
  설치의 것이다. 다른 ID를 고른다.
- **`toomanyrequests` 이미지 pull**: 기본 이미지는 모두 public ECR(Ontop은 Amazon Corretto)과
  ghcr.io에서 받는다. Docker Hub에서 받는 이미지는 없다. CodeBuild의 공유 IP가 익명 한도에
  걸리면 잠시 뒤 다시 배포한다.
- **`Your account must be verified before you can add new CloudFront resources`**: 새 계정의
  CloudFront 확인. AWS Support에 열고, 풀린 뒤 다시 배포한다(이미 만든 스택은 갱신만 한다).
- **bootstrap 버전이 낮다**(`requires bootstrap stack version`): 계정에 이미 있던 bootstrap이
  오래됐다. 빌드는 기존 bootstrap을 바꾸지 않는다. 계정 관리자가 `cdk bootstrap`으로 올린다.
- **Neptune·VPC Lambda 삭제가 오래 걸린다**: 함수의 네트워크 인터페이스가 풀리는 데 20–40분
  걸릴 수 있다. 삭제 빌드는 180분까지 기다린다.
