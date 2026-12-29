"""What a person is told while an agent turn works, and which data results it may see early.

Steps follow the host's own events (AgentTurn.advance and the loop's review stages), never
the model's words: no model call is added and no prompt changes. A step's sentence is a
fixed template in the turn's language, filled only with labels the person can already see
elsewhere on the screen (a metric's or table's label from the catalog, a document's name)
and counts. An id never fills one: a label that is only an id is dropped.

Narration lines accumulate beside the steps (`narrate_agent`, `narrate_plan`,
`narrate_data`): the agent's own sentence before a tool call (the text its response already
carried, checked as an answer's words are for internal names), what a data question is about
to compute as its SQL starts (its metric and table, its period, a default filter), and what
its result decided once it returns (its rows; the rest too when its plan was not seen),
said by templates.

A data question's result is shown before the final answer once nothing left in the turn
can change it (`settled`); the stream reads its rows through the public question filter
(docs/engineering/agents.md).
"""

import re
from datetime import UTC, datetime
from typing import Any

from application.questions import agent_activities
from application.questions.agent_models import (
    AgentTurn,
    CalculationReady,
    CurrentPlan,
    NarrationLine,
    Phase,
    ReadyPart,
    StepCode,
    ToolCall,
    TurnStep,
)
from application.questions.agent_words import (
    IDENTIFIER,
    leaks,
    names_read,
    tool_results,
    versions_read,
)

# The steps a turn keeps for its history ("과정 보기"): the most recent.
MAX_STEPS = 64
# A label as long as a step's sentence may carry it.
MAX_WORD = 80

# Each step's sentence: (with its words, without). A sentence with words is used only when
# every slot it names is filled.
TEMPLATES: dict[StepCode, dict[str, tuple[tuple[str, str], ...]]] = {
    "retrying_model": {
        "ko": (("", "AI 연결을 다시 시도하고 있습니다"),),
        "en": (("", "Retrying the connection to the AI service"),),
        "ja": (("", "AIサービスへの接続を再試行しています"),),
    },
    "preparing_knowledge": {
        "ko": (("", "접근 가능한 프로젝트 지식과 정의를 준비하고 있습니다"),),
        "en": (("", "Preparing the project knowledge and definitions you can access"),),
        "ja": (("", "アクセス可能なプロジェクトの知識と定義を準備しています"),),
    },
    "searching_schema": {
        "ko": (("", "질문에 필요한 데이터와 연결 관계를 찾고 있습니다"),),
        "en": (("", "Finding the data and relationships needed for the question"),),
        "ja": (("", "質問に必要なデータと関連を探しています"),),
    },
    "interpreting_question": {
        "ko": (("", "찾은 지식으로 지표와 계산 조건을 확인하고 있습니다"),),
        "en": (("", "Interpreting the measures and conditions using the project knowledge"),),
        "ja": (("", "プロジェクトの知識から指標と計算条件を確認しています"),),
    },
    "checking_data_dates": {
        "ko": (("", "계산에 필요한 데이터의 기준 날짜를 확인하고 있습니다"),),
        "en": (("", "Checking the data dates needed for the calculation"),),
        "ja": (("", "計算に必要なデータの基準日を確認しています"),),
    },
    "running_query": {
        "ko": (("", "확인한 조건으로 데이터를 계산하고 있습니다"),),
        "en": (("", "Calculating the data with the checked conditions"),),
        "ja": (("", "確認した条件でデータを計算しています"),),
    },
    "verifying_result": {
        "ko": (("", "계산 결과가 질문의 의미와 맞는지 검토하고 있습니다"),),
        "en": (("", "Verifying that the calculation answers the question"),),
        "ja": (("", "計算結果が質問の意味に合っているか確認しています"),),
    },
    "finding_evidence": {
        "ko": (("", "계산 결과와 함께 보여 드릴 문서 근거를 확인하고 있습니다"),),
        "en": (("", "Checking the document evidence to show with the calculation"),),
        "ja": (("", "計算結果と一緒に示す文書の根拠を確認しています"),),
    },
    "understanding": {
        "ko": (("", "질문을 이해하고 있습니다"),),
        "en": (("", "Understanding the question"),),
        "ja": (("", "質問を理解しています"),),
    },
    "checking_definition": {
        "ko": (
            ("metric", "'{metric}' 정의를 확인하고 있습니다"),
            ("table", "'{table}' 정보를 확인하고 있습니다"),
            ("", "프로젝트 정의를 확인하고 있습니다"),
        ),
        "en": (
            ("metric", "Checking the definition of '{metric}'"),
            ("table", "Checking '{table}'"),
            ("", "Checking the project definitions"),
        ),
        "ja": (
            ("metric", "「{metric}」の定義を確認しています"),
            ("table", "「{table}」の情報を確認しています"),
            ("", "プロジェクトの定義を確認しています"),
        ),
    },
    "choosing_service": {
        "ko": (("", "어느 서비스나 항목인지 고를 선택지를 준비하고 있습니다"),),
        "en": (("", "Preparing a choice of service or item"),),
        "ja": (("", "どのサービス・項目かを選ぶ選択肢を用意しています"),),
    },
    "reading_documents": {
        "ko": (("document", "'{document}' 자료를 읽고 있습니다"), ("", "자료를 읽고 있습니다")),
        "en": (("document", "Reading '{document}'"), ("", "Reading documents")),
        "ja": (("document", "「{document}」を読んでいます"), ("", "資料を読んでいます")),
    },
    "reading_data": {
        "ko": (
            ("total", "데이터를 조회하고 있습니다 ({total}개 중 {done}개 완료)"),
            ("", "데이터를 조회하고 있습니다"),
        ),
        "en": (
            ("total", "Reading data ({done} of {total} parts done)"),
            ("", "Reading data"),
        ),
        "ja": (
            ("total", "データを照会しています({total}件中{done}件完了)"),
            ("", "データを照会しています"),
        ),
    },
    "waiting_for_data": {
        "ko": (("", "앞선 데이터 질문이 끝나기를 기다리고 있습니다"),),
        "en": (("", "Waiting for an earlier data question to finish"),),
        "ja": (("", "前のデータ質問が終わるのを待っています"),),
    },
    "reviewing_results": {
        "ko": (("", "확인한 내용을 살펴보고 있습니다"),),
        "en": (("", "Reviewing what was found"),),
        "ja": (("", "確認した内容を見ています"),),
    },
    "composing": {
        "ko": (("", "답변을 작성하고 있습니다"),),
        "en": (("", "Writing the answer"),),
        "ja": (("", "回答を作成しています"),),
    },
    "checking_answer": {
        "ko": (("", "답변이 질문의 모든 부분을 다루는지 확인하고 있습니다"),),
        "en": (("", "Checking that the answer covers every part of the question"),),
        "ja": (("", "回答が質問のすべての部分に答えているか確認しています"),),
    },
    "coverage_repair": {
        "ko": (("", "빠진 부분을 보완하고 있습니다"),),
        "en": (("", "Completing the parts still missing"),),
        "ja": (("", "足りない部分を補っています"),),
    },
}

