# 에이전트 채팅 진행 이벤트 (`progress`, `result_ready`, `calculation_ready`, `narration`)

문서 최종 답변의 `published_sections` 누적 전송은 [문단 스트리밍](DOCUMENT-ANSWER-STREAMING.md)을 참고한다.

answerer runtime의 `agent_run` 스트림(`knoria_answerer.agent_stream.stream`)에서 전달하는 진행·결과
이벤트의 계약이다. 기존 이벤트(`accepted`, `agent_turn`, `stage`, `answer`, `done`, `working`, `error`)의
이름·필드·순서는 그대로다. 새 이벤트는 그 사이에 끼어들 뿐이므로, 모르는 `type`을 무시하는 기존
클라이언트(`web/src/lib/agentChat.ts`)는 그대로 동작한다. 턴 API(`GET /chat/turns/{id}`,
대화의 `/turns`)와 `TurnView`에는 `narration`, `current_plans`, `calculation_previews`가 더해졌다.

이 이벤트는 모델 호출을 더하지 않고 프롬프트도 바꾸지 않는다. 진행은 실행기가 이미 관찰하는
도구 시작·종료와 검토 단계에서 만들고(`application/questions/agent_steps.py`), 결과는 데이터
질문의 검증된 계산과 최종 결과에서 판정한다.

## `progress`

현재 단계 하나와 그 단계까지의 이력이다. 웹은 실행 중 답변 진행 자리(`CurrentStage`)에 지금
단계 하나만 보이고, 다음 단계가 오면 그 자리에서 바꾼다(옆으로 쌓지 않는다). 단계 이름 아래에는
목적 문장, 그 단계 동안의 에이전트 안내와 결과 줄(`narration`), 읽은 라벨(`words`)을 보인다.
계산 기준은 `current_plans`로 따로 보여 준다. 짧은 이름은 웹 번역(`agent.steps`)을 사용하며
모르는 단계는 서버 `text`를 사용한다. 스트림이 아직 도착하지 않았으면 턴의 원래 `progress`,
에이전트가 아닌 질문은 `stage`/`step`을 사용한다. 턴이 끝나면 한 줄 요약(상태 · 단계 수 · 초)으로
가라앉고, 단계 이력은 "진행 기록"과 답의 "자세히 보기"에서 세로 타임라인(`ProgressTimeline`)으로
본다: 턴 접수부터의 시각(`started_at` − 턴 `created_at`), 상태 표시, 단계 문장, 그 아래 줄.
시간만으로 새로운 단계를 만들어 내지 않는다.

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
| `first_result_ms` | int \| null | 턴 접수부터 첫 유용한 결과(`calculation_ready`, `result_ready` 또는 최종 답)의 서버 관찰까지. 실제 화면 표시는 별도 계측 |
| `total_ms` | int \| null | 턴 접수부터 끝까지. 끝나기 전에는 null |
| `history` | array | 지금까지의 단계 전체(최근 64개), 순서대로. 각 항목은 `sequence`, `step`, `text`, `words`, `started_at`, `finished_at`, `elapsed_ms`. 마지막 항목이 현재 단계다 |

경과 시간 표시는 서버 시계를 믿지 말고 `elapsed_ms` + (받은 뒤 지난 클라이언트 시간)으로
센다. 같은 단계가 오래 걸려도 이벤트는 다시 오지 않는다(하트비트는 기존 `working`).

### 단계 코드

