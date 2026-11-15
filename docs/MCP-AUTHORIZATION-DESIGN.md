# MCP 인증 전환 설계

상태: 사용자 승인 후 6차 검토 수정, 2026-11-15. 설계 작성 당시(2026-11-14)의 운영 기준은
`a20a51550`, 참고 검토 기준은 `feat/mcp-connection-revoke`의 `12be1ba12`였다.
현재 구현은 `feat/mcp-authorization-server`의 커밋 전 상태이며 운영 배포하지 않았다.
이 문서의 설계 승인과 실제 운영 배포 결과는 구분해 기록한다.

**사용자가 확정한 전환 조건:** 기존 외부 앱은 한 번 다시 로그인한다. 전환 이후
Cognito 토큰과 Knoria 토큰을 모두 받는 호환 경로를 남기지 않는다.

## 1. 결정과 검토 결과

Cognito는 사람의 로그인·MFA·계정 관리를 담당한다. Knoria는 외부 MCP 앱의
인가 요청, 프로젝트 동의, 연결, 토큰 발급·갱신·철회를 담당한다.
외부 앱 등록은 Knoria 레코드이며 Cognito 앱 클라이언트를 만들지 않는다.

MCP의 상위 로그인용 Cognito 클라이언트는 하나를 공유한다. **기존 웹 로그인
클라이언트까지 하나로 합친다는 뜻은 아니다.** 웹 앱의 인증과 토큰 검증은 유지한다.
MCP 리소스 서버는 Cognito 토큰을 직접 받지 않고 Knoria 전용 access token만 받는다.

| 현재 코드에서 확인한 사실                                                | 새 구조의 결정                                                                                                        |
| ------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------- |
| 소유자 + 프로젝트 집합을 OAuth `client_id`로 묶고 같은 집합을 재사용한다 | 외부 앱의 `oauth_client_id`와 사용자 연결의 `connection_id`를 분리한다. 같은 범위라도 앱·연결마다 독립적으로 철회한다 |
| 전체 프로젝트는 공용 Cognito 클라이언트로 연결하며 개별 연결 기록이 없다 | 전체 프로젝트도 소유자가 있는 개별 연결 기록을 만든다                                                                 |
| 철회는 grant 삭제를 먼저 하고 Cognito 클라이언트를 나중에 삭제한다       | 요청별 연결 상태 조회 원칙을 유지한다. 철회에 Cognito API는 사용하지 않는다                                           |
| 목록·철회 API도 현재 프로젝트 VIEWER 권한이 필요하다                     | 계정 단위 `/me/mcp-connections`를 사용한다. 마지막 프로젝트 권한을 잃어도 자기 연결은 철회할 수 있다                  |
| grant의 키·화면 식별자가 모두 Cognito `client_id`이다                    | 데이터의 소유자·범위와 UI 구조는 재사용하되 스키마·API 식별자는 마이그레이션한다. 그대로 붙여 쓰지는 않는다           |
| API 역할에 Cognito 생성·조회·삭제·브랜딩 권한이 있다                     | 전환 배포에서 이 권한과 생성 경로를 제거한다. 사후 정리는 별도 운영자 작업이다                                        |

현재 방식의 클라이언트 생성·관리 API 의존성을 없애는 방향은 타당하다. AWS 문서의
사용자 풀당 앱 클라이언트 기본 한도는 1,000개이며, 증가 가능 여부와 별개로 사용자 연결을
Cognito 제어 영역 리소스로 표현하지 않는 것이 이번 변경의 목적이다. [S3]
현재 생성 코드가 연결마다 관리형 로그인 브랜딩도 만드는 점도 확인했다. AWS 문서에는
풀당 브랜딩 스타일 한도 20개가 별도로 기재되어 있다. 실제 운영 사용량은 이번에
조회하지 않았으므로 남은 용량은 단정하지 않지만, 앱 클라이언트 1,000개만을 기준으로
현 방식의 여유를 판단해서는 안 된다. [S3]

후속 확인: 사용자가 운영 풀의 기존 브랜딩 2개를 확인했다. 다른 소비가 없으면 추가
18개가 상한이며 19번째 추가부터 거절된다. 2026-11-14 운영 풀에 고유 이름의 테스트
클라이언트·브랜딩 하나를 만들고 클라이언트를 삭제한 뒤, 브랜딩 ID 조회도
ResourceNotFound가 되는 것을 확인했다. 테스트 리소스를 정리했으며 결과는
`/tmp/knoria-branding-revoke-probe.json`에 기록했다. 실제 사용자의 연결은 변경하지 않았다.

## 2. 구성과 신뢰 경계

```mermaid
sequenceDiagram
    participant App as 외부 MCP 앱
    participant MCP as MCP 리소스 서버
    participant AS as Knoria 인가 서버
    participant User as 사용자 브라우저
    participant IdP as Cognito
    participant Store as 연결·인가 저장소
    participant KMS as 서명 키
    App->>MCP: 인증 없는 MCP 요청
    MCP-->>App: 401 + protected-resource metadata
    App->>AS: 인가 서버 metadata 조회
    AS-->>App: 기본 DCR endpoint (CIMD 허용 목록은 비어 있음)
    App->>AS: 처음 연결할 때 public 앱 DCR 등록
    AS-->>App: client_id (사용자 권한 없음)
    App->>AS: authorize + client_id + PKCE + resource
    AS->>User: 요청한 앱·callback 표시
    User->>AS: 이 앱에 연결하기 위해 로그인
    User->>IdP: 기존 Cognito 로그인·MFA
    IdP-->>AS: 별도의 상위 로그인 인가 코드
    AS->>IdP: 코드 교환, ID 토큰 검증
    AS->>User: 앱 식별 + 프로젝트 범위 + 허용/취소
    User->>AS: 범위 동의
    AS->>Store: 연결 및 일회용 인가 코드 저장
    AS-->>App: 등록된 redirect_uri로 외부 앱용 코드
    App->>AS: code + verifier + resource
    AS->>Store: 코드·연결·owner 상태 읽기
    AS->>KMS: access token 서명
    AS->>Store: 코드 소비 및 refresh 계열 생성(원자적, 경합 시 서명 결과 폐기)
    AS-->>App: Knoria access token + refresh token
    App->>MCP: Knoria access token
    MCP->>Store: 연결·계정 상태 확인
    MCP->>MCP: 기존 프로젝트·데이터 권한 검사 후 처리
```

독립된 `McpAuthorization` Lambda와 역할을 둔다. 기존 MCP Lambda는 검증과 리소스
처리만 한다. 인증 관련 레코드는 전용 DynamoDB 테이블에 저장하고 PITR·암호화·TTL을
설정한다. 기존 프로젝트 멤버십은 기존 저장소를 조회한다. 인가 서버에는 해당 조회에
필요한 읽기만 부여하며 질문 실행·고객 데이터 읽기·모델 호출 권한은 주지 않는다.

기존 MCP Python SDK의 `OAuthAuthorizationServerProvider`와 authorize/token/revoke
라우터를 재사용한다. 설치된 SDK의 인터페이스를 확인했으며, 구현 시 잠긴 버전을 기준으로
재확인한다. 표준 파라미터 검증·에러 형식을 새로 작성하지 않는다. 저장소 원자성, Cognito
상위 로그인, 동의 화면, KMS 서명은 Knoria provider가 담당한다.
SDK 기본 동작도 아래 정책을 충족하는지 계약 테스트로 검증하며, 기본 CORS·등록 정책을
그대로 노출하지 않는다.

