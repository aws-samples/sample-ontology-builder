# MCP 인증 구현 검토 안내

작업 브랜치: `feat/mcp-authorization-server`  
작업 공간: `docs/local/mcp-revoke-2026-11-14`  
상태: 6차 이름 회귀·후속 보완 구현·검증 완료. DCR 공개 등록 정책 선택 대기.
커밋·병합·운영 배포하지 않음.

6차 대응표는 [MCP-OAUTH-REVIEW-6-FIXES.md](MCP-OAUTH-REVIEW-6-FIXES.md), 정책은
[MCP-AUTHORIZATION-DESIGN.md](MCP-AUTHORIZATION-DESIGN.md)에 정리했다.
철회 참고 커밋 `12be1ba12`가 main `f1171154c`에 병합된 기존 이력은 유지하며,
사용자 결정대로 중간 철회 릴리스를 배포하지 않았다.

## 이번 변경

- Q 꼬리 규칙과 결합 문자를 제거한 형태를 함께 검사한다. `Knọria`, `Knǫria`,
  `Amazọn Quick`, 복합 표기 `Amazọn Ọuick`과 `Amazon Ꝍuick`을 거부한다.
- report/off 설정에는 요청이 없어도 경고하는 `OriginVerificationDisabled` 경보를 추가했다.
  기존 SNS 토픽을 사용하고 enforce 배포로 정상값으로 바뀐다.
- 미검증 원점 요청의 viewer 헤더를 제거하고 공유 지문을 사용한다. 위조한 IPv4/IPv6를
  바꿔도 같은 호출 제한을 적용하며 검증된 요청의 실제 주소는 유지한다.
- 분산된 실제 IP의 정상 DCR 등록 제약은 별개다. 공개 등록 유지와 관리자 승인제 선택을
  사용자에게 요청했다. 선택 전에는 현재 공개 DCR과 예산을 유지하며 해결 완료로 표시하지 않는다.

| 이번 검사           | 결과                      |
| ------------------- | ------------------------- |
| 이름·원점 집중 검사 | 102 통과                  |
| MCP 전체·호출 제한  | 359 통과 (집중 검사 포함) |
| 인프라              | 140 통과                  |
| lint                | 통과                      |

로그: `docs/local/review/mcp-oauth-fixes-6/`. 이번에는 변경 영역만 검사했다.
전체 Python 4,582개·브라우저 15개는 6차 검토자가 확인한 이전 소스 결과이며 다시 실행하지 않았다.
실제 AWS 경보 발송·secret 회전·리소스 생성도 하지 않았다.

## 앞선 5차 변경

- `/authorize`가 HttpOnly 쿠키를 발급하고 서버의 흐름 기록에 digest를 고정한다. 로그인·취소
  POST는 이 쿠키와 폼 nonce를 모두 요구한다. 유출된 동의 URL을 다른 브라우저에서 열어도
  먼저 로그인하거나 취소하지 못한다. 미리보기 GET은 원래 폼을 무효화하지 않는다.
- 쿠키 이름은 8개 고정 슬롯으로 제한한다. 병렬 요청·연속 탐색에도 8개를 넘지 않으며,
  경로는 `/oauth/mcp`다. 슬롯 경합은 재시작이 필요할 수 있지만 다른 계정 연결로 바뀌지 않는다.
- MCP·인가 Lambda의 origin secret 원문도 digest로 바꾸고 세 수신 Lambda를 같은 버전에
  묶었다. 인가의 회전 report 모드를 추가했다. 지정 버전이 없으면 명확히 배포를 실패시키며
  다른 버전으로 자동 전환하지 않는다. 버전 보존과 세 함수의 로그 확인을 RUNBOOK에 기록했다.
- 철회 성공 후 lease 해제 실패는 경고와 60초 만료로 처리하며 성공 응답을 유지한다.
  leftovers는 정확한 관리 admission 행만 제외하고 지우지 않는다.
- O 아래 결합 문자와 추가 Q 닮은꼴을 예약 이름 검사에 반영했다. 혼합
  `[TransactionConflict, ThrottlingError]`는 경합으로 재시도하지 않는 것을 검사했다.

## 앞선 4차 변경

- access JWT로 `/revoke`할 때 opaque refresh 길이 제한에서 멈추던 회귀를 수정했다.
  unknown token은 200, 긴 refresh의 `/token` 실패는 JSON `invalid_grant`다.
- client ID의 등록 키 해시를 opaque secret 제한과 분리해 256자 넘는 CIMD ID도 교환·철회한다.
- 관리 API는 API 주 데이터 테이블의 사용자별 단일 실행 lease와 burst 8/분당 30회로 보호한다.
  제한은 429, Lambda throttle/장애는 503이다. 실행 여부가 불명확한 timeout은 60초 lease를 유지한다.
- CIMD는 host와 검증된 문서 URL을 함께 설정한다. 두 기본값은 `[]`다. 임의 경로는 lease를
  차지하지 않으며, 동적 문서 디렉터리를 없애고 캐시와 lease를 TTL로 정리한다.
