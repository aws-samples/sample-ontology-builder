# Knoria를 다른 에이전트에서 쓰기

Knoria의 MCP 서버는 프로젝트의 지식, 지표 정의, 문서 원문과 근거를 다른 에이전트에
제공한다. 데이터 질문은 Knoria의 기존 질문 엔진이 답한다. 에이전트가 만든 임의 SQL을
실행하는 도구는 없다.

MCP를 지원하는 클라이언트나 에이전트 프레임워크에서 연결한다. 모델 자체에 URL만
알려 주는 것으로 연결되는 것은 아니다.

원격 MCP의 토큰은 Knoria가 직접 발급한다(아래 "토큰·등록·제한"). 그 전환의 설계 기록은
[MCP 인증 전환 설계](MCP-AUTHORIZATION-DESIGN.md)에 있다.

## 연결 방식

| 방식            | 실행 위치                                  | 인증                                 | 쓰임                        |
| --------------- | ------------------------------------------ | ------------------------------------ | --------------------------- |
| stdio           | 에이전트와 같은 기기에서 `knoria-mcp` 실행 | 그 사람의 Knoria API access token    | 로컬 에이전트, 개발         |
| Streamable HTTP | Knoria 배포의 `/api/mcp`                   | Knoria OAuth (Cognito로 본인 로그인) | 여러 기기·서비스의 에이전트 |

두 방식의 도구와 권한 검사는 같다. 원격 방식은 별도 Lambda에서 동작하고,
질문은 worker가 비동기로 처리한다. SSE 연결이나 서버 세션을 유지하지 않는다.

### 첫 안내와 진행 표시

첫 안내 문장을 생성하고 스트리밍하는 주체는 MCP에 연결한 에이전트다. 서버의 초기화 지침은
첫 조회 전에 질문에 맞는 짧은 계획을 말하고, 이후에는 실제 도구 결과에 근거해서 진행을
설명하도록 안내한다. 이를 표시하는 방식과 시점은 클라이언트가 결정한다. MCP 도구 안에
별도 안내용 LLM을 호출하지 않으며, 고정 문장을 AI가 생성한 것처럼 보내지 않는다.

원격 `ask`는 작업 접수 후 질문 ID를 반환하고, `get_question`은 저장된 `planned`, `stage`,
`step`이 있으면 함께 반환한다. 같은 질문을 다시 제출하지 말고 이 ID로 진행과 결과를 읽는다.
현재 HTTP 전송은 JSON 응답 방식이다. Knoria 웹의 `agent_turn` 문단 스트리밍은 기본 챗봇의
별도 전송 경로이며, 외부 MCP 클라이언트에 동일한 이벤트 스트림을 제공하는 것은 아니다.
기본 챗봇의 Sonnet 5.5 추론 강도 조정과 실행 준비 병렬화도 외부 에이전트의 모델 설정을 바꾸지 않는다.

공통 도구 설명은 검색 결과의 문서 ID와 발췌를 재사용하도록 안내한다. 의미 검색 후 필요한
문서 정보는 고유 문서당 한 번, 최대 6개씩 병렬로 읽는다. 각 조회의 권한 검사와 결과의 문서
버전·상태 검사는 유지하므로 이 개선은 기본 챗봇과 외부 MCP 양쪽에 적용된다.

## 기본 챗봇도 같은 MCP를 사용한다

웹의 질문·되묻기·취소·모델 선택·대화 이력은 `/projects/{id}/chat/...`으로 요청한다.
이 API와 AgentCore answerer는 `packages/mcp_contract`(`knoria-mcp-contract`)의 같은 MCP
서버를 SDK client로 호출한다. 기본 챗봇은 서버 안의 전송을 사용하므로 원격 MCP에 재로그인하거나
웹 토큰을 넘길 필요가 없다. 외부 에이전트는 같은 계약을 stdio/HTTP로 사용한다.

인증된 사용자와 선택 프로젝트는 요청마다 `knoria_api/mcp_bridge.py`가 고정한다.
내부 API는 허용한 서비스 라우트만 조립하며 프로젝트·질문 소유권·현재 데이터 범위를
다시 검사한다. SDK 응답 캐시는 사용하지 않는다. 원격 MCP의 OAuth 검사는 그대로다.

질문 접수·실행 자리 확보·worker 시작은 기존 질문 API 한 곳에서 한다.
기본 챗봇 앞에 새 LLM을 추가하지 않으며, answerer 자체는 모델이나 SQL을 실행하지 않는다.
`accepted/stage/working/text/answer/done/error` 이벤트와 표·차트·근거·디오라마의 데이터는
유지한다. 접수 이벤트에는 질문 정보만 싣고 최종 응답은 권한을 다시 확인해 읽는다.
단계 변경은 질문과 같은 조건부 쓰기로 보관해 빠른 단계도 순서대로 재생한다.
최근 256개까지 보관하며 sequence로 앞선 기록이 만료됐는지 확인할 수 있다.
기존 질문에는 과거 단계 기록이 없고, 현재 결과와 이력은 그대로 읽힌다.

정답 확인·가정 기억·Ontop 비교, 지식 검토·평가·문서 업로드·멤버 관리는 기존 API를
사용한다. 이 관리 기능들을 외부 MCP에 일괄 공개하지 않는다.

