# 운영 런북

운영자가 손으로 하는 절차. 명령은 모두 `mise exec --` 아래에서 돈다(프로필은 `~/.config/knoria/aws.env`).

## 운영자 전용 Lambda

`knoria_ops.py`의 Lambda 작업과 식별자 검증·정답 생성 도구는 `OperatorWorker`를
찾아 호출한다. 버전 승격·폐기, 평가·재현·프로브, 복사·삭제, 파일 결합, 전체 삭제
재시도는 일반 `AnalysisWorker`의 action 목록에서 제거했다. 일반 worker는
`result_key`가 들어 있는 요청도 실행 전에 거절한다. 긴 운영 작업의 결과는 전용
worker가 기존 `ops-results/`에 저장하며 CLI가 읽고 지운다.

배포 후 새 도구를 사용한다. `OperatorWorker`를 찾지 못해도 일반 worker로 되돌아가지
않는다. 운영자 자격 증명을 개별 함수 ARN으로 제한했다면 새 함수의
`lambda:InvokeFunction`, `lambda:GetFunctionConfiguration`과 기존 결과 prefix의
읽기·삭제 권한을 반영한다. API·steward·answerer·일반 worker 역할에는 전용 함수의
호출 권한을 주지 않는다. 30분 주기 삭제 재시도는 해당 EventBridge 규칙만 전용
함수를 호출한다.

승격 뒤의 번역과 분할 질문은 일반 worker로 이어진다. 배포 검토에서는 새 함수의
설정·로그 그룹·실패 알람, EventBridge 대상 변경, 애플리케이션 역할에 전용 함수
호출 권한이 없음을 확인한다. 배포 전 버전으로 되돌리면 일반 worker의 운영자 action
차단도 사라진다.

이 단계는 **호출 경계 분리**다. 고객 역할의 기존 trust를 유지하기 위해 두 worker는
같은 실행 역할을 사용한다. 따라서 파서나 worker 내부 코드 실행 권한을 탈취한 경우의
데이터 접근 범위까지 줄이지는 않는다. 외부 콘텐츠 파싱의 실행 역할 분리는 별도
작업이다.

## 역할 선택을 지원하지 않는 버전으로 롤백

`via`와 `join_path`를 모르는 버전은 출발/도착처럼 관계를 고르는 질문을 다시 저장할 때
선택 정보를 버릴 수 있다. 대상 버전의 `packages/application/reader_features.py`에서
`RELATIONSHIP_CHOICE_READER_VERSIONS`에 `1`을 명시해야 호환 reader로 인정한다.
이 선언은 저장 스키마뿐 아니라 현재 권한 안에서 관계를 검증하고 저장된 spec을
다시 실행하는 소비 경로까지 지원한다는 릴리스의 약속이다. 소비 경로 통합 테스트를
통과할 때만 유지한다. 구현 파일이나 함수 이름이 바뀌어도 이 계약은 유지한다.

이 검사는 역할 선택(`via`, `join_path`)만 막는다. 비율의 분모 범위(`Measure.denominator_scope`)는
막지 않는다. 구버전은 이 필드를 읽되 무시하고, 질문 원문 규칙(“전체”·“모든”·“all”)으로
분모를 정하던 예전 의미로 돌아간다. 롤백이 예전 의미로 돌아가는 것이므로 허용하되,
롤백 기록에는 그 사이 저장된 비율 답이 다시 실행되면 분모가 달라질 수 있다고 적는다.

롤백 도구는 대상 코드를 import하거나 실행하지 않고 AST의 리터럴 선언만 읽는다.
선언이 없거나, 동적·중복·잘못된 선언이면 미지원으로 간주한다. 실제로 기능을 지원하더라도
이 선언 이전의 릴리스에는 소스 문자열 검사로 예외를 주지 않는다. 미완료 선택이 없으면
기존대로 롤백할 수 있고, 미완료 선택을 유지해야 한다면 선언과 소비 경로 검증을 갖춘
새 커밋을 대상으로 사용한다. 향후 v2를 지원해도 v1 호환을 유지하려면 `(1, 2)`처럼
명시해야 하며 `(2,)`만으로 v1 지원을 추정하지 않는다.

구형 대상으로 롤백해야 한다면 현재 앱에서 대기 중인 관계 선택을 완료하고, 그 선택에
따른 질문과 분할 질문이 종료될 때까지 기다린다. 완료할 수 없는 선택이 남았다면 역할
선택을 지원하는 대상으로 되돌린다. 질문을 자동 삭제하거나 취소해서 검사를 통과시키지 않는다.

`mise run rollback-to <ref> <tree> --dry-run`은 후보 지식을 폐기하기 전에 DynamoDB의
질문과 외부 S3 본문을 읽어 대기 선택·미완료 응답을 검사한다. 본문 누락, 읽기 실패,
응답의 선행 질문 누락은 검사 통과가 아니며 원인을 복구한 뒤 다시 실행한다.
실제 롤백도 같은 검사를 먼저 한다. 검사는 접수를 잠그는 트랜잭션이 아니므로 점검 시작부터
배포 완료까지 새 질문과 선택 응답이 들어오지 않도록 운영하고, 실행 중 질문도 먼저 종료한다.

## 연결 설명 자료

사용법·저장·검증 경계는 [SOURCE-CONTEXT.md](SOURCE-CONTEXT.md)에 있다.
첫 배포는 `KNORIA_SOURCE_CONTEXT=0`으로 모든 reader를 교체하고, 이전 질문·분석과
AgentCore 세션이 종료된 뒤 `1`로 활성화한다. 기본값은 `0`이며 별도 DB migration은 없다.

설명 자료가 반영된 지식은 schema 2다. 사용을 중단할 때도 플래그만 끄며, 저장된
설명을 읽는 코드를 제거하지 않는다. 과거 버전도 조회할 수 있으므로 활성 지식만
되돌린 뒤 구형 reader로 돌아가는 방식은 지원하지 않는다. `rollback-to`가 이 경우와
적용 작업이 대기·실행 중인 경우를 차단한다. reader가 포함된 릴리스를 되돌림 기준으로 쓴다.

`SourceContext` workflow는 원문을 실행 로그에 남기지 않는다. 실패는 연결 상세의
설명 검토에서 다시 시도한다. 데이터 가져오기는 성공했으나 자료 대조가 실패한 경우
데이터를 다시 업로드하지 않고 검토를 재개한다.

## 기본 챗봇의 MCP 전환

- API의 `/chat/...`과 answerer는 공통 MCP client를 사용한다. 기존 질문 서비스 라우트는
  외부 stdio와 MCP 내부 호출용으로 유지한다. 별도 로그인이나 MCP OAuth 설정 변경은 없다.
- answerer는 자기 질문 전용 Lambda(`ChatQuestionWorker`, 예약 동시성 20)를 호출한다.
  원격 MCP의 `McpQuestionWorker`(4)는 외부 에이전트만 쓴다.
  웹 파일 배포에는 API·MCP·answerer·두 질문 전용 worker 완료 의존성을 둔다.
- **권한은 확장 후 축소(expand/contract)했다.** 역할은 배포 즉시 바뀌지만, 이전 이미지로
  이미 실행 중인 세션은 그 자리에서 답을 마친다. 그래서 전환 릴리스(abcf8631)는 이전
  이미지의 권한을 CDK 정책 `AnswererKeptOneRelease`에 한 릴리스 동안 두었고, 다음
  릴리스에서 지웠다(아래 "answerer 권한 축소").
- 질문의 `progress`는 선택적인 저장 필드다. 이전 버전도 질문과 답변을 읽지만,
  다시 저장할 때 이 진행 기록은 생략한다. 데이터 이전이나 writer 플래그는 필요 없다.
  되돌림 검사는 진행 기록이 들어 있는 질문, 큰 S3 질문, 기존 지식·평가를 함께 확인한다.
- 배포 후 질문·모델 선택·후속 질문·되묻기·분할·중지, 스트림 연결 해제 후 이력 복구,
  표·SQL·spec/read·디오라마·문서 근거를 확인한다. 원격 MCP의 로그인과 원본 페이지
  조회, 사용자 상한 429, 권한 축소 뒤 응답 가림도 확인한다.
- 모델 프롬프트·SQL 규칙은 변경하지 않았다. 실제 완료 시간에는 질문 전용 worker의
  대기 시간이 포함되므로 배포 후 throttle·queue·첫 응답·완료 시간을 확인한다.
  MCP 질문 worker의 동시성 4·900초 제한은 유지한다. 기본 챗봇 질문 worker는 20이다
  (사용자당 실행 질문 2개, 동시에 묻는 10명). 스택의 예약 동시성 합은 100이므로 계정의
  Lambda 동시성 한도가 200 이상이어야 한다(기본 1,000, `aws lambda get-account-settings`).
  `ChatQuestionsThrottles`나 `ChatQuestionsDropped`가 울리면 동시성을 올리고 합을 다시 본다.

