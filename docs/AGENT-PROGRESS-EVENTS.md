# 에이전트 채팅 진행 이벤트 (`progress`, `result_ready`, `narration`)

문서 최종 답변의 `published_sections` 누적 전송은 [문단 스트리밍](DOCUMENT-ANSWER-STREAMING.md)을 참고한다.

answerer runtime의 `agent_run` 스트림(`knoria_answerer.agent_stream.stream`)에 더한 두 이벤트의
계약이다(`narration`은 나중에 더했다, 아래). 기존 이벤트(`accepted`, `agent_turn`, `stage`, `answer`, `done`, `working`, `error`)의
이름·필드·순서는 그대로다. 새 이벤트는 그 사이에 끼어들 뿐이므로, 모르는 `type`을 무시하는 기존
클라이언트(`web/src/lib/agentChat.ts`)는 그대로 동작한다. 턴 API(`GET /chat/turns/{id}`,
대화의 `/turns`)와 `TurnView`는 필드 하나(`narration`, 아래)만 더했다. 기존 필드는 그대로다.

둘 다 모델 호출을 더하지 않고 프롬프트도 바꾸지 않는다. 진행은 실행기가 이미 관찰하는
도구 시작·종료와 검토 단계에서 만들고(`application/questions/agent_steps.py`), 결과는 데이터
질문이 끝났을 때 이미 읽는 결과로 판정한다.

## `progress`

현재 단계 하나와 그 단계까지의 이력이다. 웹은 `history`를 한 줄의 칩으로 그린다
(`AgentLiveProgress`): 끝난 단계는 짧은 이름과 ✓(걸린 시간은 툴팁), 현재 단계는 오른쪽 끝에서
반짝이는 이름, 대상 낱말(`words`, 말줄임), 흐르는 초. 칩이 넷을 넘거나 폭이 모자라면 앞 칩부터
"···" 칩으로 접는다(누르면 목록). 줄바꿈·가로 스크롤 없이 높이는 같다. 짧은 이름은 웹의 번역
(`agent.steps`)이며 서버 `text`는 모르는 `step`에만 쓴다. 이 칩 줄(`ProgressChips`)이 실행 중의
유일한 진행 표시다: 스트림이 아직 `progress`를 보내지 않았거나 턴을 API로 읽을 때는 턴의
`progress`(관찰한 도구 단계)로, 에이전트가 아닌 질문은 `stage`/`step`으로 같은 칩을 그린다. 턴이
끝나면 "확인한 과정" 접기 안에, "···"이 여는 목록과 같은 유리 목록(`StepList`)으로 보인다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `type` | `"progress"` | |
| `turn_id` | string | 턴 ID (= `accepted.question_id`) |
| `sequence` | int | 현재 단계의 번호. 턴 안에서 감소하지 않고, 한 번 보낸 번호보다 낮은 번호를 다시 쓰지 않는다. 도구 호출로 끝난 응답의 소개 문장(`composing`)을 거둘 때는 그 앞 단계가 거둔 단계의 번호를 이어받는다(같은 번호에서 `step`만 바뀔 수 있다) |
| `step` | string | 단계 코드(아래 표). 바뀌지 않는 식별자 |
| `text` | string | `language`로 쓴 한 문장. 고정 템플릿에 `words`만 채운 것 |
| `words` | object | 문장을 채운 값. 키: `metric`, `table`, `document`(문자열), `done`, `total`(정수) |
| `language` | `"ko"`/`"en"`/`"ja"` | 턴의 응답 언어(없으면 `ko`) |
| `started_at` | ISO 8601 | 현재 단계가 시작된 서버 시각 |
| `finished_at` | ISO 8601 \| null | 현재 단계가 끝난 시각. 진행 중이면 null |
| `elapsed_ms` | int | 이벤트를 보낸 순간까지(끝났으면 끝날 때까지) 현재 단계의 경과 |
| `turn_elapsed_ms` | int | 턴 접수부터 지금(끝났으면 끝)까지 |
| `finished` | bool | 턴이 끝났는지. true인 이벤트가 그 연결의 마지막 `progress`다 |
| `first_result_ms` | int \| null | 턴 접수부터 첫 유용한 결과(첫 `result_ready` 또는 최종 답)까지 |
| `total_ms` | int \| null | 턴 접수부터 끝까지. 끝나기 전에는 null |
| `history` | array | 지금까지의 단계 전체(최근 64개), 순서대로. 각 항목은 `sequence`, `step`, `text`, `words`, `started_at`, `finished_at`, `elapsed_ms`. 마지막 항목이 현재 단계다 |

