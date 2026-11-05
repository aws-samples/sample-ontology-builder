# Knoria

데이터베이스와 문서에서 지식을 만들고, 검증된 질의 계획과 근거로 질문에 답하는 프로젝트입니다.
Python 애플리케이션, React 웹, AWS CDK 인프라를 하나의 저장소에서 관리합니다.

## 시작하기

1. `mise`를 설치하고 이 저장소의 `mise.toml`을 신뢰한 뒤 `mise install`을 실행합니다.
2. `local.env.example`을 `local.env`로 복사합니다. 이 파일은 커밋하지 않습니다.
3. AWS가 필요한 작업의 프로필은 `~/.config/knoria/aws.env`에 `AWS_PROFILE=<프로필>`로 설정합니다.
4. `mise run install`로 잠금 파일의 의존성을 설치합니다.
5. `mise run dev`로 웹(`http://localhost:4400`)과 개발 API(`http://localhost:8400`)를 실행합니다.

개발 API는 메모리 저장소와 개발 인증을 사용합니다. 모델이나 실제 데이터 소스를 사용하는 기능은
해당 AWS 설정이 필요합니다. 운영 데이터에 연결하는 `dev-live`는 별도 작업입니다.

## 확인하기

- `mise run lint`: Python·TypeScript 타입, 린트, 포맷, API 타입 일치 검사
- `mise run test`: Python·웹·인프라 테스트
- `mise run e2e`: 메모리 API 위의 브라우저 테스트
- `mise run ci`: 저장소의 전체 병합 검사

일반 테스트는 외부 네트워크와 실제 AWS 자격 증명을 차단합니다. 실모델 평가와 배포 절차는
[운영 문서](docs/RUNBOOK.md)를 먼저 확인합니다.
전체 로컬 검사의 고객 golden 회귀에는 커밋하지 않는 `docs/local/golden/live-r6.json`이
필요합니다. 이 자료가 없는 새 환경에서는 해당 검사가 실패하며, CI에서는 명시적으로
건너뜁니다. 개별 패키지 테스트와 브라우저 테스트는 각 명령의 필요한 범위만 실행할 수 있습니다.

## 코드 찾기

| 경로 | 역할 |
| --- | --- |
| `packages/core` | 지식 모델, 분석, 질의 계획과 SQL 검증 |
| `packages/application` | 질문·지식·문서·프로젝트의 업무 흐름과 포트 |
| `packages/adapters` | AWS·모델·저장소 구현 |
| `packages/apps` | API, 웹, worker, answerer, steward 등 실행 진입점 |
| `packages/infra` | CDK 스택과 권한·감시 설정 |
| `scripts` | 평가, 검증, 배포 도구 |

설계와 사용법은 [문서 색인](docs/README.md)에서 찾을 수 있습니다.
