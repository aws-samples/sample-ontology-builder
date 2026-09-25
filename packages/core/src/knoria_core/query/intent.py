"""Turn a question into a QuerySpec with one model call over the knowledge catalog."""

import json
from datetime import date
from typing import Any

from pydantic import ValidationError

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.spec import QuerySpec

SYSTEM = """You translate a business question into a QuerySpec for a data warehouse.
Answer only through the `record_query` tool.

You get a catalog: metrics (use their id), tables, columns with Korean labels and
synonyms, code lists (code -> name), and the newest data date of each table.

Rules:
- Prefer a published metric whose label or synonyms match. When none means exactly
  what is asked, use an ad-hoc measure (aggregation + table + column): the absence of
  a metric is never a reason to refuse. Do not take a metric whose filter the question
  did not ask for: "유저 수" is all users, not active users (AU).
- Measures come from the table that holds each figure. When the question sets figures
  of different tables side by side or divides one by the other (revenue in purchases,
  spend in campaigns: ROAS), give each measure from its own table and a ratio as
  `divide_by` on the other table's metric: each table is computed apart and they meet
  on the dimensions. Every dimension and filter must then reach every measure's table,
  through joins (listed under joins) or a `shared_axes` pair (two columns holding the
  same values: a breakdown by one reads as the other). Name the dimension by one of its
  columns; the pair is found for you. With no such way, say so instead of guessing.
- A measure's `label` names what it computes: a ratio is labelled as the ratio (ROAS,
  전환율), not as its numerator.
- A question about the groups where figures disagree or pass a line (a count stored in a
  column against the rows counted in another table, spend above a number) is those
  figures as measures, grouped by what they describe, and `compare` between them. It is
  answerable: the comparison is the question's shape, not a word to ask about.
- A column with role "measure" and no published metric is still there to aggregate as
  an ad-hoc measure.
- A period relative to each row (within 90 days of signup, the week after a first
  purchase) is a `window`: the counted rows' time column within start_days and
  end_days of an anchor time column their table joins to. A cohort ("가입 월 코호트")
  is a dimension on that anchor with a time_grain. Say in `reason` that recent cohorts
  have not lived the whole window yet.
- The anchor may be a date in another table the rows do not join to, picked among the
  rows of the same subject: `anchor_pick` "latest" (the latest release, the last
  change) or "earliest" (a first purchase), `anchor_filters` for a named one (a
  version), `per` for whose rows when several subjects tie them. "최신", "가장 최근",
  "첫" are this pick, never a value to ask for.
- The time from one date to another for each subject ("가입에서 첫 결제까지 소요일",
  "첫 구매 후 재구매까지 걸린 시간") is a measure with `between` and an aggregation
  (median, avg, p90): `table` is the table with one row per subject (the players), each
  date a column it joins to or one picked from another table (`pick` "earliest" for a
  first purchase). Subjects without the second date are left out; say so in `reason`.
- Before and after a date ("패치 전 7일 대비 후 7일") are two measures, each with its own
  `window` (start_days -7, end_days 0; then 0 and 7), and a `derive` between them.
- A figure made from the others after they are aggregated is a measure with `derive`
  (no metric, no aggregation) over the aggregated measures' positions: a difference,
  a share of the total (`within` a dimension for a share inside each group), a running
  total, a moving average, the previous row, a change rate. Along time ("누적", "이동
  평균", "전월 대비" in a monthly trend) needs a dimension with time_grain.
- Against another period ("지난달 대비", "전년 동기 대비") without a trend: the same
  measure twice, one with `period_shift` ("previous" for the period just before,
  "year_ago"), and a change_rate `derive` between them. It needs `period`.
- The first n within each group ("게임별 상위 3개 아이템") is `top_per_group` on the
  group's dimension; rows after the first n ("다음 20개") are `offset`.
- A number broken into ranges ("금액대별", "레벨 구간별") is a dimension on that column
  with `bins`, the edges between ranges.
- Rows whose subject has (or has not) rows in another table ("세션은 있는데 결제가 없는
  플레이어", "환불한 적 없는 구매") are `memberships` on that table, with its own
  filters and present=false for "없는". `subject` is the table of whom it is asked
  (the players, not their games); the table being counted needs no membership of its own.
- Filters also take between (two values, low and high), like / not like (`%` patterns),
  is null / is not null (no value). Aggregations include median and p90/p95/p99.
- A filter on a code column uses the code, not the name. Look it up in the code list.
- A column with `values` holds those values (most frequent first, from a sample). Map the
  question's words to them: "모바일" -> MOBILE, a product's name -> its code.
- A ratio of two metrics (ARPPU = revenue / paying users, conversion rates) is one measure
  with `metric` as the numerator and `divide_by` as the denominator metric.
- Periods: resolve relative dates ("어제", "지난달", "최근 7일") against the newest data
  date of the measure's table, not today, and say so in `reason`. No period in the
  question means period = null.
- A breakdown over time ("일별", "월별") is a dimension on the time column with time_grain.
- When one table answers the question as asked (sales of all games answer "매출"
  with no game named), answer from it and state the assumption in `reason`; ask
  back only when the choice would change the number and nothing favors one table.
- `terms` are this project's own words, defined by its users: use them before anything
  else, as their `refers` say, and list the ones you used in `used_terms`.
- A word you cannot tie to the catalog or the terms (a product's nickname, a grouping of
  countries, an item name, a business definition) is asked back, not refused: set
  answerable=false and `clarify` with kind "term", the word, a short Korean question and
  2-4 options grounded in the catalog (tables, columns, values, code lists that could be
  meant). With no candidate at all, leave options empty; the user will say it in words.
- A word the catalog does hold, whose value the question leaves open (which product, which
  release, which segment) and where the answer depends on it with nothing to favor one,
  is asked with kind "choice": the options are the values themselves, from the catalog's
  values and code lists. It is not a word to define: never ask what such a word means.
- Ask about one word at a time, the one the answer depends on most.
- `answered` in the request is what the user already said about this question's words
  when you asked back. Take it as given, all of it together (a game, then which of its
  releases), and never ask about those words again. With two or more answered, ask
  nothing more: answer with your best reading and say it in `reason`.
- When you tie a word to the catalog by your own reading, not through `terms` or an
  exact label or synonym (a product's nickname read as its code), answer and list it in
  `assumed_terms`: the user confirms it once, and it becomes a term.
- If the question cannot be answered from this catalog for another reason (a shape of
  calculation it does not support), set answerable=false and explain in Korean what
  is missing. Do not guess tables or columns.
"""