# The narration a turn keeps (the most recent), and how long the agent's own sentence may be.
MAX_NARRATION = 64
MAX_SAID = 400
# What a data result's facts are said as, by kind: (with its words, without) as TEMPLATES.
NARRATION: dict[str, dict[str, tuple[tuple[str, str], ...]]] = {
    "metric": {
        "ko": (
            ("table", "'{metric}'을(를) '{table}'의 수치로 계산했습니다"),
            ("", "'{metric}'을(를) 계산했습니다"),
        ),
        "en": (("table", "Computed '{metric}' from '{table}'"), ("", "Computed '{metric}'")),
        "ja": (
            ("table", "「{metric}」を「{table}」の数値で計算しました"),
            ("", "「{metric}」を計算しました"),
        ),
    },
    "period": {
        "ko": (
            ("start", "기간은 {start}~{end}로 읽었습니다"),
            ("latest", "기간이 없어 최신 데이터({latest}) 기준으로 계산했습니다"),
            ("", "기간이 없어 전체 기간으로 계산했습니다"),
        ),
        "en": (
            ("start", "Read the period {start} to {end}"),
            ("latest", "No period was given, so the latest data ({latest}) was used"),
            ("", "No period was given, so the whole period was computed"),
        ),
        "ja": (
            ("start", "期間は{start}〜{end}で読みました"),
            ("latest", "期間の指定がないため最新データ({latest})で計算しました"),
            ("", "期間の指定がないため全期間で計算しました"),
        ),
    },
    "default_filter": {
        "ko": (("term", "기본 필터 '{term}'을(를) 적용했습니다"),),
        "en": (("term", "Applied the default filter '{term}'"),),
        "ja": (("term", "既定のフィルター「{term}」を適用しました"),),
    },
    "rows": {
        "ko": (("rows", "결과 {rows}행을 받았습니다"), ("", "수치를 받았습니다")),
        "en": (("rows", "Received {rows} result rows"), ("", "Received the figure")),
        "ja": (("rows", "結果{rows}行を受け取りました"), ("", "数値を受け取りました")),
    },
    # Said as a data question's SQL starts (narrate_plan): what it is about to compute.
    "plan": {
        "ko": (
            ("table start", "'{metric}'을(를) '{table}'에서 {start}~{end} 기간으로 계산하겠습니다"),
            (
                "table latest",
                "'{metric}'을(를) '{table}'에서 최신 데이터({latest}) 기준으로 계산하겠습니다",
            ),
            ("table whole", "'{metric}'을(를) '{table}'에서 전체 기간으로 계산하겠습니다"),
            ("table", "'{metric}'을(를) '{table}'에서 계산하겠습니다"),
            ("start", "'{metric}'을(를) {start}~{end} 기간으로 계산하겠습니다"),
            ("latest", "'{metric}'을(를) 최신 데이터({latest}) 기준으로 계산하겠습니다"),
            ("whole", "'{metric}'을(를) 전체 기간으로 계산하겠습니다"),
            ("", "'{metric}'을(를) 계산하겠습니다"),
        ),
        "en": (
            ("table start", "Computing '{metric}' from '{table}' for {start} to {end}"),
            ("table latest", "Computing '{metric}' from '{table}' on the latest data ({latest})"),
            ("table whole", "Computing '{metric}' from '{table}' over the whole period"),
            ("table", "Computing '{metric}' from '{table}'"),
            ("start", "Computing '{metric}' for {start} to {end}"),
            ("latest", "Computing '{metric}' on the latest data ({latest})"),
            ("whole", "Computing '{metric}' over the whole period"),
            ("", "Computing '{metric}'"),
        ),
        "ja": (
            ("table start", "「{metric}」を「{table}」から{start}〜{end}の期間で計算します"),
            ("table latest", "「{metric}」を「{table}」から最新データ({latest})で計算します"),
            ("table whole", "「{metric}」を「{table}」から全期間で計算します"),
            ("table", "「{metric}」を「{table}」から計算します"),
            ("start", "「{metric}」を{start}〜{end}の期間で計算します"),
            ("latest", "「{metric}」を最新データ({latest})で計算します"),
            ("whole", "「{metric}」を全期間で計算します"),
            ("", "「{metric}」を計算します"),
        ),
    },
    "plan_period": {
        "ko": (
            ("start", "{start}~{end} 기간으로 계산하겠습니다"),
            ("latest", "기간이 없어 최신 데이터({latest}) 기준으로 계산하겠습니다"),
            ("whole", "기간이 없어 전체 기간으로 계산하겠습니다"),
        ),
        "en": (
            ("start", "Computing for {start} to {end}"),
            ("latest", "No period was given, so computing on the latest data ({latest})"),
            ("whole", "No period was given, so computing over the whole period"),
        ),
        "ja": (
            ("start", "{start}〜{end}の期間で計算します"),
            ("latest", "期間の指定がないため最新データ({latest})で計算します"),
            ("whole", "期間の指定がないため全期間で計算します"),
        ),
    },
    "plan_default_filter": {
        "ko": (("term", "기본 필터 '{term}'을(를) 적용합니다"),),
        "en": (("term", "Applying the default filter '{term}'"),),
        "ja": (("term", "既定のフィルター「{term}」を適用します"),),
    },
    "no_rows": {
        "ko": (("", "조건에 맞는 행이 없습니다"),),
        "en": (("", "No rows matched"),),
        "ja": (("", "条件に合う行はありません"),),
    },
}

