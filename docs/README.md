# 문서 색인

문서는 두 갈래입니다.

- **제품 문서** (`src/content/docs/`)는 [한국어](https://aws-samples.github.io/sample-ontology-builder/ko/), [English](https://aws-samples.github.io/sample-ontology-builder/en/), [日本語](https://aws-samples.github.io/sample-ontology-builder/ja/)로 볼 수 있습니다. 로컬에서는 `cd docs && pnpm install && pnpm dev`로 실행합니다.
- **설계 노트와 운영 문서** (이 폴더의 `*.md`): 개발하면서 쓴 한국어 기록입니다. 코드와 테스트가
  경로로 읽는 문서가 있으므로 자리를 옮기지 않습니다.

현재 동작은 코드와 테스트를 기준으로 확인합니다. 날짜가 있는 변경 기록은 그 시점의 상태이고, 배포
여부는 따로 확인합니다.

## 제품 문서

| 주제 | English | 한국어 | 日本語 |
| --- | --- | --- | --- |
| 개요 | [index](src/content/docs/en/index.mdx) | [index](src/content/docs/ko/index.mdx) | [index](src/content/docs/ja/index.mdx) |
| 기능 둘러보기 | [features](src/content/docs/en/features.md) | [features](src/content/docs/ko/features.md) | [features](src/content/docs/ja/features.md) |
| 데이터 소스 | [sources](src/content/docs/en/sources.md) | [sources](src/content/docs/ko/sources.md) | [sources](src/content/docs/ja/sources.md) |
| 데이터베이스 분석 | [analysis](src/content/docs/en/analysis.md) | [analysis](src/content/docs/ko/analysis.md) | [analysis](src/content/docs/ja/analysis.md) |
| 지식 모델과 버전 | [knowledge](src/content/docs/en/knowledge.md) | [knowledge](src/content/docs/ko/knowledge.md) | [knowledge](src/content/docs/ja/knowledge.md) |
| 문서 분석 | [documents](src/content/docs/en/documents.md) | [documents](src/content/docs/ko/documents.md) | [documents](src/content/docs/ja/documents.md) |
| 검색 | [search](src/content/docs/en/search.md) | [search](src/content/docs/ko/search.md) | [search](src/content/docs/ja/search.md) |
| 지식 그래프 | [graph](src/content/docs/en/graph.md) | [graph](src/content/docs/ko/graph.md) | [graph](src/content/docs/ja/graph.md) |
| 질문과 답 | [answering](src/content/docs/en/answering.md) | [answering](src/content/docs/ko/answering.md) | [answering](src/content/docs/ja/answering.md) |
| QuerySpec 컴파일러 | [queryspec](src/content/docs/en/queryspec.md) | [queryspec](src/content/docs/ko/queryspec.md) | [queryspec](src/content/docs/ja/queryspec.md) |
| 에이전트 | [agent](src/content/docs/en/agent.md) | [agent](src/content/docs/ko/agent.md) | [agent](src/content/docs/ja/agent.md) |
| MCP | [mcp](src/content/docs/en/mcp.md) | [mcp](src/content/docs/ko/mcp.md) | [mcp](src/content/docs/ja/mcp.md) |
| 실시간 알림 | [realtime](src/content/docs/en/realtime.md) | [realtime](src/content/docs/ko/realtime.md) | [realtime](src/content/docs/ja/realtime.md) |
| 평가 | [evaluation](src/content/docs/en/evaluation.md) | [evaluation](src/content/docs/ko/evaluation.md) | [evaluation](src/content/docs/ja/evaluation.md) |
| 보안 | [security](src/content/docs/en/security.md) | [security](src/content/docs/ko/security.md) | [security](src/content/docs/ja/security.md) |
| 배포 가이드 | [deployment](src/content/docs/en/deployment.md) | [deployment](src/content/docs/ko/deployment.md) | [deployment](src/content/docs/ja/deployment.md) |
| 필요 권한 | [permissions](src/content/docs/en/permissions.md) | [permissions](src/content/docs/ko/permissions.md) | [permissions](src/content/docs/ja/permissions.md) |
| FAQ | [faq](src/content/docs/en/faq.md) | [faq](src/content/docs/ko/faq.md) | [faq](src/content/docs/ja/faq.md) |

그림과 화면 캡처는 `src/content/docs/assets/`에 한 벌만 두고 세 언어가 함께 씁니다. 아키텍처 그림과
그 원본은 `architecture/`에 있습니다.

## 설계 노트와 운영 문서

### 구조와 핵심 규칙

- [아키텍처](ARCHITECTURE.md): 패키지 책임과 의존성 경계
- [제품 계획](PLAN.md): 제품의 목적과 주요 흐름
- [컴파일러](COMPILER-DESIGN.md): 질의 계획과 정확성 불변조건
- [DB 초기 분석](ANALYSIS-DESIGN.md), [문서에서 온톨로지로](DOCUMENTS-DESIGN.md)
- [평가](EVALUATION.md): 정답의 독립성과 실행 정확도 해석
- [보안 모델](SECURITY.md): 인증, 권한, 데이터 접근

### 실행과 운영

- [운영 런북](RUNBOOK.md): 검증, 릴리스, 장애 복구
- [CloudShell 배포](DEPLOY-CLOUDSHELL.md), [배포에 필요한 IAM 권한](deployment/iam/README.md)
- [배포 단계](DEPLOY-STAGES.md): 한 단계로 가기로 한 결정(2026-09-30)과 남겨 둔 설계
- [보안 변경 기록](SECURITY-CHANGES.md): IAM과 신뢰 관계를 바꾼 배포의 보안 diff와 승인.
  배포 승인 도구는 배포 버전 이후에 추가된 `보안 diff` 행을 확인합니다.
- `aws-calls.txt`, `narrow-roles.json`: 코드가 부르는 AWS 호출과 좁힌 역할의 목록. 테스트가 코드,
  목록, 합성한 정책이 같은지 확인합니다.
- [HEAD 대비 저장 spec 영향](COMPILE-IMPACT.json): 같은 입력의 상태 전이와 SQL 변경 집계

### 데이터 소스

- [현재 계정 연결 사용법](CURRENT_ACCOUNT_CONNECTIONS.md)
- [현재 계정 연결 설정 외부화 변경안](current-account-connections.md): 설정 저장 방식을 바꾸는
  변경안(2026-11-04)
- [CSV와 JSON 파일 소스](FILE-SOURCES.md), [파일 소스 저장 방식 전환](source-table-storage-rollout.md)
- [연결 설명 자료](SOURCE-CONTEXT.md)

### 분석과 지식

- [손으로 지식 키우기](KNOWLEDGE-GROWTH.md), [지식 검토와 기준 질문 평가](KNOWLEDGE-REVIEW.md)
- [자동 지식 생성과 최소 검토 전략](automatic-knowledge-and-review-strategy.md)
- [재분석 제안의 생성과 종료](knowledge-analysis-proposals.md)
- [지식 참조 정리와 검토량 감소](knowledge-reference-integrity.md)
- [개념 정의를 온톨로지로](CONCEPT-DEFINITIONS-ONTOLOGY.md)
- [질문에 필요한 지식만 프롬프트에 싣기](KNOWLEDGE-ACCESS.md): 설계 근거와 측정
- [질의 후보의 서비스 범위](SERVICE-SELECTION.md)
- [현재 소속으로 고유 건수 분류하기](bridge-membership.md)

### 문서와 웹

- [문서 분석과 지식화](DOCUMENT-ANALYSIS.md), [문서 자료 묶음](DOCUMENT-COLLECTIONS.md)
- [문서와 웹으로 시작하는 지식과 질문](document-first-knowledge.md)
- [문서 읽기와 값 의미, 연결 검증 변경](document-library-and-value-semantics.md)
- [웹 문서 소스 전략](web-sources/STRATEGY.md)

### 질문과 답

- [MCP 도구를 선택하는 기본 챗봇](AGENT-CHAT.md),
  [에이전트 채팅 진행 이벤트](AGENT-PROGRESS-EVENTS.md),
  [문서 답변의 문단 스트리밍](DOCUMENT-ANSWER-STREAMING.md)
- [에이전트 요청과 고아 턴 복구](agent-request-reliability.md)
- [답변 열 역할 계약](answer-column-roles.md), [결과 순서와 표시 범위](common-result-ordering.md),
  [결과를 밀어내지 않는 설명](result-explanation-order.md)
- [Ontop 초기화와 첫 번역](ontop-readiness.md), [Ontop 결과 순서](ontop-result-ordering.md)
- [모델이 작성한 잘못된 via의 제한적 재작성](invalid-via-repair.md),
  [윈도우 출력 별칭의 제외 정책](window-output-alias-policy.md)

### 평가

- [평가 후 개선 제안](evaluation-improvement-loop.md): 설계
- [계산 출처와 저장, 재생 경계 보완](evaluation-performance-replay-boundaries.md)

### MCP와 알림

- [다른 에이전트에서 Knoria 쓰기](MCP.md), [MCP 인증 전환 설계](MCP-AUTHORIZATION-DESIGN.md)
- [작업 진행 알림](REALTIME.md)

### 성능과 계측

- [지식 화면 표시 성능](knowledge-display-performance.md),
  [화면과 목록 조회 성능](SCREEN-LOAD-PERFORMANCE.md)
- [응답 지연 지표](response-latency-metrics.md),
  [실행 계측과 검토 화면 후속 개선](operability-and-review-flow.md)

### 지식 확장 변경 기록 (2026-10 ~ 2026-11)

검토와 배포 단위로 쓴 기록입니다. 지금의 동작을 설명하는 문서가 아닙니다.

- [0단계: 독립 변경 묶음](KNOWLEDGE-EXPANSION-PHASE0.md)
- [문서 입력과 검토 대안의 보존](KNOWLEDGE-EXPANSION-DOCUMENT-INPUTS.md),
  [문서 근거의 수명주기](KNOWLEDGE-EXPANSION-EVIDENCE.md)
- [검토 보완](KNOWLEDGE-EXPANSION-CORRECTIONS.md),
  [검토 중복 줄이기](KNOWLEDGE-EXPANSION-REVIEW-REDUCTION.md)
- [관찰, 후보, 판단 계층](KNOWLEDGE-EXPANSION-REGISTRY.md),
  [후속 성능과 운영](KNOWLEDGE-EXPANSION-PERFORMANCE.md)
- [식별자 호환 읽기와 이관](KNOWLEDGE-IDENTIFIER-MIGRATION.md),
  [범위를 고정한 전수 이관 검증](KNOWLEDGE-IDENTIFIER-BOUNDED-VERIFY.md),
  [검증된 참조의 개체 범위](KNOWLEDGE-IDENTIFIER-REFERENCE-SCOPES.md)
- [집계 사용처와 답변 검사 재개 보완](aggregate-context-and-review-resume.md)

## 커밋하지 않는 폴더

- `local/`: 환경별 설정, 측정 결과, 고객 자료. 저장소에 올리지 않습니다.
- `working-doc/`: 작업 중 문서. 저장소에 올리지 않습니다.
