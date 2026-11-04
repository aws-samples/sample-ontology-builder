# 현재 계정 연결 설정 외부화 — 배포 전 권한 검토

2026-11-04. 구현·합성 테스트 단계이며 배포 승인은 받지 않았다.
이 변경은 권한 목록을 검토하고 확인받은 뒤 배포한다.

## 변경

운영자가 CDK에 주는 `KNORIA_CURRENT_ACCOUNT_CONNECTIONS` JSON은 계속 같은 입력이다.
CDK는 그 JSON으로 기존 Athena 카탈로그 IAM 목록을 만들고, 같은 내용의 JSON 파일을
S3 배포 asset으로 올린다. Lambda에는 JSON 전체 대신
`KNORIA_CURRENT_ACCOUNT_CONNECTIONS_REF=s3://<asset-bucket>/<asset-key>#<sha256>`만 전달한다.

CDK의 기존 파일 asset 게시 절차가 함수 갱신 전에 파일을 올린다. 합성 산출물은
gitignored `docs/local/deploy-assets/connections/`에 생성하며 고객 설정을 커밋하지 않는다.
설정이 비어 있는 설치에는 파일이나 추가 읽기 권한을 만들지 않는다. 크기는 1 MiB까지다.

## 추가하는 실행 권한

| 실행 역할 | 추가 Action | Resource |
| --- | --- | --- |
| API 역할 (`ApiRole`) | `s3:GetObject` | 이번 `CurrentAccountConnections` asset의 정확한 object ARN |
| 공통 분석 worker 역할 (`WorkerRole`) | `s3:GetObject` | 같은 object ARN |

Resource는 합성 시 확정하는 asset bucket과 key 한 개이다. 버킷 전체나 prefix `*`가
아니다. 카탈로그별 `athena:ListTableMetadata` 목록은 이전처럼 동일 JSON에서 계산한다.
새 런타임 쓰기·삭제·버킷 열람·SSM 권한은 추가하지 않는다. 별도 런타임 설정 writer도 없다.
배포 asset을 올리는 기존 bootstrap 파일 게시 역할을 재사용한다.

WorkerRole은 `AnalysisWorker`, `EvaluationWorker`, `McpQuestionWorker`,
`ChatQuestionWorker`, `JsonPrepareWorker`가 공유한다. 이 파일 읽기 권한은 공유 역할을
쓰는 함수에도 함께 적용된다. 기존에는 이 함수들의 환경에도 JSON 설정이 전달됐다.

사용자 지정 bootstrap/KMS 정책이 있는 설치는 해당 asset을 이 두 역할이 읽을 수 있는지
배포 전에 확인해야 한다. 이 구현은 KMS 권한을 자동 확장하지 않는다.

## 읽기와 변경

API의 현재 계정 연결 승인 경로와 worker의 카탈로그 승인 경로가 같은 loader를 사용한다.
파일 크기·JSON 모델·정확한 SHA-256을 확인한 뒤 사용한다. 실패하면 접근 설정을 읽지
못했다고 거절하며, 다른 inline 허용 목록으로 돌아가지 않는다. 설정 오류의 원문이나
허용 목록 전체를 사용자 오류 메시지에 넣지 않는다.

해시가 다른 새 설정은 새 asset과 새 참조로 배포한다. 캐시도 참조별로 분리한다.
실행 중인 배포가 참조하는 파일을 덮어쓰거나 지우지 않는다. 로컬 개발과 기존 설정을 위한
inline 읽기는 참조가 없을 때만 유지한다.

`workgroup`과 `output_location`의 생략 규칙은 바꾸지 않았다. 허용 목록 외 데이터베이스나
프로젝트가 접근을 얻는 변경은 없다.

## 확인

`connection-settings.test.ts`는 4 KB를 넘는 설정을 합성하고, 두 역할의 추가 정책이
정확한 파일의 `s3:GetObject`뿐인지 검사한다. Python 검사는 프로젝트 경계, 참조 변경,
캐시 복사 격리, 파일 변조·읽기 실패·과대 파일·잘못된 스키마에서 거절하는지 확인한다.
실제 설치에 적용할 때는 이 목록을 실제 CDK IAM diff와 대조한 뒤 승인한다.
