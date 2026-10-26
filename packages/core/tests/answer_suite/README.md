# 답 수준의 판별 DB 묶음

`d8ef1ae20`을 기준으로 추가한 오프라인 회귀 테스트다. 제품 코드는 변경하지 않는다.

## 검사하는 것

질문과 고정된 모델의 QuerySpec 응답을 실제 `core.query.answer.answer()`에 넣는다.
지표 선택, 임계값 해석, 나이 기준일 정규화, 계획 컴파일, SQL 실행, 최종 답변의 상태와
행까지 검사한다. 모델만 대역이며 SQL은 매번 작은 DuckDB에서 실행한다. 특히 잘못된
임계값이나 오늘 기준 나이를 반환하는 모델 응답을 넣어 코드가 올바르게 교정하는지도
확인한다.

정답은 제품 컴파일러나 기존 oracle의 interpreter로 만들지 않는다. 각 DB에 손으로
적은 기대 행과 독립적인 정답 SQL을 두고, 먼저 둘이 일치하는지 검사한다. 제품 SQL만
기존 `trino_duckdb.to_duckdb` 어댑터를 거친다.

각 오답 SQL은 다음 두 조건을 모두 만족해야 한다.

- 한 DB 이상에서는 정답과 같은 결과를 낸다. 단일 DB 실행 일치만으로는 통과할 오답이다.
- 다른 DB에서는 정답과 달라진다. 그 DB가 해당 오답을 구별하는 반례다.

실행되지 않는 오답 SQL은 반례를 잡은 것으로 세지 않고 테스트 오류로 처리한다.

## 첫 묶음

9개 질문, 23개 DB 구성, 17개 오답 대안이다. 각 사례의 `provenance`는 관련 회귀 테스트나
리뷰 맥락을 가리킨다. 모든 테이블과 행은 합성 데이터다.

| 사례 | 구별할 실수 |
| --- | --- |
| `defined_denominator` | 측정값 없는 행 포함, 분자 조건을 분모에도 적용 |
| `explicit_whole_population` | 명시적으로 요청한 전체 모집단을 임의로 축소 |
| `inclusive_threshold` | `>= 15`를 `> 15`로 변경, 모델의 0 임계값 유지 |
| `different_ratio_thresholds` | 분자·분모에 같은 임계값 적용, 조건 없는 분모로 변경 |
| `average_over_defined_rows` | NULL을 0으로 취급하거나 없는 평균을 0으로 표시 |
| `timestamp_half_open_window` | 시각 조건을 날짜로 확대, 제외할 상한 시각 포함 |
| `age_at_period_end` | 기간 말 대신 오늘 기준 나이 사용, 방문 수 대신 사람 수 계산 |
| `compare_unknown_and_empty` | 미상 값을 불일치로 취급, 자식 행 없는 그룹 누락 |
| `rates_count_and_difference` | 비율과 건수 슬롯 혼동, 양쪽 지표에 같은 분모 사용 |

나이와 임계값 사례에는 복수의 모델 응답을 사용한다. DB가 같으면 교정 전 읽기와 이미
올바른 읽기 모두 같은 답에 도달해야 한다. 비교기는 NULL과 0, 문자열 식별자와 숫자,
행 중복과 열 순서를 구분한다. 행 순서는 질문에서 정하지 않았으므로 bag으로 비교한다.
숫자만 상대·절대 오차 `1e-9`를 허용한다. 비율의 정답은 UI의 퍼센트 문자열이 아닌
답변 행의 수치다.

## 실행

저장소 루트, 설치된 프로젝트 가상환경에서 실행한다. 네트워크나 모델 서비스는 필요 없다.

```sh
.venv/bin/python -m pytest packages/core/tests/answer_suite -q
```

판별 행렬과 답 경로 실행 결과를 JSON으로 남기려면:

```sh
PYTHONPATH=packages/core/tests .venv/bin/python -m answer_suite.report \
  --out /tmp/answer-suite.json
```

보고서의 `caught_by`는 오답을 구별한 DB, `passes_on`은 오답도 통과한 DB다.
제품 답변 불일치, 살아남은 오답, 실행 오류가 있으면 명령은 성공하지 않는다.
pytest 묶음은 환경 변수나 opt-in marker 없이 기본 수집 대상이며, 별도 실행 결과를
CI gate로 사용해도 된다.

## 사례 추가

1. `cases.py`에 질문, 작은 카탈로그, 모델 응답(`Reading`)을 추가한다.
2. `World`마다 행과 정답을 직접 적고 그 DB가 필요한 이유를 남긴다.
3. 별도의 정답 SQL과 실행 가능한 오답 SQL을 적는다. 기대 행을 제품 코드의 출력으로
   갱신하거나, 정답과 오답 SQL을 제품 컴파일러로 생성하지 않는다.
4. 단순 DB에서 오답이 통과하고 다른 DB에서 실패하는지 보고서로 확인한다.
5. 제품 버그를 발견하면 정답을 약화하지 말고 반례와 실패를 담당자에게 전달한다.

이 묶음은 연구 논문의 무작위 DB 생성·distillation 구현이나 포괄적인 정확도 벤치마크가
아니다. 손으로 만든 리뷰 반례 집합이며, 실제 LLM의 언어 이해·선택 정확도, 후속 자연어
설명, 권한 경계, 모든 Athena 동작을 평가하지 않는다. 기존 compiler oracle 및 Athena
conformance 테스트와 함께 사용한다. AMBROSIA/PRACTIQ 유형별 정답 정리는 별도 후속 작업이다.
