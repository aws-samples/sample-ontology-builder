"""Small public views of API responses; truncation and provenance remain explicit."""

import json
from typing import Any

from core.query.readings import display_text
from core.query.refusals import UNRESOLVED_EMPTY
from core.query.result_facts import column_extremes, value_counts
from mcp_contract.api import MAX_TOOL_BYTES, bounded, segment

MAX_ROWS = 200
MAX_CELL = 2000


def row_count_said(shown: int, total: object) -> str:
    """What a data result cut at its `shown` rows says of how many there are."""
    if isinstance(total, int) and total > shown:
        return (
            f"The result has {total:,} rows in all; only the first {shown:,} are shown. "
            f"Say {total:,} as the count, never {shown:,}."
        )
    return (
        f"The result has more than {shown:,} rows; the total was not counted. Never say "
        f"{shown:,} as the count: say more than {shown:,} (Korean: {shown:,}건 이상)."
    )


def metric_view(metric: dict[str, Any], table_label: str = "") -> dict[str, Any]:
    """A metric as listed. Its labels are what a reader is told; its ids are for calls."""
    column = metric.get("target_column") or "*"
    computes = f"{metric.get('aggregation', '')}({column})"
    if metric.get("divide_by"):
        computes += f" / {metric['divide_by']}"
    return {
        "id": metric["id"],
        "label": metric.get("label", metric["id"]),
        "description": str(metric.get("description", ""))[:1500],
        "synonyms": metric.get("synonyms", [])[:20],
        "table": metric.get("table", ""),
        "table_label": table_label,
        "computes": computes,
        "unverified": metric.get("unverified"),
        "definition_tool": "get_metric",
    }


# Figures a calculation planned side by side: named so an answer computing them apart
# asks every one, and names any it cannot (never answers some and drops the rest unsaid).
MAX_PLANNED = 12


def planned_figures(question: dict[str, Any]) -> list[str]:
    """The figures a calculation that was not answered had planned (its spec's measures'
    labels), when it planned two or more: the work an answer computing them apart owes."""
    answer = question.get("answer") or {}
    if question.get("status") == "answered" or answer.get("status") == "answered":
        return []
    measures = (answer.get("spec") or {}).get("measures") or []
    labels = [str(m.get("label") or "")[:200] for m in measures if isinstance(m, dict)]
    labels = [label for label in labels if label]
    return labels[:MAX_PLANNED] if len(labels) >= 2 else []


def figures_not_computed(question: dict[str, Any]) -> list[str]:
    """The figures an answer says it could not compute (note across.figures_unmet)."""
    notes = (question.get("answer") or {}).get("notes") or []
    return [
        str((n.get("params") or {}).get("figures", ""))[:400]
        for n in notes
        if isinstance(n, dict) and n.get("code") == "across.figures_unmet"
    ][:MAX_PLANNED]


def services_not_read(question: dict[str, Any]) -> list[str]:
    """The services an answer did not read for a person who named none, its calculation
    having picked one of several holding the concept (note service.assumed)."""
    notes = (question.get("answer") or {}).get("notes") or []
    return [
        str((n.get("params") or {}).get("others", ""))[:400]
        for n in notes
        if isinstance(n, dict) and n.get("code") == "service.assumed"
    ][:MAX_PLANNED]


def _unconfirmed_part(answer: dict[str, Any]) -> bool:
    """A saved conflict belongs to a particular executed statement, not to a question ID."""
    engine, sql = answer.get("engine", "queryspec"), answer.get("sql")
    history = answer.get("fallthrough")
    if not isinstance(history, list) or not isinstance(sql, str) or not sql.strip():
        return False
    return (
        isinstance(engine, str)
        and bool(engine)
        and any(
            isinstance(note, dict)
            and note.get("kind") == "doubted"
            and note.get("code") == "part.unconfirmed"
            and note.get("engine") == engine
            and isinstance(previous := note.get("sql"), str)
            and previous.strip() == sql.strip()
            for note in history
        )
    )


