"""The sentence a question back is asked with, in the reader's language.

The code's own questions back (which figure, which threshold, which service, which
definition, which range) were written in Korean whatever the question's language. Each
is said here by its kind and its parts, in the language the question was asked in
(forms.question_language), set once for the answer being read (`READER`, answer.answer);
Korean when none is set, as before.
"""

from contextvars import ContextVar

READER: ContextVar[str] = ContextVar("question_reader", default="ko")

_SAID: dict[str, dict[str, str]] = {
    "metric": {
        "ko": "'{word}'은(는) 어느 지표로 볼까요? {options}",
        "en": "Which figure do you mean by '{word}'? {options}",
        "ja": "「{word}」はどの指標で見ますか? {options}",
    },
    "threshold": {
        "ko": "'{word}'은(는) 어느 기준으로 볼까요? {options}",
        "en": "Which threshold do you mean for '{word}'? {options}",
        "ja": "「{word}」はどの基準で見ますか? {options}",
    },
    "default_scope_failed": {
        "ko": (
            "기본 필터를 적용한 답변을 확인하지 못했습니다. 범위를 벗어난 결과는 표시하지 않습니다."
        ),
        "en": (
            "Could not confirm an answer with the default filters applied. "
            "Results outside that scope are not shown."
        ),
        "ja": "既定のフィルターを適用した回答を確認できませんでした。範囲外の結果は表示しません。",
    },
    "service_scope_failed": {
        "ko": "지정한 서비스({word}) 범위에 맞는 답변을 만들지 못했습니다.",
        "en": "Could not produce an answer within the requested service scope ({word}).",
        "ja": "指定されたサービス({word})の範囲に合う回答を作成できませんでした。",
    },
    "service": {
        "ko": "어느 서비스 기준으로 볼까요? {options}",
        "en": "Which service do you mean? {options}",
        "ja": "どのサービスで見ますか? {options}",
    },
    "definition": {
        "ko": (
            "'{word}'은(는) 문서의 정의와 데이터의 지표가 다릅니다. 어느 정의로 볼까요? {options}"
        ),
        "en": (
            "The document and the data define '{word}' differently. "
            "Which definition do you mean? {options}"
        ),
        "ja": (
            "「{word}」は文書の定義とデータの指標が異なります。どちらの定義で見ますか? {options}"
        ),
    },
    # Rows a default filter left out (outside_default): each reading with what it counts.
    "default_scope": {
        "ko": (
            "기본 필터 '{term}'({values}) 기준으로는 {ours}, 전체 {whose} 기준으로는 "
            "{every}입니다. 어느 범위로 볼까요? {options}"
        ),
        "en": (
            "Within the default filter '{term}' ({values}) there are {ours}; across every "
            "{whose} there are {every}. Which scope do you mean? {options}"
        ),
        "ja": (
            "既定のフィルター「{term}」({values})では{ours}、すべての{whose}では{every}です。"
            "どの範囲で見ますか? {options}"
        ),
    },
    # A part that found nothing within the default, another part having found it there.
    "outside_found_elsewhere": {
        "ko": (
            "이 부분에서는 기본 필터 범위 안에 '{word}'의 행이 없습니다(다른 부분에서 찾았습니다)."
        ),
        "en": "No row of '{word}' within the default filter here (another part found it).",
        "ja": (
            "この部分では既定のフィルターの範囲に「{word}」の行がありません"
            "(別の部分で見つかりました)。"
        ),
    },
    "rows": {"ko": "{count}건", "en": "{count} rows", "ja": "{count}件"},
    "no_rows": {"ko": "결과 없음", "en": "no rows", "ja": "結果なし"},
    "prefix": {
        "ko": "'{word}'(으)로 시작하는 값이 여럿입니다. 어느 값인가요? {options}",
        "en": "Several values begin with '{word}'. Which one do you mean? {options}",
        "ja": "「{word}」で始まる値が複数あります。どの値ですか? {options}",
    },
    "scope": {
        "ko": "'{word}' 기준으로 볼 범위를 골라 주세요. {options}",
        "en": "Choose the scope to read '{word}' over. {options}",
        "ja": "「{word}」を見る範囲を選んでください。 {options}",
    },
    "range": {
        "ko": "어느 범위로 볼까요? {options}",
        "en": "Which range do you mean? {options}",
        "ja": "どの範囲で見ますか? {options}",
    },
    "code_set": {
        "ko": "어느 {word}로 볼까요? {options}",
        "en": "Which {word} do you mean? {options}",
        "ja": "どの{word}で見ますか? {options}",
    },
    # A period of a calendar the data or the project defines, nothing the question reaches
    # defining it (period_calendar); `options` the columns holding one it cannot read.
    "calendar": {
        "ko": (
            "'{word}'은(는) 어느 기간인가요? 이 질문의 데이터에서 그 기간을 정한 곳을 찾지 "
            "못했습니다. 시작하는 달이나 그 기간의 날짜로 알려 주세요."
        ),
        "en": (
            "Which days do you mean by '{word}'? Nothing this question's data reaches defines "
            "them. Tell me the month it starts in, or its dates."
        ),
        "ja": (
            "「{word}」はどの期間ですか? この質問のデータにはその期間の定義が見つかりません"
            "でした。始まる月か、期間の日付を教えてください。"
        ),
    },
    "calendar_unjoined": {
        "ko": (
            "'{word}'은(는) 어느 기간인가요? 그 정의는 {options}에 있지만 이 질문의 테이블과 "
            "이어져 있지 않습니다. 시작하는 달이나 그 기간의 날짜로 알려 주세요."
        ),
        "en": (
            "Which days do you mean by '{word}'? {options} defines them, but this question's "
            "table does not join it. Tell me the month it starts in, or its dates."
        ),
        "ja": (
            "「{word}」はどの期間ですか? 定義は{options}にありますが、この質問のテーブルと"
            "つながっていません。始まる月か、期間の日付を教えてください。"
        ),
    },
    "year": {
        "ko": "데이터에 {word}이(가) 여러 해 있습니다. 어느 해의 {word}로 볼까요? {options}",
        "en": "The data holds {word} in several years. Which year do you mean? {options}",
        "ja": "データには複数の年の{word}があります。どの年の{word}で見ますか? {options}",
    },
}


def asked(
    kind: str, *, options: str, word: str = "", language: str | None = None, **parts: str
) -> str:
    """The question back of `kind`, in `language` (default: the reader's, READER); `parts`:
    the other words its sentence is said with."""
    said = _SAID[kind]
    return said.get(language or READER.get(), said["ko"]).format(
        word=word, options=options, **parts
    )
