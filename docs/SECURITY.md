# 보안 모델

Knoria가 무엇을 누구에게 허락하는지, 그것을 어디서 지키는지, 무엇이 남는 위험인지, 그리고 아직 열어 둔 선택지. 각 항목은 그것을 지키는 코드나 테스트를 가리킨다. 릴리스 4 기준이다(2026-09-30).

## 위협 모델

- **지키는 것:**
  - 고객 웨어하우스의 데이터와 스키마(질문의 답, 표본, 테이블·컬럼 이름).
  - 프로젝트의 지식(용어, 지표, 규칙), 올린 문서, 질문과 답.
  - 우리 계정의 권한.
- **믿지 않는 것:**
  - 프로젝트 멤버: 그 사람의 스코프 밖을 읽으려 할 수 있다.
  - 모델이 쓴 SQL과 SPARQL, 모델이 고른 이름: 스코프 밖을 가리키거나 쓰기를 섞을 수 있다.
  - 인터넷에서 온 요청: CloudFront를 거치지 않고 API 원점을 직접 부를 수 있다.
  - 빌드가 받는 이미지와 패키지.
- **경계:**
  - 브라우저 ↔ CloudFront/WAF ↔ API.
  - API와 worker ↔ 고객 계정(가정한 역할).
  - 코드 ↔ 모델(Bedrock).
  - 저장소 ↔ 원격(아직 없음).

## 사람: 로그인과 역할

- **로그인:** Cognito 사용자 풀이다. 가입은 관리자만 받는다(`selfSignUpEnabled: false`). 사용자 이름이나 이메일로 로그인한다. 사용자 풀에는 삭제 보호가 켜져 있다(`packages/infra/stacks/app-stack.ts`).
- **토큰:** API는 Cognito 토큰을 검증한다. `KNORIA_AUTH_MODE=dev`는 명시할 때만 켜지고, Cognito 설정이 빠진 배포는 시작하지 않는다(`packages/application/settings.py`).
- **MFA:** 끔(사용자 결정). 켜면 로그인 흐름이 바뀐다.
- **프로젝트 역할:** owner, editor, viewer. 라우트마다 필요한 역할을 요구한다(`access.py`의 `require`). 스코프가 걸린 멤버는 프로젝트 전체를 보는 화면(문서, 변경 묶음)을 읽지 못한다(`require_whole_data`).

### 외부 에이전트: MCP

- stdio는 그 사람의 API access token으로 기존 API를 부른다.
- 원격 `/api/mcp`는 전용 공개 Cognito client와 scope를 사용한다. 토큰의 서명·issuer·
  만료·access 용도·client ID·scope 및 `aud`가 MCP의 정확한 URL인지 검사한다
  (`packages/apps/mcp/src/knoria_mcp/auth.py`). 웹 로그인 client의 토큰을 받지 않는다.
  클라이언트는 사전 등록된 callback과 PKCE S256, OAuth resource indicator를 사용한다.
- 원격 요청의 검증된 subject를 요청 문맥에서 읽어 내부 API Principal로 넘긴다.
  다른 HTTP 서비스로 bearer token을 넘기거나 `app.state`에 현재 사용자를 저장하지 않는다.
  프로젝트·스코프·질문 소유권 검사는 같은 API 라우트가 다시 한다(`remote.py`).
- 기본 챗봇은 로그인 뒤 서버 내부의 MCP SDK client를 사용한다. 사용자·프로젝트를
  요청마다 고정하며 bearer token 전달이나 공용 관리자 계정은 없다(`mcp_bridge.py`).
  `/chat/...`은 MCP를 소비하는 경계이고 MCP 내부에서는 원래 서비스 라우트만 부른다.
  answerer의 새 경로는 자기 질문 전용 worker(`ChatQuestionWorker`)만 호출하며 원격 MCP의
  질문 worker·Bedrock·일반 worker를 쓰지 않으며, 그 권한도 없다(전환 릴리스에서 한 릴리스
  동안 둔 이전 이미지 권한은 지웠다, RUNBOOK "answerer 권한 축소").
  원본 데이터는 API의 공개 JSON만 전달하고, 큰 값은 페이지마다 권한·내용 revision을
  확인한다. 클라이언트 캐시는 끄고 데이터 변경 시 이전 조각은 폐기한다.