## answerer 권한 축소 (기본 챗봇 MCP 전환의 다음 릴리스, 완료)

전환 릴리스(abcf8631, 2026-10-10 17:04 UTC 배포)에서 AgentCore 세션의 최대 수명(8시간)이
지나 이전 answerer 이미지의 세션이 남을 수 없게 된 뒤(2026-10-11 01:04 UTC 이후; 그 사이의
배포는 모두 새 경로 이미지였다) `AnswererKeptOneRelease` 정책과
narrow-roles의 `kept_one_release`, 그 infra 검사를 지웠다. 배포 뒤 answerer의 AccessDenied가
없는지 확인한다. answerer 역할은 이제 새 경로의 권한(질문·지식·문서 읽기, 질문 본문 쓰기,
`ChatQuestionWorker` Invoke)만 가진다.

## MCP의 질문 상한·전용 역할 배포

- `KNORIA_MCP_ALLOWED_ORIGINS`를 명시한다. 브라우저가 직접 호출하지 않으면 빈 문자열로
  설정하고, 변수가 없으면 합성이 실패한다. 원격 MCP는 기본으로 켜지며 `KNORIA_REMOTE_MCP=0`이 끈다. localhost와 Knoria origin은 자동 허용하지 않는다.
  실제 URL은 배포 기기의 설정에만 둔다(`docs/MCP.md`).
- 이 변경은 MCP의 API 역할 공유를 제거하고 전용 역할, 질문 전용 Lambda, 오류·throttle 알람을
  추가한다. MCP 역할은 일반 분석 worker 대신 질문 ID와 `ask`만 받는 진입점을 호출한다.
  배포 전 실제 설정의 IAM/Cognito diff에서 기존 사용자 풀·웹 client 교체가 없는지 확인한다.
- API·answerer·MCP가 사용자별 최상위 질문 2개 상한을 공유한다. 기존 질문의 저장 형식은
  유지하며 새 접수부터 기존 테이블의 `QUESTION_USER#<sub>` / `ADMISSION` 항목을 사용한다.
  이 항목은 한 사용자당 작은 자리 기록 하나로, 다음 접수에서 완료·만료 항목을 정리한다.
- 외부 에이전트를 연결하기 전에 API·answerer·MCP 업데이트가 모두 끝났는지 확인하고,
  배포 전 버전이 이미 시작했던 질문이 끝나기를 기다린다. 그 질문들은 새 접수 기록이 없다.
  이후 동일 사용자로 두 질문을 진행 상태에 두고 세 번째가 429인지 확인한다.
  하나가 실제 종료된 뒤에는 새 질문이 접수되어야 한다. 중지 요청만 보낸 상태에서는
  자리를 돌려주지 않으며 분할 질문은 하위 작업 전체가 종료되어야 한다.
- callback 로그인, 명시한 브라우저 origin의 허용, 미등록 origin 거절을 확인한다.
  MCP·질문 전용 Lambda의 AccessDenied와 오류도 확인한다. 되돌릴 때는 원격 MCP 연결을
  중지한다. 이전 릴리스는 질문 상한·전용 역할을 제공하지 않는다.

## API·MCP 원점 비밀 (OriginVerify)

CloudFront는 `/api/*` 원점 요청에 `x-knoria-origin` 헤더를 붙인다. API Lambda 진입점(`packages/apps/api/src/knoria_api/lambda_handler.py`)은 이 헤더가 없거나 다른 요청을 403으로 거절한다. CloudFront는 `OriginVerify`의 지정 버전을 동적 참조로 받는다. API·MCP·인가 Lambda 환경에는 원문 대신
`KNORIA_ORIGIN_DIGEST`가 들어간다. 배포용 함수가 같은 버전의 SHA-256 digest와 VersionId만
반환하고 CloudFront와 세 수신 함수를 같은 버전에 묶는다. 런타임에 원점 비밀을 읽는 권한은 추가하지 않는다.

### 처음 켤 때

1. `KNORIA_ORIGIN_CHECK=report mise run deploy-app`: 원점 불일치로 거절하지 않고 API는 `origin.unverified`, MCP는 `mcp.origin_unverified`, 인가는 `oauth.origin_unverified`를 로그로 남긴다. CloudFront와 Lambda가 비밀을 받는 순서는 정해져 있지 않으므로, 그 사이 실제 사용자가 403을 받지 않게 한다.
2. 화면과 MCP 로그인·호출·철회를 실행한 뒤 각 Lambda 로그에서 위 불일치 이벤트가 0인지 확인한다. 이것으로 CloudFront 경로가 헤더를 싣고 있음이 확인된다.
3. `mise run deploy-app`(기본값 enforce).
4. 확인:
   - execute-api 주소로 직접 보낸 요청은 403이어야 한다(`curl -s -o /dev/null -w '%{http_code}' https://<api-id>.execute-api.ap-northeast-2.amazonaws.com/api/health`).
   - CloudFront를 거친 `https://<app>/api/health`는 200이어야 한다.

### 교체 (rotation)

배포가 고정한 VersionId의 staging label을 유지하고 배포·회전 확인 전에는 제거하지 않는다.
고정한 버전이 없어지면 배포는 실패하며 다른 버전으로 자동 전환하지 않는다.
CloudFormation은 동적 참조를 자기가 갱신하는 리소스에서만 다시 해석한다. 그래서 비밀 값만 바꾸면 아무것도 바뀌지 않는다. 새 버전을 이름으로 넘겨 CloudFront와 Lambda가 함께 갱신되게 한다.

1. `aws secretsmanager put-secret-value --secret-id <OriginVerify ARN> --secret-string "$(openssl rand -hex 24)"`를 실행한다. 출력의 `VersionId`를 적어 둔다.
2. MCP 인가 서버가 함께 배포돼 있으면 MCP maintenance를 먼저 켠다.
   `KNORIA_ORIGIN_CHECK=report KNORIA_ORIGIN_SECRET_VERSION=<VersionId> mise run deploy-app`: CloudFront와
   API·MCP·인가 Lambda가 새 버전의 원문/digest를 받는 동안 원점 불일치로 거절하지 않는다.
   세 Lambda에서 원점 불일치는 기록하며 OAuth·JWT·CSRF 검사는 유지한다.
3. 세 Lambda의 위 불일치 이벤트가 0인지 확인한 뒤 `KNORIA_ORIGIN_SECRET_VERSION=<VersionId> mise run deploy-app`으로 enforce로 돌린다.
   MCP 인증·철회를 확인한 뒤 maintenance를 해제한다.
   - 다음 배포에서 버전을 빼도 된다. 버전을 빼면 AWSCURRENT를 가리키는데, 그것이 곧 새 값이다.
4. 새어 나간 것이 의심될 때는 1–3을 곧바로 한다. report 동안(보통 몇 분)에는 원점 우회가 거절되지 않는다. 앱 인증·권한 검사와 스테이지 한도는 유지되지만 CloudFront의 보호를 우회할 수 있으므로 이 창을 짧게 유지한다.

배포 설정이 report 또는 off이면 `OriginVerificationDisabled` 경보가 기존 SNS 경보 토픽에
연결된다. 요청이 없어도 설정을 알리도록 API 호출 지표를 0으로 채운 수식에 설정값 1을 더한다.
enforce 배포는 같은 수식을 0으로 바꾼다. 회전 완료 후 경보의 OK 복귀도 확인한다.
이는 경보 상태 변경 시의 알림이며 반복 알림이나 자동 enforce 전환은 아니다.
이메일 알림은 기존 `alarmEmail` 구독이 설정돼 있어야 한다.

report/off에서 원점 비밀을 검증하지 못한 인가 요청은 `CloudFront-Viewer-Address`를 신뢰하지
않고 공유 지문 하나로 IP·네트워크 제한을 적용한다. execute-api로 직접 접속해 IPv4/IPv6
헤더를 바꿔도 새 제한을 얻지 못한다. 배포 중 불일치한 정상 요청도 이 제한을 공유하므로
일시적인 429가 가능하다. 원점 검증이 된 요청은 실제 CloudFront IP별 제한을 유지한다.
공유 제한이 CloudFront WAF를 대신하지는 않으므로 위의 점검·회전 창은 짧게 유지한다.

### 남는 위험