## 3. 주소와 프로토콜

아래 `ORIGIN`은 운영 앱의 정규 HTTPS origin이다. 로컬 테스트 외 HTTP는 허용하지 않는다.
인가 서버와 MCP는 같은 origin을 쓰되 issuer·audience와 역할은 명시적으로 분리한다.

| 주소                                                  | 역할                                                      |
| ----------------------------------------------------- | --------------------------------------------------------- |
| `ORIGIN/api/mcp`                                      | 기존 MCP URL 유지, access token의 정확한 `aud`            |
| `ORIGIN/.well-known/oauth-protected-resource/api/mcp` | resource 및 Knoria authorization server 안내              |
| `ORIGIN/.well-known/oauth-authorization-server`       | `issuer=ORIGIN`, endpoints, S256, grant/auth 방식 공시    |
| `ORIGIN/oauth/mcp/authorize`                          | 외부 앱 인가 요청 검증                                    |
| `ORIGIN/oauth/mcp/callback`                           | **Cognito가 돌아오는 고정 주소**, 외부 앱 callback과 다름 |
| `ORIGIN/oauth/mcp/consent`                            | 브라우저 동의 GET/POST                                    |
| `ORIGIN/oauth/mcp/token`                              | 코드 교환·갱신                                            |
| `ORIGIN/oauth/mcp/register`                           | 제한된 DCR                                                |
| `ORIGIN/oauth/mcp/revoke`                             | RFC 7009 토큰 철회                                        |
| `ORIGIN/oauth/mcp/jwks.json`                          | Knoria 공개 검증 키                                       |
| `ORIGIN/api/me/mcp-connections`                       | 웹 계정의 연결 목록·개별 철회                             |

외부 grant는 `authorization_code`, `refresh_token`만 지원한다. `response_type=code`,
PKCE `S256`을 요구하고, implicit/password/client_credentials/임의 token exchange는
노출하지 않는다. 최초 버전에서 기업 ID assertion 확장은 활성화하지 않는다.
RFC 9728 discovery, RFC 8414 metadata, RFC 8707 resource binding을 적용한다. [S1, S2]
metadata에는 `authorization_response_iss_parameter_supported=true`를 게시하고,
인가 성공·오류 redirect에 정확한 `iss=ORIGIN`을 포함한다(RFC 9207).
임의 Host/Forwarded 헤더에서 issuer를 조립하지 않는다. Codex의 issuer 검증과
안정된 loopback callback 선택까지 이 계약으로 테스트한다. [S1, S5]

외부 앱의 authorize와 token 요청에서 `resource`는 MCP 정규 URL과 정확히 같아야 한다.
알 수 없는 resource는 `invalid_target`, 범위 확대는 `invalid_scope`이다.
refresh에서 resource를 생략하면 저장된 단일 resource를 유지하고, 명시하면 동일성을
검사한다. 프로젝트 ID를 URL/header/prompt에서 읽어 권한으로 신뢰하지 않는다.
외부 scope는 `mcp:access` 하나이며 프로젝트 선택은 별도 연결 정책이다.

## 4. 로그인과 범위 선택

1. 외부 앱의 등록 상태, 정확한 redirect URI, response type, S256 challenge, resource,
   scope를 먼저 검증한다. 잘못된 redirect URI로는 오류조차 돌려보내지 않는다.
2. 256비트 난수의 10분짜리 인가 트랜잭션을 만들고 앱·callback과 “이 앱에 연결하기
   위해 로그인”을 먼저 표시한다. CSRF로 보호된 명시적 클릭 뒤에만 Cognito용
   state·nonce·PKCE verifier를 만들고 상위 로그인으로 보낸다. 외부 앱 state와 이 값은
   각각 독립적이며, 로그인 이전 확인으로 프로젝트 동의까지 받은 것으로 처리하지 않는다.
3. Cognito 상위 로그인에는 공유 **서버용 confidential client + PKCE**를 사용한다.
   secret은 Secrets Manager에서 인가 서버 역할만 읽는다. ID 토큰의 서명, issuer,
   audience, nonce, 시간, token_use를 검증하고 기존 Cognito sub로 계정에 대응시킨다.
   Cognito 토큰은 외부 앱에 전달하지 않고 저장·로그에 남기지 않는다. `prompt=login`으로
   명시적 재인증을 요구하며 ID 토큰의 정수 `auth_time`이 이 로그인 시작보다 30초 넘게
   이르거나 현재보다 30초 넘게 늦으면 거부한다. 검증된 subject/username을 해당 풀의 `AdminGetUser` 결과와
   대조하고 `UserLastModifiedDate`를 연결 소유자의 revision으로 기록한다. 이 읽기는 로그인
   callback에서만 하며 토큰 발급/갱신 요청에서는 Cognito 관리 API를 호출하지 않는다.
4. 상위 로그인 성공은 프로젝트 접근 동의가 아니다. 외부 앱 이름, 등록 출처/도메인,
   callback 목적지, 요청 범위, 로그인 계정을 표시하고 동의를 받는다.
   등록된 앱 이름을 신뢰 마크로 표시하지 않는다.
5. 범위는 **현재 프로젝트 / 여러 프로젝트 / 전체 프로젝트**다. 현재 프로젝트 문맥이
   있는 동일 브라우저 세션이면 현재 프로젝트가 기본값이다. 문맥 없이 외부 앱에서
   시작했으면 기준 프로젝트를 선택해야 진행하며, 임의 프로젝트나 전체를 자동 선택하지 않는다.
   프로젝트 문맥은 미리 선택하기 위한 힌트이고 권한은 승인 시 서버가 다시 확인한다.
6. 선택 모드는 비어 있지 않은 고정 프로젝트 ID 집합이다. 전체 모드는 현재와 나중에
   접근 권한을 얻는 프로젝트를 포함한다는 점을 동의 화면에 명시한다. 실제 접근은 항상
   요청 시점의 멤버십·역할·테이블·컬럼 권한과 교집합이다.
7. 동의 POST는 세션·트랜잭션·로그인 계정·CSRF token·Origin을 확인한다. 원문 body에서
   owner, client_id, redirect_uri를 덮어쓸 수 없다. 승인 트랜잭션은 한 번만 소비한다.
8. 동의한 연결마다 난수 `connection_id`를 만들고 60초짜리 외부 앱 인가 코드를 보낸다.
   동일 계정·범위라는 이유로 다른 앱의 연결이나 refresh 계열을 공유하지 않는다.

인가 `/authorize` 응답에서 흐름 전용 HttpOnly 쿠키를 발급하고 흐름을 그 digest에 묶는다.
동의 화면 GET은 독립된 시작 폼 nonce를 만들며 기존 폼을 무효화하지 않는다. 로그인·취소 POST는
원래 브라우저 쿠키와 해당 폼의 nonce/CSRF를 함께 확인한다. 로그인과 callback에서 세션을 교체한다.
쿠키는 Secure/HttpOnly/SameSite=Lax, Path=/oauth/mcp, 10분이며 고정된 8개 슬롯을 사용한다.
동시 요청도 8개보다 많은 쿠키 이름을 만들 수 없다. 슬롯 교체·경합으로 기존 흐름이 실패할 수
있으나 다른 계정으로 연결되지는 않는다. 승인·거절·실패 때 해당 쿠키를 삭제한다. `/api/*`에는
전달되지 않는다. 미완료 인가 트랜잭션은 10분이고 토큰·세션은 localStorage에 저장하지 않는다.
UI에 frame-ancestors 'none', Referrer-Policy: same-origin과 엄격한 CSP를 적용한다.