- MCP는 지식·문서 조회와 질문·되묻기·중지만 제공한다. 공개 API 라우트를 다시 노출하거나
  지식 승인·멤버 변경·파일 업로드·임의 SQL 실행 도구를 만들지 않는다.
  `reply(remember=true)`는 기존 검토 대기 학습 흐름에만 들어간다.
- MCP Lambda는 전용 역할을 사용한다(`docs/narrow-roles.json`의 `mcp`).
  Glue·Step Functions·Bedrock·STS 권한이 없고 S3 쓰기·삭제는 질문 본문 접두사에 한정한다.
  내부 API에는 필요한 조회·접수 라우트만 연결하고 로컬 모델·SQL 실행은 막는다.
  호출 가능한 worker도 저장된 질문 ID와 `ask`만 받는 진입점이다
  (`knoria_worker.question_worker`). 일반 worker의 삭제·분석 동작을 직접 부를 수 없다.
- callback과 CORS 목록은 배포 때 각각 명시한다. Knoria origin이나 localhost를
  자동 추가하지 않으며, 빈 CORS 목록은 브라우저 origin을 모두 거절한다.
  CloudFront 원점 비밀과 호스트 검증도 적용한다.
  MCP는 예약 동시성 5·28초, MCP 질문 worker는 4·900초, 기본 챗봇 질문 worker는 20·900초다. 도구는 20초·96 KB,
  원본 데이터 리소스만 응답당 1.4 MB로 제한한다(원본 조각 1 MB, API 전체 읽기 16 MiB).
  원본을 반환하는 도구는 없다. 모델은 도구의 요약과 범위 읽기로 답한다.
- 사용자당 최상위 실행 질문은 2개까지다. API·answerer·MCP·프로젝트가 자리를 공유하며
  DynamoDB의 조건부 쓰기로 확보한다. 질문 최초 저장도 같은 자리의 소유를 트랜잭션에서
  확인한다. 한꺼번에 온 요청이나 뒤늦은 접수가 상한을 넘길 수 없고, 거절은 429다.
  분할 작업이 모두 끝나야 자리를 회수한다. 만료 처리와 worker 시작도 질문 revision으로
  경합을 판정한다(`application/questions/admission.py`, `test_question_admission.py`).
- 질문을 읽을 때 권한이 좁아졌으면 이전 행·SQL·근거를 다시 내보내지 않는다.
  이미 외부 클라이언트가 받은 데이터까지 회수할 수는 없다. 클라이언트에도
  `withheld` 응답 뒤 이전 내용을 재사용하지 말도록 알린다.
- 문서 원문과 값은 신뢰할 수 없는 입력으로 표시하고, revision과 구간 위치로 인용한다.
  문서의 주장과 승인된 지표 정의, 명시적으로 읽은 후보 지식 버전을 구분한다.
- 검증: `packages/apps/mcp/tests`의 표준 SDK OAuth/stdio/HTTP 연결, 서로 다른 사용자
  동시 호출, 권한 축소, 원점 차단, 오래된 근거 거절. 운영 연결 설정은 `docs/MCP.md`.

## 테넌시: 데이터 스코프

owner가 멤버의 스코프(테이블, 컬럼)를 정한다. 두 벽이 지킨다.