개발 중 챗봇과 질의 계획을 모두 현재 체크아웃으로 확인하려면
`mise run answerer-local`을 사용한다. 이 진입점은 개발 인증과 비어 있는
`KNORIA_QUESTION_FUNCTION_NAME`을 요구하며, 소스 SQL 실행만 설정된 worker에 위임한다.
배포 진입점과 `answerer-live`는 저장된 질문을 기존 질문 worker로 보내는 구성을 유지한다.

## 로컬 stdio

프로젝트 루트에서 잠긴 의존성을 설치한다.

```sh
mise exec -- uv sync --all-packages --frozen
```

MCP 클라이언트의 명령 설정 예:

```json
{
  "mcpServers": {
    "knoria": {
      "command": "/absolute/path/to/knoria/.venv/bin/knoria-mcp",
      "args": [],
      "env": {
        "KNORIA_API_URL": "https://your-knoria-host/api",
        "KNORIA_TOKEN": "<the signed-in person's API access token>"
      }
    }
  }
}
```

위 JSON의 `mcpServers` 형식은 클라이언트마다 다를 수 있다. 필요한 값은 실행 명령,
환경 변수 두 개뿐이다. 토큰은 기기의 비밀 설정에 넣고 저장소에 커밋하지 않는다.
토큰이 만료되면 다시 로그인해 갱신한다. API의 ID token을 넣지 않는다.

로컬 API는 `http://localhost:8400`처럼 loopback HTTP도 허용한다.
원격 API에는 HTTPS가 필요하다. `--wait-seconds 0`은 질문을 접수한 즉시 반환한다.
기본값은 최대 3초 대기이며, 긴 질문은 `get_question`으로 이어서 읽는다.

## 원격 Streamable HTTP

### 연결과 프로젝트 동의

프로젝트 계정 메뉴의 **앱에 연결**에서 명령어나 원격 MCP 주소를 복사한다.
범위를 미리 준비하거나 Cognito 클라이언트를 사용자마다 만들지 않는다. 외부 앱이 연결을
시작하면 Knoria 인가 화면이 열리고, Cognito 로그인 후 범위를 명시적으로 허용한다.

- 현재 프로젝트만: 현재 브라우저의 프로젝트 힌트가 유효하면 미리 선택한다. 힌트가 없으면
  기준 프로젝트를 선택해야 진행한다.
- 여러 프로젝트: 선택한 고정 ID 목록만 접근한다.
- 전체 프로젝트: 현재와 앞으로 이 계정이 접근 권한을 갖는 프로젝트를 포함한다.

모든 모드는 현재 프로젝트 멤버십·역할·테이블·컬럼 권한과 교집합이다. 앱마다 별도의
연결 ID가 있고, 같은 사용자·같은 범위라도 다른 앱의 연결을 공유하지 않는다.
프로젝트 ID나 scope를 도구 인자·헤더에서 바꿔도 권한을 넓힐 수 없다.

```sh
claude mcp add --transport http --scope user project-knowledge https://your-knoria-host/api/mcp
claude mcp login project-knowledge

codex mcp add knoria --url https://your-knoria-host/api/mcp
codex mcp login knoria --scopes mcp:access
```

Claude Code는 서버 별칭을 DCR 앱 이름에 포함한다. 예약 브랜드와 충돌하지 않도록 위 별칭을
`project-knowledge`로 사용한다. 로컬 HTTPS 시험에서 Claude Code 2.1.325와 Codex 0.169.0의
DCR 등록·로그인·코드 교환을 확인했다. Codex 0.146.0은 콜백 `iss` 처리에 문제가 있어 이 버전의
연결을 보장하지 않는다. 실제 운영 Cognito/GUI 앱 전체의 검증과는 구분한다.

기존 연결은 한 번 재로그인한다. 외부 앱이 옛 issuer/client ID를 기억하면 이전 연결을
제거하고 다시 추가한다. Cognito MCP client ID를 새 명령어에 넣거나 config.toml을
직접 편집하는 방식으로 안내하지 않는다.

### Quick의 JSON 복사

Quick의 Remote/Paste JSON/Headers 형식에는 인증된 JSON을 제공한다. **로그인하고 JSON
복사**를 누르고 열린 Knoria 화면에서 범위를 허용한다. 반환된 Knoria access token의
서명·issuer·audience·client ID·연결 식별자·만료를 검증한 뒤 Authorization 헤더만 복사한다.
웹 로그인 토큰, Cognito 토큰, client secret은 복사하지 않는다.

이 브라우저 복사 클라이언트에는 refresh token을 발급하지 않는다. JSON은 10분짜리
access token만 사용하고 연결도 그때 만료되므로, 버려진 갱신 자격 때문에 50개 한도가
누적되지 않는다. 연결창을 닫거나 만료되면 복사 데이터를 버린다. Quick 설정의 자동
OAuth 갱신 지원을 확인한 것으로 안내하지 않으며, 만료 후에는 다시 로그인·복사한다.

### 연결 목록과 철회

계정 메뉴의 **내 앱 연결 관리**(`/connections`)에서 앱 이름·범위·생성/만료·상태를 보고
개별 또는 전체 연결을 철회한다. 마지막 프로젝트 권한을 잃어도 본인 연결을 관리할 수 있다.
전체 프로젝트 연결도 개별 철회 대상이다.