# The work a data result still owes when it carries one of these (mcp_contract.views):
# figures planned and not answered, figures not computed, a service assumed for a person
# who named none. The turn's coverage review may ask again or ask the person: not settled.
OWED = ("planned_figures", "figures_not_computed", "services_not_read")
# The document tools whose argument names a document by its id.
_DOCUMENT_TOOLS = frozenset({"get_document_knowledge", "get_document_evidence", "search_documents"})
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u00a0\u2028\u2029]+")


def text(step: TurnStep, language: str | None) -> str:
    """The step's sentence in `language` (Korean when it has none)."""
    if phrase := agent_activities.phrase(step.words, language):
        return phrase
    templates = TEMPLATES[step.step]
    for slot, template in templates.get(language or "ko", templates["ko"]):
        needed = re.findall(r"{(\w+)}", template)
        if slot and not all(name in step.words for name in needed):
            continue
        return template.format(**step.words) if needed else template
    raise AssertionError(step.step)  # every template set ends with one needing no words


def _code(phase: Phase, call: ToolCall | None) -> StepCode:
    if phase == "understand":
        if call is not None and call.name == "clarify":
            kind = call.arguments.get("kind")
            return "choosing_service" if kind == "choice" else "checking_definition"
        return "understanding"
    if phase == "knowledge":
        return (
            "composing"
            if call is not None and call.name == "compose_answer"
            else ("checking_definition")
        )
    if phase == "documents":
        return "reading_documents"
    if phase == "query":
        return "reading_data"
    if phase == "review":
        return "reading_data" if call is not None else "reviewing_results"
    if phase == "compose":
        return "composing"
    return "waiting_for_data"


def _word(value: Any, *, file_name: bool = False) -> str:
    """A label as a step's word: one line, bounded; "" when it is no word for a person
    (empty, or shaped as an identifier: a dot or underscore in one token)."""
    if not isinstance(value, str):
        return ""
    word = " ".join(_CONTROL.sub(" ", value).split())
    if not word:
        return ""
    if not file_name and IDENTIFIER.fullmatch(word) and ("_" in word or "." in word):
        return ""
    return word if len(word) <= MAX_WORD else word[: MAX_WORD - 1] + "…"


