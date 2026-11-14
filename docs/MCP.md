# Knoria를 다른 에이전트에서 쓰기

Knoria의 MCP 서버는 프로젝트의 지식, 지표 정의, 문서 원문과 근거를 다른 에이전트에
제공한다. 데이터 질문은 Knoria의 기존 질문 엔진이 답한다. 에이전트가 만든 임의 SQL을
실행하는 도구는 없다.

MCP를 지원하는 클라이언트나 에이전트 프레임워크에서 연결한다. 모델 자체에 URL만
알려 주는 것으로 연결되는 것은 아니다.

## 연결 방식

| 방식 | 실행 위치 | 인증 | 쓰임 |
|---|---|---|---|
| stdio | 에이전트와 같은 기기에서 `knoria-mcp` 실행 | 그 사람의 Knoria API access token | 로컬 에이전트, 개발 |
| Streamable HTTP | Knoria 배포의 `/api/mcp` | MCP 전용 Cognito OAuth 로그인 | 여러 기기·서비스의 에이전트 |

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

### 연결별 프로젝트 접근 범위

연결 화면에서 현재 프로젝트만(기본값), 선택한 여러 프로젝트, 계정이 접근할 수 있는
전체 프로젝트 중 하나를 선택한다. 기존 외부 앱 연결은 새 설정으로 갱신해야 한다.
제한된 연결은 웹 로그인 사용자의 프로젝트 권한을 확인한 뒤 별도의 공개 OAuth client ID를
발급하며, 사용자와 고정된 프로젝트 목록을 서버에 저장한다. 같은 사용자·같은 목록은 재사용한다.
MCP 서버는 서명된 토큰의 client ID와 사용자를 이 기록에 대조하고, 프로젝트 목록을
필터링하며 범위 밖 도구 호출·리소스 읽기·질문을 403으로 거절한다. 토큰을 갱신해도
client ID가 바뀌지 않으므로 제한이 유지된다. 프로젝트의 기존 역할·자료 범위 검사도 적용된다.

`POST /projects/{project_id}/mcp-connections`는 인증된 웹 세션에서만 호출할 수 있다.
MCP 도구로 이 경로를 호출하거나 범위를 넓힐 수 없다. 전체 모드는 기존 MCP client를
사용하며, 다른 사용자의 프로젝트 권한을 새로 부여하지 않는다.
배포가 섞인 상태에서 제한이 없는 인증 정보를 발급하지 않도록, 발급 전에 원격 metadata의
`knoria_project_scopes` 지원 표시를 확인한다.

프로젝트 사이드바 아래 계정 메뉴의 **앱에 연결**에서 Claude, Amazon Quick, Codex별 연결 정보를
복사한다. URL, 공개 Client ID, scope와 등록된 callback은 배포의 `config.json.mcp`에서
읽으며, 웹 로그인 토큰이나 client secret은 복사하지 않는다.
Claude 탭은 `claude mcp add`와 `claude mcp login`을 이어 실행하는 터미널 명령어를
먼저 제공하며, 웹·데스크톱 수동 연결 안내는 접어서 제공한다.
Codex도 `codex mcp add --oauth-client-id`와 `codex mcp login --scopes` 명령어를 복사한다.
설정 파일은 Codex CLI가 저장한다. Codex가 출력하는 OAuth callback URL은 별도로 등록해야 한다.
Quick에는 URL만 붙여넣으면 인증이 없어 401이 발생한다. 웹의 Quick 탭에서
**로그인하고 JSON 복사**를 누르면 전용 OAuth 클라이언트로 팝업 로그인·PKCE를 수행한다.
반환된 액세스 토큰의 서명, issuer, client ID, 사용자, MCP resource, scope와 만료를
검증한 뒤 `Authorization: Bearer …`가 포함된 JSON을 클립보드에 복사한다.
Quick의 **Add MCP → Remote → Paste JSON → Apply → Test connection**으로 연결한다.
브라우저가 자동 복사를 막으면 로그인 완료 후 복사 버튼을 한 번 더 누른다.
액세스 토큰과 refresh token은 영구 저장소에 남기지 않는다. 복사용 JSON은 연결창을
닫거나 만료되면 버리며, 토큰 만료 후 다시 로그인해 Quick 설정을 갱신해야 한다.
로그인 설정 자세히에는 `knoria-mcp-connect --copy-quick-config` 방식도 남겨 둔다.
Claude Code는 등록된 localhost callback 포트를 사용한다. Claude 웹의 callback이
등록되지 않았거나 Quick의 callback·공개 OAuth 지원 확인이 필요한 경우 화면에 안내한다.
설정을 복사하는 것만으로 callback을 등록하거나 외부 앱에 로그인하지는 않는다.