## 5. 연결·토큰 저장 모델

| 레코드                    | 필요한 필드·불변조건                                                                                                                                        |
| ------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Client                    | `oauth_client_id`, 등록 방식, 이름, redirect URI 집합, client auth 방식, metadata 버전/해시, 생성·만료 시각. 프로젝트/사용자 권한 없음                      |
| Authorization transaction | 트랜잭션 digest, 검증된 외부 요청, upstream state/nonce/verifier, 브라우저 세션·계정 binding, 기한, 소비 상태                                               |
| Connection                | `connection_id`, owner, `oauth_client_id`, `mode=selected/all`, project_ids, resource, scopes, status, version, owner_epoch, created_at, revoked_at, expiry |
| Owner index               | owner → connection 목록. 소유자 목록용이며 인가 판정에 eventual-consistent index를 사용하지 않음                                                            |
| Authorization code        | 난수의 SHA-256 digest, connection/client/redirect/resource/challenge binding, 기한, 소비 시각. 원문 미저장                                                  |
| Refresh family/token      | family ID, connection/client/resource, token digest, generation, active/used/revoked, idle·절대 만료, 회전 이력                                             |
| Owner auth state          | owner, active/disabled, auth_epoch. 전체 연결 철회 및 계정 차단용                                                                                           |

`all`은 명시적 enum이며 `project_ids=[]`나 누락을 전체로 해석하지 않는다.
서버가 알 수 없는 mode·버전·필드 조합이면 거절한다. 선택한 범위 확대는 새 동의로
새 연결을 만드는 동작이며 refresh 요청으로 수정할 수 없다.

난수 비밀값은 최소 256비트이고 코드/refresh는 digest로 저장한다. 상위 PKCE verifier처럼
복구가 필요한 단기 비밀은 별도 대칭 KMS 키로 암호화하고, purpose·transaction ID를
encryption context에 묶는다. 인가 서버만 이 키의 Encrypt/Decrypt 권한을 가진다.
RSA 서명 키를 암호화에 겸용하지 않는다. TTL은 청소 수단일
뿐이며 모든 읽기에서 만료를 직접 확인한다. 삭제된 연결 ID는 재사용하지 않는다.

### 활성 연결 상한과 호출 제한

계정당 활성 연결 상한은 **50개**다. 현재/복수/전체 모드를 모두 센다. 동의 때 자리 하나를
조건부 트랜잭션으로 예약하므로 동시에 승인해도 50개를 넘지 않는다. 아직 코드 교환이
끝나지 않은 예약도 포함하고, 코드 기한이 지난 예약은 해제한다. 만료·철회는 같은
트랜잭션에서 개수를 한 번만 줄이며, TTL 삭제에 개수 정합성을 맡기지 않는다.
계정별 정리·재조정은 재시도 가능하고 신규 예약 전에 만료 항목을 반영한다.

한도 초과 시 동의 화면의 API는 HTTP 409와
`{"error":"connection_limit_reached","limit":50,"active_count":50}`을 반환하고
기존 연결 관리로 안내한다. 인가 코드를 만들거나 범위를 전체로 바꾸지 않는다.
이 응답은 시간 기반 429와 다르게 자동 재시도하지 않는다. 외부 앱의 인가 요청을
승인 대기 화면에 유지하며, 사용자가 취소할 때 표준 `access_denied`로 돌아간다.

WAF 외에 공유 저장소 기반의 원자적 제한을 적용한다. Lambda 프로세스별 메모리
카운터를 쓰지 않고, 신뢰한 CloudFront 경로의 실제 IP만 사용한다. 클라이언트 ID는
검증된 등록 레코드 기준이며 공격자가 임의 ID로 버킷을 무한 생성할 수 없다.
초기 값은 아래와 같고 부하·공유 NAT 검증 결과를 근거로 조정한다.

| 경로      | IP별               | 등록 client별             | 추가 제한                                                   |
| --------- | ------------------ | ------------------------- | ----------------------------------------------------------- |
| authorize | 분당 60, burst 20  | 분당 3,000, burst 300     | 동의·로그인 트랜잭션의 미완료 수 제한                       |
| token     | 분당 120, burst 30 | 분당 6,000, burst 600     | 검증된 연결별 분당 12; 잘못된 grant가 반복되는 IP는 분당 10 |
| register  | 시간당 10, burst 3 | 신규 등록이므로 적용 불가 | 서비스 전체 일별 보관/등록 예산, 미사용 등록 만료           |

429는 `Retry-After`와 `no-store`를 반환한다. callback 오류를 공격자 redirect로 보내지
않는다. 제한 저장소 장애 시 발급을 닫는다. public client ID만을 신뢰 경계로 삼지
않고 IP·연결 제한을 함께 적용한다. 익명 공격으로 정상 client 전체를 묶는 상황과
동시 갱신 폭주를 검증하며, 로그에는 비밀 토큰 대신 제한 종류와 결과만 남긴다.

## 6. 토큰 수명·회전·철회

| 항목          | 초기 정책                                                               |
| ------------- | ----------------------------------------------------------------------- |
| Access token  | 10분, Knoria 서명 JWT, 허용 시계 오차 최대 30초                         |
| Refresh token | opaque 난수, 사용 시마다 회전, 7일 미사용 만료 / 최초 동의 후 절대 30일 |
| 인가 코드     | 60초, 한 번만 사용                                                      |
| 연결          | refresh 절대 만료를 넘겨 사용할 수 없음. 재로그인·재동의로 새 연결      |

JWT는 `typ=at+jwt`, 고정 `alg=RS256`, 알려진 `kid`, `iss=ORIGIN`,
`aud=ORIGIN/api/mcp`, `sub`, `client_id`, `connection_id`, connection version,
owner epoch, `scope=mcp:access`, `iat`, `nbf`, `exp`, `jti`를 포함한다.
프로젝트 집합은 JWT에 복제하지 않고 연결에서 읽는다. 프로젝트 이름·이메일은 넣지 않는다.
`jku`/`x5u` 등 토큰이 지정한 키 주소는 사용하지 않는다.

코드 교환은 redirect/client/resource/verifier를 검사한 뒤 코드 소비와 refresh 계열
생성을 원자적으로 수행한다. 병렬 교환 중 하나만 성공한다. 서명·응답 실패로 코드가
소비된 경우 재인가한다. 성공한 코드의 재사용을 감지하면 그 코드가 만든 연결을 철회한다.

refresh는 만료, 연결 상태, owner epoch, client/resource, generation을 검사하고 이전
token의 소비·후속 digest 저장을 조건부 트랜잭션으로 처리한다. 소비된 token 재사용은
해당 연결과 계열을 철회한다. 두 동시 요청을 모두 성공시키는 유예 시간은 두지 않는다.
동시 이중 갱신과 응답 유실 뒤 재시도도 연결 철회로 이어진다. 이긴 요청이 받은 새 토큰까지
함께 거부하며, 사용자는 다시 로그인해야 한다. 앱 호환성 테스트에 포함한다. [S2]