경과 시간 표시는 서버 시계를 믿지 말고 `elapsed_ms` + (받은 뒤 지난 클라이언트 시간)으로
센다. 같은 단계가 오래 걸려도 이벤트는 다시 오지 않는다(하트비트는 기존 `working`).

### 단계 코드

| `step` | 언제 | `words` | ko 문장 (en / ja는 `TEMPLATES`) |
|---|---|---|---|
| `understanding` | 첫 모델 응답 | – | 질문을 이해하고 있습니다 |
| `checking_definition` | `list_metrics`·`get_metric`·`describe_knowledge`·`explore_project_knowledge`·`get_source_context`, 용어 되묻기 준비 | `metric` 또는 `table` (있을 때) | '{metric}' 정의를 확인하고 있습니다 / '{table}' 정보를 확인하고 있습니다 / 프로젝트 정의를 확인하고 있습니다 |
| `choosing_service` | 서비스·항목 선택지(`clarify` kind choice) 준비 | – | 어느 서비스나 항목인지 고를 선택지를 준비하고 있습니다 |
| `reading_documents` | 문서·자료 묶음 도구 | `document` (있을 때) | '{document}' 자료를 읽고 있습니다 / 자료를 읽고 있습니다 |
| `reading_data` | 데이터 질문(`ask`, 사람의 되묻기 답) 실행·검토 | 분할이면 `done`, `total` | 데이터를 조회하고 있습니다 ({total}개 중 {done}개 완료) |
| `waiting_for_data` | 사용자당 데이터 질문 상한(429)으로 대기 | – | 앞선 데이터 질문이 끝나기를 기다리고 있습니다 |
| `reviewing_results` | 도구를 쓴 뒤의 모델 응답 | – | 확인한 내용을 살펴보고 있습니다 |
| `composing` | 답 본문 스트리밍(한 문장을 넘은 뒤: 도구 앞의 짧은 안내 한 문장은 그 응답의 단계로 둔다), `compose_answer`, 마지막 강제 정리 | – | 답변을 작성하고 있습니다 |
| `checking_answer` | 답의 요청 충족 검토(모델 호출이 실제로 있을 때만) | – | 답변이 질문의 모든 부분을 다루는지 확인하고 있습니다 |
| `coverage_repair` | 검토가 빠진 부분을 찾아 보완하는 응답 | – | 빠진 부분을 보완하고 있습니다 |

모르는 `step`은 `text`를 그대로 보여 주면 된다. 화면이 자체 번역을 쓰려면 `step` + `words`로
만든다. `words`에는 사람이 이미 화면에서 보는 말만 들어간다: 카탈로그의 지표·테이블 라벨,
문서 이름, 개수. 모델이 쓴 말, ID, SQL은 들어가지 않으며 ID와 같은 라벨이나 식별자 모양
(`_`/`.`가 있는 한 단어)의 라벨은 버린다. 한 줄로 정리하고 80자에서 자른다. 문서 이름은
보낼 때마다(실시간이든 재접속의 `history`든) 읽는 사람의 현재 문서 권한으로 다시 확인한다.
지금 볼 수 없는 문서(권한 철회·삭제)를 가리키는 단계는 `words` 없이 기본 문장으로 간다. 문서 이름은
원본이 정한 문자열이므로 반드시 텍스트로 그린다(HTML 해석 금지).

기간(period)은 진행 문장에 넣지 않는다. 데이터 엔진이 기간을 확정하는 것은 답을 낼 때이므로
`result_ready`의 결과(`answer.spec.period`)에서 보인다.

## `result_ready`

최종 답을 쓰기 전에 보여 줘도 되는 데이터 결과 하나다. 같은 턴에서 그 결과를 바꿀 수 있는
확인이 더는 남지 않았을 때만 보낸다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `type` | `"result_ready"` | |
| `turn_id` | string | 턴 ID |
| `part_id` | string | 결과(데이터 질문) ID. 턴의 `question_ids`·분할 부분 ID와 같다. 화면의 키로 쓴다 |
| `call_id` | string | 이 결과를 낸 도구 호출 ID (`agent_turn.turn.calls[].id`) |
| `index`, `of` | int | 분할 질문 안의 위치와 부분 수. 분할이 아니면 0, 1 |
| `ready_at` | ISO 8601 | 결과가 확정된 서버 시각 |
| `elapsed_ms` | int | 턴 접수부터 `ready_at`까지 |
| `question` | Question | 공개 질문 필터(`knoria_api.questions.get_question`)를 지금 거친 질문. `GET /chat/questions/{part_id}`와 같은 모양이라 기존 `AnswerSlot`에 그대로 넘길 수 있다. 행 `answer.rows`, 열 `answer.columns`·`column_types`, 읽는 법 `answer.column_readings`, 안내 `answer.notes`, 기간 `answer.spec.period` |

