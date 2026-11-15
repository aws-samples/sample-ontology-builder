# MCP OAuth 4차 검토 수정 기록

현재 구현은 [5차 수정](MCP-OAUTH-REVIEW-5-FIXES.md)을 함께 따른다. 아래는 4차 기록이다.

대상: `feat/mcp-authorization-server`, `docs/local/mcp-revoke-2026-11-14`의 커밋 전 상태.
`REVIEW-4.md`의 회귀와 후속 항목을 반영했다. 운영 병합·배포는 하지 않았다.

## 철회·프로토콜

- 고정 문서 조회에서 opaque token의 `InvalidGrant`를 처리한 뒤 JWT 검증으로 넘어간다.
  access token으로 `/revoke`하면 200이며 연결이 철회된다. 모르는 긴 token도 유효한 public
  client의 revocation 요청이면 같은 200이다. 긴 refresh 값의 `/token` 요청은 JSON `invalid_grant`다.
- 등록 키는 client ID의 SHA-256으로 계산한다. opaque secret의 256자 제한을 client ID에 적용하지
  않는다. 256자 넘는 CIMD ID로 코드 교환 및 고정 문서 기반 access token 철회를 검사했다.
- DCR 등록이 만료되거나 TTL로 삭제돼도 기존 연결은 고정 문서를 사용한다. 유효한 교환 때
  만료된 등록 행이 아직 있으면 30일로 연장한다. 행이 삭제됐으면 다시 만들지 않는다.
  이후 새 인가는 재등록이 필요할 수 있으며, 등록 삭제는 연결 철회의 대체 수단이 아니다.

## 관리 API

- API의 **주 데이터 테이블**에서 사용자별 단일 실행 lease를 조건부로 확보한 뒤 관리 Lambda를
  호출한다. 인증 테이블에는 접근하지 않는다. 서로 다른 API 인스턴스도 같은 사용자의 두 번째
  호출을 429로 거절한다. 기본 burst 8회·분당 30회이며 다른 사용자는 독립적이다.
- lease는 API의 최대 실행과 관리 Lambda의 실행/초기화 여유를 포함해 60초다. 정상 응답 및
  완료된 오류는 즉시 해제한다. Lambda throttle처럼 실행되지 않은 실패도 해제한다. 실행 여부가
  불명확한 timeout은 lease를 유지한다. lease 해제는 nonce를 검사해 다른 실행의 lease를 지우지 않는다.
- Lambda throttle·장애는 503과 `Retry-After`로 반환한다. 동시 호출/빈도 제한은 429다.
  provider 오류 내용은 사용자에게 반환하지 않는다. 관리 함수의 동시성 2와 GetItem/PutItem 권한은 유지한다.

## CIMD를 열 때의 보호

기본값은 계속 빈 목록이다. host만 열어 모든 경로를 받는 대신, 검증한 **정확한 문서 URL**도
`KNORIA_MCP_CIMD_DOCUMENTS`에 지정해야 한다. 두 목록을 모두 검사한 뒤 메타데이터 저장소와
네트워크를 사용한다. 확인하지 않은 경로는 lease나 fetch 예산을 소모하지 않는다.

```sh
KNORIA_MCP_CIMD_HOSTS='["agent.example"]'
KNORIA_MCP_CIMD_DOCUMENTS='["https://agent.example/oauth/client.json"]'
```

위 주소는 형식 예시이며 허용할 실제 앱을 뜻하지 않는다. 호스트당 검증된 URL은 최대 16개다.
16개를 동적으로 쌓는 디렉터리를 없앴고, 운영 설정이 URL 집합을 결정한다. 캐시는 300초 fresh와
추가 300초 stale 후 TTL 정리 대상으로 남는다. host lease 행도 짧은 TTL을 가진다. 설정에서
URL을 교체해도 예전 디렉터리 용량에 막히지 않는다. 기존 연결의 고정 문서는 별도 유지된다.

## 이름·브라우저·실패 검사

- Q 닮은꼴 집합을 예약 브랜드 정규화에 추가했다. `Ǫ/ǫ`, `Ꝗ/ꝗ`, `Ɋ/ɋ`, 결합 문자 표기와
  small caps 조합을 처리한다. 일반 O를 Q로 바꾸지는 않는다.
