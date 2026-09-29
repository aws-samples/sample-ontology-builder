# 운영 런북

운영자가 손으로 하는 절차. 명령은 모두 `mise exec --` 아래에서 돈다(프로필은 `~/.config/knoria/aws.env`).

## API 원점 비밀 (OriginVerify)

CloudFront는 `/api/*` 원점 요청에 `x-knoria-origin` 헤더를 붙인다. API Lambda 진입점(`packages/api/src/knoria_api/lambda_handler.py`)은 이 헤더가 없거나 다른 요청을 403으로 거절한다. 두 쪽 모두 배포할 때 Secrets Manager의 `OriginVerify`를 동적 참조로 받는다.

### 처음 켤 때

1. `KNORIA_ORIGIN_CHECK=report mise run deploy-app`: 거절하지 않고 `origin.unverified`만 로그로 남긴다. CloudFront와 Lambda가 비밀을 받는 순서는 정해져 있지 않으므로, 그 사이 실제 사용자가 403을 받지 않게 한다.
2. 화면을 몇 번 쓴 뒤, ApiLogs에서 `origin.unverified`가 0인지 확인한다. 이것으로 CloudFront 경로가 헤더를 싣고 있음이 확인된다.
3. `mise run deploy-app`(기본값 enforce).
4. 확인:
   - execute-api 주소로 직접 보낸 요청은 403이어야 한다(`curl -s -o /dev/null -w '%{http_code}' https://<api-id>.execute-api.ap-northeast-2.amazonaws.com/api/health`).
   - CloudFront를 거친 `https://<app>/api/health`는 200이어야 한다.

### 교체 (rotation)

CloudFormation은 동적 참조를 자기가 갱신하는 리소스에서만 다시 해석한다. 그래서 비밀 값만 바꾸면 아무것도 바뀌지 않는다. 새 버전을 이름으로 넘겨 CloudFront와 Lambda가 함께 갱신되게 한다.

1. `aws secretsmanager put-secret-value --secret-id <OriginVerify ARN> --secret-string "$(openssl rand -hex 24)"`를 실행한다. 출력의 `VersionId`를 적어 둔다.
2. `KNORIA_ORIGIN_CHECK=report KNORIA_ORIGIN_SECRET_VERSION=<VersionId> mise run deploy-app`: 두 쪽이 새 값을 받는 동안에는 거절하지 않는다.
3. `origin.unverified`가 0인지 확인한 뒤 `KNORIA_ORIGIN_SECRET_VERSION=<VersionId> mise run deploy-app`으로 enforce로 돌린다.
   - 다음 배포에서 버전을 빼도 된다. 버전을 빼면 AWSCURRENT를 가리키는데, 그것이 곧 새 값이다.
4. 새어 나간 것이 의심될 때는 1–3을 곧바로 한다. report 동안(보통 몇 분)에는 원점 우회가 거절되지 않는다. 그동안은 스테이지 한도(초당 50, 버스트 50)만 막는다.

### 남는 위험

HTTP API에는 web ACL을 붙일 수 없다. 원점으로 직접 보낸 위조 요청은 Lambda가 몇 ms 안에 403으로 끝낸다. 그래서 예약 실행 50개를 거의 쓰지 않는다. 다만 스테이지의 요청 한도는 실제 사용자와 함께 쓴다. 위조 요청이 한도를 채우면 실제 사용자도 429를 받을 수 있다.
