# Knoria — 개발 계획

DB·문서·API를 하나의 온톨로지로 연결하고, 질문을 근거 있는 답으로 잇는다.
실데이터는 복제하지 않는다. 그래프에는 개념·매핑(R2RML)·식별자 체계·측정 통계·규칙만 담는다.

## 1. 결정 사항 (2026-09-23)

| 항목 | 결정 |
| --- | --- |
| 저장소 | `~/PrototypingProjects/knoria`, pnpm workspace + mise tasks (Nx 없음) |
| AWS | profile은 `~/.config/knoria/aws.env`(AWS_PROFILE, 저장소 밖), account 111122223333, `ap-northeast-2`, 스택 접두어 `Knoria-` |
| UI | 기존 platform/web 디자인(다크 테마)만 가져와 새로 구현. React + Vite, 스타일은 CSS + 디자인 토큰(`styles/tokens.css`) |
| 로컬 실행 | `mise run frontend` (http://localhost:4400), `mise run backend` (http://localhost:8400), `mise run dev` (둘 다) |
| 백엔드 | Python (API·분석·질의), TypeScript (CDK·UI) |
| 그래프 | Neptune (VPC). 버전별 불변 TTL 스냅샷은 S3, 활성 버전 포인터는 DynamoDB |
| 에이전트 | Bedrock AgentCore |
| LLM | `global.anthropic.claude-sonnet-5-5` (분석·질의 공통; 질문은 Opus 5.5·Haiku 5.5도 고를 수 있다) |
| 인증 | Cognito + 프로젝트 역할 owner / editor / viewer. 승인은 owner·editor |
| 질의 | 주 경로 Intent → QuerySpec → AST → Athena. Ontop(SPARQL→SQL)은 3단계에서 같은 R2RML로 병행 시험 |
| 평가 | 질문·정답 SQL 세트를 새로 작성 |

### 고객 DB 연결

고객 계정 ID·역할 ARN·버킷과 보존해야 하는 IAM 역할은 `docs/local/CUSTOMER.md`(gitignore)에 둔다.
요약: 고객 역할의 신뢰 정책은 우리 DB 접속 역할(`text2sql-api-role`)을 **이름으로** 신뢰한다
(2026-09-23 재생성 후 접속 시험으로 확인). 이 역할은 CDK 스택 수명과 분리하기 위해 CDK로 만들지 않고
이름으로 import해 API Lambda의 실행 역할로 쓴다. 고객 연결 값은 코드에 넣지 않고 연결 등록 시 입력한다.

**confused deputy (2026-09-26 해결):** External ID는 Knoria가 프로젝트마다 만든다(`knoria-<project>`,
사용자가 입력하지 않음). 연결할 때 AWS에 직접 확인해, 신뢰 정책이 External ID를 검사하지 않는 역할은
거부한다. 그 전에 연결된 역할만 배포 설정(`KNORIA_TRUSTED_ROLES`, 역할=프로젝트)으로 그 한 프로젝트에만
허용한다(2026-09-27: 전에는 프로젝트와 묶이지 않아 다른 프로젝트가 같은 역할을 적으면 통과했다). 고객 역할이 신뢰하는
우리 역할로는 worker만 실행되고, 인터넷에 열린 API는 worker를 거쳐서만 고객 계정에 닿는다.

### 소스 — DB와 CSV는 capture 이후 같은 경로

```
[DB]  고객 Glue/Athena (assume_role) ───────────────┐
                                                     ├→ capture → profile → link → interpret → assemble → validate → publish
[CSV] 업로드(여러 파일) → S3 → 타입 추론·확인 → Parquet ┘
      → 프로젝트 전용 Glue DB에 등록 (파일 1개 = 테이블 1개)
```

- connector는 `athena_glue`, `csv_upload` 두 종류. 둘 다 결과는 "Glue 테이블 목록"이다.
- 한 프로젝트에 여러 소스(DB + CSV)를 둘 수 있다. 서로 다른 Athena 계정의 테이블끼리는 교차 조인 불가로 표시한다.
- 테이블 추가·삭제: DB는 카탈로그 재수집 + 포함/제외 선택, CSV는 파일 추가·삭제.
  기존 CSV 테이블 갱신은 교체 또는 추가(append). 컬럼이 다르면 거부하고 새 테이블로 제안한다.
- 변경은 영향받은 테이블과 그 테이블에 의존하는 지식만 증분 분석해 새 버전 draft로 만든다.
  삭제된 테이블을 참조하는 지표·조인·매핑은 "소스 없음"으로 표시한다. 초기 반영만 자동이고 이후는 승인.

## 2. 지식 모델 — 무엇이 소스를 연결하는가

개념만으로는 소스가 연결되지 않는다. **식별자 체계**가 연결점이다.

```
업무 개념 (유저, 캐릭터, 결제, 상품, 국가 ...)        SKOS / RDFS
   │
식별자 체계 (IRI 템플릿)  knoria:user/{guid}, knoria:product/{product_cd}
   ├─ DB   : R2RML subject 템플릿이 이 체계로 개체를 만든다
   ├─ 문서 : IDP 추출 시 식별자·코드·용어를 이 체계와 개념에 태깅
   └─ API  : 파라미터·응답 필드를 개념 속성에 매핑, 입력은 식별자 체계에 바인딩
```

지식 계층(모두 RDF, named graph로 분리):

| 그래프 | 내용 |
| --- | --- |
| schema | 물리 테이블·컬럼·타입·설명, 측정 통계(distinct, null, 값 겹침, 카디널리티, 팬아웃) |
| ontology | 개념·속성·식별자 체계, 동의어·다국어 레이블 |
| mapping | R2RML (표준 그대로 — Ontop이 같은 파일을 읽을 수 있게) |
| semantics | 지표·차원·필터·코드 도메인·업무 규칙·유사 SQL |
| sources | 문서·API 소스 기술과 개념 연결 |

문서는 두 방식으로 연결한다: (1) 조각을 개념에 태깅해 검색·설명에 쓴다,
(2) 규칙·정의·동의어를 **지식 후보**로 추출해 DB 쪽 semantics를 보강한다.

## 3. 버전과 승인

- 지식 변경은 change set이다. 버전 = 불변 TTL 스냅샷 + manifest. 활성 버전은 포인터 하나.
- **초기 분석 결과는 자동 반영(v1).** 이후 편집·재분석·문서 추출은 draft → 사람 승인 → 새 버전.
- 질의는 요청 시점의 활성 버전 하나를 고정해서 사용한다.

## 4. 질의 경로

- LLM은 닫힌 QuerySpec(JSON)만 만든다: 지표 또는 임시 집계, 차원, 필터, 기간, 정렬·limit.
- spec은 **등록된 지표**와 **매핑된 컬럼에 대한 임시 집계**를 모두 가리킬 수 있다.
  지표가 0개인 초기 상태에서도 R2RML + 측정된 조인만으로 답할 수 있어야 한다.
- 컴파일러는 하나. 조인 경로·팬아웃 방지는 측정값으로 결정한다. sqlglot으로 AST 생성.
- 실행은 Athena (고객 계정 AssumeRole).

## 5. 단계

| 단계 | 내용 | 완료 기준 |
| --- | --- | --- |
| 0. 기반 ✅ | 모노레포, CDK(Knoria-Data, Knoria-App: Cognito·API·Web), UI 셸. Vpc·Neptune·Agent는 필요한 단계에서 추가 | 로그인 → 프로젝트 목록·생성 (2026-09-23 확인) |
| 1. DB 연결 | 연결 등록(assume_role), 연결 테스트, Glue 카탈로그 수집 | gamecorp 17개 테이블 수집 |
| 2. 초기 분석 → v1 자동 반영 | 경량 프로파일링(Athena, 예산 제한), LLM 의미 초안(개념·설명·동의어·지표·코드 도메인), TTL·R2RML 생성, Neptune 적재 | 실행 가능한 지표·차원이 0개보다 많고 그래프 UI에서 확인 |
| 3. 질의 | Intent → QuerySpec → AST → Athena, 평가셋 작성·EX 측정, Ontop 병행 시험 | EX 수치, Ontop 채택 여부 판단 |
| 4. 지식 편집 | 설명·FK·동의어·업무 규칙·유사 SQL·코드 도메인 편집/추가, 재분석, 버전·승인 | 승인 후 재질의로 개선 확인 |
| 5. 문서 | IDP 방식 업로드·분석, 개념 태깅, 규칙 후보 추출 | 문서 근거 답변 + 지식 후보 승인 |
| 6. API | OpenAPI 등록, 식별자 매핑, 호출 | DB 개체 → API 조회 연결 |

## 6. 원칙

- 이미 있는 라이브러리를 쓴다 (FastAPI, pydantic, rdflib, pyshacl, sqlglot, boto3).
- 이중 경로를 만들지 않는다. 엔진·컴파일러·spec 타입은 하나.
- 실패는 명시적으로 드러내되, 초기 상태에서 모든 질문을 막는 설계는 피한다.
- 고객 식별 정보(계정·ARN·버킷)는 코드에 넣지 않는다.