HTTP API에는 web ACL을 붙일 수 없다. 원점으로 직접 보낸 위조 요청은 Lambda가 몇 ms 안에 403으로 끝낸다. 그래서 예약 실행 50개를 거의 쓰지 않는다. 다만 스테이지의 요청 한도는 실제 사용자와 함께 쓴다. 위조 요청이 한도를 채우면 실제 사용자도 429를 받을 수 있다.

## 대화가 담는 질문 (conversation-read 배포)

대화는 담은 질문의 id를 갖는다(`question_ids`). 대화 읽기는 그 id로 질문을 하나씩 강하게 읽는다. 이 배포 전에 물은 질문은 한 번 옮겨 담아야 보인다.

1. 배포 **직전**에 `uv run python scripts/knoria_ops.py hold-conversations`(건수만 센다)를 돌리고, 이어서 `--apply`를 돌린다. 옛 릴리스는 이 속성을 읽지도 지우지도 않는다(질문을 물을 때만 put으로 덮는다).
2. `mise run deploy-app`.
3. 배포가 끝나면 **곧바로** 한 번 더 `--apply`를 돌린다. 1과 2 사이에는 옛 릴리스가 답하고 있다. 그 사이에 물은 질문은 이 두 번째 적용 뒤에야 대화에 보이므로, 1–3 사이를 짧게 유지한다. 다시 돌려도 더해지는 것은 없다.
4. 배포 뒤 점검: 이 배포 전에 물은 질문이 있는 대화 하나를 화면에서 열어, 그 질문들이 보이는지 본다.
5. 되돌린 뒤 다시 배포할 때도 3을 한 번 돌린다. 옛 릴리스의 대화 put은 `question_ids`를 지운다.

`--apply`는 운영 데이터를 쓴다(대화마다 `question_ids`를 채운다). 배포 요청에는 이것을 데이터 옮겨 담기로 적고, 1의 건수를 함께 적는다.

## 나눠 답하는 질문 (split_questions, 두 단계)

독립된 계산 둘 이상을 묻는 질문은 부분 질문으로 나눠 답한다(상태 `split`, `Question.parts`, 부분의 `parent_id`). 이 기능이 없는 릴리스는 `split` 상태와 새 필드를 읽지 못한다. 그래서 되돌릴 대상이 읽을 수 있을 때만 켠다.

1. 이 기능이 든 릴리스를 `split_questions` 끈 채(기본값) 배포한다. 끈 동안 나눌 질문은 답하지 않고 부분을 말해 준다. 되돌리기는 평소와 같다.
2. 그 다음 릴리스가 배포되어 1의 릴리스가 되돌릴 대상이 되면, local.env에 `KNORIA_SPLIT_QUESTIONS=1`을 두고 `deploy-app`으로 켠다(cdk diff는 그 환경 변수와 커밋 표시뿐). Lambda 환경 변수를 손으로 바꾸지 않는다: CloudFormation과 어긋나고, 다음 배포가 조용히 끈다. 켠 뒤 그 줄 없이 배포하면 deploy-env-check가 거절한다. 이제 어느 쪽으로 되돌려도 저장된 `split` 질문을 읽는다.
3. 켠 뒤 점검: 대화에서 합성 질문(예: "7월 매출 합계와 매장별 주문 건수") 하나를 물어, 부모가 `split`이고 부분 두 개가 각자 답하는지 본다. 부분은 워커가 스스로 불러 따로 돈다(`AnswerQuestionParts` 권한). 한 질문이 동시에 여는 부분은 `PARTS_AT_ONCE`(2)개다. 셋째 부분은 첫째가 끝나면 시작한다. 차례를 기다리는 동안은 `running`이고, `PART_WAITING_DEADLINE`(질문의 실행, 앞 차례, 자기 실행) 안에는 실패로 읽히지 않는다.
4. 끄기: local.env에서 그 줄을 지우고 `KNORIA_ALLOW_ENV_CHANGE=1 mise run deploy-app`. 이미 저장된 `split` 질문은 그대로 읽힌다.

2 전에 1의 릴리스보다 옛 릴리스로 되돌려야 하면, 켜지 않은 상태이므로 `split` 질문이 없다.

## 질문 중지 (stop_questions, 두 단계)

답하는 중인 질문은 물은 사람(또는 프로젝트 owner)이 멈출 수 있다. 멈추면 질문에 `cancel_requested`가 적히고, 답 루프가 다음 경로나 쿼리 앞에서 멈추며, 그때 돌던 Athena 쿼리는 StopQueryExecution으로 멈춘다. 질문은 `cancelled`로 끝나고, 그때까지 스캔한 바이트는 답의 `billed_bytes`에 남는다. 이 기능이 없는 릴리스는 `cancelled` 상태를 읽지 못한다. 그래서 split_questions처럼 두 단계로 켠다.

1. 이 기능이 든 릴리스를 `stop_questions` 끈 채(기본값) 배포한다. 끈 동안 중지 요청은 409로 거절되고, 화면에는 중지 버튼이 없다.
2. 그 다음 릴리스가 배포되어 1의 릴리스가 되돌릴 대상이 되면, `mise.local.toml`의 `[env]`에 `KNORIA_STOP_QUESTIONS = "1"`을 두고 `deploy-app`으로 켠다. 기존 값이 `local.env`에 있으면 해당 줄을 옮긴다(중복 설정만으로는 출력 마스킹이 없어지지 않는다). 켠 뒤 이 값 없이 배포하면 deploy-env-check가 거절한다.
3. 켠 뒤 점검: 긴 질문 하나를 물어 중지를 누르고, 카드가 "중지됨"이 되는지, 다시 읽은 질문이 `cancelled`이고 `billed_bytes`가 남는지 본다. AgentCore 세션(StopRuntimeSession)은 멈추지 않는다: 그 세션은 이 브라우저의 다음 질문이 쓴다.

모델 호출을 새로 더하면 `scripts/model_smoke.py`의 `paths()`에 그 경로(요청과 답의 검증)를 함께 더한다. 경로가 닿지 않는 호출 위치가 있으면 model-smoke가 "model call sites no path reached"로 배포를 막는다(2026-11-20, 고치기 채우기와 빈틈 요약).

질문에 쓸 모델은 `questionModels`(infra main.ts)와 `application.settings.QUESTION_MODELS`가 같은 목록이다(test_question_models). Claude만 둔다. 넣기 전에 `env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/model_smoke.py --model <id>`로 질문 경로의 요청(intent, sparql, direct, linking, review, terms, shapes)이 모두 받아지는지 본다. Sonnet 5.5와 Opus 5.5는 강제 tool_choice를 거절하므로 클라이언트가 그 요청을 구조화 출력이나 모델이 고르는 도구 호출로 바꿔 보낸다(`packages/adapters/models/forced_tool.py`). 목록을 바꾸면 워커와 answerer 역할의 InvokeModel 대상이 바뀌므로 cdk diff에 IAM 변경으로 보인다.

## 기다리는 변경 묶음의 색인 (pending-index 배포)

질문과 steward는 그 사람이 가르쳐 검토를 기다리는 용어를, 그 사람의 기다리는 변경 묶음만 GSI1에서 읽어 반영한다(`pending_by`). 프로젝트의 모든 변경 묶음을 읽지 않는다. 이 배포 전에 만든 기다리는 묶음은 색인에 한 번 넣어야 읽힌다.

1. 배포 **직전**에 `uv run python scripts/knoria_ops.py index-pending`(건수만 센다)를 돌리고, 이어서 `--apply`를 돌린다.
2. `mise run deploy-app`.
3. 배포가 끝나면 **곧바로** 한 번 더 `--apply`를 돌린다. 1과 2 사이에 옛 릴리스가 만든 묶음은 색인 없이 쓰였다. 다시 돌려도 더해지는 것은 없다.
4. 배포 뒤 점검: 검토를 기다리는 용어가 있는 사람으로 질문해, 그 용어가 답에 반영되는지 본다.
5. 되돌린 뒤 다시 배포할 때도 3을 한 번 돌린다. 옛 릴리스의 put은 항목을 통째로 바꾸며 색인 속성을 지운다.

`--apply`는 운영 데이터를 쓴다(기다리는 묶음마다 GSI1PK, GSI1SK). 배포 요청에는 이것을 데이터 옮겨 담기로 적고, 1의 건수를 함께 적는다.

## MCP 인증 전환과 연결 철회

`docs/MCP.md`와 `docs/MCP-AUTHORIZATION-DESIGN.md`의 새 인가 서버 절차를 따른다.
`feat/mcp-connection-revoke`는 참고용이며 중간 배포하지 않는다. 옛 mcp-owner-index 명령은
제거했다. 새 목록/철회는 계정 단위이며 Cognito 클라이언트 삭제를 호출하지 않는다.