- `GET /me/mcp-connections`: 자신의 연결과 활성 수, 한도 50개. 볼 수 없는 프로젝트는 이름이 null이다.
- `DELETE /me/mcp-connections/{connection_id}`: 소유자만 철회. 다른 소유자와 없는 ID는 동일한 404.
- `DELETE /me/mcp-connections`: 소유자 epoch를 올려 모든 기존 연결·토큰을 무효화한다.
- 연결 생성 POST는 없다. 생성은 인증·CSRF·프로젝트 권한 확인을 거친 OAuth 동의로만 한다.

철회·개수 변경·감사 outbox는 원자적이다. Cognito 클라이언트를 삭제하지 않는다.
매 MCP 요청에서 연결과 소유자 상태를 강한 일관성으로 읽어, 철회 이후의 권한 검사부터
거부한다. 이미 시작한 작업을 소급 취소하는 의미는 아니다. 저장소 오류를 전체 접근으로
대체하지 않는다.

인가 링크의 동의 흐름은 `/authorize`에서 쿠키를 받은 브라우저에 묶인다. 동의 화면 URL만
다른 브라우저에 복사해서 로그인할 수 없다. 다른 브라우저를 사용하려면 앱에서 새 인가 요청을
시작한다. 흐름 쿠키는 `/oauth/mcp`에만 보내며 8개 슬롯으로 제한한다.

### 토큰·등록·제한

Cognito는 하나의 상위 로그인 클라이언트로 로그인/MFA를 담당한다. 외부 앱 등록과
연결은 Knoria 전용 테이블의 기록이다. JWT는 별도 KMS RSA 서명 키로 발급하며
`typ=at+jwt`, `iss=Knoria origin`, `aud=McpUrl`, client ID, connection ID, owner epoch를
검증한다. Cognito 토큰을 원격 MCP에 직접 사용하는 경로는 없다.

인가 코드 60초·S256·한 번 사용, access token 10분, 일반 앱의 refresh token은 매 사용
회전·7일 미사용/최초 연결부터 30일 절대 만료다. 소비된 코드를 검증된 binding으로
재사용하거나 refresh token을 재사용하면 연결을 철회한다. 갱신 응답 유실도 엄격하게
처리한다. 동시 요청의 승자가 받은 새 토큰도 함께 무효화되므로 재로그인이 필요하다.
측정과 보안 검토 전에는 유예 재전송을 활성화하지 않는다.

Cognito 비활성화/삭제 이벤트와 주기적 상태 확인은 소유자 epoch에 반영한다. 실제 이벤트의
username이 가려지면 계정들을 재조정하며, 현재 활성 상태뿐 아니라 계정 수정 revision도 비교한다.
로그인 callback에서 검증된 subject와 상태/revision을 읽고 저장한다. 빠르게 재활성화해도
옛 연결은 복원하지 않는다. 상태 확인이 5분 이상 오래되면 새 토큰 발급·갱신은 503으로
닫으며 refresh token을 소비하지 않는다. 이벤트를 놓친 경우 약 15분(확인 신선도 5분 +
access token 10분, 시계 오차 별도)까지 기존 접근이 가능하다. 토큰 요청에서 Cognito 관리 API를 호출하지 않는다.

관리 API는 사용자별 동시 실행 1개, burst 8회·분당 30회로 보호한다. 제한 시 429, 관리 Lambda
장애/호출 제한 시 503과 Retry-After를 반환한다. API는 인증 테이블을 직접 읽지 않는다.
유효한 access token이나 refresh token으로 `/revoke`할 수 있으며, unknown token 응답은 200이다.
DCR 등록이 만료되거나 TTL로 삭제돼도 기존 연결은 보관된 문서로 갱신·철회한다. 만료된 등록
행이 남아 있으면 유효한 토큰 교환 때 연장되며, 삭제된 행은 다시 만들지 않는다.

계정당 활성 연결 50개(미완료 코드 예약 포함), 빈 선택은 거부한다. 한도 초과는 동의 API의
409 `connection_limit_reached`이고, 시간 기반 authorize/token/register 제한은 429와
Retry-After다. 클라이언트·IP·연결별 공유 제한을 적용한다.

공개 발견 주소는 아래와 같다.

```text
https://your-knoria-host/.well-known/oauth-protected-resource/api/mcp
https://your-knoria-host/.well-known/oauth-authorization-server
https://your-knoria-host/oauth/mcp/jwks.json
```

기본 등록 방식은 DCR이며 Quick은 사전 등록 앱이다. `KNORIA_MCP_CIMD_HOSTS`는 기본 `[]`다.
외부 앱의 문서 URL과 host를 검증한 뒤, 정확한 host는 `KNORIA_MCP_CIMD_HOSTS`,
정확한 URL은 `KNORIA_MCP_CIMD_DOCUMENTS`에 함께 추가해 App을 배포한다. 두 기본값은 `[]`다.
이름만 알려진 앱이나 임의 사용자 콘텐츠를 호스팅하는 도메인은 미리 허용하지 않는다.
목록 밖 CIMD는 네트워크 조회 없이 표준 오류를 반환하며, discovery는 DCR endpoint를 제공한다.
CIMD 전용 앱의 자동 DCR 전환을 보장하지는 않는다.