초기 정책은 위의 엄격한 회전이다. 각 앱에서 응답 직전·직후 연결 단절, timeout,
중복 요청을 주입하고 재로그인율과 사용자 복구 동작을 측정한다. 운영에서도 refresh
실패·재사용 감지·재로그인 전환을 집계하되 공격을 정상 네트워크 오류라고 분류하지 않는다.
빈번하면 30초 이내의 암호화된 동일 응답 재전송을 별도 검토한다. 이때는 별도 대칭
KMS 키, 원 요청 client/resource/token binding, 정확한 동일 응답, 자동 삭제, 변경 불가한
기한을 요구한다. public client에서 탈취한 직전 token도 같은 응답을 받을 수 있다는
위험이 있으므로 호환성 결과와 보안 검토 없이 유예 기능을 켜지 않는다.

서명은 조건부 저장과 외부 응답 사이에 실패할 수 있다. 어떤 순서에서도 저장소에서
활성화되지 않은 token을 외부에 돌려주지 않으며, 서명 이후 철회되더라도 검증기의
연결 확인에서 거절된다. 응답 유실을 이유로 평문 refresh를 장기 저장하지 않는다.

철회는 활성 연결을 제거하거나 `revoked`로 바꾸고 version을 증가시키는 원자적 쓰기다.
매 MCP 요청에서 연결 및 owner 상태를 **강한 일관성으로** 읽는다. 양성 결과 캐시나
Lambda authorizer TTL 캐시로 철회를 지연시키지 않는다. 저장소 장애는 허용으로
대체하지 않고 서비스 오류로 닫는다. 공개 키만 캐시한다.

“즉시 철회”는 철회 커밋 뒤 시작하는 권한 검사부터 거절한다는 뜻이다. 이미 권한 검사를
마친 요청이나 시작된 계산을 소급 취소한다는 뜻은 아니다. 새 도구 호출과 결과 읽기는
다시 검사한다. 장기 스트림을 도입하면 메시지별 검사와 강제 종료를 별도로 구현한다.

웹의 계정 단위 목록·철회는 Cognito 웹 로그인 사용자 본인만 처리하고 프로젝트 권한을
요구하지 않는다. RFC 7009 endpoint는 제출된 token과 등록 client의 binding을 검사하며,
토큰 존재를 드러내지 않는 표준 응답을 쓴다. 단순히 connection ID를 안다고 철회할 수 없다.

Cognito 계정 차단은 이미 발급한 Knoria refresh를 자동 취소하지 않는다. Knoria의 계정
차단 경로에서 owner active/epoch를 먼저 변경하고, Cognito 차단 이벤트와 주기적
재조정으로 콘솔에서 직접 바꾼 상태도 반영한다. 이 외부 변경의 지연을 “즉시”로 약속하지
않으며 감시한다. 이벤트를 놓치면 마지막 계정 확인 후 최대 5분까지 새 access token을
발급할 수 있고 그 토큰은 10분간 유효하므로, 차단 직전 확인과 겹치는 최악의 경우 약 15분간
기존 접근이 가능하다(허용 시계 오차 별도). 5분 넘게 확인하지 못하면 새 발급·갱신은 503이다.
이벤트 전체 스캔과 정기 스캔은 서로 다른 checkpoint를 사용한다. 명시적 Knoria 전체 연결 철회는
owner epoch로 즉시 적용한다.

## 7. 키·권한·운영

KMS `SIGN_VERIFY` RSA 3072 키와 `RSASSA_PKCS1_V1_5_SHA_256`을 사용한다.
서명 키의 개인키는 내보내지 않는다. 검증은 공개 키로 로컬 수행하며 MCP 요청마다
KMS Verify를 호출하지 않는다. 비대칭 키는 자동 회전 대상이 아니므로 버전별 키 생성,
공개 키 선게시, 서명 전환, 이전 키 보관·폐기 절차를 운영 작업으로 둔다. [S4]

| 역할           | 새 권한                                                                                                 | 주지 않는 권한                                             |
| -------------- | ------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------- |
| 인가 서버      | 전용 상태 테이블의 필요한 읽기·조건부 쓰기, 상위 client secret 읽기, 지정 키 Sign, 프로젝트 멤버십 조회 | Cognito client 생성·삭제, 질문 실행, 모델·고객 데이터 접근 |
| MCP 리소스     | 연결·owner 상태 읽기, 공개 키 조회                                                                      | Sign, refresh 쓰기, Cognito 관리                           |
| 웹 API         | 별도 관리 Lambda의 목록/철회 명령만 호출                                                                | KMS Sign, Cognito client 생성·삭제·브랜딩                  |
| 배포/키 운영자 | 키 생성·게시·전환, 구 client 정리                                                                       | 런타임 역할로 이 권한 상속 금지                            |

목록·철회 전용 관리 Lambda는 별도 예약 동시성 2개와 OWNER/CONNECTION/AUDIT에 한정된
DynamoDB GetItem/PutItem 권한만 가진다. HTTP 형태의 이벤트·추가 필드는 런타임을 읽기 전에 거부한다.
웹 API는 이 함수만 호출할 수 있고, 공개 인가 Lambda 호출·인증 테이블 접근·상위 secret·KMS
서명 권한이 없다. 공개 인가 Lambda의 metadata 지연이 관리 동시성을 소비하지 않는다.

인가 서버의 단기 비밀용 Encrypt/Decrypt는 별도 대칭 키 ARN·encryption context로
제한한다. secret 읽기에 필요한 복호화도 해당 Secrets Manager secret으로 제한한다.
신규 공개 키는 서명 전 충분히 게시한다. 이전 공개 키는 마지막 서명 시각 이후
access token 최대 수명 + 시계 오차 + 배포/캐시 여유가 지난 뒤 제거한다. refresh는
JWT가 아니므로 회전 중에도 새 키로 access token을 발급할 수 있다.
키 유출 시 단순 KMS Disable만으로 이미 발급한 JWT가 거절되지는 않는다. 검증기의
허용 kid 집합과 issuer generation을 함께 폐기하고 재로그인을 요구한다.

인가/token/register/consent/callback 응답은 `no-store`이고 CDN 캐시를 우회한다.
metadata/JWKS만 제한적으로 캐시한다. 배포는 origin과 path routing 변경을 포함하며
Function URL 우회 접근 보호를 기존 MCP와 같은 수준으로 적용한다.
요청 로그·CloudFront/WAF 로그·에러 수집에서 Authorization/Cookie 및
code/token/verifier/state가 든 query/body를 제거한다.

### 감사 기록

연결 동의·생성·철회, 계정 전체 철회, 코드/refresh 재사용 감지, 범위 확대 거부,
클라이언트 등록/거부, 한도 차단, 키 전환, 구 연결 이관·정리를 감사 이벤트로 남긴다.
필드는 `event_id`, UTC 시각, event type, 검증된 actor 종류·ID, client ID,
connection ID, 대상 owner, mode/project IDs, 이전/이후 version, 결과·reason code,
request/trace ID, 신뢰 경로에서 얻은 IP의 보관 정책에 따른 값이다.
인증되지 않은 actor는 명시적으로 구분하며 요청 body의 owner를 actor로 기록하지 않는다.
토큰·코드·verifier·secret·cookie·원문 Authorization 헤더는 기록하지 않는다.

보안 상태 변경과 감사 outbox를 같은 Dynamo 트랜잭션에 넣는다. outbox를 별도 전달
역할이 감사 로그에 보낸다. 중복은 event_id로 식별하고, 전달 실패는 재시도·경보 처리한다.
감사 이벤트를 영속화하지 못한 생성·동의·철회는 성공으로 응답하지 않는다.
감사 로그는 기본 90일 보관·암호화하며 서비스 런타임에 삭제 권한을 주지 않는다.
지원·보안 역할의 접근과 보관 기간 조정도 감사한다.

