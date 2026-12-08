# QuerySpec 컴파일러 설계 (2단계): 논리 계획, 불변식, 독립 검증

`QuerySpec → resolve → plan → check → rewrite → lower → render`. 지금의 컴파일러는 안전한 SQL
빌더다. 주입 경로가 없고, N:1 조인과 drill-across로 fan/chasm trap을 막는다. 그러나 계획(IR)도
불변식도 없어서 **틀린 조합이 구조적으로 불가능하지 않다**. 1단계에서 고친 결함 16건(top+시간,
지표별 날짜, rows_in 키·규칙, 비가산 재집계, 빈 기간, 스냅샷, 퍼널, 버려지는 필드)은 각각 따로 생긴
버그가 아니라 이 한 가지의 증상이다. 이 문서는 그 증상들을 **불가능하게** 만드는 구조를 정한다.

목표는 두 문장으로 말할 수 있어야 한다.

1. 모든 spec은 불변식을 통과한 계획이 되거나, 코드가 붙은 거절을 받는다. 불변식 중 넷은 타입이라서
   어기는 계획을 만들 수조차 없다.
2. 생성한 spec 1만 건(그중 60% 이상은 거절되지 않고 컴파일됨)에서, 컴파일된 SQL의 실행 결과와
   **계획을 거치지 않고 spec의 정의대로 직접 센 결과**가 한 건도 다르지 않다.

비목표: 모델이 쓰는 QuerySpec의 모양을 크게 바꾸는 것(계약은 유지하고 좁히기만 한다), SQL 엔진을
바꾸는 것(Athena/Trino 유지), Ontop·직접 SQL 경로를 이 계획으로 옮기는 것(그 경로의 권한 강제는
4단계의 엔진 수준 범위 뷰로 푼다).

## 1. 진단: 지금 무엇이 틀린 조합을 허락하나

| 지금 | 결과 |
|---|---|
| QuerySpec(LLM 계약)을 `model_copy`로 고쳐 쓰며 내부 표현으로도 쓴다 | 한 경로가 고친 필드를 다른 경로가 모른다(over의 기간, 파생값의 기간 이동) |
| 가변 빌더(`OneTable`)가 단계 사이에 숨은 상태를 넘긴다(`period_time`, `rows.beside`, `gaps`, `positions`, `snapshot_last`) | 단계 순서가 의미를 바꾼다. 출력 위치(1-based)를 문자열 계산으로 맞춘다 |
| 측정값에 집계 시간 차원·가산성이 없다 | 두 번째 지표가 첫 지표의 날짜로 기간을 받았고, 고유 수를 누적했다 |
| 정렬·자르기가 모양마다 따로 있었다 | top + 시간 차원이 "시간순 첫 n개"였다 |
| 조합 검사가 없다 | 필드가 조용히 버려졌다(1단계 `compiler/fields.py`가 알려진 조합만 막는다) |
| 노트를 SQL을 만드는 코드 옆에서 손으로 붙인다 | 계산과 설명이 어긋날 수 있다(기간을 걸었는데 "기간을 지정하지 않아") |
| 술어의 NULL 의미와 규칙 적용 순서가 정의되지 않았다 | `= KR` + `!= KR` ≠ 전체(j_null), 규칙이 뺀 행이 "이전 결제"가 된다(k_gap) |
| 골든이 자기 출력을 기록한다 | 변이 22개 중 10개가 살아남았다. 부모 중복으로 부푼 값을 정답으로 저장했다 |

1단계의 수정은 이 구조 위의 절차적 방어다. 2단계에서 다시 짜지만, 1단계의 의미 테스트
(`test_query_semantics.py`의 41건과 각 수정의 red→green 테스트)는 **그대로 합격 기준**이 된다.

## 2. 파이프라인과 단계별 타입

```
QuerySpec (계약, 불변, 모델이 쓴다)
  │ resolve   이름·경로·날짜·단위를 지식에 묶는다. 모호하면 코드 붙은 ResolveError
  ▼
BoundSpec (불변, 모든 참조가 지식 객체)          ← 명세 해석기(5장)가 읽는 것도 이것
  │ plan      모양별 순수 함수가 LogicalPlan DAG를 만든다
  ▼
LogicalPlan (불변 DAG, 노드마다 출처 spec 필드 경로)
  │ check     노드를 가로지르는 불변식. 어기면 코드 붙은 PlanError
  │ rewrite   술어 내리기, 스캔 공유, 파티션 가지치기 보장
  ▼
LogicalPlan (정규형)
  │ lower     노드 → sqlglot 트리 (결정적 별칭)
  │ render    Trino SQL + explain 트리 + 노트(계획 노드에서 파생)
  ▼
Compiled { sql, checked_sql, explain, notes, reads, cost }
```

모든 단계의 입력과 출력은 `frozen` dataclass다. 단계 사이에 넘기는 것은 그 값뿐이다.
빌더 객체와 숨은 상태는 없다.

### 2.1 resolve

```python
@dataclass(frozen=True)
class BoundColumn:
    table: TableKnowledge
    name: str
    type: str  # varchar, date, timestamp, bigint ...
    form: DateForm | None  # 텍스트 날짜의 형식: iso_date, iso_time, compact_date, compact_time
    nullable: bool  # profile의 NULL 비율 > 0


@dataclass(frozen=True)
class TimedMeasure:  # 기간이 걸리는 측정값: 시간 차원이 필수
    label: str
    agg: Aggregation
    target: BoundColumn | None
    filters: tuple[BoundPredicate, ...]
    table: TableKnowledge
    time: BoundColumn  # 집계 시간 차원(agg_time_dimension). Optional이 아니다
    additivity: Additivity  # additive | semi_additive(time) | non_additive


@dataclass(frozen=True)
class TimelessMeasure:  # 시간 컬럼이 없는 테이블의 측정값. 기간을 받을 수 없다
    label: str
    agg: Aggregation
    target: BoundColumn | None
    filters: tuple[BoundPredicate, ...]
    table: TableKnowledge
    additivity: Additivity


BoundMeasure = TimedMeasure | TimelessMeasure


@dataclass(frozen=True)
class BoundPeriod:
    start: date
    end: date
    asked: RelativeKind | None  # 상대 표현이었으면 그 종류
    clock: date  # 이 기간을 푼 시계 (아래)
    covered_until: date  # 읽는 테이블들이 실제로 덮는 마지막 날
```

`BoundSpec`에 기간이 있고 측정값이 `TimelessMeasure`면 resolve가 `ResolveError("period.no_time")`을
낸다. 계획 단계에는 "기간은 있는데 시간 차원이 없는 측정값"이 존재하지 않는다.

resolve가 정하는 것과 그 규칙은 1단계에서 절차로 넣은 것을 옮긴다.

- 측정값의 시간 차원: 지표의 `time_column` → spec의 `Period.column` → 같은 테이블의 시간 차원 →
  스냅샷의 기준일 → 테이블의 유일한 날짜. 여럿이면 `ResolveError("time.ambiguous", candidates)`.
  **파티션 키는 다른 시간 컬럼이 없을 때만 의미의 날짜다.** 파티션 키와 이벤트 날짜가 하나씩이면
  기간의 뜻은 이벤트 날짜이고, 파티션 키는 가지치기에만 쓴다. 날짜 두 개로 각각 버킷을 나누는데 자기
  날짜가 없는 임시 측정값에 기간을 걸면 거절하고 두 후보를 알린다.
- 조인 경로: `Dimension`, `Condition`, `ColumnRef`의 `via`가 선택한 조인 ID 사슬을 따른다.
  선택이 없으면 유일한 최단 경로만 자동으로 쓰며, 여러 경로는
  `ResolveError("path.ambiguous", chains)`와 해당 참조 위치로 되묻는다. 포함도는 관계의
  의미를 정하지 않는다. 선택된 관계가 현재 지식에서 이어지지 않으면 `path.invalid`로 거절한다.
  출발/도착을 각각 선택한 두 참조는 같은 테이블도 별도 별칭으로 읽는다. 아직 선택하지 않은
  모호성은 모델 재해석이나 직접 SQL로 우회하지 않는다.
- 서로 다른 사실 테이블에 조건을 옮길 때 부모의 정체성은 물리 테이블과 `parent_conditions`의
  쌍이다. 공통 코드 사전의 서로 다른 그룹은 같은 부모가 아니다. 여러 경로 중 이미 등록된
  Concept의 동일 identity binding을 매 조인의 등식으로 보존하는 경로가 하나일 때만 그것을
  쓴다. 동일 Concept에 출발/도착 두 역할이 등록되어 있으면 여전히 선택이 필요하다.
- 비율의 분모 모집단: `Measure.denominator_scope`의 `all_rows`는 값이 없는 행도 포함하고,
  `defined_rows`는 분자가 비교·합산하는 값이 있는 행을 센다. 비어 있으면 등록된 분모 정의와
  측정값의 유효 범위를 따른다. 질문의 원문은 분모 계산을 바꾸지 않는다. 따라서 “모든 숫자를
  소수점 둘째 자리로 표시” 같은 출력 요구가 수치를 바꾸지 않으며, 독립 오라클도 동일한 명시적
  spec을 검증한다.
- rows_in·during·point의 연결 키: 세는 행 자신의 컬럼(`Tie`). 한 테이블에서 대상으로 가는 조인이
  둘 이상이면 대상 자신의 키(검증된 키에서 날짜 파티션 키를 뺀 열 하나, `rows_in.own`과 같다)로 가는
  하나가 연결이다: 다른 조인(대상의 최고 레벨 캐릭터 같은 참조)은 대상의 속성을 가리킬 뿐 누구인지가
  아니다. 그런 조인이 하나가 아니면 지금처럼 거절한다(`rows_in.tie`).
- 가산성: 아래 3장의 의미 모델에서 읽는다.

#### 기록 목록의 기준: `records_from`

측정값 없는 기록 목록은 `records_from.table`이 지정한 테이블의 기록을 읽는다. 새 작성 도구의
`records_from` 필드는 필수이며, 기록 목록에는 카탈로그 테이블 ID를, 집계·인사·확인 질문에는
`null`을 쓴다. 첫 출력 차원이나 표 이름으로 기준을 추측하지 않는다. 예를 들어 원장 기록과
업로드 상태를 묻는다면 기준은 원장이고, 업로드가 없는 원장 기록도 대상이다. 업로드 이력 자체를
묻는 별도 질문은 업로드 테이블이 기준이다.

저장된 이전 spec과 `ReplayEngine`은 필드가 없으면 기존 해석을 유지한다(`None`). 새 작성의
누락·잘못된 선언은 한 번 수정하도록 요청한 뒤 `records.source_required`로 끝내며, 선언이
없는 직접 SQL로 넘어가지 않는다. 새 필드를 무시하는 이전 reader로 되돌리면 이 계약은
보장되지 않으므로 writer와 reader를 함께 배포한다.

되묻기와 거절(`answerable=false`)은 기록을 읽지 않으므로 이 계약의 대상이 아니다. 거기 적힌
`records_from`은 질문이 묻는 기록이 무엇인지 말할 뿐이다. 되묻기는 그대로 묻고, 기록 목록의
거절은 뒤 경로(Direct)를 그 기준으로 검증한다(`record_source.lists_records`). 앞 답을 고치는
후속 질문의 되묻기·거절도 앞 spec의 부분을 빠뜨린 편집으로 읽지 않는다(`spec_edit.unkept`).
둘 다 예전에는 되돌려 보낸 뒤 `records.source_required`로 끝나 되물을 말을 묻지 못했다
(BIRD-Interact 2026-12-06/07, 전체 실행 다섯 번의 기록 기준 종료 30턴 중 22턴).

`resolve_fields._counted`가 명시한 기준을 사용하고, Scan은 `records_from` 출처를 가진다.
`compile_plan`은 재작성 전후의 실제 자체 스캔을 확인한다. 사용자가 승인한 리전 통합은
`combined_view`의 검증된 구성원 전체가 기준이다. 이 기준은 출력에 없더라도 기본 조회 범위,
서비스·리전 선택, 읽는 테이블과 시계 계산에 참여한다. 권한별 응답 투영에서는 아직 읽지 못한
의도를 나타낼 수 있으므로 `answer_scope.SAID_SPEC`에 속한다.

현재 컴파일러가 지원하지 않는 부모→자식 출력은 기준을 자식으로 바꾸지 않고
`Unsupported(plan.unplanned, field=records_from)`를 반환한다. 이 경우 불필요한 재작성을
건너뛰고 기존 Direct 경로에 요청·프로젝트별 기준을 전달한다. 계약을 전달하지 못하는 Ontop
경로는 쓰지 않는다. `query/record_source.py`가 SQL 실행 전과 fallback 채택 전에 실제 기준을
검증하며, 확인할 수 없는 모양은 `records.population_unverified`로 끝낸다.

Direct가 검증하는 모양은 기준 테이블의 직접 SELECT, 선택적인 LEFT JOIN, 기준 테이블의
바깥 WHERE와 관련 기록 조건의 EXISTS다. 통합 리전은 각 구성원을 정확히 한 번씩 읽는
UNION ALL이어야 한다. CTE·원본 서브쿼리·샘플링·SEMI/ANTI 조인·바깥 집계 등은 확인하지
못한 것으로 처리한다. 숨은 행 정책이 만드는 원본 서브쿼리도 현재는 보수적으로 거절한다.
이 검사는 **선언한 기준과 지원하는 SQL 구조**를 보장한다. 선언 자체가 질문에 맞는지,
필터가 올바른지, DISTINCT/GROUP BY가 식별자를 합치지 않는지, 행 상한 밖까지 전부 조회했는지는
별도 검토 대상이다. `test_record_source_contract.py`와 `test_record_source_dependencies.py`는
무자식 부모 보존, 이력 조회, 범위 유지, 리전 누락과 fallback 우회를 검증한다.

#### 기간: 상대 표현은 코드가 달력으로 푼다

QuerySpec의 기간은 두 가지 중 하나다.

```python
class Period(BaseModel):  # 절대 기간
    start: date
    end: date
    quote: str  # 질문 원문에서 이 날짜를 말한 부분 (필수)
    column: ColumnRef | None = None


class RelativePeriod(BaseModel):  # 모델은 날짜를 계산하지 않는다
    relative: Literal[
        "today",
        "yesterday",
        "this_week",
        "last_week",
        "this_month",
        "last_month",
        "this_year",
        "last_year",
        "last_n_days",
        "named",
    ]  # 연도 없이 부른 달·날("7월", "7월 3일")
    n: int | None = None
    month: int | None = None  # named일 때
    day: int | None = None  # named일 때, 없으면 그 달 전체
    column: ColumnRef | None = None
```

- 연도 없는 날짜는 `named`로만 쓴다. 절대 `Period`의 `quote`에 연도가 없으면(작은 날짜 표현 파서로
  확인) `named`로 다시 쓰게 돌려보낸다. 부분 문자열 검사만으로는 연도를 여전히 모델이 정하기 때문이다.

- 절대 `Period`는 `quote`가 질문 원문의 부분 문자열이어야 한다(코드가 확인한다, 결정적). 아니면
  "RelativePeriod로 다시 쓰라"는 코드 붙은 거절을 모델 재시도에 돌려보낸다. 질문에 없는 날짜를 모델이
  지어내는 경로가 닫힌다.
- `RelativePeriod`는 **달력**으로 푼다. 시계는 오늘(`LOCAL_ZONE`, 지금 `Asia/Seoul`)이다.
  오늘이 9/27이면 "지난달"은 데이터가 어디까지 있든 8월이다. 질문의 뜻을 바꾸지 않는다.
- 데이터가 그 기간을 다 덮지 못하면(`covered_until < end`) 끝까지 덮은 만큼으로 답하고, 그 사실을
  **답의 머리**에 둔다(노트 목록에 묻지 않는다). 전혀 덮지 못하면 지금의 `period.no_data`처럼 "요청
  기간에는 데이터가 없습니다. 최신 데이터는 {newest}까지입니다"를 머리에 두고 답한다(값은 NULL 또는 행
  없음). 덮지 못한 기간의 빈 값에는 노트 `empty.after_newest`를 남긴다(I12).
- `as_of`는 달력 하나다(사용자 결정 2026-09-27). 데이터 최신일을 시계로 쓰는 프로젝트 설정은 두지 않는다.
- 질문이 날짜로 말한 하루로부터 센 상대 기간("그날 기준 최근 2주")은 그 날이 시계다(정의 표
  `period.from_day`). 모델은 그 날을 질문의 말로 적을 뿐 기간의 날짜를 계산하지 않는다.
- 여러 테이블을 읽을 때 `covered_until`은 **읽는 테이블들 최신일의 최솟값**이다(drill-across,
  rows_in, 퍼널). 테이블마다 최신일이 다르면 노트 `period.clock_of(tables, newest_each)`를 남긴다.
  최신일은 1단계 `with_newest`(파티션 메타데이터, 1시간 TTL)에서 온다.

상대 표현의 정의표. 테스트가 표의 각 줄을 고정한다(오늘 = T, 주의 시작 = 월요일).

| relative | start | end | 오늘 포함 |
|---|---|---|---|
| today | T | T | 예 |
| yesterday | T-1 | T-1 | 아니오 |
| this_week | T가 속한 주의 월요일 | T | 예 |
| last_week | 지난주 월요일 | 지난주 일요일 | 아니오 |
| this_month | T가 속한 달 1일 | T | 예 |
| last_month | 지난달 1일 | 지난달 말일 | 아니오 |
| this_year | 1월 1일 | T | 예 |
| last_year | 작년 1월 1일 | 작년 12월 31일 | 아니오 |
| last_n_days(n) | T-n | T-1 | 아니오 (끝난 n일) |
| named(month) | 오늘 기준 가장 최근에 지나갔거나 진행 중인 그 달의 1일 | 그 달 말일 (진행 중이면 T) | 진행 중이면 예 |
| named(month, day) | 오늘 이하인 가장 최근의 그 날 | 같은 날 | 오늘이면 예 |

예: T = 2026-01-10이면 "12월"은 2025-12-01 ~ 2025-12-31이고, "1월"은 2026-01-01 ~ 2026-01-10이다.
T = 2026-09-27이면 "7월 3일"은 2026-07-03이다. 시계(T)는 모든 프로젝트에서 달력의 오늘이다: `as_of`는
달력 하나(사용자 결정 2026-09-27). 데이터가 2026-07-29까지여도 T = 2026-09-27이면 "최근 7일"은
2026-09-20 ~ 2026-09-26이다.