1. **SQL 방화벽(`core/query/firewall.py` `guard_sql`):**
   - 어느 경로가 쓴 SQL이든(QuerySpec 컴파일러, Ontop, 모델이 쓴 SQL, steward의 측정) 실행 전에 검사한다.
     - 한 문장의 조회여야 한다.
     - 지식에 있는 한 소스의 테이블만 읽어야 한다.
     - 그 사람이 볼 수 없는 테이블과 컬럼은 읽지 못한다.
   - 스코프를 확인하는 두 방식이 서로를 교차 검사한다: 이름 해석(`_check_columns`)과 sqlglot 바인딩(`_check_bound`).
   - 모델이 보는 지식도 스코프만큼 좁힌다(`visible`).
   - 다음 릴리스(5)에서는 방화벽의 입력을 차등 테스트로 고정한다. 공격 모음과 그 변형, 스위트의 호출 1179건을 옮기기 전의 방화벽과 같게 읽는지 본다(`test_firewall_reads.py`).
2. **엔진(`core/sources/scope_policy.py`):**
   - 테이블 스코프가 있는 사람의 쿼리는 STS 세션 정책으로 가정한 세션에서 돈다. 그 정책은 스코프의 테이블만 허락하므로, 방화벽에 결함이 있어도 AWS가 스코프 밖 테이블을 거부한다.
   - 웨어하우스 소스는 고객 역할로, CSV 소스는 우리 계정의 `CsvScopedReader`로 가정한다. 운영 확인은 `knoria_ops scope-probe`로 한다.

- **남는 위험:**
  - 컬럼은 엔진이 지키지 못한다. Athena는 파일 전체를 읽는다. 컬럼 거부는 방화벽만 지킨다.
  - JDBC와 connector 소스는 방화벽만 지킨다. 화면에 그렇게 표시한다.
- **좁아진 스코프와 지난 답:** 저장된 답은 읽을 때마다 그 사람의 지금 스코프로 다시 본다(`application/questions/answer_scope.py`, 검사는 `access.reads_within`). 답과 비교(Ontop)의 SQL이 읽은 테이블이 모두 스코프 안이고, 지금 거부된 컬럼을 이름이나 `*`로 읽지 않았을 때만 그대로 보인다. 아니면 질문만 보이고 행, SQL, 숫자, 해석은 빠진다. 이유 코드는 `access.narrowed`다(`withheld`). 읽지 못하는 SQL도 같다. 일부만 보는 멤버에게는 문서 근거(evidence)도 빼고 보인다.
  - 거치는 길: 질문 하나, 대화 기록, 묻기와 답하기의 응답, 중지, answerer의 스트림, steward 대화의 시작(답의 행이 모델에 가지 않는다), 같은 대화의 다음 질문이 읽는 앞 턴. 비교와 판단 기억은 거부한다(403). 평가와 영향 확인은 이미 모든 데이터를 보는 사람만 쓴다(`require_whole_data`). 스코프는 뷰어에게만 정하므로 편집자의 예시 목록은 그대로다.
  - 가려진 질문은 저장하지 않는다(`unwithheld`). 저장된 답은 그대로라 스코프를 되돌리면 다시 보인다.
- **볼 수 없는 규칙:** 행 규칙(표시된 행 빼기, 부모 테이블의 규칙)은 스코프와 상관없이 적용한다. 그 사람이 볼 수 없는 규칙은 적용하되 이름을 대지 않는다.
  - 답의 SQL과 알림 어디에도 그 규칙의 컬럼, 값, 규칙만 읽는 테이블은 나오지 않는다(`test_scope_rules.py`). 다음 릴리스의 답이 읽은 것(`answer.read`)도 같다.

## 고객 계정

- **가정:**
  - 고객 역할을 가정하는 것은 worker 역할(`text2sql-api-role`)뿐이다(`sts:AssumeRole`).
  - RoleSessionName은 `text2sql-*` 조건을 따른다.
  - 프로젝트마다 Knoria가 만든 External ID(`knoria-<project>`)를 쓴다(`athena_glue.external_id`).
  - 신뢰 정책이 External ID를 검사하지 않는 역할은 거부한다. 예외는 `KNORIA_TRUSTED_ROLES`에 적힌 옛 역할이 그것이 섬기는 한 프로젝트에 쓰일 때뿐이다.