### 보내는 조건

데이터 질문의 결과(분할이면 각 부분)가 다음을 모두 만족할 때 확정된다(`agent_steps.settled`):

- 상태가 `answered`다. 기간 해석, 정의·범위·서비스 되묻기는 데이터 엔진이 답 전에 끝낸다.
  그중 하나라도 사람에게 물어야 하면 그 결과는 `needs_clarification`이므로 보내지 않는다.
- 현재 권한에서 가려지지 않았다(`withheld` 아님).
- 요청 충족 검토가 다시 계산하거나 사람에게 물을 수 있는 표시가 없다: 함께 계획한 지표를
  답하지 못함(`planned_figures`), 계산하지 못한 지표(`figures_not_computed`), 사람이 서비스를
  정하지 않아 여러 서비스 중 하나만 읽음(`services_not_read`). 이런 결과는 일찍 보이지 않고
  최종 답과 함께 보인다.

확정된 결과는 다시 계산되지 않는다. 보완 응답은 빠진 부분만 새 데이터 질문으로 계산하고,
그 새 결과가 조건을 만족하면 따로 `result_ready`로 온다.

- 분할 질문은 부분마다 따로 확정되어, 끝나는 대로 온다. 다른 부분이 아직 실행 중이거나
  되묻기로 끝나도 확정된 부분은 그대로이며, 되묻는 부분은 보내지 않는다(그 카드는 기존처럼
  최종 `answer`와 턴 아래 결과에 한 번 보인다). 되묻는 부분에 답하면 그 부분만 이어서 계산된다.
- 스트림은 보내기 직전에 그 결과를 공개 필터로 다시 읽는다. 지금 가려졌거나 이 턴의 결과가
  아니면 보내지 않는다(그 연결에서 다시 시도하지 않는다).
- 턴 중지·실패 뒤에는 새 `result_ready`를 보내지 않는다(각 `result_ready` 직전에 턴을 다시 읽는다). 이미 보낸 결과는 실제로 계산되어
  검증된 결과이며, 기존 화면도 끝난 턴 아래에 그 결과를 보인다.

## `narration`

턴이 일하는 동안 사람에게 하는 말을 한 줄씩 **쌓는다**(`progress`처럼 교체하지 않는다). 웹은 지금
이 줄을 그리지 않는다(2026-10-28, 실행 중에도 끝난 답 위에도). 모델 호출을 더하지 않고 프롬프트도 바꾸지 않는다
(`agent_steps.narrate_agent`, `narrate_plan`, `narrate_data`).

| 필드 | 형식 | 뜻 |
|---|---|---|
| `type` | `"narration"` | |
| `turn_id` | string | 턴 ID |
| `sequence` | int | 턴 안의 줄 번호, 1부터 1씩. 한 연결에서 같은 번호는 한 번만 오고, 재접속하면 처음부터 다시 온다(번호로 중복을 거른다) |
| `source` | `"agent"`/`"host"` | `agent`: 에이전트가 도구를 부르기 전에 쓴 자기 문장. `host`: 데이터 결과가 이미 정한 사실 |
| `kind` | string | `preface`(agent). host: 계산 시작 전 `plan`, `plan_period`, `plan_default_filter`; 결과 뒤 `metric`, `period`, `default_filter`, `rows`, `no_rows`. 모르는 kind는 `text`를 그대로 보인다 |
| `text` | string | 보일 문장. host 줄은 `language`의 고정 템플릿(`agent_steps.NARRATION`)에 `words`를 채운 것 |
| `words` | object | host 줄을 채운 값: `metric`, `table`(카탈로그 라벨), `start`, `end`, `latest`(날짜), `whole`(1: 전체 기간), `term`(기본 필터 용어), `rows`(행 수). agent 줄은 `{}` |
| `language` | `"ko"`/`"en"`/`"ja"` | 턴의 응답 언어 |
| `at` | ISO 8601 | 줄이 생긴 서버 시각 |
| `final` | bool | 늘 true(완성된 한 줄). 그 문장이 만들어지는 동안의 글자는 지금처럼 `agent_turn.turn.draft`로 흐르고, 응답이 도구 호출로 끝나는 순간 이 줄로 남는다. `delta`는 보내지 않는다 |