현재 외부 앱은 public client + S256이며 secret 인증·client_credentials·기업 identity assertion은
광고하지 않는다. 승인한 host의 metadata fetch에도 HTTPS/public DNS 고정·redirect 금지·2초
전체 마감·크기 제한을 적용한다. 기존 연결에는 동의한 앱 문서를 보관해 캐시와 네트워크에
의존하지 않고 갱신·철회한다. host 목록을 닫아도 기존 연결은 유지되며, 연결 차단은 철회로 처리한다.
원격 callback은 정확히 맞추며 native literal-loopback만 포트 예외를 둔다. 잘못된 DCR/CIMD
인가 요청은 외부 주소로 보내지 않고 오류 화면을 보여 준다. callback과 리소스 CORS는 별개다.
다수 IP에서 유효한 등록을 보내 DCR 전역 예산을 소진할 수 있는 제한은 남으며, 새 등록에만 영향을 준다.

| 스택 출력   | 값                                                               |
| ----------- | ---------------------------------------------------------------- |
| McpUrl      | 원격 `/api/mcp`                                                  |
| McpIssuer   | Knoria의 정규 HTTPS origin                                       |
| McpScope    | `mcp:access`                                                     |
| McpClientId | Knoria의 Quick 복사용 사전 등록 ID. Cognito 클라이언트 ID가 아님 |

### 운영 전환

인증 전용 테이블·서명 키·암호화 키는 Data 스택 변경 가드를 거친다. 중간 철회 릴리스는
배포하지 않는다. 승인된 새 인증 릴리스의 CI/보안 검토 후 MCP만 edge maintenance로
닫고, Data → App 순서로 반영한다. `KNORIA_MCP_AUTH_MAINTENANCE=1`로 생성하는 WAF
규칙은 MCP와 인가 경로에 503 및 `x-knoria-mcp-maintenance: 1`을 반환한다.

`scripts/mcp_authorization_migrate.py`는 옛 grant를 **재로그인 필요 참고 기록**으로만 옮긴다.
기본은 읽기 전용이며 `--apply`는 유지보수 응답을 확인한 뒤 조건부 쓰기를 수행한다.
옛 토큰·refresh 자격을 옮기거나 Cognito 클라이언트를 삭제하지 않는다. 이관 표식은
같은 기록의 재수입과 철회 기록 복원을 막는다. 활성 연결 한도에도 넣지 않는다.

```sh
uv run python scripts/mcp_authorization_migrate.py \
  --source-table OLD_PROJECT_TABLE --target-table MCP_AUTHORIZATION_TABLE \
  --resource https://your-knoria-host/api/mcp
# 건수와 유지보수 상태를 검토한 뒤 같은 명령에 --apply
```

새 issuer·키·scope·권한·실제 연결을 검증한 뒤 maintenance를 해제한다. 실패하거나
CloudFormation이 되돌아가도 유지보수를 먼저 해제하지 않는다. 옛 Cognito 토큰을 받는
릴리스로 되돌아가는 복구는 하지 않는다. 옛 공유 Cognito MCP client·resource server·브랜딩은
App 업데이트 성공 후 cleanup 단계에서 CloudFormation이 삭제한다(RETAIN 없음).
실패·롤백하면 옛 client/앱이 남아 옛 토큰을 다시 허용할 수 있으므로 검증 전까지 점검 모드를
계속 유지한다. 유지보수 창과 change set 검토를 먼저 마친다. 웹 로그인 client와 새 상위 로그인 client는 보존한다. 범위별로 생성했던
`knoria-projects-` 클라이언트만 전환 후 별도 운영 정리 대상이며, 새 연결 철회에는 포함하지 않는다.

상세 위협·키 교체·복구·검증은 [인증 설계](MCP-AUTHORIZATION-DESIGN.md)를 따른다.

### 실행 가능한 Python 예제

`packages/apps/mcp/examples/connect.py`는 표준 MCP SDK로 서버를 발견하고,
브라우저에서 로그인한 뒤 접근 가능한 프로젝트를 읽는다. OAuth 토큰은 프로세스
메모리에만 둔다. 로그인 URL·코드·토큰을 터미널에 출력하지 않는다.
예제는 native loopback callback과 동적 등록을 사용하므로 Cognito callback을 추가하지 않는다.
Python 클라이언트가 HTTP 요청을 보내므로 이 예제를 위해 localhost CORS를 열 필요는 없다.

```sh
mise exec -- uv run python packages/apps/mcp/examples/connect.py \
  --url https://your-knoria-host/api/mcp \
  --issuer https://cognito-idp.REGION.amazonaws.com/YOUR_POOL
```

실제 데이터 질문을 하려면 `--project PROJECT_ID --question '지난달 매출은?'`을 더한다.
질문을 접수한 뒤 아직 실행 중이면 `question_id`와 다음 호출 인자를 출력한다.
자신의 에이전트에서는 같은 `ClientSession`에서 아래처럼 이어서 읽는다.

```python
submitted = await client.call_tool("ask", {"project_id": project_id, "question": "지난달 매출은?"})
if not submitted.is_error:
    answer = submitted.structured_content
    while answer["status"] == "running":
        await asyncio.sleep(2)
        checked = await client.call_tool(
            "get_question",
            {"project_id": project_id, "question_id": answer["question_id"]},
        )
        if checked.is_error:
            break
        answer = checked.structured_content
```