앱 스택을 배포하면 다음 출력이 생긴다. URL만 준비된 상태와 실제 배포된 상태는 다르므로,
새 버전을 배포한 뒤 이 값을 확인한다.

| 스택 출력 | 클라이언트에서 쓰는 값 |
|---|---|
| `McpUrl` | `https://your-knoria-host/api/mcp` |
| `McpClientId` | MCP 전용 공개 OAuth client ID |
| `McpIssuer` | 기존 Cognito 사용자 풀의 issuer |
| `McpScope` | 해당 MCP 리소스의 `/access` scope |

로그인 방식은 **authorization code + PKCE(S256)**다. 클라이언트는 OAuth의
`resource`에 `McpUrl`을 넣어야 한다. 서버는 토큰의 서명, issuer, 만료, `token_use`,
client ID, scope와 **정확한 `aud = McpUrl`**을 검사한다. 기존 웹 클라이언트의 토큰이나
다른 서버용 토큰은 원격 MCP 인증에 사용할 수 없다.

### 연결별 프로젝트 접근 범위

프로젝트의 **앱에 연결**에서 다음 범위를 선택한다.

- **현재 프로젝트만**: 기본값. 지금 열린 프로젝트만 접근한다.
- **여러 프로젝트 선택**: 목록에서 체크한 프로젝트만 접근한다.
- **전체 프로젝트**: 로그인한 계정이 접근 권한을 가진 모든 프로젝트에 접근한다.

제한된 범위는 인증된 웹 API `POST /projects/{project_id}/mcp-connections`에서
모든 선택 프로젝트의 멤버십을 확인한 뒤 준비한다. 소유자와 프로젝트 집합에 묶인
별도 공개 OAuth 클라이언트를 발급하고 같은 범위는 재사용한다. 서버가 검증한
토큰의 `client_id`로 저장된 범위를 조회하므로, 토큰 갱신이나 도구 인자의
`project_id` 변경으로 범위를 넓힐 수 없다. 프로젝트 목록, 도구, 리소스 읽기에
동일한 제한을 적용하며 기존 역할·테이블·컬럼 권한도 그대로 검사한다.
Quick 브라우저 로그인은 연결을 준비한 계정과 로그인 계정이 같은지도 확인한다.

기존 외부 앱 연결은 자동 변경되지 않는다. 범위를 바꾸려면 새 연결 정보를 복사해
외부 앱 연결을 갱신하고 다시 로그인한다. 기존 공용 클라이언트는 전체 접근 모드로
유지된다. 소유자별 서로 다른 제한 범위는 최대 20개이며(사용자 풀의 앱 클라이언트
한도 1,000개를 모든 계정이 나눠 쓰므로) 기존 범위 재사용은 가능하다. API는
`knoria-projects-` 이름의 클라이언트만 만들고 지운다. 공용(전체 접근) 클라이언트와
웹 로그인 클라이언트는 지우지 않는다.

### 제한 연결의 목록과 철회

연결 대화상자의 접근 범위 아래 "프로젝트 제한 연결"에 본인이 만든 연결(프로젝트,
생성일)과 사용량 `N/20`이 보인다. 한도에 닿으면(429) 목록이 열린다. "연결 철회"는
확인을 한 번 더 받은 뒤 지운다. 이 연결로 준비해 둔 연결 정보도 거둔다.

- `GET /projects/{project_id}/mcp-connections`: 호출한 사람의 연결만
  (`client_id`, `projects[{id, name}]`, `created_at`, `revoking`)과 `count`, `limit`.
  지금 볼 수 없는 프로젝트는 `name: null`이다.
- `DELETE /projects/{project_id}/mcp-connections/{client_id}`: 소유자만 204.
  다른 사람의 연결, 공용 클라이언트, 없는 ID는 모두 같은 404다(존재를 드러내지 않는다).
  두 요청 모두 POST와 같은 인증과 프로젝트 VIEWER 확인을 거친다.