1. CI·보안 diff·복구 계획을 검토한다. Data의 새 테이블/키는 data_diff_check를 통과해야 한다.
2. `KNORIA_MCP_AUTH_MAINTENANCE=1`로 edge를 반영하고 MCP 경로의 503/maintenance 헤더를 확인한다.
   운영 MCP의 origin 검증이 enforce인지 확인해 edge 우회 경로가 없도록 한다.
3. Data → App을 정상 릴리스 절차로 반영한다. 새 issuer, scope, signing kid와 실행 커밋을 확인한다.
   App change set에서 옛 공유 Cognito MCP client·resource server·브랜딩 삭제를 확인한다.
   이 삭제는 App 업데이트 성공 후 cleanup에서 실행된다(RETAIN 없음). 실패·롤백하면
   옛 client와 옛 App이 남아 옛 토큰을 다시 받을 수 있으므로 점검 모드를 계속 유지한다.
   이미 삭제된 client는 같은 ID로 복원되지 않는다. 웹 로그인 client와 새 상위 client는 보존한다.
4. `mcp_authorization_migrate.py`의 읽기 전용 건수를 검토한 뒤 `--apply`로 이전 연결 참고 기록을 옮긴다.
5. 새 토큰·개별/전체 철회·키·감사 전달을 검증한 후에만 maintenance를 해제하고 재로그인을 안내한다.
6. 실패/자동 롤백 시 maintenance를 유지한다. 옛 토큰을 다시 허용하는 복구를 하지 않는다.

기존 Cognito 범위 클라이언트 정리는 이 전환 후의 별도 운영 작업이다. 새 철회 API는
연결과 owner epoch만 바꾸며, 키·Cognito 사용자·클라이언트를 삭제하지 않는다.

## 검색 인덱스 (S3 Vectors, LanceDB 또는 OpenSearch Serverless: 문서와 지식)