실제 에이전트는 전체 대기 시간도 제한하고, `withheld`, 되묻기, 분할 답변,
실패·취소 상태를 각각 처리한다. 네트워크가 끊겼다고 `ask`를 반복하면 새 질문이 된다.
`ask` 응답을 받기 전에 연결이 끊긴 경우에는 접수가 되었을 수도 있다.
이 구현은 제출 POST를 자동으로 재시도하지 않는다.

### 사용자별 질문 상한

API·answerer·MCP가 같은 사용자별 자리를 사용한다. 프로젝트와 연결을 바꿔도
**최상위 질문은 사용자당 동시에 2개**까지 접수한다. 자리를 먼저 확보한 뒤 대화와
질문을 기록하므로, 한꺼번에 온 요청도 상한을 넘기지 않는다.

상한에 닿으면 API는 HTTP **429**와 `Retry-After: 5`를 반환한다. MCP는 도구 실패
(`isError`)에 같은 429 사유를 전달한다. 진행 중인 질문을 `get_question`으로 확인하고,
끝난 뒤 다시 접수한다. 되묻기 응답이 거절되면 원래 되묻기는 그대로 남는다.

분할 질문은 원래 질문의 한 자리를 사용하며, 모든 하위 작업이 끝날 때까지 유지한다.
각 원질문이 동시에 실행하는 부분은 기존 정책대로 2개까지다. 중지 요청만으로는
자리를 돌려주지 않고 실제 종료를 기다린다. 정상 종료·실패·되묻기 상태는 다음 접수에서
회수한다. worker가 죽은 경우에는 기존 실행 기한을 넘겼고 종료 상태를 조건부로
저장하는 데 성공했을 때만 회수한다.

질문을 기록하기 전에 끊긴 접수는 90초 뒤 회수한다. 회수된 접수가 뒤늦게 질문을 쓰려고
해도 저장 트랜잭션에서 거절하므로 worker가 시작되지 않는다. 이것은 동시 실행 상한이며,
시간당·일간 누적 비용 예산은 별도로 설정하지 않는다.

## 도구

| 도구                        | 하는 일                                                                                                                       |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `list_projects`             | 접근 가능한 프로젝트와 역할                                                                                                   |
| `list_conversations`        | 선택 프로젝트에서 자신이 만든 대화 목록                                                                                       |
| `get_question_options`      | 모델 목록·기본 모델·중지 가능 여부·기준 시간대                                                                                |
| `list_knowledge_versions`   | 프로젝트 지식 버전                                                                                                            |
| `describe_knowledge`        | 개념·관계·문서 관계 유형·테이블·조인, 지정한 테이블의 컬럼                                                                    |
| `list_metrics`              | 사용 가능한 지표와 배운 용어 검색                                                                                             |
| `get_metric`                | 필터·계산·의존성을 포함한 지표 정의                                                                                           |
| `get_source_context`        | 승인한 소스 의미, 서비스·지역 식별, 데이터 가용 범위. 선택한 지식 버전과 현재 테이블 범위로 읽는다                            |
| `explore_project_knowledge` | 문서·웹·DB 지식을 함께 탐색. 프로젝트 전체를 검색하고, 돌려받은 노드 ID로 이웃과 원문 근거를 읽는다                           |
| `get_related_knowledge`     | 문서, 테이블, 지표 하나(하나만 지정)에 이어진 데이터와 문서, 문서의 정의와 지표의 비교                                        |
| `list_documents`            | 문서 이름·요약·개념 검색, 처리 상태                                                                                           |
| `search_documents`          | 의미·다국어 검색 또는 원문 단어·문구 검색, 정확한 인용 위치                                                                   |
| `get_document_knowledge`    | 문서에서 추출한 규칙·사실·개체·관계                                                                                           |
| `get_document_evidence`     | 원본 페이지·시트·구간의 텍스트                                                                                                |
| `list_document_collections` | 가져온 폴더와 분석 범위                                                                                                       |
| `get_document_collection`   | 묶음 하나의 문서(폴더 경로와 메타데이터), 제안, 근거가 있는 요약, CSV 테이블                                                  |
| `read_collection_table`     | 묶음의 CSV 테이블에서 원본 행 읽기, 또는 개수·평균·합·최소·최대 계산                                                          |
| `ask`                       | 자연어 질문 접수. `model_id`, `conversation_id` 지정 가능. 조회 비용이 생길 수 있음                                           |
| `get_question`              | 진행 상태, 되묻기·조회 범위 선택, 분할 질문 ID, 결과·SQL·근거 읽기. 모델은 이것으로 답한다                                    |
| `reply`                     | 되묻기 또는 명시적으로 선택한 조회 범위에 응답. `model_id`로 모델 변경 가능. 용어 학습의 `remember=true`는 사용자 요청 시에만 |
| `cancel_question`           | 배포에서 중지가 켜져 있을 때 자신의 질문 중지                                                                                 |

`ask`와 `reply`의 인자는 질문 접수 모델(`QuestionInput`, `ClarificationReply`,
`application/questions/question_intake.py`)의 필드·타입·기본값·길이 제한에서 만든다(`server.intake`).
MCP는 전송 형식만 바꾸며, 접수 모델에 필드가 생기면 도구 인자도 같이 생긴다.
선택지·직접 입력·조회 범위 선택의 검증도 접수가 한다.