def answer_view(
    project_id: str,
    question: dict[str, Any],
    *,
    offset: int = 0,
    limit: int = MAX_ROWS,
    chat: bool = False,
) -> dict[str, Any]:
    answer = question.get("answer") or {}
    found: dict[str, Any] = {
        "project_id": project_id,
        "question_id": question["id"],
        "conversation_id": question.get("conversation_id", ""),
        "status": question["status"],
        "message": str(answer.get("message") or question.get("error", ""))[:8000],
        "uri": f"knoria://projects/{segment(project_id)}/questions/{segment(question['id'])}",
    }
    # The complete question is that resource (data.TEMPLATES), for display or programs.
    found["detail_resource"] = found["uri"]
    if question.get("withheld"):
        # The API rechecks current scope. A stale answer must not survive in MCP either.
        found["withheld"] = question["withheld"]
        found["message"] = ""
        found["next_action"] = (
            "This answer is withheld under current permissions. Do not reuse its earlier contents."
        )
        return bounded(found)
    if question["status"] in {"answered", "cancelled"} and _unconfirmed_part(answer):
        # Neither a later page nor a new turn may turn a disputed result into evidence.
        # Preserve cancellation and job state without copying text or a link to the rows.
        held = {
            key: found[key] for key in ("project_id", "question_id", "conversation_id", "status")
        }
        held["message"] = ""
        if question.get("cancel_requested"):
            held["cancel_requested"] = True
        elif question["status"] == "answered":
            held.update(status="unverified", unconfirmed=True)
        return bounded(held)
    if (
        question["status"] == "answered"
        and not question.get("cancel_requested")
        and not answer.get("rows")
        and answer.get("refusal") is None
        and isinstance(answer.get("fallthrough"), list)
    ):
        # Old diagnostics may be partial or contain fields a newer writer added.
        # Only string review metadata is needed, never the whole legacy model.
        reviews = [
            {
                key: value if isinstance(value := item.get(key), str) else ""
                for key in ("engine", "kind", "sql", "reason", "difference", "stated", "column")
            }
            for item in answer["fallthrough"]
            if isinstance(item, dict) and item.get("kind") == "doubted"
        ]
        engine, sql = answer.get("engine", "queryspec"), answer.get("sql", "")
        if reviews and isinstance(engine, str) and isinstance(sql, str):
            # Keep ordinary MCP reads independent of the query execution module.
            from core.query.answer import Answer, unresolved_empty_answer

            status = answer.get("status")
            candidate = Answer.model_validate(
                {
                    "question": "",
                    "status": status if isinstance(status, str) else question["status"],
                    "knowledge_version": 0,
                    "engine": engine,
                    "sql": sql,
                    "fallthrough": reviews,
                }
            )
            checked = unresolved_empty_answer(candidate)
            if checked is not candidate:
                answer = {
                    **answer,
                    "status": checked.status,
                    "message": checked.message,
                    "refusal": checked.refusal.model_dump() if checked.refusal else None,
                    "total_rows": None,
                }
                question = {**question, "status": checked.status, "answer": answer}
                found.update(status=checked.status, message=checked.message[:8000])
    if question["status"] == "running":
        found["next_action"] = "Call get_question with this question_id; do not submit it again."
        # What its calculation is about to compute, for the host to say while it runs.
        if isinstance(question.get("planned"), dict):
            found["planned"] = question["planned"]
        preview = question.get("calculation_preview")
        if isinstance(preview, dict) and not question.get("cancel_requested"):
            # The public Question scope filter alone supplies this certificate.
            # It does not turn a running worker into a completed tool result.
            found["calculation_ready"] = {
                "id": preview["id"],
                "revision": preview["revision"],
                "ready_at": preview["created_at"],
                "expires_at": preview["expires_at"],
            }
            found["next_action"] = (
                "The checked calculation can be previewed, but the question is still running. "
                "Continue get_question until it ends; evidence and final spend are not complete."
            )
    for key in ("stage", "step", "finished_at", "knowledge_added", "cancel_requested"):
        if question.get(key) is not None:
            found[key] = question[key]
    if question.get("parts"):
        found["parts"] = question["parts"]
        found["next_action"] = "Call get_question for each part ID."
    # A split's requested scope comes only from this child's scoped API read.
    # Never recover a removed question from the parent plan or a saved answer.
    if (
        chat
        and question.get("parent_id")
        and not question.get("projection_scope")
        and not question.get("cancel_requested")
        and question["status"] not in {"running", "cancelled"}
        and isinstance(words := question.get("question"), str)
        and words.strip()
    ):
        found["part_question"] = words[:2000]
        if len(words) > 2000:
            found["part_question_truncated"] = True
        # A diagnostic plan on a fallback answer need not describe the SQL it ran.
        if question["status"] == "answered":
            tables = [
                row["label"]
                for row in (answer.get("read") or {}).get("tables") or []
                if isinstance(row, dict) and isinstance(row.get("label"), str) and row["label"]
            ]
            if tables:
                found["tables_read"] = [label[:100] for label in tables[:8]]
                if len(tables) > 8 or any(len(label) > 100 for label in tables):
                    found["tables_read_truncated"] = True
    if not answer:
        return bounded(found)
    notes = answer.get("notes") or []
    data_cut = any(
        isinstance(note, dict) and str(note.get("code", "")).startswith("answer.truncated")
        for note in notes
    ) or bool(answer.get("truncated"))
    original = answer.get("rows") or []
    columns = answer.get("columns") or []
    # Rows cut at those shown: how many there are, counted (core Answer.total_rows), else
    # unknown and more than shown. Said in so many words beside them: their number shown
    # is never the count (not "1,000건입니다" of 14,181).
    counted = answer.get("total_rows") if data_cut else None
    if data_cut:
        found["row_count"] = row_count_said(len(original), counted)
    # A share's column shown as a percentage, as the screen shows it (core readings): the
    # words written from this view say 39.49%, never 0.3949; the data keeps the value.
    readings = answer.get("column_readings") or []
    shares = {i for i, r in enumerate(readings) if r == "percent"}
    dollars = frozenset(i for i, r in enumerate(readings) if r == "usd")
    rows: list[list[str | None]] = []
    clipped = len(columns) > 40
    budget = 32_000
    for row in original[offset : offset + limit]:
        cells = [
            None
            if value is None
            else display_text(str(value), readings[i] if i < len(readings) else "")[:MAX_CELL]
            for i, value in enumerate(row[:40])
        ]
        clipped |= len(row) > 40 or any(
            value is not None and len(str(value)) > MAX_CELL for value in row[:40]
        )
        size = len(json.dumps(cells, ensure_ascii=False).encode())
        if size > budget:
            if not rows:
                # Even a single wide row is readable as an explicitly clipped preview.
                cells = [None if value is None else value[:160] for value in cells]
                rows.append(cells)
                clipped = True
            break
        rows.append(cells)
        budget -= size
    next_offset = offset + len(rows) if offset + len(rows) < len(original) else None
    counts = [] if data_cut else value_counts(columns, original)
    found.update(
        engine=answer.get("engine", ""),
        model_id=answer.get("model_id", ""),
        knowledge_version=answer.get("knowledge_version"),
        columns=[str(c)[:200] for c in columns[:40]],
        column_types=(answer.get("column_types") or [])[:40],
        column_readings=readings[:40],
        rows=rows,
        # Each numeric column's highest and lowest over every row, and how many rows each
        # value of a short column has, computed here: what a reply says of them is this,
        # never read off the rows by a model (2026-12-03: 81 rows held, the wrong trader
        # called highest). None when the rows are cut: they are unknown here.
        column_extremes=None if data_cut else column_extremes(columns, original, shares, dollars),
        **({"value_counts": counts} if counts else {}),
        row_offset=offset,
        rows_available=len(original),
        total_rows=counted if data_cut else len(original),
        next_offset=next_offset,
        truncated=data_cut or clipped or offset > 0 or next_offset is not None,
        data_truncated=data_cut,
        preview_clipped=clipped,
        sql=str(answer.get("sql", ""))[:16_000],
        sql_truncated=len(str(answer.get("sql", ""))) > 16_000,
        notes=notes[:30],
        notes_truncated=len(notes) > 30,
        reason=str(answer.get("reason_shown", ""))[:4000],
        # Each passage in the words it was made in: its texts in other languages are for
        # screens (core.documents.evidence), not an agent's reading.
        evidence=[
            {k: v for k, v in e.items() if k != "texts"} if isinstance(e, dict) else e
            for e in (answer.get("evidence") or [])[:20]
        ],
        evidence_truncated=len(answer.get("evidence") or []) > 20,
        elapsed_ms=answer.get("elapsed_ms", {}),
        billed_bytes=answer.get("billed_bytes", 0),
        # Already scope-filtered by the API. Keep the requested period and its data
        # availability explicit so an agent cannot mistake an older date for yesterday.
        period=(answer.get("spec") or {}).get("period")
        if answer.get("engine", "queryspec") == "queryspec"
        else None,
        # A fallback answer can retain the unsuccessful QuerySpec for diagnostics.
        # Its period is not the period of the SQL that actually produced these rows.
        partitions_read=((answer.get("read") or {}).get("periods") or [])[:20],
        data_coverage=[
            n
            for n in notes
            if isinstance(n, dict) and n.get("code") in {"period.no_data", "period.covered_until"}
        ],
    )
    if answer.get("clarification"):
        clarification = answer["clarification"]
        found["clarification"] = {
            "term": clarification.get("term", ""),
            "question": clarification.get("question", ""),
            "kind": clarification.get("kind", ""),
            "options": [
                {
                    "option": i,
                    "label": option.get("label", ""),
                    "meaning": option.get("meaning", ""),
                }
                for i, option in enumerate(clarification.get("options", []))
            ],
        }
        if clarification.get("outside"):
            # A question back of rows outside a default, as the code knows it
            # (core outside_default): the host settles it by the turn's other parts.
            found["clarification"]["outside"] = clarification["outside"]
    if answer.get("parts") and not found.get("parts"):
        found["part_questions"] = answer["parts"]
    if planned := planned_figures(question):
        found["planned_figures"] = planned
        found["next_action"] = (
            "This calculation planned these figures together and was not answered. If you "
            "ask for them separately, ask for every one; name any you cannot compute as "
            "not computed in your answer."
        )
    if missing := figures_not_computed(question):
        found["figures_not_computed"] = missing
    if unread := services_not_read(question):
        found["services_not_read"] = unread
        found["next_action"] = (
            "The person named no service, and this calculation read one of several services "
            "holding the same thing. Ask the same calculation for each service listed here "
            "and answer them side by side, or ask the person which service they mean."
        )
    if question["status"] == "needs_clarification" and isinstance(
        answer.get("scope_selection"), dict
    ):
        # The scoped API owns this form and its exact saved indices. Never infer or
        # shorten it from prose: each selected index must name the original query.
        found["scope_selection"] = answer["scope_selection"]
        found["next_action"] = (
            "Ask the person which listed query scopes to include, up to max_selected. "
            "Only after their explicit choice, call reply with "
            "scope_selection_id=scope_selection.id and selected_parts containing the "
            "chosen returned indices. Do not choose for them, resubmit ask, or include "
            "option/text; leave remember false."
        )
    refusal = answer.get("refusal")
    if isinstance(refusal, dict) and refusal.get("code") == UNRESOLVED_EMPTY:
        found["refusal"] = answer["refusal"]
        # The SQL returned no rows; the requested population's count is not known.
        found["total_rows"] = None
        found["row_count"] = (
            "The SQL returned no rows, but its match to the question is unresolved. "
            "This is not a confirmed zero or proof that no matching records exist."
        )
        found["next_action"] = (
            "Explain that the query could not confirm the requested result. "
            "Do not claim that the requested records do not exist or that their count is zero."
        )
    population = (answer.get("read") or {}).get("population")
    if (
        isinstance(population, dict)
        and population.get("kind") == "related_records_only"
        and question["status"] == "answered"
    ):
        found["population"] = population
        found["containing_record_total"] = None
        found["population_notice"] = (
            "This query starts from related records. Containing records without a related "
            "record are not included; their existence and total are not established by this query."
        )
        if not original:
            found["row_count"] = (
                "No matching related records were found. This is not evidence that matching "
                "containing records do not exist."
            )
        found.setdefault(
            "next_action",
            "State the related-record scope explicitly. If the person requested containing "
            "records, a query preserving those records is still needed. Do not turn missing "
            "related records into a claim that the containing records are absent.",
        )
    # A large evidence object must not make an otherwise useful answer disappear.
    if len(json.dumps(found, ensure_ascii=False).encode()) > MAX_TOOL_BYTES:
        found["evidence"] = []
        found["notes"] = []
        found["evidence_omitted"] = True
        found["notes_truncated"] = bool(notes)
    return bounded(found)