주는 월요일에 시작하고 "최근 n일"은 오늘을 빼고 센다(사용자 결정). 답의 머리에 푼 날짜 범위가 항상
나온다.

### 2.2 plan: 노드

생성자가 조합을 제한한다. 아래 넷은 타입으로 막는 불변식이다(I2, I4, I7, I8).

```python
Scan(table, alias, days: DaySelection)          # days는 기본값 없는 필수 인자
    # 스냅샷: newest | within(period) | last_per(bucket) | each
    # 스냅샷이 아닌 테이블: DaySelection.NOT_SNAPSHOT (명시)
JoinN1(left, right, pairs, evidence: JoinEvidence, conditions)   # 부모는 전체 유일성이 측정된 것만
SemiJoin(input, other: Plan, keys, present: bool, window)        # rows_in, during
Filter(input, predicate, scope: Literal["row", "rule", "partition"])
Aggregate(input, grain: tuple[GrainKey, ...], measures: tuple[AggMeasure, ...])
    # AggMeasure = TimedAgg(time_dim: BoundColumn, ...) | TimelessAgg(...)
Combine(parts: tuple[Plan, ...], on: tuple[GrainKey, ...])       # drill-across
Beside(input, other: Project, on: tuple[str, ...], figures)      # measure.overall: 같은 수치를 더 큰 그룹으로
TimeSpine(grain, range: DateRange, groups: Plan | None) -> SpineAligned
Window(input: SpineAligned, op: WindowOp, ...)                   # 시간 순서 창은 SpineAligned만 받는다
Rank(input, by: MeasureRef, direction, per: GrainKey | None)
Sort(input, keys: TotalOrder)                                    # TotalOrder는 유일 키로 끝나야 생성된다
Limit(input: Sort, n, offset)                                    # Sort만 받는다
Project(input, outputs: tuple[Output, ...])                      # Output은 이름·라벨·SQL 타입을 선언
Funnel(steps: tuple[FunnelStep, ...])                            # 앞 단계 뒤의 첫 행 사슬
```

**출처(provenance).** 모든 노드는 `source: frozenset[SpecPath]`를 가진다. 이 노드를 만든 spec
필드의 경로다(예: `measures[1].filters[0]`, `period`, `order_by[0]`). `consumed(plan)`은 이것을
모아 계산한다. 손으로 관리하는 "소비한 필드 목록"은 없다. 노드를 만들면서 출처를 빠뜨리면 그 필드가
I1에서 걸리므로, 실수는 조용히 넘어가지 않고 시끄럽게 드러난다.

각 모양(단일 테이블, drill-across, 파생값, over, 퍼널)은 `BoundSpec → LogicalPlan`인 순수 함수
하나다. 파생값은 `Aggregate` 위의 `TimeSpine`과 `Window`로 표현되고, 앞쪽 기간 읽기는
`Combine(question_part, lookback_part)`와 마지막 `Filter(period)`로 표현된다(1단계 0899a59와
같은 의미를 노드로).

### 2.3 술어와 순서의 의미 (정의)

명세 해석기(5장)와 lower가 같은 정의를 따른다. 정의가 여기 한 곳에만 있다.

| 술어 | 의미 | NULL 행 | 노트 |
|---|---|---|---|
| `=`, `in`, `like`, 비교 | SQL과 같다 | 들지 않는다 | 없음 |
| `!=` | `=`의 여집합 (`IS DISTINCT FROM`) | **든다** | 컬럼이 nullable이면 `filter.null_kept(column)` |
| `not in` | `in`의 여집합 | **든다** | 같음 |
| `not like` | `like`의 여집합 | **든다** | 같음 |
| `is null` / `is not null` | 그대로 | 각각 | 없음 |

`=`와 `!=`를 합치면 항상 전체가 된다(메타모픽 관계 M1). 사용자가 "KR이 아닌"이라고 말하면 국가가
빈 행도 KR이 아니다. 빈 행을 빼고 싶은 질문은 `is not null`을 함께 쓰고, 노트가 그렇게 할 수 있음을
알린다.

정확한 비교(`=`, `!=`, `in`, `not in`)의 값은 컬럼이 저장한 값으로 읽는다(`cond.stored_value`): 지식이
값을 모두 늘어놓은 텍스트 컬럼에서 쓴 값은 뒤의 공백만 다른 저장 값들이다.

규칙과 rows_in:

- **테이블 규칙은 N:1 조인을 따라 전이적으로 상속한다.** 자기 규칙이 있어도 부모(와 조부모)의 규칙은
  사라지지 않는다. "테스트 사용자는 모든 수치에서 뺀다"는 결제 테이블에 자기 status 규칙이 있든 없든
  적용된다.
- 규칙은 N:1(참조하는 쪽이 여럿)로만 전이. 유일한 방향 참조는 속성이라 전이하지 않음. key-to-key 1:1은
  한 실체. 조인의 `cardinality`(측정값)가 "1:1"이고 양쪽 키끼리가 아니면 방향 참조다(유저의 최고
  캐릭터). 한 실체에 이르는 서로 다른 참조(구매자·판매자)는 각각 경로이고, 어느 경로든 제외된 실체에
  닿으면 뺀다.
- 한 실체는 한 번 검사한다(비용, 답은 같다): 실체의 짝(키 대 키로 이은 표, 유저와 그 사업자 기록)은
  그 실체를 읽는 검사 안에 옆으로 붙여(LEFT JOIN) 함께 읽고, 짝을 지나 이어지는 사슬(사업자 기록의
  유저가 든 그룹)은 그 짝의 읽기 아래에서 검사한다. 같은 표를 짝과 사슬로 두 번 읽지 않는다
  (`ParentRule.partner`, lower_rows `_beside`).
- 규칙에는 범위가 있다(`exclusion_scope`). `entity`(테스트·내부 계정)는 그 실체를 참조하는 행에 전이,
  `row`(환불·취소 상태)는 자기 테이블에만. 사람이 확인하기 전 기본값: 이벤트가 아닌 마스터의 자기 속성
  규칙은 entity, 이벤트 테이블이나 키 컬럼의 규칙은 row.
- 알려진 한계(1.1): 마스터의 속성 같은 행 규칙(단종 상품)은 사람이 row로 확인하기 전까지 entity로
  전이한다. interpret가 범위를 제안하는 일(모델 스키마 변경, model-smoke 필요)은 1.2이고, 제안은
  사람이 확인해야 적용된다.
- 기간 없는 `rows_in(within="question")`의 대상은 질문의 기본 범위(최신 파티션)를 따르고, 같은 노트를
  단다. `within="ever"`는 전체다.
- 연결 키가 NULL인 행은 있음도 없음도 아니다. rows_in으로 나눈 기준에서도 어느 그룹에도 넣지 않고
  빼며 노트를 단다(NULL 그룹을 만들지 않는다).
- DATE 퍼널 단계는 날짜로 비교한다. 같은 날이면 도달하고, 같은 조건의 반복이면 다른 날이어야 한다.

순서:

1. 테이블 규칙(`scope="rule"`)과 행 조건은 **모든 창·간격·순위 계산보다 먼저** 적용한다. 규칙이 뺀
   행은 "이전 결제"도 "첫 행"도 될 수 없다(k_gap: 기대 10일).
2. 질문 기간은 계산의 **보고 범위**다. 간격·전기 대비·누적처럼 앞쪽 행이 필요한 계산은 앞쪽 기간을
   읽고, 보고할 행만 기간으로 거른다(1단계 lookback과 같다).
3. 파티션 가지치기는 읽는 범위(보고 범위 ∪ 앞쪽 범위)에서 도출한다.

지표의 날짜:

- 지표는 자기 시간 차원(`metric.time_column`)으로 기간을 받고, **시간 버킷도 그것으로** 한다. 추이
  차원이 같은 테이블의 다른 날짜여도 그렇다(1단계 p1-period). 자기 날짜가 없는 임시 측정값은 차원의
  컬럼으로 버킷한다.
- 사용자가 지정한 `Period.column`을 지표의 날짜가 이겨서 쓰이지 않게 되면, 조용히 무시하지 않고
  거절한다(`period.column_unused`).

빈 값과 0 (검토 세션 결정 2026-09-30: 아래 넷이 모든 경로의 정의다):

- **데이터가 없는 것은 0이 아니다.** 0은 데이터가 그 기간을 덮는데 행이 없을 때만이다. 행은 있는데
  값이 모두 NULL인 sum은 NULL이다("행이 없다"와 "값을 모른다"는 다르다). 모든 경로가 같다.
- **덮는 범위.** 테이블이 덮는 범위는 날짜 파티션이 있으면 첫 파티션(`earliest_partition`)부터 최신
  파티션(`latest_partition`)까지, 날짜 파티션이 없으면 그 시간 컬럼의 최솟값(`earliest_date`, 최신일과
  한 번에 잰다)부터 `newest_date`까지다. 이 범위가 정하는 것은 파티션 키, 그리고 사건 테이블 지표의
  자기 시간 컬럼으로 나눈 버킷이다. 다른 날짜(스냅샷의 가입일)로 나눈 버킷의 범위는 재지 않았다: 행이
  있는 첫 버킷부터 마지막 버킷까지로 읽는다. 첫날을 아직 재지 않은 테이블만 첫 데이터 이전을 덮는
  것으로 세고 노트를 남긴다(`period.spine_from_rows`). 기간이 없는 답은 이 셋 중 어느 범위로 읽었는지
  말한다.
- **1. 답의 행은 그룹이 행을 가진 버킷이다**(GROUP BY가 남기는 버킷, 사용자 결정 2026-12-08, BIRD
  news_7: 한 코호트가 행이 없던 달까지 행으로 내 102행이 되었고 정답은 101행이었다). 질문이 빈 버킷도
  물으면(`fill`, "0인 달도") 질문 기간의 모든 버킷을, 기간이 없으면 덮는 범위의 모든 버킷을 행으로 낸다.
  달력은 `fill`과 상관없이 깐다: 시간 단위(일·주·월)로 나눈 답은 질문 기간의 모든 버킷을, 기간이 없으면
  덮는 범위의 모든 버킷을 달력으로 두고, 시간을 따라 읽는 값(직전 값, 이동평균, 증감률, 누적)은 그
  달력을 읽은 뒤 행을 그룹의 버킷으로 자른다(`Observed`). 그래서 빈 버킷 위의 평균·최소·개수 같은
  통계(안쪽 질의의 버킷 위 통계)는 행이 있는 버킷만 센다. 달력의 빈 버킷의 sum·count·count_distinct는
  0, avg·min·max 등은 NULL이다. 다른 차원과 함께 나누면, 기간에 행이 있는 그 차원의 그룹마다 모든
  버킷이 달력이다(그룹 × 버킷). 그룹은 시간 컬럼과 독립인 기준에서만 나온다: 버킷의 컬럼 자체(그 원래 값)로도 나누면 그 기준이 버킷을 정해, 달력과 곱하면 어떤 행도 될 수 없는 그룹이 생긴다. 버킷의 컬럼은 질문이 이름 붙인 컬럼이 아니라 각 측정값이 실제로 버킷을 나누는 날짜(규칙 1의 자기 날짜)이고, 달력은 모든 측정값이 함께 쓰므로 어느 한 측정값의 것과 겹쳐도 그렇다(oracle 4302·6817, 검토 세션 결정 2026-10-06). 그때는 달력 없이 행의 그룹이고, 기간을 이어 읽는 값과 모든 기간 채우기는 거절한다(`time.own_grouped`, oracle 5319, 2026-10-05). 그룹은 질문의 행에서 나온다: 질문의 조건 뒤, 어느 측정값의 자기 조건(측정값의 조건, 지표의 필터, rows_in)보다 먼저다. 측정값이 세지 않는 그룹도 행이고 그 값은 빈 버킷과 같다(sum·count·count_distinct는 0, 다른 값은 NULL). 측정값 자기 조건은 그 측정값의 일부이지 답의 대상을 정하지 않고(`fig.own`), 답의 행은 어떤 측정값을 묻느냐에 따라 달라지지 않는다(검토 세션 결정 2026-10-01). 정해 둔 예외 하나: 모든 측정값이 파티션 키에 자기 조건을 가지면 그것이 그 측정값의 기간이고, 질문은 그 합집합만 읽으며 그룹은 그 안의 행에서 나온다(`prune.read`와 같다, 노트 `measure.partition_range`). 나누지 않은 합계는 측정값이 세는 행만 읽어도 그룹이 달라지지 않는다. 안쪽 질의(`over`)의 행은 답에 보이지 않고 그 위 통계의 대상이다: 그 측정값이 세는 대상만이고(대상을 늘리면 중앙값 같은 통계가 보이지 않게 바뀐다), 그 위의 답은 대상을 노트로 말한다(`over.population`, 검토 세션 결정 2026-10-01). 측정값이 없는 대상까지 세는 질문("결제 안 한 유저 포함")은 다른 spec이고 아직 열린 항목이다. 행이 답이 보여 주는 행 수(`ROWS_SHOWN`)를
  넘으면 가장 새 버킷부터 남기고, 남긴 가장 오래된 버킷 안에서는 그룹을 그 값의 오름차순(NULL은
  마지막)으로 남긴다:
  같은 질문은 늘 같게 잘리고, 잘렸다는 것을 말한다(`truncated`, 노트). 범위의 양 끝을 품은 버킷도 덮는 버킷이다(범위가 7월 15일에
  시작하면 7월 버킷은 덮는다). 시간 버킷이 없는 그룹과 합계도 같다: 질문 기간을 데이터가 덮으면 행이
  없는 sum·count·count_distinct는 0이다.
- **2. 질문 기간 안이지만 덮는 범위 밖의 버킷은 NULL이다**(0이 아니다). 최신일 뒤, 첫 파티션 앞의
  버킷이 그렇고, 노트(기간이 데이터 밖)를 남긴다. 행이 없으므로 `fill`일 때만 NULL 행으로 보인다. 기간이 없는 질문에는 이런 버킷이 없다. 스냅샷의
  파티션이 없는 날도 NULL이다(그날 0명이 아니다).
- **3. 비가법 계산은 NULL 버킷에서 엄격하다.** 창에 NULL 버킷(평균의 빈 달처럼, 덮지만 값이 NULL인
  버킷이나 덮지 않은 버킷)이 있는 이동평균은 NULL이다. 직전 값(previous)이 NULL이면 직전 값도, 그에
  대한 증감률도 NULL이다. 합·개수의 빈 버킷은 0이므로 창에서 0으로 센다. 누적 합계는 답의 행을 시간
  순으로 더한다. 거슬러 읽는 계산(previous·moving_average·직전 대비 증감률)이 기간 앞의 버킷을
  읽어도, 그 버킷은 답의 행이 아니다.
- **4. 순위는 답의 행으로 매긴다.** `fill`로 보인 빈 버킷(덮는데 행이 없는 버킷)의 0은 가장 낮은
  값이고, NULL은 순위의 맨 뒤다.

퍼널 단계와 행:

- **한 행은 두 단계가 아니다.** 각 단계는 앞 단계의 시각 이후(같은 시각 포함)의 행 중에서 앞
  단계들이 고른 행이 아닌 첫 행을 고른다. 행은 조건의 글자가 아니라 **행 식별자**로 구별한다.
  조건이 겹치는지는 일반적으로 판정할 수 없기 때문이다.
- **답은 질문이 읽는 컬럼의 함수다.** 행 식별자는 단계들이 그 테이블에서 읽는 컬럼(대상, 시각,
  단계 조건의 컬럼)을 테이블의 컬럼 순서로, 각 값을 그 타입대로(NULL은 맨 뒤) 비교한 행 번호다.
  검증된 키도, 질문이 읽지 않는 컬럼도 쓰지 않고, 질문 자신의 조건은 행을 거를 뿐 순서에 들지
  않는다. 그 컬럼이 모두 같은 행들은 어느 단계에게나 같으니 이 번호로 답이 하나로 정해진다.
  이전 정의(검증된 키, 없으면 모든 컬럼 순서의 행 번호)는 질문이 말하지 않은 컬럼이 도달 수를
  움직이게 했다(oracle seed 7944: 읽지 않는 플랫폼 컬럼의 NULL이 가운데 단계가 고를 같은 날의
  행을 정해, 마지막 단계가 0과 1로 갈렸다). 정의는 코드에 맞추려고가 아니라 이 불변식 때문에
  바뀌었다(2026-10-04). 남는 의존은 하나다: 같은 시각의 행 중 무엇이 먼저인지는 읽는 컬럼의
  **값**에(테이블 컬럼 순서로) 달려 있다. 질문이 읽는 것의 함수이고 결정적이다.
- 같은 시각의 다른 행(view@10과 signup@10)은 도달한다.
- 결과로, 조건이 겹치는 퍼널("전체 이벤트 → 구매")은 행의 단위에 따라 도달이 갈린다. 품목 단위
  결제에서 여러 품목을 산 대상은 한 품목이 1단계, 다른 품목이 2단계를 채워 도달하고, 한 행뿐인
  대상은 도달하지 못한다(검토 f4_check: [4,3]). 1단계는 노트로 말한다.
- **같은 조건의 반복은 "다시"다.** 앞 단계와 조건 집합이 같은 단계(같은 테이블, 정규화한 조건:
  `=` 목록과 `in`은 같고 값은 정렬)는 다른 행이면서 그 단계보다 **엄격히 늦어야** 한다. 상품 단위
  결제 행처럼 한 주문이 같은 시각의 여러 행이면, 그 주문은 재구매가 아니다.
- 테이블의 최초일은 첫 파티션(`TableKnowledge.earliest_partition`, `latest_partition`과 같은 꼴)으로
  안다. 그 앞 기간은 덮지 않는다: 값은 NULL이고 노트 `empty.before_earliest`를 남긴다(작년 같은 기간이
  첫 파티션 앞이면 "작년 0"이 아니다). 알려진 한계: 첫 파티션을 모르는 테이블(재분석 전, 파티션 없는
  테이블)은 첫 데이터 이전 기간을 "덮음"(0)으로 센다.

#### 정의 표: 이름과 그것에 기대는 관계

위 정의(와 2.1의 시간 차원)에 이름을 붙인다. 메타모픽 관계(5.2의 4)는 docstring에서 자기가 기대는 행의
이름을 밝히고, 이 표의 마지막 칸은 그 관계를 적는다(테스트가 두 쪽이 같은지 본다). **정의를 바꾸면 그
행에 기대는 관계부터 다시 본다.** 1단계 M2의 실패(합계는 이벤트 날짜로, 분해는 파티션 키로 셌다)는
관계가 `time.own`을 전제로 쓰지 않아 생겼다.