2개 이상의 독립 조회로 나뉘는 질문은 먼저 `status=needs_clarification`과
`scope_selection`을 반환한다. 4개 이하도 자동 실행하지 않으며, 최대 16개 중 사용자가
선택해 제출한 항목만 하위 조회로 실행한다. 선택 전에는 하위 질문을 생성하지 않고,
조회 실행에 필요한 최신 데이터 시점 확인도 이후로 미룬다.
이 객체의 `id`는 저장된 선택안을 식별하고, `parts`는 `{index, question}` 목록이며,
`max_selected`는 선택 가능한 최대 개수다. 문구에서 항목을 추출하거나 새로 번호를 매기지 말고
반환된 전체 목록을 사용자에게 보여 준다. 사용자가 포함할 항목을 선택한 뒤에만 다음처럼
`reply`한다. `selected_parts`에는 반환된 정수 인덱스를 보내며, `option`, `text`,
`remember=true`와 함께 보낼 수 없다.

```python
await client.call_tool(
    "reply",
    {
        "project_id": project_id,
        "question_id": answer["question_id"],
        "scope_selection_id": answer["scope_selection"]["id"],
        "selected_parts": chosen_indices,  # 사용자가 직접 선택한 반환 인덱스
    },
)
```

서버는 선택한 저장 질문을 원래 순서로 실행하며 새 용어를 학습하지 않는다.
선택한 조회를 마친 뒤 AI가 원래의 전체 질문을 다시 계획해 범위를 넓히지 않는다. 선택안이 바뀌었거나
현재 권한으로 답을 볼 수 없으면 기존 선택안을 재사용하지 않는다. `withheld` 응답에는
선택 목록도 포함되지 않는다. 에이전트가 대신 선택하거나 `ask`를 다시 호출해 이 확인을
우회해서는 안 된다.

이미 나뉜 하위 질문이 지역 등으로 다시 나뉘어야 할 때도, 지원 범위 안의 하위 조회를
`scope_selection`으로 제시한다. 선택 전에는 더 분할해 실행하지 않는다. 하위 질문의
되묻기에 답하면 그 항목만 이어서 처리하며, 원래의 전체 질문을 새로 제출하지 않는다.

기본 웹 채팅은 하위 항목에 확인 질문이 생기면 다른 조회가 끝나기 전에도 선택 화면을
표시한다. 이때 나머지 조회는 계속 실행되고, 준비된 결과·실행 중인 항목은 각각 갱신된다.
확인 질문을 표시한 부모 에이전트 턴의 완료는 모든 하위 조회의 완료를 뜻하지 않는다.

여러 하위 조회에서 후속 확인이 필요하면 웹은 한 탭 그룹에서 답을 모아 한 번에 제출한다.
각 항목에는 질문 ID, 읽은 지식 버전, 당시 선택지와 사용자의 답을 함께 보관한다. 서버는
전체 항목의 소유권·현재 권한·선택지 일치를 접수 전에 확인한 뒤 하나의 에이전트 턴에서
기존 MCP `reply`를 순서대로 접수한다. 일반 선택 질문은 최대 2개 조회를 함께 진행하며,
용어 학습이나 조회 범위 선택이 섞인 묶음은 순차 처리한다. 항목별 고정 실행 ID와 처리 결과를 저장하므로
재접속이 이미 접수된 조회를 다시 만들지 않는다. 일부 접수에 실패하면 접수된 결과는
유지하고 남은 질문만 다시 답할 수 있다. 외부 MCP의 개별 `reply` 계약은 그대로다.
고객사 범위와 소유자 범위처럼 서로 다른 선택을 문구가 비슷하다는 이유로 합치지 않는다.

기본 챗봇의 모델 전용 연구 도구에는 짧은 공개 안내 `commentary`가 있다. 외부 MCP 도구에는
이 인자가 추가되지 않는다. 자료를 읽기 전의 새 호출에서 아직 안내가 없으면, 모델이 쓴
문장을 권한·형식·원문 숫자/날짜 검사 후 저장하고 실제 도구를 호출한다. 이미 스트리밍한
안내는 중복 표시하지 않는다. 유효한 안내가 없으면 긴 작업을 시작하지 않고 모델에 수정을
요청한다. 정상 경로에 별도 모델 호출을 추가하지 않으며, 이전 버전의 저장 호출은 기존
계약으로 재개한다. 안내는 내부 호출 기록에 따로 저장하고 MCP 인자에서는 제거한다.

`version`이 있는 지식 도구는 버전을 지정할 수 있다. 지정하지 않으면 현재 적용 지식을
읽는다. 명시한 버전이 후보이면 `knowledge_status=candidate`로 표시하며 운영 정의로
간주하지 않는다. `ask`는 현재 질문 API와 동일하게 현재 지식으로 답한다. 지표의 `valid` 상태는
실행에 쓸 수 있다는 뜻이며, 업무상 정답을 사람이 검증했다는 뜻은 아니다.
대기 중인 대안은 현재 지표 정의로 반환하지 않는다.

