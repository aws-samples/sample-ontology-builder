# Knoria 구조

이 문서는 저장소가 어떤 경계로 나뉘는지, 지금 어디까지 옮겼는지, 남은 이동을 어떤 순서와 검사로 하는지 적는다.

## 목표 배치

```
packages/
  apps/        web, api, worker, answerer, steward, mcp, ocr, ontop   실행·배포 진입점
  core/        import core          지식 모델, 분석, 질의 컴파일, 문서 (계산 규칙)
  application/ import application   공유 흐름과 포트: questions, knowledge, analysis, documents, projects
  adapters/    import adapters      포트의 외부 구현: persistence, warehouse, models, execution
  mcp_contract/ import mcp_contract MCP 도구·리소스 계약 (기본 챗봇·원격·stdio). API·answerer·mcp만 의존
  infra/       CDK 앱 (main.ts, stacks/, constructs/, tests/), 권한, 배포 설정
scripts/, docs/
```

- **apps**는 각자 자기 배치를 유지한다(`packages/apps/api/src/knoria_api`). 앱 이름 `mcp`는 설치된 `mcp` 배포판과 겹치므로 import 이름은 `knoria_<app>` 그대로 둔다. 원격 MCP는 API의 라우트와 인증 의존성을 조립에 재사용하며, Lambda 번들에 `knoria-api` 앱을 명시적으로 포함한다.
- **core, application, adapters, mcp_contract**는 폴더 자체가 패키지다. src/도, 이름 폴더도 없고 import 이름이 폴더 이름이다(`from core.query.plan import compile_plan`).
  - 빌드는 hatchling으로 한다. uv_build는 module root를 프로젝트 밖(`..`)에 둘 수 없기 때문이다.
  - wheel에는 `<name>/`만 들어가고 tests/와 pyproject.toml은 빠진다.
  - editable 설치는 packages/를 경로에 올린다.
  - 다른 배포판이 같은 최상위 이름을 싣지 않는지 테스트가 지킨다(`packages/core/tests/test_import_name.py`).
  - Lambda 번들은 core·application·adapters를 늘 싣고, mcp_contract는 그것을 쓰는 함수(API, 원격 MCP)만
    `workspacePackages`로 싣는다. worker 번들에는 MCP SDK와 그 서버 의존성(starlette, uvicorn, sse-starlette)이
    없다. 패키지가 의존하는 workspace 패키지를 번들이 빠뜨리면 합성이 실패한다(`python-function.ts`).

## 경계 규칙

| 층 | 하는 일 | import해도 되는 것 |
|---|---|---|
| apps | 요청을 받고, 인증을 배선하고, 의존성(어댑터)을 조립한다 | 전부 |
| application | 공유 흐름: 질문 실행, 지식 학습·승인, 분석, 문서, 프로젝트. 외부 시스템은 포트(Protocol)로만 부른다 | core, application |
| adapters | application이 정한 포트를 DynamoDB, S3, Athena, Glue, STS, Bedrock, Step Functions, Lambda, Neptune으로 구현한다 | core, application, adapters |
| core | 지식 모델과 계산 규칙 | core |
| infra | 실행 코드의 배포와 권한 | (TypeScript) |

- 예: answerer와 steward가 함께 쓰는 질문 실행기(question runner)는 `application/questions`에 둔다.
- 경계는 pytest가 소스의 import(함수 안의 늦은 import 포함)를 AST로 읽어 지킨다(`packages/application/tests/test_import_boundaries.py`, 2단계). 이 저장소가 이미 쓰는 방식이다(aws_sites.py, test_reference_leak.py).

## 단계