철회 순서: (1) 한 트랜잭션으로 범위 레코드(`MCP_CLIENT#`)와 `MCP_SCOPE#`를 지우고
소유자 개수를 하나 줄이며, 소유자 목록 항목에 `revoked_at`을 적는다. 범위 레코드가
읽은 그대로(소유자가 호출자)일 때만 성공한다. (2) Cognito 클라이언트를 지운다(이미
없으면 지워진 것으로 본다). (3) 목록 항목을 지운다. 원격 MCP는 요청마다 범위 레코드를
읽으므로 (1) 직후부터 그 클라이언트의 토큰은 만료 전이라도 거절된다. Cognito
클라이언트를 지우는 것만으로는 이미 발급된 액세스 토큰이 거절되지 않는다. 그래서
레코드를 먼저 지운다. (2)나 (3) 전에 멈추면 토큰을 쓸 수 없는 클라이언트가 목록에
`revoking`으로 남고, 같은 철회를 다시 하면 마저 지운다.

저장 항목(`adapters/persistence/mcp_connections.py`, 같은 테이블의 단일 테이블 설계):

| PK | SK | 값 |
| --- | --- | --- |
| `MCP_CLIENT#<client_id>` | `ACCESS` | grant(소유자, 프로젝트, 생성 시각) |
| `MCP_SCOPE#<scope_key>` | `ACCESS` | `client_id` |
| `MCP_OWNER#<sub>` | `ACCESS` | `count` |
| `MCP_OWNER#<sub>` | `CLIENT#<client_id>` | grant, 철회 중이면 `revoked_at` |

목록 항목이 생기기 전에 만든 연결은 `knoria_ops mcp-owner-index`로 한 번 넣는다
(`docs/RUNBOOK.md`).

배포 순서는 원격 MCP의 범위 검증 지원을 먼저 반영하고, 웹 API의 클라이언트 발급
및 화면을 반영한다. 원격 metadata의 `knoria_project_scopes: true`를 확인하기 전에는
새 제한 클라이언트를 발급하지 않고 503을 반환한다. 전체 접근으로 자동 전환하지 않는다.
API에는 MCP 클라이언트 환경 설정과 해당 Cognito 사용자 풀의 클라이언트
생성·조회·삭제 및 기본 로그인 화면 생성 권한이 필요하다. 원격 MCP는 범위 레코드를
읽기만 하며 클라이언트 생성·삭제 권한을 갖지 않는다. 로컬 메모리 API(dev 로그인,
테이블 없음)는 `KNORIA_MCP_CLIENT_ID`가 있으면 Cognito 대신 오프라인 클라이언트 ID를
만든다(e2e가 이 화면을 이것으로 돌린다).

공개된 protected-resource metadata:

```text
https://your-knoria-host/.well-known/oauth-protected-resource/api/mcp
```

인증 없이 MCP를 부르면 401의 `WWW-Authenticate` 헤더도 이 위치를 알려 준다.
authorization server와 필요한 scope는 여기에서 발견한다.

### 클라이언트 등록

외부 클라이언트 callback과 CORS는 **기본 허용값이 없다**. 배포 설정에 두 목록을 각각 명시한다.
callback은 로그인 완료 후 돌아갈 URL이고, CORS는 브라우저가 MCP를 직접 호출할 때의 origin이다.
원격 MCP를 활성화한 배포는 같은 앱의 웹 로그인 주소 `<AppUrl>/mcp/callback`도
자동 등록한다. 로컬 미리보기에서 웹 로그인을 쓰려면 사용하는 origin의
`http://localhost:4402/mcp/callback` 또는 `http://127.0.0.1:4402/mcp/callback`을 별도로 등록한다.

```sh
KNORIA_MCP_CALLBACK_URLS='https://agent.example/oauth/callback'
KNORIA_MCP_ALLOWED_ORIGINS='https://browser.example'
```

이는 **전체 callback 목록**이다. 기존 callback을 계속 쓰려면 함께 남긴다.
HTTPS URL 또는 개발용 localhost HTTP를 받으며, 와일드카드는 쓰지 않는다.
두 변수가 없으면 합성이 실패한다. 설치 ID가 없는 운영 설치의 callback 목록은 하나 이상이어야
한다. 설치 ID가 있는 설치(CloudShell의 `deploy.sh`, 기본값은 빈 목록)는 빈 목록이면 원격 MCP
엔드포인트와 OAuth client를 만들지 않는다. 웹 챗봇과 stdio는 그대로 동작한다. 켜려면 callback을
`--env-file`에 적고 다시 배포한다([DEPLOY-CLOUDSHELL.md](DEPLOY-CLOUDSHELL.md) "원격 MCP").
브라우저에서 직접 호출하지 않는다면 `KNORIA_MCP_ALLOWED_ORIGINS=''`로 명시해
모든 브라우저 origin을 거절한다. callback의 origin, Knoria 자체 origin, localhost는
CORS에 자동 추가하지 않는다.