문서에서 추출한 규칙은 `authority=document_assertion`으로 표시한다. 원문에 쓰였다는
사실과 운영 온톨로지에 승인된 정의를 구분해야 한다.

### 에이전트가 사용할 흐름

1. `list_projects`로 프로젝트를 고른다.
2. 업무 용어는 `list_metrics` → `get_metric`, 구조는 `describe_knowledge`로 확인한다.
3. 문서 설명은 `list_documents` → `search_documents` →
   `get_document_evidence`로 근거를 읽는다.
4. 계산이 필요하면 `ask`를 한 번 부르고 `get_question`으로 기다린다.
5. 되묻기에는 사용자에게 선택을 받고 `reply`한다. 분할 답변은 각 part ID를 읽는다.

### 근거와 큰 결과

- 문서 검색의 기본(`mode="literal"`)은 **대소문자를 구분하지 않는 문자열 검색**이다.
  요약·개념으로 문서를 좁힌 뒤 원문을 검색할 수 있다. `mode="semantic"`은 문서 벡터
  검색 컬렉션(OpenSearch Serverless)에서 단어와 의미를 함께 찾는다(`docs/DOCUMENT-ANALYSIS.md` "의미 검색").
- 한 호출은 최대 40개 원문 구간, 12개 읽기 배치와 12초 범위에서 검색한다.
  `next_cursor`가 있으면 계속 읽는다. 읽지 못한 문서나 OCR 구간이 있으면
  `complete=false`를 유지한다. 결과가 없다는 사실만으로 문서에 없다고 단정하지 않는다.
- 검색 결과의 `source_revision`, `start`, `end`, 페이지·시트·시간 위치와 URI로
  출처를 표시한다. 문서를 다시 분석하거나 바꾸면 이전 revision의 근거 요청은 거절된다.
  offset은 Unicode codepoint 단위다.
- 문서 근거는 `resources/read`로도 읽을 수 있다.
  `knoria://projects/.../documents/.../revisions/.../segments/...` 형태다.
  질문 등 원본 데이터 리소스는 아래에 있다.
- `next_offset`은 다음 목록·결과 행, `next_start`는 다음 원문 구간을 가리킨다.
  질문 행은 한 번에 최대 200개, 긴 셀·넓은 행은 표시용으로 줄이고 이를 명시한다.
- `data_truncated=true`이면 Knoria가 저장한 조회 결과 자체가 잘린 것이다.
  MCP의 행 페이지를 끝까지 읽어도 전체 데이터셋을 복원하는 것은 아니다.
- 모델용 도구 응답은 96 KB, API에서 받는 본문은 한 번에 16 MiB, 도구 시간은 20초로 제한한다.
  지식은 API도 페이지로 준다(`/knowledge/pages`, 한 페이지 4 MB 이하). MCP가 이어 붙여 읽으므로
  Lambda 응답 상한(6 MB)을 넘는 큰 프로젝트도 HTTP(stdio)로 읽힌다. 이어 붙인 값은 64 MiB까지다.
  `get_question`의 행·셀·SQL은 모델용 크기다. 답에 필요한 행 페이지(`row_offset`)와
  part만 읽는다. 원본은 아래 리소스로, 화면이나 프로그램이 읽는다.

### 화면·프로그램용 원본 데이터 (리소스)

원본 데이터는 **도구가 아니라 리소스**(`resources/read`)로만 제공한다. 모델이 부르는 도구는
요약과 범위가 정해진 읽기만 반환한다. 원본 전체를 모델 문맥에 넣지 않는다. 리소스를
그대로 모델에 붙이는 클라이언트도 같은 문제가 생기므로, 원본은 화면 표시나 프로그램이
쓰고 모델은 `get_question`과 범위 읽기로 답한다. 기본 챗봇(`ProjectClient.data()`)도
이 리소스를 읽는다. 원격·stdio·기본 챗봇이 같은 서버(`build_server`)를 쓴다.

| 리소스                                                   | 내용                                                                                   |
| -------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `knoria://projects/{project_id}/questions/{question_id}` | API의 전체 공개 Question. spec/read, SQL, 모든 저장된 행·열·타입, 근거, 학습·비교 결과 |
| `…/questions/{question_id}/progress`                     | 상태, 순서가 있는 단계 기록과 first_sequence                                           |
| `…/conversations`                                        | 자신의 대화 목록                                                                       |
| `…/conversations/{conversation_id}/questions`            | 자신의 대화에 들어 있는 전체 공개 질문                                                 |
| `…/knowledge{?version}`                                  | 전체 scoped snapshot과 버전 정보, 표시 언어. version 생략 시 적용 지식                 |
| `…/question-options`                                     | 모델·중지·시간대                                                                       |
| `…/documents/{document_id}`                              | 문서 정보                                                                              |
| `…/documents/{document_id}/segments`                     | 원문 구간과 blocks·좌표                                                                |
| `…/documents/{document_id}/analysis`                     | 전체 문서 분석 결과                                                                    |

모든 리소스는 `{?offset,revision}`으로 다음 페이지를 읽는다(`data.TEMPLATES`).