부하 예산은 사용자 수보다 동시 활성 연결·갱신 패턴으로 계산한다. 예를 들어
활성 연결 10,000개가 10분마다 갱신하면 평균 서명은 약 16.7회/초지만, 동시 재로그인
폭주와 refresh 재시도를 별도로 부하 테스트한다. 이것은 용량 산정 예시이지 검증된
처리량이 아니다. 비용은 KMS 서명 및 단기 비밀 암복호화, Lambda 요청/실행, DynamoDB 읽기·쓰기,
WAF와 로그량으로 계산하며 배포 리전의 실제 단가·할당량으로 확정한다.

## 8. 외부 앱 등록과 호환성

기본은 DCR과 Quick 사전 등록이다. CIMD는 `KNORIA_MCP_CIMD_HOSTS`에 운영자가 검증한
정확한 DNS host와 `KNORIA_MCP_CIMD_DOCUMENTS`의 문서 URL을 모두 명시했을 때만 허용한다.
두 기본값은 빈 JSON 배열 `[]`이며 discovery의
`client_id_metadata_document_supported`도 false다. 목록 밖 URL은 메타데이터 저장소·DNS·HTTP 조회 전에
거부한다. 인가 요청은 SDK의 표준 `invalid_request`, 토큰 요청은 `invalid_client`를 반환한다.
DCR 등록 endpoint는 계속 광고한다. CIMD만 지원하고 DCR로 전환하지 못하는 앱까지 자동
연결된다고 보장하지 않으며, 이런 앱은 문서 URL·host를 검증한 뒤 설정에 추가한다.
등록으로 사용자 연결·권한이 생기지 않는다. public client에 secret을 보안 경계로 쓰지 않고
S256을 요구한다. confidential client와 client_credentials는 현재 지원하지 않는다.

- DCR은 허용 grant/auth 타입, redirect URI 개수·길이, body 크기, 등록률과 전체 보관량을
  제한한다. 미사용 등록은 30일 뒤 만료된다. 단순 조회는 수명을 늘리지 않으며, 유효한 코드·갱신
  토큰 교환 트랜잭션만 남은 수명이 7일 미만일 때 30일로 늘린다. 만료된 등록 행이 남아 있으면
  유효한 교환으로 연장할 수 있다. TTL로 삭제됐다면 행을 다시 만들지 않고 기존 연결의 고정 문서로
  계속 갱신·철회한다. 이후 새 인가는 재등록이 필요할 수 있다. 사용자 동의 전에도
  WAF·IP·IPv6 /48·전역 등록 제한을 적용한다. 다수 IPv4나 /48에서 유효한 등록을 보내 전역
  예산을 소진하는 분산 공격(C)은 남는 제한이다. 이 경우 새 등록만 일시 거부하며, 기존 연결의
  토큰 교환·갱신·철회는 등록 예산과 독립적이다.
- redirect는 정확히 일치시킨다. native loopback의 포트 예외만 RFC 8252 범위에서
  허용하고 IP/경로는 고정한다. wildcard·fragment·임의 open redirect를 허용하지 않는다.
- DCR·CIMD의 잘못된 authorize 요청은 외부 redirect 대신 Knoria 오류 화면에 머문다.
  유효한 흐름에서 사용자가 동의·취소했거나 상위 로그인이 실패한 경우에만 검증된 state/cookie와
  등록 callback을 사용한다. 예약 브랜드의 대소문자·닮은꼴·small caps·한국어/일본어 음역을
  거부하고, Unicode default-ignorable·filler·서식 문자와 무관한 문자 체계 혼합을 거부한다.
- loopback 수신 프로세스가 실제 표시된 앱인지는 CIMD만으로 증명할 수 없다.
  동의 화면에 callback 호스트와 로컬 앱 연결임을 표시하고, 앱 이름만으로 검증된
  실행 파일이라고 보증하지 않는다.
- CIMD host는 최대 32개다. 검증할 때 해당 host에 공격자가 임의 문서를 올릴 수 있는 공개 호스팅,
  사용자 콘텐츠 경로가 없는지도 확인한다. 정확한 host만 허용하며 wildcard·IP·하위 도메인 자동
  포함은 지원하지 않는다. 승인한 host마다 정확한 문서 URL을 최대 16개까지 설정한다. URL을
  확인하지 않은 요청은 host lease를 차지하지 않는다. 동적 문서 디렉터리는 없으며 캐시는
  유효기간 뒤 TTL 정리 대상으로 남는다. 승인한 host마다 동시 fetch는 1개다.
  전역 FIFO·디렉터리·fetch permit·일일 문서 예산은 없다. 만료된 문서는 재조회 중 최대 300초
  더 사용하고, cold 경합은 기다리지 않고 즉시 503을 반환한다. 실패는 URL별로만 60초 보관한다.
- 동의한 client 문서는 연결 기록에 고정한다. 코드 교환·갱신·철회는 이 기록을 사용해 네트워크
  조회를 하지 않는다. 캐시 제거 또는 host 설정을 닫아도 기존 연결은 유지하며, 차단하려면
  해당 연결을 철회한다. host 정책은 새 인가에 적용된다.
- metadata URL fetch는 SSRF 경계다. HTTPS, public IP, DNS 재바인딩 방지,
  연결 대상 고정과 TLS 호스트 검증, redirect 금지, 크기·시간 제한을 적용한다.
  private/link-local/loopback/metadata IP와 IPv6 대응 주소도 차단한다. 가져온 로고나
  URI를 다시 서버에서 무제한 fetch하지 않는다.
- metadata가 바뀌면 검증·동의에 쓴 redirect와 metadata 해시를 token 교환까지 묶어
  중간 변경으로 callback이 달라지지 않게 한다. DNS/metadata 장애는 등록 검증을 생략할
  근거가 아니다.

| 앱                   | 출시 전에 확인할 계약                                                                                                                                                   |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Claude / Claude Code | 원격 HTTP discovery, 앱별 등록 방식·callback, S256, scope/resource, refresh 및 재로그인                                                                                 |
| Codex                | 공식 문서의 HTTP OAuth 등록·로그인, 실제 redirect URI와 resource, 회전·철회 후 재로그인. 새 명령에 Cognito `--oauth-client-id`를 넣지 않음 [S5]                         |
| Cursor               | 현재 배포 버전의 원격 OAuth discovery·등록·갱신을 실제 앱으로 검증                                                                                                      |
| Amazon Quick         | 현재 사용 중인 Remote/Paste JSON/Headers 화면의 OAuth discovery·refresh 가능 여부를 실제 버전에서 확인. UI에 header 입력이 있다는 사실만으로 OAuth 지원을 가정하지 않음 |

Quick이 정적 Bearer header만 지원하면 기존 브라우저 로그인·JSON 복사는 Knoria의
짧은 access token을 복사하도록 바꿀 수 있지만 자동 갱신 연결은 아니다.
이를 자동 OAuth 연결처럼 안내하거나 refresh token을 header에 넣지 않는다.
장기 bearer/PAT를 자동으로 추가하지 않는다. Quick 자동 갱신이 필수인데 실제 앱이
지원하지 않으면 별도 bridge 지원을 설계·검토해야 하며 출시 범위에 이를 명시한다.

