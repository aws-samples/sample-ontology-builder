# 작업 진행 알림

`KNORIA_REALTIME=1`로 API·answerer·웹의 실시간 알림과 이벤트 전달을 켠다. 기본값은 `0`이다.
질문 접수, 작업 시작, 결과 조회, 글자 스트림은 기존 REST/MCP/SSE 계약을 유지한다.
WebSocket은 저장된 상태가 바뀌었다는 알림만 전달한다.

## 연결과 복구

1. 인증된 `POST /realtime/ticket`으로 일회용 티켓을 받는다.
2. WebSocket subprotocol에 `knoria.progress.v1`과 티켓을 전달한다. JWT를 URL에 넣지 않는다.
3. 프로젝트와 필요한 알림 종류를 구독한다. 서버가 구독을 보관하고 권한을 다시 검사한 뒤 ACK한다.
4. ACK 후 현재 상태를 REST로 다시 읽는다. 구독 전에 시작된 읽기는 취소한다.
5. 이후 알림마다 해당 조회만 갱신한다. 조회 중 도착한 알림도 다음 조회로 반영한다.

웹은 탭의 앱 인스턴스당 연결 하나를 공유한다. 같은 종류의 구독은 합치고, 화면별 항목은
클라이언트에서 골라 갱신한다. 재접속·탭 복귀·네트워크 복구에서도 위 순서를 반복한다.
작업을 시작한 POST를 다시 보내지 않는다.

이벤트 ID는 중복 처리 방지에만 쓴다. 알림에 담긴 값으로 결과를 덮어쓰지 않으므로 오래된 알림도
현재 상태를 뒤로 돌리지 않는다. 서버와 클라이언트의 대기열·중복 기록에는 상한이 있다.
긴 무소식에는 실행 중인 작업을 60초 간격으로 다시 읽어 기존 deadline 판정을 복구한다.
유휴 작업은 실시간 연결 중 주기 조회하지 않는다. 연결 복구 중에는 기존 조회를 사용하고,
거부된 구독은 반복 조회하지 않는다. 연결 종료 자체가 작업 실패나 재실행의 원인이 되지 않는다.

## 권한

티켓은 60초 이내 한 번만 소비할 수 있다. 연결 유효기간은 검증된 JWT의 만료와 1시간 중 짧은
쪽이다. 저장소의 TTL 삭제를 기다리지 않고 매번 유효기간을 검사한다.

구독, 구독 보관 직후, heartbeat, 이벤트 전달에서 현재 프로젝트와 멤버 권한을 확인한다.
원본 소스·분석·문서·평가는 전체 데이터 권한, 설명 자료·업로드·평가 등록은 필요한 편집 권한을
검사한다. 질문·에이전트 턴·지식 대화·평가 등록은 해당 사용자에게만 알린다.

ACK의 `grants`는 역할·데이터 범위의 불투명 식별값이다. 인증 자격 증명이 아니다.
첫 확인과 식별값 변경 시 프로젝트 캐시를 비워서 연결이 끊긴 사이의 권한 변경도 반영한다.
일부 구독이 거부되어도 허용된 구독은 계속 처리한다.

알림에는 이벤트 ID, 프로젝트, 종류, 항목 ID, 관련 ID만 있다. SQL, 행, 문서, 모델 출력,
비공개 체크포인트는 보내지 않는다. 최종 결과는 기존 조회 API에서 다시 권한을 검사한다.

## 분석 진행 API

`GET /projects/{project_id}/sources/{source_id}/analyses/{run_id}/progress`

분석 목록의 페이지 계약과 별개인 작은 응답이다. 전체 데이터 권한이 필요하다.

- 실제 테이블 읽기·해석 개수와 검증·측정 단계별 처리 쿼리 수를 제공한다.
- 쿼리 수는 실행 작업의 관측치이며 유효한 지표 수가 아니다. 전체량을 모르면 `total: null`이다.
- 단위와 합계는 함께 갱신한다. 같은 단위의 중복 완료·이전 상태·재개된 라운드는 중복 집계하지 않는다.
- `observed: false`는 세부 기록을 남기지 않은 이전 실행이다. 임의 진행률을 만들지 않는다.
- 실행 성공, 후보 생성, 실제 활성 버전, 이전 버전, 폐기, 그래프 준비 상태를 나누어 제공한다.
- 실패·부분 분석 테이블 수와 기존 작업 deadline도 제공한다.

단계는 `profile`, `link`, `interpret`, `assemble`, `partition_lag`, `verify_metrics`,
`verify_keys`, `time_semantics`, `scope_values`, `verify_exclusions`, `verify_identities`,
`row_identities`, `verify_changes`, `definition_pairs`, `publish`다.
관측 실패는 실제 분석을 실패시키거나 다시 실행하지 않는다.

## 저장과 인프라