이 서버는 사전 등록된 공개 OAuth 클라이언트를 사용한다. 자동 Dynamic Client
Registration은 제공하지 않는다. 연결하는 제품에서 client ID 지정과 PKCE/resource
전달을 지원하는지 확인한다. 무인 서비스도 사용자 권한으로 받은 토큰을 써야 하며,
client-credentials 방식의 서비스 계정은 이번 범위에 없다.

현재 Cognito의 공개 OIDC 문서에는 `code_challenge_methods_supported`가 없다.
Cognito의 authorization code 흐름은 S256을 지원하고 아래 SDK 예제는 이를 사용하지만,
이 필드가 반드시 있어야 진행하는 클라이언트는 자동 발견만으로 연결하지 못할 수 있다.
그 경우 해당 클라이언트의 사전 등록·PKCE 설정 지원 여부를 확인해야 한다.

### 실행 가능한 Python 예제

`packages/apps/mcp/examples/connect.py`는 표준 MCP SDK로 서버를 발견하고,
브라우저에서 로그인한 뒤 접근 가능한 프로젝트를 읽는다. OAuth 토큰은 프로세스
메모리에만 둔다. 로그인 URL·코드·토큰을 터미널에 출력하지 않는다.
이 예제를 쓸 때에만 `http://localhost:8765/callback`을 callback 목록에 명시적으로 추가한다.
Python 클라이언트가 HTTP 요청을 보내므로 이 예제를 위해 localhost CORS를 열 필요는 없다.

```sh
mise exec -- uv run python packages/apps/mcp/examples/connect.py \
  --url https://your-knoria-host/api/mcp \
  --client-id YOUR_MCP_CLIENT_ID \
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

| 도구 | 하는 일 |
|---|---|
| `list_projects` | 접근 가능한 프로젝트와 역할 |
| `list_conversations` | 선택 프로젝트에서 자신이 만든 대화 목록 |
| `get_question_options` | 모델 목록·기본 모델·중지 가능 여부·기준 시간대 |
| `list_knowledge_versions` | 프로젝트 지식 버전 |
| `describe_knowledge` | 개념·관계·문서 관계 유형·테이블·조인, 지정한 테이블의 컬럼 |
| `list_metrics` | 사용 가능한 지표와 배운 용어 검색 |
| `get_metric` | 필터·계산·의존성을 포함한 지표 정의 |
| `list_documents` | 문서 이름·요약·개념 검색, 처리 상태 |
| `search_documents` | 의미·다국어 검색 또는 원문 단어·문구 검색, 정확한 인용 위치 |
| `get_document_knowledge` | 문서에서 추출한 규칙·사실·개체·관계 |
| `get_document_evidence` | 원본 페이지·시트·구간의 텍스트 |
| `ask` | 자연어 질문 접수. `model_id`, `conversation_id` 지정 가능. 조회 비용이 생길 수 있음 |
| `get_question` | 진행 상태, 되묻기·조회 범위 선택, 분할 질문 ID, 결과·SQL·근거 읽기. 모델은 이것으로 답한다 |
| `reply` | 되묻기 또는 명시적으로 선택한 조회 범위에 응답. `model_id`로 모델 변경 가능. 용어 학습의 `remember=true`는 사용자 요청 시에만 |
| `cancel_question` | 배포에서 중지가 켜져 있을 때 자신의 질문 중지 |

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
  인덱스(S3 Vectors)의 의미 검색이다(`docs/DOCUMENT-ANALYSIS.md` "의미 검색").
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

| 리소스 | 내용 |
|---|---|
| `knoria://projects/{project_id}/questions/{question_id}` | API의 전체 공개 Question. spec/read, SQL, 모든 저장된 행·열·타입, 근거, 학습·비교 결과 |
| `…/questions/{question_id}/progress` | 상태, 순서가 있는 단계 기록과 first_sequence |
| `…/conversations` | 자신의 대화 목록 |
| `…/conversations/{conversation_id}/questions` | 자신의 대화에 들어 있는 전체 공개 질문 |
| `…/knowledge{?version}` | 전체 scoped snapshot과 버전 정보, 표시 언어. version 생략 시 적용 지식 |
| `…/question-options` | 모델·중지·시간대 |
| `…/documents/{document_id}` | 문서 정보 |
| `…/documents/{document_id}/segments` | 원문 구간과 blocks·좌표 |
| `…/documents/{document_id}/analysis` | 전체 문서 분석 결과 |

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