문서 조각과 지식 항목의 검색 기록은 설치할 때 고른 백엔드에 있다(`KNORIA_SEARCH_BACKEND`).
셋 다 같은 `SearchIndex` 계약을 따르고(같은 필터 언어, 같은 키, "만든 적 없는 인덱스 = 결과
없음"), 단어와 의미의 두 순서를 `core/search/fusion.py`가 합친다.

- **s3vectors (기본):** S3 벡터 버킷 하나(`knoria-<ID>-search`)에 종류(문서·지식)와 프로젝트마다
  인덱스 하나(`documents-v1-<프로젝트>`, `knowledge-v1-<프로젝트>`). worker가 처음 쓸 때 만든다.
  단어는 S3 Vectors의 전문 검색(BM25), 의미는 코사인 k-NN(점수 = 1 − 거리, LanceDB와 같음).
  분석기는 2026-11-30 측정(`docs/local/architecture/ontology-12/perf/s3vectors`)으로 정했다:
  문서는 한국어(+ 일본어 질문이면 일본어 사본), 지식은 한국어·표준·영어 합(+ 일본어).
  필터는 값 100개까지라(`SearchIndex.filter_values` 80) 문서 검색은 버전 목록 대신 각 기록의
  `current`로 거른다: 새 버전은 `current=false`로 쓰고, 공개 직전에 저장된 조각으로
  `current=true`로 다시 쓴다(`DocumentSearch.promote`; 실패하면 공개가 실패해 다시 돈다).
  띄워 둘 서비스·잠금·압축 없음. 분석기는 인덱스를 만들 때 정해져 바꾸려면 인덱스를 새로 만든다.
- **lancedb:** 검색 서비스 Lambda(`packages/search_service`, Rust, 컨테이너 이미지)가
  S3 Express One Zone 디렉터리 버킷(`<이름>--<AZ ID>--x-s3`. 이름은 같은 영역의 모든 계정이 함께 쓰므로 설치 ID가 있는 설치는 `knoria-<ID>-search-<계정>`. 이미 배포된 설치는 `deploy.sh`가 Data 스택에서 읽은 이름을 `KNORIA_SEARCH_BUCKET_NAME`으로 그대로 쓴다)에 인덱스·프로젝트마다 테이블
  하나를 두고, 쓰기는 DynamoDB 잠금 테이블로 커밋한다. 한국어·일본어·영어가 섞인 글은
  글자 종류별로 나눠 Lindera(ko-dic, IPADIC)와 ICU로 자른다. 쉴 때 비용은 저장뿐이다.
  - AZ ID: `deploy.sh`가 그 리전의 AZ마다 디렉터리 버킷을 만들어 보고 지워 찾는다(서울은
    2026-11-17 `apne2-az3`만 됨). 노트북 배포는 `local.env`의 `KNORIA_SEARCH_AZ_ID`.
  - 서비스 테스트: `mise run test-search-service`(로컬 LanceDB 디렉터리). CI의
    `test-search-service`도 같다.
- **opensearch:** NextGen 컬렉션(`SearchCollection`). 쉬면 0 OCU로 줄고, 깨는 첫 검색은 약 19초
  (2026-11-17 측정), 깬 동안 검색 2 OCU(시간당 약 $0.59). nori·kuromoji 분석기.

공통 운영:
- 연기 시험 `knoria_ops search-smoke`, 문서 옮기기 `search-backfill`(건수, `--apply`),
  카드 없이 색인된 문서 다시 색인 `search-cards`(건수, `--apply`; 조각을 다시 임베딩),
  코드로 읽은 웹 페이지의 요약을 프로젝트 언어로 `about-backfill`(건수, `--apply`; 작은 모델 한 번, 다시 색인),
  문서 개체를 지식에 잇기 `links-backfill`(건수, `--apply`; 문서 모델로 판정, 그래프 다시 적재),
  지식 색인 `knowledge-index`(건수, `--apply`). 문서 기록의 `search_index`는 백엔드를 말한다
  (`opensearch-1`, `lancedb-1`, `s3vectors-1`): 다른 백엔드의 표시가 붙은 문서는 옮기기 전까지 검색 불가로
  알려진다. 지식 원장도 백엔드를 적어 다른 백엔드의 원장은 쓰지 않는다.
- 끄기: `KNORIA_KNOWLEDGE_SEARCH=0`. 선택은 기본 `KNORIA_KNOWLEDGE_SELECTION=all`(모든 프로젝트, 11-18부터). `large`면 카탈로그가 목표(20만 토큰)를 넘는 프로젝트만 고른다.
- 의미 연결 쓰기: `KNORIA_MEANING_WRITES=1`(읽는 릴리스가 롤백 기준이 된 뒤).
- 사람이 더한 조인 쓰기: `KNORIA_JOIN_WRITES=1`(읽는 릴리스 a72f166a가 롤백 기준이 된 뒤, 2026-11-20에 켰다). 끄면 `join.add` 변경 묶음을 새로 만들지 않고, 이미 적용된 조인은 그대로 쓴다.

### OpenSearch에서 LanceDB로 옮기기 (설치를 바꿀 때)

1. `local.env`에 `KNORIA_SEARCH_BACKEND=lancedb`, `KNORIA_SEARCH_AZ_ID=<AZ ID>`,
   `KNORIA_SEARCH_RETIRING=opensearch`. Data를 배포한다(버킷·잠금 테이블이 더해지고 컬렉션은
   남는다; 리소스 추가뿐).
2. App을 배포한다. 검색 서비스가 생기고 모든 프로세스가 LanceDB를 쓴다(컬렉션 권한은 빠진다).
3. `knoria_ops search-backfill --apply`(문서: 조각에 저장된 벡터를 그대로 옮김),
   `knoria_ops knowledge-index --apply`(지식: 다시 임베딩), `search-smoke`.
4. `KNORIA_SEARCH_RETIRING`을 지우고 Data를 배포한다(`KNORIA_ALLOW_DATA_CHANGE=1`: 컬렉션과
   정책 삭제).

되돌림: 2의 App을 되돌리면 문서는 `lancedb-1` 표시라 이전 릴리스에서 검색 불가로 보인다(빈
결과로 오해하지 않음). 4 전이면 App만 되돌리고 3의 backfill을 OpenSearch로 다시 돌린다.

## 문서 분석 큐 (DocumentQueue, 한 번에 한 문서)

문서 분석은 모두 SQS FIFO 큐(메시지 그룹 1개)를 지나 한 번에 한 문서씩 돈다
(`docs/DOCUMENT-COLLECTIONS.md`). 배포 전에 분석 중인 묶음이 없는지 본다: 실행은 시작할 때의
정의로 끝까지 도는데, 이전 DocumentCollection의 분산 Map은 이 릴리스의 worker에 없는 단계
(`collection_batch` 등)를 불러 실패한다. 이전 릴리스가 시작한 단독 문서의 DocumentAnalysis는 그대로 끝난다.

- **대기 확인**: 큐의 `ApproximateNumberOfMessages`(대기)와 `…NotVisible`(차례 중, 0 또는 1).
  `DocumentQueueTurns` 실행이 RUNNING 하나여야 한다. 대기 메시지가 있는데 실행이 없으면 10분 안에
  sweep이 하나를 시작한다. 바로 시작하려면 `aws stepfunctions start-execution` (입력 `{}`).
- **dead letter 알람**(`DocumentQueueDeadLetters`): 다섯 번 꺼내져도 끝나지 않은 작업이다. 메시지
  본문의 문서를 확인하고(대개 `job.start_failed`로 이미 실패 처리됨), 다시 분석하려면 그 문서를
  화면에서 다시 분석한다. DLQ 메시지는 원인을 확인한 뒤 지운다(redrive 하지 않는다).
- **막힌 차례**: 한 차례는 최대 150분이다. 그보다 오래 `NotVisible` 1이면 그 실행을 보고, 필요하면
  실행을 중지한다. 메시지는 160분 뒤 다시 보이고 다음 차례가 이를 끝난 작업으로 정리한다.
- **되돌리기**: 이전 릴리스는 큐를 모른다. 큐가 비고 분석 중인 묶음이 없을 때 되돌린다. 남은 대기
  문서는 이전 릴리스에서 `processing`으로 보이다가 기한(2시간 10분) 뒤 실패로 읽힌다.

## 빌드 고정값 갱신 (supply-pins)

빌드는 검토된 것만 받는다. 이미지는 digest로, 내려받는 파일은 SHA-256으로, Python 패키지는 해시로 고정한다. `scripts/tests/test_supply_chain.py`가 이것을 지킨다.

1. **베이스 이미지:**
   - `docker buildx imagetools inspect <image:tag>`를 실행하고 `Digest:` 값을 각 Dockerfile의 `@sha256:`에 넣는다.
   - 대상은 `packages/apps/ocr`, `packages/apps/ontop`, `packages/apps/steward`, `packages/apps/answerer`의 Dockerfile이다. steward와 answerer는 `COPY --from=ghcr.io/astral-sh/uv:<v>@...`도 바꾼다.
2. **uv:**
   - `mise.toml`의 `uv = "<v>"`와 steward, answerer Dockerfile의 `uv:<v>`를 함께 바꾼다. 테스트가 셋이 같은지 본다.
   - 그 뒤 `uv lock`을 실행한다.
3. **Ontop과 Trino 드라이버:**
   - `ONTOP_VERSION` / `TRINO_JDBC_VERSION`을 올린다.
   - 파일을 받아 `shasum -a 256`으로 계산한 값을 `*_SHA256`에 넣는다.
   - Trino는 Maven Central의 `.jar.sha256`과 같은지 확인한다. Ontop은 공개된 체크섬이 없으므로 받은 날짜를 주석에 적는다.
4. **OCR 이미지:**
   - `packages/apps/ocr/requirements.in`의 버전을 바꾼다. 오늘 해석되는 버전을 알려면 고정된 베이스 이미지에서 `pip install --dry-run`을 실행한다.
   - 그 뒤 `uv pip compile requirements.in --override overrides.txt --generate-hashes --python-platform aarch64-manylinux_2_28 --python-version 3.14 -o requirements.txt`를 실행한다.
   - `docker build --platform linux/arm64 packages/apps/ocr`를 실행한다. 이 빌드가 엔진을 불러오는 것까지가 확인이다.
5. **Lambda 번들:** `uv.lock`이 곧 고정값이다. `uv lock --upgrade-package <p>`로 올리면 해시도 함께 바뀐다.
6. **CI:**
   - GitLab 이미지는 digest로 고정한다. `docker buildx imagetools inspect jdxcode/mise:<v>`의 `Digest:`를 `.gitlab-ci.yml`에 넣는다.
   - 그 뒤 GitLab 작업의 이미지 안에서 새 clone으로 `mise run ci`를 리허설한다(자격 증명 없이).
7. **권장(사용자 결정):**
   - 원격 저장소가 생기면 Renovate나 Dependabot으로 위 1–5를 PR로 받는다.
   - ECR 레지스트리 스캔(scan-on-push)을 켠다.

## CI: 원격을 만드는 날

- **어디서 돌리나:** GitLab(`origin`, `kr-prototyping/knoria`)의 `.gitlab-ci.yml`이 돈다.
- **무엇을 돌리나:** `.gitlab-ci.yml`은 `mise.toml`의 작업만 부른다. 정의는 `mise.toml` 한 곳에 있다.
  - 작업들은 병렬 job으로 나뉜다: `lint`, `hooks`(push된 커밋의 훅 점검, `tree-check`, `rollback-ref-check`), `test-core-a`, `test-core-b`, `test-others`, `test-js`, `e2e-a`, `e2e-b`(`mise run e2e`를 Playwright `--shard`로 반씩). 각 job은 필요한 `ci-setup-*`만 설치한다.
  - 셋으로 나눈 Python 테스트(`test-core-a`, `test-core-b`, `test-others`)를 합치면 루트 pytest 실행과 정확히 같다. `scripts/tests/test_ci_gate.py`가 이를 확인하고, job들이 `mise run ci`의 작업을 모두 부르는지도 확인한다.
  - 로컬의 `mise run ci`는 같은 작업을 한 번에 차례로 돈다.
  - 밤에만 도는 job(`oracle-10k`, `mutation`)은 예약 파이프라인에만 있다. 아래 "밤마다 도는 CI"를 본다.
  - main의 파이프라인은 뒤이은 push로 취소되지 않는다(`workflow:rules`의 `auto_cancel: on_new_commit: none`). 배포가 기다리는 것은 배포할 커밋 자신의 판정이기 때문이다. 머지 리퀘스트의 파이프라인은 새 push가 오면 취소된다.
  - 캐시: uv 캐시, pnpm store, Playwright 브라우저를 `.ci-cache/` 아래에 두고 lockfile과 `mise.toml`로 키를 잡는다. 셋을 모두 설치하는 `e2e-a`만 쓰고(`pull-push`) 나머지 job은 읽기만 한다(`pull`). mise 데이터는 이미지의 것을 그대로 쓴다. 이미지가 digest로 고정한 CPython과 Node가 거기 있기 때문이다.
  - 브라우저 준비: `mise run e2e` 또는 `pnpm --filter @knoria/web e2e`는 Playwright 전에 `e2e:build`를 한 번 실행한다. React 개발 검사와 StrictMode를 유지한 묶음을 `.e2e-dist/`에 만들고 preview로 제공한다. 첫 페이지에서 수백 개 모듈을 변환·요청하는 시간이 입력창 대기 제한에 섞이지 않게 한다. 빌드 오류는 테스트 시작 전에 실패하며, 테스트·서버 제한 시간과 재시도 횟수는 그대로다.
  - 직접 `pnpm --filter @knoria/web exec playwright test`로 디버깅하려면 먼저 `pnpm --filter @knoria/web e2e:build`를 실행한다. 화면 코드를 바꾼 뒤에도 다시 빌드한다. `--list`는 서버를 시작하지 않아 빌드가 필요 없다. 일반 개발 서버는 `mise run frontend`로 계속 사용한다.
  - 실패한 브라우저 trace는 `packages/apps/web/test-results/`에 남고 CI artifact로 7일 보관한다. 재시도가 성공한 job도 첫 실패 자료를 보관한다.
- **판정 읽기:** `scripts/ci_status.py`(`last`: main의 마지막 끝난 파이프라인, `green SHA`: 그 커밋의 파이프라인이 성공했는지). 토큰(`read_api`)은 기기의 것이다: `~/.config/knoria/gitlab.env`의 `GITLAB_TOKEN`. 출력하지 않는다. 회사 GitLab API는 사내 로그인 뒤에 있어 Midway 쿠키(`~/.midway/cookie`)가 함께 간다. 읽기가 "no JSON"으로 실패하면 `mwinit` 뒤 다시 한다.
- **AWS 자격 증명은 두지 않는다.** 테스트는 네트워크 가드(루트 `conftest.py`) 아래에서 돈다.
  - 배포, model-smoke, 배포된 릴리스를 상대로 한 rollback-check는 AWS가 필요하다. 이 셋은 OIDC(이 저장소를 신뢰하는 역할)를 만든 뒤에 붙인다.
- **롤백 읽기 ref:** GitLab 프로젝트 변수 `KNORIA_ROLLBACK_REF`에 릴리스 태그를 둔다(예: `release-4`).
  - 태그는 push해야 CI의 clone에 있다. 파이프라인은 전체 이력을 받는다(`GIT_DEPTH: 0`).
  - 변수가 없으면 이 단계는 건너뛰고 그렇다고 말한다.
  - 릴리스를 배포할 때마다 태그를 새로 달고 변수를 옮긴다.
- **건너뛴 테스트:** 모든 실행이 건너뛴 수를 이유별로 적는다.
  - CI(`CI` 변수가 있을 때)에서는 `conftest.py`의 `CI_SKIPS`에 없는 이유로 건너뛴 테스트가 있으면 실패한다. 돌지 않아서 통과한 게이트를 막기 위해서다.
  - 새 이유를 허락하려면 `CI_SKIPS`에 그 이유를 한 줄로 더한다.
- **처음 돌린 날:** 두 파일은 원격이 없어 아직 돌지 않았다.
  - `mise run ci`는 GitLab 작업의 이미지(digest 고정) 안에서 새 clone으로, 자격 증명 없이 리허설해 모두 통과했다(2026-09-30).
  - 첫 실행이 실패하면 러너와 권한부터 본다.

## IAM을 바꾸는 릴리스: 배포 뒤 임시 프로젝트 한 바퀴

서비스가 리소스에 요구하는 권한은 정적 검사로 보이지 않는다. 실제 호출만 그것을 드러낸다. 예를 들어 Glue `DeleteDatabase`는 카탈로그·DB·테이블에 더해 그 DB의 함수(`userDefinedFunction`)에도 권한을 묻는다. 이 경우는 릴리스 4 배포 뒤에 처음 드러났다(erase-udf). 그래서 IAM을 더하거나 좁히는 릴리스는 모두 배포 뒤 아래 흐름을 한 번 돈다.

1. 화면에서 로그인한 사람이 한다. 앱의 역할(API, worker, steward, answerer, 그래프 로더)을 거쳐야 하기 때문이다. 운영 스크립트는 운영자 자격 증명으로 돌아 그 역할을 지나지 않는다.
2. 새 임시 프로젝트를 만들고 합성 CSV를 가져와 분석한다. 그 프로젝트와 기존 프로젝트에 질문을 하나씩 한다. 문서를 올려 분석한 뒤 지운다. steward 대화를 한 번 하고 그래프를 한 번 불러온다. 마지막으로 그 임시 프로젝트만 지운다.
3. 시작 시각부터 확인한다:
   - 모든 Knoria Lambda와 steward, answerer 로그에 AccessDenied가 0이다.
   - Step Functions에 실패한 실행이 0이다.
   - 삭제가 끝난 뒤 `knoria_ops.py leftovers`가 그 프로젝트를 나열하지 않는다.
4. AccessDenied가 있으면 그 메시지가 빠진 동작과 리소스를 말한다. CDK에 더하고, PROGRESS에 보안 diff를 쓰고, 배포한다.

인프라·합성·에셋 컨텍스트를 바꾸면 main 트리(packages/infra/cdk.out 수 GB, docs/local이 있는 곳)에서 `stacks.test` 시간을 잰다. 새 작업 트리는 그 폴더가 없어 파일 시스템을 훑는 회귀가 보이지 않는다(2026-10-01: `**`와 `!` 재포함 패턴이 cdk.out을 훑어 합성이 300 s). CDK `exclude`에 부정 패턴을 쓰지 않는다.

## 평가 실행

`knoria_ops.py evaluate`·`replay`·`probe`는 크게 실패한다. worker가 오류를 내거나 보고서가 아닌 것을 돌려주면 0이 아닌 코드로 끝나고, `--out` 파일을 남기지 않는다. 보고서는 옆 파일에 쓴 뒤 이름을 바꿔 넣으므로, 반쯤 쓴 파일이 실행 하나로 읽히지 않는다(`write_report`). 2026-10-01 CSV 1회차가 보고서 없이 끝났는데, 감싸는 스크립트가 출력을 grep으로 거르면서 그 오류도 함께 걸렀다. 그래도 감싸는 스크립트는 종료 코드를 확인한다. grep은 오류를 거른다.

## 핫픽스와 배포의 계보

릴리스 태그에서 바로 배포한 핫픽스는 그 배포와 같은 단계에서 main에 병합한다. 2026-10-01에 이를 빠뜨려, release 6(03e60acc)이 5.1.1(fa66d6dd)의 창 거절을 운영에서 다시 뺐다. 이제 `deploy-app`은 cdk 전에 `scripts/deploy_lineage.py`를 돌린다. 운영 앱에 찍힌 커밋(KNORIA_COMMIT)이 HEAD의 조상이 아니면 `[deploy.lineage]`로 거절한다.

- `rollback-to`는 일부러 되돌아가는 배포라 `KNORIA_ROLLBACK=1`로 통과한다.
- 찍힌 커밋이 없거나 저장소에 없으면(이력을 다시 쓴 뒤 첫 배포) `KNORIA_LINEAGE_OVERRIDE="<이유>"`로 이유를 적어야 배포된다. 빈 이유는 받지 않는다.

## 병합과 CI (2026-10-02부터)

GitLab CI(`.gitlab-ci.yml`, `mise run ci`의 작업을 병렬 job으로)가 전체 테스트의 기록 게이트다. 이 기기의 전체 테스트 잠금은 더 이상 병합 경로에 있지 않다.

- **병합**(`mise run release:merge <sha> <branch>`): main에서 `--no-commit`으로 병합한 뒤 커밋해 훅을 거친다(식별자, 작성 도구 표시, 바뀐 모듈의 테스트). 이어서 `mise run lint`(mypy 포함)와 rollback-check를 돌리고 main을 fast-forward로만 push한 다음 다음 단위로 넘어간다. 이전 병합의 CI를 기다리지 않는다.
- **훅의 테스트 재사용**: 커밋 훅은 같은 테스트 모듈이 같은 내용(git이 보는 작업 트리 전체, uv.lock, 인터프리터, `KNORIA_*` 설정)에서 통과한 기록이 있으면 다시 돌리지 않고 `reused: N module(s) passed for this content at <시각>`이라고 말한다. 기록은 `<git common dir>/knoria/test-cache/`에 있어 모든 작업 트리가 함께 쓰고 git에는 들어가지 않는다. 실패한 실행은 기록하지 않는다. 그래도 돌리려면 `KNORIA_HOOK_NO_CACHE=1`.
- **main의 CI가 빨갛다면** 새 병합을 받지 않는다. 그 병합의 작성자가 앞으로 고치거나, 그 병합 하나를 되돌린다. 빨간 상태로 조용히 넘어가지 않는다.
- **배포**: 후보 커밋 자신의 main CI가 초록일 때만 배포한다. 그 위에 rollback-check와 model-smoke가 더해진다.
- **넘기기 전 로컬 점검**: lint, mypy, 훅, 바뀐 테스트 모듈만 돌린다. 전체 루트 pytest와 `pnpm -r test`는 로컬에서 돌리지 않는다(이 기기 부하가 200을 넘어 웹 테스트가 시간 초과로 실패했다).
- **oracle 조사**: `test-oracle-smoke`는 200개 사례 규모의 독립 비교와 비율·모집단·역할 생성 검사를 일반 CI에서 실행한다. plan이나 oracle을 바꾼 단위는 넘기기 전에 로컬에서 oracle 2천 건(`KNORIA_ORACLE=1`, 두 차분 모두)과 바뀐 plan 모듈의 `mutation_gate.py --modules`를 돌리고 결과를 요청에 싣는다. mutation은 기준선 이상이어야 한다. 빨간 결과는 모든 실패가 이름 붙은 알려진 종류가 아니면 막는다. 1만 건이 빠진 sha는 `docs/local/ops/pending-10k.txt`에 올린다. main의 1만 건과 mutation 전체는 밤마다 CI가 돈다(아래 "밤마다 도는 CI"). 밤의 결과는 main의 것이라 넘기기 전 점검을 대신하지 않는다.
- **도구 위치**: 병합·배포 도우미는 저장소(`scripts/`)나 `docs/local/`에 둔다. `/tmp`는 재부팅에 지워진다(2026-10-02에 모든 도우미와 작업 중이던 파일이 사라졌다).

### 릴리스 태스크

`release:merge`와 `release:deploy`는 `scripts/release/`의 스크립트를 실행한다.
병합은 현재 저장소의 main에서만 실행한다. `docs/local/ops/freeze` 또는
`/tmp/knoria-freeze`가 있으면 멈춘다. 훅의 범위 검사와 `scripts/merge_queue.sh`를
거쳐 커밋하고, mypy·lint·rollback-check 후 fast-forward push한다.
`KNORIA_MERGE_QUEUE`로 대기 파일을 지정할 수 있고, `KNORIA_QUEUE_OK`에는 충돌을
허용한 이유를 적는다. 과거 CI Python 수정 이전의 실패만 `KNORIA_CI_RED_OK`로
허용할 수 있다. 그 수정 이후의 실패와 CI를 읽지 못한 경우는 멈춘다.

`mise run release:deploy <sha>`는 후보의 main CI를 확인한 뒤 배포 잠금 안에서
깨끗한 배포 트리를 checkout한다. 기본 경로는 저장소 옆 `knoria-deploy`이고
`KNORIA_DEPLOY_TREE`로 바꾼다. 핫픽스의 `KNORIA_CI_OF_RECORD`는 origin/main에
있는 병합 커밋이어야 하며 후보가 그 직접 부모여야 한다. CDK 컨텍스트를 보존하고
잠긴 의존성 설치·웹 빌드·CDK diff·IAM·분할 설정·Cognito 검사를 거쳐 기존
`deploy-app`을 실행한다. diff 명령 자체가 실패해도 멈춘다. 로그는 실행별 임시 폴더에
남고 시작할 때 경로를 표시한다.

`mise run release:postcheck <name> <version>`은 저장소의 `docs/local/ops/n3.env`가
있으면 읽는다. 이 파일과 평가 자료는 커밋하지 않는다. 설정은 다음 여섯 변수다:

- `KNORIA_N3_PROJECT`, `KNORIA_N3_GOLD`: 먼저 캐시를 데우는 프로젝트와 정답 경로
- `KNORIA_N3_CUSTOMER_GOLD`: 같은 프로젝트에서 병렬로 평가하는 두 번째 정답 경로
- `KNORIA_N3_PARALLEL_PROJECT`, `KNORIA_N3_PARALLEL_GOLD`, `KNORIA_N3_PARALLEL_VERSION`:
  나란히 세 번 평가하는 프로젝트·정답 경로·지식 버전

평가 트리는 기본으로 저장소 옆 `knoria-evals`이고 `KNORIA_EVAL_TREE`로 바꾼다.
정답의 상대 경로는 평가 트리 기준이다. 결과는 그 트리의 `docs/local/eval/<name>`에
기본으로 `primary-1..3`, `customer-1..3`, `parallel-1..3`의 JSON과 로그로 남는다.
기존 보고서 이름을 유지하려면 `KNORIA_N3_PRIMARY_STEM`, `KNORIA_N3_CUSTOMER_STEM`,
`KNORIA_N3_PARALLEL_STEM`을 설정한다. 설정 파일에서 `${version}`은 태스크의 버전
인자다. 각 stem 뒤에 `-1..3`이 붙는다.
실패는 한 번 재시도하고, 종료 코드와 새 보고서를 모두 확인한다. 자식 하나라도
실패하면 전체 태스크도 실패한다. 실제 병합·배포·평가 없이 검증하려면
`mise exec -- uv run pytest -q scripts/tests/test_release_scripts.py`를 실행한다.
이 검사는 PATH의 가짜 명령만 실행하며 합성 프로젝트를 사용한다.

## 밤마다 도는 CI (oracle 10k, mutation 전체)

push가 기다리기에는 긴 두 게이트를 GitLab의 예약 파이프라인(main)이 밤마다 돈다.

- **무엇이 도나:** `.gitlab-ci.yml`의 `oracle-10k`(`KNORIA_ORACLE=1 KNORIA_ORACLE_EXAMPLES=10000`, `packages/core/tests/oracle`)와 `mutation`(plan 모듈을 묶음 7개로 나눈 병렬 job, 묶음마다 새 `packages/mutants/`에서 `scripts/mutation_gate.py --modules <묶음>`).
  - 규칙은 `$CI_PIPELINE_SOURCE == "schedule"`뿐이다. push와 머지 리퀘스트의 파이프라인에는 없다.
  - 게이트 job 8개(`lint`…`e2e-b`)는 예약 파이프라인에서 돌지 않는다(`.gate`의 첫 규칙이 `when: never`).
  - 모든 plan 모듈이 정확히 한 묶음에 든다. 모듈을 더하거나 나누면 `scripts/tests/test_ci_gate.py`가 묶음을 고치라고 실패한다.
- **판정:** 기준선(`scripts/mutation_baseline.json`)은 읽기만 한다. `--raise-baseline`은 쓰지 않고 아무것도 커밋하지 않는다.
  - mutation job이 빨간 경우: 한 모듈이라도 기준선 밑이거나, 오래된 등가 항목(`mutation_equivalents.tsv`)이 있거나, 변이 없이 테스트가 실패했다(로컬 게이트와 같은 판정, 같은 스크립트).
  - oracle job이 빨간 경우: 이름 붙은 알려진 종류가 아닌 차이, 건너뛰면 안 되는 이유로 건너뛴 테스트(`CI_SKIPS`).
- **판정 읽기와의 관계:** `scripts/ci_status.py`는 예약 파이프라인을 읽지 않는다. 그 성공은 커밋의 게이트 판정이 아니고, 그 실패는 main을 빨갛게 하지 않는다. 병합·배포를 막지 않으므로 아침에 사람이 결과를 본다.
  - 빨간 밤 결과는 단위 하나로 받는다. mutation이면 그 모듈의 생존 변이(`survivors.txt`, `mutmut show`)를 테스트로 잡는다. oracle이면 그 시드를 줄여 기록된 반례로 만든다.
- **결과물(30일 보관, 실패해도 남는다):** `docs/local/nightly/`(`oracle-10k.log`, `oracle-10k.xml`, 묶음마다 `mutation.log`), `packages/mutants/survivors.txt`, `packages/mutants/core/query/plan/*.meta`(mutmut의 변이별 결과와 시간). 파이프라인 → job → Job artifacts에서 받는다.
- **예상 시간:** 각 job은 처음에 러너의 CPU 수(`nproc`)를 찍는다. 아래는 공유 러너 "amd64 small"을 2 vCPU로, 그 한 코어를 이 Mac의 절반 빠르기로 가정한 값이다(CI의 test-core-a·b가 615 s + 약 640 s, 같은 테스트가 Mac에서 632 s).
  - mutation의 Mac 프로세스 시간: render·resolve·resolve_fields는 2026-10-10에 잰 값이다(mutmut의 변이별 시간 합, 다른 작업이 함께 돌던 12코어에서 3모듈 6,608개가 2시간 9분, 0.90개/초). 나머지는 그 측정으로 맞춘 추정이다: 살아남는 변이는 닿는 테스트를 모두 돌려 그 테스트 시간의 약 3배, 죽는 변이는 첫 실패에서 멈춰 약 3%. 모듈의 생존 수는 기준선의 것이다. 그래서 시간은 대부분 생존 변이의 것이다.
  - 2 vCPU에서 한 묶음의 시간은 Mac 프로세스 시간과 거의 같다(코어 둘, 각 절반 빠르기). vCPU가 4면 절반이다. 추정의 오차는 크다(±50%).

  | job                                  | 모듈                          | Mac 프로세스 시간 | 예상(2 vCPU) |
  | ------------------------------------ | ----------------------------- | ----------------- | ------------ |
  | `oracle-10k`                         | -                             | 51분(한 프로세스) | 약 2시간     |
  | `mutation: [resolve_fields]`         | resolve_fields                | 14.2 h(실측)      | 약 14시간    |
  | `mutation: [single]`                 | single                        | 14.2 h            | 약 14시간    |
  | `mutation: [check,derived]`          | check, derived                | 9.8 h             | 약 10시간    |
  | `mutation: [resolve,resolve_tables]` | resolve(실측), resolve_tables | 8.5 h             | 약 8.5시간   |
  | `mutation: [lower_nodes]`            | lower_nodes                   | 7.8 h             | 약 8시간     |
  | `mutation: [render,lower_calendar]`  | render(실측), lower_calendar  | 7.8 h             | 약 8시간     |
  | `mutation: [lower,…]`                | 나머지 16개                   | 7.1 h             | 약 7시간     |
  - job 시간 상한은 oracle 4h, mutation 16h다(`timeout`). job의 상한은 프로젝트 상한보다 길 수 있지만 러너의 상한은 넘지 못한다. 첫 밤에 job 페이지의 Timeout이 "(from runner)"로 이보다 짧게 나오면 러너가 job을 자른다. 한 모듈은 한 묶음 안에서만 잴 수 있어(점수가 모듈별이다) 묶음을 더 쪼개도 resolve_fields·single 한 job은 줄지 않는다. 그때는 더 큰 러너(태그)를 받거나, 상한 안에 드는 묶음만 밤마다 돌리고 큰 둘은 주말에 돌린다(사용자 결정).
  - 하룻밤에 러너 시간 약 70시간을 쓴다(7개 job, 2 vCPU 가정). 공유 러너의 동시 실행 수가 작으면 job이 줄을 서서 다음 날까지 이어진다.
  - 첫 밤 뒤 각 `mutation.log`의 끝("mutations/second")과 job 시간으로 위 표를 실측으로 바꾸고, 묶음을 다시 맞춘다.

### 예약 만들기 (사용자가 한다: 바깥으로 나가는 변경)

1. GitLab에서 `kr-prototyping/knoria` 프로젝트를 연다.
2. 왼쪽 메뉴 **Build → Pipeline schedules**에서 **New schedule**을 누른다.
3. **Description**: `nightly: oracle 10k + mutation full`
4. **Interval Pattern**: **Custom**을 고르고 `0 18 * * *`를 적는다.
5. **Cron timezone**: **[UTC 0] UTC**(`Etc/UTC`)를 고른다. 매일 18:00 UTC, 곧 03:00 KST다.
6. **Select target branch or tag**: `main`
7. **Variables**: 넣지 않는다.
8. **Activated**를 켠 채로 **Create pipeline schedule**(저장)을 누른다.
9. 확인: 목록에서 그 예약의 ▶(Run pipeline schedule)를 한 번 누른다. 파이프라인 목록에 `scheduled` 표시와 함께 `oracle-10k`와 `mutation: [...]` 7개만 생겨야 한다. 게이트 job이 같이 생기면 main에 이 규칙이 아직 없는 것이다.
10. 예약은 만든 사람(소유자)의 권한으로 돈다. 소유자가 프로젝트를 떠나면 예약이 멈춘다. 그때 다른 사람이 **Take ownership**을 누른다.

## LLM 도구 선택 챗봇

`KNORIA_AGENT_CHAT` 기본값은 0이다. API의 턴 접수와 웹의 기본 경로가 같은 플래그를 따른다.
기존 챗봇과 동일한 기준 질문/모델/지식/데이터의 정확도·지연·비용을 비교한 뒤 켠다.
`scripts/agent_compare.py --live --out docs/local/agent.json`은 실제 Claude와 합성 데이터로
두 경로를 비교한다. 운영 프로젝트에는 쓰지 않는다. 이 작은 합성 보고서와 고객 사례의
판정을 혼동하지 않는다. 아직 고객 사례 검증을 생략하고 기본으로 켜지 않는다.

턴은 기존 Question 표시 기록과 별도 AGENTTURN checkpoint를 갖는다. 이전 릴리스도
질문·최종 설명·데이터 결과 참조를 읽을 수 있고, 재저장은 checkpoint를 건드리지 않는다.
롤백 전 활성 턴을 중지/완료하고, rollback_check에 agent turn + result refs가 통과했는지 본다.

## MCP 서명 키 교체

`MCP-AUTHORIZATION-DESIGN.md`의 키 세대 절차를 따른다. 새 Data 키를 먼저 만들고,
기존+신규 공개 키를 게시한 뒤 서명 키를 전환한다. 이전 토큰 수명/시계/캐시 여유가
지난 후에만 이전 kid를 제거한다. `scripts/mcp_retire_signing_key.py --table AUTH_TABLE
--retire OLD_KID --active-kid CURRENT_KID`는 읽기 전용 계획이며, 검토 후 `--apply`한다.
이는 검증 차단 표식과 감사를 원자적으로 쓰며 KMS 키를 삭제하지 않는다. 앱 롤백으로
키 목록이 되돌아가도 폐기 표식은 존중된다. 테이블 백업 복구는 maintenance 아래서
키 정책·owner epoch를 함께 검토하고, 필요하면 새 키로 재로그인을 요구한다.

## 새 DB 사용자 비밀번호 키 (CloudFront 필드 수준 암호화)

연결 시작(`POST /api/projects/{id}/connections/start`, form)의 `password` 필드는 CloudFront가
가장자리에서 암호화한다(`packages/infra/constructs/password-field-encryption.ts`). 그래서 API,
요청이 지나는 곳, 로그는 암호문만 본다. 설치 ID가 있는 App에만 있다(JDBC 연결 방식 B와 같다).

- **키**: 세대마다 KMS 비대칭 키 하나(RSA_2048, ENCRYPT_DECRYPT)를 만든다. 개인 반쪽은 KMS를
  떠나지 않는다(내보낼 수 없다). 키 정책의 Deny 한 문장이 provisioner 역할이 아닌 모든 주체에게
  `kms:Decrypt`와 `kms:ReEncrypt*`를 막는다. 계정 루트와 관리자도 막힌다. IAM이 무엇을 주든
  같다. provisioner 역할의 IAM 허용에는 `kms:EncryptionAlgorithm = RSAES_OAEP_SHA_256` 조건이
  붙는다.
- **공개 키**: 배포 때 배포용 함수(`assets/kms-public-key`, `kms:GetPublicKey`만, 그 키에만)가 KMS
  공개 키(DER)를 PEM으로 바꿔 CloudFront PublicKey `knoria-<id>-conn-password-<세대>`에 넣는다.
  저장소, 템플릿, 출력, 파라미터에는 키 재료가 없다.
- **읽기**: provisioner가 AWS Encryption SDK로 메시지를 읽고, 데이터 키는 KMS `Decrypt`로 푼다.
  CloudFront가 암호화하지 않은 값(execute-api로 직접 보낸 값, 다른 키나 provider의 값)은
  `password_unreadable`로 거절한다. 그때는 아무것도 만들지 않고 연결 기록도 지운다.
- **세대 설정**: `KNORIA_PASSWORD_KEY_GENERATIONS`(JSON 목록, 기본 `["1"]`)와
  `KNORIA_ACTIVE_PASSWORD_KEY_GENERATION`(기본 `1`)으로 정한다. 두 계정 모두 같은 방법을 쓴다.
  세대 이름은 영문, 숫자, `-`로 24자 이내다.

### 교체 (rotation)

KMS는 비대칭 키를 자동으로 교체하지 않는다. 새 세대를 더하고 옛 세대를 뺀다. 암호문 하나는
요청 하나 동안만 쓰이므로 옛 세대로 다시 풀어야 할 데이터는 없다.

1. `KNORIA_PASSWORD_KEY_GENERATIONS='["1","2"]' KNORIA_ACTIVE_PASSWORD_KEY_GENERATION=2 mise run deploy-app`
   - 세대 2의 KMS 키, PublicKey, 프로필이 생긴다.
   - 설정(config)의 form 프로필이 세대 2로 바뀐다.
   - provisioner는 두 세대를 다 읽는다.
2. CloudFront가 바뀐 설정을 모든 가장자리에 퍼뜨릴 때까지 기다린다(보통 몇 분, 넉넉히 30분).
   그동안 세대 1로 암호화된 요청도 읽힌다.
3. `KNORIA_PASSWORD_KEY_GENERATIONS='["2"]' KNORIA_ACTIVE_PASSWORD_KEY_GENERATION=2 mise run deploy-app`
   - 세대 1의 프로필과 PublicKey가 지워진다.
   - KMS 키는 30일 대기 뒤 지워진다(`aws kms cancel-key-deletion`으로 그 안에 되살릴 수 있다).
   - 2를 너무 일찍 끝내면 옛 세대로 암호화된 요청 하나가 `password_unreadable`로 거절될 수 있다.
     사람은 비밀번호를 다시 넣으면 된다.
4. 다음 배포부터는 두 값을 배포 설정(local.env)에 `["2"]`, `2`로 둔다. 빼면 기본값(세대 1)으로
   돌아가 새 세대 1을 만들고 세대 2를 한 번에 지운다. 두 단계 없이 교체되는 것이다.

### 확인 (비밀번호를 드러내지 않고, 고객에게 보이는 것을 만들지 않고)

- `aws cloudfront list-field-level-encryption-configs`, `get-field-level-encryption-profile`: 설정의
  form 프로필이 활성 세대인지, 모르는 content type과 query arg 프로필을 거절하는지 본다.
- `aws cloudfront get-distribution-config`: `/api/projects/*/connections/start` behavior가
  `/api/*`보다 앞에 있고 `FieldLevelEncryptionId`가 그 설정인지 본다.
- `aws kms get-key-policy`: Deny 문장의 `aws:PrincipalArn`이 provisioner 역할인지 본다.
- 가장자리 확인(가짜 프로젝트 ID, 토큰 없음): JSON body로 `/connections/start`에 보내면
  CloudFront가 막고(4xx, API 로그에 요청 없음), form으로 보내면 API까지 가서 401이 된다.
  비밀번호 칸에는 임의 문자열을 쓴다.