- 예약 이름 거절은 별도 `invalid_client_metadata` 설명으로 서버 별칭 변경을 안내한다.
  Codex의 `knoria` 별칭은 바꾸지 않았다. Claude는 기존 `project-knowledge` 별칭을 유지한다.
- Unicode confusables는 `Public/18.0.0/security/confusables.txt`로 고정했다. 기존 원본 SHA-256과
  일치함을 실제 다운로드로 확인했다. 배포 파일 해시와 오프라인 재현성 검사는 유지한다.
- 로그인 전 GET은 각각 독립된 시작 폼을 만든다. 다른 브라우저/미리보기가 같은 URL을 읽어도
  먼저 표시한 폼의 nonce·CSRF를 바꾸지 않는다. 첫 명시적 POST가 흐름을 원자적으로 차지하고
  private 세션으로 교체한다. GET에서 쿠키를 발급하지 않는 정책은 유지한다.
- DynamoDB throttle·ValidationError·AccessDenied와 혼합 취소 사유가 경합으로 처리되지 않고
  실패하는 검사를 추가했다.

## API의 origin secret

API 환경의 `KNORIA_ORIGIN_SECRET`을 제거했다. 배포 전용 함수가 OriginVerify의 지정 버전을 읽고
**SHA-256 digest와 VersionId만** CloudFormation에 반환한다. API는 `KNORIA_ORIGIN_DIGEST`만
받아 헤더의 해시를 상수 시간으로 비교한다. CloudFront는 같은 VersionId의 원문을 사용한다.
API에 Secrets Manager 읽기 권한을 추가하지 않았다.

App 스택에는 배포용 digest 함수와 custom-resource provider가 추가된다. 배포 함수는
OriginVerify 한 개의 GetSecretValue만 가지며, delete 이벤트는 비밀을 읽지 않는다.
회전은 기존처럼 명시적인 `KNORIA_ORIGIN_SECRET_VERSION` 변경으로 수행한다. 새 함수를 실제
운영에 배포했다는 뜻은 아니며, 코드·반환 데이터·IAM·버전 결합을 단위/합성 검사했다.

## 실제 Cognito 확인

임시 Essentials 풀의 관리형 로그인 v2, confidential app, 코드+PKCE, 실제 테스트 계정으로
검사했다. 같은 Chromium context에서 로그아웃/쿠키 삭제 없이 35초를 기다린 뒤 다시
`prompt=login`으로 로그인했다. `CognitoIdentity`가 두 실제 ID 토큰의 서명·issuer·audience·nonce·
`auth_time`을 검증했다.

| 항목                     | 첫 로그인  | 두 번째 로그인 |
| ------------------------ | ---------- | -------------- |
| 시작 시각(epoch)         | 1794720372 | 1794720413     |
| auth_time                | 1794720378 | 1794720425     |
| 로그인 직전 Cognito 쿠키 | 0          | 5              |

두 번째 `auth_time`은 이전보다 47초 새롭고, 새 로그인 시작보다 12초 뒤다. 재인증이 갱신됨을
확인했으며 운영 풀/사용자의 설정은 변경하지 않았다.

새 도메인의 공개 DNS는 정상인데 로컬 resolver가 NXDOMAIN을 유지하는 문제가 있었다.
해당 **시험 프로세스만** 공개 DNS의 임시 도메인 주소로 고정했다. TLS 호스트 검증은 유지했고
시스템 DNS는 바꾸지 않았다. 콜백 URL은 시험 클라이언트가 수신해 실제 Cognito 코드 교환에 사용했다.
폼 준비·브라우저 수신 harness를 보완하는 과정의 실패도 기록했다.

성공/실패 실행에서 만든 7개 임시 풀과 각각의 client·branding·domain을 모두 삭제했고,
풀·도메인 부재를 읽기 전용으로 다시 확인했다. 근거는
`docs/local/review/mcp-oauth-fixes-4/cognito-result.json`, `cleanup-readback.json`과 재현 스크립트다.

## 검증과 남는 제한

최종 게이트는 [구현 검토 안내](MCP-AUTHORIZATION-IMPLEMENTATION.md)에 기록한다.
여러 IP에서 유효한 DCR 등록을 보내 전역 등록 예산을 소진하는 제한(C)은 기존에 문서화한
공개 등록의 잔여 제약이다. 새 등록만 영향을 받으며 기존 연결의 갱신·철회에는 영향이 없다.
공개 등록 정책과 전역 자원 한도는 유지했다.