| `step` | 언제 | `words` | ko 문장 (en / ja는 `TEMPLATES`) |
|---|---|---|---|
| `understanding` | 첫 모델 응답 | – | 질문을 이해하고 있습니다 |
| `retrying_model` | 응답 내용이 도착하기 전의 일시적 AI 연결 실패를 재시도함 | – | AI 연결을 다시 시도하고 있습니다 |
| `checking_definition` | `list_metrics`·`get_metric`·`describe_knowledge`·`explore_project_knowledge`·`get_source_context`, 용어 되묻기 준비 | `metric` 또는 `table` (있을 때) | '{metric}' 정의를 확인하고 있습니다 / '{table}' 정보를 확인하고 있습니다 / 프로젝트 정의를 확인하고 있습니다 |
| `choosing_service` | 서비스·항목 선택지(`clarify` kind choice) 준비 | – | 어느 서비스나 항목인지 고를 선택지를 준비하고 있습니다 |
| `reading_documents` | 문서·자료 묶음 도구 | `document` (있을 때) | '{document}' 자료를 읽고 있습니다 / 자료를 읽고 있습니다 |
| `reading_data` | 데이터 질문(`ask`, 사람의 되묻기 답) 실행·검토 | 분할이면 `done`, `total` | 데이터를 조회하고 있습니다 ({total}개 중 {done}개 완료) |
| `waiting_for_data` | 사용자당 데이터 질문 상한(429)으로 대기 | – | 앞선 데이터 질문이 끝나기를 기다리고 있습니다 |
| `reviewing_results` | 도구를 쓴 뒤의 모델 응답 | – | 확인한 내용을 살펴보고 있습니다 |
| `composing` | 답 본문 스트리밍(한 문장을 넘은 뒤: 도구 앞의 짧은 안내 한 문장은 그 응답의 단계로 둔다), `compose_answer`, 마지막 강제 정리 | – | 답변을 작성하고 있습니다 |
| `checking_answer` | 답의 요청 충족 검토(모델 호출이 실제로 있을 때만) | – | 답변이 질문의 모든 부분을 다루는지 확인하고 있습니다 |
| `coverage_repair` | 검토가 빠진 부분을 찾아 보완하는 응답 | – | 빠진 부분을 보완하고 있습니다 |
| `preparing_knowledge` | 질문 실행기가 승인 지식·대화·정의를 읽기 시작함 | – | 접근 가능한 프로젝트 지식과 정의를 준비하고 있습니다 |
| `searching_schema` | 질문에 필요한 테이블과 연결을 실제로 검색함 | – | 질문에 필요한 데이터와 연결 관계를 찾고 있습니다 |
| `interpreting_question` | 첫 해석 또는 오류 뒤 재해석 | – | 찾은 지식으로 지표와 계산 조건을 확인하고 있습니다 |
| `checking_data_dates` | 계산에 필요한 데이터의 날짜 확인 | – | 계산에 필요한 데이터의 기준 날짜를 확인하고 있습니다 |
| `running_query` | 검증한 계획의 SQL 실행 | – | 확인한 조건으로 데이터를 계산하고 있습니다 |
| `verifying_result` | 질문과 계산 결과를 검토 | – | 계산 결과가 질문의 의미와 맞는지 검토하고 있습니다 |
| `finding_evidence` | 계산 뒤 함께 보여 줄 문서 근거를 확인 | – | 계산 결과와 함께 보여 드릴 문서 근거를 확인하고 있습니다 |

일시적인 AI 오류는 해당 모델 응답에 한해 0.75초 뒤 한 번 재시도한다. 텍스트·도구 입력·
추론 내용·사용량이 도착한 호출은 재시도하지 않는다. SDK의 자동 재시도는 꺼져 있으며,
호스트가 취소·권한·실행 기한을 다시 확인하고 호출 한도 안에서 lease를 갱신한 뒤 요청한다.
이미 실행한 데이터 도구는 다시 실행하지 않는다. 첫 실패의 사용량이 없으면 턴의 총 비용은
미확인으로 유지한다. `agent.model_retry`와 `model_stream.transport`·`phase`는 요청 내용을
기록하지 않고 재시도와 연결 실패 위치를 추적한다.

모르는 `step`은 `text`를 그대로 보여 주면 된다. 화면이 자체 번역을 쓰려면 `step` + `words`로
만든다. `words`에는 사람이 이미 화면에서 보는 말만 들어간다: 카탈로그의 지표·테이블 라벨,
문서 이름, 개수. 모델이 쓴 말, ID, SQL은 들어가지 않으며 ID와 같은 라벨이나 식별자 모양
(`_`/`.`가 있는 한 단어)의 라벨은 버린다. 한 줄로 정리하고 80자에서 자른다. 문서 이름은
보낼 때마다(실시간이든 재접속의 `history`든) 읽는 사람의 현재 문서 권한으로 다시 확인한다.
지금 볼 수 없는 문서(권한 철회·삭제)를 가리키는 단계는 `words` 없이 기본 문장으로 간다. 문서 이름은
원본이 정한 문자열이므로 반드시 텍스트로 그린다(HTML 해석 금지).

기간(period)은 일반 단계 문장에 임의로 넣지 않는다. 엔진이 해석한 기간은 `current_plans`,
검증된 계산과 최종 답의 기간은 각각의 결과에서 보여 준다.

## `agent_turn.turn.current_plans`

현재 검증된 실행 계획을 보여 주는 배열이다. 계산 결과가 아니며 이후 검토에서 거절되거나
재계산될 수 있다. 각 `agent_turn`의 배열로 이전 배열 전체를 교체한다. 누적하거나 이전
계획을 복원하지 않는다. API 조회·재접속도 같은 계약이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `question_id` | string | 실행 중인 데이터 질문 또는 분할 부분 ID |
| `revision` | int | 계획과 같은 쓰기로 저장한 질문 진행 번호 |
| `attempt` | int | 현재 해석·재해석 차수 |
| `stage`, `step` | string | 실제 경로와 관찰한 단계 |
| `measures`, `groups` | string[] | 지표와 묶음의 공개 라벨 |
| `filters` | string[] | 적용된 **기본 조건** 라벨. 전체 SQL 조건 목록은 아님 |
| `relationships` | string[] | 참조와 지정한 관계의 공개 라벨 |
| `period` | string | 계획이 해석한 기간의 현지화 문장 |