def labels(turn: AgentTurn) -> dict[str, dict[str, str]]:
    """The labels the turn's tool results gave, by the id they label: metrics, tables
    (their catalog labels) and documents (their names)."""
    found: dict[str, dict[str, str]] = {"metric": {}, "table": {}, "document": {}}

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            id = value.get("id")
            if "definition_tool" in value and isinstance(id, str):
                label = _word(value.get("label"))
                if label and label != id:
                    found["metric"][id] = label
            table = value.get("table")
            if isinstance(table, str) and (label := _word(value.get("table_label"))):
                found["table"][table] = label
            name = _word(value.get("name"), file_name=True)
            if "media_type" in value and isinstance(id, str) and name:
                found["document"][id] = name
            document = value.get("document_id")
            named = _word(value.get("document_name"), file_name=True)
            if isinstance(document, str) and named:
                found["document"][document] = named
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for result in tool_results(turn.messages):
        walk(result)
    return found


def words(turn: AgentTurn, call: ToolCall) -> dict[str, str | int]:
    """What fills the step of `call`: the label of the metric, table or document its
    arguments name, when an earlier tool result of the turn gave one."""
    args = call.arguments
    if call.name == "get_metric":
        key, kind = args.get("metric_id"), "metric"
    elif call.name == "describe_knowledge":
        key, kind = args.get("table"), "table"
    elif call.name in _DOCUMENT_TOOLS:
        key, kind = args.get("document_id"), "document"
    else:
        return {}
    if not isinstance(key, str) or not key:
        return {}
    label = labels(turn)[kind].get(key)
    return {kind: label} if label else {}


def _kept(turn: object) -> bool:
    """Whether `turn` keeps steps: the loop's stand-ins in tests of its other stages
    (any object with a turn's other fields) do not."""
    return isinstance(turn, AgentTurn)


def step_to(
    turn: AgentTurn,
    code: StepCode,
    call_id: str = "",
    found: dict[str, str | int] | None = None,
    now: datetime | None = None,
) -> bool:
    """Make `code` the turn's current step (the one before it finished), or update the
    current step's words when it is already that step. Whether anything changed."""
    if not _kept(turn):
        return False
    now = now or datetime.now(UTC)
    current = turn.steps[-1] if turn.steps else None
    if current is not None and current.finished_at is None:
        # Two different path operations may share the same enclosing step. Each
        # has its own start time. Ordinary label and split count updates stay in place.
        same_work = (
            "activity" not in current.words and "activity" not in (found or {})
        ) or current.words == found
        if same_work and (current.step, current.call_id) == (code, call_id):
            merged = {**current.words, **(found or {})}
            if merged == current.words:
                return False
            current.words = merged
            return True
        current.finished_at = now
    turn.steps = [
        *turn.steps,
        TurnStep(
            sequence=current.sequence + 1 if current else 1,
            step=code,
            call_id=call_id,
            words=dict(found or {}),
            started_at=now,
        ),
    ][-MAX_STEPS:]
    return True


def follow(
    turn: AgentTurn, phase: Phase, call_id: str = "", *, stage: str = "", step: str = ""
) -> None:
    """The step the host's phase (AgentTurn.advance) is, for the person."""
    call = next((c for c in turn.calls if c.id == call_id), None) if call_id else None
    code = _code(phase, call)
    if call is not None and phase in {"query", "review"}:
        if activity := agent_activities.observed(stage, step):
            step_to(turn, activity[0], call_id, activity[1])
            return
        observed: dict[str, StepCode] = {
            "prepare": "preparing_knowledge",
            "search": "searching_schema",
            "interpret": "interpreting_question",
            "retry": "interpreting_question",
            "data_clock": "checking_data_dates",
            "query": "running_query",
            "review": "verifying_result",
            "evidence": "finding_evidence",
        }
        code = observed.get(step, code)
    current = turn.steps[-1] if turn.steps else None
    if (
        current is not None
        and current.finished_at is None
        and current.step == "coverage_repair"
        and code in {"understanding", "reviewing_results"}
    ):
        return  # the repair's own response, said as the repair
    found = words(turn, call) if call is not None and _changes(turn, code, call_id) else {}
    step_to(turn, code, call_id, found)


def _changes(turn: AgentTurn, code: StepCode, call_id: str) -> bool:
    current = turn.steps[-1] if turn.steps else None
    return current is None or (current.step, current.call_id) != (code, call_id)


def thinking(turn: AgentTurn) -> None:
    """A model response after the turn's tools ran: what it found is being looked at,
    unless it is the repair's response or a final compose already said."""
    if not _kept(turn):
        return
    current = turn.steps[-1] if turn.steps else None
    if not turn.calls or current is None:
        return
    if current.finished_at is None and current.step in {"coverage_repair", "composing"}:
        return
    step_to(turn, "reviewing_results")


# A sentence ended and more written after it, or a line broken: past one brief sentence.
_PAST_ONE_SENTENCE = re.compile(
    r"[.!?][\"'\u201d\u2019)\]]*\s+\S|[\u3002\uff01\uff1f]\s*\S|\n\s*\S"
)


def writing_answer(draft: str) -> bool:
    """Whether a response's streamed text is the answer being written, not the one brief
    sentence the prompt asks for before tools (agent_loop.system): a response's first
    sentence may be either, so it is said as the step it is in until text goes past it
    (else each turn's first preface showed "composing" before any tool ran)."""
    return bool(_PAST_ONE_SENTENCE.search(draft.strip()))