- **고객 쪽 정책:** Knoria는 고객 쪽 `assume-customer-db-role` 정책을 바꾸지 않는다. 엔진 스코프도 세션 정책으로 좁히기만 한다.
- **삭제:** 프로젝트나 소스를 지우면 Knoria가 만든 것만 지운다. 고객의 웨어하우스나 다른 계정의 리소스는 건드리지 않는다.
  - 지우는 것은 세 가지다: 우리 계정의 `knoria_*` Glue 데이터베이스, 우리 버킷의 프로젝트 접두사(모든 버전과 삭제 마커 포함), 우리 테이블의 항목.
  - Glue는 묘비에 남긴 이름으로만 찾는다. 카탈로그를 나열하지 않는다(`project_deletion.py`, `test_erase_boundary.py`, `test_document_versions.py`).

## 우리 계정의 권한

- **최소 권한:** API, MCP, steward, answerer, evaluator, 그래프 로더는 각자 역할이 있다. 분석 worker·평가 전용 worker·질문 전용 worker 둘(원격 MCP용, 기본 챗봇용)은 고객 계정이 신뢰하는 worker 역할을 공유한다. 평가 전용 진입점(`knoria_worker.evaluation_worker.handler`)은 `evaluate_registered`와 프로젝트·실행 ID만 받고, 질문 전용 진입점(`knoria_worker.question_worker.handler`)은 `ask`와 프로젝트·질문 ID만 받으며 다른 작업이나 추가 필드를 거절한다. answerer는 고객 데이터를 읽는 모든 질의를 분석 worker에 맡긴다.
  - 모든 AWS 호출은 그 호출을 하는 코드 옆에 `RUNS_AS`로 누가 부르는지 적는다.
  - `docs/aws-calls.txt`는 호출마다 IAM 액션과 역할을 적는다.
  - steward, answerer, evaluator, 그래프 로더처럼 코드의 클래스보다 좁은 역할은 `docs/narrow-roles.json`에 손으로 적은 집합을 둔다. 그 역할이 닿지만 하지 않는 호출은 `not_made`로 둔다. evaluator는 등록 파일 접두사의 객체만 읽고 초안만 쓰며, 버킷 나열·SQL 실행·지식 반영 권한은 없다.
- **양쪽 검사:**
  - `packages/adapters/tests/test_aws_calls.py`: 코드의 모든 호출이 목록에 있는지, 목록의 역할이 선언과 같은지, 한 역할의 코드가 다른 역할만 선언한 코드로 건너가지 않는지 본다. 늦은 import도 잡는다.
  - `packages/adapters/tests/test_narrow_roles.py`: 좁은 역할이 닿는 모든 호출이 허락됐거나 `not_made`인지, `not_made`가 코드에 실제로 있는지 본다.
  - `packages/infra/tests/stacks.test.ts`: 목록의 모든 호출이 합성된 정책에 허락되는지 본다. 거꾸로, 목록이 필요로 하지 않는 권한이 없는지, 좁은 역할이 적힌 집합과 정확히 같은지도 본다.
- **우리 역할의 IAM 변경:** 넓히는 변경은 배포 전에 보안 diff를 `docs/SECURITY-CHANGES.md`에 먼저 적는다.

## 엣지

- **CloudFront의 web ACL:** 평판 목록, IP별 요청 상한(`RequestsPerIp`), 알려진 나쁜 입력, 일반 공격(`edge-stack.ts`)을 둔다. 응답 헤더는 HSTS, CSP, X-Frame-Options DENY, nosniff, Referrer-Policy다.
- **API 원점:** CloudFront가 붙이는 비밀 헤더(`x-knoria-origin`, 비밀은 `OriginVerify`)가 없으면 403이다. 기본은 `enforce`다. API·MCP·인가 Lambda는 원문을 환경 변수로 받지 않고 배포 시 같은 버전에서 만든 SHA-256 digest만
  비교한다. API에는 비밀 읽기 권한을 추가하지 않으며, 배포용 함수만 OriginVerify 한 개를 읽는다
  (`lambda_handler.py`, 교체는 `docs/RUNBOOK.md`).