- agent 줄: 도구 호출로 끝난 응답의 글(지금까지 `composing`으로 보였다가 거둬지던 소개 문장).
  한 줄로 정리하고 400자에서 자른다. 턴이 자료(source)를 읽었으면 보내지 않는다(그 글은 검사
  뒤에만 보이는 draft와 같다). 답의 내부 이름 검사(`agent_words.leaks`)에 걸리면 보내지 않는다.
  최종 답은 지금처럼 검사 뒤 `answer`로 온다.
- host 계획 줄(SQL이 돌기 전, 미래형): 데이터 질문(분할이면 부분마다)의 spec이 정해지고 SQL을
  돌리기 직전에 엔진이 `spec_running.plans`로 알리면, 질문 실행기가 그 계산을 실행 중인 질문의
  `planned`(`question_store.PlannedCalculation`: 지표 ID와 결과 열 이름, 기간 `start`/`end` 또는
  `latest`/`whole`, 기본 필터 용어)로 `query` 단계와 함께 저장한다. MCP `get_question`은 실행 중인
  질문에만 `planned`를 보이고, 에이전트(`mcp_contract.agent._wait_question`)가 그것을 읽는 대로
  `agent_steps.narrate_plan`이 한 번 말한다: "'총 통화 수'을(를) '교대조 실적'에서 전체 기간으로
  계산하겠습니다", "기본 필터 '우리 회사'을(를) 적용합니다". 지표 라벨은 이 턴의 도구 결과가 준 것,
  없으면 결과 열 이름(내부 이름 검사를 거친다), 둘 다 없으면 기간만(`plan_period`). `planned`는
  질문이 끝나면 지워지고, 데이터 범위가 좁혀진 사람에게는 보이지 않는다(`answer_scope.SAID_QUESTION`;
  그때는 결과 뒤 줄만 온다). QuerySpec 경로만 계획을 알린다(Ontop·직접 SQL은 결과 뒤 줄만).
- host 결과 줄(결과 뒤, 과거형): 답한 데이터 질문(분할이면 답한 부분마다) 한 번씩. 계획 줄을 이미
  말한 부분은 결과 행 수 한 줄("결과 N행을 받았습니다", 한 칸이면 "수치를 받았습니다")만. 계획을
  못 본 부분(빨리 끝났거나 다른 경로)은 많아야 네 줄: 지표와 테이블(그 계산의 spec이 잰 지표 ID를
  이 턴의 도구 결과가 준 라벨로; 라벨이 없으면 줄이 없다), 읽은 기간(`period`, 없으면
  `period.latest`/`period.whole` 메모로 "전체 기간"), 기본 필터(`scope.default_filter` 메모의 용어),
  결과 행 수. 되묻기·가려짐(withheld)·실패한 결과는 말하지 않는다. ID·SQL은 들어가지 않는다.
- 턴의 `narration`(최근 64줄)에 저장되고, 비어 있으면 저장하지 않는다(기존 reader는 모르는 필드를
  무시한다).
- 턴이 끝난 뒤에도 남는다: `TurnView.narration`(턴 API, 대화의 `/turns`, 스트림의 `agent_turn`)은
  각 줄의 `sequence`, `source`, `kind`, `text`(턴의 언어로 말한 문장)다. 가려진(withheld) 턴은 빈
  목록이다. 웹은 그리지 않는다.

```json
{"type": "narration", "turn_id": "question-…", "sequence": 1, "source": "agent", "kind": "preface",
 "text": "'총 통화 수'를 교대조 실적의 통화 건수 합계로 보겠습니다.", "words": {}, "language": "ko",
 "at": "2026-10-27T03:12:04.120+00:00", "final": true}
{"type": "narration", "turn_id": "question-…", "sequence": 2, "source": "host", "kind": "plan",
 "text": "'총 통화 수'을(를) '교대조 실적'에서 전체 기간으로 계산하겠습니다",
 "words": {"metric": "총 통화 수", "table": "교대조 실적", "whole": 1}, "language": "ko",
 "at": "2026-10-27T03:12:06.020+00:00", "final": true}
{"type": "narration", "turn_id": "question-…", "sequence": 3, "source": "host", "kind": "rows",
 "text": "수치를 받았습니다", "words": {}, "language": "ko",
 "at": "2026-10-27T03:12:09.410+00:00", "final": true}
```

## 순서 보장

한 연결 안에서:

