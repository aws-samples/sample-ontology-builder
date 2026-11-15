# MCP OAuth 1–3차 재검토 수정 기록

현재 4차 수정은 [MCP-OAUTH-REVIEW-4-FIXES.md](MCP-OAUTH-REVIEW-4-FIXES.md)를 따른다.
아래는 앞선 라운드의 기록이다.

대상: `feat/mcp-authorization-server`, `docs/local/mcp-revoke-2026-11-14`.
`mcp-oauth-2026-11-15/REVIEW.md`, `REVIEW-2.md`, `REVIEW-3.md`, 그리고 후속 항목도 이번에 모두 처리하라는
사용자 지시를 반영했다. 이 작업에서 운영 병합·배포는 하지 않았다.

## A. 메타데이터 가용성 (3차 검토 R1–R4)

- 기본 `KNORIA_MCP_CIMD_HOSTS=[]`. 검증한 정확한 host를 운영자가 추가한 경우에만 CIMD를 연다.
  목록 밖 URL은 메타데이터 저장소·DNS·HTTP 조회 전에 거부한다. discovery는 기본 CIMD=false와 DCR endpoint를
  제공한다. Quick 사전 등록은 그대로다. CIMD 전용 앱의 자동 DCR 전환은 보장하지 않는다.
- 공격자가 임의 URL로 쓰던 전역 FIFO·디렉터리·fetch permit·일일 문서 예산을 제거했다.
  승인한 host마다 fetch 1개와 성공 문서 최대 16개를 둔다. cold 경합은 기다리지 않고 503이다.
  기존 문서는 300초 fresh + 최대 300초 stale이고, 실패는 정확한 URL별 60초다.
- 동의한 client 문서를 연결에 고정한다. 코드 교환·갱신·철회는 공유 캐시나 외부 조회에 의존하지
  않는다. 캐시 삭제·host 목록 폐쇄 후에도 기존 연결은 동작하며, 접근 차단은 연결 철회로 한다.
- 승인한 host에도 IP(/64)·/48 시도 제한, DNS/TLS/SSRF/크기 검사, 전체 2초 자식 프로세스 마감과
  회수를 적용한다. 운영자는 host에 임의 사용자 문서 호스팅 경로가 없는지도 검증해야 한다.
- 목록·철회를 예약 동시성 2개의 별도 관리 Lambda로 분리했다. 공개 인가 Lambda가 포화돼도
  그 함수의 대기가 관리 동시성을 소비하지 않는다. API는 관리 함수만 invoke할 수 있다.

회귀 검사는 기본 빈 목록의 무 IO 거절, host 경계, 동일 host 실패 격리, host 간 fetch 격리,
대기 없는 cold 503, 기존 문서 비축출, 캐시 삭제와 host 폐쇄 후 실제 코드·갱신·철회를 포함한다.

## B. 앱 이름과 연결 목록

Unicode Cf를 포함한 제어/서식 문자를 거부한다. Unicode Scripts와 UTS #39 confusables 데이터로
관련 없는 문자 체계 혼합 및 예약 이름의 skeleton을 검사한다. RLO, zero-width, 키릴/그리스 혼합,
`Kn0ria`, `KNORlA`, `Knor1a`, small caps, Lisu 변형을 거부한다. NFD 뒤 confusables를 먼저
적용하고 그 뒤 casefold한다. 대소문자 조합과 한국어·일본어 음역 브랜드도 예약한다.
Default-ignorable과 filler(U+3164/U+115F/U+1160/U+2800) 이름도 거부한다.
일본어/한국어 고유 조합은 허용한다.

`client_source`는 서버가 사전 등록 ID와 실제 등록 방식에서 결정해 연결에 저장한다. 로그인·동의·
계정 연결 목록에서 외부 앱에 ‘확인되지 않은 앱’을 표시하고 이름을 bidi isolate로 렌더한다.
Unicode 데이터 버전·출처·원본/출력 해시는 `knoria_mcp/unicode_data/manifest.json`, 설명은
같은 폴더 README와 라이선스에 있다. `scripts/generate_oauth_unicode.py`가 원본 해시와
출력 재현성을 확인하며, 런타임도 배포된 데이터 해시를 확인한다.