Knoria의 연결 화면은 범위를 먼저 준비하는 단계와 Cognito client ID 노출을 제거한다.
정규 MCP 주소와 앱별 등록/로그인 동작만 제공하고 범위는 실제 인가 동의 화면에서 고른다.
연결 관리 화면에는 앱, 범위, 생성일, 만료일, 상태, 철회를 표시한다.

## 9. 위협별 필수 검증

| 위협                     | 반드시 실패해야 하는 테스트                                                                           |
| ------------------------ | ----------------------------------------------------------------------------------------------------- |
| 코드 가로채기·재사용     | 다른 verifier/client/redirect/resource 교환, 병렬 코드 교환, 소비된 코드 재사용, 응답 iss 누락·불일치 |
| login CSRF·계정 바꿔치기 | state/nonce/session 교체, 다른 계정의 동의 POST, 외부 origin 승인                                     |
| confused deputy          | 다른 외부 앱의 트랜잭션·코드·refresh 교환, 상위 Cognito 토큰을 MCP에 전달                             |
| 범위 확대                | 프로젝트 ID 변경, 빈 선택, all 누락 해석, refresh에서 all 요청, 권한 잃은 프로젝트                    |
| refresh 탈취             | 사용된 token 재사용 및 동시 refresh, family 철회 후 access·refresh 모두 거절                          |
| stale authorization      | 철회 뒤 warm Lambda·캐시에서 허용, owner epoch 변경 뒤 허용, 저장소 장애 시 허용                      |
| 키·토큰 혼동             | 잘못된 alg/kid/iss/aud/typ, ID token, 외부 issuer, 토큰 지정 JWKS URL                                 |
| redirect·SSRF            | 사설 IPv4/IPv6, DNS 재바인딩, URL userinfo·fragment, redirect chain, oversized metadata               |
| 권한 없는 철회·정보 노출 | 다른 소유자의 연결 조회/삭제, 마지막 프로젝트 삭제 후 자기 철회 불가                                  |
| 부분 실패                | 코드 소비/refresh 회전/서명/응답 중 장애, 철회와 발급 경합, 배포 중 구 metadata                       |
| 관측 데이터 유출         | callback/query/body/token이 앱·CDN·WAF·오류 로그에 남음                                               |

인가 provider 단위, Dynamo 원자성 계약, KMS 서명 계약, HTTP 프로토콜 통합,
실제 Cognito 테스트 풀, 각 외부 앱 E2E, 키 회전·강제 철회·백업 복구·부하 테스트를
릴리스 게이트로 둔다. 로컬 테스트에서 운영 프로젝트나 실제 사용자 토큰을 사용하지 않는다.
구현 작성자 외의 보안 검토를 완료하고 발견 사항을 기록한 뒤 운영 인증을 바꾼다.

## 10. 한 번 재로그인하는 전환

### A. 철회 브랜치

후속 사용자 결정: **철회 브랜치는 중간 배포하지 않고 참고용으로만 사용한다.**
앞선 승인으로 `12be1ba12`의 main 병합·푸시는 `f1171154c`로 이미 완료되었으나
운영 배포는 하지 않았다. 이후 중간 배포와 기존 owner-index 이관을 진행하지 않는다.
새 방식에 소유자 확인·원자적 철회·강한 일관성 읽기·관리 UI·테스트를 구현하며,
Cognito 클라이언트 삭제 단계는 포함하지 않는다.

`12be1ba12`는 운영 main 위 한 커밋이며 이번 검토 시 깨끗했다. 관련 Python 테스트
24개를 다시 실행해 통과했다. 강한 일관성 grant 읽기, grant 우선 철회, Cognito 삭제
실패 재시도, 원자적 개수 감소와 소유자 확인은 재사용할 수 있다.

다만 현재 프로젝트 권한에 매인 관리 경로와 전체 연결의 개별 철회 부재는 위에서
명시한 한계다. 새 방식의 계정 단위 관리 API에서 보완한다. 실제 새 인증 릴리스는
기존 CI/보안 diff/배포 절차를 이용하고 main 및 운영 버전을 직전에 다시 확인한다.

### B. 새 방식 사전 준비

테스트 환경에서 새 인가 서버, 저장소, 키, 웹 동의·계정 관리 화면과 MCP 검증기를
완성한다. 원격 앱을 등록하고 실제 로그인·갱신·철회를 검증한다. 운영에는 런타임을
활성화하기 전에 코드·인프라 차이와 롤백 아티팩트를 준비한다.

전용 DynamoDB 테이블·스트림은 **Knoria-Data 변경**이다. `data_diff_check.py`로 실제
diff를 검토하고 추가 리소스·보존/PITR·암호화·IAM·복구 계획을 기록한다. 승인된 이번
추가 변경에 한해 데이터 변경 가드의 명시적 허용 절차로 Data를 먼저 배포한 뒤 App을
배포한다. 기존 테이블 교체·삭제는 허용하지 않으며 가드를 일반적으로 우회하지 않는다.

기존 grant는 스냅샷과 조건부 이관으로 owner/project_ids/created_at 및
`legacy_client_id`를 보존한 **재연결 필요 기록**으로 옮긴다. 옛 철회 기록을 활성
연결로 복원하지 않는다. 기존 전체 연결에는 개별 레코드가 없으므로 소유자를 추정해
만들지 않는다. 다음 로그인에서 새 연결을 만든다.

### C. 전환 창

1. 새 구형 client 생성·기존 코드 교환을 중지하고 짧은 재연결 안내 창을 연다.
2. 마지막 레코드 변경을 반영한다. 이전 기록은 권한·토큰으로 자동 승격하지 않는다.
3. 새 issuer metadata, routing, Knoria-only 검증기, 새 웹 UI를 같은 릴리스로 전환한다.
   분산 배포의 순차 반영 동안에는 인증 오류를 허용해 닫으며 두 issuer를 동시에 허용하지 않는다.
   **App 업데이트 성공 후 cleanup 단계에서 옛 공유 Cognito MCP client·resource server·브랜딩을
   삭제한다.** RETAIN이 없다. 성공 전에 실패·롤백하면 옛 client와 옛 App이 남거나 복원되어
   옛 토큰이 다시 허용될 수 있으므로, **전환 시작부터 검증 완료까지 edge maintenance를
   계속 유지한다.** 실패/롤백은 점검 모드 해제 사유가 아니다. 이미 삭제한 client는 같은 ID로
   재생성되지 않는다. change set의 삭제 대상과 실제 결과를 확인한다.
4. 구 Cognito MCP access token은 즉시 거절한다. 기존 앱에는 연결 설정을 갱신하고
   한 번 로그인하도록 안내한다. 앱이 저장한 옛 issuer/client ID 때문에 자동 로그인
   창이 뜨지 않으면 기존 항목 제거·재추가 절차를 제공한다.
5. Cognito per-scope 생성 코드, 설정, API route의 준비 동작과 런타임 IAM의
   Create/Describe/DeleteUserPoolClient·CreateManagedLoginBranding을 제거한다.
6. 운영자의 제한된 정리 작업으로 레코드와 일치하는 `knoria-projects-` 클라이언트만
   삭제한다. 옛 공유 MCP client는 3단계 App 업데이트에서 이미 삭제된다. 웹 로그인 client와
   새 상위 로그인 client는 삭제하지 않는다. 정리 실패는 옛 토큰 허용으로 이어지지 않는다.
7. 자기 계정·제한 범위의 smoke test, 구 토큰 거절, 전체 연결 철회, 새 갱신,
   IAM 제거, CloudFront metadata 캐시·로그 마스킹을 확인한다.

