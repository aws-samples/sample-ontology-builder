# 문서 색인

## 구조와 핵심 규칙

- [아키텍처](ARCHITECTURE.md): 패키지 책임과 의존성 경계
- [제품 계획](PLAN.md): 제품의 목적과 주요 흐름
- [컴파일러](COMPILER-DESIGN.md): 질의 계획과 정확성 불변조건
- [분석](ANALYSIS-DESIGN.md), [문서 처리](DOCUMENTS-DESIGN.md)
- [평가](EVALUATION.md): 정답의 독립성과 실행 정확도 해석
- [보안](SECURITY.md): 인증, 권한, 데이터 접근

## 실행과 운영

- [운영 절차](RUNBOOK.md): 검증, 릴리스, 장애 복구
- [CloudShell 배포](DEPLOY-CLOUDSHELL.md), [배포 단계](DEPLOY-STAGES.md)
- [MCP](MCP.md), [실시간 갱신](REALTIME.md)
- [현재 계정 연결 사용법](CURRENT_ACCOUNT_CONNECTIONS.md)
- [현재 계정 연결 설정 외부화 변경안](current-account-connections.md)

대문자 `CURRENT_ACCOUNT_CONNECTIONS.md`는 사용법이고, 소문자
`current-account-connections.md`는 설정 저장 방식을 바꾸는 변경안입니다.

## 변경과 검토

- [HEAD 대비 저장 spec 영향](COMPILE-IMPACT.json): 같은 입력의 상태 전이와 SQL 변경 집계
- [보안 변경 기록](SECURITY-CHANGES.md): IAM·신뢰 관계를 바꾼 배포의 보안 diff와 승인.
  배포 승인 도구는 배포 버전 이후에 추가된 `보안 diff` 행을 확인합니다.
- `reviews/`: 개별 변경 검토 기록
- `local/`: 커밋하지 않는 환경별 설정과 측정 결과

현재 동작은 코드와 테스트를 기준으로 확인하고, 날짜가 있는 변경안의 배포 여부는 별도로 확인합니다.