## 후속 항목도 반영

| 항목                  | 최종 동작 / 검사                                                                                                                              |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| 역할 표기 오타        | `docs/aws-calls.txt`를 공백 구분으로 수정. `test_aws_calls.py`를 전체 검사에 포함                                                             |
| IPv6 /48 상한         | 검증된 DCR 등록에 /48당 하루 100회·burst 10. /64가 달라도 한 예산. 잘못된 등록은 상위/전역 성공 예산을 소모하지 않음                          |
| TransactionConflict   | 짧은 제한 지연 후 상태를 다시 읽음. 토큰 경합의 승자 소비를 확인해 재사용 처리. timeout/throttle/권한 실패는 닫음                             |
| 여러 브라우저 흐름    | GET에서는 쿠키 없음. POST부터 /oauth/mcp Secure/HttpOnly 쿠키, 최대 8개, 완료 시 삭제. 두 탭이 각각 로그인·동의를 완료하는 HTTP/Chromium 검사 |
| 로그인 실패·뒤로 가기 | 검증된 state/cookie의 callback으로 안전한 OAuth error와 원래 state/iss 반환. 재시도 시 옛 upstream state 거절                                 |
| 60초 뒤 code 재사용   | 원래 만료 후에도 기록이 남아 있으면 PKCE·redirect·client·resource 확인 뒤 철회. SDK 만료 검사 앞에서 우회하지 않도록 연결                     |
| callback 표기         | hostname의 끝 점과 빈 fragment(`#`)도 거부. localhost 로컬 앱 경고 유지                                                                       |
| 키 정책               | 인가 역할 이외의 `kms:Sign`을 키 정책에서 명시적 Deny. MCP 리소스는 GetPublicKey만 허용                                                       |
| 웹 API 권한           | 인증 테이블 직접 접근 제거. 별도 관리 Lambda의 목록/철회 명령만 호출하며 생성·확대·재활성화 명령 없음                                         |
| DCR 수명              | 유효한 코드/refresh 교환에서만 남은 수명이 7일 미만이면 30일로 갱신. 30일 이상 사용되지 않은 등록만 만료                                      |
| 명시적 로그인         | Cognito 인가에 `prompt=login`. callback에서 auth_time·subject·상태·수정 revision을 확인                                                       |
| 실제 계정 이벤트      | CloudTrail username이 가려지는 것을 실제 확인. 이 경우 전체 owner 상태 재조정. 빠른 disable→enable도 계정 revision으로 감지                   |
| 늦은 상태 응답        | 오래된 revision으로 최근 로그인 상태를 되돌리거나 새 연결을 철회하지 않음. revision/epoch/감사를 원자적으로 처리                              |
| `/revoke` 정책        | 만료/사용된 refresh도 같은 등록 client_id이면 철회. 다른 client_id·모르는 token은 같은 200 응답이며 연결 변경 없음                            |
| CloudFormation 롤백   | 성공 후 cleanup에서 옛 client 삭제. 실패/롤백으로 옛 앱·토큰이 살아날 수 있으므로 전환 내내 maintenance 유지                                  |

## 3차 검토의 추가 보완

- 잘못된 DCR/CIMD authorize 요청은 외부 302 대신 Knoria 오류 화면이다.
- API의 미사용 인증 테이블 환경 변수와 직접 DynamoDB 대체 경로를 제거했다. 관리 Lambda는
  HTTP 이벤트·추가 필드를 거부하며, API는 공개 인가 Lambda를 호출할 권한이 없다.