| 이름 | 정의 | 원문 자리 | 해석기 | 기대는 관계 |
|---|---|---|---|---|
| `pred.null` | `!=`, `not in`, `not like`는 NULL 행을 남긴다. `= v`와 `!= v`를 합치면 전체다 | 2.3 술어 표 | D2 | M1 |
| `ratio.defined` | 행을 세는 분모(count·count_distinct)로 나누는 비율의 분자가 세는 테이블의 측정값 컬럼(해석한 역할 measure)을 비교(`>`·`>=`·`<`·`<=`·`between`)하거나 테이블의 행을 하나씩 세는 분모(count(*)·검증된 키, 결제자·플레이어 같은 실체 수는 아니다: ARPU는 모든 플레이어로 나눈다)와 같은 시간 컬럼으로 그 컬럼을 합(sum)하면, 분모는 그 컬럼에 값이 있는 행만 센다(`IS NOT NULL`; 합을 행 수로 나눈 값은 값이 있는 행의 평균이다, 2026-10-26 flights v9). 분모가 그 컬럼에 조건을 이미 걸었거나, 질문이 전체를 말하거나(전체·모든·all·every·total…), 분모 지표의 이름·설명이 전체를 말하면 그대로 센다(전체 수는 말한 대로 전체다, 리뷰 db2943084 1번). 값이 없는 행은 어느 쪽 비교에도 들 수 없어, 모든 행으로 나누면 그 행들이 셀 수 있는 몫이 아니다(2026-10-23 flights: 취소편의 도착 지연이 비어 39.49%가 40.63%여야 했다). 노트 `ratio.defined_rows` | 2.3 (정의 추가) | D32 | - |
| `time.own` | 측정값은 자기 시간 차원으로 기간을 받고 시간 버킷도 그것으로 한다. 파티션 키는 다른 날짜가 없을 때만 의미의 날짜다(기간이 그 날짜로 세어진다) | 2.1 측정값의 시간 차원, 2.3 지표의 날짜 | D12, C3b | M2, M3, M6 |
| `add` | sum·count는 그룹마다 더하면 전체가 된다. count_distinct는 검증된 단일 키 대상일 때만, 비율·평균·백분위는 아니다 | 3 가산성 | `additive` | M2, M6 |
| `empty.zero` | 답의 행은 그룹이 행을 가진 버킷이다(GROUP BY가 남기는 버킷, 사용자 결정 2026-12-08, news_7). 질문이 빈 버킷도 물으면(`fill`) 덮는 범위 안의 모든 버킷이 행이다: 행이 없으면 sum·count·count_distinct는 0, 다른 값은 NULL. 달력은 `fill`과 상관없이 깔고, 시간을 따라 읽는 값은 달력을 읽은 뒤 행을 그룹의 버킷으로 자른다(`Observed`, 순위는 자른 뒤). 질문 기간 안이지만 덮는 범위 밖(최신일 뒤·첫 파티션 앞)의 버킷은 NULL(`fill`이면 NULL 행)과 노트. NULL 버킷을 읽는 이동평균·직전 값·증감률은 NULL. 순위에서 `fill`로 보인 빈 버킷의 0은 가장 낮다. 달력은 버킷을 더할 뿐 행을 빼지 않는다: 기간 없이 파티션 키가 아닌 날짜로 나누면 덮는 범위 밖의 날짜를 가진 행도 그 버킷의 행이다(2026-10-07, oracle 1359). 있음/없음 같은 rows_in 그룹도 다른 기준처럼 달력과 교차한다: 날짜 없는 행만 가진 그룹도 달력의 모든 버킷을 가진다(d5 판정 2026-10-07, oracle 4991; 행으로는 `fill`일 때) | 2.3 빈 값과 0 | D6, D9, D10 | M3, M9 |
| `spine.kept_days` | 달력은 질문의 조건이 그 버킷의 날짜에 남기는 날이 하루도 없는 버킷을 깔지 않는다: 그 날짜에 건 `=`·`in`·`!=`·`not in`·비교·`between`·`is null`의 날들을 만나게 해, 어느 날도 남지 않은 버킷은 어떤 행도 그 버킷의 행일 수 없다(깔면 아무 행도 세지 않은 0이다). 시간 컬럼, 형식을 모르는 글자 날짜, 그 컬럼이 쓰는 형식과 다르게 적은 값, 측정값 하나의 조건, 날짜가 둘인 달력은 버킷을 빼지 않는다(2026-10-16, "24일 전후 3일"의 `!= 24일`이 24일을 0인 행으로 보였다) | 2.3 빈 값과 0 | D9 | M3 |
| `fig.own` | 측정값 자기 조건(지표의 필터 포함)은 자기 집계 안에만 걸린다. 어느 측정값의 행·그룹도 줄이지 않고(혼자 물어도 같다, 파티션 키 조건은 2.3 규칙 1의 예외), 측정값은 이름으로 출력된다 | 2.5 술어 내리기, 2.6 출력 위치 | D9 | M3, M4 |
| `rule.first` | 테이블 규칙과 행 조건은 모든 창·간격·순위·rows_in보다 먼저 적용되고, 규칙은 N:1로 전이한다. 규칙이 뺀 행은 없는 행과 같다. 간격 측정값의 자기 조건도 간격보다 먼저 걸린다(그 조건이 뺀 행은 이전 행이 아니다): 그래서 다른 측정값 옆의 간격은 자기 조건이 없을 때만 정의하고(그 행이 옆 측정값의 행이다), 있으면 혼자 묻는다(2026-10-07) | 2.3 규칙과 rows_in, 순서 1 | D3 | M8 |
| `snap.day` | 스냅샷의 건수는 버킷마다 하루(마지막 기준일)로 세고, 고유 수는 어느 날의 대상이든 한 번 센다. 스냅샷이 찍히지 않은 날은 NULL이다(행이 규칙으로 모두 빠진 날은 찍힌 날이다) | 2.2 DaySelection, I8, 2.3 빈 값과 0 | D5 | M7, M8 |
| `sense.snapshot_period` | 질문의 시간 기준(`time_sense`)과 표 자기 수치(지표가 아닌 임시 측정값): 사건 표의 수치는 기간 동안 일어난 것(period)이고, 날짜 파티션이 있는 스냅샷의 수치는 그날의 상태(day_state)다(entries로 읽는 조건이 있으면 그날 새로 든 사건이라 period다). 그 기준을 물으면 읽고, 다른 기준을 물으면 거절한다(`sense.event_period`, `sense.snapshot_state`; 일어난 일에 묻는 그날 상태는 `sense.event_day`). 스냅샷 수치에 기간(period)을 물을 때 상태를 날마다 더하지 않고 답이 정해지는 셋은 읽는다: (a) 수치를 스냅샷의 날로 나누는 일 단위 시간 기준(그 표의 날 컬럼, 또는 다른 수치 표의 시간 축)이 있으면 버킷마다 하루라 그날의 값이다(모든 집계, 합계 노트 `period.snapshot`도 없다). (b) 고유 수(count_distinct)는 기간의 어느 날이든 그날 행이 조건을 만족한 값을 한 번 센다(`snap.day`의 고유 수와 같다: "기간 중 RETURN인 유저 수", 월별이면 달마다). (c) 수치가 스냅샷의 다른 날짜 컬럼을 따라 읽히면(`Period.column`이나 그 표 날짜의 시간 기준: 처음 X한 날) 건수·고유 수는 `snap.as_of`다. 그 밖(일 단위 기준 없이 여러 날의 합·건수·평균, 주·월 단위의 보유량 합)은 계속 `sense.snapshot_state`로 거절한다 | `query/settle.py` by_sense | D27 | - |
| `sense.event_day` | 일어난 일의 수치(사건 표 자기 수치, 또는 entries로 읽는 날짜 파티션 스냅샷의 수치)에 그날 상태(day_state)를 물을 때, 질문 자신의 단위가 하루면 그날의 일이 정해지므로 읽는다: 기간이 하루(시작 = 끝)이거나, 수치를 날로 나누는 일 단위 시간 기준(그 표의 날짜 컬럼, entries면 스냅샷의 날, 또는 다른 수치 표의 시간 축)이 있으면 날마다 그날 일어난 일이다(기간 기준으로 센 것과 같다). 그 수치의 행이 닿는 다른 스냅샷의 상태(조건·기준)는 같은 날의 상태다: 행마다 자기 날의 행과 잇는 조인(측정한 `aligned_on`)으로 읽고, 그렇게 잇지 않는 조인(최신일의 상태로 읽힌다)이면 그날의 상태가 아니라 `sense.state_newest`로 거절한다. 세는 표 자신의 조건(같은 행, 같은 날)은 그대로다. 하루 단위가 없으면(여러 날의 기간에 기준 없음, 주·월 단위) '그날 기준'의 일어난 일은 그날까지 이어 더한 값이 되는데 이 표에 그 정의가 없으므로 계속 `sense.event_period`로 거절한다. 누적(to_date)도 그대로 거절한다 | `query/settle.py` by_sense | D29 | - |
| `join.snapshot_day` | 세는 행에서 N:1 조인으로 닿는 날짜 파티션 스냅샷(날마다 찍히는 표)에서 읽는 조건·기준·측정값의 컬럼은 그 스냅샷의 **세는 행 자기 날의 상태**다. (a) 두 표가 모두 날짜 파티션으로 날마다 찍히고 조인이 날도 맞춘다고 측정되었으면(`aligned_on`: 최근 며칠에 걸쳐 부모가 (키, 날)마다 한 행이고 자식이 이전 날에도 그 날의 부모를 찾는다) 키와 날로 잇는다(두 날은 각자 적는 대로의 글자로 같다, 형식이 다르면 `join.day_form`). 세는 행이 읽는 날(질문 기간, 기간이 없으면 최신일 D4)이 조인한 스냅샷이 읽는 파티션도 정한다: 같은 날끼리라 그 밖의 파티션의 행은 어느 세는 행과도 잇지 않으므로, 그 날들로 가지쳐도 값이 같다(`prune.read`). 조인한 스냅샷에서 이어 받는 규칙(`rule.first`)도 같은 날, 같은 파티션이다. (b) 세는 행에 날이 없으면(기간 없는 질문: 지금) 날로 맞추지 않은 조인의 스냅샷은 최신일의 상태로 읽고(D4) 노트로 말한다(`join.newest_day`, 그 표의 규칙이 같은 날로 읽혔다는 `rows.inherited_day`가 있으면 그 하나로 말한다). (c) 기간이 있어 세는 행이 제 날을 가지는데 두 날을 맞출 수 없으면(조인이 날을 맞추지 않음: 다른 단위, 세는 표에 날짜 파티션이 없음, 측정되지 않음) 다른 날(최신일)의 상태를 읽지 않고 `join.day_unmatched`로 거절한다. 날로 맞추지 않은 조인으로 이어 받는 규칙은 계속 최신일로 읽고 말한다(`rows.inherited_day`). 일어난 일에 묻는 그날 상태(`sense.event_day`)의 `sense.state_newest`는 이 정의의 (c)가 `settle`에서 먼저 걸리는 경우다(2026-10-08: 기간 7일·일자별 보유량의 레벨 조건이 캐릭터 스냅샷의 모든 파티션을 읽어 스캔 상한에 닿았다) | 2.3 규칙과 rows_in, 순서 3 | D30 | - |
| `join.near_unique` | 부모 키가 거의 유일한 조인(`JoinKnowledge.parent_repeats` > 0: 링크가 측정한 키 중 0.1% 이하가 두 행씩, 자식 행의 90% 이상이 부모를 찾음)은 N:1처럼 따라 읽는다. 반복된 키를 가리키는 행은 SQL이 읽는 대로 두 번 세고(중복 제거 없음), 답은 그 표와 반복 키 수를 말한다(`join.parent_repeats`). 표시 없는 반복 부모는 전처럼 따라 읽지 않는다(`path.none`) | 2.3 | - | - |
| `snap.as_of` | 날짜 파티션이 있는 스냅샷의 건수·고유 수가 그 표의 다른 날짜 컬럼(대상이 처음 X한 날처럼 날마다 다시 적히는 날짜)을 따라 기간을 받으면, 그 날짜가 기간 안인 행을 스냅샷의 한 날(as-of)에서 센다: 기간 안에서 스냅샷이 찍힌 가장 늦은 날(기간의 끝 날, 데이터가 그 전에 끝나면 기간 안의 최신일)이고, 시간 버킷이 그 날짜로 나눠도 모든 버킷에 같은 하루다. 날마다 세면 같은 대상을 찍힌 날 수만큼 센다(I8). 그 하루는 규칙 전의 표가 찍힌 날로 고른다(`snap.day`와 같다). 기간 안에 찍힌 날이 없으면 셀 행이 없다(덮는 범위 안이면 0). 기간이 없으면 최신일 하나다(D4) | 2.2 DaySelection, I8 | D28 | - |
| `range.report` | 질문 기간은 보고 범위다. 앞쪽 기간 읽기는 계산에만 쓰이고 행·그룹을 더하지 않는다 | 2.3 순서 2 | D9, D10 | M9 |
| `prune.read` | 파티션 가지치기는 읽는 범위에서 도출하고 값을 바꾸지 않는다(다른 날짜의 범위로 가지치는 것은 lag 측정 전까지 보류된 정의). 날로 맞춘 조인의 부모 스냅샷은 세는 행이 읽는 날로 가지친다(`join.snapshot_day`: 같은 날끼리 이으므로 lag가 없다) | 2.3 순서 3, 3 partition_lag | D4 | M6 |
| `settle.fixed` | (정의 밖) settle은 spec을 고정점으로 정리한다: 다시 정리해도 같다 | `query/settle.py`의 계약 | - | M5 |
| `rows_in.range` | 대상의 기준 날짜로부터 `[start_days, end_days)`일 안에 다른 테이블(또는 같은 테이블)에 행이 있는지: 기준 날짜는 세는 행에서 N:1로 닿는 대상의 날짜 컬럼이고, 범위의 날은 그 테이블 행의 날짜 컬럼으로 잰다. 끝은 포함하지 않는다(`Window`와 같다). 기준 날짜가 NULL인 대상은 있음도 없음도 아니다(`rows_in`의 NULL 키와 같다). 범위의 끝이 데이터의 최신일 뒤면 그 대상은 덜 센 것이고 노트를 남긴다(`rows_in.range_partial`) | 2.3 규칙과 rows_in | D8 | M8 |
| `rows_in.period` | rows_in의 다른 테이블 행은 제 기간(`rows_in.period`)이 있으면 질문 기간이 아니라 그 기간의 행이다: 그 테이블의 날(스냅샷의 기준일, 아니면 하나뿐인 날짜, `rows_in`이 질문 기간을 거는 날과 같다)이 그 기간 안인 행이고, 질문에 기간이 있든 없든 같다. 질문 기간은 세는 행(측정값)의 기간으로 남는다: 한 날의 상태로 고른 대상의 다른 기간 수치("3월 5일 기준 등급인 대상의 그 앞 2주 결제"). 그 기간은 질문의 기간처럼 질문의 말로 연도까지 적은 날이다(quote, `period.quote_*`). 대상마다의 날을 읽는 rows_in(다음 기간 `date`, 날짜 범위)과, 기간과 상관없이 모든 행을 읽는 `within="ever"`와 함께는 정의하지 않는다(`rows_in.period_with`). 그 테이블에 날이 하나로 정해지지 않으면 거절한다(`rows_in.period_no_time`). 그 테이블의 데이터가 기간을 전혀 덮지 않으면(시작이 최신일 뒤, 끝이 첫 날 앞) 그 기간의 대상을 모르는 것이지 아무도 없는 것이 아니다: 거절한다(`rows_in.period_no_data`, §2.3 빈 값과 0). 끝이 최신일 뒤면 덮은 날만 읽고 말한다(`rows_in.period_partial`). 답은 모집단의 정의를 말한다: 그 테이블의 조건(`rows_in.conditions`), 제 기간(`rows_in.own_period`) | 2.3 규칙과 rows_in | D29 | - |
| `rows_in.having` | 대상마다(rows_in의 연결 키, `rows_in.tie`가 정하는 대상. NULL 키는 대상이 아니다) 그 테이블의 행 중 그 테이블의 규칙(I10)·rows_in의 조건·기간(제 기간, 없으면 질문 기간이나 최신 파티션, rows_in의 정의 그대로)이 남긴 행을 모은 값(sum·avg·min·max는 숫자 컬럼, count는 컬럼이 없으면 행 수·있으면 값이 있는 행 수, count_distinct는 다른 값의 수, `id.per_group`대로)이 숫자와의 비교(=, !=, >, >=, <, <=)를 만족하면 그 대상은 있음(present)이다. 남은 행이 없는 대상은 값이 없다(0이 아니다): 있음에 들지 않고 없음(present=false)에 든다. 값이 NULL이면(더할 값이 모두 빈 행) 어느 비교도 만족하지 않는다(compare와 같다). 날마다의 스냅샷 행을 여러 날 읽어(기간이 여러 날, ever, 기간 없이 모든 파티션) 대상마다 sum·count·avg로 모으면 날마다 다시 적힌 같은 상태를 날 수만큼 센다(I8): 거절한다(`rows_in.having_days`). 하루로 읽거나 min·max·count_distinct는 정의한다. 다음 기간·날짜 범위와 함께는 정의하지 않는다(`rows_in.period_with`). 질문·측정값·나누기 어디의 rows_in이든 같고, 질문의 rows_in이 여럿이면 모두 만족하는 대상이다(AND): 두 테이블의 조건으로 고른 같은 대상("그날 등급이 A이고 보유량 합이 500 이상인 대상"). 답은 그 조건을 말한다(`rows_in.having`) | 2.3 규칙과 rows_in | D29 | - |
| `period.from_day` | 상대 기간의 시계 T는 오늘(달력, 상대 기간의 종류에 따라 데이터 시계)이다. 질문이 오늘이 아니라 날짜로 말한 하루를 기준으로 상대 기간을 말하면("2026년 3월 5일 기준 최근 2주") T는 그 날이다(`RelativePeriod.from_day`): 2.1 정의표 그대로 last_n_days(n)은 T-n ~ T-1이고 그 날은 들지 않는다. 그 날은 질문의 말로 연도까지 적은 하루다(quote, 하루가 아니면 `period.from_day_range`). 이름으로 부른 기간(named, named_range)은 시계로 풀지 않으므로 함께 쓰지 않는다(`period.from_day_named`). 답은 그 날로부터 셌다고 말한다(`relative.from_day`) | 2.1 기간 | (relative_days.resolved, test_relative_days) | - |
| `rows_in.own` | rows_in이 세는 표 자신이고 그 대상이 그 표 자신이면(부모 없는 날마다의 스냅샷: 기준일과 대상으로 키가 검증된 표), 대상의 키는 그 표의 키에서 날짜 파티션 키를 뺀 열 하나다. 그런 키가 없는 부모 없는 표(키가 검증되지 않은 이벤트 표나 스냅샷)는 질문이 그 표에서 세거나 나누는 식별 컬럼이 하나면 그 컬럼이 대상의 키다(달마다 결제한 guid 중 다음 달에도 결제한 guid): 대상은 그 값이 가리키는 누구이고(`id.per_group`대로), 값이 NULL인 행은 대상이 아니다. 그런 식별 컬럼이 없거나 둘이면 `rows_in.tie`로 거절한다(`subjects.counted_identifier`). 날짜(`date`·`after`, 또는 범위)가 있으면 대상이 다음 기간에도 그 표에 행이 있는지(유지·재방문)를 센다. 날짜가 없으면 세는 행마다 늘 자기 행이 있어 묻는 것이 없다: `rows_in.tie`로 거절한다(`subjects.own_key`, `own_rows_ask_nothing`) | 2.3 규칙과 rows_in | D8 | - |
| `during` | 세는 행이 다른 테이블(기간 테이블)의 기간 행 안에 든 것만 센다: 그 행의 날짜(`during.column`, 날짜로 읽은 값)가 기간 행의 시작~끝(둘 다 포함, 날짜로 읽은 값) 안이고, 같은 대상으로 이어질 때(`Tie`, `per`로 정한 대상 또는 이어지는 대상). 기간 행은 그 테이블의 규칙(I10)과 `during.filters`, 질문의 그 테이블 조건으로 고른다. 날짜나 시작·끝이 NULL이면 어느 기간에도 들지 않는다. 답이 기간 테이블을 읽지 않으면(기준·측정값에 그 테이블이 없으면) 든 행을 한 번씩 세고(여러 기간에 들어도 한 번, 노트 `during.once`), 읽으면 행을 그 행이 든 기간마다 한 번씩 세어 기간 행의 컬럼으로 나눈다(노트 `during.each`). 질문의 기간은 세는 행의 날짜에 건다(2026-10-07, 1단계와 같은 정의) | 2.3 | D8 | - |
| `near` | 세는 행 중 다른 테이블의 행(그 테이블의 규칙(I10)과 `near.filters`로 고른 행, 최신 파티션)이 직선 거리(구면, Trino의 `ST_Distance`, 미터) `within_m` 이내(`inclusive`: 그 거리 포함, 아니면 미만)에 있는 것만 센다: EXISTS, 거리 앞에 위도·경도 상자(계산하는 구보다 작은 구로 그려 거리 안의 행은 모두 든다, 날짜변경선을 넘어, 극을 품으면 경도 전부). `present` 거짓이면 그런 행이 하나도 없는 것(NOT EXISTS). 좌표가 NULL이거나 위도 ±90·경도 ±180을 벗어난 행은 어느 쪽도 아니고 노트를 남긴다(`near.no_place`). 질문 전체에만 걸고(측정값·안쪽 질의는 계획하지 않음), 정의한 개념의 관계가 데이터로 실현될 때 코드가 놓는다(2026-12-02, `plan/near.py`) | 2.3 | - | - |
| `condition.entries` | 생애주기 컬럼(그 상태에 드는 일이 사건으로 기록되는 컬럼: 측정해서 sticky 값과 transition 값을 함께 가진 컬럼, 예 CHURN 옆 RETURN. 사람이 `ColumnUpdate.lifecycle`로 정하면 그것이 앞선다. 모든 값이 sticky인 컬럼은 국가 같은 속성이라 읽기가 없다)의 날마다 이어지는 값(`value_dynamics`의 sticky, 측정됨: `knowledge/dynamics.py`)에 건 조건은 읽기를 늘 말한다(`Condition.reading`, `query/sticky.py`). `holders`는 그날 그 값인 행으로, 여느 조건과 같다. `entries`는 그 값인 행 가운데 같은 대상(세는 테이블의 날짜 파티션 밖 키)의 전날 행이 그 값이 아닌 것이다. 전날 행은 테이블의 규칙으로 걸러 읽고, 그날 행이 없던 대상은 새로 든 것이다. 전날은 질문의 날들을 하루씩 앞당긴 파티션만 읽는다(기간이 없으면 최신일의 전날). sticky 값에 읽기가 없으면 `condition.sticky_reading`, 그 밖의 값에 읽기가 있으면 `condition.reading_unneeded`, 세는 행이 아닌 곳의 entries는 `condition.entries_where`로 거절한다. 1단계는 entries를 읽지 않는다(plan_only `entered`). 답은 어느 읽기로 셌는지 노트로 말한다 (`condition.entries`, `condition.holders`) | 2.3 규칙과 rows_in | D21 | – |
| `condition.whole_days` | 시각을 가진 컬럼(timestamp·datetime 타입)에 날짜(YYYY-MM-DD)로 건 조건은 그 날의 모든 시각이다: `= d`·`in`은 [d, d+1), `between a, b`는 [a, b+1), `<= d`는 d+1 전, `> d`는 d+1부터, `<`·`>=`는 d의 0시다(기간 `in_period`와 같다). 시각까지 적은 값은 그 시각이다. 날짜를 0시의 순간으로 읽으면 마지막 날의 행이 빠졌다(2026-10-20 평가). 날짜를 시각으로 바꾸는 시간대는 아직 정하지 않는다(UTC의 날) | 2.3 조건 | `oracle/interpreter._day_holds` | - |
| `over.inner` | 안쪽 질의(`over`)는 이 표의 정의대로 먼저 세되 그 측정값이 세는 대상만이 행이고(`over.population`; 파생 수치는 세는 대상을 정하지 않는다; 측정값이 여럿이고 저마다 자기 조건이 있으면 그중 어느 측정값이든 세는 대상이 행이고, 각 측정값은 그 행 중 자기 조건의 행만 센다)(규칙·조건·기간 모두 안쪽의 것), 바깥 질문은 그 결과 행을 다시 센다: 차원·조건·측정값은 안쪽 결과의 컬럼(d0…, m0…)이다. 바깥 컬럼은 그 이름으로 읽는다: 테이블을 적지 않았거나 다른 테이블을 적었어도 이름이 안쪽 위치(d0…, m0…)면 안쪽 결과의 그 컬럼이고(적은 테이블은 읽지 않고 노트 `over.table_ignored`로 말한다), 안쪽 위치가 아닌 이름은 거절한다(`spec.over_dimension`, `spec.over_measure`). 한 함수(`over_columns`)로 읽는다. 기간은 안쪽 하나다(바깥에 다른 기간을 적으면 거절). 바깥 측정값이 없는 spec(안쪽 행만 나열)은 답이 아니다: 안쪽 행은 보이지 않으므로 `measures.none`으로 거절한다. 바깥에서 행이 없는 그룹의 더하는 값은 0이다(안쪽 기간을 데이터가 덮을 때) 바깥 수치는 한 그룹의 두 바깥 수치로 만든 값(차, 합, 비율, 다른 수치로의 변화율)일 수 있고 표의 파생 수치처럼 센다(D9). 비중(그룹 전체나 한 기준 안의 몫)도 표의 것처럼 센다: 안쪽 행은 그 기준마다 하나이므로, 안쪽 기준 한 컬럼의 고유 대상은 바깥 기준이 나머지 안쪽 기준을 다 둘 때 바깥 그룹마다 한 행씩이라 그룹끼리 더해지고 그 비중을 구한다(phase 1의 _one_row_each와 같은 규칙, 2026-10-07). 시간을 따라 읽는 값은 누적 합계 하나만 정의한다: 안쪽 결과의 날짜(대상마다의 첫 날 같은 안쪽 기준이나 최소·최대 날짜)는 그 컬럼이 날을 적는 형식 그대로 날짜이고, 그 위의 시간 단위를 따라 누적하면 안쪽 행이 덮는 달력을 걸어 아무도 그날 처음이 아닌 날에도 누적은 이어진다(그날은 `fill`일 때 0인 행이다, `empty.zero`). 안쪽 결과의 달력은 행이 정하므로 첫날을 재지 않았다는 노트는 없다(2026-10-07, 새 대상의 누적). 직전·이동평균 같은 다른 값은 정의하지 않는다. 안쪽 질의가 그 자체로 한 질문인 모양(여러 테이블, 파생, compare, top)은 `over.inner_cut`이다 | 2.2 (over 모양), 2.3 빈 값과 0 | D20 | - |
| `over.inner_cut` | 안쪽 질의는 그 자체로 한 질문이다: 대상을 기준으로 만나는 여러 테이블의 측정값(표의 drill-across처럼 테이블마다 따로 센 뒤 대상의 키로 잇는다), 대상의 두 수치로 만든 값(차, 합, 비율, 변화율)이나 비중, 자리(`derive`, 표의 파생 수치처럼 센다, D9, D43), 안쪽 `compare`(그 비교가 남기는 대상만 안쪽 행이다), 안쪽 `top`(한 안쪽 수치(`top.measure`)가 높은 순, `lowest`면 낮은 순의 첫 n 대상. NULL은 뒤, 같은 값은 안쪽 기준 오름차순으로 끊어 늘 같은 n개다)을 가질 수 있다. 순서는 표의 것과 같다(D11: 파생 → compare → top). 안쪽 파생 수치의 타입은 두 정수의 차·합이면 BIGINT, 두 쪽 타입이 같으면 그 타입, 아니면 DOUBLE이다. 시간을 따라 읽는 안쪽 파생 수치(누적, 직전, 이동평균 같은)는 대상마다 한 행인 안쪽 결과에 시간 순서가 없어 거절한다(`over.inner_along`). 안쪽 측정값의 `overall`, 안쪽 `top`과 바깥 `top_share`를 함께, 안쪽 그룹별 상위 n·`fill`, 조건 있는 측정값과 rows_in·window·divided_by·gap을 함께, 모든 측정값이 자기 조건을 가진 여러 테이블의 안쪽 질의는 계획하지 않는다(`plan.unplanned`). 안쪽 질의의 필드도 I1이 본다. 노트 `over.inner_top`, `over.inner_bottom` | 2.2 (over 모양), 2.3 순서 | D20 | - |
| `over.top_share` | 안쪽 질의(`over`) 위의 질문이 안쪽 행 중 한 안쪽 수치가 높은 상위 몇 %만 셀 때(`top_share`, 측정값의 `ranked_by`): `top_share.percents`의 퍼센트 p마다 답의 행이 하나씩이고(바깥 기준 옆의 기준 하나, 값은 p), `ranked_by`(안쪽 측정값 m0…, 숫자)가 있는 바깥 측정값은 바깥 그룹마다 그 그룹의 안쪽 행 중 순위에 드는 행만 센다. 순위에 드는 행은 그 측정값 자기 조건이 남기고 순위 수치가 0보다 큰 행이고(수치가 0이거나 NULL인 행, 안쪽 달력이 더한 빈 버킷의 행은 그 수치의 상위가 아니다), 그 수 n에 대해 수치가 높은 순으로 ⌈n·p/100⌉개다(커트라인은 올림: 행이 있는 그룹은 적어도 한 행). 같은 수치는 안쪽 기준(d0, d1…)의 오름차순으로 끊는다(NULL은 뒤): 정해진 순서이고, 순위 수치의 합·평균·최소·최대와 행 수는 어느 쪽으로 끊어도 같다. `ranked_by`가 없는 바깥 측정값은 그룹의 모든 안쪽 행을 센다(모든 p의 행에서 같다). 두 순위(획득량 순, 사용량 순)는 측정값마다 따로 매긴다. 바깥 기준은 안쪽 결과의 컬럼 그대로다(안쪽 시간 단위를 같은 단위로 다시 묶은 기준은 그 기준 그대로이고, 다른 시간 단위·구간으로 묶은 기준이면 거절 `top_share.bucketed`), 바깥 질문 조건은 순위 전에 걸어야 하므로 안쪽 조건으로 적는다(바깥 조건이면 거절 `top_share.outer_filter`). 그룹 전체를 읽는 파생 값(비중, 누적)은 정의하지 않는다(`top_share.along`). 안쪽 질의가 없거나(`top_share.no_inner`), `ranked_by` 없는 top_share(`top_share.unranked`), top_share 없는 `ranked_by`(`top_share.missing`), 안쪽 측정값이 아니거나 숫자가 아닌 `ranked_by`(`top_share.ranked_by`), 0 이하나 100 초과, 겹치는 퍼센트(`top_share.percents`)는 거절한다 | 2.3 (정의 추가) | D31 | - |
| `cond.code_set` | 조건의 컬럼 코드가 코드 묶음(사전이 한 키 아래 늘어놓은 코드)에 드는지(`in`) 들지 않는지(`not in`): 그 사전의 최신 파티션(모든 코드의 유효 기간에 대한 사전의 현재 진술)에서, 묶음의 키 아래, 사전의 규칙이 남긴 행 중 그 코드의 행이 세는 행 자신의 날을 유효 기간 안에 담으면 든다. 행 자신의 날은 그 행의 날짜 파티션, 없으면 하나뿐인 시간 컬럼, 없으면 사전의 최신 날이다. 그래서 여러 날의 질문에서는 날마다 그날의 묶음이고, 하루의 질문에서는 그날의 묶음이다. 들지 않음은 그런 행이 없는 것이고 코드가 없는 행도 남긴다(`pred.null`). 값은 비우고, 묶음이 그 컬럼의 것이어야 한다(아니면 거절). plan만 답한다(plan_only `code_set`) | 2.3 술어 표, 코드 묶음 | D21 | - |
| `id.per_group` | 테이블이 한 식별 컬럼의 값 없음 표시(marker)를 그룹(게임)의 모든 행에 쓰고 그 행이 누구인지 같은 개념의 다른 식별 컬럼에 적으면(row_identities, 측정), 그 행은 그 다른 컬럼의 값이다: `다른컬럼|값`으로 원래 컬럼의 값과 섞이지 않는다. 원래 컬럼에 값이 있으면 그 값 그대로다. 그 컬럼의 중복 없는 개수, 그 컬럼으로 나누기(over의 안쪽도), 다른 곳의 행과 대상을 잇는 것(rows_in)이 이렇게 읽는다. 그 컬럼의 조건은 값 그대로 읽는다. 표시는 글자·숫자가 없는 짧은 값으로 찾는다: 숫자로 된 표시('0', '-1')는 측정으로 찾지 못하고 사람이 적는다(row_identity.add) | 2.3 술어 표, 대상 | D22 | - |
| `dim.bins` | 숫자 컬럼을 경계값(오름차순, 중복 없이)으로 나눈 구간이 그룹이다: `< e1`, `e1~e2`(e1 이상 e2 미만), …, `≥ en`(경계값은 `%g`로 쓴다). 값이 NULL인 행은 NULL 그룹이다. 시간 기준과 top이 없으면 행은 구간 순서로 보인다 | 2.3 (정의 추가) | D21 | - |
| `order.asked` | top·offset은 `top.measure`(기본 0, 첫 측정값)의 순위로 자른다(NULL은 뒤, 같은 값은 기준 오름차순. 그룹이 세는 테이블의 행이면 `top.rows`대로 그 키의 순위 방향). `sort`(측정값, 방향)가 있으면 보이는 행은 그 측정값의 순서다: top이 있으면 top이 고른 n개를, 없으면 모든 그룹을 그 순서로 보이고 ROWS_SHOWN을 넘으면 그 순서의 앞에서 자른다(시계열의 최신 버킷 창, 구간 순서, 그룹별 상위 n의 순서 대신). 파생 측정값도 순위·순서의 기준이 된다. sort가 한 기준 안에서 매긴 자리(`derive.rank` within)이면 보이는 행은 그 기준의 순서가 먼저다: 기준의 그룹마다 행이 모이고(구간·이름표 기준은 그 순서, 다른 값은 오름차순, NULL은 뒤) 그 안에서 자리 순서다. 자리만으로 정렬하면 그룹들의 행이 섞인다(그룹마다 1위, 그다음 2위). 순서를 묻지 않은(top·sort·시간 버킷·구간·그룹별 상위 n 없는) 행은 두 측정값으로 만든 첫 파생 측정값(시간을 따라 읽지 않는 것: 비율, 차이; 비중은 아님)의 높은 순이고, 그런 것이 없으면 첫 측정값의 높은 순이다. 측정값 순서는 질문이 컬럼을 말한 순서 그대로이고, 순위를 매기는 수치를 위해 앞으로 옮기지 않는다. 측정값에 없는 순서(`order.index`), 측정값 없는 sort(`top.no_measure`)는 거절한다 | 2.3 (정의 추가) | D11 | - |
| `agg.first_last` | first·last는 그룹마다 `by`가 가장 작은(큰) 행의 `column` 값이다. `by`가 NULL인 행은 고르지 않고, 가장 작은(큰) `by`가 여러 행이면 그 값들 중 어느 것이든 답이다 | 2.3 (정의 추가) | D22 | - |
| `agg.list` | list는 그룹마다(기준이 없으면 질문 전체) 세는 행의 `column` 값을 글자로 바꿔 `separator`(기본 `, `)로 이은 한 문자열이다. 행마다 하나씩이라 같은 값도 거듭 나오고(중복 포함), 값이 NULL인 행은 빼며, 이을 값이 하나도 없는 그룹은 NULL이다(빈 문자열이 아니다). 순서는 `by`가 있으면 그 순(`descending`이면 큰 값부터, `by`가 NULL인 행은 뒤), 같은 `by`와 `by`가 없을 때는 값의 오름차순이라 늘 같은 문자열이다. 안쪽 질의의 상위 n 대상을 잇는 질문은 안쪽 `top`과 바깥 list(`column` d0, `by` m0)로 적는다. 글자로 쓰는 법이 두 엔진에서 같은 타입(글자, 정수, 날짜, 참거짓)만 잇는다: 소수·DECIMAL·timestamp는 Trino가 제 형식으로 쓰므로(1.5E0, 밀리초) 계획하지 않는다(`plan.unplanned`). 컬럼이 없으면 `measure.needs_column`, 수와의 비교는 `compare.unlike`로 거절한다. Trino는 `array_join(array_agg(CAST(x AS VARCHAR) ORDER BY …) FILTER (WHERE x IS NOT NULL), sep)`다 | 2.3 (정의 추가) | D22 | - |
| `point.pick` | 행의 날짜 하나(between의 시작·끝, window의 기준): 세는 행에서 N:1로 닿는 컬럼이고 고르기(pick)·조건이 없으면 그 값이다. 아니면 그 테이블에서 같은 대상(`per`, 없으면 두 테이블이 함께 가리키는 대상)의 행 중 그 테이블의 규칙과 조건이 남긴 행의 날짜에서 earliest(가장 이른)·latest(가장 늦은)를 고른다. 고를 행이 없으면 NULL이다 | 2.3 (정의 추가) | D23 | - |
| `between` | 행마다 시작 날짜에서 끝 날짜까지의 시간(day: 날짜 차, hour·minute: 시각 차, 정수)을 값으로 삼아 aggregation으로 집계한다. 어느 쪽이 NULL이면 그 행의 값은 NULL이다(세지 않는다). 날짜는 `point.pick`이다 | 2.3 (정의 추가) | D24 | - |
| `measure.expression` | 측정값의 `expression`(column·number·mapped·op의 나무, 노드 64개까지)은 세는 행마다 계산한 수이고, 그 수를 aggregation(sum·avg·min·max만)으로 컬럼 값처럼 집계한다. 컬럼은 세는 테이블의 것이거나 거기서 N:1(`via`)로 닿는 테이블의 것이고(부모가 없는 행은 NULL), 수 타입이어야 한다(`expression.not_number`). 숫자는 적은 그대로의 십진수다(0.2는 0.2, 그 가까운 binary64가 아니다). `mapped`는 한 컬럼의 값마다 수를 준다: 각 값은 그 컬럼이 갖는다고 잰 값(프로필이 다 센 값 목록, 코드 사전이 온전하면 그 코드)이어야 하고(아니면 `expression.value_unheld`, 잰 값이 없으면 `expression.values_unmeasured`: 코드에 값 목록은 없다), 그 밖의 값과 NULL은 `otherwise`, 없으면 NULL이다. 타입은 Trino가 매기는 대로다: 정수끼리는 정수(BIGINT), 소수가 끼면 DECIMAL(더하기·빼기는 큰 쪽 자릿수, 곱하기는 두 자릿수의 합, 38을 넘으면 `expression.too_precise`), DOUBLE이 끼면 DOUBLE이다. 나누기는 계획의 정확한 수 규칙대로 두 쪽을 DOUBLE로 바꿔 나눈다(`CAST(a AS DOUBLE) / nullif(CAST(b AS DOUBLE), 0)`): 정수 나누기가 몫의 정수 부분으로 잘리지 않고, DECIMAL 나누기가 피연산자 자릿수로 잘리지 않으며, 0으로 나눈 행은 NULL이다. NULL이 들어가면 NULL이다(세지 않는다). DECIMAL 결과의 avg는 입력을 DOUBLE로 바꿔 평균한다(5.1). 대상마다 하나의 값(계정마다의 지수)은 그 대상의 키를 기준으로 max(또는 min)다. compare·sort·top·derive는 다른 측정값처럼 읽는다. 지표(`expression.metric`), column·by·gap·between·divide_by(`expression.fields`), 다른 aggregation(`expression.aggregation`)과 함께는 거절한다. 노트 `measure.expression`(식), `expression.mapped`·`expression.mapped_unlisted`(값마다 준 수), `expression.divided`. 문서의 공식(`definition_choice.uncomputed_formulas`)은 spec이 그것을 계산할 때 spec 경로가 답한다: 공식이 기대는 컬럼(그 말이 이름 붙인 것, 그 말이 부르는 다른 공식의 것)을 수나 분류를 계산하는 자리(측정값의 식, filters의 compared와 조건, labels·case의 조건, rows_in, inner가 넘겨 비교한 값)가 모두 읽을 때(2026-12-06; 2026-12-05엔 측정값의 식만). 계산하지 않은 spec은 한 번 되돌려 보내고(`sent_back.formula_uncomputed`), 또 그러면 뒤 경로로 넘긴다(`gate.definition.formula`) | 2.3 (정의 추가) | D33 | - |
| `measure.overall` | 측정값의 `overall`은 같은 수치를 질문의 모든 행으로 다시 센 값이다(모든 그룹에 같은 값): 질문의 기간·조건·규칙이 남긴 행을 기준 없이 센다. `overall.within`(기준의 위치, 중복 없이, 전부는 아니게)이 있으면 그 기준들의 그룹마다 센다(그 기준의 값이 같은 행끼리, NULL은 NULL끼리). 그 측정값 자기 조건은 그 행 안에서 센다. 행이 없는 범위의 더하는 값은 0이다(빈 값과 0). 그 값은 그룹의 행 옆에 붙고(`Beside`, I3'), compare·derive가 다른 측정값처럼 읽는다. 파생 수치의 overall(`overall.derived`), period_shift와 함께(`overall.shift`), 없는 기준 위치(`overall.within`), 모든 기준을 둔 within(`overall.within_all`: 그룹 자신이다), top·sort·그룹별 상위 n이 그것으로 순위를 매기기(`overall.ranked`: 그룹마다 다르지 않다), 두 수치로 만든 값이 아닌 파생(비중, 시간을 따라 읽는 값)이 그것을 읽기(`overall.along`)는 거절한다. 테이블·시간 컬럼이 질문의 측정값과 다르거나, gap·top_share·ranked_by와 함께, 여러 테이블의 질문(drill-across), 달력을 깐 시간 기준을 within에 두기, 안쪽 질의의 overall은 계획하지 않는다(`plan.unplanned`). 노트 `measure.overall`, `measure.overall_within` | 2.3 (정의 추가) | D35 | - |
| `cond.tree` | 조건은 하나의 모델이다: 묶음 all_of(모두)·any_of(하나라도)·none_of(어느 것도 아님)와 잎(컬럼의 조건, `compared`: 행마다 계산한 수를 수나 다른 행마다의 수와 비교, `figure`: 그룹 수치의 비교로 측정값 labels에만). 두 값 의미다: 잎은 들거나 들지 않는다. 값이 없는 행은 2.3대로 컬럼 조건의 여집합에 들고, NULL인 수는 어떤 비교(`!=` 포함)에도 들지 않으며, none_of는 `NOT COALESCE(OR(...), FALSE)`다. 그래서 NOT은 그 행들의 여집합이다: 잎이 NULL인 행은 그 잎이 들지 않는 행이고, 부정 잎(`!=`·`not in`·`not like`)의 뜻(NULL 행이 든다, 2.3)은 트리 안에서도 그대로다. `none_of [c = v]`는 `c != v`와 같은 행을, `none_of [c != v]`는 `c = v`와 같은 행을 남기고, NULL인 수의 `compared`를 none_of로 감싸면 그 행이 든다(`test_not_of_a_condition_keeps_the_rows_its_complement_keeps_its_null_rows_in`). 묶음은 한 행의 검사다: 세는 행의 all_of는 한 행이 모두를 만족하는 것이다. `rows_in` 하나의 filters는 그 테이블 한 행의 조건이고(EXISTS(행 WHERE A AND B)), rows_in 둘은 따로 있는 두 행이다(EXISTS(A) AND EXISTS(B)): 같은 테이블을 읽는다고 합치지 않는다(`test_one_row_holding_both_and_each_held_by_some_row_are_answered_apart`). rows_in의 filters는 컬럼의 조건 목록으로 남는다(묶음은 받지 않는다). 맨 위 all_of는 그 조건 각각으로 읽는다. 파티션 범위·가지치기·모순·기준일은 반드시 드는 잎(`required`)만 읽고, I17은 AND로 묶인 조건만 읽어 OR·NOT·COALESCE 안은 보지 않는다. `spine.kept_days`는 묶음을 날의 may·must 집합으로 읽는다(all_of는 만남, any_of는 합침, none_of는 may = 합친 must의 여집합, must = 합친 may의 여집합). 깊이 `CONDITION_DEPTH`=4, 노드 `CONDITION_NODES`=32까지(`condition.too_deep`, `condition.too_many`). entries(sticky)는 반드시 드는 잎에만(`condition.entries_alternative`), 행의 자리의 figure는 거절한다(`condition.grain`). 안쪽 질의(`over`, 바깥·안쪽), funnel, during, top_share, membership, 여러 테이블의 질문(drill-across)의 묶음은 계획하지 않는다(`plan.unplanned`). 노트 `filter.tree`, `filter.tree_null`, `measure.filter_tree` | 2.3 (정의 추가) | D36 | - |
| `cond.columns` | 같은 행의 두 컬럼끼리의 비교(조건 나무의 잎 `columns`: `column` `op` `other`, op는 = != > >= < <=): `origin != destination`처럼 값이 아니라 같은 행의 다른 컬럼과 견준다. 각 컬럼은 필터의 컬럼처럼 세는 행의 테이블이나 N:1 조인으로 닿는 테이블의 것이다(`via` 그대로). 두 컬럼은 한 종류여야 한다: 수(수의 어느 타입이든)는 수와, 글자·날짜·timestamp·참거짓은 같은 종류와(Trino는 글자와 수, 날짜와 글자를 견주지 않는다: TYPE_MISMATCH). 아니면 `compare.unlike`로 거절한다(행이 없어도). 값은 저장된 그대로 견주고(정수는 BIGINT, REAL은 DOUBLE로 읽고, 수 하나가 DOUBLE이면 DOUBLE로), 어느 쪽이든 NULL인 행은 어떤 비교(`!=` 포함)에도 들지 않으며 none_of로 감싸면 든다(`cond.tree` 그대로). 트리의 다른 잎처럼 질문의 조건, 측정값의 자기 조건, case의 조건, 행의 labels에 쓴다. 계획에서는 `compared`의 BoundCompared(written=columns)로 묶이고 그 자리는 `….columns`다. 노트는 `cond.tree`의 것(`filter.tree`)이다(`test_plan_columns_compared.py`) | 2.3 (정의 추가) | D36b | - |
| `expression.case` | 식의 `case`는 순서 있는 갈래(16개까지)다: 조건이 드는 첫 갈래의 수, 없으면 `otherwise`, 그것도 없으면 NULL이다. 갈래 결과는 Trino의 공통 상위 타입으로 함께 매긴다(모두 정수면 정수, 소수가 끼면 DECIMAL(38, 가장 큰 자릿수), DOUBLE이 끼면 DOUBLE)이고 갈래마다 그 타입으로 바꾼다. 갈래 조건은 FALSE로 COALESCE한다: 행의 수를 고르는 것이지 I17이 읽는 수치의 조건이 아니고, WHERE로 옮겨 다른 수치나 분모·모집단의 행을 줄이지 않는다(곁의 count는 모든 행, `otherwise` 0의 avg는 모든 행, otherwise 없는 avg는 갈래가 든 행: `test_a_case_s_first_branch_that_holds_wins_and_no_otherwise_is_no_number`). 갈래가 겹치면 첫 갈래가 이긴다. 갈래의 결과는 식(`Expression`, 수)뿐이다: 글자는 스키마가 받지 않으며(`test_a_case_s_numbers_are_numbers_a_label_is_text`), 글자를 고르는 것은 이름표다. 식의 case는 행마다의 수이고(집계 전), 그룹마다 고르는 것은 측정값 labels(D39)다. 노트 `expression.case`(공식은 case를 [k]로 적고 갈래는 따로 말한다) | 2.3 (정의 추가) | D37 | - |
| `dim.labels` | 차원의 `labels`는 행마다 그 조건이 고른 이름표로 나눈다(`column`은 비우고 `table`은 세는 테이블). 첫 갈래가 이기고, 없으면 `otherwise`, 그것도 없으면 NULL 그룹이다. 행은 갈래 순서, 그다음 otherwise 순이다. column·via·rows_in·bins·time_grain·fill과 함께(`labels.fields`), figure 잎(`labels.figure_on_row`)은 거절한다. 노트 `groups.labels` | 2.3 (정의 추가) | D38 | - |
| `measure.labels` | 측정값의 `labels`는 그룹마다 그 수치들이 고른 이름표가 값이다(VARCHAR, Derive 뒤 Keep 앞: I16 자리 4, `Labelled`). figure 잎은 compare처럼 측정값을 위치로 비교하고, NULL인 수치는 어떤 비교에도 들지 않는다. metric·aggregation·table·column·filters 등과 함께(`labels.fields`), compare·순위·정렬·파생·다른 이름표가 그것을 수치로 읽기(`labels.as_figure`), 행의 조건(`labels.row_on_group`)은 거절한다. 노트 `measure.labels` | 2.3 (정의 추가) | D39 | - |
| `cond.read` | 묶음·case·이름표는 모든 독자가 같은 트리를 읽는다: 계획(lower), 설명과 노트(render), 조건이 드는 행의 범위와 날(`required`, `spine.kept_days`), 테이블 경로와 상태의 날(`condition_columns`), 기본 조건과 정의의 자리(`default_filter`, `defined_concepts`), 질문의 수가 스펙 어딘가에 있는지(`condition_coverage`는 스펙 전체를 읽는다), I1, 그리고 오라클(`tests/oracle/interpreter.py`, 생성기 `condition_example`). I1은 갈래마다 본다: any_of·none_of의 조건, `compared`, `figure`, case 갈래의 조건과 수와 otherwise, 이름표 갈래의 조건과 말과 otherwise는 그 갈래(또는 그 안)를 출처로 읽은 노드가 있어야 소비된 것이다. 트리를 담은 필드(`filters[i]`, `measures[i]`)는 그 갈래들을 덮지 않는다(`nodes.covers`). 노드는 들고 있는 트리에서 갈래의 자리를 센다(`nodes.read_paths`): 목록의 조건은 제 자리(`source`), 그 안은 위치로. 그래서 한 갈래를 뺀 계획은 `bug.unconsumed`다(`test_a_plan_that_leaves_out_a_branch_has_not_read_it`). 맨 위 all_of는 목록이므로 그 조건 각각이 제 자리의 노드다. 판별 자료(질문의 한 낱말만 바꾼 쌍): 초과와 이상(`test_over_and_at_least_are_answered_apart_at_the_bound`), 모든 행과 값이 있는 행(case의 otherwise), 행마다와 대상마다(`test_a_row_counted_and_a_subject_counted_are_answered_apart`), 한 행이 둘 다와 각각 어떤 행이(rows_in), 남긴 행으로 순위와 모든 행으로 순위(`test_ranking_the_rows_kept_and_ranking_every_row_are_answered_apart`). 이 파일의 답은 모두 오라클과도 맞춘다 | 2.3 (정의 추가) | D40 | - |
| `top.rows` | top·offset이 자르는 그룹이 세는 테이블의 행이면(가장 최근 스냅샷, 가장 큰 주문 3건) 행마다 고른다: 차원이 같은 행을 한 그룹으로 섞지 않는다. 그룹은 기준이 테이블의 키(`key_columns`, `key_verified`)를 모두 가지면 행이다: 그대로 적힌 기준(조인 없이, 버킷·구간·이름표 없이 그 컬럼 그대로)이거나, `top.rows`가 물은 기준 뒤에 더한 키 컬럼(답에 보인다). 키가 없는 테이블은 `top.rows`일 때 답이 그 테이블에서 읽는 컬럼(기준의 것, 측정값의 column·by·식의 컬럼, 부모로 가는 조인이 떠나는 컬럼)을 모두 기준에 더하고, 그 값이 모두 같은 행은 한 행이다(그 행들의 더하는 값은 함께 센다). 순위 수치가 같은 행은 키로 가른다, 키가 없으면 모든 기준으로: 순위와 같은 방향이다(가장 높은·최근이면 큰 키, 가장 낮은·처음이면 작은 키, NULL은 뒤), 그다음 나머지 기준 오름차순. 행이 아닌 그룹(시각마다, 사람마다)은 지금처럼 기준 오름차순이다. 같은 시각의 세 행 중 가장 최근은 키가 가장 큰 한 행이고, 그 시각의 평균은 세 행의 평균이다(`test_the_latest_row_and_the_average_at_the_latest_time_are_answered_apart`). 안쪽 질의(`over`)·그 위의 질문, 여러 테이블의 질문(drill-across), membership의 `top.rows`는 계획하지 않는다(`plan.unplanned`). 그 전에 저장된 스펙은 `rows`가 없어 그룹을 고른다. 노트 `top.ties_key`, `top.ties_key_low`, `top.ties_columns`, `top.ties_columns_low` | 2.3 (정의 추가) | D41 | - |
| `held.def` | 이 대화에서 사람이 준 정의(공식·문턱·값마다의 수)는 한 번 만들어 둔 구조다(`core.query.held.HeldDefinition`: 한 테이블의 행마다 계산한 수 `figure`, 또는 행을 고르는 조건 `condition`). spec은 그것을 id로만 가리킨다(`{"definition": id}`: 수가 서는 자리의 `Expression.definition`, 조건이 서는 자리의 `ConditionTree.definition`). 모델은 대상·기간·단위·어느 정의인지만 고르고, 식은 코드의 것이다. 코드는 spec이 쓰인 바로 뒤, 무엇이 읽기 전에 각 참조를 그 정의로 펼치고 `id@digest`로 표시한다(`plan/held.placed`, `spec_attempt.read_held`). 표시된 노드는 먼저 참조로 되돌려 지금의 정의로 다시 펼친다: 고친 정의는 같은 id에 다른 digest이고 노트 `held.changed`다. 정의가 다른 정의를 가리키면 따라 펼치고, 순환은 `held.cycle`, spec의 크기 한도를 넘으면 `held.size`다. 대화가 다른 정의를 들고 있는데 표시의 id가 없으면 `held.gone`이고, 대화에 정의가 하나도 없으면 저장된 그대로 읽는다(다시 돌린 spec). 컴파일러는 펼치지 않은 참조를 거절한다(`definition.unplaced`). 모델이 정의 대신 손으로 쓴 식·조건은 구조로 비교한다(`plan/held.canonical`: +·* 사슬은 펼쳐 정렬, 수는 정확한 십진, all_of·any_of·in 목록은 집합, -·/는 순서대로, 값마다의 수는 `mapped`든 한 컬럼의 값을 `=`로 묻는 CASE든 값→수 쌍의 집합). 같으면 그 정의이고, 다르면 한 번 돌려보낸다. 그래도 다르면 정의 하나·자리 하나일 때 정의로 덮어쓰고(`held.applied_over`), 아니면 거절한다(`held.unapplied`). 통째로 들지 못한 정의는 수마다 그 자리(가중치·나누는 수·더하는 수, 문턱의 컬럼과 연산, 값의 수)를 구조로 맞춘다(`plan/binding.py`, `told.misbound`). 들은 A=1..D=4를 A=4..D=1로 쓰면(쌍 하나라도 옮기면) 수는 모두 있어도 제 값에 없다. 값마다의 수의 출처 검사(`value_mappings.unsourced`)도, 준 말이 값과 수를 짝지어 쓰면(값마다 그 뒤나 앞의 수, 또는 값들 다음에 같은 수의 수) 그 쌍 그대로를 요구한다(`Unsourced.moved`). 앞 답을 고치는 후속 질문에는 앞 spec을 참조 그대로 보인다(`previous_answer.payload`, `collapsed`). 모델이 바꾼 부분을 `changed`(period·subject·grain·measures·definition·order·limit)에 적으면, 코드는 나머지가 그대로인지 구조로 보고 한 번 돌려보낸다(`spec_edit.unkept`, `sent_back.unkept`) | 2.3 (정의 추가), `query/held.py`, `query/plan/held.py`, `query/plan/binding.py`, `query/spec_edit.py` | `oracle/interpreter.substituted` | 표시는 행을 바꾸지 않고 교환한 피연산자도 그렇다; 바꾼 가중치와 경계에서 뒤집은 비교는 값이 서로 다른 데이터에서 다른 행이다; 펼친 spec을 되돌리면 쓴 spec이다(`oracle/test_held_oracle`) |
| `cond.stored_value` | 정확한 비교(`=`, `!=`, `in`, `not in`)와 mapped 값(`measure.expression`)이 쓴 값은 컬럼이 저장한 값으로 읽는다: 지식이 텍스트 컬럼(시간 컬럼이 아닌)의 값을 늘어놓았으면(`ColumnKnowledge.values`, 프로파일이 모든 값을 알 때만 늘어놓는다) 쓴 값은 둘 다 뒤의 공백을 뗀 글자가 같은 저장 값들이고, 그 값들 그대로 비교한다. 뒤의 공백은 고정 길이 텍스트(CHAR, 그것으로 쓴 파일)의 채움이고 SQL도 CHAR를 비교할 때 빼고 본다: 앞의 공백이나 다른 글자는 빼지 않는다. 하나면 그 값, 여럿(한 값이 다른 길이로 채워져 저장된 것)이면 그 모두이고 노트가 어느 값들인지 말한다(`filter.stored_values`). 없으면 쓴 그대로다(빈 답은 빈 답의 검사가 말한다). 모순의 검사(`contradiction.in_spec`)도 값을 그렇게 읽는다: 'Overdue'와 채운 'Overdue'를 함께 요구한 조건은 한 값을 요구한 것이다. SQL은 어떤 컬럼도 TRIM하지 않고, 값을 늘어놓지 않은 컬럼, 패턴(`like`), 순서 비교는 쓴 그대로다: 데이터의 정규화가 아니라 잰 값에 대한 묶기다(`core/query/stored_values.py`). 판별 자료: 채운 값, 채우지 않은 값, 다르게 채운 값(`test_plan_stored_values.py`, spec-exec `showcases`). BIRD-Interact s2u에서 저장 값 'Overdue' 뒤 공백 18개에 쓴 'Overdue'가 아무 행도 만나지 못해 위험 진열장 98개가 0개였다 | 2.3 술어 표 | D42 | - |
| `derive.rank` | 측정값의 `derive`가 rank·dense_rank·percent_rank·cume_dist·ntile이면 그 값은 그룹(그룹이 세는 테이블의 행이면 행)마다 `of` 수치로 매긴 자리다: 질문의 행이 만든 모든 그룹(`within`이면 그 기준이 같은 그룹) 중 `of`가 있는 그룹 사이에서, `lowest`(반드시 적는다)면 낮은 값부터, 아니면 높은 값부터다. rank는 같은 값이 같은 순위이고 다음 순위는 그 수만큼 건너뛴다(1, 1, 3), dense_rank는 건너뛰지 않는다(1, 1, 2), percent_rank는 (rank - 1) / (그룹 수 - 1)이고 그룹이 하나면 0, cume_dist는 그 값까지(같은 값 포함) 오는 그룹의 비율, ntile은 `buckets`(2~100)개 칸 중 몇 번째 칸이다(1부터, 나누어떨어지지 않으면 앞 칸부터 하나씩 더 들고, 같은 값의 그룹은 기준 오름차순(NULL은 뒤)으로 칸이 갈린다). percent_rank·cume_dist는 DOUBLE, 나머지는 BIGINT다. `of`가 NULL인 그룹은 자리가 없고(NULL) 어느 자리도 그 그룹을 세지 않는다. 값은 그대로 견준다(반올림 없이, top과 같다). 자리는 다른 파생 수치 뒤, 이름표·compare·그룹별 상위 n·top·sort 앞에 매긴다(D11, I16): 자리로 남기는 것(상위 사분위, 같은 순위를 포함한 5위 이내)은 그 자리에 건 `compare`이고, 질문의 행 조건(`filters`)이 남긴 그룹 사이의 자리다. 수치가 선을 넘는 그룹만의 자리, 모든 그룹 사이의 자리를 기준의 값으로 남긴 것은 `over`다(안쪽 질의가 질문이 먼저 하는 것을 한다). 자리의 자리(`derive.rank_of_rank`), 수·날짜가 아닌 값의 자리(`derive.rank_kind`), 방향 없음(`derive.rank_order`), ntile이 아닌 칸 수나 칸 수 없는 ntile(`derive.rank_buckets`), 기준이 하나인데 그 안의 자리(`derive.rank_within_whole`), overall의 자리(`overall.along`)는 거절한다. 노트 `rank.rank`, `rank.dense_rank`, `rank.percent_rank`, `rank.cume_dist`, `rank.ntile`(무엇 사이의 자리인지, 방향, 칸과 같은 값을 가르는 기준) | 2.3 (정의 추가) | D43 | - |
| `window` | 행의 날짜(`column`)가 기준 날짜(`anchor`, `point.pick`, 기본 latest)로부터 `[start_days, end_days)`일 안인 행만: 질문의 windows는 모든 측정값의 행을, 측정값의 window는 그 측정값의 행을 거른다. 기준 날짜가 NULL이면 그 행은 들지 않는다. 날이 없는 창(`start_days ≥ end_days`)과, 고르기 없이 기준 날짜가 그 행 자신의 날짜인 창(행마다 늘 들거나 늘 빠진다)은 정의되지 않는다: 거절(`window.empty`, `window.anchor_self`, 5.1.1). 한 날짜 앞뒤의 며칠은 측정값의 조건(`filters`, between)이다 | 2.3 (정의 추가) | D25 | - |
| `shift.period` | period_shift는 같은 측정값을 옮긴 기간으로 센다: year_ago는 12달 전 같은 날들(달의 말일은 말일), previous는 달의 1일에 시작하면 같은 달 수만큼 앞의 같은 날들, 아니면 바로 앞의 같은 일 수. 질문의 다른 측정값과 차원으로 만나고, 옮긴 기간에 행이 없는 그룹의 더하는 값은 그 기간을 데이터가 덮을 때 0이다. 시간 기준과 함께는 쓰지 않는다. 예외: 안쪽 질의(`over`) 위의 측정값은 옮기지 않는다. 안쪽 결과에는 옮길 기간이 없어(기간은 안쪽 하나다), 옮긴 값이 옮기지 않은 값과 같게 나온다(5c 뒤 라이브, plan과 해석기가 같이 틀렸다): `shift.over_unsupported`로 거절하고, 옮길 기간은 안쪽 측정값에 적는다 | 2.3 (정의 추가) | D26 | - |
| `family.combined` | 사람이 같은 모집단을 나눈 것으로 확인한 묶음(구조가 같은 테이블 묶음 `labels.table_families`, 멤버들의 식별 키가 겹치지 않는다고 잰 것: `knowledge/partitions.py`, 확인은 `edit.FamilyPartitioned`)의 멤버를 합쳐 읽으라고 한 테이블(`QuerySpec.combined`, 멤버를 말하지 않은 질문에 `alike_tables.family_choice`가 적는다. 모델은 적지 않는다)의 행은 모든 멤버의 행을 합친 것이다(같은 컬럼의 UNION ALL). 질문의 조건·기준·측정값·규칙은 그 합친 행에 그 테이블의 것처럼 걸린다: 합계는 멤버 합계의 합, 고유 수는 합친 행에서 한 번(멤버가 다른 사람을 담는다고 쟀다), 평균은 모든 행의 평균이다. 그 테이블을 읽는 곳(rows_in의 다른 행, 고른 날짜)은 모두 합친 행이다. 멤버 하나를 말한 질문은 그 멤버만 읽는다. 합친 행이 덮는 날은 멤버들 것을 합친 것이다: 가장 이른 첫날부터 가장 늦은 최신일까지(멤버의 최신일이 다르면 답이 각자의 최신일을 말한다, `table.combined_days`). 하루로 읽는 것(이벤트 표의 최신 파티션, 스냅샷의 날)은 멤버의 최신 파티션이 모두 같을 때만 정의한다(다르면 `family.newest_differs`). 한 테이블의 행으로 읽을 수 있을 때만 합친다: 모양(컬럼·타입·읽는 법·파티션·식별)이 같고(`family.columns_differ`), 한 소스에 있고(`across.sources`), 같은 부모에 같은 키로 이어진다(`family.joins_differ`). 확인되지 않았거나 확인 뒤 묶음이 바뀐 테이블은 합치지 않는다(`family.not_partitioned`). 합친 테이블이 조인의 부모이거나 그 테이블을 스캔하지 않는 모양(퍼널), 같은 묶음의 다른 멤버를 함께 읽는 질문은 계산하지 않는다(`plan.unplanned` combined). 답은 몇 개를 합쳤는지 말한다(`table.combined`). 다른 경로의 답이 멤버를 말하지 않은 질문에 멤버 하나만 읽었으면 묻는 수치의 일부라 거절한다(`table.partition_part`, 되묻지 않는다) | 2.3 (정의 추가) | `oracle/interpreter._combined` | - |
| `scope.default_filter` | 사람이 기본 필터로 표시한 용어(`TermKnowledge.default_filter`: refers마다 테이블, 컬럼, 값. 한 컬럼에 하나, `edit.default_filter_problems`)가 가리키는 테이블을 spec이 읽고, 질문이 그 컬럼의 값을 말하지 않으면(그 컬럼을 기본 필터와 다른 값으로 거르는 조건(기본 필터의 값 그대로 거르는 조건은 묻는 사람의 범위를 다시 말한 것이라 기본 필터를 걷지 않는다), 그 컬럼을 가리키는 다른 용어나 값, 그 컬럼을 거르는 지표, 측정값을 세는 수준(spec이나 `over`의 안쪽 질의)을 그 컬럼이나 그 컬럼이 키로 잇는 테이블로 나누기(측정값 없이 행을 나열하며 그 컬럼을 보이는 것은 나누기가 아니다), "전체·모든·각·별"과 그 컬럼의 말, `alike_tables.all_scopes`가 없으면) spec은 `컬럼 = 값`(값이 여럿이면 `in`) 조건을 더한 spec과 같다: 그 테이블의 행을 세는 자리마다 한 번(spec의 조건, `over`면 안쪽 질의의 조건, 그 테이블을 읽는 rows_in·during의 자기 조건). 그 밖의 테이블에는 걸지 않는다. 조건은 다른 조건과 같이 컴파일된다(새 노드 없음). 더한 용어는 `QuerySpec.defaulted`(모델 스키마 밖, 답의 노트 `scope.default_filter`)에 남고 계획은 그것을 말로만 읽는다(`ANSWER_FIELDS`). 걸지 않은 기본 필터는 답이 말한다(`scope.default_filter_lifted`, 스스로 SQL을 쓴 경로도 같다). 수치마다 따로 집계하는 spec(drill-across)에서는 각 부분이 자기 테이블의 몫(같은 용어의, 그 부분이 닿는 테이블의 조건)만 걸고, 닿지 않는 다른 테이블의 몫은 그 테이블의 부분이 건다(`BoundSpec.shares`: I3는 한 조건으로 읽는다). 자기 몫이 없는 부분이 닿지 않는 조건은 다른 조건처럼 거절한다(`across.unreachable`). 직접 SQL과 Ontop은 실행 전에 기본 필터 누락을 검사한다. 둘 다 누락을 알려 한 번 다시 쓰고(Ontop의 SPARQL 어휘는 기본 필터 용어를 `default_filter`로 표시한다), 재시도에서도 누락되면 실행하지 않는다. 다음 경로가 빈 결과이거나 실패해도 필터 없는 이전 결과를 재사용하지 않고, 마지막 경로도 같은 검사를 통과해야 한다(`scope.default_filter_unapplied`). 기본 필터를 건 경로가 빈 결과를 냈으면 그 결과가 답이고(`default_scope_failed`는 어느 경로도 기본 필터를 걸지 못했을 때만), 묻는 사람의 범위를 정하는 기본 필터(식별자 컬럼)를 건 답이 비었거나 식별자 값 하나로 대상을 찾는 질문이면 같은 질의를 그 기본 필터만 빼고 한 번 센다(같은 실행기·방화벽·행 규칙·스캔 상한·과금, `query/outside_default.py`). 밖에 행이 더 있으면 두 읽기의 건수와 함께 되묻고(`scope.default_filter_outside`), "전체"를 고르면 그 질문은 그 기본 필터만 빼고 모든 경로에서 답한다(`scope.default_filter_chosen_all`; 데이터 접근 범위와 행 규칙은 그대로). 조건을 더해서만 거절되는 spec은 조건 없이 답하지 않는다: 다음 경로가 조건을 요구받아 답하고(`scope.default_filter_unapplied` fallthrough), 답하는 경로가 없으면 거절과 `scope.default_filter_unreached`로 말한다. 사람이 표시하지 않은 용어는 걸지 않는다(다른 프로젝트의 판정: 게임을 말하지 않으면 되묻는다) | 2.3 (정의 추가), `query/default_filter.py` | 손으로 쓴 조건(`oracle/test_default_filter_oracle._by_hand`) | - |
| `funnel.identity` | 퍼널에서 같은 시각의 행은 단계들이 그 테이블에서 읽는 컬럼(대상, 시각, 단계 조건의 컬럼)을 테이블의 컬럼 순서로, 값의 타입대로(NULL은 맨 뒤) 비교해 줄 세운다. 검증된 키도, 질문이 읽지 않는 컬럼도 순서에 들지 않는다: 답은 질문이 읽는 컬럼의 함수다 | 2.3 퍼널 단계와 행 | D7 | M10 |

### 2.4 check: 불변식

타입으로 막는 것(생성자에서 만들 수 없다):

| 불변식 | 막았을 결함 (재현) | 1단계 테스트 |
|---|---|---|
| I2 기간을 받는 측정값은 시간 차원을 가지며, 기간 `Filter`는 그 측정값의 시간 차원에만 걸린다 (`TimedAgg.time_dim` 필수) | 두 번째 지표의 기간 컬럼 (exp4 E, q_timecol, p_time) | `test_two_figures_of_one_table_are_each_counted_by_their_own_date` |
| I4 `Limit`은 `Sort(TotalOrder)` 위에만 온다. top은 측정값 `Rank`로 자른 뒤 표시 순서를 정한다 | top + 시간 (exp1) | `test_the_top_days_are_the_highest_ones_shown_in_time_order` |
| I7 시간 순서 `Window`는 `SpineAligned`만 받는다 | 빈 기간을 건너뛴 전월 대비 (d_gaps) | `test_the_month_before_is_the_calendar_month_before_even_when_it_is_empty_or_outside` |
| I8 스냅샷 `Scan`은 `DaySelection`을 반드시 받고, 건수 측정값은 `each`로 여러 날을 더하지 않는다 | 스냅샷 부풀림 (e_snapshot) | `test_a_snapshot_counts_its_rows_once_not_once_a_day` |

I8의 뒷부분(건수 × `each`)은 두 노드에 걸치므로 check도 한다. 타입 불변식마다 "그 계획을 만들려고
하면 생성자가 거절한다"는 테스트를 하나씩 둔다.

check가 하는 것(노드를 가로지른다):

| 불변식 | 막았을 결함 (재현) | 1단계 테스트 |
|---|---|---|
| I1 `consumed(plan) ⊇ set_fields(spec)`. 출처에서 계산한다. `over`의 안쪽 질의(`InnerRows.query`)도 안쪽 spec에 대해 따로 본다. 묶음·case·이름표의 갈래는 그 갈래를 읽은 노드로만 소비된다(D40, `nodes.read_paths`) | 필드 무시, 퍼널·over의 조건 탈락 (exp3, exp5) | `test_a_measure_whose_fields_would_be_left_out_is_refused`, `test_a_funnel_refuses_what_it_would_leave_out` |
| I3 `Combine` 입력은 grain과 조건 집합(기간, 창, 규칙 외 행 조건)이 같다 | drill-across에서 한쪽만 기간·창이 걸림 | `test_figures_of_two_tables_are_ranked_and_read_along_time_like_one` |
| I3' `Beside`의 `other`는 본 질문의 부분과 행 조건이 같고(overall 측정값 자기 조건을 빼고), grain은 본 부분 grain의 진부분집합이며, 붙인 수치는 spec이 overall로 물은 측정값 그대로다(`bug.beside`) | 전체 평균이 질문의 기간·조건 밖의 행까지 셈 | `test_plan_overall.py` |
| I5 더하는 파생(`sum`·`share`·`Window(running_total)`)은 그것이 더하는 축을 따라 더해지는 값만 읽는다. `non_additive`는 어디서도, `semi_additive(time)`(스냅샷의 건수·고유 수)는 자기 날을 따라 더할 때와, 고유 수는 한 그룹이 그 날 여러 개일 때(H4: 날마다 나눈 그룹만 하루) 막는다. 규칙 하나(`query/readding.py`)를 계획의 거절과 검사(I5)가 같이 쓴다(1단계도 썼다). I5'는 범위마다 본다: `over`의 안쪽 질의와 바깥 질의의 수치 이름(m0…)이 겹쳐도 서로를 읽지 않고, `Beside`의 `other`는 Scan에서 다시 센 부분이라 avg·median·고유 수도 정확하다(더해서 만들지 않는다) | 고유 수 누적·비중 (a_running_distinct, m_share) | `test_a_figure_that_does_not_add_up_is_not_added_up_again` |
| I6 목표 테이블로 가는 조인 경로가 유일하다 | 거짓 조인 경로 선택 (TPC-H 문자열 키) | p1-link의 `AmbiguousPath` 테스트(병합 후), 계획 수준 테스트는 새로 추가 |
| I9 날짜 형식을 모르는 텍스트 컬럼은 `Filter`·`bucket`의 입력이 되지 않는다 | yyyymmdd NULL (g_compact, g2_compact) | `test_days_written_without_dashes_are_read_as_days_in_a_period_and_a_trend` |
| I10 `SemiJoin(other)`의 `other` 계획은 그 테이블의 규칙 `Filter`를 가진다 | rows_in 대상의 제외 규칙 누락 (b_rows_in_excl) | `test_rows_elsewhere_are_counted_by_that_table_s_rules_and_the_question_s_period` |
| I11 `compiled.sql`과 `checked_sql`은 `scope="rule"`인 `Filter` 노드만 다르고, 계획의 `reads`와 `guard_sql`이 SQL에서 찾은 읽기 집합이 같다 | (방어) 숨은 규칙 외의 읽기 확대 | `test_what_a_member_asked_is_checked_against_their_scope_the_rules_apart` |
| I12 모든 노트는 그것을 만든 노드에서 파생되고, 의미를 바꾼 노드(기간, 규칙, 스냅샷 날, 앞쪽 읽기, NULL 포함)는 노트를 남긴다. 노트는 두 층이다(2026-10-02): 숫자를 읽는 법을 바꾸는 것은 읽는 이의 노트, 어떻게 계산했는지(물은 날짜, 지연으로 읽은 파티션, 날짜 형식)는 근거 노트로 답의 read와 explain에만 남는다. 지연이 기간 끝에 걸려 마지막 날들이 아직 바뀔 수 있으면 읽는 이의 노트(`period.late_rows`, `knowledge.sql.late_days` 하나로) 스냅샷이 찍히지 않은 달력의 기간은 쿼리가 세어 답의 행 뒤에 실어 오고, 그런 기간이 있을 때만 행에서 말한다(`empty.snapshot_days`·`empty.snapshot_average`, `query/snapshot_taken.py` 하나로 읽는다): 앞에서 늘 하는 단서는 없는 빈 기간을 말한다 | "기간을 지정하지 않아"가 기간 있는 질의에 붙음 (exp3) | `test_a_question_over_an_inner_one_keeps_its_period` |
| I13 파티션이 있는 `Scan`은 파티션 `Filter`를 갖거나, 전체 읽기를 명시하고 노트를 남긴다 | 조용한 전체 읽기 | (새로 추가) |
| I14 출력 컬럼의 SQL 타입은 `Project`가 선언하고, lower된 SQL의 타입이 선언과 같다 | drill-across의 시간이 TIMESTAMP 문자열로 나옴 | (새로 추가) |
| I16 집계 뒤의 순서는 하나다(D11): 파생 수치(모든 그룹 위에서) → compare → 그룹별 상위 n → top/offset → 보이는 행. 모든 노드는 이 순서에 자리(`check.PLACE`)가 있다 | 그룹별 1위가 compare에서 떨어지면 그룹이 통째로 사라짐(oracle seed 6135) | (새로 추가) |
| I17 SQL의 어떤 select도 한 컬럼이 두 값과 동시에 같기를 요구하지 않는다(`query/contradiction.py`, 1단계도 같은 함수로 거절했다). 날짜로 나뉜 파티션 키에 건 날짜 조건은 그 수치의 기준일이다(`query/key_days.py`, D4a: 스냅샷·이벤트 테이블 모두). 질문이 한 컬럼에 두 값을 요구하면(질문의 조건끼리, 한 수치의 조건끼리, 질문의 조건과 수치의 조건이) SQL 전에 거절한다(`contradiction.in_spec`). SQL에서도 한 수치의 CASE 조건이 두 값을 요구하면 쓰지 않는다 | 키 조건과 최신 파티션 고정이 AND 되어 어떤 행도 맞지 않고 0이 말없이 나감(고객 adv-008) | (새로 추가) |
| I15 스캔 추정(답 경로, `query/scan_estimate.py`, 2026-10-03): 계획 노드가 아니라 어느 컴파일러가 쓴 SQL이든 한 함수로 테이블마다 남는 파티션 × 파티션당 바이트(분석이 잰 읽는 컬럼의 `column_bytes`, 없으면 `partition_bytes` 상한)를 잰다. 컬럼형 포맷은 행 그룹 통계로 조건 밖을 건너뛰므로 추정도 하한이 아니다: 실행 전 거절(`cost.estimate`)은 잰 읽기 × 그 테이블의 검증된 하한 비율(`scan_floor`: 기록된 답의 Athena DataScannedInBytes ÷ 추정의 최소값, 분석의 검증)이 예산을 넘을 때만. 검증 전·상한·키 범위를 못 읽은 읽기(키에 함수, 범위의 OR, 파싱 실패)는 거절하지 않고 전체 파티션으로 센다. 워크그룹 상한이 멈춘 질문은 `cost.cap`으로 끝난다(재해석·다른 경로 없음) | 비용 상한 없음. 고객 customer-017: 20GB를 읽고 "실행 실패" | `test_cost_cap`, `test_scan_estimate` |

`check`가 실패하는 것은 두 종류다. 지원하지 않는 조합(`Unsupported`: 사용자에게 코드 붙은 거절)과,
계획 함수의 버그(`PlanBug`: 계획 함수가 불변식을 어긴 계획을 만들었다. 테스트가 잡아야 하고, 운영에서
나오면 알람). 둘은 다른 예외 타입이다.

### 2.5 rewrite

- 술어 내리기: 행 조건은 `Scan` 바로 위로, 측정값 조건은 `AggMeasure.filters`로. 2.3의 순서를
  바꾸지 않는 이동만 한다(규칙과 행 조건은 창보다 아래에 남는다).
- 스캔 공유: 같은 테이블·같은 `DaySelection`을 두 번 읽는 계획(앞쪽 읽기와 질문 기간, 퍼널 단계)은
  한 번의 스캔과 조건부 집계로 합칠 수 있을 때만 합친다. **의미가 같음을 보이는 규칙만** 쓴다
  (예: 파티션 가지치기 범위가 달라지면 합치지 않는다. 1단계에서 lookback 확장이 7월 값을 바꾼 사례).
  모든 재작성 규칙은 명세 해석기와의 차등 검사를 재작성 켜고/끄고 두 번 통과해야 한다.
- 파티션 가지치기: 2.3의 읽는 범위에서 파티션 키 범위를 도출해 `Filter(scope="partition")`로 붙인다.

### 2.6 lower와 render

- 노드마다 sqlglot 생성 함수 하나. 별칭은 계획의 위치에서 결정적으로 만든다(같은 계획 → 같은 SQL).
- 출력 위치(1-based ORDER BY)는 `Project`의 출력 목록에서 계산한다. 지금처럼 문자열 위치를 맞추지
  않는다. 출력 타입은 `Project`의 선언대로 CAST한다(I14).
- `explain`: 계획 트리를 사람이 읽는 텍스트와 웹이 그리는 JSON으로 낸다. 노드마다 무엇을 읽고
  (`reads`: 테이블·컬럼·날), 왜 이 경로를 골랐는지(`JoinEvidence`), 어떤 spec 필드에서 왔는지
  (`source`) 적는다.
  - 웹의 "이 답은 이렇게 나왔습니다" 화면은 explain을 기본으로 보이고 SQL은 펼치기로 둔다.
  - 답을 다시 읽는 review 단계도 SQL 대신 explain JSON을 읽는다. 모델은 SQL보다 계획을 더 정확하게
    검토한다. 이 효과는 평가 세트에서 review 판정 정확도로 잰다(N≥3).
- 권한은 두 겹으로 건다. 계획의 `reads`로 범위를 검사하고, lower된 SQL에도 지금처럼 `guard_sql`을
  **계속** 건다. I11이 두 읽기 집합이 같음을 검사한다. 한쪽이 틀려도 다른 쪽이 막는다.

## 3. 의미 모델: 지식에 더할 것

| 더할 것 | 어디서 | 측정 방법 (하드코딩 없음) |
|---|---|---|
| `MetricKnowledge.additivity` | assemble | 집계로 도출: sum·count는 additive, count_distinct는 대상이 한 행씩인 테이블(검증된 단일 키)에서만 additive, 비율·백분위는 non_additive |
| `ColumnKnowledge.carry_over` (잔액 대 흐름) | profile (스냅샷) | 같은 대상의 이웃한 두 기준일 값이 같은 비율(carry-over rate)을 **저장**하고 화면에 보인다. 문턱은 참값이 있는 합성 스냅샷(잔액·흐름·섞임 변형)으로 정밀도를 재서 정한다. 두 문턱 사이는 "모름"(지금처럼 더하고 노트) |
| `ColumnKnowledge.date_form` | profile | 텍스트 time 컬럼 표본의 형식 판정(iso_date, iso_time, compact_date, compact_time). 섞이면 형식 없음(I9로 거절) |
| `ColumnKnowledge.nullable` | profile | NULL 비율 > 0. 2.3의 `filter.null_kept` 노트가 읽는다 |
| `MetricKnowledge.kind` | interpret + assemble | simple, ratio(divide_by), derived, cumulative, conversion |
| `JoinKnowledge.evidence` | link | 포함도, 전체 부모 유일성, 이름 일치 여부, 사전 그룹 조건. 경로 점수와 explain이 읽는다 |
| `TableKnowledge.partition_bytes` | profile (`analysis/size.py`) | 파티션당 평균 바이트(메타데이터, 데이터를 스캔하지 않음). 파티션 하나는 첫 날짜 키의 값 하나다(그 아래 시간·그룹 파티션을 모두 더함). 최신 14개 파티션(`partition_lag`와 같은 창)의 평균이다. 각 파티션은 카탈로그가 가진 크기(Glue 파티션의 `totalSize`)를, 없으면 그 위치의 S3 객체 크기 합(`ListObjectsV2`, 엔진이 읽지 않는 `_`·`.`로 시작하는 객체 제외)을 쓴다. 날짜 파티션이 없는 테이블은 통째로 읽히므로 테이블 전체 크기다(파티션마다 `totalSize`가 있으면 그 합, 파티션 없는 테이블은 테이블의 `totalSize`, 없으면 테이블 위치를 나열). 읽지 못하면(권한 없음, 위치 없음, 파티션 없음) 빈 값이고 경고 로그에 테이블 id만 남기며 분석은 계속한다. I15의 스캔 추정이 읽는 컬럼의 `column_bytes`가 없을 때 읽는 상한이고, 상한이라 이것으로는 거절하지 않는다 |
| `TableKnowledge.partition_lag` | analysis (`analysis/lag.py`) | 파티션 키가 있는 테이블마다 날짜 컬럼의 `date(컬럼) - 파티션일` 최소·최대를 최신 14개 파티션에서 정확히 센다(표본 아님, 테이블당 쿼리 1개, 키로 가지치기). 측정 범위와 행 수를 함께 저장한다. 파티션 키가 아닌 날짜에 걸린 기간은 `[start - max, end - min]`의 파티션을 읽고, 측정이 없으면 기간과 같은 파티션을 읽으며 노트를 남긴다. I15의 비용 추정은 이 측정 창에서 파티션 수를 센다 |
| `TableKnowledge.earliest_partition` | assemble + 질문 시점(`questions.with_newest`) | `latest_partition`과 같은 날짜 키의 가장 오래된 파티션. 분석 때는 Glue 파티션 범위(`PartitionPin.first`)에서, 질문 때는 최신 파티션을 읽는 같은 `$partitions` 쿼리 하나에서(날짜가 나타내는 시각으로 양쪽 순위를 매겨 각 1위를 읽음, 추가 쿼리 없음) 채운다. 검증은 최신과 같다(TEMPORAL_PARTITION 형식, 오늘 이후 아님, 키 여럿은 튜플 순서). `newest.json`에 최신과 함께 1시간 캐시하고, 오래된 파티션 만료·백필로 어느 쪽으로든 움직이며, 읽기 실패 시 이전 측정값을 유지한다. 모르면 빈 값 |
| `ColumnKnowledge.proposed_no_value_marker` (제안) | profile + assemble (`analysis/profile.no_value_marker`) | 표본 값만으로 판정하고 문자열 목록은 쓰지 않는다: 어떤 문자 체계의 글자·숫자도 없고(구두점·기호·공백만) 3자 이하이며, 컬럼에서 그런 값이 그것 하나뿐이고(기호가 여럿이면 부호·방향 같은 코드), 표본 2행 이상에 쓰였을 때. 표본 비중(`proposed_no_value_share`)을 함께 저장한다. 사람이 `column.update`(`no_value_marker` / `declined_no_value_marker`)로 확인해야 `no_value_marker`가 되고, 거절한 값은 다시 제안하지 않는다. 또는 컬럼의 모양 밖의 값(`dominant_shape`: 표본의 90% 이상이 숫자를 담으면 숫자가 없는 값. 모든 값이 나열된 컬럼은 값 수·행 수 한쪽 90%, 다른 쪽 50%. 글자 규칙은 없음) 중 가장 잦은 것. 글자 컬럼 안의 단어는 제안하지 않는다(빈도로 코드와 구별할 수 없음). 조인 탐색은 같은 규칙과 지식이 아는 표시값으로 값 없음을 가린다(문자열 목록 없음) |
| `ColumnKnowledge.proposed_exclusion_scope` (제안) | interpret (모델 도구 스키마) + assemble | 모델이 제안한 제외(`excludes_rows_when`)마다 범위(entity: 행이 가리키는 계정·개체에 붙은 표시, row: 행 자체의 상태)와 근거 한 문장을 받는다. 제안으로만 저장하고(`rule_scope`는 확인 전까지 구조 기반 기본값), 사람이 `ExclusionSet.scope`로 확인하면 `exclusion_scope`가 된다. 제외가 거절되거나 사라지면 제안도 지운다 |
| 시점 속성(as-of) | assemble | 스냅샷의 속성 컬럼(등급, 레벨)이 날마다 바뀌는지를 이웃한 기준일 비교로 잰다. 바뀌는 속성으로 여러 날을 나눌 때는 "마지막 날의 등급" 또는 "기준일별"로 풀어야 한다. 1단계는 거절하고 두 대안을 안내했다 |

모두 재분석으로 채워진다. 그 전의 지식은 값이 없으므로 resolve는 1단계와 같은 보수적 기본값을
쓴다(잔액 여부 모름 → 더하고 노트, 날짜 형식 모름 → ISO와 compact를 모두 시도, 크기 모름 → 비용
거절 없이 노트). 기본값을 쓸 때마다 노트가 남아, 재분석이 필요한 지식을 셀 수 있다. 재분석은 후보
지식 버전(4단계)으로만 반영한다.

## 4. 오류와 설명

- `ResolveError`, `Unsupported`, `PlanBug`는 노트처럼 `code + params`다(`query/notes.py`의 체계를
  공유). 웹은 코드로 번역하고, 모델 재시도에는 한국어 문장과 코드를 함께 보낸다.
- 거절 코드 목록은 닫힌 집합이고 테스트가 전부를 한 번씩 만든다(코드 없는 `CompileError` 금지).
- **읽기는 관대하게, 쓰기는 엄격하게.** 저장하는 코드와 열거값(노트 코드, 거절 코드)은 모르는 릴리스도
  보일 수 있는 대체값(렌더된 text)과 함께 저장하고, 읽을 때 모르는 코드는 그 대체값으로 읽는다. 새
  릴리스가 쓴 모든 저장 객체를 직전 배포본의 읽기 경로가 읽는지 `rollback-check`가 병합마다 확인한다.
- fallthrough 기록과 probe가 코드별로 집계한다. "어떤 모양이 얼마나 거절되나"가 대시보드가 된다.

## 5. 검증: 무엇이 "맞다"를 보이나

### 5.1 오라클은 계획보다 한 층 위에 둔다

1단계의 결함 대부분(top+시간, 두 번째 지표의 날짜, rows_in 키, 스냅샷 부풀림)은 **plan**이 의미를
잘못 고른 것이다. 계획을 해석하는 오라클은 lower만 검증한다. plan이 틀리면 계획 해석기와 SQL이
똑같이 틀린다. 그래서 오라클은 **BoundSpec의 의미를 계획 없이 직접 세는 명세 해석기**다.

- 순수 Python으로 쓰고, 느리고 단순하게 둔다. 라이브러리는 표준 라이브러리만 쓴다. DuckDB나
  Polars와 NULL·날짜 의미를 공유하지 않게 해서 독립성을 지킨다. 테스트 데이터는 수십~수백 행이라
  속도는 문제가 되지 않는다.
- 필드마다 정의대로 센다. 그룹마다 행을 열거하고, 규칙을 먼저 적용하고(2.3), 달력을 하루씩 돌리고,
  간격은 대상마다 정렬해 앞 행과 빼고, 퍼널은 대상마다 사슬을 직접 따라가고, 스냅샷은 `DaySelection`
  정의대로 날을 고른다. 조인은 N:1 부모 사전 조회로 한다.
- 이 해석기가 2.1(기간 정의표), 2.3(술어·순서), 3(가산성)의 **실행 가능한 명세**다. 정의를 바꾸려면
  이 코드를 바꿔야 한다.
- 계획 해석기는 만들지 않는다. lower 디버깅이 필요해지면 그때 추가한다.

수치 비교에서 정수와 Decimal은 정확히 비교하고, 실제 float 결과에만 허용 오차를 둔다.
합성 행은 선언된 DOUBLE의 binary64, REAL/FLOAT의 binary32 저장 정밀도로 먼저 읽는다.
정수와 Decimal의 합계·비교는 그 정밀도를 유지한다. 정수 AVG의 기존 로컬 계산은 정확한 합·나눗셈
후 float 변환이며, 아래 DECIMAL 캡처가 다른 숫자형의 native 검증까지 넓힌 것은 아니다.

DECIMAL AVG는 입력을 각각 DOUBLE로 변환한 뒤 평균을 낸다. 컴파일러는
`avg(CAST(x AS DOUBLE))`를 쓰고 오라클도 같은 입력 변환 순서를 따른다. 일반·그룹·조건부 평균,
`rows_in.having`, 이동평균, 내부 집계 위의 평균에 같은 규칙을 적용한다. 내부 집계는 일반화된
바깥 BoundColumn 타입 대신 내부 Project가 선언한 실제 출력 타입을 읽는다.

2026-11-08 Athena engine version 3의 한 VALUES 질의(스캔0바이트)로 21개 조합을 확인했다.
`decimal(5,0)`의 `[0,1]`은 기존 `CAST(avg(x) AS DOUBLE)`이 1.0, 입력을 먼저 변환하면 0.5다.
`decimal(5,2)`의 `[0.00,0.01]`은 0.01에서 0.005로 바뀐다. NULL·음수·3분의1과 타입도
`tests/conformance/trino.json`의 개별 원본 응답으로 고정한다. 원래 probe 기대값은 바꾸지 않았다.

이는 임의 정밀도 평균이 아니다. 개별 값을 binary64로 읽으므로 큰 값의 하위 자릿수가 사라질 수
있다. DECIMAL `[10^37+1,-10^37]`의 수학적 평균은 0.5지만 DOUBLE 입력 평균은 0.0이며 실제
Athena에서도 확인됐다. 이 경계를 테스트에서 0.5로 숨기지 않는다. SUM을 DOUBLE로 바꾸지는
않는다.

REAL/FLOAT 조건값을 비교할 때에는 유한한 binary64 값이 binary32 왕복 뒤에도 정확히 같은
부분집합(`0.5`, `5e-1`, `-5E-1` 등)을 지원한다. `0.1`, `1e-1`처럼 SQL literal의 타입 승격에
따라 비교 결과가 달라질 수 있는 값은 `uncovered("filter.real_literal_coercion")`로 기록하며
정답 일치나 거절 일치 건수에 넣지 않는다. 이 검증 한계를 `known.py` 예외로 통과시키지 않는다.
부호·일반 소수·지수 표기에 따른 현행 SQL 결과는 `test_plan_float_literals.py`에서 손계산 값과
기존 DuckDB 실행 하네스로 별도 검사한다. 이 회귀는 Athena 실측 기록을 대신하지 않는다.

### 5.2 검증 층

1. **엔진 실행**: 모든 의미 테스트는 SQL을 DuckDB에서 실행해 값을 본다(지금과 같다).
2. **차등 검사**: Hypothesis가 합성 지식(테이블 역할, 날짜 형식, 스냅샷, 복합 키, 부모 없는 행,
   NULL 그룹, nullable 코드, 규칙 컬럼을 섞은) 위에서 **문법 기반으로 spec을 생성**한다. 각 spec은
   (a) 코드 붙은 거절이거나 (b) 명세 해석기 결과 == DuckDB 실행 결과여야 한다. 목표는 1만 건에서
   차이 0이다. 거절도 명세 해석기와 맞아야 한다. 해석기가 정의할 수 있는 spec을 컴파일러가 거절하면
   "지원 안 함" 목록에 올라가고 비율을 보고한다.
3. **생성기 커버리지 기준**: 이것이 없으면 "차이 0"은 공허하다.
   - 생성한 spec 중 거절되지 않고 컴파일되는 비율 60% 이상.
   - 노드 종류마다, spec 필드마다, 불변식마다(타입 불변식은 생성자 거절로) 최소 50건. 실행마다
     표로 보고하고, 기준에 못 미치면 테스트가 실패한다.
4. **메타모픽 관계** (명세 해석기 없이도 SQL만으로 확인):
   - M1 `= v` + `!= v` = 전체 (NULL 포함, 2.3)
   - M2 가산 측정값의 기준별 합 = 기준 없는 합계
   - M3 측정값을 더해도 기존 측정값의 값은 그대로 (1단계 `test_what_is_read_back_for_one_figure_changes_no_other`)
   - M4 측정값 순서를 바꿔도 결과는 같다(열 순서만 다름)
   - M5 `settle`은 멱등
   - M6 기간을 둘로 나눠 더한 값 = 합친 기간의 값 (가산 측정값)
   - M7 스냅샷의 고유 수는 기간을 넓혀도 줄지 않는다
   - M8 규칙이 빼는 행을 데이터에서 지워도 결과는 같다(k_gap 클래스)
   - M9 시간을 거슬러 읽는 측정값(직전 값·이동평균)을 더해도 다른 값과 행은 그대로
   - M10 질문이 읽지 않는 컬럼(검증된 키 포함)을 더하거나 바꿔도 퍼널의 도달 수는 같다
5. **변이 점수 게이트**: `plan`에 mutmut을 건다(`mise run mutation`, scripts/mutation_gate.py).
   목표는 90% 이상이고, 그 전까지는 래칫이다. main과 달라진 plan 모듈만 돌려, 모듈마다 점수가
   기준선(scripts/mutation_baseline.json) 아래로 내려가면 실패한다. 기준선이 없는 새 모듈은 목표를
   지킨다. 기준선을 올리는 것은 `--raise-baseline`으로 JSON을 다시 쓰는 따로 검토받는 변경이다.
   점수는 파일에서 재현된다. 동등 변이는 판단이 아니라 파일에 적는다: 불변식 거절 문구는 만들지
   않고(`do_not_mutate_patterns`), 나머지는 scripts/mutation_equivalents.tsv에 모듈·함수·줄·변이·
   이유로 한 줄씩 적는다. 줄이 바뀌었거나 변이가 잡히게 된 항목은 stale로 실패한다. 잡는 순서는
   정확성 먼저, 문구 나중이다: (1) 조인 cardinality와 읽기 비용, (2) 거절의 코드와 값(fallthrough
   집계가 읽는다), (3) 노트의 값, (4) 계획 설명. (1)과 (2)가 90%에 먼저 닿는다. 전체 실행은 12코어에서
   3시간 26분이다(1차 전체 실행 75.2%, 2026-09-29). 옛 `query/compiler`는 삭제 대상이라 걸지
   않았고, 5c에서 삭제했다.
6. **골든의 역할 변경**: 골든 기대값을 컴파일러 출력이 아니라 **명세 해석기 결과**로 기록한다.
   컴파일러가 바뀌어도 골든을 다시 기록할 일이 없어진다. 바뀌면 둘 중 하나가 틀린 것이다. 라이브
   코퍼스(고객 데이터, 로컬)는 행이 없으므로 지금처럼 SQL 비교로 두되, 바뀐 항목은 명세 해석기로 만든
   작은 재현으로 설명한다.
7. **조인 탐색 벤치마크**: 명명 규칙·시드·코드 테이블 변형의 정밀도 게이트(1단계 p1-link)를 유지한다.

## 6. 이행: 오라클 먼저, 그림자 실행, 옛 경로 삭제

1. **M0 오라클** (1주, 1단계 수정과 병행): 명세 해석기, Hypothesis 생성기와 커버리지 보고, 메타모픽 관계를 만들어
   **옛 컴파일러에 먼저** 돌린다. 여기서 찾은 결함은 결함 목록에 올리고, 1단계 전후(37af215 대
   7bb17cb)의 차이 비율로 1단계의 가치를 잰다. BoundSpec이 아직 없으므로 M0의 해석기는 QuerySpec +
   KnowledgeSnapshot을 읽고, M1에서 BoundSpec을 읽도록 옮긴다(해석 규칙은 그대로). M0는 테스트
   코드뿐이므로 1단계 수정의 게이트로도 쓴다(1단계 수정 → 명세 해석기 == DuckDB).
2. **M1** resolve + 단일 테이블 계획 + lower. 1단계 의미 테스트 41건과 M0 차등 검사 통과.
3. **M2** 파생값: TimeSpine, Window, Rank, Combine(lookback).
4. **M3** drill-across Combine, over, rows_in(SemiJoin), 퍼널. M1–M3의 각 모양은 도착할 때마다
   차등 검사를 통과해야 병합한다. 변이 게이트는 M3 끝에 CI로 켠다.
5. **M4 그림자 실행**: 배포된 워커에서 질문을 옛 경로로 답하면서 새 경로로도 컴파일한다. 컴파일
   결과(거절 여부, 계획, SQL)는 모든 질문에서 기록한다(비용 0). **Athena 실행 비교**는 평가·점검
   세트와 운영 질문의 표본(하루 최대 50건, 스캔 예산 하루 20 GB)으로 한정한다.
6. **M5 모양별 전환과 삭제**. 모양 하나를 새 경로로 바꾸는 기준은 셋이다.
   - N≥3 평가 실행에서 EX 평균이 옛 경로 범위 안에 있거나 더 높다(검토 원칙 8. 금 기준은 스스로 쓴
     것이라는 한계를 함께 적는다).
   - 골든 코퍼스와 점검에서 결과 차이가 0이거나, 차이마다 명세 해석기로 만든 설명이 있다.
   - 그림자 기간 1주 동안 그 모양의 `PlanBug`가 0건이다.
   전환은 `KNORIA_PLAN_SHAPES`에 모양을 더하는 것이었고 2026-10-06에 모든 모양에서 끝났다. 5b
   (2026-10-07)에서 스위치와 그림자를 지웠다: 답 경로에는 plan 하나만 있다. plan의 거절은 답의
   이유(코드)이고, plan 자신의 실수(`plan.crash`, `plan.render_mismatch`)는 spec digest로 ERROR
   로그를 남기고 답에 그 기록(`plan_crash`)을 두며 코드로 넘겨 뒤 경로가 시도한다(뒤 경로가 잘
   답해도 실수는 fall-through로 센다). 무엇을 다음에 계획할지는 `knoria_ops fallthroughs --code
   'plan.*'`가 코드와 spec의 자리별로 읽는다. 되돌리기는 revert와 deploy-app이다. `rollback-check`는
   plan이 답한 질문을 이전 릴리스가 읽는지 본다.
   **plan 전용 구성(`query/plan_only.py`)**: phase 1(과 그 뒤의 경로)이 틀렸다고 판정된 읽기로
   답하거나 읽지 못하는 구성은 key와 detector로 한 번 등록한다. 그런 spec은 전환과 무관하게
   처음부터 plan이 답하고(phase 1은 `[spec.plan_only] <key>`로 거절했다), plan의 거절이나 실수가
   답이다(`not_answerable`, `plan_refused`, 뒤 경로로 넘기지 않음). phase 1이 아무 데서도 읽지
   않는 spec field는 plan 전용으로 등록됐거나 수치를 싣지 않는 것이어야 했다(test_plan_only,
   phase 1과 함께 갔다). 첫 key는 `over.inner_calendar`(Q1: 시간 버킷의 안쪽 질의, 빈 버킷이 행이었다)였고,
   빈 버킷이 묻지 않으면 행이 아니게 되며(2026-12-08) 뒤 경로의 GROUP BY와 같게 읽혀 지웠다. 지식에 따라 일부만 다르게 읽히는
   구성은 `apart`로 그 일부만 붙잡는다: `join.via`는 두 끝 사이의 유일한 최단 관계를 고른 것이면
   어느 경로든 묻지 않고 같은 조인을 타므로 붙잡지 않는다(2026-12-04, BIRD-Interact s2b). 모델이 묻지 않고
   스스로 고른 관계도 plan이 읽지 않은 거절(shape·compile·되돌림)에서는 붙잡지 않는다: 뒤 경로는 모델이
   그 관계를 읽은 같은 말을 읽는다(2026-12-05 판정의 확장, 2026-12-07; BIRD-Interact s2 여덟 번에서
   그렇게 끝난 거절 46개, 그 22턴 중 13턴을 다른 실행의 모델 SQL이 맞게 답했다). 사람이 제시된
   경로 가운데 고른 관계(`join_selection`, `ReplayEngine`)는 뒤 경로가 그 고름을 받지 못하므로 그대로 붙잡는다.
   더하기 전에:
   - `mise run mutation --full`이 통과한다(모든 모듈이 기준선 이상, stale 동등 변이 없음).
   - between이나 window를 쓰는 모양은 plan 답에도 "고를 날짜가 없음" 재확인(1단계
     `compiled.points`)이 있어야 한다. 전환 때 빠졌고(그동안 live는 고른 날짜에 행이 없는
     질문을 0으로 답했다) unit (f, 2026-10-07)에서 plan에 만들었다: plan의 `Pick`마다 그
     행(규칙·조건)에 날짜가 있는지 세는 검사(`PlanCompiled.points`, `lower.point_check`)를 답이
     아무것도 말하지 않을 때 돌리고, 없으면 그 조건을 말해 spec을 한 번 되돌린다.
   모든 모양을 전환한 뒤 옛 `compiler/` 모듈과 `fields.py` 같은 절차적 방어를 **삭제**한다(정리
   기준 3: 이중 경로 금지). 5c(2026-10-07)에서 삭제했다: 1단계의 거절 코드 블록, 두 컴파일러
   차등 검사의 1단계 쪽, 1단계 SQL 모양만 고정하던 테스트도 함께 갔다. 1단계가 답하던 것 중
   정의에 없는 읽기는 옮기지 않았다(새 기능은 plan만): 이벤트 테이블의 이후 행을 센 식별자로
   잇기(unit i), 측정된 공통 값 영역으로 잇기(unit j). 1단계가 말하던 거절 힌트(unit h)와
   규칙을 가장 짧은 사슬로 한 번만 검사하기(unit l, 비용)는 plan에 옮길 일로 남았고, 각 테스트는
   그 unit을 이유로 xfail이다. 1단계가 거절하던 spec을 plan에 다시 돌려 찾은 셋은 다음 커밋에서
   plan과 명세 해석기가 같은 코드로 거절한다: 안쪽 질의 위에서 기간을 옮긴 측정값(`period_shift`,
   plan과 해석기 모두 옮기지 않은 값으로 셌다: 틀린 숫자, `shift.over_unsupported`), 안쪽 질의의
   행만 나열하는 spec(`measures.none`). 되묻기(clarify)를 단 답할 수 있는 spec은 한때 거절했으나
   (`spec.clarify_answerable`) 되돌렸다: 되돌려 보내면 모델이 다시 쓴 spec이 형식에 맞지 않아 맞던 답을
   잃었다(2026-10-08, 3회 중 2회). plan은 answerable을 따르고 clarify는 읽지 않는다. 1단계만 거절하던 나머지는 plan이 자기 코드로 거절하거나 정의대로
   답한다(`test_refusals` `FORMERLY_REFUSED`).
7. **기간 기준의 전환(사용자 가시 변화)**: 1단계는 상대 날짜를 데이터 최신일 기준으로 풀고, 2단계는
   달력(오늘) 기준으로 푼다. 같은 질문의 답이 바뀐다. M1 전환 보고에는 데이터가 7/29까지인 상태에서
   "지난달"과 "최근 7일"을 물었을 때의 전과 후를 평가 케이스로 나란히 보이고, 사용자 변경 요약에 넣는다.
   2026-10-11 대화 개선에서 남아 있던 데이터 시계 사용을 제거했다. QuerySpec·SQL·SPARQL 모두
   질문의 기준일을 사용한다. 컴파일러가 데이터 부재로 확인한 NULL을 빈 값 재시도로 돌려
   날짜 오류나 실행 실패로 바꾸지 않으며, SQL의 의미 검토는 유지한다(`test_relative_days`).
8. **RelativePeriod 뒤의 최신일 측정**: 모델이 날짜를 보지 않게 되면(2.1) 최신일은 해석 **뒤에**
   그 질문이 읽는 테이블만 잰다. 1단계는 모델이 해석 전에 최신일을 보므로 질문자 범위 안의 테이블을
   잰다(p1-newest). 테이블 크기는 `TableKnowledge.partition_bytes`로 옮긴다(I15).

일정 추정: M0 1주, M1–M3 2주, M4–M5 1주(그림자 기간 포함). 모두 4주.

## 7. 비용과 위험

- 코드량: 계획·검사·명세 해석기가 늘고 옛 빌더가 준다. 설계 때 `query/compiler`가 약 2,900줄이었고
  (5c에서 지울 때 5,109줄), 새 경로는 비슷하거나 약간 늘 것으로 봤다. 명세 해석기는 테스트 코드로 약 1,000줄을 추정한다.
- 성능: 컴파일은 ms 단위다. 명세 해석기와 Hypothesis는 테스트에서만 돈다. CI 시간이 늘어나며,
  목표는 5분 이내다(생성 건수는 CI 1천 건, 야간 1만 건).
- 위험: 명세 해석기 자체가 틀릴 수 있다. 그래서 해석기는 정의표와 1:1로 대응하게 쓰고, 1단계의
  손 계산 재현(검토 재현 스크립트)을 해석기 테스트로 옮긴다. 컴파일러와 다르게 나오면 둘 다 의심한다.
- 위험: 옛 컴파일러가 우연히 맞던 경우를 새 경로가 다르게 풀 수 있다. 그래서 그림자 실행으로 먼저
  본다.
- 위험: `!=`의 NULL 포함은 지금 동작을 바꾼다. 그래서 M0에서 옛 컴파일러에 대해 차이 목록을 만들고,
  노트와 함께 한 번에 바꾼다.
- 위험: 절대 `Period`의 `quote` 필수는 모델 계약을 바꾼다. 그래서 M1 전에 평가 세트로 거절률을
  재고(N≥3), 프롬프트를 고친다.

## 8. 결정한 것과 남은 질문

결정(검토 반영):

1. 절대 `Period`는 허용하되 `quote`(질문 원문의 날짜 부분)가 필수다. 확인은 코드로 한다.
2. 오라클은 순수 Python 명세 해석기다(5.1).
3. explain을 기본 화면으로 보이고, review 단계도 explain을 읽는다(2.6).
4. carry-over 문턱은 합성 스냅샷으로 정하고, 가운데 구간은 "모름"으로 둔다. 비율은 저장하고 보인다(3).
5. 상대 기간은 달력으로 푼다. `as_of`는 달력 하나다(사용자 결정 2026-09-27): 데이터 시계 설정은
   두지 않는다(2.1).
6. 연도 없는 날짜는 `RelativePeriod(named)`이고 연도는 코드가 정한다(2.1).
7. I15 예산 기본값은 지난 30일 운영 질문의 스캔 분포 p99 × 2이고, 프로젝트 설정으로 바꾼다.
8. 주는 월요일에 시작하고, "최근 n일"(`last_n_days`)은 오늘을 빼고 T-n ~ T-1이다(사용자 결정,
   2026-09-27). 2.1의 정의표가 이것이다.

남은 질문: 없음.