계획은 SQL 실행 직전 `spec_running.plans`에서 받아 `query` 진행과 함께 저장한다.
`prepare`·`search`·`interpret`·`retry`·`data_clock`이나 다른 경로로 넘어가면 지운다.
질문 완료·취소·권한 축소도 지운다. 다른 부분의 계획은 유지한다. 서버는 오래된 큐의
진행 프레임을 전달해도 계획만큼은 최근 권한 확인을 거친 턴의 관찰값으로 교체한다.
지표 라벨은 도구가 준 라벨을 우선하고, 나머지 라벨도 내부 식별자 검사를 통과해야 한다.
계획을 `narration`에 남기지 않으며 이전 배포가 저장한 계획 종류의 narration도 공개하지 않는다.

## `result_ready`

최종 답을 쓰기 전에 보여 줘도 되는 데이터 결과 하나다. 같은 턴에서 그 결과를 바꿀 수 있는
확인이 더는 남지 않았을 때만 보낸다.

이 판정 시점은 그대로다. 데이터 질문은 문서 근거와 시작한 대체 경로의 비용 정산을
마쳐야 최종 답을 저장한다. 근거만 기다리는 검증된 계산은 아래 `calculation_ready`라는
별도 계약으로 미리 보이며, 원시 SQL 행을 `result_ready`로 보내지 않는다.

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

## `calculation_ready`: 문서 근거를 기다리는 계산

`self.ask`가 컴파일·실행·검토·최종 의미/권한 게이트를 모두 마친 뒤에만 준비한다.
문서 근거 future가 150ms 안에 끝나면 미리보기 복사나 저장을 하지 않는다. 여전히 기다리는
경우 현재 실행 lease를 조건으로 검증된 계산을 저장하고, 기존 35초의 **남은 시간**만
기다린다. 관찰 저장은 해당 run이 소유하는 작업으로 병행한다. 근거가 먼저 끝나면 관찰
저장을 기다리지 않고 최종 답을 저장·공개하며, worker는 반환 전에 남은 관찰 작업을 회수한다.
늦은 관찰 쓰기는 종료 상태/실행 lease 조건으로 거절된다. 미리 시작된 future가 없는 기존
동기 근거 읽기는 그대로 수행하며 미리보기를 만들지 않는다. 응답 전에 실행 전체를 기다리는
로컬 `InlineQuestionStarter`도 미리보기를 끈다. 비동기 Lambda/Background starter의 조회·스트림은 지원한다.

`Question.status`는 계속 `running`이고 `answer`·`finished_at`은 바꾸지 않는다. 실행권과
사용자 슬롯은 worker가 근거 확인·최종 비용 저장까지 유지한다. 최종 답을 일찍 반환하거나
근거 작업을 별도 수명 없는 스레드로 넘기지 않는다. 부족한 지표·선택하지 않은 서비스 등
추가 판단을 요구하는 답에는 미리보기를 만들지 않는다.

- 공개 `Question.calculation_preview`: `id`, `revision`, `created_at`, `expires_at`, `answer`.
  `Question.revision`은 조회한 저장소 revision이다. 내부 실행 토큰을 포함한 원본은 보통의
  직렬화에서 제외하고, 현재 lease·취소·만료와 기존 `within_scope`를 통과해야 공개 필드를 채운다.
- `TurnView.calculation_previews`: `{part_id, call_id, preview_id, ready_at}` 배열.
  매번 전체를 교체한다. 근거를 기다리는 동안 에이전트는 계속 동일 질문을 관찰한다.
- 스트림 `calculation_ready`: `turn_id`, `part_id`, `call_id`, `preview_id`, `ready_at`,
  `elapsed_ms`, `question`. 보내기 직전에 공개 질문을 다시 읽고 미리보기 ID를 대조한다.
  재접속은 현재 유효한 미리보기만 다시 전달한다.

화면은 이 값이 계산 검증을 마쳤지만 근거 확인은 진행 중임을 표시한다. 새 질문 revision이
미리보기를 제거했거나, ID가 바뀌었거나, 취소·만료·권한 축소가 있으면 즉시 거둔다. 오래된
이벤트가 새 revision을 덮어써서는 안 된다. 최종 `answered` 답이 있으면 최종 답을 우선한다.
재claim과 최종 쓰기는 내부 미리보기도 지운다. 미리보기의 비용·시간은 최종 정산이 아니다.
Ontop 우선순위와 대체 경로 종료/정산 대기는 바꾸지 않는다.