- 이벤트 전체 재조정과 정기 재조정의 checkpoint를 분리했다. 서로 진행 위치를 덮어쓰지 않는다.
- 동시 갱신/응답 유실 후 재시도는 승자가 받은 새 토큰까지 철회하고 재로그인을 요구함을 명시했다.
- disable 이벤트 누락 시 약 15분(상태 5분 + access 10분, 시계 오차 별도) 접근 가능함을 명시했다.
- 유효한 DCR 등록을 여러 IPv4 또는 /48에서 보내 전역 예산을 소진하는 잔여 제한(C)은 남는다.
  새 등록만 영향을 받으며 기존 연결의 갱신·철회는 등록 예산에 의존하지 않는다.

## 실제 외부 클라이언트

빈 CIMD 목록의 로컬 HTTPS 인가 서버에 설치된 실제 Codex CLI 0.169.0으로 DCR 등록(201),
브라우저 로그인·프로젝트 선택·동의, 코드/PKCE 교환(200)을 완료했다. 기존 사용자 설정은
변경하지 않았고 테스트 인증을 로그아웃으로 정리했다. 상위 Cognito는 로컬 가짜 계정이며,
실제 운영 Cognito/프로젝트에 연결한 결과가 아니다.

Codex 0.146.0은 서버가 `iss`를 포함해 보내도 콜백에서 없다고 판단했다. 구버전 호환성을
보장하지 않는다. 현재 설치 버전으로 시험한 결과와 구분한다.

Claude Code는 등록 이름에 서버 별칭을 붙이므로 `knoria` 별칭은 예약 브랜드 검사에 걸린다.
검사를 완화하지 않고 웹 복사 명령과 문서의 Claude 별칭을 `project-knowledge`로 바꿨다.
설치된 Claude Code 2.1.325로 DCR 등록(201), 실제 루프백 callback, 토큰 교환(200),
CLI 성공 종료와 로그아웃까지 확인했다. 기존 사용자 설정은 그대로다.
실제 HTTP 시험 중 오류 화면 CSP 헤더 끝 공백도 발견해 제거했고, 오류 페이지 브라우저 검사를 추가했다.

## 이전 수정 라운드의 실제 AWS 확인

이전 라운드에서 별도 UUID 이름의 임시 리소스로 확인했고 모두 삭제했다. 이번 3차 수정은
새 AWS 리소스나 운영 변경 없이 로컬 검증으로 진행했다.

- arm64 Python 3.14 `/var/task`: 자식 import 0.34~0.40초, 실제 HTTPS metadata fetch 0.40~0.80초.
- CloudFront: viewer가 보낸 가짜 `CloudFront-Viewer-Address`가 실제 viewer 값으로 덮어써짐.
- 실제 임시 Cognito 풀의 Disable/Enable/Delete CloudTrail 이벤트를 받아 재조정함. username은
  실제로 가려져 있었으므로 직접 이름 조회가 아닌 재조정 경로를 검사한 결과다.
- 추가 임시 풀에서 빠른 disable→enable이 수정 revision을 바꾸는지 확인하고, 이전 연결 거절과
  늦은 이전 상태가 새 연결에 영향을 주지 않는 것을 실제 Cognito 상태로 검사함.

근거: `docs/local/review/mcp-oauth-fixes-2/aws-report.json`, `Admin*.json`,
`account-revision.json`, `revision-reconciliation.json`. 첫 정리 중 IAM 연결 오류가 있었고,
`cleanup_aws.py`로 남은 리소스를 재확인·삭제했다. 두 사용자 풀을 포함해 남은 테스트 리소스는 없다.

## 검증 범위

최종 게이트와 로그 위치는 [MCP-AUTHORIZATION-IMPLEMENTATION.md](MCP-AUTHORIZATION-IMPLEMENTATION.md)에
기록한다. 이 결과는 검토 지적의 수정·검증 결과다. 운영 전환은 유지보수 창과 실제 change set/data
가드를 거치는 별도 릴리스 절차이며, 실제 외부 GUI 앱 전체를 운영 계정으로 연결한 결과로 과장하지 않는다.