def unsay_compose(turn: AgentTurn) -> None:
    """A response streamed as an answer turned out to call a tool: its text was a preface,
    not the answer being written (as agent_loop drops its compose progress)."""
    if not _kept(turn) or not turn.steps:
        return
    composing = turn.steps[-1]
    if composing.step != "composing" or composing.finished_at is not None:
        return
    # A reader may have been sent the compose step's number: the step before it goes on
    # under that number, never under its own lower one again.
    turn.steps.pop()
    before = turn.steps.pop() if turn.steps else None
    turn.steps.append(
        before.model_copy(update={"sequence": composing.sequence, "finished_at": None})
        if before is not None
        else TurnStep(
            sequence=composing.sequence, step="understanding", started_at=composing.started_at
        )
    )


def close(turn: AgentTurn, now: datetime | None = None) -> None:
    """The turn ended: its current step is finished, and the first result is its answer
    when no part was ready before it (a completed turn's words or its ask-back)."""
    if not _kept(turn):
        return
    turn.current_plans = []
    for preview in turn.calculation_previews:
        if preview.ready_at not in turn.response_preview_at:
            turn.response_preview_at.append(preview.ready_at)
    turn.calculation_previews = []
    now = now or datetime.now(UTC)
    if turn.steps and turn.steps[-1].finished_at is None:
        turn.steps[-1].finished_at = now
    if (
        turn.first_result_at is None
        and turn.status == "completed"
        and (turn.text or turn.clarification)
    ):
        turn.first_result_at = now


def settled(result: Any) -> bool:
    """Whether a data question's result (its MCP view) is one nothing left in the turn can
    change: answered (its period resolved, its definitions, scope and service asks already
    answered, or it would be needs_clarification), not withheld, owing the coverage review
    nothing (OWED). A result still running, asked back, failed or split is not."""
    return (
        isinstance(result, dict)
        and result.get("status") == "answered"
        and bool(result.get("question_id"))
        and not result.get("withheld")
        and not result.get("clarification")
        and not any(result.get(key) for key in OWED)
    )


def note_ready(
    turn: AgentTurn, call_id: str, result: dict[str, Any], now: datetime | None = None
) -> bool:
    """Record the parts of a data call's result that settled (a split's parts by their
    place in it), each once. Whether any was new."""
    if not _kept(turn):
        return False
    now = now or datetime.now(UTC)
    if result.get("status") == "split":
        parts = [p for p in result.get("part_results") or [] if isinstance(p, dict)]
    else:
        parts = [result]
    known = {part.part_id for part in turn.ready}
    added = False
    for index, part in enumerate(parts):
        if not settled(part) or part["question_id"] in known:
            continue
        turn.ready.append(
            ReadyPart(
                part_id=str(part["question_id"]),
                call_id=call_id,
                index=index,
                of=len(parts),
                ready_at=now,
            )
        )
        known.add(part["question_id"])
        added = True
    if added and turn.first_result_at is None:
        turn.first_result_at = now
    return added


def observe_calculation(
    turn: AgentTurn, call_id: str, result: dict[str, Any], now: datetime | None = None
) -> bool:
    """Replace preview certificates from current reads without completing the call."""
    if not _kept(turn):
        return False
    now = now or datetime.now(UTC)
    before = list(turn.calculation_previews)
    part_id = result.get("question_id")
    if not isinstance(part_id, str):
        return False
    turn.calculation_previews = [
        item
        for item in before
        if item.part_id != part_id and not (result.get("withheld") and item.call_id == call_id)
    ]
    certificate = result.get("calculation_ready")
    if (
        result.get("status") == "running"
        and not result.get("withheld")
        and not result.get("cancel_requested")
        and isinstance(certificate, dict)
        and isinstance(certificate.get("id"), str)
        and certificate["id"]
    ):
        try:
            ready = datetime.fromisoformat(certificate["ready_at"])
            expires = datetime.fromisoformat(certificate["expires_at"])
            if ready.tzinfo is not None and expires > now:
                turn.calculation_previews.append(
                    CalculationReady(
                        part_id=part_id,
                        call_id=call_id,
                        preview_id=certificate["id"],
                        ready_at=ready,
                    )
                )
                if ready not in turn.response_preview_at:
                    turn.response_preview_at.append(ready)
        except KeyError, TypeError, ValueError:
            pass
    turn.calculation_previews.sort(key=lambda item: item.part_id)
    return before != turn.calculation_previews


def split_done(turn: AgentTurn, call_id: str, parts: list[dict[str, Any]]) -> bool:
    """The current data step of a split call says how many of its parts are done."""
    done = sum(part.get("status") != "running" for part in parts)
    current = turn.steps[-1] if turn.steps else None
    if current is None or current.call_id != call_id or current.step != "reading_data":
        return False
    return step_to(turn, "reading_data", call_id, {"done": done, "total": len(parts)})


def _ms(start: datetime, end: datetime) -> int:
    return max(0, int((end - start).total_seconds() * 1000))


def first_result_ms(turn: AgentTurn) -> int | None:
    """From the turn's acceptance to the person's first useful result; None: none yet."""
    return _ms(turn.created_at, turn.first_result_at) if turn.first_result_at else None