진행 기록은 기존 데이터 테이블의 `PROJECT#... / ANALYSIS_PROGRESS#...`에 추가한다.
SQL은 해시로만 남긴다. S3에만 결과를 남기는 번역도 기록 저장 뒤 `NOTICE#knowledge`를 갱신해,
새 버전이 없는 실패·무변경 결과를 알린다. 기존 소스·분석·질문·지식 목록 prefix와 겹치지 않는다.
지식 스냅샷 schema version은 올리지 않는다.

데이터 테이블에는 `NEW_IMAGE` 스트림을 추가한다. 라우팅에 쓰는 값(run의 소스, 질문한 사람,
초안의 소스)은 새 이미지에 있고, 이전 본문을 하루 동안 함께 남기지 않는다. `KEYS_ONLY`는 그 값을
읽으려고 질문·초안 본문 전체를 다시 `GetItem`해야 해서 권한이 오히려 넓어지므로 쓰지 않는다.
삭제 기록에는 키만 있으므로 삭제된 비공개 항목(질문 등)의 알림은 누구에게도 가지 않는다(안전한 쪽).
연결·티켓은 별도의 TTL 테이블이다.

이벤트 전달은 현재 상태를 작은 알림으로 투영한다. 실패는 연결 단위로 가둔다.

- Gone: 연결을 지운다. Forbidden: 다시 시도하지 않고 연결을 지우고 닫는다.
- throttle·5xx·네트워크 오류: 연결마다 짧게 최대 3번(0.05초, 0.2초 간격) 보낸 뒤 연결을 지우고
  닫는다. 열린 채 남은 소켓은 다음 ping이 거절되어 클라이언트가 다시 연결하고 다시 읽는다.
- 그 밖의 오류는 그 연결만 건너뛴다. 한 연결 때문에 배치나 다른 연결이 실패하지 않는다.
- 구독자 목록을 읽지 못한 프로젝트만 그 프로젝트의 첫 기록부터 다시 시도한다(부분 배치 응답).
  매핑은 bisect, 재시도 5번, 기록 나이 5분까지다. 그보다 오래된 알림은 60초 복구 조회가 대신한다.

전달 지연, 라우터·전달 함수의 오류·throttle은 알람으로 확인한다.

남은 위험: 소켓이 연결된 채 전달만 멈추면(매핑 비활성, fanout 장애) 서버 쪽 관찰자(answerer의
질문 진행)와 실행 중 화면은 60초 복구 조회로만 갱신된다. ping은 router만 거치므로 이를 알지
못한다. 전달 지연·오류 알람으로 감지한다.

router와 fanout은 역할을 하나씩 쓴다. 두 역할 모두 데이터 테이블에서 프로젝트/멤버 필드만
`GetItem`하도록 키·속성을 제한하고, 해당 WebSocket API의 `live/@connections` 관리 권한을 갖는다.
허용 속성은 `realtime_access.py`가 projection하는 속성과 같아야 한다. 하나라도 빠지면 그 GetItem이
거부되어 모든 구독과 heartbeat가 실패한다. infra 테스트가 둘을 맞춰 본다. projection 없이 읽으면
목록과 상관없이 모든 속성이 돌아오므로, 속성을 지정한 읽기(`dynamodb:Select`가
`SPECIFIC_ATTRIBUTES`)만 허용한다. 쓰기 권한은 임시 연결 테이블에만 있고, 함수마다 자기 경로가
쓰는 액션만 받는다. router는 `GetItem`·`PutItem`·`DeleteItem`(트랜잭션은 Put·Delete)을, fanout은
`Query`·`GetItem`·`DeleteItem`(트랜잭션은 Delete만)과 스트림 읽기를 갖는다. API·answerer에는 임시
테이블의 `TICKET#*`에 대한 `PutItem`만 추가한다.
CSP에는 해당 WebSocket endpoint를 추가한다.

## 배포와 되돌리기

이 문서의 명령은 실행 기록이 아니다. 브라우저 확인·push·배포는 사용자가 진행한다.

처음에는 보안 diff를 검토한 깨끗한 커밋에서 세 번에 나누어 배포한다. 앱은 데이터 스트림의
export를 읽으므로 데이터가 먼저다. 기존 data guard가 이 의도적인 설정 변경도 막으므로
명시한다. 데이터 diff는 테이블 `StreamSpecification` 추가(교체 없음), 스트림 ARN export 추가,
그리고 아직 배포되지 않은 af2d56c4의 `json-prepared/` 수명 주기 규칙이다.

```sh
# 1. 데이터: 스트림만 추가 (deploy tree, 릴리스 커밋)
KNORIA_ALLOW_DATA_CHANGE=1 mise run deploy-data
# 2. 앱, 알림 꺼짐: WebSocket API·router/fanout·역할을 만들고 이벤트 매핑은 꺼 둔다.
#    IAM이 늘어나므로 보안 diff 행으로 승인한다.
KNORIA_APPROVAL=never mise run release:deploy <sha>
# 3. deploy tree의 local.env에 KNORIA_REALTIME=1을 넣고 같은 커밋을 다시 배포한다.
#    API·answerer 환경, 이벤트 매핑 활성화, config.json만 바뀐다. IAM 변화는 없다.
mise run release:deploy <sha>
```