| 단계 | 내용 | 상태 |
|---|---|---|
| 1a | 앱 패키지를 packages/apps/로 (git mv, import 이름 유지) | 027eb67b |
| 1b | core를 평평하게(import `core`, knoria_core 전부 기계적으로 바꿈), infra의 src/를 평평하게, test/를 tests/로 | c9a93191 |
| 2 | knoria_api의 공유 흐름을 `packages/application`으로. 모듈 단위 git mv와 import 재작성만 하고 동작은 바꾸지 않는다 | 298f28b7, b4e38cbe |
| 3 | 흐름 모듈 안의 AWS 구현(아래 표의 "→ adapters")을 `packages/adapters`로 클래스·함수 단위로 옮긴다. application은 포트만 안다 | 1a8ba428 |
| 4 | worker를 자기 앱으로: `packages/apps/worker` (uv 패키지 knoria-worker, import knoria_worker). knoria_api/workers/*가 옮겨 가고, 두 앱이 함께 쓰던 logs와 deployed_runner는 adapters/execution으로 간다 | 4d896633 |
| 5 | core 안의 AWS 호출(athena.run_query, athena_glue, warehouse_copy, size의 S3 footer, bedrock 호출)을 core 포트 + adapters로 | f916efd0 |
| 6 | apps/api/tests 중 application·adapters만 시험하는 테스트를 각 패키지의 tests/로 | bcbe92da |
| 7 | application의 거절을 HTTPException에서 application.refusals.Refused로. 앱이 HTTP로 답한다 | restructure-refusals |

- 4단계는 Lambda 핸들러 문자열(`knoria_api.workers.analysis_worker.handler` → `knoria_worker...`)과 narrow-roles의 `entry`가 바뀐다. synth diff가 asset 말고도 바뀌므로 2·3단계와 섞지 않고 따로 배포한다.
- 5단계는 core의 분석·질의 함수가 boto3 세션을 직접 받는 자리를 바꾸는 일이다. 순수 이동이 아니므로 2·3단계 밖에 둔다.

## knoria_api 모듈별 행선지

표기: **stays**는 apps/api(knoria_api)에 남는 것이다. **app/<영역>**은 2단계, **→ adapters/<영역>**은 3단계에 그 모듈에서 빠져나가는 부분이다.

### apps/api에 남는 것

| 모듈 | 행선지 | 이유 |
|---|---|---|
| app.py | stays | FastAPI 조립: 라우터, 설정에 따른 저장소 선택 |
| lambda_handler.py | stays | API Lambda 진입점, origin 헤더 검사 |
| auth.py | stays | 요청 인증 배선(Cognito JWT, dev principal) |
| csp_reports.py | stays | HTTP 라우트 |
| errors.py | stays | HTTP 거절의 모양(코드 붙은 HTTPException) |
| edit_verification.py | stays | API의 편집 라우트만 부르고, API의 coded 거절로 답한다. application 에러 타입이 생기면 application/knowledge로 |
| analyses.py, answer_fix.py, csv_sources.py, documents.py, gaps.py, knowledge.py, knowledge_changes.py, knowledge_chat.py, knowledge_impact.py, projects.py, questions.py, sources.py | stays | 라우터(APIRouter): 요청 받기, 권한 확인 후 흐름 호출 |
| streaming.py | stays | AgentCore 스트림의 전송 형식. 두 앱(steward, answerer)이 함께 쓰는 전송이지 업무 흐름이 아니다 |
| deployed_runner.py | adapters/execution (4단계) | 배포된 runner의 조립: application의 QuestionRunner에 배포된 저장소와 Lambda를 끼운다. worker와 answerer, 두 앱이 함께 쓴다 |
| logs.py | adapters/execution (4단계) | 우리 Lambda들의 로그 형식(CloudWatch Logs Insights용 JSON). API와 worker가 함께 쓴다 |
| workers/analysis_worker.py, graph_loader.py, graph_reader.py, ontop_translator.py | apps/worker (knoria_worker, 4단계) | worker Lambda 진입점. 핸들러가 `knoria_worker.<module>.handler`가 된다 |
| sources.py의 카탈로그 연결부 | 4단계: AthenaGlueConnector → application/projects/source_catalog.py, BotoAthenaGlueConnector와 `_current_catalog` → adapters/warehouse/source_catalog.py, WorkerAthenaGlueConnector와 connect → adapters/execution/source_catalog.py | 라우터 모듈 안에 있던 카탈로그 포트와 그 구현. worker도 부른다 |

### application으로 가는 것

| 모듈 | 행선지 | 이유 | 3단계에 adapters로 빠지는 것 |
|---|---|---|---|
| settings.py | application/settings.py | 흐름들이 `get_settings()`로 직접 읽는다. 인증 필드는 나중에 apps 쪽 설정으로 떼어 낸다 | - |
| artifacts.py | application/artifacts.py | ArtifactStore 포트: 모든 영역이 쓴다 | S3ArtifactStore → adapters/persistence |
| lambdas.py | application/lambdas.py (2단계 임시) | 흐름의 Lambda 호출 | 모듈 전체 → adapters/execution |
| question_runner.py | application/questions | 질문 하나의 답: 지식, 경로(QuerySpec, Ontop, LLM SQL), 기록. answerer·steward·worker·API가 함께 쓴다 | - |
| question_intake.py | application/questions | 질문 받기(대화 기록, 인사 답). API와 answerer가 함께 쓴다. HTTPException으로 거절한다(후속: application 에러) | - |
| admission.py | application/questions | 사용자별 접수 자리, 동시 접수·분할 작업·만료의 규칙. API·answerer·MCP가 함께 사용한다 | persistence/question_admission.py: DynamoBookStore. 질문 최초 저장과 자리 확인도 같은 트랜잭션에 들어간다 |
| conversation_state.py, question_terms.py, question_models.py, small_talk.py, pins.py, cost_metrics.py, answer_metrics.py, emf.py, local_time.py, fallthroughs.py | application/questions | 질문 흐름의 규칙과 기록. emf.py는 Knoria 지표 한 줄(EMF), cost_metrics.py는 모델 비용(경로·모델별), answer_metrics.py는 질문 실행의 끝(실패, 시간)이다 | - |
| paths.py | application/questions | QuerySpec 다음 경로(Ontop, LLM SQL)의 흐름 | `lambda_translator` → adapters/execution |
| newest_data.py, scoped_sql.py | application/questions | 질문의 SQL이 어디서, 무엇을 읽는가(범위 규칙) | - |
| evidence.py | application/questions | 답의 문서 근거 | `graph_evidence`(Lambda) → adapters/execution |
| question_store.py | application/questions | Question/Conversation 모델과 포트, InMemory, 갱신 규칙 | DynamoQuestionRepository, DynamoConversationRepository, hold_in_conversations → adapters/persistence |
| verified_store.py | application/questions | 확인된 질문(예시) 포트와 유사도 | DynamoVerifiedRepository → adapters/persistence |
| verified_reference.py | application/questions | 확인된 답을 기대값이 든 기준 질문으로 남기기, 예시와 기준 질문의 짝 | - |
| gap_queue.py | application/questions | 빈틈 큐: 명시적 신호가 있는 질문을 Nova로 묶고 Claude가 빠진 지식을 한 줄로 말함, 넘긴 묶음 | 임베딩 → adapters/models/document_embeddings, 저장 → ArtifactStore(`projects/<id>/gaps/`) |
| question_starters.py | application/questions | QuestionStarter 포트와 inline 실행 | LambdaQuestionStarter, graph_loader → adapters/execution |
| evaluation.py, comparison.py, replay.py, probe.py | application/questions | 사례 위에서 runner를 돌리는 평가 흐름(승격 판단) | - |
| ontop_engine.py | application/questions(2단계) → adapters/execution(3단계) | 평가용 Ontop 경로의 조립. 번역기 Lambda를 직접 묶는다 | 모듈 전체 |
| knowledge_store.py | application/knowledge | 지식 버전 포트, publish/promote/discard 흐름 | DynamoKnowledgeRepository → adapters/persistence |
| change_store.py | application/knowledge | 편집 세트 포트와 claim 규칙 | DynamoChangeRepository, index_pending → adapters/persistence |
| impact_reading.py | application/knowledge | 영향 읽기: 지난 질문 다시 컴파일, 결과 비교, 확인된 질문 보호(held_back), impact_token. 화면 적용·후보 적용·registry 결정·운영자 promote가 함께 쓴다 | - |
| answer_fix.py | application/knowledge | 답에서 고치기: 종류별 폼을 Claude가 후보 키로만 채움 | - |
| chat_store.py | application/knowledge | steward 대화 기록 포트 | DynamoChatRepository → adapters/persistence |
| analysis.py | application/analysis | 초기 분석 파이프라인(Pipeline), QueryFactory/ScopedQuery/Starter 포트 | StepFunctionsStarter, worker_query, worker_scoped_query → adapters/execution. capped_query, scoped_query, source_query, profile_source_table → adapters/warehouse. interpret_with_bedrock, `_bedrock` → adapters/models |
| analysis_store.py | application/analysis | 분석 실행 기록 포트, 예산 | DynamoAnalysisRepository → adapters/persistence |
| round_reads.py | application/analysis | 라운드로 나뉜 단계(link, publish)를 이어 할 때의 읽기 기록 | - |
| deadlines.py | application/analysis | 작업 기한 규칙(분석, 질문, 문서가 읽는다) | - |
| document_pipeline.py | application/documents | 문서 분석 흐름 | StepFunctionsDocumentStarter, lambda_graph_loader, lambda_ocr → adapters/execution. read_with_bedrock → adapters/models |
| document_store.py | application/documents | 문서 모델·포트(DocumentRepository, DocumentFiles) | DynamoDocumentRepository, S3DocumentFiles → adapters/persistence |
| repository.py | application/projects | 프로젝트·멤버 포트 | DynamoProjectRepository → adapters/persistence |
| access.py | application/projects | 역할을 강제하는 한 곳. HTTPException으로 거절한다(후속: application 에러) | - |
| project_deletion.py | application/projects | 프로젝트 삭제 흐름(ProjectEraser, redrive)과 Records/Prefixes/SharedResults 포트 | DynamoRecords, S3Prefixes, SharedQueryResults, delete_keys → adapters/persistence. athena_executions, glue_dropper, glue_existence → adapters/warehouse. graph_counter, graph_dropper, LambdaEraseStarter → adapters/execution |
| leftovers.py | application/projects(2단계) → adapters/persistence(3단계) | 지운 프로젝트의 잔여물을 S3·DynamoDB에서 직접 훑고 지우는 운영 도구 | 모듈 전체 |
| source_store.py | application/projects | 소스 모델·포트, 카탈로그 키 | DynamoSourceRepository → adapters/persistence |
| source_access.py | application/projects | target_for, copy_output, databases_of(규칙) | session_for, `_as_*_reader`(STS) → adapters/warehouse |
| current_account.py | application/projects | 현재 계정 카탈로그 부여 규칙. 리전은 호출하는 쪽이 넘긴다(`region=`, adapters.warehouse.source_access.own_region) | deployed_databases(Dynamo 저장소를 직접 만든다) → adapters/persistence |
| csv_warehouse.py | application/projects | CsvWarehouse 포트, Upload, project_output | AwsCsvWarehouse → adapters/warehouse |
| csv_import.py | application/projects | CSV 가져오기 파이프라인 | DynamoUploadRepository → adapters/persistence. StepFunctionsCsvImportStarter → adapters/execution |
| graph.py | adapters/persistence (3단계, worker만 씀) | Neptune SPARQL(IAM 서명) | 모듈 전체 |

### steward, answerer, mcp

| 모듈 | 행선지 | 이유 |
|---|---|---|
| knoria_steward.main, agent, conversation, desk | stays | steward 한 앱만 쓴다. conversation은 지식 학습 흐름이므로 API가 steward 턴을 직접 돌리게 되면 application/knowledge로 |
| knoria_answerer.main, stream | stays | MCP client와 AgentCore 스트림. 접수·worker 시작은 MCP의 서비스 경계, 결과는 scoped 원본으로 읽는다 |
| MCP server, knowledge, documents, views, data, client | mcp_contract (자기 패키지 `knoria-mcp-contract`) | 기본 챗봇·원격·stdio가 공유하는 도구·리소스·원본 조회 계약. 새 LLM이나 업무 규칙을 두지 않는다 |
| knoria_api.mcp_bridge, mcp_backend, chat | API | 허용한 서비스 라우트와 최소 저장소 조립, 요청별 사용자·프로젝트 고정, 기본 웹 채팅의 MCP client 경계 |
| knoria_mcp.auth, remote, lambda_handler, cli | stays | 원격 OAuth·Lambda·stdio 전송. 원격은 공통 bridge, stdio는 사용자 토큰으로 HTTP 서비스 API를 부른다 |

## 포트와 구현

| 포트 (application) | 구현 (adapters) |
|---|---|
| ProjectRepository | persistence: DynamoProjectRepository |
| QuestionRepository, ConversationRepository (QuestionStore) | persistence: DynamoQuestionRepository, DynamoConversationRepository |
| KnowledgeRepository (KnowledgeStore) | persistence: DynamoKnowledgeRepository |
| ChangeRepository, ChatRepository, VerifiedRepository | persistence: DynamoChangeRepository, DynamoChatRepository, DynamoVerifiedRepository |
| AnalysisRepository, SourceRepository, CsvUploadRepository | persistence: DynamoAnalysisRepository, DynamoSourceRepository, DynamoUploadRepository |
| DocumentRepository, DocumentFiles | persistence: DynamoDocumentRepository, S3DocumentFiles |
| ArtifactStore | persistence: S3ArtifactStore |
| CsvWarehouse, 소스 세션 (WarehouseReader) | warehouse: AwsCsvWarehouse, session_for |
| QueryFactory, ScopedQuery (분석·질문의 쿼리) | warehouse: capped_query, scoped_query, source_query. execution: worker_query, worker_scoped_query |
| Translate (paths), Evidence (evidence) | execution: lambda_translator, graph_evidence |
| Starter, CsvImportStarter, 문서 starter, QuestionStarter (Executor) | execution: StepFunctions*Starter, LambdaQuestionStarter. inline 구현은 application에 남는다(로컬, 테스트) |
| 해석·문서 읽기 모델 (ModelClient) | models: interpret_with_bedrock, read_with_bedrock. 모델 클라이언트 팩토리 core.bedrock.model_client는 5단계까지 core에 둔다 |

## 이동 순서 (의존하는 쪽이 적은 것부터)

2단계는 한 커밋이지만 아래 순서로 옮기며 확인한다.

1. 잎 모듈: local_time, small_talk, question_models, pins, cost_metrics, publish_reads
2. 공통 포트: settings, artifacts, lambdas
3. 저장소: repository, access, source_store, analysis_store, question_store, knowledge_store, change_store, chat_store, verified_store, document_store, csv_warehouse
4. 규칙: deadlines, source_access, current_account, scoped_sql, newest_data, conversation_state, question_terms, fallthroughs
5. 흐름: analysis, csv_import, document_pipeline, project_deletion, leftovers, paths, evidence, question_runner, question_intake, question_starters
6. 평가: evaluation, comparison, replay, probe, ontop_engine

3단계 순서:

1. persistence: 저장소 클래스
2. execution: lambdas와 starter
3. warehouse: 세션, Athena, Glue
4. models: Bedrock

## 각 이동을 지키는 검사

- **RUNS_AS:** 각 AWS 호출 자리는 자기 모듈에 역할을 적는다. 정의를 옮기면 RUNS_AS 항목도 함께 옮긴다. test_aws_calls가 확인하고, aws_sites의 SOURCES에 packages/application과 packages/adapters를 더한다.
- **narrow-roles.json:** `not_made`의 키(`module:Name`)는 모듈 경로가 바뀌면 같이 바뀐다. test_narrow_roles와 infra stacks.test가 확인한다. `entry`(파일 경로)는 4단계 전까지 그대로다.
- **docs/aws-calls.txt:** 호출과 권한 목록이다. 경로가 아니므로 바뀌지 않는다.
- **rollback_check:**
  - 이전 릴리스의 코드로 이 트리가 저장한 것을 읽는다.
  - 이전 배치는 scripts/older_layouts.py로 읽는다. core는 knoria_core로, application의 모듈은 MOVED 표(새 이름 → 옮기기 전 이름)로 찾는다. 3단계는 adapters의 모듈을 같은 표에 더한다(adapters → application → knoria_api 순으로 따라간다).
  - 예: `adapters.persistence.questions` → `knoria_api.question_store`. 이전 모듈이 그 이름을 다 갖고 있으므로 모듈 단위 별칭으로 충분하다.
  - `mise run rollback-check`(배포된 릴리스)와 `rollback_check.py origin/main`이 20/20을 읽어야 한다.
- **prompt_ab:** base 쪽 core를 git에서 꺼내 import한다. 이전 배치도 older_layouts로 읽는다.
- **Docker 이미지:**
  - steward·answerer Dockerfile의 COPY에 packages/application과 packages/adapters를 더한다.
  - app-stack.ts의 stewardContext·answererContext 목록도 같이 고친다. infra 테스트가 COPY 목록과 context가 같은지 본다.
- **Lambda 묶음:** python-function.ts는 core와 앱만 설치한다. application·adapters를 묶음과 sourceHash에 더한다.
- **mypy:** files 목록의 경로(question_intake.py, deployed_runner.py, streaming.py)가 모듈과 함께 움직인다.
- **precommit:** module_of의 평평한 패키지 목록에 application과 adapters를 더한다.
- **import 이름:** test_import_name의 OURS에 application과 adapters를 더한다.
- **경계 테스트:** 위 "경계 규칙" 표를 그대로 검사한다. 3단계 뒤에는 application이 boto3/botocore를 import하지 않는 것까지 본다.
- **synth:** origin/main과 비교해 asset 해시와 경로만 달라야 한다. IAM이나 리소스가 바뀌면 그 목록을 보고한다.
- **OCR:** handler.py의 바이트가 OCR reader의 식별자(KNORIA_OCR_READER)다. 그 파일은 주석도 바꾸지 않는다(바뀌면 모든 페이지를 다시 읽는다).

## 3단계에서 순수 이동이 아니었던 곳

아래는 이동만으로는 application이 AWS를 모르게 할 수 없어서 고친 곳이다. 운영에서의 동작은 같다.

- **조립으로 넘긴 기본값:** application의 흐름이 dataclass 기본값이나 fallback으로 AWS 구현을 쥐고 있었다. 이 필드들을 keyword-only 필수 필드로 바꾸고, 앱이 adapters의 구현을 넘긴다.
  - `Pipeline.profile_fn`, `query_factory`, `interpret_fn` (app.py, analysis_worker, test_analyses)
  - `QuestionRunner.query_factory` (app.py, steward main. deployed_runner는 이미 넘기고 있었다)
  - `DocumentPipeline.query_factory`, `model_client`, 그리고 `read_fn`. read_fn이 없으면 Bedrock 대신 거절한다 (app.py, analysis_worker, test_documents)
- **SDK 예외 읽기:** application이 botocore의 ClientError와 BotoCoreError를 잡던 네 곳(mapping_form, publish_version의 activate, project_deletion의 late writes, document_pipeline의 `_segment`)은 `application/outside_errors.py`로 읽는다. SDK를 import하지 않고 오류 코드(`response["Error"]["Code"]`)와 botocore의 클래스 이름으로 판단한다. 잡는 범위는 전과 같다.
- **current_account.grant:** `boto3.Session().region_name` 대신 `region=`을 받는다. 라우터가 adapters.warehouse.source_access.own_region()을 넘긴다.
- **ProjectEraser.shared_results:** 타입이 SharedQueryResults(S3 구현)에서 SharedResults 포트(Protocol)로 바뀌었다.
- **규칙 상수:** adapters.persistence의 analysis_store와 change_store는 SOURCE_HELD_FOR와 CLAIM_HOLDS를 application 모듈의 속성으로 호출할 때 읽는다. 규칙은 application에 하나만 두고, 테스트가 그 값을 바꿀 수 있게 하기 위해서다.
- **RUNS_AS:** csv_import의 CsvImportPipeline과 InlineCsvImportStarter 항목을 지웠다. 모듈 글에 boto3가 있어서 스캔이 잘못 잡던 이름이다. 그 AWS 호출은 AwsCsvWarehouse(adapters, 자기 RUNS_AS가 있음)가 한다.

## 4단계에서 바뀐 것

- **핸들러:** Lambda 4개의 Handler가 바뀐다. 배포하면 동작이 바뀌는 지점이다.
  - AnalysisWorker: `knoria_api.workers.analysis_worker.handler` → `knoria_worker.analysis_worker.handler`
  - GraphLoader: `knoria_api.workers.graph_loader.handler` → `knoria_worker.graph_loader.handler`
  - GraphReader: `knoria_api.workers.graph_reader.handler` → `knoria_worker.graph_reader.handler`
  - Ontop 스택의 Translator: `knoria_api.workers.ontop_translator.handler` → `knoria_worker.ontop_translator.handler`
  - 네 함수는 uv 패키지 knoria-worker로 묶인다. 묶음에 knoria_api는 없다. API 함수의 묶음에는 knoria_worker가 없다.
  - IAM 리소스와 역할은 그대로다(construct ID가 같다).
- **narrow-roles:** graph 역할의 `entry`가 `knoria_worker/graph_loader.py`가 된다. aws_sites의 worker ENTRY는 `knoria_worker/analysis_worker.py`다.
- **이름 정리:** adapters가 import하던 application의 private 이름을 공개 이름으로 바꿨다.
  - `_ids` → `run_ids`(analysis), `source_ids`(csv_import)
  - `_settled` → `settle_if_unchanged`(question_store)
- **Ontop 이미지:** packages/apps/ontop/.dockerignore가 `__pycache__`와 `*.pyc`를 build context에서 뺀다. CDK가 stack의 exclude와 함께 읽는다. 이 파일이 생긴 것 때문에 이미지 해시가 한 번 바뀐다.

## 5단계: core의 AWS 호출

core는 이제 AWS SDK를 import하지 않는다. 경계 테스트가 core에 대해서도 AWS_SDK를 막는다. 남은 것은 모델과 계산 규칙이고, 호출은 adapters/warehouse와 adapters/models로 갔다.

| core 모듈 | core에 남은 것 | adapters로 간 것 |
|---|---|---|
| analysis/athena.py | QueryResult, QueryFailed, ScanStopped, AthenaTarget, retrying, BUSY, tables_of, outside_the_data | warehouse/athena.py: run_query, 중지 후 청구 확인, 폴링·재시도 판정(`_now`, `_sleep`은 자기 것) |
| analysis/profile.py | TableProfile, ColumnProfile, PartitionPin, SQL(profile_sql, count_sql, partition_filter), pin_of, column_profile_of, profiled_column | warehouse/profile.py: profile_table(Glue 파티션, Athena 쿼리, 바이트 측정을 묶는 실행), glue_partitions, pin_partition |
| analysis/size.py | held, Unsized, file_layout, by_column, apportioned, FOOTER_MAX(호출할 때 읽음) | warehouse/size.py: S3 목록, partition_bytes, column_bytes, Parquet·ORC footer 읽기 |
| analysis/inventory.py | PartCount, TableInventory | warehouse/inventory.py: inventory |
| sources/athena_glue.py | AthenaGlueAccess, AthenaGlueConfig, SourceUnreachable, external_id, storage_format, 규칙(정규식) | warehouse/athena_glue.py: assume, require_bound, 데이터베이스 목록, 카탈로그 capture(Glue 응답 해석 포함) |
| sources/warehouse_copy.py | SourceObject, Copied, copy_key, copy_location, count_sql | warehouse/warehouse_copy.py: 객체 복사, 카탈로그 복사, 삭제, client |
| bedrock.py | Price, PRICES(모델별 가격, inference profile은 그 모델 값), price_of, tokens_of, usd(호출의 비용, 가격 없는 모델은 None) | models/bedrock.py: model_client, question_client, QUESTION_CONFIG, drop_foreign_key, KEY |
| query/context.py | converse_within 전체 | - |

- **context.py:** converse_within은 core에 남는다. botocore 예외 대신 `core/outside_errors.py`(3단계에 application에 만든 것을 core로 옮김)로 읽는다. ReadTimeoutError와 ConnectionError(하위 클래스 포함)는 ModelBusy로, 오류 코드 _BUSY도 ModelBusy로, ValidationException과 너무 긴 프롬프트는 ContextTooLarge로 간다. 범위는 전과 같다.
- **QuestionRunner.model_client:** 기본값 question_client를 빼고 kw_only 필수 필드로 바꿨다. app.py, steward main, deployed_runner가 넘긴다.
- **client를 받아 부르는 모듈:** interpret.py, extract.py, review.py, shapes.py는 그대로 core에 있다. SDK를 import하지 않는다.
- **adapters가 쓰는 core의 이름:** 공개 이름으로 바꿨다. `_BUSY` → BUSY, `_parse` → column_profile_of, `_profiled` → profiled_column, `_named` → by_column, `_apportioned` → apportioned.
- **로그:** run_query의 로그는 core.analysis.athena의 logger로 남는다(adapter가 그 logger를 import한다). 모델 client의 `bedrock.key_dropped`는 adapters.models.bedrock의 logger가 된다.

## 6단계: 테스트의 자리

apps/api/tests에서 무엇을 시험하는지에 따라 각 패키지의 tests/로 옮겼다. 파일은 쪼개지 않았다.

- **apps/api/tests에 남은 것:** API의 앱과 fixture(app, client, as_user 등)를 쓰는 테스트, knoria_api를 import하는 테스트. conftest.py도 여기 있다(answerer의 conftest가 이것을 읽는다).
- **apps/worker/tests (knoria_worker를 API 없이 시험):** test_ontop_translator, test_operator_events, test_query_transient_boundary, test_warehouse_copy_steps
- **adapters/tests (저장소, AWS 호출 목록과 역할, 저장된 읽기의 가드; aws_sites와 code_paths 헬퍼 포함):** aws_sites, code_paths, test_analysis_start_race, test_aws_calls, test_change_claims, test_consistent_reads, test_document_counts, test_document_versions, test_document_writes, test_dynamo_repository, test_knowledge_store, test_narrow_roles, test_question_claims, test_question_store, test_store_annotations, test_store_contract, test_stored_reads, test_warehouse_copy_source
- **application/tests (흐름의 규칙):** test_answer_scope, test_conversation_chosen, test_erase_boundary, test_eval_after_pick, test_question_history, test_question_models, test_settings, test_small_talk, test_sparql_shapes
- **scripts/tests (scripts와 저장소 도구: precommit, rollback, release, CI, supply chain, ops):** test_api_types, test_ci_gate, test_ci_skips, test_cloudshell_deploy, test_data_diff_check, test_deploy_approval, test_deploy_env_check, test_deploy_lineage, test_deployed_commit, test_git_isolation, test_gold_derive, test_independence_report, test_merge_queue, test_model_account, test_model_budget, test_model_smoke, test_network_guard, test_ops_apply_edits, test_ops_fallthroughs, test_ops_reports, test_ops_results, test_ops_scan, test_precommit, test_precommit_cache, test_prompt_ab, test_release_scripts, test_rollback_check, test_rollback_to, test_scale_clone, test_supply_chain
- **scripts/tests 설정:** mypy는 이 폴더를 strict로 보지 않는다(`exclude`). 다른 패키지의 테스트와 같은 대우다. precommit의 tests_for가 이 폴더도 읽는다. prompt_ab의 fixture는 scripts/tests/fixtures/prompt_ab로 옮겼다.
- **증명:** 테스트 ID(파일 이름과 테스트 이름)의 집합이 옮기기 전과 같다. 바뀐 것은 경로뿐이다(6단계 보고).

## 7단계: application의 거절

- **Refused:** access.py와 question_intake.py는 HTTPException 대신 `application.refusals.Refused(status_code, detail)`를 낸다. application은 fastapi와 starlette를 import하지 않고, 의존성에서도 뺐다. 경계 테스트가 이를 지킨다.
- **앱의 답:**
  - API: exception handler가 `{"detail": ...}`를 그 상태 코드로 답한다. FastAPI가 HTTPException에 답하는 것과 같다.
  - answerer와 steward: 자기 HTTPException을 잡던 자리에서 Refused도 잡는다. 같은 오류 이벤트(message, status)를 낸다.
- **worker의 Lambda 묶음:** fastapi가 빠진다. worker는 웹을 쓰지 않는다.

## 남은 일 (이동과 별개)

- **dev-mode-dirs:** `[".."]`는 packages/ 전체를 sys.path에 올린다. 그래서 `apps`, `infra`, `mutants`(mutmut 결과)도 namespace 이름으로 import된다.
  - 쓰는 코드는 없다. 다만 오타가 조용히 빈 namespace가 될 수 있다.
  - 좁히려면 라이브러리 셋만 담은 폴더를 경로에 올리거나, hatchling의 dev-mode-exact를 써야 한다.
  - dev-mode-exact는 `sources` 경로 재작성과 함께 쓸 수 없다(hatchling이 거절한다). 그래서 지금은 두었다.
- **Settings:** application/settings.py에 API 인증 필드(cognito, origin, dev)도 함께 있다. 흐름이 읽는 설정과 앱의 인증 설정을 나누는 일은 순수 이동이 아니어서 하지 않았다. Settings(auth_mode=...)로 만드는 조립과 테스트가 많고, 두 BaseSettings가 같은 KNORIA_* 환경을 읽게 된다.