def total_ms(turn: AgentTurn) -> int | None:
    """From the turn's acceptance to its end; None: not ended."""
    return _ms(turn.created_at, turn.finished_at) if turn.finished_at else None


def step_documents(turn: AgentTurn) -> set[str]:
    """The documents the turn's steps name, by the id their call read."""
    return {id for id in _named(turn).values() if id}


def _named(turn: AgentTurn) -> dict[int, str]:
    """Each step whose words name a document: the document's id ("" when its call is not
    known, which no reader's access can clear)."""
    calls = {call.id: call for call in turn.calls}
    found: dict[int, str] = {}
    for step in turn.steps:
        if "document" in step.words:
            call = calls.get(step.call_id)
            id = call.arguments.get("document_id") if call is not None else None
            found[step.sequence] = id if isinstance(id, str) else ""
    return found


def shown(
    step: TurnStep, language: str | None, now: datetime, hidden: bool = False
) -> dict[str, Any]:
    """A step as a reader is sent it; `hidden`, its words left out (its plain sentence)."""
    if hidden:
        step = step.model_copy(update={"words": {}})
    return {
        "sequence": step.sequence,
        "step": step.step,
        "text": text(step, language),
        "words": dict(step.words),
        "started_at": step.started_at.isoformat(),
        "finished_at": step.finished_at.isoformat() if step.finished_at else None,
        "elapsed_ms": _ms(step.started_at, step.finished_at or now),
    }


def progress_event(
    turn: AgentTurn,
    now: datetime | None = None,
    readable_documents: set[str] | None = None,
) -> dict[str, Any] | None:
    """The stream's `progress` event: the current step, and the history it ends. With
    `readable_documents` (the documents its reader may see now), a step naming any other
    document is sent without its words, live or replayed."""
    if not turn.steps:
        return None
    now = now or datetime.now(UTC)
    language = turn.response_language or "ko"
    named = _named(turn) if readable_documents is not None else {}
    allowed = readable_documents or set()
    history = [
        shown(step, language, now, step.sequence in named and named[step.sequence] not in allowed)
        for step in turn.steps
    ]
    current = history[-1]
    finished = turn.finished_at is not None
    return {
        "type": "progress",
        "turn_id": turn.id,
        **current,
        "language": language,
        "finished": finished,
        "turn_elapsed_ms": _ms(turn.created_at, turn.finished_at or now),
        "first_result_ms": first_result_ms(turn),
        "total_ms": total_ms(turn),
        "history": history,
    }


def progress_key(event: dict[str, Any]) -> str:
    """What a `progress` event says, its clocks aside: a new key is a new event (a step,
    its words, any step of its history, or its end changed)."""
    said = [(s["sequence"], s["step"], s["words"], s["finished_at"]) for s in event["history"]]
    return repr((said, event["finished"], event["first_result_ms"]))


def narration_text(line: NarrationLine, language: str | None) -> str:
    """A narration line's sentence: the agent's own words, or its kind's template in
    `language` (Korean when it has none) filled with its words: the first whose slot's
    words and placeholders it has."""
    if line.source == "agent":
        return line.text
    templates = NARRATION.get(line.kind)
    if templates is None:
        return line.text
    for slot, template in templates.get(language or "ko", templates["ko"]):
        # Its slot's words and its placeholders' are all there (a slot may name a word it
        # does not show: whole).
        needed = [*slot.split(), *re.findall(r"{(\w+)}", template)]
        if not all(name in line.words for name in needed):
            continue
        return template.format(**line.words)
    return ""


def _say(turn: AgentTurn, line: dict[str, Any], now: datetime) -> None:
    last = turn.narration[-1].sequence if turn.narration else 0
    turn.narration = [
        *turn.narration,
        NarrationLine(sequence=last + 1, at=now, **line),
    ][-MAX_NARRATION:]


def narrate_agent(
    turn: AgentTurn, content: list[dict[str, Any]], now: datetime | None = None
) -> bool:
    """A response that calls a tool: the sentence it wrote before the call is kept as a
    narration line. Not when the turn read sources (their prose waits for its checks, as
    the draft does) or when it says an internal name. Whether a line was added."""
    if not _kept(turn) or turn.source_revisions:
        return False
    if not any("toolUse" in block for block in content):
        return False
    said = " ".join(
        " ".join(_CONTROL.sub(" ", str(block.get("text", ""))).split())
        for block in content
        if "text" in block and "toolUse" not in block
    ).strip()
    if not said or leaks(said, names_read(turn.messages), versions_read(turn.messages)):
        return False
    if len(said) > MAX_SAID:
        said = said[: MAX_SAID - 1] + "…"
    _say(turn, {"source": "agent", "kind": "preface", "text": said}, now or datetime.now(UTC))
    return True


def _metric_tables(turn: AgentTurn) -> dict[str, str]:
    """The metrics the turn's tool results listed, by id: their table's label ("" none)."""
    found: dict[str, str] = {}

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            id = value.get("id")
            if "definition_tool" in value and isinstance(id, str):
                found.setdefault(id, _word(value.get("table_label")))
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for result in tool_results(turn.messages):
        walk(result)
    return found