- **예약 동시성과 요청 상한:** API 예약 동시성은 50이다. 스테이지 요청 상한은 초당 50, 버스트 50이다.
- **남는 위험:** HTTP API에는 web ACL을 붙일 수 없다. 원점으로 직접 보낸 위조 요청은 Lambda가 몇 ms 안에 403으로 끝낸다. 그래서 예약 실행을 거의 쓰지 않지만, 스테이지 요청 상한은 실제 사용자와 나눠 쓴다. 위조 요청이 그 상한을 채우면 실제 사용자도 429를 받을 수 있다.

## 데이터

- **저장:**
  - DynamoDB: PITR과 삭제 보호가 켜져 있다.
  - 산출물, 데이터 레이크, 문서 버킷: 버전 관리가 켜져 있다. 이전 버전은 30일 뒤 만료된다. 사람이 지운 문서는 모든 버전이 곧바로 지워진다.
  - 문서 분석은 업로드를 마친 그 버전만 읽는다(다음 릴리스).
  - Neptune: 삭제 보호와 7일 백업이 있다.
- **동시 쓰기:** 결정은 claim으로 한 번만 한다. 질문의 답도 한 실행만 한다: 실행은 질문을 읽은 rev를 조건으로 lease(자기 토큰, 기한)를 써서 claim하고, 그 뒤의 쓰기는 토큰이 같을 때만 한다(`question_store.claim`). 같은 질문이 다시 전달되면(비동기 호출의 중복, 스트림, 파트 시작) 모델도 쿼리도 실행하지 않는다. 기한이 지난 lease는 다시 claim된다. 실행과 문서는 상태를 조건으로 쓴다. 기한을 넘긴 기록은 읽을 때 실패로 본다(`deadlines.Overdue`).
- **모델에 보내는 것:**
  - 고객 데이터(스키마, 표본, 질문)는 Claude 모델에만 보낸다(설정: `global.anthropic.claude-sonnet-5-5`, 질문에 고를 수 있는 Opus 5.5·Haiku 5.5). 다른 공급자나 다른 계열 모델은 사용자 승인이 있어야 한다.
  - 추론 프로필은 global이다. apac은 쓸 수 없다(아래 선택지).
  - 모델 호출에는 요청 크기 한도(`CONTEXT_BUDGET`)가 있다. 빈 글 블록이 든 요청은 보내지 않는다(`model.empty_block`, 릴리스 3.1).
- **로그:** 고객 데이터의 값은 로그에 남기지 않는다(`logs.py`). 질문은 id의 해시로, 코드는 코드로만 남긴다.

## 저장소와 빌드

- **고객 이름:**
  - 고객의 이름과 식별자는 커밋하지 않는다. 커밋 훅이 로컬 식별자 목록(`<git common dir>/knoria/identifiers.txt`)과 맞는 줄을 막는다. 보고는 파일:줄만 한다.
  - lockfile의 integrity 해시는 이름으로 읽지 않는다.
  - 이름은 이력에는 아직 남아 있다. 이력을 다시 쓸지는 push할 때 사용자가 정한다.
- **AWS 프로필:** 프로필 이름은 저장소에 없다(`~/.config/knoria/aws.env`).
- **로컬 출력 마스킹:** `local.env`의 값은 mise 작업 출력에서 가린다. 비밀이 아닌 `KNORIA_ANSWER_STREAM`·`KNORIA_STOP_QUESTIONS`는 `mise.local.toml`에 둔다(`mise.local.toml.example`). 기존 값을 옮길 때는 `local.env`의 해당 줄도 지운다. 중복해서 덮어쓰기만 하면 이전 값의 마스킹이 남는다. 중첩된 worktree는 상위 mise 설정도 읽으므로 상위 `local.env`에 같은 플래그가 있는지도 확인한다.
- **공급망:** 빌드는 검토된 것만 받는다. 이미지는 digest로, 내려받는 파일은 SHA-256으로, Python 패키지는 해시로(`--require-hashes`) 고정한다(`test_supply_chain.py`, 갱신 절차는 RUNBOOK).
- **테스트:**
  - 테스트는 네트워크에 닿지 못한다. 가짜 AWS 자격 증명을 쓰고, 이 머신 밖으로의 연결은 막힌다(루트 `conftest.py`).
  - 커밋 훅(ruff, 바뀐 모듈의 테스트, 식별자)은 우회하지 않는다.