전환 뒤 rollback도 구형 token 허용으로 되돌리지 않는다. 문제 시 새 인가/refresh를
중단하고 MCP를 유지보수 응답으로 닫으며, **새 토큰 체계를 유지하는** 검증된 릴리스로
복구한다. 전환 이전 아티팩트로 무조건 복원하면 철회 정책과 제거한 IAM이 역행하므로
일반적인 rollback-to 절차와 구별한다. 키·연결 저장소 백업 복구 시 폐기된 연결이
되살아나지 않도록 issuer generation/owner epoch의 복구 정책도 함께 검증한다.

## 11. 구현 순서와 승인 범위

1. 표준 provider 적합성 spike 및 실패·동시성 테스트 골격.
2. 독립 connection ID 저장소, 계정 단위 관리 API, 철회·owner epoch.
3. 인가 서버와 Cognito 상위 로그인, 동의 UI, PKCE 코드 교환.
4. KMS·JWKS·refresh 회전·키 운영·관측/차단 정책.
5. 앱별 등록·로그인 UI, 실제 클라이언트 테스트와 보안 검토.
6. 재로그인 이관·구 경로 제거·IAM 축소·릴리스 및 복구 리허설.

초기 수명·독립 인가 서버 구성·구현 착수와 기존 연결의 한 번 재로그인 전환은 승인되었다.
활성 연결 50개, 발급 경로 호출 제한, 갱신 유실 관측, 감사 기록, Data 가드 절차를
후속 사용자 검토에 따라 보완했다.
Quick 자동 갱신 지원과 실제 앱별 등록 방식은 확인하지 않은 채 지원 완료로 표시하지 않는다.

## 근거

- [S1] MCP Authorization, `latest`가 가리키는 2026-07-28 규격, 2026-11-14 조회:
  `https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization`
  및 `https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration`.
  보안 지침: `https://modelcontextprotocol.io/specification/latest/basic/security_best_practices`
- [S2] OAuth 2.0 Security Best Current Practice (RFC 9700), PKCE (RFC 7636),
  Resource Indicators (RFC 8707), Native Apps (RFC 8252), Revocation (RFC 7009):
  `https://www.rfc-editor.org/rfc/rfc9700.html`
- [S3] Amazon Cognito quotas:
  `https://docs.aws.amazon.com/cognito/latest/developerguide/quotas.html`
- [S4] KMS asymmetric signing and rotation:
  `https://docs.aws.amazon.com/kms/latest/developerguide/asymmetric-key-specs.html`
  및 `https://docs.aws.amazon.com/kms/latest/developerguide/rotate-keys.html`
- [S5] Codex MCP:
  `https://developers.openai.com/codex/mcp`
  (조회 시 `https://learn.chatgpt.com/docs/extend/mcp?surface=cli`로 이동)
- 코드 검토: `packages/application/mcp_connections.py`,
  `packages/adapters/persistence/mcp_connections.py`,
  `packages/adapters/mcp_clients.py`, `packages/apps/api/src/knoria_api/mcp_connections.py`,
  `packages/apps/mcp/src/knoria_mcp/{auth,remote,lambda_handler}.py`,
  `packages/apps/web/src/pages/project/{McpAccessScope,McpConnect,QuickConnect,ScopedConnections}.tsx`.

## 구현 시 확정한 보완

- Quick 브라우저 복사는 `authorization_code`만 허용하는 사전 등록 클라이언트다. refresh
  token을 발급하지 않고 연결도 access token과 함께 10분 후 만료한다. 버려진 refresh로
  연결 한도가 누적되지 않는다. 일반 외부 앱의 회전 정책은 유지한다.
- Cognito 상태 동기화는 별도 읽기 역할과 이벤트/주기 작업이다. 상태 확인이 5분 이상
  오래되면 새 발급/갱신을 503으로 닫고 자격을 소비하지 않는다. 실제 토큰 경로에서
  Cognito 관리 API를 호출하지 않는다. 확인 지연은 관측하며 부하 검증 때 조정한다.
- 전체 철회 감사는 대상 연결 ID와 owner epoch를 남겨 각 연결의 생성/범위 감사와
  연결한다. 키 폐기 또한 별도 감사 이벤트다.
- `KEY_POLICY`의 폐기 kid를 매 검증에서 읽는다. 앱 설정이 예전 공개 키를 다시
  포함하더라도 폐기한 키의 토큰은 받아들이지 않는다. 폐기한 kid를 다시 활성화하는
  관리 경로는 제공하지 않는다.
- 전환 중 MCP edge maintenance를 먼저 적용한다. 앱 배포가 실패·자동 롤백해도
  maintenance를 유지하여 옛 인증 경로가 외부에 다시 열리지 않게 한다.

### 키 교체 설정

Data 스택의 `KNORIA_MCP_SIGNING_GENERATIONS`는 유지할 키 세대 목록이며 기본은 `["1"]`이다.
`KNORIA_MCP_ACTIVE_SIGNING_GENERATION`은 서명에 사용할 세대(기본 `1`),
`KNORIA_MCP_PUBLISHED_SIGNING_GENERATIONS`는 공개/검증할 세대 목록이다(기본은 활성 세대).

1. 세대 `2`를 목록에 추가하고 Data 가드를 통과해 새 키를 만든다. 기존 키를 교체·삭제하지 않는다.
2. 활성 세대는 `1`, 공개 세대는 `["1","2"]`로 App을 반영하고 JWKS 선게시·캐시 시간을 확인한다.
3. 활성 세대를 `2`로 바꾸되 양쪽 공개 키를 유지한다. 발급 IAM의 Sign은 현재 키 하나만 허용한다.
4. 마지막 이전 키 서명 뒤 access 수명·시계 오차·배포/캐시 여유가 지난 뒤, 공개 세대에서
   `1`을 빼고 `mcp_retire_signing_key.py`의 읽기 전용 계획을 검토한 후 `--apply`로 kid를 폐기한다.
   Data의 이전 키는 보관한다. 실제 KMS 삭제는 별도 보존·복구 검토 후 운영자가 수행한다.

실제 외부 앱 버전별 승인·네트워크 응답 유실 빈도와 독립 보안 검토는 로컬 자동 테스트의
통과와 구분한다. 운영 배포 완료 또는 모든 제품의 OAuth 지원 확인으로 표시하지 않는다.

## 독립 재검토 반영: 최종 동작

상세 대응표·검증 근거는 [MCP-OAUTH-REVIEW-FIXES.md](MCP-OAUTH-REVIEW-FIXES.md)를 따른다.

- 동의 HTML·HTTP 공통 응답·CloudFront는 `Referrer-Policy: same-origin`이다. 실제 HTTPS
  Chromium 폼으로 로그인·허용·취소·두 탭 흐름을 검사한다. Origin/CSRF 검사를 유지한다.
- CIMD host 허용 목록의 기본값은 빈 배열이다. 목록 밖은 메타데이터 IO 전에 거절하고 DCR을 기본 광고한다.
  승인한 host에만 DNS 고정/public IP/TLS/크기 검사와 별도 프로세스의 전체 2초 마감을 적용한다.
  전역 FIFO·디렉터리·fetch permit·일일 문서 입장 예산을 없앴다. host별 fetch 1개·문서 16개,
  IP(/64)·/48 시도 제한을 둔다. cold 경합은 대기 없이 503이며, 정상 문서는 300초 fresh와
  추가 300초 stale이다. URL 실패 캐시는 별도 1,024슬롯이다. 살아 있는 연결의 문서를 고정해
  코드 교환·갱신·철회는 캐시/네트워크에서 독립시킨다. 자세한 설정 정책은 8절을 따른다.
