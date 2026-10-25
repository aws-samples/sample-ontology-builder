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
    "year": {
        "ko": "데이터에 {word}이(가) 여러 해 있습니다. 어느 해의 {word}로 볼까요? {options}",
        "en": "The data holds {word} in several years. Which year do you mean? {options}",
        "ja": "データには複数の年の{word}があります。どの年の{word}で見ますか? {options}",
    },
}


def asked(kind: str, *, options: str, word: str = "", language: str | None = None) -> str:
    """The question back of `kind`, in `language` (default: the reader's, READER)."""
    said = _SAID[kind]
    return said.get(language or READER.get(), said["ko"]).format(word=word, options=options)
