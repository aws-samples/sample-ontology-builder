"""Host operations within an existing data step, for the person watching a turn.

Question steps can carry short codes. A turn keeps its original step vocabulary so
older readers can still display the enclosing step. Only the names and counts below
may travel as its extra words, never the writer's reason, query or output.
"""

import re

from application.questions.agent_models import StepCode

# Same saved step as the equivalent QuerySpec work, even when the operation changes.
_STEPS: dict[str, StepCode] = {
    "direct_write": "interpreting_question",
    "direct_explore": "running_query",
    "direct_check": "verifying_result",
    "direct_run": "running_query",
    "ontop_write": "interpreting_question",
    "ontop_translate": "interpreting_question",
    "ontop_run": "running_query",
}

_TEXT = {
    "ko": {
        "direct_write": "질문에 맞는 SQL을 작성하고 있습니다",
        "direct_explore": "계산을 위해 중간 조회를 실행하고 있습니다",
        "direct_check": "계산의 전제 조건을 확인하고 있습니다",
        "direct_run": "작성한 SQL로 결과를 계산하고 있습니다",
        "ontop_write": "지식의 관계를 따라 질의를 작성하고 있습니다",
        "ontop_translate": "Ontop이 질의를 SQL로 변환하고 있습니다",
        "ontop_run": "변환한 SQL로 결과를 계산하고 있습니다",
    },
    "en": {
        "direct_write": "Writing SQL for your question",
        "direct_explore": "Running intermediate queries for the calculation",
        "direct_check": "Checking the assumptions behind the calculation",
        "direct_run": "Running the written SQL to calculate the result",
        "ontop_write": "Writing a query using the relationships in the knowledge",
        "ontop_translate": "Ontop is translating the query into SQL",
        "ontop_run": "Running the translated SQL to calculate the result",
    },
    "ja": {
        "direct_write": "質問に合わせてSQLを作成しています",
        "direct_explore": "計算のために中間クエリを実行しています",
        "direct_check": "計算の前提条件を確認しています",
        "direct_run": "作成したSQLで結果を計算しています",
        "ontop_write": "知識の関連に沿ってクエリを作成しています",
        "ontop_translate": "OntopがクエリをSQLに変換しています",
        "ontop_run": "変換したSQLで結果を計算しています",
    },
}


def observed(stage: str, step: str) -> tuple[StepCode, dict[str, str | int]] | None:
    """Decode a path_progress transition only on the path that reports it."""
    name, *numbers = step.split(":", 2)
    if name not in _STEPS or name.partition("_")[0] != stage:
        return None
    words: dict[str, str | int] = {"activity": name}
    if name == "direct_explore":
        if len(numbers) != 2 or not re.fullmatch(r"[1-9][0-9]?", numbers[1]):
            return None
        words["running"] = int(numbers[1])
    elif numbers and (stage != "direct" or len(numbers) != 1):
        return None
    if numbers:
        if not re.fullmatch(r"0|[1-9][0-9]?", numbers[0]):
            return None
        words["reads"] = int(numbers[0])
    return _STEPS[name], words


def phrase(words: dict[str, str | int], language: str | None) -> str:
    return _TEXT.get(language or "ko", _TEXT["ko"]).get(str(words.get("activity")), "")