- MCP 공개키는 배포에 고정된 ARN의 KMS `GetPublicKey`로 직접 읽고 캐시한다.
  인가 HTTP/JWKS에 의존하지 않으며 조회 실패는 503이다. 매 요청의 키 폐기·연결·owner
  강한 일관성 읽기는 유지한다. 키 정책은 인가 역할 이외의 `Sign`을 명시적으로 거부한다.
- 웹 API는 인증 테이블의 직접 읽기/쓰기 권한을 갖지 않는다. IAM으로 고정된 별도 관리 Lambda의
  `list`, `previous`, `revoke`, `revoke_all` 명령만 호출한다. 내부 명령은 주어진 필드와 동작을
  엄격하게 검사하며 생성·확대·재활성화 명령이 없다. HTTP 형태의 이벤트는 관리 함수가 거부하고,
  API는 공개 인가 Lambda를 invoke할 권한이 없다. 관리 예약 동시성 2개를 별도로 확보한다.
- 사용된 code/refresh는 원래 만료가 지난 뒤에도 보관된 기록으로 재사용을 감지한다.
  SDK가 먼저 만료로 끝내지 않도록 연결하며, code는 PKCE/redirect/client/resource 검사를
  먼저 통과해야 철회한다. DynamoDB TransactionConflict는 제한된 지연 후 상태를 다시 읽어
  처리한다. timeout/throttle/권한 오류를 성공으로 바꾸지 않는다.
- RFC 7009 `/revoke`는 **만료되었거나 이미 사용된 refresh도** 해당 연결을 철회한다.
  요청의 등록 `client_id`와 refresh의 `client_id`가 일치해야 한다. 불일치·모르는 token은
  모두 200이고 연결을 변경하지 않는다. 만료된 access JWT를 유효한 bearer로 인정하는 것은 아니다.
- authorize에서 브라우저 바인딩 쿠키를 만들고 로그인 POST와 callback에서 쿠키를 교체한다.
  `/oauth/mcp` 경로·10분·8개 고정 슬롯 제한을 적용한다. 승인·거절·실패 때 삭제한다. 뒤로 가서 재시도하면
  이전 upstream state를 무효화한다. upstream 오류는 검증된 state/cookie의 외부 callback에
  code/secret 없이 `access_denied` 또는 `server_error`, 원래 state, iss로 돌려준다.
- 앱 이름은 Unicode 제어·서식 문자(Cf 포함), 관련 없는 문자 체계 혼합을 거부하고, 고정된
  Unicode Scripts/UTS #39 confusables 데이터의 skeleton으로 예약 이름을 비교한다.
  일본어 Han/Hiragana/Katakana와 한국어 Han/Hangul 조합은 허용한다. 외부 DCR/CIMD는
  로그인·동의·계정 연결 목록 모두 ‘확인되지 않은 앱’으로 표시한다. 이름은 bidi isolate로 렌더한다.
- IPv6 /64와 mapped IPv4 정규화를 유지하고, **검증된 DCR 등록**에 /48당 하루 100회·burst 10
  상한을 추가한다. 전역/상위 네트워크 예산과 등록·감사는 같은 트랜잭션이다. 잘못된 등록은
  두 성공 예산을 소모하지 않는다. DCR 수명 연장은 유효한 토큰 교환과 같은 트랜잭션에서만
  남은 수명이 7일 미만이면 30일로 갱신한다. 익명 조회로는 수명을 늘릴 수 없다.
  30일 이상 사용되지 않은 등록만 만료된다.
- 실제 CloudTrail의 Cognito username은 가려질 수 있다. 이때 특정 username 인덱스로 끝내지
  않고 owner들을 재조정한다. 현재 enabled 상태뿐 아니라 로그인에서 기록한 계정 수정 revision을
  비교하므로 빠른 disable→enable도 이전 연결을 철회한다. 늦게 도착한 이전 revision은 무시하여
  더 최근 로그인/연결을 지우거나 revision을 되돌리지 않는다. 상태·epoch·감사는 원자적으로 변경한다.

실제 `/var/task` arm64 Python 3.14에서 자식 import/네트워크 fetch를 확인했고, 별도 CloudFront가
viewer가 보낸 `CloudFront-Viewer-Address`를 덮어쓰는 것도 확인했다. 실제 임시 Cognito 풀의
Disable/Enable/Delete CloudTrail 이벤트와 계정 수정 revision 경합을 검사했다. 검증 리소스는 모두
삭제했다. 운영 전환은 별도 릴리스 절차와 유지보수 창을 거치며 이 검증 작업에서 배포하지 않았다.

## 4차 검토 보완

상세 동작·실제 Cognito 검증은 [MCP-OAUTH-REVIEW-4-FIXES.md](MCP-OAUTH-REVIEW-4-FIXES.md)를 따른다.

- `/revoke`는 access JWT를 opaque refresh 길이 제한으로 중단하지 않는다. 유효한 access token의
  연결을 철회하고, 알려지지 않은 token에는 같은 200을 반환한다. 긴 refresh 요청 오류는 JSON이다.
- client ID의 등록 키 해시는 opaque secret의 256자 제한과 분리한다.
- 관리 API는 주 데이터 테이블의 사용자별 단일 실행 lease(60초)와 burst 8/분당 30회로 보호한다.
  알려진 throttle은 503/Retry-After이며 lease를 해제한다. 실행 여부가 불명확한 timeout만 lease를
  유지한다. API의 인증 테이블 금지 및 관리 Lambda의 분리된 동시성 2는 유지한다.
- API 환경에는 origin secret 원문 대신 digest만 둔다. 배포 전용 custom resource가 지정 버전의
  digest/VersionId만 반환하고, CloudFront와 API를 같은 버전에 묶는다. API에는 secret 읽기 권한을
  추가하지 않는다. App 스택 변경과 회전의 실제 보안 diff는 릴리스 때 확인한다.
- Q 닮은꼴/결합 문자와 예약 별칭 안내를 보완했고 Unicode 원본 URL을 18.0.0으로 고정했다.
- 실제 Cognito 관리형 로그인에서 같은 브라우저의 세션을 유지해도 prompt=login이 auth_time을
  갱신함을 확인했다. 임시 리소스는 모두 삭제했다.

## 5차 검토 보완

현재 브라우저 바인딩과 전체 원점 수신자의 digest 적용, report 회전 창, lease 해제 실패 보존,
leftovers 분류, Q 결합 문자 검사는 [5차 대응표](MCP-OAUTH-REVIEW-5-FIXES.md)를 따른다.
API·MCP·인가 함수 모두 같은 origin digest를 받으며 평문 origin secret은 Lambda 환경에서 제거한다.

## 6차 검토 보완

이름의 Q 꼬리와 원래 o 표기를 함께 검사한다. 복합 결합 문자와 고리 달린 O도 포함한다.
report/off 설정을 경보로 알리고, 미검증 원점 요청은 위조 viewer 주소와 무관한 공유 호출
제한을 사용한다. 회전 중 불일치한 정상 요청도 이 제한을 공유한다.
구현·검증 범위와 공개 DCR 정책 선택은 [6차 대응표](MCP-OAUTH-REVIEW-6-FIXES.md)를 따른다.