`deploy_env_check`는 배포된 API에 `KNORIA_REALTIME` 키가 없으면 켜는 배포를 거절한다
(2단계를 건너뛰지 않게). 켜진 앱을 local.env가 끄는 배포도 거절한다.
`deploy-app`의 기존 환경·계보·model-smoke·커밋 상태 검사는 그대로 적용된다.
데이터 테이블 key, GSI, 보존 정책, 기존 저장 필드는 바꾸지 않는다.

이벤트 매핑은 켜진 시점부터(`LATEST`) 읽는다. 꺼져 있던 동안 쌓인 기록은 구독 후 snapshot이
대신하므로 전달하지 않고, 그 나이로 지연 알람이 켜지지도 않는다.

`KNORIA_ALLOW_ENV_CHANGE=1`과 `KNORIA_REALTIME=0`으로 배포하면 기존 관찰 방식으로
돌아간다. 이전 앱 코드/IAM으로 되돌려도 기존 결과를 그대로 읽는다. 추가된 진행 기록과
데이터 스트림은 그대로 두어도 된다. 앱이 스트림 export를 읽는 동안 데이터 스택에서 스트림을
뺄 수 없으므로, 스트림을 없애려면 앱을 먼저 이전 커밋으로 되돌린다.
임시 연결 테이블이 삭제되어도 작업과 결과는 영향을 받지 않는다.

## 화면 전환 범위

연결 완료: 문서 목록·상세, 일반 질문·에이전트 턴 관찰, 지식 대화, 평가 목록·결과·영향 검토·등록.
지식 버전·번역 완료도 관련 조회를 갱신한다. 글자 스트림이 있는 답변은 그 스트림을 유지한다.

설명 자료 팝업 작업(d6b23a7c) 뒤 연결한 곳:

| 화면 | 다시 읽는 알림 | 꺼짐·복구 중 |
|---|---|---|
| `lib/activity.ts` 프로젝트 전체 분석 | 소스별 `analysis`(관련 ID = 소스) | 실행 중 3초, 평소 20초 |
| `AnalysisProgress.tsx` 최신 분석(`useLatestAnalysis`) | 같은 소스의 `analysis` | 실행 중 3초, 평소 20초 |
| `AnalysisProgress.tsx` 세부 진행(`useAnalysisProgress`) | 해당 run의 `analysis_progress`·`analysis`, 끝난 뒤 `knowledge` | 실행 중 3초 |
| `SourceDetail.tsx` 파일 가져오기(`useSourceRecord`) | 해당 `source` | 가져오는 중 4초 |
| `lib/sources.ts` JSON 준비 | 해당 `upload` | 1초 |
| `SourceContextFields.tsx`·`SourceContextReview.tsx` 설명 자료 초안(`useContextDraft`) | 초안의 `source_context`, 초안이 시작한 run의 `analysis` | 2초·2.5초 |
| `SourceContextPanel.tsx` 설명 자료 요약 | 같은 소스의 `source_context`·`analysis`, `knowledge` | 작업 중 4초 |
| `ContextPreparation.tsx` 문서별 준비 | 각 문서의 `document` | 준비 중 2.5초 |

관련 ID 필터는 클라이언트에서만 적용하고 서버에는 종류만 구독한다. 관련 ID가 없는 알림은
모든 관련 관찰자에게 전달한다(로컬 저장소의 카운터 갱신 등). JSON 준비처럼 React 조회가 아닌
반복은 `useChangeObserver`로 대기 사이에도 같은 구독을 유지한다. 원본 조회는 viewer 권한인데
알림이 전체 데이터 권한인 소스 가져오기, 편집자 권한인 JSON 준비는 구독이 거부되어도
기존 주기로 조회한다.

세부 진행 화면은 기록된 단계만 보인다. 테이블 읽기·해석은 기록된 전체 수에 대한 완료 수,
관계 찾기는 실행한 쿼리 수(전체량이 없으므로 막대는 진행 중 표시만), 검증·적용은 12단계 중 끝난
단계와 진행 중인 단계 이름이다. 예전 run·예전 API처럼 기록이 없으면 run의 테이블 수만 쓰고
고정된 절반을 만들지 않는다. 지식이 후보로 남으면 적용으로 표시하지 않는다.

브라우저에서는 여러 패널의 연결 공유, 새로고침/오프라인 복구 시 같은 작업 ID 유지,
권한 변경 뒤 캐시 정리, 완료 직후 결과 갱신을 확인한다.
로컬 메모리 API에서도 같은 프로토콜을 제공한다. API의 `KNORIA_REALTIME=1`과 웹
`config.json`의 `"realtime": true`가 모두 필요하다.
