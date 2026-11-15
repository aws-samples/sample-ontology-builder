# MCP OAuth 5차 검토 수정

대상: `feat/mcp-authorization-server`, `docs/local/mcp-revoke-2026-11-14`의 커밋 전 상태.
회귀와 낮음 항목을 보완했다. 병합·운영 배포와 실제 secret 회전은 하지 않았다.

## 유출된 동의 흐름 URL의 다른 브라우저 사용 차단

`/authorize`가 만든 흐름은 302 응답에서 발급한 HttpOnly 브라우저 쿠키의 digest에 묶인다.
로그인 전 GET은 계속 독립된 폼 nonce를 제공하므로 링크 미리보기가 원래 폼을 깨뜨리지 않는다.
하지만 로그인·취소 POST는 원래 `/authorize` 브라우저 쿠키도 검사한다. 폼 nonce나 URL만으로는
다른 브라우저가 먼저 로그인하거나 취소할 수 없다. 로그인과 Cognito callback 때 세션을 교체한다.

쿠키는 Secure/HttpOnly/SameSite=Lax, `Path=/oauth/mcp`, 10분 수명이다. 동시 요청에도 헤더가
무한히 커지지 않도록 이름을 8개 고정 슬롯으로 제한했다. 빈 슬롯을 먼저 쓰고, 모두 사용 중이면
오래된 슬롯을 교체한다. 슬롯 번호가 같아도 흐름마다 다른 난수의 digest를 검증하므로 다른 흐름의
쿠키로 로그인할 수 없다. 경쟁하거나 덮어써진 흐름은 재시작이 필요할 수 있다. 이는 로그인 실패로
닫히며 다른 계정의 승인으로 바뀌지 않는다. `/api/*`에는 이 쿠키가 전달되지 않는다.

검사는 다음을 포함한다.

- URL을 받은 다른 브라우저의 로그인·취소 거부와 원래 브라우저의 코드 교환 성공.
- 위조한 쿠키 및 폼 nonce만으로는 진행할 수 없음; 브라우저 바인딩 값은 HTML에 노출하지 않음.
- 같은 쿠키 snapshot을 가진 동시 응답도 8개 이름만 생성함.
- 실제 Chromium에서 URL 복사 공격, 두 탭, 연속 인가 탐색, 쿠키 경로·삭제 확인.

보호 대상은 이미 발급된 동의 흐름 URL이다. 원래 인가 요청 자체를 다른 사람에게 전달하거나
브라우저 쿠키까지 유출한 경우를 모두 막는다고 주장하지 않는다.

## 모든 원점 수신 Lambda의 digest 검증

API에 적용했던 SHA-256 digest 방식을 MCP 리소스 Lambda와 인가 Lambda에도 적용했다.
세 함수의 환경에는 평문 `KNORIA_ORIGIN_SECRET`이 없고 같은 `KNORIA_ORIGIN_DIGEST`가 들어간다.
CloudFront만 지정한 VersionId의 원문을 헤더로 보낸다. 배포용 digest 함수의 기존 Secret 한 개
읽기 권한을 재사용하며 런타임 IAM 권한을 추가하지 않는다.

인가 Lambda도 `KNORIA_ORIGIN_CHECK=report`를 지원하고, App 설정이 세 수신 함수에 전달된다.
회전 시 report 창에는 원점 불일치를 기록하고 요청을 처리한다. 이는 원점 차단만 일시 중단하는
것이며 OAuth, JWT, CSRF, 프로젝트 권한 검사는 유지한다. 짧은 회전 창과 maintenance 절차,
로그 확인 후 enforce 복귀를 RUNBOOK에 명시했다.

고정된 secret 버전이 없으면 배포는 명확한 오류로 실패한다. AWSCURRENT로 자동 전환하지 않는다.
운영자는 배포가 참조하는 버전의 staging label을 유지하고, 명시적인 회전 절차로 버전을 바꾼다.
이 동작은 mock/합성 검사했으며 이번에 실제 운영 버전을 삭제하거나 회전하지 않았다.

## 낮음 항목

- 완료된 철회의 lease 해제 쓰기가 실패해도 결과를 503으로 바꾸지 않는다. 경고를 남기고 기존
  lease의 60초 만료로 복구한다. 새 작업의 admission 실패는 계속 503으로 닫힌다.
- leftovers는 정확한 `MCP_MANAGEMENT#<SHA-256>`/`ADMISSION` 행을 전역 API 제어 기록으로
  제외한다. 행을 지우지 않으며 다른 형식의 알 수 없는 기록은 계속 ambiguous로 남긴다.
- O 아래에 붙는 결합 문자가 Q처럼 보이는 경우와 `Ꝙ`, `℺`를 예약 브랜드 검사에 포함했다.
  결합 문자 cluster를 처리하고 일반 O는 그대로 둔다. small caps·분해/조합 표기도 검사한다.
- `[TransactionConflict, ThrottlingError]`는 경합 재시도로 바꾸지 않고 예외로 처리함을 검사했다.

문서화한 분산 DCR 등록 예산의 잔여 제약(C)은 유지한다. 최종 검사와 로그는
[MCP-AUTHORIZATION-IMPLEMENTATION.md](MCP-AUTHORIZATION-IMPLEMENTATION.md)에 기록한다.
4차의 실제 Cognito auth_time·임시 리소스 정리 근거도 유지하며 이번에는 AWS 리소스를 만들지 않았다.