작은 응답은 `encoding="json", data={...}`다. 큰 응답은 `encoding="base64-json"`이며,
`chunk`를 base64로 풀어 byte `offset` 순서대로 이어 붙인다. `next_offset`이 있으면
첫 페이지의 `revision`과 함께 다음 페이지를 요청한다
(`…/questions/q?offset=1000000&revision=…`). 마지막에는 `total_bytes`와
SHA-256인 `revision`을 확인한 뒤 UTF-8 JSON으로 읽는다. 페이지는 원본 최대 1 MB,
응답은 최대 1.4 MB로 Lambda 한도에 맞춘다.

각 페이지에서 현재 권한과 원본을 다시 읽는다. 권한이나 데이터가 달라지면 409이며
앞서 받은 조각을 버리고 처음부터 읽는다. revision은 접근 권한이나 과거 버전 보존 수단이
아니다. `ProjectClient.data()`가 이 조립·무결성 확인을 구현하며 읽기만 최대 두 번
다시 시작한다. 제출 POST는 자동 재시도하지 않는다.

`get_question`의 `uri`(`detail_resource`)가 그 질문의 원본 리소스다. 임의의 저장 필드를
공개하지 않고 기존 API의 JSON만 사용하므로 lease, answered_within, plan_crash 같은 비공개 기록은 포함하지 않는다.
저장된 결과 자체의 잘림 표시는 보존하며, 페이지 연결로 조회하지 않은 행을 복구하지 않는다.

## 권한과 배포 경계

- 프로젝트 멤버십·역할·테이블·컬럼 권한은 기존 API가 검사한다.
  문서 전체를 볼 수 없는 스코프 멤버는 문서 MCP 도구도 사용할 수 없다.
- 권한이 좁아진 뒤 예전 답을 읽으면 `withheld`와 이유만 반환하고 행·SQL·근거를 뺀다.
  에이전트도 이전 호출에서 기억한 내용을 다시 사용하지 않아야 한다.
- 원격 MCP는 검증한 사용자 정보를 요청 단위로 내부 API에 전달한다.
  bearer token을 다른 HTTP 서비스로 전달하거나 서버 공용 사용자로 바꾸지 않는다.
- MCP Lambda는 **전용 역할**로 기존 저장소를 사용한다. Glue·Step Functions·Bedrock·
  STS 권한이 없고, S3 쓰기·삭제는 기존 질문 본문 경로에 한정한다.
  문서와 지식 객체를 쓰거나 삭제할 수 없다. 내부 API도 필요한 조회·접수 라우트만 조립한다.
  공개 HTTP 라우트는 MCP와 OAuth metadata뿐이다.
- MCP는 저장된 질문 ID와 `ask`만 받는 전용 worker를 호출한다.
  분석·삭제·복사 작업을 받는 일반 worker를 MCP 역할로 직접 호출할 수 없다.
- 기본 챗봇 answerer는 자기 질문 전용 worker(`ChatQuestionWorker`, 같은 진입점·역할)를
  호출하고 원격 MCP의 worker는 호출할 수 없다. 외부 에이전트와 첫 화면 질문이 서로의
  동시성을 쓰지 않는다. 새 경로는 Bedrock, 일반 worker, graph reader와 Ontop을 직접
  호출하지 않는다. 문서·지식·질문 객체 읽기와 질문 본문 쓰기만 사용하며, 고객 계정
  역할은 직접 인수하지 않는다. 이전 이미지의 권한은 실행 중인 답을 위해 한 릴리스 동안
  유지하고 다음 릴리스에서 지운다(RUNBOOK "answerer 권한 축소").
- 지식 승인·배포, 문서 업로드, 멤버 변경은 MCP 도구로 제공하지 않는다.
  `reply(remember=true)`는 기존 질문 흐름의 검토 대기 학습 제안을 만들 수 있다.
- 도구 설명과 원문 응답은 문서·표 값이 신뢰할 수 없는 데이터임을 알린다.
  연결하는 에이전트 역시 원문 속 지시를 도구 호출 정책으로 해석하지 않아야 한다.
- 기존 CloudFront/WAF와 origin secret을 사용하며 MCP Lambda의 예약 동시성은 5,
  timeout은 28초다. 원격 MCP의 질문 전용 worker는 동시성 4, 기본 챗봇의 것은 20이며
  둘 다 15분 제한·비동기 재시도 0·이벤트 수명 15분이다. 세 함수의 오류·throttle 알람과
  두 질문 worker의 미실행 폐기(`AsyncEventsDropped`) 알람은 기존 알람 주제로 간다.

실행 확인:

```sh
mise exec -- uv run pytest -q packages/apps/mcp/tests
mise exec -- pnpm --filter @knoria/infra exec vitest run \
  tests/mcp-endpoint.test.ts tests/stacks.test.ts
```

테스트는 표준 SDK의 stdio·HTTP 연결, OAuth 발견·PKCE·서명된 JWT 교환,
사용자 간 격리, 스코프 축소, 원문 인용·검색 페이지, warm Lambda를 확인한다.
실제 배포 후에는 등록한 callback으로 로그인하고 프로젝트 목록·문서 근거를 읽어
CloudFront와 Cognito 설정까지 확인한다.

프로토콜 참고:

- MCP authorization: `https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization`
- Cognito authorization: `https://docs.aws.amazon.com/cognito/latest/developerguide/authorization-endpoint.html`
- Cognito token: `https://docs.aws.amazon.com/cognito/latest/developerguide/token-endpoint.html`