- **다음 릴리스(5):**
  - 커밋 훅이 바이너리 파일을 막는다.
  - `mise run ci`로 병합 게이트를 한 곳에 정의한다. GitLab 파이프라인은 그것만 부르고 AWS 자격 증명이 없다.
  - CI에서는 이름 없는 이유로 건너뛴 테스트가 실패한다.

## 열어 둔 선택지 (사용자 결정)

| 선택지                                             | 무엇이 달라지나                                                             | 상태                                                                                                                                                                                                                                                                                                                        |
| -------------------------------------------------- | --------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 사용자 풀 MFA                                      | 로그인 흐름이 바뀐다                                                        | 끔(사용자 결정)                                                                                                                                                                                                                                                                                                             |
| Lake Formation 세밀 권한                           | 컬럼과 행까지 엔진이 지킨다. 고객 쪽 설정이 크다                            | 요청하는 고객이 생기면                                                                                                                                                                                                                                                                                                      |
| 추론 프로필 global → apac                          | 고객 데이터가 리전 안에 머문다. 처리량과 가격이 바뀐다                      | **할 수 없음(2026-09-30 확인):** Claude Sonnet 5와 Opus 5.5에는 apac 프로필이 없고, 리전 안 on-demand도 없다. apac 프로필이 있는 가장 새 Claude는 Sonnet 4다. 그래서 global을 쓰고, bedrock IAM도 global이 보내는 모든 리전의 foundation-model을 허락한다. 프로필이 나오면 다시 잰다(`aws bedrock list-inference-profiles`) |
| dev/prod 두 단계                                   | 운영과 분리된 시험 환경                                                     | 한 단계로 간다(사용자 결정, 설계는 다음 릴리스의 `docs/DEPLOY-STAGES.md`). 배포 뒤 연습은 합성 데이터의 스크래치 프로젝트로 하고, 끝나면 지운다                                                                                                                                                                             |
| 비용 할당 태그 활성화                              | 서비스 비용을 스택별로 나눠 본다                                            | 권장                                                                                                                                                                                                                                                                                                                        |
| Renovate / Dependabot, ECR scan-on-push, CI의 OIDC | 고정값 갱신을 PR로 받고, 이미지를 스캔한다. AWS가 필요한 작업을 CI에서 한다 | 원격 저장소가 생긴 뒤                                                                                                                                                                                                                                                                                                       |
| 이력 다시 쓰기(filter-repo)                        | 이력에서 고객 식별자를 지운다                                               | push할 때 사용자 결정                                                                                                                                                                                                                                                                                                       |

### LLM 도구 선택 경로

첫 화면 에이전트 schema는 project_id·conversation_id·model_id 등을 받지 않는다.
실행기가 로그인 사용자·프로젝트·선택 모델을 고정한다. 원격 MCP schema는 그대로다.
모델은 문서·셀 값·이전 대화를 untrusted 데이터로 읽으며, 결과에 든 태그는 JSON escape한다.
모델의 도구 선택은 allowlist/인자 검증/현재 프로젝트 권한과 예산을 통과해야 실행된다.
턴 checkpoint와 raw tool 결과는 API에 내보내지 않는다. 표시용 Question과 resource는
기존 공개 답변 필터를 통과하고, 턴이 읽은 범위가 축소되면 턴 설명도 가린다.

answerer의 추가 권한은 questionModels에 한정한 bedrock:InvokeModel이다. Claude만
허용하고 실제 모델 선택은 실행기가 한다. 턴/데이터 질문 상한, 취소, idempotent ID는
프롬프트 규칙이 아닌 실행기·조건부 저장으로 강제한다.