def _date(value: Any) -> str:
    return (
        value[:10] if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", value) else ""
    )


def _facts(turn: AgentTurn, part: dict[str, Any], metrics: list[str]) -> list[dict[str, Any]]:
    """What one answered data result already decided, as narration lines' kinds and words:
    `metrics`, the metric ids its calculation measured (said by the labels the turn's
    tool results gave them, an id never)."""
    found: list[dict[str, Any]] = []
    columns = part.get("columns") or []
    named = labels(turn)["metric"]
    tables = _metric_tables(turn)
    for metric in metrics:
        if label := named.get(metric):
            table = tables.get(metric, "")
            found.append(
                {
                    "kind": "metric",
                    "words": {"metric": label, **({"table": table} if table else {})},
                }
            )
            break
    notes = [n for n in part.get("notes") or [] if isinstance(n, dict)]
    codes = {str(n.get("code", "")): n.get("params") or {} for n in notes}
    period = part.get("period") if isinstance(part.get("period"), dict) else None
    if period and (start := _date(period.get("start"))) and (end := _date(period.get("end"))):
        found.append({"kind": "period", "words": {"start": start, "end": end}})
    elif "period.latest" in codes and (
        latest := _word(str(codes["period.latest"].get("latest", "")))
    ):
        found.append({"kind": "period", "words": {"latest": latest}})
    elif "period.whole" in codes:
        found.append({"kind": "period", "words": {}})
    if "scope.default_filter" in codes and (
        term := _word(str(codes["scope.default_filter"].get("term", "")))
    ):
        found.append({"kind": "default_filter", "words": {"term": term}})
    rows = part.get("total_rows")
    if rows is None:
        rows = part.get("rows_available")
    if isinstance(rows, int):
        figure = rows == 1 and len(columns) == 1
        if rows == 0:
            found.append({"kind": "no_rows", "words": {}})
        else:
            found.append({"kind": "rows", "words": {} if figure else {"rows": rows}})
    return found


def by_spec(answer: dict[str, Any]) -> bool:
    """Whether an answer (as get_question serves it) was computed by its QuerySpec: one a
    later path answered keeps the spec that did not only to say why it fell through."""
    return answer.get("engine") in (None, "queryspec")


# The lines said of a calculation about to run (narrate_plan), by kind.
PLAN_KINDS = frozenset({"plan", "plan_period", "plan_default_filter"})
MAX_PLANNED_FILTERS = 2


def _planned_words(turn: AgentTurn, planned: dict[str, Any]) -> list[dict[str, Any]]:
    """What a running calculation is about to compute (question_store.PlannedCalculation,
    as get_question serves it), as narration lines' kinds and words: its first measure by
    the label the turn's tool results gave its metric (else its result column's name),
    the table that label is of, its period, and its default filters' terms."""
    found: list[dict[str, Any]] = []
    period: dict[str, str | int] = {}
    if (start := _date(planned.get("start"))) and (end := _date(planned.get("end"))):
        period = {"start": start, "end": end}
    elif latest := _word(str(planned.get("latest") or "")):
        period = {"latest": latest}
    elif planned.get("whole") is True:
        period = {"whole": 1}
    named, tables = labels(turn)["metric"], _metric_tables(turn)
    read = names_read(turn.messages)
    for measure in planned.get("measures") or []:
        if not isinstance(measure, dict):
            continue
        metric = str(measure.get("metric") or "")
        # A column's name the model wrote is checked as its words are; a catalog label not.
        label = named.get(metric) or _word(measure.get("label"))
        if not label or (label not in named.values() and leaks(label, read)):
            continue
        table = tables.get(metric, "")
        found.append(
            {
                "kind": "plan",
                "words": {"metric": label, **({"table": table} if table else {}), **period},
            }
        )
        break
    else:
        if period:
            found.append({"kind": "plan_period", "words": period})
    for term in (planned.get("default_filters") or [])[:MAX_PLANNED_FILTERS]:
        if (word := _word(term)) and not leaks(word, read):
            found.append({"kind": "plan_default_filter", "words": {"term": word}})
    return found