## `narration`

턴이 일하는 동안 사람에게 하는 말을 한 줄씩 **쌓는다**(`progress`처럼 교체하지 않는다).
웹은 승인된 `source=agent` 안내를 본문에 유지하며, `source=host` 결과 문장은 본문에 누적하지 않는다.
모델 호출을 더하지 않고 프롬프트도 바꾸지 않는다
(`agent_steps.narrate_agent`, `narrate_data`). 실행 계획은 위 `current_plans`로만 보인다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `type` | `"narration"` | |
| `turn_id` | string | 턴 ID |
| `sequence` | int | 턴 안의 줄 번호, 1부터 1씩. 한 연결에서 같은 번호는 한 번만 오고, 재접속하면 처음부터 다시 온다(번호로 중복을 거른다) |
| `source` | `"agent"`/`"host"` | `agent`: 에이전트가 도구를 부르기 전에 쓴 자기 문장. `host`: 데이터 결과가 이미 정한 사실 |
| `kind` | string | `preface`(agent). host: 결과 뒤 `metric`, `period`, `default_filter`, `rows`, `no_rows`. 모르는 kind는 `text`를 그대로 보인다 |
| `text` | string | 보일 문장. host 줄은 `language`의 고정 템플릿(`agent_steps.NARRATION`)에 `words`를 채운 것 |
| `words` | object | host 줄을 채운 값: `metric`, `table`(카탈로그 라벨), `start`, `end`, `latest`(날짜), `whole`(1: 전체 기간), `term`(기본 필터 용어), `rows`(행 수). agent 줄은 `{}` |
| `language` | `"ko"`/`"en"`/`"ja"` | 턴의 응답 언어 |
| `at` | ISO 8601 | 줄이 생긴 서버 시각 |
| `final` | bool | 늘 true(완성된 한 줄). 그 문장이 만들어지는 동안의 글자는 지금처럼 `agent_turn.turn.draft`로 흐르고, 응답이 도구 호출로 끝나는 순간 이 줄로 남는다. `delta`는 보내지 않는다 |

- agent 줄: 도구 호출로 끝난 응답의 글(지금까지 `composing`으로 보였다가 거둬지던 소개 문장).
  한 줄로 정리하고 400자에서 자른다. 턴이 자료(source)를 읽었으면 보내지 않는다(그 글은 검사
  뒤에만 보이는 draft와 같다). 답의 내부 이름 검사(`agent_words.leaks`)에 걸리면 보내지 않는다.
  최종 답은 지금처럼 검사 뒤 `answer`로 온다.
- host 결과 줄(결과 뒤, 과거형): 답한 데이터 질문(분할이면 답한 부분마다) 한 번씩,
  많아야 네 줄: 지표와 테이블(그 계산의 spec이 잰 지표 ID를
  이 턴의 도구 결과가 준 라벨로; 라벨이 없으면 줄이 없다), 읽은 기간(`period`, 없으면
  `period.latest`/`period.whole` 메모로 "전체 기간"), 기본 필터(`scope.default_filter` 메모의 용어),
  결과 행 수. 되묻기·가려짐(withheld)·실패한 결과는 말하지 않는다. ID·SQL은 들어가지 않는다.
- 턴의 `narration`(최근 64줄)에 저장되고, 비어 있으면 저장하지 않는다(기존 reader는 모르는 필드를
  무시한다).
- 턴이 끝난 뒤에도 남는다: `TurnView.narration`(턴 API, 대화의 `/turns`, 스트림의 `agent_turn`)은
  각 줄의 `sequence`, `source`, `kind`, `text`(턴의 언어로 말한 문장), `at`(줄이 생긴 서버 시각,
  단계의 `started_at`과 같은 시계; 기록이 없으면 null)이다. 가려진(withheld) 턴은 빈 목록이다. 웹은
  이 중 `source=agent` 안내만 본문에 유지하고, 다시 연 턴의 타임라인은 `at`으로 각 줄을 그 단계 아래에 둔다.

```json
{"type": "narration", "turn_id": "question-…", "sequence": 1, "source": "agent", "kind": "preface",
 "text": "'총 통화 수'를 교대조 실적의 통화 건수 합계로 보겠습니다.", "words": {}, "language": "ko",
 "at": "2026-10-27T03:12:04.120+00:00", "final": true}
{"type": "narration", "turn_id": "question-…", "sequence": 2, "source": "host", "kind": "rows",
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