1. `accepted`가 처음이다.
2. 스트림이 깨어날 때마다(체크포인트·로컬 알림): 새 revision이면 `agent_turn`, 새 줄마다
   `narration`(번호 순), 현재 단계나
   그 `words`가 바뀌었으면 `progress`, 새로 확정된 결과마다 `result_ready`(확정된 순서) 순으로
   보낸다. 깨어나는 사이에 지나간 단계는 별도 이벤트 없이 다음 `progress`의 `history`에 있다.
3. 모든 `progress`와 `result_ready`는 `answer`보다 먼저 온다. 턴이 끝나면 `finished: true`인
   마지막 `progress`, 남은 `result_ready`, `answer`, `done` 순이다.
4. `progress.sequence`는 감소하지 않는다. 같은 `part_id`는 한 연결에서 한 번만 온다.
   같은 번호의 `progress`가 다시 오면(단계·`words`·이력이 바뀐 경우) 앞의 것을 대신한다.
5. 다시 연결하면(같은 턴 ID로 `agent_run`) 현재 `progress`(전체 `history` 포함)와 지금까지
   확정된 `result_ready`가 다시 온다. 클라이언트는 `part_id`로 중복을 걸러 낸다.
6. `agent_turn.turn.withheld`가 있는(권한이 좁아진) 동안에는 `progress`·`result_ready`·`narration`을 보내지 않는다.
   withheld를 받으면 이미 그린 진행 문장과 결과도 기존 draft 규칙처럼 가린다.

분할 질문에서 부분이 확정되거나 완료 수가 바뀌면 체크포인트가 한 번 더 저장되어, 내용이 같고
revision만 큰 `agent_turn`이 하나 더 올 수 있다. 기존 클라이언트의 `mergeTurns`는 revision으로
처리하므로 영향이 없다.

## 지표

- 턴(checkpoint): `steps`(이력), `ready`(확정 결과 ID와 시각), `first_result_at`. 기존 reader가
  모르는 필드는 무시된다(`AgentTurn`은 `extra="allow"`, 비어 있으면 저장하지 않는다).
- trace: `agent` span의 `first_result_ms`, `total_ms`, `results_early`(일찍 보낸 결과 수).
- 평가: 각 결과의 `first_result_ms`(엔진 경로는 답까지의 시간, 에이전트 경로는 첫 턴의 첫
  유용한 결과). 요약(`EvaluationSummary`)에 `first_result_p50_ms`, `first_result_p95_ms`.
  실패·중지된 답은 percentile에서 뺀다(기존 latency와 같다).

## 예

```json
{"type": "progress", "turn_id": "question-…", "sequence": 4, "step": "reading_data",
 "text": "데이터를 조회하고 있습니다 (2개 중 1개 완료)", "words": {"done": 1, "total": 2},
 "language": "ko", "started_at": "2026-10-24T03:12:05.120+00:00", "finished_at": null,
 "elapsed_ms": 2310, "turn_elapsed_ms": 6840, "finished": false,
 "first_result_ms": 6790, "total_ms": null,
 "history": [{"sequence": 1, "step": "understanding", "text": "질문을 이해하고 있습니다", "…": "…"}]}
{"type": "result_ready", "turn_id": "question-…", "part_id": "question-…-a1", "call_id": "tooluse_…",
 "index": 0, "of": 2, "ready_at": "2026-10-24T03:12:06.910+00:00", "elapsed_ms": 6790,
 "question": {"id": "question-…-a1", "status": "answered", "agent_turn_id": "question-…",
              "answer": {"columns": ["…"], "rows": [["…"]], "column_readings": ["…"], "notes": []}}}
```

## 웹의 관찰자

웹(`lib/agentChat.ts`)은 턴마다 연결을 하나만 연다. 실행 중에 화면을 떠났다가(SPA 안의 이동)
돌아오면 새 화면은 살아 있는 연결에 붙고, 그 연결이 지금까지 받은 연결 상태·마지막
`agent_turn`·현재 `progress`·`result_ready`를 먼저 받은 뒤 이후 이벤트를 받는다. 떠난 화면은
`leaveAgent`로 빠진다. 전체 새로고침은 새 연결을 열고 서버가 같은 내용을 다시 보낸다.
관찰자·연결·화면 상태는 (프로젝트, 턴)마다 따로다. 같은 화면이 다른 프로젝트로 바뀌면 이전 프로젝트의
연결에서 빠지고(연결은 계속된다) 그 프로젝트의 이벤트를 새 프로젝트의 캐시나 화면에 쓰지 않는다.
돌아오면 다시 붙어 그동안의 내용을 받는다.
