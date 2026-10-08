# 현재 AWS 계정의 데이터 연결

데이터베이스 연결에서 Glue, S3 Tables, JDBC 또는 커스텀 커넥터를 선택한 다음
**현재 AWS 계정**을 선택한다. IAM 역할 ARN과 External ID는 입력하지 않는다.
현재 계정은 브라우저 사용자의 AWS 계정이 아니라 Knoria worker가 실행되는 계정이다.
기존 연결은 `account_mode`가 없어도 `external`로 읽는다.

연결 테스트와 카탈로그 수집, 분석 및 질문의 쿼리는 worker의 실행 자격 증명을 사용한다.
S3 Tables는 STS GetCallerIdentity로 실행 계정 ID를 확인해 Glue의
`<account>:s3tablescatalog/<bucket>`을 읽는다. JDBC와 커스텀 커넥터는 입력한 Athena
카탈로그의 메타데이터를 읽고, 쿼리에도 같은 카탈로그를 사용한다.

## 복사해 둔 웨어하우스

대상 프로젝트의 소유자가 소유한 프로젝트에 `warehouse_copy` 소스가 있으면 그 DB를
자동 허용한다. 예를 들어 같은 소유자의 새 프로젝트에서 `kcopy_i20261006`을 선택할 수
있다. `knoria-copy` 워크그룹과 새 프로젝트 전용 결과 위치도 자동 설정된다.
단순 멤버십이나 다른 Glue 연결로부터 접근 권한을 연쇄적으로 얻지는 않는다.
이미 같은 DB를 읽는 소스가 있는 프로젝트에는 중복 연결하지 않는다.

## 그 밖의 현재 계정 카탈로그

공유 worker가 읽을 수 있는 모든 데이터를 모든 프로젝트에 노출하지 않는다.
운영자가 `KNORIA_CURRENT_ACCOUNT_CONNECTIONS`에 프로젝트별 연결 범위를 JSON으로 지정한다.
API와 worker 모두 같은 값을 받아야 한다. CDK는 이 환경 변수를 두 함수에 전달한다.
예시의 프로젝트 ID, DB, 카탈로그, 버킷은 실제 환경의 값으로 바꾼다.

```json
{
  "project-example": [
    {
      "account_mode": "current",
      "region": "ap-northeast-2",
      "databases": ["sales"],
      "workgroup": "analytics",
      "output_location": "s3://query-results/projects/project-example/"
    },
    {
      "account_mode": "current",
      "region": "ap-northeast-2",
      "table_bucket": "analytics-tables",
      "databases": ["sales_namespace"],
      "workgroup": "analytics",
      "output_location": "s3://query-results/projects/project-example/"
    },
    {
      "account_mode": "current",
      "region": "ap-northeast-2",
      "catalog": "postgres",
      "databases": ["public"],
      "workgroup": "analytics",
      "output_location": "s3://query-results/projects/project-example/"
    }
  ]
}
```

JDBC와 커스텀 커넥터는 모두 `catalog`를 사용한다. 같은 프로젝트·리전·카탈로그의 항목은
워크그룹과 결과 위치가 같아야 한다. 이 설정은 연결 허용 범위이며 데이터 저장소를 만들거나
worker에 데이터 권한을 자동 부여하지 않는다. worker에는 해당 Glue/S3 Tables/커넥터,
Athena 워크그룹, 쿼리 결과 저장소를 읽고 사용하는 권한이 있어야 한다. CDK는 지정된
Athena 카탈로그의 ListTableMetadata 권한을 추가한다.

연결 테스트는 허용된 DB의 메타데이터만 요청한다. 저장·재수집 시 DB, 리전, 카탈로그,
워크그룹과 결과 위치를 다시 검증한다. 데이터 일부만 볼 수 있는 멤버는 현재 계정의
연결 테스트와 새 연결을 할 수 없다. 허용 설정은 연결·재수집을 제어하며, 이미 저장한
연결을 철회하려면 해당 소스 또는 프로젝트의 접근 권한도 별도로 처리해야 한다.

## 멤버별 조회 제한

Glue 복사본은 기존 CopyScopedReader와 멤버별 세션 정책을 재사용한다. 그 밖의 일반 Glue
DB에서 제한된 멤버의 질문을 실행하려면 운영자가
`KNORIA_CURRENT_ACCOUNT_SCOPED_READER_ROLE_ARN`으로 내부 읽기 역할을 설정한다. 이 역할은
worker를 신뢰하고 해당 데이터와 쿼리 결과에 접근할 수 있어야 한다. CDK는 worker에 이
역할의 AssumeRole 권한을 부여한다. 역할이 없으면 제한된 Glue 조회를 거절하며, worker의
넓은 권한으로 대신 실행하지 않는다. 연결 화면에서 사용자에게 역할을 입력받지는 않는다.
S3 Tables·JDBC·커스텀 커넥터의 테이블 제한은 기존 외부 계정 경로처럼 SQL 방화벽으로
검사한다.

## 로컬 검증과 배포

`mise run frontend`에서 새 계정 선택 화면을 확인할 수 있다. `backend-live`는 배포된
worker에 연결 테스트와 조회를 위임하므로, 실제 새 연결은 API·worker의 새 코드와 환경
설정이 배포된 뒤 사용한다. 프런트엔드만 바꾸거나 역할 ARN 입력칸만 비우는 것으로는
현재 계정 연결이 활성화되지 않는다.

현재 계정 소스는 빈 `role_arn`을 저장하므로 이 기능 이전 릴리스로는 읽을 수 없다.
현재 계정 연결을 만든 뒤 롤백할 때는 이 기능의 읽기 경로를 포함한 릴리스를 사용하거나,
먼저 해당 연결을 정리해야 한다. 기존 외부 계정 소스의 읽기 형식은 유지된다.