- Q 닮은꼴, 예약 별칭 오류 안내, Unicode 18.0.0 URL 고정, DCR 만료/삭제 후 연결 동작을 보완했다.
- 다른 브라우저의 미리보기 GET이 기존 시작 폼을 무효화하지 않도록 폼 nonce를 독립시켰다.
- API의 평문 origin secret 환경 변수를 없앴다. 배포용 함수가 digest/VersionId만 반환하고
  CloudFront와 API를 같은 버전에 묶는다. API에 Secrets Manager 읽기 권한을 추가하지 않았다.
- 실제 Cognito 관리형 로그인에서 같은 브라우저의 쿠키를 유지한 재로그인으로 auth_time 갱신을
  확인했다. 생성한 임시 리소스는 전부 삭제했고 부재를 읽기 전용으로 재확인했다.

## 앞선 5차 검사 기록

| 검사                                               | 결과                                                    |
| -------------------------------------------------- | ------------------------------------------------------- |
| `mise run lint`                                    | 통과                                                    |
| Python 전체 (adapters·application·MCP·API·scripts) | 4,581 통과                                              |
| 주요 회귀                                          | 최종 변경 관련 364 통과                                 |
| 인프라                                             | 139 통과; 세 함수의 digest/동일 버전/report 설정 포함   |
| Chromium MCP E2E                                   | 15 통과; URL 복사 공격·8개 쿠키 한도 포함               |
| 실제 Cognito (4차 근거 유지)                       | 기존 쿠키 5개 유지 후 auth_time이 47초 새 값으로 변경됨 |
| AWS 리소스                                         | 이번 생성·변경 없음; 4차 임시 리소스 정리 근거 유지     |

전체 검사 시작 후 고정 쿠키 슬롯 보완이 들어갔다. 마지막 동작 소스는 관련 364개와 Chromium
15개를 다시 실행해 확인했다. 중복 검사 개수를 합산하지 않는다.
이번 로그는 `docs/local/review/mcp-oauth-fixes-5/`의 `python-broad.log`, `python-affected.log`,
`lint.log`, `infra.log`, `browser.log`에 보관한다. 실제 Cognito와 정리 근거는
`docs/local/review/mcp-oauth-fixes-4/`의 `cognito-result.json`, `cleanup-readback.json`에 있다.
웹 UI 단위 1,385개 통과와 실제 외부 CLI 연결은 앞선 라운드의 결과다.

## 앞선 라운드의 실제 외부 클라이언트

빈 CIMD 목록의 로컬 HTTPS 서버에 설치된 실제 **Codex CLI 0.169.0**과 **Claude Code 2.1.325**를
연결했다. 두 앱 모두 DCR 등록(201), 실제 Chromium 로그인·현재 프로젝트 선택·동의, 코드/PKCE
교환(200), CLI 성공 종료를 확인했다. 테스트 자격증명은 로그아웃으로 정리했고 기존 사용자 설정
파일은 변경하지 않았다. 근거는 `docs/local/review/mcp-oauth-fixes-3/`의 `codex-dcr.json`, `claude-dcr.json`과 재현 스크립트다.

앞선 CLI 시험의 상위 Cognito 계정은 로컬 가짜 계정이다. 4차 라운드에서 별도로 실제 Cognito의
관리형 로그인과 서명된 ID 토큰을 검사했다. 상세 수치와 DNS 처리 방법은 4차 대응표에 있다.
운영 Cognito/프로젝트에 연결하거나 실제 외부 GUI 앱 전체와 도구 호출을 검증한 결과는 아니다.
Codex 0.146.0은 서버의 `iss` 응답을 콜백에서 없다고 판단했다. 이 구버전의 호환성을 보장하지 않는다.

## 남는 제한과 운영 전환

여러 IPv4 또는 /48에서 유효한 등록을 보내 전역 DCR 예산을 소진할 수 있다(C).
새 등록만 영향을 받으며 기존 연결의 갱신·철회는 독립적임을 회귀 검사했다.
CIMD 전용 앱이 자동으로 DCR로 전환한다고 보장하지 않는다. 그런 앱은 문서 URL과 host를
확인한 뒤 두 목록에 함께 추가한다. 목록을 닫아도 기존 연결은 유지하며, 차단하려면 연결을 철회한다.

이전 라운드에서 실제 arm64 Lambda 자식 프로세스, CloudFront viewer 헤더 덮어쓰기,
Cognito Disable/Enable/Delete 이벤트와 revision을 검증했고 임시 리소스는 모두 삭제했다.
4차 라운드에서는 실제 Cognito 검증용 임시 리소스를 생성·삭제했다. 5차에는 AWS 리소스를 만들거나
운영을 변경하지 않았다. 이전 근거는
`docs/local/review/mcp-oauth-fixes-2/`에 있다.

독립 재검토 후 실제 security/data diff와 배포 guard를 거친다.
maintenance → Data → App → 새 토큰·철회 검사/비활성 참고 기록 이관 → maintenance 해제 순서다.
CloudFormation 실패/롤백 때 옛 client·토큰이 살아날 수 있으므로 검증 전에는 점검 모드를 해제하지 않는다.