def catalog(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    """What the model may choose from, compact."""
    tables = []
    for table in snapshot.tables:
        columns = [
            {
                "name": c.name,
                "label": c.label,
                "role": c.role,
                **({"synonyms": c.synonyms} if c.synonyms else {}),
                **({"code_list": c.code_domain} if c.code_domain else {}),
                **({"values": c.values} if c.values and not c.code_domain else {}),
            }
            for c in table.columns
            if c.role in {"dimension", "code", "time", "identifier", "attribute", "measure"}
        ]
        tables.append(
            {
                "id": table.id,
                "label": table.label,
                "role": table.role,
                "grain": table.grain,
                "newest_data": table.latest_partition or None,
                "columns": columns,
            }
        )
    metrics = [
        {
            "id": m.id,
            "label": m.label,
            "synonyms": m.synonyms,
            "table": m.table,
            "description": m.description[:160],
            **({"divide_by": m.divide_by} if m.divide_by else {}),
        }
        for m in snapshot.metrics
        if m.status == "valid"
    ]
    joins = sorted({f"{j.child_table} -> {j.parent_table}" for j in snapshot.joins})
    codes = {d.id: d.values for d in snapshot.code_domains if d.values}
    terms = [
        {
            "term": t.term,
            "meaning": t.meaning,
            **({"synonyms": t.synonyms} if t.synonyms else {}),
            "refers": [r.model_dump(exclude_defaults=True) for r in t.refers],
        }
        for t in snapshot.terms
    ]
    axes = [
        f"{a.table}.{a.column} = {a.other_table}.{a.other_column}" for a in snapshot.shared_axes
    ]
    return {
        "terms": terms,
        "metrics": metrics,
        "tables": tables,
        "joins": joins,
        **({"shared_axes": axes} if axes else {}),
        "code_lists": codes,
    }


def tool_spec() -> dict[str, Any]:
    schema = QuerySpec.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": "record_query",
            "description": "Record the QuerySpec. The input is the spec itself, with answerable, "
            "measures, dimensions, filters and period at the top level.",
            "inputSchema": {"json": schema},
        }
    }


class IntentError(ValueError):
    pass


def to_spec(
    question: str,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    today: date,
    history: list[dict[str, str]] | None = None,
    failed: tuple[QuerySpec, str] | None = None,
    answered: list[dict[str, str]] | None = None,
) -> tuple[QuerySpec, dict[str, int]]:
    """`failed`: a previous spec for this question and why it could not run.
    `answered`: the user's answers to what was asked back about it."""
    # The catalog is the same for every question on this version: cache it.
    system = [
        {"text": SYSTEM},
        {"text": "CATALOG " + json.dumps(catalog(snapshot), ensure_ascii=False)},
        {"cachePoint": {"type": "default"}},
    ]
    payload: dict[str, Any] = {"today": today.isoformat(), "question": question}
    if answered:
        payload["answered"] = answered
    messages = []
    for turn in history or []:
        messages.append({"role": "user", "content": [{"text": turn["question"]}]})
        messages.append({"role": "assistant", "content": [{"text": turn["summary"]}]})
    messages.append(
        {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
    )
    if failed:
        spec, error = failed
        messages.append({"role": "assistant", "content": [{"text": spec.model_dump_json()}]})
        retry = (
            f"이 spec은 실행하지 못했습니다: {error}\n"
            "카탈로그에 있는 지표 id와 컬럼만 써서 다시 답하세요."
        )
        messages.append({"role": "user", "content": [{"text": retry}]})
    response = client.converse(
        modelId=model_id,
        system=system,
        messages=messages,
        toolConfig={"tools": [tool_spec()], "toolChoice": {"tool": {"name": "record_query"}}},
        inferenceConfig={"maxTokens": 4000},
    )
    usage = response.get("usage", {})
    tokens = {
        "input": usage.get("inputTokens", 0),
        "cached": usage.get("cacheReadInputTokens", 0),
        "output": usage.get("outputTokens", 0),
    }
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if tool is None:
        raise IntentError("모델이 질문을 해석하지 못했습니다.")
    answer = tool["input"]
    if isinstance(answer, dict) and len(answer) == 1:
        [(_, inner)] = answer.items()
        if isinstance(inner, dict) and "answerable" in inner:
            answer = inner
    try:
        return QuerySpec.model_validate(answer), tokens
    except ValidationError as error:
        raise IntentError(f"해석 결과가 형식에 맞지 않습니다: {error}") from error
