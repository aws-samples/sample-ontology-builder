# CloudShell 배포의 IAM 권한

`deploy.sh`·`destroy.sh`(저장소 루트)로 새 계정에 Knoria를 배포하고 지울 때 필요한
권한이다. 절차는 [DEPLOY-CLOUDSHELL.md](../../DEPLOY-CLOUDSHELL.md)에 있다.

## 누가 무엇을 하나

```
[CloudShell의 사람]  --CloudFormation-->  [CodeBuild 역할]  --cdk deploy-->  [cdk-hnb659fds-* 역할]
  deploy-user-policy.json               codebuild-policy.json            CDK bootstrap이 만든다
```

- **사람**은 소스 zip을 배포 버킷에 올리고, CodeBuild 스택을 만들고, 빌드를 따라가고,
  첫 로그인을 만든다. 권한은 `deploy-user-policy.json`이다. 리소스는 Knoria의 이름
  (`knoria-*-codebuild-*`, `knoria-deploy-src-*`, `Knoria-*`)으로 좁혔다.
- **CodeBuild 역할**은 CodeBuild 스택(`deploy-codebuild.yml`, `destroy-codebuild.yml`)이
  만든다. 둘 다 `codebuild-policy.json`과 문장 하나하나가 같다
  (`scripts/tests/test_cloudshell_deploy.py`가 세 곳이 같은지 검사한다). 바꿀 때는 세 곳을
  함께 바꾼다.
  - 하는 일: CDK bootstrap(없을 때만), worker 역할 `Knoria-<설치 ID>-Worker` 생성(없을 때만),
    model smoke(Bedrock 호출), `cdk deploy --all`, 그리고 destroy에서 스택 삭제와 스택이
    남기는 리소스 삭제.
  - AWS 관리형 `PowerUserAccess` 대신 Knoria 스택에 실제로 있는 서비스만 연다. IAM은
    `cdk-hnb659fds-*`, `Knoria-*`(설치의 worker 역할과 스택의 역할) 역할과 서비스 연결
    역할로만 좁혔다. ID 없는 운영 설치의 `text2sql-api-role`은 이 경로가 다루지 않는다.
- **CDK bootstrap 역할**: `cdk deploy`는 bootstrap의 deploy 역할을 가정하고, 리소스는
  CloudFormation 실행 역할(`cdk-hnb659fds-cfn-exec-role-*`)이 만든다. 기본 bootstrap에서
  이 역할은 `AdministratorAccess`다.

## 주의: 사람의 권한은 사실상 넓다

`deploy-user-policy.json`은 좁아 보이지만, 넓은 권한의 CodeBuild 역할을 만들고 그 역할로
빌드를 돌릴 수 있다. 그래서 이 정책을 받은 사람은 `codebuild-policy.json`의 범위만큼 계정을
바꿀 수 있다. 운영 계정에서는 이 점을 알고 부여한다.

## 실행 역할을 좁히려면 (선택, 계정 관리자)

기본 bootstrap의 실행 역할은 `AdministratorAccess`다. 좁히려면 배포 전에 계정 관리자가
`codebuild-policy.json`을 고객 관리형 정책으로 만든 뒤 두 리전을 직접 bootstrap한다.
빌드는 bootstrap이 이미 있으면 건드리지 않는다.

```bash
aws iam create-policy --policy-name knoria-cfn-exec \
  --policy-document file://docs/deployment/iam/codebuild-policy.json
for region in <APP_REGION> us-east-1; do
  npx cdk bootstrap "aws://<ACCOUNT_ID>/$region" \
    --cloudformation-execution-policies "arn:aws:iam::<ACCOUNT_ID>:policy/knoria-cfn-exec"
done
```

## 파일

| 파일 | 누구에게 | 내용 |
|---|---|---|
| `deploy-user-policy.json` | CloudShell을 쓰는 사람(IAM 사용자·역할) | CodeBuild 스택·빌드, 배포 버킷, 빌드 로그, 첫 로그인, preflight의 읽기와 짧은 모델 호출 |
| `codebuild-policy.json` | CodeBuild 역할(템플릿 두 개에 그대로 들어간다) | bootstrap, worker 역할, model smoke, 배포·삭제 |

`deploy-user-policy.json`의 `<ACCOUNT_ID>`는 대상 계정 ID로 바꾼다. `codebuild-policy.json`은
계정 자리를 `*`로 둬 그대로 쓴다(역할 이름이 Knoria의 것으로 좁혀져 있다).

## 서비스 (codebuild-policy.json의 근거)

| 서비스 | 스택 | 쓰임 |
|---|---|---|
| CloudFormation, SSM | 전부 | 스택, bootstrap 버전, 리전 간 참조(Edge → App) |
| IAM | 전부 | 함수·런타임 역할, worker 역할, 서비스 연결 역할 |
| Lambda, SQS, SNS, Step Functions, EventBridge | App, Ontop | API·worker 함수, 문서 큐, 알람 주제, 분석 상태 머신, sweep 규칙 |
| S3, OpenSearch Serverless, DynamoDB | Data, App | 산출물·데이터 레이크·문서·복사본 버킷, 문서·지식 검색 컬렉션, 테이블 (S3 Vectors는 2026-11-17 이전 설치의 남은 버킷을 지우는 데만 쓴다) |
| Athena, Glue | App | CSV·복사본 작업 그룹, 런타임이 만드는 `knoria_*`·`kcopy_*` DB(삭제 때) |
| CloudWatch, Logs | 전부 | 알람, 대시보드, 로그 그룹 |
| Secrets Manager, KMS | App | CloudFront 원점 비밀(기본 키) |
| ECR, ECR Public | App, Ontop | CDK 자산 이미지 push, 공개 기본 이미지 pull |
| EC2 (VPC) | Graph, Ontop | Neptune용 격리 VPC, 서브넷, 보안 그룹, 게이트웨이·인터페이스 엔드포인트 |
| Neptune (`rds:*`) | Graph | Neptune Serverless 클러스터 |
| ECS, Cloud Map, Route 53 | Ontop(선택) | Ontop 서비스와 사설 DNS |
| Bedrock, AgentCore | App | model smoke, steward·evaluator·answerer 런타임 |
| CloudFront, WAF, API Gateway, Cognito | Edge, App | 웹 배포(WAF는 us-east-1), HTTP API, 사용자 풀 |

## 리전

- 앱: 고른 리전 하나(`deploy.sh`가 묻거나 `--region`; [DEPLOY-CLOUDSHELL.md](../../DEPLOY-CLOUDSHELL.md)의 "리전 고르기").
- **us-east-1**: CloudFront용 WAF(`Knoria-<설치 ID>-Edge`)와 문서 임베딩 모델(Nova).
- bootstrap은 두 리전 모두 필요하다. 빌드가 없을 때 만든다.
