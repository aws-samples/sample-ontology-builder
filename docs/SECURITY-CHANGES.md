# 보안 변경 기록

우리 계정의 IAM·네트워크·신뢰 관계를 바꾼 배포마다, 배포 전에 확인한 보안 diff와 승인을 남긴다.
`KNORIA_APPROVAL=never` 배포는 이 파일에 `보안 diff` 항목이 배포된 커밋 이후로 새로 생겼을 때만 허락된다
(`scripts/deploy_approval.py`). 새 항목은 맨 아래에 붙인다.

2026-11-19까지의 항목은 `docs/PROGRESS.md`(지금은 로컬 문서)에서 옮겼다. 각 제목은 그 기록이 있던 작업 구간이다.

### 2026-09-28

- 첫 Edge/App 배포만 `--require-approval never` — 보안 diff를 검토 세션이 확인: 크로스 리전 export 커스텀 리소스 Role 2개와 `/cdk/exports/*` SSM 권한뿐 — –
- 절차: `--require-approval never`를 쓰기 전에는 늘 그 보안 diff를 이 표에 붙인다 — 사람이 없는 동안의 예외는 기록이 곧 승인 — –
- 릴리스 2(d83ffe4) App 배포의 보안 diff, `--require-approval never` 한 번(사용자 승인): `+ ${AnalysisWorker.Arn} Allow lambda:InvokeFunction Principal Service:events.amazonaws.com Condition ArnLike AWS:SourceArn ${EraseRedrive.Arn}`. 그 밖의 IAM 변경 없음. Knoria-Ontop은 Translator 코드뿐(broadening 없음) — erase-redrive의 30분 규칙(EventBridge `EraseRedrive`)이 worker의 `redrive_erasures`를 부른다. 규칙 ARN으로만 호출할 수 있다. 첫 배포는 dry_run(`KNORIA_ERASE_REDRIVE` 기본값)이라 아무것도 지우지 않는다 — 규칙 비활성화(`aws events disable-rule`) 또는 `KNORIA_ERASE_REDRIVE=off`; 전체는 `rollback-to 1045948`
- 릴리스 3(d6578a4) App 배포의 보안 diff(`--require-approval never` 한 번이 필요): 새 역할 `CsvScopedReader`(신뢰: 111122223333의 text2sql-api-role만). 권한: athena Start/Get/GetResults/Stop QueryExecution·GetWorkGroup(workgroup knoria), glue GetDatabase/GetTable/GetTables/GetPartitions, 데이터 레이크 s3 GetObject*/GetBucket*/List*, athena-results/* 에만 Put*/Abort*. worker 역할(text2sql-api-role, DbAccessRolePolicy)에 `sts:AssumeRole` on `${CsvScopedReader.Arn}` 추가. 고객 쪽 역할 변경 없음. Knoria-Ontop 차이 없음 — engine-scope: 범위가 있는 멤버의 CSV 쿼리를 테이블 범위 세션 정책으로 좁힌 이 역할로 실행해, 범위를 AWS가 강제한다(앱 방화벽은 두 번째 벽). 범위가 있는 멤버는 0명. 배포 뒤 `knoria_ops scope-probe`로 안=read, 밖=refused를 확인, 밖이 거절되지 않으면 `KNORIA_SCOPE_ENGINE=false` — `rollback-to c4e03f4` 또는 `KNORIA_SCOPE_ENGINE=false`
- API 원점 우회 차단(ops#6, 리뷰 전·배포 전) 보안 diff: `+ AWS::SecretsManager::Secret OriginVerify`(생성된 48자, 우리 계정). CloudFront `/api/*` 원점에 사용자 지정 헤더 `x-knoria-origin`(값은 그 비밀의 CloudFormation 동적 참조, 템플릿에는 값 없음). ApiFunction 환경에 `KNORIA_ORIGIN_SECRET`(같은 동적 참조)와 `KNORIA_ORIGIN_CHECK`, 예약 동시성 50(14일 실측 최대 14, p99 0.54초), 스테이지 버스트 100 → 50(버스트·초당 한도 ≤ 예약). IAM 변경 없음(Lambda가 비밀을 읽지 않고 배포 때 해석된 값을 받는다). 고객 쪽 변경 없음 — execute-api 주소를 아는 사람은 CloudFront와 WAF를 건너뛰고 API Lambda를 직접 불렀다. 이제 Lambda 진입점(lambda_handler)이 헤더를 상수 시간으로 비교해 없거나 다르면 403으로, 앱에 닿기 전에 거절한다. 헤더는 앱으로 넘기지 않는다. 첫 배포는 `KNORIA_ORIGIN_CHECK=report`(거절 없이 `origin.unverified` 로그만)로 CloudFront와 Lambda의 반영 순서 사이 403을 피하고, 로그 0을 확인한 뒤 기본값 enforce로 다시 배포한다 — `KNORIA_ORIGIN_CHECK=off`로 배포(검사 없음), 전체는 `rollback-to`. 교체 절차와 남는 위험(스테이지 한도는 공유)은 docs/RUNBOOK.md
- IAM 좁히기(RUNS_AS 뒤, 리뷰 전·배포 전) 보안 diff, **줄이기만 한다**: API·worker 역할에서 `bedrock:InvokeModelWithResponseStream`(스트리밍은 steward만 쓴다), `dynamodb:DescribeTable`·`GetRecords`·`GetShardIterator`(CDK grantReadWriteData가 넣는 것으로, 스트림도 테이블 설명도 부르지 않는다), API의 `dynamodb:Scan`(API 경로 어디에도 없다), 세 버킷의 `s3:PutObjectLegalHold`·`PutObjectRetention`·`PutObjectTagging`·`PutObjectVersionTagging`(CDK grantReadWrite가 넣는 것)을 뺀다. 더하는 것은 없다. 부르는 쪽이 아니라 서비스가 대신 쓰는 권한은 목록에 적는다: Athena 쿼리의 `athena:GetWorkGroup`·`glue:GetDatabase`·`glue:GetTable`·`glue:GetPartitions`·`s3:GetBucketLocation`, 여러 부분 업로드의 `s3:AbortMultipartUpload`. steward·그래프 로더 역할은 이번 범위 밖이다 — docs/aws-calls.txt에 없는 권한은 그 역할이 아무 이유 없이 갖는 권한이다. 새 infra 검사가 그런 권한을 막는다(CDK가 자기 구성 요소에 넣는 X-Ray와 Lambda 로그는 이름으로 예외를 둔다) — 빠진 권한이 드러나면 AccessDenied가 난다. 그 줄을 목록과 CDK에 다시 넣어 배포하고, 전체는 `rollback-to`
- IAM 좁히기 2(steward·그래프 로더, 리뷰 전·배포 전) 보안 diff, **줄이기만 한다**: 그래프 로더는 dynamodb GetItem·Query·PutItem, s3 GetObject·ListBucket(산출물, 문서), neptune-db 4개만 남기고, CDK grantReadWriteData와 grantRead가 넣던 BatchGetItem·BatchWriteItem·ConditionCheckItem·DeleteItem·UpdateItem·Scan·DescribeTable·스트림, s3 GetBucket*·List*·GetObject*를 뺀다. steward는 dynamodb GetItem·BatchGetItem·Query·PutItem·UpdateItem·DeleteItem, s3 GetObject·ListBucket(산출물, 문서)과 PutObject(산출물), bedrock 두 가지, lambda Invoke만 남기고, 파일 삭제·태그·잠금, Scan·BatchWriteItem·ConditionCheckItem·스트림을 뺀다. AgentCore 구성 요소가 스스로 넣는 권한(workload token, ECR, logs, X-Ray, PutMetricData)은 그대로 둔다 — 두 역할의 권한은 docs/narrow-roles.json에 적힌 대로, 사람이 정한 집합이다. 코드가 닿는 호출 가운데 그 집합에 없는 것이 생기면 test_narrow_roles.py가 실패한다. 합성된 정책이 집합과 다르면 infra 테스트가 실패한다 — 빠진 권한은 AccessDenied로 드러난다. 그 액션을 json과 CDK에 넣어 배포하고, 전체는 `rollback-to`. 배포 뒤 확인: steward 대화 한 번, 그래프 적재 한 번(임시 프로젝트)
- 우리 계정 보호 장치(ops#9, 리뷰 전·배포 전) 보안 diff: Documents 버킷에 `VersioningConfiguration: Enabled`와 수명 주기(이전 버전 30일 뒤 만료, 남은 삭제 마커 정리), Neptune 클러스터 `BackupRetentionPeriod` 1 → 7일, Cognito UserPool `DeletionProtection: ACTIVE`. IAM 변경 없음, 고객 쪽 변경 없음 — 문서 원본은 되돌릴 수 없이 지워지거나 덮어써질 수 있었고, 그래프 백업은 하루뿐이었으며, 사용자 풀은 스택 실수 한 번에 지워질 수 있었다. 지운 문서가 이전 버전으로 남지 않게, 문서 하나를 지울 때(S3DocumentFiles.delete_prefix)도 프로젝트를 지울 때처럼 그 문서의 모든 버전과 삭제 마커를 지운다. 그래서 버전은 덮어쓰기와 실수를 되돌리는 데만 쓰인다. 사용자 풀 MFA는 로그인 흐름을 바꾸므로 사용자가 정한다(열린 선택지) — 버킷 버전 관리는 끌 수 없고 중단(Suspended)만 할 수 있다. 백업 보존 기간과 삭제 보호는 이전 값으로 배포하면 된다
- 릴리스 4(ab18544) 배포의 보안 diff. Knoria-App IAM: 배포된 템플릿과 새 템플릿을 역할별 (action, resource) 쌍으로 비교하면 추가 8, 제거 149. 추가 8개(GraphLoader·Steward 역할의 artifacts·documents 버킷 `s3:GetObject`, `s3:ListBucket`)는 모두 배포된 `s3:GetObject*`, `s3:List*`에 포함된다 → 실질 권한은 좁아지기만 한다(iam-narrow, iam-narrow-2). cdk는 문장이 새로 묶여 `broadening`으로 멈추므로 `--require-approval never` 한 번. 그 밖에: 새 `AWS::SecretsManager::Secret` OriginVerify(origin-guard), Cognito UserPool DeletionProtection, API stage burst 100 → 50, CloudFront API origin 헤더 — 좁히는 권한은 배포 뒤 임시 프로젝트 전체 흐름(CSV 가져오기·분석, 질문 두 개, 문서, 스튜어드, 그래프, 삭제와 leftovers 0)으로 막힌 호출이 없는지 확인한다 — `rollback-to 8d30c82`
- 삭제된 프로젝트의 CSV DB를 worker가 지운다(erase-udf, 리뷰 전·배포 전) 보안 diff: Knoria-App `EraseCsvDatabases`의 `glue:DeleteDatabase`·`DeleteTable`·`GetTables` 리소스에 `userDefinedFunction/knoria_*/*` 하나를 더한다. 그 밖의 IAM 변경 없음, 고객 쪽 변경 없음 — 릴리스 4 배포 뒤 임시 프로젝트 한 바퀴(2026-10-01)에서 삭제가 `deleting`에 멈췄다: Glue DeleteDatabase는 카탈로그·DB·테이블에 더해 그 DB의 함수(userDefinedFunction)에도 권한을 묻는다. knoria는 함수를 만들지 않으므로 이 리소스는 knoria DB 아래의 빈 자리다. 릴리스 3.1의 정책에도 없었다(릴리스 4의 좁히기 때문이 아니다). 고칠 때까지 CSV 프로젝트를 앱에서 지우면 `deleting`에 남고 redrive가 다시 시도한다 — 해당 배포를 `rollback-to`
- 나눠 답하는 질문(compound-parts, 리뷰 전·배포 전) 보안 diff: Knoria-App에 새 `AWS::IAM::Policy` `AnswerQuestionParts` 하나, 워커 역할(`dbAccessRoleName`)에 `lambda:InvokeFunction` → 워커 자신의 ARN(`${AnalysisWorker.Arn}`)만. 그 밖의 IAM 변경 없음, 고객 쪽 변경 없음. 워커는 이름을 `AWS_LAMBDA_FUNCTION_NAME`으로 안다(환경 변수로 넘기면 순환). docs/aws-calls.txt의 `lambda Invoke` 줄에 worker는 이미 있다 — 스스로 부르는 사슬은 유한하다: 부분은 `MOST_PARTS`(4)개까지, 부분은 다시 나뉘지 않고(`split=False`), 한 부분은 넘겨받을 때 조건부 쓰기로 한 번만 잡힌다(두 번 넘겨도 한 번 시작). 동시에 도는 부분은 `PARTS_AT_ONCE`(2)개. 차례를 기다리는 부분의 기한은 질문의 실행, 앞 차례, 자기 실행을 더한 `PART_WAITING_DEADLINE`(3 × 960초)이다. `split_questions`는 기본 꺼짐이라 첫 배포에서 이 권한을 쓰는 경로는 없다. 켜는 것은 RUNBOOK의 두 단계이고 사용자의 직접 확인 뒤다 — `KNORIA_SPLIT_QUESTIONS` 제거(끄기), 전체는 `rollback-to`
- 사람의 지표 편집을 원천에서 검증한다(verify-on-apply, 릴리스 6) 보안 diff: 방화벽 경계. `query/firewall.guard_sql`에 `plan: bool = False`를 더했다. plan=True일 때만 `EXPLAIN <query>`를 받는다: Trino 토큰으로 읽어 EXPLAIN이 명령, 나머지가 문자열 하나, 그 첫 토큰이 SELECT 또는 WITH여야 하고, 안쪽 쿼리는 기존 reads()·scope 검사를 그대로 받는다. plan=True를 넘기는 곳은 edit_verification.py 하나뿐이다(테스트로 고정). Direct·steward·worker source_query는 기본값이라 EXPLAIN을 여전히 거부한다. 거부: EXPLAIN ANALYZE, ANALYZE VERBOSE, 주석 뒤 ANALYZE, (FORMAT JSON)/(TYPE IO), EXPLAIN EXPLAIN, `; DROP`, 문자열 안 `;` 뒤 DROP, 원천에 없는 테이블. 고객 원천에 새로 가는 호출: EXPLAIN(0바이트), 그리고 본 적 없는 값을 지명한 지표만 최신 파티션 하나의 count(25 GiB 상한 그대로). 우리 IAM·고객 역할 변경 없음 — 사람이 추가하거나 정의를 바꾼 지표가 확인 없이 게시되고 있었다(applied=approved). 이제 계산되지 않으면 422 `knowledge.edit_invalid`, 원천이 지금 답하지 못하거나 20 s를 넘으면 503 `knowledge.verify_retry`, 12개 초과면 422 `knowledge.verify_too_many`이고, 어느 쪽이든 아무것도 적용되지 않고 변경 묶음은 대기로 남는다. 사람에게 보이는 변화: 편집이 이 문구로 거절될 수 있다. 로그 `edit.verified`의 outcome=unfinished가 1%를 넘으면 비동기 적용으로 바꿀 신호 — 해당 배포를 `rollback-to`
- 운영자 평가의 질문 나누기 덮어쓰기(split-override, 릴리스 6) 보안 diff: worker 이벤트 필드 하나. `_evaluate`의 이벤트에 `split`(bool)이 있으면 그 실행만 runner 사본(`dataclasses.replace`)으로 답한다. 캐시된 runner는 바뀌지 않는다. API가 worker에 보내는 이벤트는 어느 것도 운영자 동작이나 `split`을 싣지 않고, 요청 본문을 이벤트에 펼치지 않는다(AST 테스트 test_operator_events). IAM 변경 없음 — 설정을 바꾸기 전에 그 효과를 잴 수 있다(5.1은 켠 뒤에야 잴 수 있었다) — –
- 문서는 업로드를 마친 버전을 읽는다(rel#12의 백로그, doc-version, 리뷰 전·배포 전): 업로드를 마칠 때 원본 객체의 VersionId를 `Document.file_version`에 기록하고, 분석(prepare)과 다시 분석, 원본 링크(presigned GET)가 모두 그 버전을 읽는다. 업로드 URL이 살아 있는 동안 같은 키에 두 번째 PUT이 와도 새 버전일 뿐, 진행 중인 분석과 그 뒤의 분석은 처음 버전을 읽는다. 쪽 판독의 read_by 파일 digest도 그 버전의 것이다 — **보안 diff: 없음.** 버전 읽기는 s3:GetObjectVersion이 필요한데, worker와 api 역할은 문서 버킷에 CDK grantRead의 `s3:GetObject*`로 이미 갖고 있다(합성 정책 그대로). aws-calls.txt에 `s3 GetObjectVersion` 줄을 따로 두었다(스캐너가 VersionId를 준 get_object를 그 호출로 센다). 그래서 최신만 읽는 그래프 로더와 steward는 그 권한을 받지 않는다. steward는 S3DocumentFiles에 닿지만 버전을 읽지 않는다(narrow-roles not_made). 지우기는 전과 같이 모든 버전과 삭제 마커를 지운다(test_document_versions). `file_version`이 없는 문서(버전을 두지 않는 버킷, 이전에 올린 문서)는 최신을 읽는다. 배포된 릴리스는 되쓸 때 `file_version`을 버린다(rollback-check 19/19, 문서 항목 추가) — 해당 배포를 `rollback-to`
- 보안 diff (Knoria-App, `cdk diff --security-only`). 추가만 있고 넓어지는 기존 권한은 없다: `CopyScopedReader` 역할(신뢰는 worker `text2sql-api-role`만, `sts:AssumeRole`); worker와 CopyScopedReader에 `knoria-copy` 작업그룹 Athena 실행·조회; CopyScopedReader에 `kcopy_*` DB와 테이블의 Glue 읽기(Get*만); worker에 `kcopy_*` Glue 만들기·지우기(CreateDatabase, CreateTable, BatchCreatePartition, DeleteTable, DeleteDatabase, Get*); worker에 Copies 버킷 읽기·쓰기·지우기(GetObject*, List*, PutObject, DeleteObject*, Abort*); CopyScopedReader에 Copies 읽기와 `athena-results/*` 쓰기. 리소스는 모두 `arn:aws:…:${AWS::AccountId}`와 `kcopy_*` / `knoria-copy` / Copies로 좁혔다 — 고객 쪽 정책은 바꾸지 않는다. 고객 역할로는 원본을 읽기만 한다(range GET, list, head). 복사본은 worker 자기 역할로 쓴다. CopyScopedReader는 Glue를 `kcopy_*`로만 닿고 `knoria_*`(CSV)는 닿지 않는다(infra 테스트). 그래서 한 kind의 session policy에 버그가 있어도 다른 kind의 데이터에 닿지 않는다 — App: 이 커밋 이전 App으로 배포(`rollback-to`). Data의 Copies 버킷은 RETAIN이라 비운 뒤 지운다
- 보안 diff 추가 (Knoria-App, 2026-10-06): `glue:GetPartition`(단수형)을 넣는다. 대상은 worker의 CopyCatalog와 CsvCatalog, api의 CsvCatalog, CopyScopedReader와 CSV reader의 Glue 읽기다. 리소스는 그대로(`kcopy_*`, `knoria_*`)이고 늘어나는 것은 동작 하나다 — 복사본의 첫 분석에서 파티션 테이블 11개의 profile이 `glue:GetPartition` 거부로 실패했다. 파티션 값을 지정한 쿼리는 Athena가 GetPartitions가 아니라 GetPartition으로 읽는다. verify의 COUNT는 GROUP BY로 파티션을 모두 읽어 GetPartitions만 썼기 때문에 걸리지 않았다. Athena 실행 줄(docs/aws-calls.txt)에 그 동작을 넣었고, infra 테스트가 이 줄을 실행하는 역할마다 그 동작을 요구한다. CSV 테이블은 지금 파티션이 없지만, 같은 줄을 실행하므로 같은 권한을 받는다 — App: 이 커밋 이전 App으로 배포한다

### 2026-10-01

- 보안 diff (Knoria-App, `cdk diff --security-only`). 추가만 있다: 새 역할 `AnswererExecutionRole`(CDK가 만든다, text2sql-api-role 아님). DynamoDB 테이블과 인덱스에 GetItem, BatchGetItem, Query, PutItem, UpdateItem, DeleteItem, ConditionCheckItem(뒤의 둘은 question store의 TransactWriteItems가 요구한다). artifacts S3 GetObject `*`, ListBucket, PutObject는 `projects/*/questions/*`와 `projects/*/knowledge/newest.json`만, DeleteObject는 `projects/*/questions/*`만. Bedrock InvokeModel은 설정한 inference profile과 그 foundation model만. Lambda InvokeFunction은 AnalysisWorker, GraphReader, (있으면) Ontop translator. CDK Runtime 자체 권한(ECR pull, 로그, X-Ray, PutMetricData, GetWorkloadAccessToken*). sts:AssumeRole, Athena, Glue 없음. 고객이 믿는 역할(DbAccessRole)과 그 신뢰는 그대로다. CloudFront `/answerer/*` 동작(origin bedrock-agentcore, 60 s, HTTPS, 캐시 없음, `AnswererRewrite`가 `/answerer`를 뗀다). 인증은 steward와 같은 Cognito 풀과 클라이언트, 코드에서 토큰을 다시 확인한다. — 고객 데이터를 읽는 것은 여전히 worker뿐이다: 런타임의 SQL, scoped SQL, 질문 나누기는 worker를 부른다(테스트가 런타임 안에서 SQL을 돌리면 실패한다). — 위와 같다. 런타임을 지우려면 그 Runtime과 경로를 되돌린 커밋을 배포한다.

### 2026-10-07

- 보안 diff (Knoria-App, IAM 추가만): Answerer 역할의 `bedrock:InvokeModel`이 Sonnet 5 하나에서 Sonnet 5·Opus 5·Haiku 4.5의 inference profile(이 계정·리전)과 그 foundation model로 넓어진다. worker(`text2sql-api-role`)에 새 정책 `InvokeQuestionModels`로 Opus 5·Haiku 4.5. API 역할과 steward는 그대로 기본 모델만. 사용자 승인(2026-10-07) — 고른 모델로 답하려면 그 모델을 부를 수 있어야 한다. 모델 밖으로는 넓어지지 않는다 — 커밋 되돌림 + deploy-app

### 2026-10-08

- 보안 diff (`Knoria-App`, 운영 배포 트리의 설정으로 검토): `text2sql-api-role`에 현재 계정·서울 리전의 Athena `datacatalog/AwsDataCatalog`를 대상으로 `athena:ListTableMetadata` 1건 추가. 기존 권한 제거·신뢰 정책 변경·Cognito 교체 없음. 새 현재 계정 설정은 비어 있으며 일반 카탈로그 또는 추가 reader에 대한 별도 권한은 이번 배포에 추가하지 않는다 — `docs/local/current-account-release/cdk-diff-production.log`. API/worker 등에 새 연결 설정 환경 변수, 코드/이미지와 웹 에셋 변경. 운영 split/stop/erase 설정 유지. 사용자 배포 요청에 따라 적용 — 권한 추가는 CDK 커밋으로 되돌림. 현재 계정 소스가 저장됐다면 위 읽기 호환성 조건을 먼저 확인

### 2026-10-09

- **보안 diff:** 배포된 `Knoria-App`과 `cdk diff --exclusively --security-only --no-change-set`로 비교했다. API/worker에 평가 Lambda Invoke, worker에 평가 로그 쓰기, 새 evaluator 역할에 AgentCore 신뢰·자체 실행/관측·기본 Bedrock 모델·DynamoDB Get/Query/Put·등록 파일 접두사 Get/GetVersion·초안 접두사 Put이 추가된다. evaluator의 S3 ListBucket은 코드와 권한 목록에서 제거했다. 고객 역할 신뢰나 고객 정책 변경은 없다 — `docs/local/review/recheck-security-diff.log`. evaluator는 버킷 나열·고객 역할 가정·Lambda 호출 권한이 없다. 이번 작업에서는 배포하지 않았다. 배포는 `release:deploy`에서 최종 커밋을 고정하고 배포 후 앱 역할로 확인한다 — CDK 커밋 되돌림; 운영 데이터 옮김 없음
- **보안 diff (합성 비교):** work-d가 포함된 main `30ac7706`과 같은 설정에서 합성한 결과, 기존 리소스 삭제·Cognito 사용자 풀/웹 client 변경·IAM 역할 변경은 없다. API 역할에 새 MCP 로그 그룹의 `logs:CreateLogStream`, `logs:PutLogEvents`만 추가한다. 새 MCP Lambda를 API Gateway의 MCP/metadata 3개 라우트가 호출하는 permission, 전용 OAuth resource/client/branding, 동시성 5·28초 Lambda, 로그·오류/throttle 알람, CloudFront metadata 경로가 추가된다. 고객 역할 신뢰·데이터 접근 권한은 넓히지 않는다 — `docs/local/review/mcp-infra-diff.json`. Lambda arm64 번들 110.3 MiB에 MCP·API·공유 패키지가 포함되고 현재 소스와 일치함을 확인했다. **이번 작업에서 배포하지 않았다.** 배포 시 실제 운영 설정의 diff를 다시 확인하고, 등록된 callback 로그인과 프로젝트·문서 조회로 CloudFront/Cognito 연결을 확인한다 — CDK 커밋 되돌림. 외부 클라이언트는 MCP endpoint를 다시 연결해야 한다

### 2026-10-10

- **보안 diff (합성 비교, `9a06c924` 기준):** MCP를 API 역할에서 새 전용 역할로 옮긴다. 새 역할은 기존 테이블의 Get/BatchGet/Query/Put/Update, 지식·문서·질문 객체 읽기, 질문 본문 접두사에 한정한 S3 Put/Delete, 질문 전용 Lambda Invoke 및 자체 로그·추적만 가진다. Glue·Step Functions·Bedrock·STS·DynamoDB Delete·일반 worker Invoke는 없다. worker 역할에는 질문 전용 로그 그룹의 쓰기만 추가하고 API 역할에서는 MCP 로그 쓰기를 제거한다. 질문 전용 함수(4개 동시 실행·900초·재시도 0)와 알람을 추가한다. 기존 사용자 풀·웹 client·신뢰 정책은 유지하며 MCP callback만 명시 목록으로 바뀐다 — `docs/local/review/mcp-hardening-infra-diff.json`. MCP 110.3 MiB, 질문 worker 87.6 MiB의 arm64 번들에서 새 모듈과 최종 소스 일치를 확인했다. **이번 작업에서는 배포하지 않았다.** 실제 운영 URL로 합성한 diff와 배포 후 로그인·429·권한을 확인해야 한다 — 코드·CDK 커밋 되돌림. 접수 자리 이전 작업은 필요 없고, 배포 전 버전의 진행 질문을 끝낸 뒤 외부 연결을 연다
- **보안 diff:** 별도 `FileImport` 상태 머신과 실행 역할을 추가한다. 새 역할은 기존 worker 호출과 분석 상태 머신 시작에 필요한 권한을 가지며, API에는 새 상태 머신의 StartExecution을 추가한다. 기존 CSV 상태 머신의 계약을 유지하고 새 작업만 import ID를 전달한다. JSON 준비는 API가 저장한 업로드 ID·token으로 기존 worker를 호출한다. 기존 데이터 버킷·reader 역할을 재사용하며 고객 계정 신뢰·STS 권한은 바꾸지 않는다 — 인프라의 writer 기본값·별도 workflow·실행 데이터 비기록 검사, AWS 호출 선언·역할 경계 검사. Python 3.14 Linux arm64용 스트리밍 파서 휠 확인 — 새 상태 머신을 쓰는 작업을 완료한 뒤 릴리스 절차에 따라 되돌린다
- **보안 diff (리뷰 수정):** JSON 미리보기 준비를 전용 함수 `JsonPrepareWorker`(기존 worker 역할, 예약 동시성 2, 재시도 0, 이벤트 수명 20분, 키 `{action, project_id, upload_id, token}`만 받음)로 옮겼다. 새 IAM은 API 역할의 그 함수 `lambda:InvokeFunction`, worker 역할의 그 로그 그룹 `logs:CreateLogStream/PutLogEvents` 둘뿐이다. 데이터 레이크에 `json-prepared/` 수명 규칙(현재 7일, 이전 버전 1일)을 더했다. 삭제·교체·Cognito·신뢰 정책 변경 없음 — 합성 템플릿 IAM 전후 비교에서 추가 2건, infra 테스트 87개가 그 둘만 있는지 확인 — 커밋 되돌림
- **보안 diff:** answerer의 Bedrock, 일반 worker/graph reader/Ontop Invoke, DynamoDB Delete/ConditionCheck, 지식 최신값 쓰기를 제거한다. 질문 전용 worker Invoke, 지식·질문·문서 Get, 질문 본문 Put/Delete와 필요한 Dynamo Get/BatchGet/Query/Put/Update만 허용한다. 문서 읽기/ListBucket 범위가 추가된다. MCP 전용 역할·Cognito·고객 신뢰·JSON writer 플래그는 변경하지 않는다 — CDK의 실제 정책/호출 대상, narrow-roles와 기록한 AWS 요청 검사. 웹 배포는 새 backend 완료 뒤로 의존성을 둔다. **push와 배포는 다른 작업의 main 반영/배포 순서 안내를 기다린다** — 코드와 IAM을 함께 되돌린다. 실제 운영 인증·queue 지연·권한 확인은 배포 후 수행
- **보안 diff (리뷰 수정, 첫 화면 질문 worker):** 기본 챗봇 질문을 새 전용 함수 `ChatQuestionWorker`(기존 worker 역할, `knoria_worker.question_worker.handler`, 예약 동시성 20, 900초, 재시도 0, 이벤트 수명 15분, 자체 로그 그룹)로 보낸다. IAM 변화는 answerer 역할의 `lambda:InvokeFunction` 대상이 `McpQuestionWorker`에서 `ChatQuestionWorker`로 바뀌는 것(answerer는 원격 MCP의 worker를 더 이상 호출할 수 없다)과 worker 역할의 새 로그 그룹 `logs:CreateLogStream/PutLogEvents` 둘뿐이다. 원격 MCP 역할은 `McpQuestionWorker`(4)만 그대로 호출한다. 두 질문 worker에 오류·throttle·`AsyncEventsDropped` 알람을 둔다. 스택의 예약 동시성 합은 63 → 83(계정 한도 183 이상 필요) — infra 테스트가 answerer 호출 대상이 새 함수 하나뿐인지, 새 함수를 이름하는 정책이 그 둘뿐인지, 예약 동시성 합을 확인한다 — 커밋 되돌림
- **보안 diff (리뷰 수정, answerer 권한 확장 후 축소):** 위 행의 answerer 권한 제거를 이번 릴리스에서 하지 않는다. 새 경로의 권한(`ChatQuestionWorker` Invoke, 지식·질문·문서 Get, 두 버킷 ListBucket, 질문 본문 Put/Delete, Dynamo Get/BatchGet/Query/Put/Update) 옆에 이전 이미지의 권한을 새 정책 `AnswererKeptOneRelease`로 그대로 둔다: Bedrock `InvokeModel`(질문 모델 전부), 분석 worker·graph reader·(있으면) Ontop `lambda:InvokeFunction`, DynamoDB `DeleteItem`·`ConditionCheckItem`, artifacts 전체 `s3:GetObject`, `projects/*/knowledge/newest.json` `s3:PutObject`. `b734b5b3` 이전 main의 answerer 권한과 비교하면 더해지는 것은 `ChatQuestionWorker` Invoke, documents 버킷의 `projects/*/documents/*` Get과 ListBucket뿐이다. 환경 변수는 runtime 버전과 함께 바뀌므로 유지하지 않는다. **다음 릴리스에서 `AnswererKeptOneRelease`를 지운다**(RUNBOOK "answerer 권한 축소") — infra 테스트가 새 경로의 정책과 유지 정책을 나눠 확인하고, 유지 정책의 권한이 narrow-roles `kept_one_release`와 같은지, 원격 MCP worker가 어느 쪽에도 없는지 본다 — 커밋 되돌림(이전 이미지 권한이 다시 사라진다)
- **보안 diff (answerer 권한 축소):** 전환 릴리스에서 한 릴리스 동안 둔 `AnswererKeptOneRelease` 정책을 지운다. answerer 역할에서 빠지는 것: Bedrock `InvokeModel`(질문 모델), 분석 worker·graph reader·Ontop `lambda:InvokeFunction`, DynamoDB `DeleteItem`·`ConditionCheckItem`, artifacts 전체 `s3:GetObject`, `projects/*/knowledge/newest.json` `s3:PutObject`. 더하는 권한은 없다. 남는 것은 질문·지식·문서 읽기, 질문 본문 쓰기·삭제, `ChatQuestionWorker` Invoke다 — 전환 배포(17:04 UTC) 후 AgentCore 세션 최대 수명 8시간이 지남: 이전 이미지 세션이 남을 수 없음. infra 테스트가 answerer 정책에 모델 권한·삭제·전체 버킷 읽기가 없음을 확인 — 커밋 되돌림(정책이 다시 생긴다)
- **보안 diff:** answerer에 questionModels의 inference profile/foundation model ARN에 한정한 bedrock:InvokeModel만 추가한다. ConverseStream은 사용하지 않는다. 다른 제공자 모델은 거절한다. 기존 Lambda 호출 대상, S3/STS/Glue/Step Functions 권한은 늘리지 않는다. 턴 기록은 기존 DynamoDB Put/Update 권한을 사용하고 거래는 Put/Update만 한다 — infra 역할/리소스 검사, narrow-roles의 실제 AWS 호출 검사, Claude 전용 모델 검증. 기본 off의 API와 config를 함께 배포하도록 구성 — 코드와 권한을 함께 되돌림. 기존 형식은 추가만 했으며 rollback_check에 턴/결과/체크포인트 보존 검사를 포함
- **보안 diff (합성 비교, cd072f96 기준, 플래그 0/1 같음):** 새 Standard 상태 머신 `SourceContext`와 역할(신뢰 `states.amazonaws.com`): `lambda:InvokeFunction` → AnalysisWorker(와 버전), `states:StartExecution` → Analysis 상태 머신, CDK가 넣는 로그 전달·X-Ray. 실행 로그는 ERROR, 실행 데이터 비기록. API 역할에 `states:StartExecution` → SourceContext. answerer와 MCP 역할의 artifacts `s3:GetObject`에 `projects/*/sources/*/context/*/revision.json` 하나를 더한다(worker 계열은 기존 버킷 읽기로 충분). 그 밖에 알람 1개(`SourceContextFailed`)와 로그 그룹. Data·Graph·Edge 스택, Cognito, 고객 계정 신뢰·STS, DynamoDB 권한 변경 없음. 리소스 교체 없음(바뀌는 것은 함수 코드·환경, AgentCore 이미지) — infra 테스트(상태 머신 계약, answerer 읽기 접두사), 합성 템플릿 IAM 전후 비교 — 상태 머신을 쓰는 작업이 없을 때 이전 App으로 `rollback-to`
- **보안 diff (Knoria-App, 모델 ARN 교체):** Bedrock 권한의 모델만 바뀐다(동작·역할은 그대로). API·worker의 `InvokeModel` 정책, steward·evaluator의 `InvokeModel`/`InvokeModelWithResponseStream`: Sonnet 5 → Sonnet 5.5. worker의 `InvokeQuestionModels`: Opus 5·Haiku 4.5 → Opus 5.5·Haiku 5.5. answerer의 `InvokeModel`: Sonnet 5·Opus 5·Haiku 4.5 → Sonnet 5.5·Opus 5.5·Haiku 5.5. 각각 이 계정·리전의 global inference profile과 그 foundation model(`arn:aws:bedrock:*::foundation-model/anthropic.claude-*-5-5`). 예전 모델 ARN은 모두 빠지고, 다른 계열 모델은 여전히 거절된다 — infra 테스트가 기본 모델·고를 수 있는 모델의 ARN과 역할을 확인한다. 고객 데이터는 여전히 Claude 모델에만 간다 — 커밋 되돌림 + deploy-app(예전 ARN이 돌아온다)
- **보안 diff:** answerer에 `bedrock:InvokeModelWithResponseStream`만 추가하며 기존 questionModels의 inference-profile/foundation-model ARN으로 한정한다. 모델 설정·가격표는 바꾸지 않는다. 원격 MCP 도구 schema·권한과 S3/STS/Glue/Step Functions 권한은 늘리지 않는다. draft와 선택 문맥도 기존 scope 검사 대상이다 — AWS 호출 목록/RUNS_AS, 좁힌 역할 목록과 CDK 역할·리소스 검사. 선택·본문·결과 참조의 이전 reader 검사 포함 — 배포/기본 플래그 전환은 이 작업에서 수행하지 않음
- **보안 diff:** Data의 기존 테이블에는 NEW_AND_OLD_IMAGES 스트림만 추가한다. App에 WebSocket API/live stage·임시 TTL 연결 테이블·router/fanout Lambda 2개·전용 역할·이벤트 매핑·로그 2개·알람 5개를 추가한다. 새 역할은 PROJECT#*의 프로젝트/멤버 속성 GetItem과 스트림 읽기, 임시 테이블 Get/Query/Put/Delete, 해당 API/live/@connections의 execute-api:ManageConnections만 갖는다. API·answerer에는 임시 테이블 TICKET#* PutItem만 추가하며 CSP도 해당 wss endpoint만 허용한다. S3/STS/Glue/Bedrock 권한은 늘리지 않는다 — a3139d02의 infra는 91a1b400과 동일함을 확인하고 로컬 CDK 템플릿을 비교했다(번들 제외): App 24개 추가·6개 변경·삭제 0, Data는 StreamSpecification만 변경. 기존 IAM 변경은 API/answerer의 티켓 Put뿐. AWS 호출/RUNS_AS/narrow-roles 및 infra 96 tests 검사. 원본과 비교 결과는 docs/local/realtime-audit-2026-10-11/*template.json, security-diff.json — 기본 플래그 0. 첫 배포는 기존 data guard가 막는 의도적 변경이므로 보안 검토한 clean commit에서 KNORIA_ALLOW_DATA_CHANGE=1 mise run deploy-data 후 KNORIA_REALTIME=1 mise run deploy-app. 이전 앱 코드/IAM으로 돌아가도 작업·결과·지식은 그대로 읽는다. 실제 AWS 연결과 브라우저 동작은 배포 후 확인
- **보안 diff:** 이 작업은 IAM을 바꾸지 않는다. 02ba7e20의 diff를 배포된 d6b23a7c 대비 `cdk diff`로 다시 확인했다. App: 추가 24·변경(코드/환경) 외 IAM은 API·answerer의 연결 테이블 `TICKET#*` PutItem, Realtime 역할의 연결 테이블 Get/Query/Put/Delete, `PROJECT#*` 키·6개 속성 GetItem, 스트림 읽기, `live/*/@connections/*` ManageConnections, 로그 쓰기뿐. Data: 테이블 `StreamSpecification` 추가(교체·삭제 없음), 스트림 ARN export 추가, af2d56c4의 `json-prepared/` 수명 주기 규칙(미배포분) — `docs/local/realtime/cdkdiff-*.log`, 합성 비교 — Data → App(꺼짐, `KNORIA_APPROVAL=never`) → local.env `KNORIA_REALTIME=1` → App 순서(REALTIME.md). 앱이 export를 읽는 동안 스트림은 데이터 스택에서 뺄 수 없다
- 전달 실패를 연결 단위로 가둔다. Gone 삭제, Forbidden 즉시 삭제·닫기, throttle·5xx·네트워크는 연결마다 3번(0.05·0.2초) 뒤 삭제·닫기, 그 밖의 오류는 그 연결만 건너뜀. botocore 자체 재시도는 끄고(1회, 연결 2초·읽기 3초) 한도는 서비스가 갖는다. 구독자를 읽지 못한 프로젝트만 첫 기록부터 부분 배치 응답으로 재시도하고, 매핑은 재시도 5번·기록 나이 5분·bisect — application 6개, adapters 분류 6개, worker 부분 배치·키 전용 2개, infra 매핑 설정 검사 — **보안 diff:** IAM 변화 없음. 알림 역할의 권한·리소스 그대로
- **보안 diff:** 없음. IAM·원격 MCP schema·저장 키 변경 없음. 변경 제안은 이미 변경 저장소를 쓰는 API 함수의 턴 접수에서만 쓰고, answerer는 쓰지 않는다 — answerer backend에 변경 저장소가 없어도 동작(`test_deployed_answerer_only_dispatches…`) — –
- **보안 diff:** IAM·인프라·원격 도구 계약 변경 없음. 파일 처리 상한과 기존 자료 검토·권한 범위를 유지한다 — 관련 기존 권한·분석 테스트 통과 — 브라우저 확인·push·배포는 사용자 진행
- **보안 diff:** 없음. API·저장 형식·IAM·인프라를 바꾸지 않는다 — 변경 파일 범위 확인 — 로컬 main 커밋까지만 진행
- **보안 diff:** App에 ARM64 `DocumentRenderer` 이미지 Lambda와 역할·로그·알람 추가(4GB 메모리, 임시 공간 1GB, 5분, 예약 동시 실행 4). 역할은 문서 버킷 `projects/*/documents/*/original/*` GetObject/GetObjectVersion, 같은 문서의 `content/*/rendered.pdf`·`converted.*` PutObject 및 로그/X-Ray. worker 역할(`text2sql-api-role`, 분석·평가·JSON 준비·MCP 질문·채팅 질문 worker 공용)에만 해당 함수 InvokeFunction 추가. 변환기 Lambda는 VPC 밖이며 자식 프로세스만 소켓이 막힌다. 알람은 Errors·Throttles(monitoring.watchFunction). Step Functions 정의는 각 worker 호출에 실행 입력(`request`)을 더 넘긴다(IAM 변화 없음). API·worker 역할·MCP에 `bedrock:InvokeModel` → `us-east-1`의 정확한 `amazon.nova-2-multimodal-embeddings-v1:0` foundation-model ARN 추가. 문서 텍스트가 이 모델에도 전달된다. 변환 자식 프로세스는 AWS 자격 증명·매크로·외부 링크 갱신·Unix 외 소켓을 제한한다. Data·Graph·Edge 스택, 고객 계정 신뢰, DynamoDB 권한 변경 없음 — infra 전체 98 tests, AWS 호출 선언·좁은 역할 검사 통과. 예약 동시 실행 총합 87, 계정 최소 한도 187. 배포된 Lambda/Neptune/MCP 통합 검증은 아직 하지 않음 — App 코드·IAM 함께 되돌림. 새 분석 작업이 없을 때 변환기 제거. 저장 데이터는 추가 형식이며 버킷/테이블 교체 없음
- **보안 diff:** Knoria-Data에 `AWS::S3Vectors::VectorBucket`(SSE-S3) 1개와 `AWS::S3Vectors::Index` `documents-nova2-1024`(float32, 1024, cosine) 1개, 둘 다 DeletionPolicy·UpdateReplacePolicy Retain, 인덱스 ARN export 1개 추가. 기존 리소스 변경·교체 없음(`cdk diff Knoria-Data --no-change-set`, data guard 통과). Knoria-App에 정책 3개 추가, 모두 리소스는 그 인덱스 ARN 하나: `WriteDocumentVectors` → worker 역할(`text2sql-api-role`) `s3vectors:PutVectors`·`s3vectors:DeleteVectors`, `DeleteDocumentVectors` → API 역할 `s3vectors:DeleteVectors`(사람이 지우는 문서), `QueryDocumentVectors` → API·MCP·answerer 역할 `s3vectors:QueryVectors`·`s3vectors:GetVectors`(메타데이터 필터는 GetVectors 없이는 403). answerer 역할(`AnswererExecutionRole`)은 기존 `InvokeDocumentEmbeddings` 정책에도 더해져 `bedrock:InvokeModel` → `us-east-1`의 정확한 `amazon.nova-2-multimodal-embeddings-v1:0` foundation-model ARN 하나를 받는다(사용자 승인 2026-10-13, 첫 화면 에이전트 챗봇의 문서 의미 검색). answerer에 벡터 쓰기·삭제와 다른 모델은 없다. API·worker 계열·MCP·answerer 환경에 `KNORIA_DOCUMENT_VECTOR_INDEX_ARN` 추가. steward·그래프 로더·evaluator·realtime 권한 변화 없음. d11d3901까지 answerer는 Nova 권한이 없어 에이전트 챗봇의 의미 검색이 임베딩에서 거절됐다 — infra `document vectors are written by the worker…`·`kept in one retained, S3-encrypted index` 검사, aws-calls.txt의 s3vectors 세 줄(역할·액션)과 합성 정책 대조, narrow-roles mcp·answerer 액션, answerer 역할 검사(질문 모델 문장과 Nova 한 ARN 문장, s3vectors는 Query·Get만). 합성 IAM 전후 비교는 docs/local/s3-vectors/iam-diff.txt — App: 이 커밋들 이전으로 배포(정책·환경 변수 제거). Data의 버킷·인덱스는 RETAIN이라 남는다. 지우려면 사용자 확인 뒤 벡터를 비우고 따로 지운다
- **보안 diff:** App에 ARM64 `DocumentRenderer` 이미지 Lambda와 역할·로그·알람 추가(4GB 메모리, 임시 공간 1GB, 5분, 예약 동시 실행 4). 역할은 문서 버킷 `projects/*/documents/*/original/*` GetObject/GetObjectVersion, 같은 문서의 `content/*/rendered.pdf`·`converted.*` PutObject 및 로그/X-Ray. worker만 해당 함수 InvokeFunction 추가. API·worker·MCP에 `bedrock:InvokeModel` → `us-east-1`의 정확한 `amazon.nova-2-multimodal-embeddings-v1:0` foundation-model ARN 추가. 문서 텍스트가 이 모델에도 전달된다. 변환 자식 프로세스는 AWS 자격 증명·매크로·외부 링크 갱신·Unix 외 소켓을 제한한다. Data·Graph·Edge 스택, 고객 계정 신뢰, DynamoDB 권한 변경 없음 — infra 전체 98 tests, AWS 호출 선언·좁은 역할 검사 통과. 예약 동시 실행 총합 87, 계정 최소 한도 187. 배포된 Lambda/Neptune/MCP 통합 검증은 아직 하지 않음 — App 코드·IAM 함께 되돌림. 새 분석 작업이 없을 때 변환기 제거. 저장 데이터는 추가 형식이며 버킷/테이블 교체 없음
- **보안 diff:** IAM·인프라·저장 키 변경 없음. 문서 목록의 추가 연결 정보에도 기존 전체 데이터 읽기 권한 적용. 검토 초안 내용/작성자는 응답에 포함하지 않으며, 범위가 좁아진 멤버는 거절한다 — 관련 API·MCP 45 tests, AWS 호출 선언·좁은 역할 11 tests 통과. 전체 웹 회귀 검사와 타입/lint 검사 수행 — 브라우저 확인·push·배포는 사용자 진행
- **보안 diff (7698afa8 배포 템플릿과 이 트리의 합성 비교):** App에 Standard `DocumentCollection` 상태 머신·역할(`states.amazonaws.com`)·로그 그룹(1개월)·실패 알람 추가. API 역할: 이 상태 머신 `states:StartExecution`. 묶음 역할: 기존 AnalysisWorker `lambda:InvokeFunction`(함수와 버전), 기존 DocumentAnalysis `states:StartExecution`과 그 실행의 `DescribeExecution`/`StopExecution`(.sync), 자신의 분산 실행 `StartExecution`·`DescribeExecution`·`StopExecution`·`RedriveExecution`, CDK 관리 EventBridge 규칙(`StepFunctionsGetEventsForStepFunctionsExecutionRule`) Put/DescribeRule·PutTargets, 로그 전달·X-Ray(`*`, 다른 상태 머신과 같음). MCP·answerer 역할: 문서 버킷 `projects/*/document-collections/*/imports/*/`의 `manifest.json`·`summary.json`·`proposals.json`·`raw/*`만 GetObject 추가(라우팅 파일 권한은 S3 Vectors로 옮기며 뺐다). worker·API의 문서 버킷·테이블·벡터 권한, answerer의 Nova 임베딩·벡터 질의 권한은 이미 있다(변경 없음). Distributed Map 동시 4개·문서별 실행 이력 분리, 전체 48시간·각 문서 2시간. 읽기 전용 MCP는 작업 실행기를 구성하지 않는다. 새 Lambda·예약 동시 실행 변경 없음. Data·Graph·Edge 템플릿은 배포본과 같다(Data 바이트 동일). Ontop은 translator 코드 자산만 다르다(App 배포에 포함되지 않음) — 위 비교(`docs/local/collections/iam-diff.txt`), 범위가 좁은 사용자 거절, 버전 충돌·읽기 역할 쓰기 거절, 기존 문서 키 열거 분리, AWS 호출/좁은 역할 검사 및 infra 101 tests — App 코드·IAM 함께 되돌림. CSP 확대 불필요. 실제 업로드·모델 분석·브라우저 확인은 사용자 진행
- **보안 diff (배포된 Knoria-App 템플릿과 이 트리의 합성 비교, `docs/local/collections-2/iam-diff-app.txt`):** App에 SQS FIFO `DocumentQueue`와 dead letter 큐(SSE-SQS, TLS 강제 QueuePolicy 2개), Standard 상태 머신 `Knoria-App-DocumentQueue`(이름 고정: 자신·API·worker가 순환 참조 없이 시작)와 역할·로그 그룹·실패 알람, DLQ 알람, 10분 sweep 규칙과 그 역할(`states:StartExecution` 이 상태 머신만) 추가. 새 상태 머신 역할: 큐 `sqs:ReceiveMessage`·`DeleteMessage`·`ChangeMessageVisibility`, AnalysisWorker `lambda:InvokeFunction`, DocumentAnalysis `StartExecution`·`DescribeExecution`·`StopExecution`(.sync)과 CDK 관리 이벤트 규칙, DocumentCollection·자신 `StartExecution`, 로그 전달·X-Ray. API 역할과 worker 역할(`text2sql-api-role`): 그 큐 `sqs:SendMessage`와 큐 상태 머신 `states:StartExecution` 추가. **제거:** API의 DocumentAnalysis `StartExecution`(API가 직접 분석을 시작하지 않음), DocumentCollection 역할의 DocumentAnalysis·자신의 분산 실행 권한 전부. MCP·answerer의 문서 버킷 읽기는 `…/imports/*/raw/*` 대신 `…/imports/*/tables/*`(표 페이지만). worker는 기존 문서 버킷 권한으로 CopyObject(GetObjectVersion·PutObject). 예약 동시 실행·Lambda·고객 계정 신뢰·DynamoDB 권한 변경 없음. Knoria-Data 템플릿은 배포본과 리소스·출력이 같다 — `aws-calls.txt`(sqs SendMessageBatch, s3 CopyObject, StartExecution worker), 합성 정책 대조 infra 101 tests, AWS 호출·좁은 역할 tests — App 코드·IAM 함께 되돌림. 큐와 상태 머신은 남는 데이터 없이 제거된다(대기 메시지는 되돌리기 전에 비운다)
- **보안 diff:** 이 커밋의 IAM 변화 없음(상태 머신 정의의 Map 동시성 경로와 환경 변수 `KNORIA_DOCUMENT_LANES`뿐). 0e97ff31의 보안 diff는 위 표 — 합성 템플릿 IAM 비교 — –
- **보안 diff:** 없음(IAM 합성 비교 동일). worker는 기존 테이블 권한으로 예산 항목을 읽고 쓴다 — 합성 템플릿 비교 — –
- **보안 diff:** 배포된 `Knoria-App`과 `cdk diff Knoria-App --exclusively --security-only --no-change-set`로 비교했다. MCP 실행 역할에 artifacts 버킷 `projects/*/project-graph/manifests/*`·`projects/*/project-graph/snapshots/*` PutObject를 추가하고, 기존 GetObject 문에 `projects/*/project-graph/*`를 더한다(그래프를 읽을 때 manifest를 만든다). Realtime 역할의 PROJECT#* GetItem 허용 속성에 `revision` 하나를 더한다. 다른 역할·고객 역할 신뢰·STS/Glue/Bedrock 권한 변화는 없다. 사용자가 2026-10-18 MCP 권한 확장과 롤백 하한 상향을 승인했다 — `docs/local/review/security-diff-71d4a77d.log`. rollback_check 71d4a77d 37/37, b7b0fec2 대비 35/37(새 형식 소스를 옛 reader가 못 읽음, 옛 삭제가 그래프 항목을 남김: 의도된 하한 상향) — 이 릴리스 이상으로만 롤백(`rollback_to`가 새 형식 소스가 있으면 7942c72d 미만을 거부). IAM은 CDK 커밋 되돌림
- **보안 diff:** 배포된 `Knoria-App`과 `cdk diff Knoria-App --exclusively --security-only --no-change-set`로 비교했다(`docs/local/review/security-diff-eval-agent-A.log`). 새 정책 `EvaluationQueriesDocumentVectors` 하나, 문 하나: 공유 worker 역할(`text2sql-api-role`)에 `s3vectors:QueryVectors`·`s3vectors:GetVectors`, 리소스는 문서 벡터 인덱스 ARN(`props.documentVectorIndexArn`) 하나, 조건 `ArnEquals` `lambda:SourceFunctionArn` = `EvaluationWorker` 함수의 ARN(버전·별칭 없는 ARN). Lambda는 함수 코드가 실행 역할 자격 증명으로 부르는 AWS 호출의 요청 문맥에 이 키를 넣으므로, 같은 역할의 분석·JSON·질문·그래프 worker는 이 권한을 쓰지 못한다. 그 밖의 IAM·고객 역할 신뢰 변경은 없다. 사용자 승인(2026-10-19, 옵션 A): 별도 평가 역할 대신 이것을 골랐다. 고객 계정이 공유 worker 역할을 이름으로 신뢰해 새 역할로는 고객 계정 소스를 평가할 수 없기 때문이다 — infra 검사가 그 정책의 역할·액션 두 개·인덱스 리소스·조건(`EvaluationWorker`의 `Fn::GetAtt Arn`)을 고정하고, 다른 정책은 벡터를 이름하지 않는다. `VectorQuery`의 RUNS_AS와 `docs/aws-calls.txt`에 worker 추가 — 정책 커밋 되돌림

### 2026-11-05 — 프로젝트 리뷰 수정, 배포 전 검토

- **보안 diff:** 배포된 `Knoria-App`과 `cdk diff Knoria-App --exclusively --security-only`로 4bfef4e0c를 비교했다(61d5503f1은 테스트만 더한다)(`docs/local/review/security-diff-4bfef4e0c.log`). 새 Lambda `OperatorWorker`는 공유 worker 역할(`text2sql-api-role`)로 실행되고, 그 역할에 새 로그 그룹 `OperatorWorkerLogs`의 `logs:CreateLogStream`·`logs:PutLogEvents`가 더해진다. `EraseRedrive` 규칙의 대상과 `events.amazonaws.com`의 `lambda:InvokeFunction`이 `AnalysisWorker`에서 `OperatorWorker`로 옮겨간다. STS·S3·DynamoDB·Athena·Glue 권한과 고객 역할 신뢰는 그대로이고, API·steward·answerer·worker 역할에 운영자 함수 호출 권한은 없다. 사용자가 2026-11-05 승인했다. 롤백 시 IAM은 CDK 커밋과 함께 되돌아가고, 비율 분모는 질문 원문 규칙의 예전 의미로 돌아간다.

### 2026-11-14

- **보안 diff:** 배포된 `Knoria-App`과 `cdk diff Knoria-App --exclusively --security-only
  --no-change-set`로 비교했다(`docs/local/review/security-diff-bfa8beabc.log`). API 역할에 사용자 풀
  ARN 하나에 대한 `cognito-idp:DescribeUserPoolClient`·`CreateUserPoolClient`·`DeleteUserPoolClient`·
  `CreateManagedLoginBranding`만 더해진다. 다른 역할·고객 역할 신뢰·STS/S3/Glue/Bedrock 권한 변화는
  없다. IAM은 클라이언트 ID를 지정할 수 없으므로 코드가 `knoria-projects-` 이름의 클라이언트만 만들고
  지운다(웹 로그인·공유 MCP 클라이언트 삭제 불가, 테스트로 고정). 계정당 제한 범위는 20개(사용자 풀
  앱 클라이언트 한도 보호, 아직 철회 기능 없음). 사용자가 2026-11-14 이 권한과 두 보완을 승인했다.
  롤백 시 IAM은 CDK 커밋과 함께 되돌아가고, 이미 만든 전용 클라이언트는 남지만 옛 검증기가 거부한다.

### 2026-11-15 — MCP 인증 전환 릴리스 (Knoria 발급 토큰, 한 번 재로그인)

- **보안 diff:** 배포된 `Knoria-Data`·`Knoria-App`과 `cdk diff --exclusively --security-only`로
  비교했다(`docs/local/review/mcp-cutover-2026-11-15/sec-*.log`).
  - Data: 새 인가 테이블과 KMS 키 두 개의 키 정책. 서명 키는 `Knoria-App-McpAuth-<region>` 역할을 뺀
    모든 주체의 `kms:Sign`을 Deny한다. 로그인 상태 키는 로그 그룹 `/knoria/*/mcp-audit`과 Secrets Manager
    경유 사용만 허용한다. 기존 테이블·버킷 변경은 없다.
  - App: API 역할에서 `cognito-idp:CreateUserPoolClient`·`DeleteUserPoolClient`·`DescribeUserPoolClient`·
    `CreateManagedLoginBranding`이 빠지고, 관리 Lambda `lambda:InvokeFunction` 하나가 더해진다.
  - 새 역할은 다섯 개다(인가·관리·동기화·감사·origin digest). 권한은 다음과 같다.
    - 인가: 인가 테이블, 서명 키 Sign·GetPublicKey, 로그인 키 암복호화(`purpose=mcp-login-state` 조건),
      `AdminGetUser`, 주 테이블 `PROJECT#*`·`USER#*` 읽기.
    - 관리: 인가 테이블 `OWNER#`·`CONNECTION#`·`AUDIT#` GetItem·PutItem.
    - 동기화: `AdminGetUser`, 인가 테이블 `OWNER#`·`AUDIT#`·`SYNC#` 키.
    - 감사: 스트림 읽기와 SQS 실패 큐.
    - origin digest: `OriginVerify` 하나의 GetSecretValue.
  - MCP 역할에는 인가 테이블 `CONNECTION#`·`OWNER#`·`KEY_POLICY` GetItem과 서명 키 GetPublicKey만 더해진다.
  - 평문 origin secret은 Lambda 환경에서 사라지고 digest로 바뀐다.
  - 고객 역할 신뢰, STS·S3·Glue·Bedrock 권한 변화는 없다.

### 2026-11-17 — 문서 검색을 OpenSearch Serverless로 이전 (S3 Vectors 종료)

- **보안 diff:** 배포된 `Knoria-Data`·`Knoria-App`과 `cdk diff --exclusively --security-only`로 비교했다(`docs/local/review/concept-search-2026-11-17/sec-*.log`).
  - Data: OpenSearch Serverless 암호화 정책(AWS 소유 키), 네트워크 정책(HTTPS 데이터 API 공개, 대시보드 없음), NEXTGEN 컬렉션 그룹(최소 OCU 0, 최대 4/4), VECTORSEARCH 컬렉션을 추가한다.
    - S3 Vectors 버킷·인덱스는 이번 배포에서 유지한다. 운영 App이 import하고 있기 때문이며, 다음 Data 배포에서 템플릿에서 뺀 뒤(retain) 운영자가 삭제한다(사용자 승인).
  - App: S3 Vectors 정책 4개(Write/Delete/Query/EvaluationQueries)가 빠진다. API·worker·MCP·answerer 역할에 컬렉션 ARN 하나에 대한 `aoss:APIAccessAll`이 더해진다.
  - 데이터 접근 정책: worker는 색인 생성·수정·문서 쓰기·읽기, API는 읽기와 문서 쓰기(삭제), MCP·answerer는 읽기만 한다. 운영자 IAM 사용자 1명(`KNORIA_SEARCH_OPERATORS`, backfill·smoke용)은 worker 권한이다.
  - 변경점 1: 이전에는 공유 worker 역할 중 EvaluationWorker만 문서 벡터를 조회할 수 있었다(`lambda:SourceFunctionArn` 조건). 이제 worker 역할 전체가 컬렉션을 읽는다. 색인 쓰기·준비 확인에 읽기가 필요하고, 질문 worker의 지식 검색도 이 역할로 실행한다.
  - 변경점 2: 네트워크는 공개 엔드포인트다. SigV4 IAM과 데이터 접근 정책 둘 다 통과해야 쓸 수 있다.
  - 고객 역할 신뢰, STS·Glue·Athena·Bedrock 권한 변화는 없다.
- **보안 diff (Data):** `AWS::S3Vectors::VectorBucket`·`AWS::S3Vectors::Index`(둘 다 Retain)와 그 ARN 내보내기 1개 제거. 그 밖의 변경 없음. IAM 변화 없음(App의 S3 Vectors 정책은 46782e52에서 이미 빠졌다).

### 2026-11-17 — 업무 의미(meaning) 연결, 고른 지식의 씨앗(seeds), 지식 검색

- **보안 diff:** IAM 변경 없음. 질문 worker는 이미 분석 worker를 호출할 수 있고(`AnswerQuestionParts`), 컬렉션 접근·Nova 임베딩 권한은 46782e52에서 받았다. 환경 변수 `KNORIA_MEANING_WRITES=0`, `KNORIA_KNOWLEDGE_SEARCH=1`, `KNORIA_KNOWLEDGE_SELECTION=large` 추가. Nova는 지식 항목과 질문 문장에 쓴다(사용자 승인 2026-11-16).

### 2026-11-30 — 검색 인덱스에 S3 Vectors를 더하고 기본으로 한다

- **보안 diff (s3vectors 설치):**
  - Data: `AWS::S3Vectors::VectorBucket` 1개(`knoria-<ID>-search`, S3 관리형 암호화, Retain). 인덱스는 CloudFormation이 아니라 worker가 만든다(프로젝트마다).
  - App: `SearchVectorsWrite`(worker: GetIndex·CreateIndex·PutVectors·DeleteVectors·GetVectors·QueryVectors), `SearchVectorsDelete`(API: DeleteVectors·GetVectors·QueryVectors), `SearchVectorsQuery`(MCP·answerer: QueryVectors·GetVectors). 모두 그 버킷과 그 버킷의 `index/*`만. 검색 서비스 Lambda, 디렉터리 버킷, 잠금 테이블, 컬렉션 정책은 만들지 않는다. 환경 변수 `KNORIA_SEARCH_BACKEND=s3vectors`, `KNORIA_SEARCH_VECTOR_BUCKET`.
  - 변경점: 네트워크는 S3 Vectors의 공개 API(SigV4 IAM). 고객 역할 신뢰, STS·Glue·Athena·Bedrock 권한 변화 없음. 이미 배포된 설치는 `deploy.sh`가 지금 백엔드를 기본으로 고르므로 바꾸지 않으면 그대로다.

### 2026-11-17 — 검색 인덱스를 설치 때 고른다: LanceDB(기본) 또는 OpenSearch Serverless

- **보안 diff (lancedb 설치):**
  - Data: `AWS::S3Express::DirectoryBucket` 1개(단일 AZ, Retain), DynamoDB 잠금 테이블 1개(`base_uri`/`version`, Destroy). OpenSearch 컬렉션·정책은 만들지 않는다(옮기는 동안 한 번은 둘 다).
  - App: `SearchService` 함수와 그 전용 역할: `s3express:CreateSession`(그 버킷 ARN 하나), 잠금 테이블 읽기·쓰기, 로그·X-Ray. `SearchServiceInvoke` 정책: API·worker·MCP·answerer 역할에 그 함수 하나의 `lambda:InvokeFunction`. `aoss:APIAccessAll` 정책과 데이터 접근 정책은 빠진다. 환경 변수 `KNORIA_SEARCH_BACKEND`, `KNORIA_SEARCH_FUNCTION_NAME`(OpenSearch면 `KNORIA_SEARCH_ENDPOINT`).
  - 변경점: worker 역할 전체가 검색 서비스를 부를 수 있다(OpenSearch에서 worker 역할 전체가 컬렉션을 읽던 것과 같은 범위). 고객 역할 신뢰, STS·Glue·Athena·Bedrock 권한 변화 없음.

### 2026-11-19 — 프롬프트 파일화와 S3 판본 고정

- **보안 diff:** 배포된 `Knoria-App`과 `cdk diff Knoria-App --exclusively`로 96148b1d를 비교했다(`docs/local/review/security-diff-prompt-sets.log`). 바뀌는 IAM은 Answerer 실행 역할의 기존 `s3:GetObject` 문에 artifacts 버킷 `prompts/sets/*` 리소스 하나가 더해지는 것뿐이다. 다른 역할·액션·고객 역할 신뢰는 그대로다. API·worker 역할은 이미 버킷 객체를 읽는다. 사용자가 2026-11-19 승인했다. 롤백하면 IAM은 CDK 커밋과 함께 되돌아가고, 고정이 없는 함수는 패키지의 같은 파일을 읽는다.

### 2026-11-20 — 지식 키우기(BRIEF U1–U7): 영향 확장, 확인된 답, 고치기, 직접 입력, 빈틈 큐

- **보안 diff:** IAM 변경 없음. 19a5c4ae와 a72f166a의 `cdk diff`는 Lambda 함수와 AgentCore 런타임의 코드·환경 변수 갱신뿐이다(`docs/local/knowledge-growth/deploy-*.log`). 고객 역할 신뢰, STS·Glue·Athena·Bedrock 권한은 바뀌지 않았다.
- **환경 변수:** `KNORIA_JOIN_WRITES`(기본 0, 2026-11-20에 1). 사람이 더한 조인(`join.add`)을 읽는 릴리스가 롤백 기준이 된 뒤에만 쓴다.
- **새 API:** `POST …/questions/{id}/fix`(편집자이면서 전체 데이터 권한, Claude 호출), `POST …/knowledge/changes/join-measure`(전체 데이터 권한, 원천에 측정 쿼리 하나, 질문과 같은 스캔 상한), `GET/POST …/gaps`, `…/gaps/build`, `…/gaps/{key}/set-aside`(편집자이면서 전체 데이터 권한), `POST …/questions/{id}/feedback`(구성원 누구나, 답과 지식은 바꾸지 않음). 후보 적용(`…/versions/{n}/promote`)은 이제 영향 토큰을 요구한다.
- **모델과 데이터:** 고치기와 빈틈 요약은 Claude(Sonnet 5.5)만 쓴다. 보내는 것은 질문, QuerySpec, 답의 첫 행들, 그 답이 읽은 테이블의 컬럼·관측값이다. 빈틈 큐는 질문 문장을 Nova(`amazon.nova-2-multimodal-embeddings-v1:0`)로 임베딩한다. 질문 문장에 Nova를 쓰는 것은 2026-11-16 승인 범위다. 임베딩과 큐는 artifacts 버킷 `projects/<id>/gaps/`에 둔다.
- **사람에게 보이는 변화:** 확인된 질문이나 기준 질문의 답을 깨거나 바꾸는 변경은 동의 없이는 적용되지 않는다(화면, 후보, registry, 운영자 `--meant`). 사람이 더한 조인은 측정(부모를 찾는 자식 행 90% 이상, 부모 키 중복 없음)을 통과해야 쓴다. 자세한 내용은 `docs/KNOWLEDGE-GROWTH.md`.

### 2026-11-21 — 보안 점검(Bandit, Checkov, 의존성, 라이선스) 반영

- **API 접근 로그:** HTTP API 기본 스테이지에 접근 로그를 켠다(로그 그룹 `HttpApiAccessLogs`, 30일). 요청 ID, 호출 주소, 시각, 메서드, 경로, 상태, 길이, 지연만 쓰고 쿼리 문자열·헤더·본문은 쓰지 않는다. HTTP API는 API Gateway의 서비스 연결 역할로 쓴다(새 IAM 없음).
- **입력 처리:** 고객 Office 문서의 XML을 `defusedxml`로 읽는다(엔티티·DTD 거부). 카탈로그에서 온 테이블·컬럼 이름과 값을 SQL에 넣는 다섯 곳을 식별자·문자열 인용 함수로 바꿨다(이름에 따옴표가 있어도 이름으로 남는다). 보안용이 아닌 md5·sha1에 `usedforsecurity=False`를 밝혔다.
- **의존성:** 실배포 Python 패키지를 올렸다: pillow 13.0.0, pypdf 7.1.1, pyjwt 2.15.1, mcp 2.3.0(strands-agents 1.65.0), opentelemetry 1.45.2, certifi 2026.11.20. 웹 개발 도구(vite 8.3.8, vitest 5.1.1, undici·source-map-js·zod 하위 의존성)도 올렸다. 남은 것: bedrock-agentcore 1.1.5(취약점은 Code Interpreter `install_packages`, 쓰지 않음), Rust quick-xml(lancedb의 object_store·opendal이 고정, 읽는 XML은 S3 응답뿐), eslint의 minimatch(개발 도구, 메이저 고정).
- **라이선스:** `THIRD-PARTY-LICENSES.md`(`scripts/gen_third_party_licenses.py`). 강한 카피레프트 없음. Ontop 이미지의 Java 런타임(Temurin, GPL-2.0 + Classpath 예외)은 수정 없이 실행만 한다.
- 점검 원본과 분류: `docs/local/security-prep/`.

### 2026-11-22 — 문서 분석 r2: Office 렌더러 격리, 녹음 받아쓰기(Transcribe), 문서 연결

- **보안 diff:** 배포된 `Knoria-App`(945125518)과 `cdk diff Knoria-App --exclusively`로 fadbb6741을 비교했다(`docs/local/review/security-diff-connections-2026-11-22.log`). API 역할(DbAccessRole)에 `transcribe:StartTranscriptionJob`·`GetTranscriptionJob`·`DeleteTranscriptionJob`이 더해지며, 리소스는 이 계정·리전의 `transcription-job/knoria-*`뿐이다. Office 렌더러 역할은 문서 버킷의 `s3:GetObject`·`GetObjectVersion`(원본)과 `s3:PutObject`(변환본·렌더 PDF)를 잃고, 미리 서명된 URL로만 읽고 쓴다. 대신 VPC에 붙기 위한 관리형 정책 `AWSLambdaVPCAccessExecutionRole`을 받는다. 렌더러 전용 보안 그룹을 새로 만들며 송신은 전체를 허용하지만, 그래프 VPC의 격리 서브넷(인터넷·NAT 경로 없음, S3 게이트웨이 엔드포인트만)에 두므로 실제로 나갈 수 있는 곳은 S3뿐이다. 다른 역할·액션·고객 역할 신뢰는 그대로다. 사용자가 2026-11-22 배포를 지시했다. 롤백하면 IAM과 보안 그룹은 CDK 커밋과 함께 되돌아간다.
- **모델과 데이터:** 녹음·영상의 말소리를 글로 옮기는 데만 AWS Transcribe를 쓴다(2026-11-21 승인 범위, 프로젝트 설정으로 끌 수 있음). 분석은 계속 Claude만 쓴다. 문서 연결 화면의 "뜻 비교"는 사람이 누를 때만 Claude(Sonnet 5.5)에 두 문서의 정의 문장과 용어를 보내고, 결과는 artifacts 버킷 `projects/<id>/knowledge/term-meanings/`에 둔다.
- **새 API:** `GET …/knowledge/project-graph/documents`(문서 지도), `GET …/project-graph/documents/{id}`(문서 연결, 문서 읽기 권한), `POST …/project-graph/documents/{id}/meanings`(두 문서 모두 읽기 권한, Claude 호출 1회, 화면이 보여 준 정의만 비교), `GET …/project-graph/data?table|metric`(보는 사람의 범위 안 테이블·지표만). 모두 보는 사람의 권한이 적용된 프로젝트 그래프에서 읽는다. MCP와 에이전트는 GET 두 경로(`get_related_knowledge`)만 쓴다.

### 2026-12-01 — Knoria가 만드는 JDBC 연결 (방식 B)

- **새 역할 두 개.** 설치 ID가 있는 설치에만 생긴다(`ManagedConnections` construct). worker와 API의 역할은 넓히지 않는다.
  - **Discovery**: 읽기 전용이다.
    - 허용: `rds:DescribeDBClusters/DBInstances/DBSubnetGroups`, `redshift:DescribeClusters/ClusterSubnetGroups`, `redshift-serverless:ListWorkgroups/GetNamespace`, `ec2:DescribeVpcs/Subnets/RouteTables/VpcEndpoints/SecurityGroupRules`, `secretsmanager:ListSecrets`.
    - 모두 `*`다. describe·list 호출은 계정보다 좁은 리소스를 받지 않는다.
    - 비밀의 값(GetSecretValue)은 읽지 않는다.
  - **Provisioner**: 연결의 리소스를 만들고 지운다. 모든 이름은 설치 접두어 안에 있다.
    - 접두어: `knoria-<id>-conn-*`. 카탈로그는 `knoria_<id>_*`, Athena가 만드는 스택·Lambda는 `athenafederatedcatalog[-_]knoria[-_]<id>[-_]*`.
    - 역할: `iam:CreateRole`·`PutRolePolicy`는 `iam:PermissionsBoundary`가 설치의 boundary일 때만 된다. `iam:PassRole`은 `…-connector` 역할만, `lambda.amazonaws.com`에게만 넘긴다.
    - SG: `ec2:CreateSecurityGroup`·`CreateVpcEndpoint`·`CreateTags`에는 요청 태그 `knoria:install` 조건이 붙는다. 자기 SG의 egress 변경·삭제와 엔드포인트 삭제에는 리소스 태그 조건이 붙는다.
    - **고객 SG(DB, 엔드포인트)의 inbound 규칙**은 `ec2:AuthorizeSecurityGroupIngress`·`RevokeSecurityGroupIngress`로 다룬다. 고객 그룹에는 우리 태그가 없어서 조건으로 좁힐 수 없다.
      대신 코드가 세 가지를 지킨다: 사람이 화면에서 동의한 규칙 하나만(출발지 = 커넥터 SG, 그 포트), 규칙 ID로 기록하고, 지울 때 그 ID만 지운다.
    - 그 밖: Glue 연결, Athena 카탈로그, CloudFormation 스택, Lambda(Athena 이미지 `athena-federation-repository` 읽기), 새 DB 사용자의 비밀. 모두 접두어 안이다.
- **Boundary**(`knoria-<id>-conn-boundary`): 연결 역할이 할 수 있는 최대 범위다.
  - 커넥터: 비밀 읽기, 자기 로그, ENI, spill, 자기 Glue 연결.
  - 읽기 역할: 자기 카탈로그 메타데이터, 설치 워크그룹 질의, 커넥터 호출, results·spill.
  - 사람이 고른 고객 비밀은 우리 접두어가 아니다. 그래서 boundary는 `secretsmanager:GetSecretValue`와 `kms:Decrypt`(`kms:ViaService=secretsmanager`)만 `*`로 둔다. 실제 대상은 역할마다 인라인 정책이 ARN 하나로 정한다.
- **프로젝트 읽기 역할**: 수동으로 만들던 것과 같은 신뢰다. `Knoria-<id>-Worker`, ExternalId `knoria-<project>`, 세션 `text2sql-knoria-*`. worker 권한은 바뀌지 않는다(기존 `sts:AssumeRole`의 세션 이름 조건).
- **새 버킷과 워크그룹**: `ManagedConnectionsBucket`(results/와 spill/ 하루 뒤 만료, 공개 차단, SSL 강제)과 워크그룹 `knoria-<id>-conn`.
- **API**: 두 함수의 `lambda:InvokeFunction`만 더해진다.
  - 시작·삭제·DB 목록은 프로젝트 Owner이면서 데이터 범위 전체인 사람만 한다. 진행 조회는 Editor도 한다.
  - 소스를 지우면 연결도 지운다. 프로젝트는 연결이 모두 지워진 뒤에만 지워진다.
- **고객 소유물**: DB, DB의 SG, 기존 비밀은 바꾸거나 지우지 않는다. 예외는 동의한 규칙 하나와, 동의를 받고 읽는 비밀이다.
  동의마다 문구와 대상을 연결 기록(`MANAGED_CONNECTION#`)에 남긴다.
- **남는 위험(provisioner가 뚫렸을 때)**: boundary가 비밀 읽기를 `*`로 허용하므로, provisioner가 접두어 역할에 아무 비밀의 ARN을 적은 정책을 붙일 수 있다.
  - 그 역할로 코드를 돌리는 길은 막았다. `lambda:CreateFunction` 등은 `aws:CalledVia`가 Athena 또는 CloudFormation일 때만 되므로(Athena가 먼저 호출자로 함수를 확인한다: 2026-12-01 시험), provisioner가 직접 만들지 못하고 Athena의 스택만 함수를 만든다. 이미지는 Athena의 것이고, `UpdateFunctionCode`는 주지 않는다.
  - 인라인 정책에는 비밀 ARN 하나만 적는다. 이것은 코드(`connector_policy`)와 그 테스트가 지킨다. IAM으로는 강제할 수 없다.
  - provisioner는 Owner가 시작한 API 호출로만 불린다.
  - 연결 확인(ListDatabases) 때 Athena가 호출자 권한으로 커넥터를 부르므로, provisioner는 설치 접두어 커넥터의 `lambda:InvokeFunction`을 가진다(코드를 바꾸는 권한은 없다).
- **시험**: §2 시험(`docs/local/jdbc-provision/SPIKE.md`). rollback-check 44/44(배포된 c9ee88e78이 이 트리가 쓴 managed 소스와 연결 기록을 읽음). CDK 테스트가 두 역할의 권한을 `docs/narrow-roles.json`과 같게 묶는다.

### 2026-12-04 — 보안 점검 반영: 접근 로그, 알람 토픽 암호화, Container Insights

- **보안 diff (Knoria-Data)**: 새 버킷 `AccessLogs`(SSE-S3, 공개 접근 전부 차단, SSL 강제, ObjectOwnership `BucketOwnerPreferred`, 90일 뒤 만료, RETAIN).
  - 버킷 정책 한 문장이 추가된다(리소스 정책 변경): `logging.s3.amazonaws.com`에 `s3:PutObject`를 `AccessLogs/*`에만, `aws:SourceAccount` = 이 계정일 때만 허용한다. 다른 계정의 버킷은 이 버킷으로 로그를 보내지 못한다.
  - Artifacts·Datalake·Copies·Documents가 각자 접두어(`artifacts/`, `datalake/`, `copies/`, `documents/`)로 서버 접근 로그를 남긴다. 버킷의 ACL에는 로그 전달 권한(LogDeliveryWrite)을 주지 않는다. 전달은 위 버킷 정책으로만 한다.
  - AccessLogs 자신은 로그를 남기지 않는다. 남기면 자기에게 로그를 쓴다. 그래서 Checkov `CKV_AWS_18`을 그 이유와 함께 건너뛴다(템플릿 Metadata).
- **보안 diff (Knoria-App)**:
  - Site 버킷이 `site/`로 접근 로그를 남긴다.
  - CloudFront 배포가 표준 로그를 `AccessLogs`의 `cloudfront/`에 남긴다. 이 방식은 버킷 ACL에 `awslogsdelivery` 권한을 쓰므로 CloudFront가 배포 때 그 권한을 더한다. ACL을 쓸 수 있게 하려고 `BucketOwnerPreferred`로 두었다.
  - 새 KMS 키 `MonitoringAlarmsKey`(자동 교체 켬, 스택과 함께 삭제되며 30일 대기)를 만들고 알람 토픽(`MonitoringAlarms`)을 그 키로 암호화한다(Checkov `CKV_AWS_26`).
  - 키 정책에 한 문장이 추가된다: `cloudwatch.amazonaws.com`에 `kms:Decrypt`와 `kms:GenerateDataKey*`를 허용하되 `aws:SourceAccount` = 이 계정일 때만이다. AWS 관리형 키(`alias/aws/sns`)를 쓰지 않는 것은 CloudWatch 알람이 그 키로 암호화된 토픽에 발행하지 못하기 때문이다. 토픽에 발행하는 것은 알람뿐이다.
- **보안 diff (Knoria-Ontop)**: 클러스터에 Container Insights를 켠다(`containerInsights: enabled`). 엔진의 CPU, 메모리, 재시작이 CloudWatch에 남는다. IAM 변경은 없다.
- **IAM**: 역할의 권한은 바뀌지 않는다. 바뀌는 것은 위의 버킷 정책 한 문장과 키 정책 한 문장뿐이다. 고객 쪽 변경은 없다.
- **추가 (같은 날, 빠진 버킷)**: 설치 ID가 있는 App의 `ManagedConnections` 버킷(Athena 결과와 커넥터 spill, 1일 만료)이 빠져 있었다. 이 버킷도 `connections/`로 `AccessLogs`에 접근 로그를 남긴다. IAM과 버킷 정책은 바뀌지 않는다(위 정책 문장이 이 계정의 모든 버킷을 받는다). 인프라 테스트가 App의 모든 버킷(Site, ManagedConnections)이 각자 접두어로 로그를 남기는지 확인한다.
- **확인**: 배포 뒤 다음을 본다.
  - 접두어마다 접근 로그 객체가 생기는지 본다(S3 서버 접근 로그는 몇 시간 늦게 올 수 있다). `aws s3api get-bucket-logging`으로 ManagedConnections 버킷의 `connections/`도 본다.
  - 알람 하나를 `aws cloudwatch set-alarm-state`로 ALARM으로 바꾼 뒤, 토픽의 `NumberOfMessagesPublished`가 늘고 `NumberOfNotificationsFailed`가 0인지 본다.
- **되돌리기**: 이 커밋 이전 App·Data·Ontop으로 배포(`rollback-to`). AccessLogs 버킷은 RETAIN이라 남는다.

### 2026-12-04 — CSV 테이블 다시 가져오기(타입만 바뀌는 재가져오기)

- **보안 diff (Knoria-App)**: `CsvCatalog` 정책(API 역할과 worker 역할)에 `glue:UpdateTable` 하나를 더한다. 리소스는 그대로(이 계정·리전의 catalog, CSV DB 접두어(`names.csvDatabasePrefix`)의 `database/…*`, `table/…*/*`)라서 Knoria가 만든 CSV·파일 소스 DB의 테이블만 바꿀 수 있다. 고객 DB, 복사본(`kcopy_*`), 고객 역할 신뢰는 바뀌지 않는다. 다른 액션도 더하지 않는다. 이유: `POST .../csv-tables/reimport`가 테이블을 옆에 새로 만든 뒤(`{name}__next_{run}` CTAS) 원래 테이블의 열·위치를 Glue 변경 한 번으로 바꾼다(`csv_warehouse.replace_table`). 그래서 질문은 바뀌기 직전까지 옛 테이블을 읽고, 실패하면 옛 테이블이 그대로 남는다. DeleteTable 다음에 CreateTable을 하면 그 사이에 테이블이 없는 순간이 생기므로 쓰지 않는다. docs/aws-calls.txt에 `glue UpdateTable | glue:UpdateTable | worker api` 줄을 넣었다. 인프라 테스트가 이 줄을 실행하는 역할마다 그 액션이 있는지 확인한다.
- **확인**: 배포 뒤 임시 CSV 프로젝트 하나에서 재가져오기를 실행하고, 원래 테이블 이름의 Glue 열 타입이 `decimal(p,s)`로 바뀌었는지, `__next_` 테이블이 남지 않았는지 본다.
- **되돌리기**: 이 커밋 이전 App으로 배포(`rollback-to`). 이미 바뀐 테이블은 새 타입으로 남는다(데이터는 같은 파일에서 다시 만든 것이다).

### 2026-12-10 — 보안 점검(PSM) 남은 수정: Ontop 태스크 역할과 엔진 로그, 알람 토픽과 감사 실패 큐의 TLS

- **보안 diff (Knoria-Ontop)**: 태스크 역할의 DynamoDB 권한이 `grantReadData`(메인 테이블과 `index/*`에 `BatchGetItem`·`ConditionCheckItem`·`DescribeTable`·`GetItem`·`GetRecords`·`GetShardIterator`·`Query`·`Scan`)에서 `dynamodb:GetItem` 하나로 줄어든다(PSM ECS5·ECS9). 리소스는 메인 테이블 ARN뿐(인덱스 없음)이고, 조건은 `ForAllValues:StringLike` `dynamodb:LeadingKeys` = `PROJECT#*`다. 라우터가 테이블에 하는 일은 `router.py` `_item()`의 `aws dynamodb get-item`(키 `PK=PROJECT#<id>`, 활성 버전과 물어본 버전) 하나뿐이다(라우터와 엔트리포인트의 다른 AWS 호출은 S3 `cp`뿐). 메인 테이블은 AWS 소유 키로 암호화되어(두 계정 모두 `SSEDescription` 없음) KMS 권한은 필요 없다. S3 읽기(`projects/*/knowledge/*`)는 그대로다.
  - 엔진 로그(PSM ECS7): 태스크 환경에 `ONTOP_LOG_LEVEL=WARN`을 더한다. Ontop CLI 5.5.0의 `ontop` 스크립트가 이 변수를 받아(없으면 `info`) `log/logback.xml`의 root 레벨(`${ONTOP_LOG_LEVEL:-INFO}`)로 넘긴다. INFO에서는 엔진이 버전을 읽을 때 매핑마다 `R2RMLToSQLPPTriplesMapConverter`가 source query(고객 SQL)를 남겼다. 남는 WARN·ERROR 줄(OWL 2 QL 번역 경고, 번역 예외와 스택)에는 SQL이 없다(우리 계정 14일, 새 계정 최근 3,000줄에서 확인). 라우터의 줄(`ontop.start`·`ontop.request`·`ontop.busy`, `scripts/ontop_capacity.py`가 읽는 것)은 엔진 로그가 아니라 그대로 남는다. 이미지는 바뀌지 않는다.
  - 태스크 정의가 새 리비전이 되어 서비스가 태스크를 교체한다(태스크 1개, minHealthyPercent 0). 교체 중에 번역하지 못한 질문은 다음 경로로 넘어가고, 새 태스크에서는 프로젝트마다 첫 번역이 엔진을 다시 띄운다.
- **보안 diff (Knoria-App)**:
  - 알람 토픽(`MonitoringAlarms`)에 토픽 정책(`AWS::SNS::TopicPolicy`)이 새로 생긴다(PSM SNS3). 지금은 SNS 기본 정책이다(`__default_statement_ID`: `Principal AWS *`, `AWS:SourceOwner` = 이 계정, Publish·Subscribe·SetTopicAttributes 등 8개 액션). 새 정책은 이것을 대신하는 두 문장이다.
    - Deny: `aws:SecureTransport` = `false`이면 모든 주체의 `sns:Publish`.
    - Allow: `cloudwatch.amazonaws.com`의 `sns:Publish`, `aws:SourceAccount` = 이 계정이고 `aws:SourceArn`이 이 계정·리전의 `alarm:*`일 때만.
    - Allow 문장이 필요한 이유: 기본 정책이 없어지면 토픽의 유일한 발행자인 CloudWatch 알람을 허용하는 문장이 없다. CloudWatch는 서비스 주체로 발행한다(키 정책이 이미 `cloudwatch.amazonaws.com`을 허용하는 것과 같다). 이 계정의 사람과 역할은 자기 IAM 정책으로 토픽에 접근한다(전과 같다).
  - MCP 감사 실패 큐(`McpAuthorizationAuditFailures`)에 큐 정책(`AWS::SQS::QueuePolicy`)이 새로 생긴다(PSM SQS4): `aws:SecureTransport` = `false`이면 모든 주체(`AWS *`)의 `sqs:*`를 Deny한다. 문서 큐 두 개에는 이미 같은 정책이 있다. 이 큐에 보내는 것은 감사 함수의 스트림 이벤트 소스(실패 배치)뿐이다.
- **IAM**: 넓어지는 역할 권한은 없다. Ontop 태스크 역할이 좁아지고, 리소스 정책은 위의 토픽 정책과 큐 정책이 새로 생긴다. 고객 쪽 변경은 없다. 인프라 테스트가 태스크 역할의 DynamoDB 권한(GetItem 하나와 LeadingKeys 조건), 태스크의 `ONTOP_LOG_LEVEL`, 토픽 정책의 두 문장, App의 모든 큐 정책의 SecureTransport Deny를 확인한다.
- **확인**: 배포 뒤 다음을 본다.
  - Ontop 경로를 타는 질문 하나가 번역되는지 본다. 새 태스크 로그에 `AccessDenied`와 source query 줄이 없어야 한다.
  - 알람 하나를 `aws cloudwatch set-alarm-state`로 ALARM으로 바꾼 뒤, 토픽의 `NumberOfMessagesPublished`가 늘고 `NumberOfNotificationsFailed`가 0인지 본다.
  - `aws sqs get-queue-attributes --attribute-names Policy`로 감사 실패 큐 정책에 SecureTransport Deny가 있는지 본다.
  - 함수의 `KNORIA_COMMIT`과 태스크 정의의 리비전·환경으로 배포된 커밋을 확인한다.
- **되돌리기**: 이 커밋 이전 Ontop·App으로 배포(`rollback-to`). 토픽 정책과 큐 정책은 그 배포에서 지워진다. 지워진 뒤 `aws sns get-topic-attributes`로 토픽이 기본 정책으로 돌아왔는지 본다.

### 2026-12-10 — 새 DB 사용자 비밀번호를 CloudFront 필드 수준 암호화로 받는다 (PSM CFR7)

- **보안 diff (Knoria-App, 설치 ID가 있는 App만: JDBC 연결 방식 B가 있는 곳)**:
  - 연결 시작이 바뀐다. 전에는 JSON `POST /projects/{id}/connections`였고, 이제는 form `POST /projects/{id}/connections/start`다. form의 `picked`는 고른 것의 JSON이고, `password`는 새 DB 사용자의 비밀번호다.
    - 옛 JSON 경로는 없어진다(405).
    - `picked.new_secret`은 사용자 이름뿐이다(`NewSecret.password` 삭제). JSON에 비밀번호를 적어도 읽지 않는다.
  - CloudFront behavior가 하나 생긴다: `/api/projects/*/connections/start`이고, `/api/*`보다 앞이다(CloudFront는 먼저 맞는 패턴을 쓴다).
    - 원점(HTTP API, `x-knoria-origin` 헤더), 캐시·원점 요청·응답 헤더 정책, HTTPS 전용, 모든 메서드는 `/api/*`와 같다.
    - 다른 점은 필드 수준 암호화 설정(`FieldLevelEncryptionId`)이 붙는 것 하나다. L2에 그 속성이 없어 `CacheBehaviors.0`에 override로 넣는다. 인프라 테스트가 그 behavior가 이 경로인지 확인한다.
  - 새 리소스:
    - KMS 키 `PasswordEncryptionKey1`: RSA_2048, ENCRYPT_DECRYPT. 비대칭 키라 자동 교체가 없다. 스택에서 빠지면 30일 대기 뒤 지워진다.
    - 배포용 함수 `PasswordEncryptionPublicKeyFunction`과 Provider: 배포 때 `kms:GetPublicKey`로 받은 공개 키(DER)를 PEM으로 바꾼다. 개인 키 재료는 없다.
    - CloudFront PublicKey `knoria-apne2-conn-password-1`.
    - FLE 프로필(같은 이름): provider ID `knoria-connections`, 필드 `password`.
    - FLE 설정: `application/x-www-form-urlencoded`만 그 프로필로 암호화한다. 모르는 content type과 query arg 프로필(`fle-profile`)은 원점으로 넘기지 않고 거절한다.
  - 키 정책(리소스 정책): CDK 기본 문장(계정 루트 `kms:*`)에 Deny 한 문장을 더한다. `aws:PrincipalArn`이 provisioner 역할이 아니면 모든 주체(`AWS *`)의 `kms:Decrypt`와 `kms:ReEncrypt*`를 거부한다. 계정 루트와 관리자, API 역할도 풀지 못한다.
  - provisioner가 비밀번호를 읽는 방법:
    - AWS Encryption SDK(4.0.7, Apache-2.0)로 메시지를 읽는다. 데이터 키는 KMS `Decrypt`(`RSAES_OAEP_SHA_256`)로 푼다.
    - CloudFront가 이 설치의 키로 암호화한 값이 아니면 `password_unreadable`로 거절하고 아무것도 만들지 않는다. execute-api로 직접 보낸 평문, 다른 키나 provider의 값, 데이터 키가 둘 이상인 메시지가 그렇다.
    - 그때 API는 연결 기록을 지우고 409로 답한다.
    - 로그에는 오류 종류(SDK 예외 이름, KMS 오류 코드)만 남는다. SDK의 로거는 WARNING 이상만 남긴다. info 줄이 메시지의 암호화 컨텍스트를 적기 때문이다.
- **IAM**:
  - provisioner 역할에 `kms:Decrypt` 하나를 더한다. 리소스는 비밀번호 키 ARN이고, 조건은 `kms:EncryptionAlgorithm` = `RSAES_OAEP_SHA_256`다.
  - 배포용 역할 두 개가 새로 생긴다.
    - 공개 키 함수의 역할: `kms:GetPublicKey`를 그 키에만, 그리고 기본 Lambda 로그 권한.
    - Provider 프레임워크의 역할: 공개 키 함수의 `lambda:InvokeFunction`.
  - API 역할은 바뀌지 않는다. 풀 권한이 없고, 키 정책도 막는다. 고객 쪽 변경은 없다.
  - docs/aws-calls.txt의 `kms Decrypt` 줄에 provisioner를, docs/narrow-roles.json의 provisioner에 `kms:Decrypt`를 더했다.
  - 인프라 테스트가 확인하는 것: behavior의 순서와 설정, 키 정책의 Deny, 복호화 권한이 provisioner 역할에만 있는지, 공개 키 함수가 `kms:GetPublicKey`만 갖는지.
- **화면**: 보이는 것은 바뀌지 않는다. 연결 시작 요청만 form으로 `/connections/start`에 간다. 비밀번호는 UTF-8 base64url(패딩 없음)로 보낸다. 거절 문구 `password_unreadable`을 한국어, 영어, 일본어로 더했다.
- **확인**: 배포 뒤 다음을 본다. 비밀번호를 드러내지 않고, 고객에게 보이는 것을 만들지 않는다. 자세한 것은 RUNBOOK의 "새 DB 사용자 비밀번호 키"에 있다.
  - `aws cloudfront get-distribution-config`: 위 behavior가 `/api/*` 앞에 있고 `FieldLevelEncryptionId`가 붙었는지 본다.
  - `get-field-level-encryption-config`와 `get-field-level-encryption-profile`: content type, 프로필, `password` 필드, provider ID, 두 Forward 값이 false인지 본다.
  - `aws kms get-key-policy`: Deny 문장의 `aws:PrincipalArn`이 provisioner 역할인지 본다.
  - 가장자리 확인(가짜 프로젝트 ID, 토큰 없음, 비밀번호 칸에는 임의 문자열): JSON body는 CloudFront가 막는다(4xx, API 로그에 요청 없음). form은 API까지 가서 401이다.
  - 함수의 `KNORIA_COMMIT`으로 배포된 커밋을 확인한다.
- **되돌리기**: 이 커밋 이전 App으로 배포(`rollback-to`).
  - behavior, FLE 설정·프로필·PublicKey, 배포용 함수가 지워진다. KMS 키는 30일 대기 뒤 지워진다.
  - 화면과 API는 같은 App 배포라 함께 옛 JSON 경로로 돌아간다.

### 2026-12-11 — Ontop 이미지의 Java 런타임을 Amazon Corretto 21로

- **바뀐 것**: Ontop 이미지가 Eclipse Temurin 21(Docker Hub, Ubuntu 22.04) 대신 Amazon Corretto 21 headless(public ECR, Amazon Linux 2023)를 쓴다. digest로 고정한다(`packages/apps/ontop/Dockerfile`). 이제 Docker Hub에서 받는 기본 이미지는 없다.
- **함께 바뀐 것**: AWS CLI가 Ubuntu 패키지의 v1에서 Amazon Linux의 v2(2.38.0)로 바뀐다. router가 쓰는 `aws dynamodb get-item --query --output text`와 `aws s3 cp --only-show-errors`는 v2에서도 같다. router는 Python 3.10 이상의 문법을 쓰는데 Amazon Linux의 python3은 3.9라서, router는 python3.12로 돈다(`entrypoint.sh`). 이미지는 469MB에서 755MB로 커진다(arm64, 로컬 빌드).
- **라이선스**: Corretto도 OpenJDK 배포판이라 GPL-2.0 + Classpath 예외다. 수정 없이 런타임으로 실행만 한다(`THIRD-PARTY-LICENSES.md`).
- **확인**: 두 이미지를 같은 지식 파일로 로컬에서 띄워 SPARQL 세 개의 SQL을 비교했다. 둘은 바이트까지 같았다. 하나는 Ontop이 붙이는 별칭 번호만 달랐는데, 같은 이미지를 다시 시작해도 바뀌는 번호다(Corretto는 다시 시작한 Temurin과 같은 SQL을 냈다). 노출(포트, 경로, 보안 그룹)과 권한은 바뀌지 않는다.
- **배포**: 다음 App 배포에서 Ontop 태스크가 새 이미지로 바뀐다. 배포 뒤 Ontop 준비(`/ontop/prepare`)와 한 질문의 Ontop 경로를 본다.