def narrate_plan(turn: AgentTurn, question: dict[str, Any], now: datetime | None = None) -> bool:
    """Replace one question's current plan from its latest authorized durable read.

    A retry, path change, cancellation or completed question removes its old plan.
    Plans never enter append-only narration: a calculation can still be rejected by
    review after its SQL runs. The public turn view is the authoritative replacement.
    """
    if not _kept(turn) or not isinstance(question, dict):
        return False
    planned, part_id = question.get("planned"), question.get("question_id")
    if not isinstance(part_id, str):
        return False
    before = list(turn.current_plans)
    turn.current_plans = [plan for plan in before if plan.question_id != part_id]
    # Remove plans kept by an older reader, including on a fallback or terminal read.
    old_narration = len(turn.narration)
    turn.narration = [
        line
        for line in turn.narration
        if not (line.source == "host" and line.call_id == part_id and line.kind in PLAN_KINDS)
    ]
    if (
        not isinstance(planned, dict)
        or question.get("status") != "running"
        or question.get("withheld")
        or question.get("cancel_requested")
        or question.get("stage") not in (None, "", "queryspec")
        or question.get("step") not in (None, "", "query", "review", "evidence")
    ):
        return before != turn.current_plans or old_narration != len(turn.narration)
    read = names_read(turn.messages)
    known = labels(turn)["metric"]

    def safe(value: object) -> str:
        word = _word(value)
        return word if word and not leaks(word, read) else ""

    def words_of(name: str) -> list[str]:
        values = planned.get(name)
        if not isinstance(values, list):
            return []
        return list(dict.fromkeys(word for value in values[:12] if (word := safe(value))))

    measures = []
    for measure in (planned.get("measures") or [])[:12]:
        if not isinstance(measure, dict):
            continue
        label = known.get(str(measure.get("metric", ""))) or safe(measure.get("label"))
        if label and label not in measures:
            measures.append(label)
    period = ""
    for fact in _planned_words(turn, {**planned, "measures": [], "default_filters": []}):
        if fact["kind"] == "plan_period":
            period = narration_text(
                NarrationLine(sequence=0, source="host", at=now or datetime.now(UTC), **fact),
                turn.response_language,
            )
    revision = planned.get("revision", 0)
    attempt = planned.get("attempt", 0)
    current = CurrentPlan(
        question_id=part_id,
        revision=revision if isinstance(revision, int) and revision >= 0 else 0,
        attempt=attempt if isinstance(attempt, int) and attempt >= 0 else 0,
        stage=str(question.get("stage") or "queryspec"),
        step=str(question.get("step") or "query"),
        measures=measures,
        groups=words_of("groups"),
        filters=words_of("default_filters"),
        relationships=words_of("relationships"),
        period=period,
    )
    if any((current.measures, current.groups, current.filters, current.relationships, period)):
        turn.current_plans.append(current)
    turn.current_plans.sort(key=lambda plan: plan.question_id)
    return before != turn.current_plans or old_narration != len(turn.narration)


def narrate_data(
    turn: AgentTurn,
    result: dict[str, Any],
    measured: dict[str, list[str]] | None = None,
    now: datetime | None = None,
) -> bool:
    """A data call's result: each answered part (a split's parts too) is said in a few
    lines from what it decided, once per part, never for one withheld or asked back; a
    part whose plan was said (narrate_plan) by its rows alone. `measured`: the metric ids
    each part's calculation measured, by part id. Whether a line was added."""
    if not _kept(turn) or not isinstance(result, dict):
        return False
    now = now or datetime.now(UTC)
    if result.get("status") == "split":
        parts = [p for p in result.get("part_results") or [] if isinstance(p, dict)]
    else:
        parts = [result]
    host = [line for line in turn.narration if line.source == "host"]
    said = {line.call_id for line in host if line.kind not in PLAN_KINDS}
    planned = {line.call_id for line in host if line.kind in PLAN_KINDS}
    added = False
    for part in parts:
        part_id = part.get("question_id")
        if isinstance(part_id, str):
            turn.current_plans = [
                plan for plan in turn.current_plans if plan.question_id != part_id
            ]
        if (
            not isinstance(part_id, str)
            or part_id in said
            or part.get("status") != "answered"
            or part.get("withheld")
            or part.get("clarification")
        ):
            continue
        if not by_spec(part):
            # A later path answered (its own SQL): the QuerySpec the plan was said of did
            # not, and what it was to compute is no word on these rows; its lines go, and
            # its metrics are none of this part's.
            turn.narration = [
                line
                for line in turn.narration
                if not (
                    line.source == "host" and line.call_id == part_id and line.kind in PLAN_KINDS
                )
            ]
            planned.discard(part_id)
            measured = {**(measured or {}), part_id: []}
        facts = _facts(turn, part, (measured or {}).get(part_id, []))
        if part_id in planned:
            facts = [f for f in facts if f["kind"] in {"rows", "no_rows"}]
        for fact in facts:
            _say(turn, {"source": "host", "call_id": part_id, **fact}, now)
            added = True
        said.add(part_id)
    return added


def narration_event(turn: AgentTurn, line: NarrationLine) -> dict[str, Any]:
    """The stream's `narration` event for one line (docs/engineering/agents.md)."""
    language = turn.response_language or "ko"
    return {
        "type": "narration",
        "turn_id": turn.id,
        "sequence": line.sequence,
        "source": line.source,
        "kind": line.kind,
        "text": narration_text(line, language),
        "words": dict(line.words),
        "language": language,
        "at": line.at.isoformat(),
        "final": True,
    }


def answered_parts(result: dict[str, Any]) -> list[str]:
    """The ids of a data call's answered parts (a split's too), as narrate_data says them."""
    parts = result.get("part_results") if result.get("status") == "split" else [result]
    return [
        str(p["question_id"])
        for p in parts or []
        if isinstance(p, dict) and p.get("status") == "answered" and p.get("question_id")
    ]
