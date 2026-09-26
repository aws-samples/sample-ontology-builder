# 평가 — 실행 정확도(EX)를 어떻게 재고 어떻게 읽는가

질문 세트의 각 질문을 사용자와 같은 경로(활성 지식, QuerySpec 엔진, 컴파일러, 방화벽, Athena)로 답하고,
정답 SQL의 결과와 행 multiset으로 비교한다. 열은 값으로 대응하고(코드 이름 열이 더 있어도 됨), 숫자는
6자리, 날짜는 형식을 맞춘다. 정답 SQL은 SELECT 한 문장이어야 한다.

## 정답 세트 (JSON Lines, 한 줄에 한 질문)

```json
{"id": "rev_by_country_jul", "question": "7월 국가별 매출", "gold_sql": "SELECT ...",
 "gold_by": "customer", "as_of": "2026-08-01", "tags": ["join"], "notes": "매출은 VAT 포함"}
```

| 필드 | 뜻 |
| --- | --- |
| `gold_sql` | 정답 SQL. 비어 있으면 목록에만 오르고 채점하지 않는다(`no_gold`). |
| `gold_by` | 정답을 쓴 쪽. 고객 데이터팀이면 `customer`. 시스템을 만든 쪽이 쓴 정답은 독립적이지 않다. |
| `as_of` | 질문을 묻는 날. "어제"가 정답과 같은 날을 뜻하게 한다. 없으면 오늘. |
| `notes` | 정답을 쓴 사람이 정한 해석(제외 규칙, 기준일 등). 채점에는 쓰지 않는다. |

고객에게 보낼 빈 정답 시트는 질문 목록에서 만든다.

```bash
uv run python scripts/knoria_ops.py gold-sheet questions.json --out gold.jsonl
```

고객 식별 정보(테이블명이 담긴 정답 SQL 포함)는 `docs/local/`에 두고 커밋하지 않는다.

## 실행과 보고

```bash
uv run python scripts/knoria_ops.py evaluate <project> gold.jsonl --out results.json
```

- **경로마다 따로:** QuerySpec(EX), Ontop, 모델이 직접 쓴 SQL을 각각 같은 질문에 돌려 채점한다.
- **연결(cascade):** 사용자에게 답하는 순서 그대로 — QuerySpec이 답하지 못하면 다음 경로. 지식에 없다고
  답한 질문(`not_answerable`)은 다음 경로로 가지 않는다.
- **연결을 경로별로 나눠서:** `cascade via queryspec / ontop / direct`의 답한 수와 맞힌 수. 컴파일러의
  정확도라고 말할 수 있는 것은 `queryspec` 줄뿐이다. 직접 SQL로 맞힌 답은 검증된 경로가 아니다.
- **정답을 쓴 쪽:** `Gold written by`. `customer`가 아닌 정답으로 잰 EX는 참고치로만 보고한다.

목표(EX 80%)를 달성했다고 말하려면 고객이 쓴 정답으로, QuerySpec 경로의 수치로 말한다.
