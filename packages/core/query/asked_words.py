"""The sentence a question back is asked with, in the reader's language.

The code's own questions back (which figure, which threshold, which service, which
definition, which range) were written in Korean whatever the question's language. Each
is said here by its kind and its parts, in the selected response language, or the
question's language when none was selected (`READER`, answer.answer).
"""

from contextvars import ContextVar
from typing import Any

from core.languages import LANGUAGE_NAMES

READER: ContextVar[str] = ContextVar("question_reader", default="ko")

_SAID: dict[str, dict[str, str]] = {
    "access.condition": {
        "ko": (
            "현재 접근 권한으로는 계산에 쓰인 조건을 모두 볼 수 없어 답변을 표시할 수 없습니다."
        ),
        "en": (
            "This answer is hidden because your current access does not cover all the "
            "conditions used in the calculation."
        ),
        "ja": (
            "現在のアクセス権では計算に使われた条件の一部を閲覧できないため、回答を表示できません。"
        ),
    },
    "join": {
        "ko": "'{word}'을(를) 어떤 관계를 기준으로 계산할까요?",
        "en": "Which relationship should be used to calculate '{word}'?",
        "ja": "「{word}」はどの関係を基準に計算しますか?",
    },
    "metric": {
        "ko": "'{word}'은(는) 어느 지표로 볼까요? {options}",
        "en": "Which figure do you mean by '{word}'? {options}",
        "ja": "「{word}」はどの指標で見ますか? {options}",
    },
    "measurement_source": {
        "ko": "'{word}'을 계산할 때 어느 기록에서 측정한 값을 쓸까요?",
        "en": "Which observation should supply the values for '{word}'?",
        "ja": "「{word}」の計算にはどの記録で測定した値を使いますか?",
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
    "result_rows": {"ko": "{count}행", "en": "{count} rows", "ja": "{count}行"},
    "no_rows": {"ko": "결과 없음", "en": "no rows", "ja": "結果なし"},
    "more_values": {"ko": " 외 {count}개", "en": " and {count} more", "ja": "、ほか{count}件"},
    # The choices of a question that asks more than one thing: said in its text.
    "choices": {"ko": "보기: {options}", "en": "Options: {options}", "ja": "選択肢: {options}"},
    "default_scope_option": {
        "ko": "{word}({values}) 기준",
        "en": "{word} ({values}) only",
        "ja": "{word}({values})のみ",
    },
    "all_scope_option": {
        "ko": "전체 {word} 기준",
        "en": "All {word}",
        "ja": "すべての{word}",
    },
    # A figure computed from other values that nothing defines (computed_terms): how it is
    # computed, never which column it is.
    "formula": {
        "ko": (
            "'{word}'은(는) 어떻게 계산하나요? 어떤 값들로 계산하는지, 그 값들을 어떻게 "
            "합치는지(계산식) 알려 주세요."
        ),
        "en": (
            "How is '{word}' calculated? Please say which values it is computed from and how "
            "they are combined (the formula)."
        ),
        "ja": (
            "「{word}」はどのように計算しますか? どの値から計算し、それらをどう組み合わせるか"
            "(計算式)を教えてください。"
        ),
    },
    # Several such figures asked in one question back (computed_terms.as_asked): each how
    # it is computed, in one turn. `words`: each word quoted, as the language quotes it.
    "also_clarify": {
        "ko": "다음 표현도 어떻게 해석하면 될지 알려 주세요: {words}.",
        "en": "Please also clarify what you mean by {words}.",
        "ja": "次の表現の意味も教えてください\uff1a{words}。",
    },
    "formulas": {
        "ko": (
            "다음은 각각 어떻게 계산하나요? {words}. 말마다 어떤 값들로 계산하는지, 그 값들을 "
            "어떻게 합치는지(계산식) 알려 주세요."
        ),
        "en": (
            "How is each of these calculated? {words}. For each, please say which values it is "
            "computed from and how they are combined (the formula)."
        ),
        "ja": (
            "次はそれぞれどのように計算しますか? {words}。それぞれ、どの値から計算し、それらを"
            "どう組み合わせるか(計算式)を教えてください。"
        ),
    },
    # A word of the question narrowing its rows that nothing given defines, sent back to be
    # kept or asked and refused instead (answer._sent_word_asked): which rows it means.
    "restricting": {
        "ko": "'{word}'은(는) 어떤 행을 말하나요? 어떤 값이나 기준으로 거를지 알려 주세요.",
        "en": "Which rows does '{word}' mean? Please say which values or criteria keep them.",
        "ja": "「{word}」はどの行を指しますか? どの値や基準で絞り込むか教えてください。",
    },
    # A class a document names and gives no limit, only a value it is about (open_classes).
    "class_limit": {
        "ko": (
            "문서는 '{word}'에서 '{name}'의 기준을 정하지 않았습니다. 문서에는 \"{said}\"라고만 "
            "적혀 있습니다. 어떤 값부터 어떤 값까지를 '{name}'(으)로 볼까요?"
        ),
        "en": (
            "The document does not set a limit for '{name}' in '{word}'. It only says "
            "\"{said}\". From which value to which value should count as '{name}'?"
        ),
        "ja": (
            "文書は「{word}」の中で「{name}」の基準を定めていません。文書には「{said}」とだけ"
            "書かれています。どの値からどの値までを「{name}」としますか?"
        ),
    },
    # The rows from before the day a document counts from, where it says nothing of them
    # (in_force). `name`: the date that tells them; `rows` of the `of` read are earlier.
    "before_day": {
        "ko": (
            "문서에는 '{word}'의 정의가 '{name}'이(가) {day} 이후인 행에 적용된다고 적혀 있습니다"
            '("{quote}"). 이 질문이 읽는 {of}행 중 {rows}행은 그보다 앞이고, 그 행을 어떻게 '
            "세는지는 적혀 있지 않습니다. 어떻게 할까요?"
        ),
        "en": (
            "The document applies its definition of '{word}' to rows whose '{name}' is {day} or "
            'later ("{quote}"). {rows} of the {of} rows this question reads are earlier, and it '
            "does not say how to count them. How should they be counted?"
        ),
        "ja": (
            "文書では「{word}」の定義は「{name}」が{day}以降の行に適用するとされています"
            "(「{quote}」)。この質問が読む{of}行のうち{rows}行はそれより前で、その数え方は"
            "書かれていません。どのように数えますか?"
        ),
    },
    "before_day_out": {
        "ko": "{day} 이후의 행만",
        "en": "Only rows from {day} on",
        "ja": "{day}以降の行のみ",
    },
    "before_day_out_described": {
        "ko": "'{name}'이(가) 그보다 앞이거나 비어 있는 행은 넣지 않습니다",
        "en": "Rows whose '{name}' is earlier or empty are left out",
        "ja": "「{name}」がそれより前の行と空の行は含めません",
    },
    # What each pick says of the rows, as the question is read again with it.
    "before_day_out_meant": {
        "ko": (
            "'{name}'이(가) {day}보다 앞이거나 비어 있는 행은, 문서가 {day} 이후에 적용한다고 적은 "
            "정의로 세지 않고 뺀다."
        ),
        "en": (
            "Rows whose '{name}' is before {day}, or empty, are left out of what the document "
            "defines for rows from {day} on."
        ),
        "ja": (
            "「{name}」が{day}より前の行と空の行は、文書が{day}以降に適用するとした定義では"
            "数えず、除く。"
        ),
    },
    "before_day_same": {
        "ko": "그 전 행도 같은 정의로",
        "en": "Earlier rows by the same definition",
        "ja": "それより前の行も同じ定義で",
    },
    "before_day_same_described": {
        "ko": "읽은 행을 모두 문서의 정의대로 셉니다",
        "en": "Every row read is counted as the document defines it",
        "ja": "読んだ行をすべて文書の定義どおりに数えます",
    },
    "before_day_same_meant": {
        "ko": (
            "'{name}'이(가) {day}보다 앞인 행도, 문서가 {day} 이후에 적용한다고 적은 정의와 같은 "
            "방법으로 센다."
        ),
        "en": (
            "Rows whose '{name}' is before {day} are counted the same way as the document "
            "defines for rows from {day} on."
        ),
        "ja": (
            "「{name}」が{day}より前の行も、文書が{day}以降に適用するとした定義と同じ方法で数える。"
        ),
    },
    # A word the reading tied to the data by its own guess, no knowledge defining it
    # (assumed_words): what the person means by it, asked before any answer rests on it.
    "assumed": {
        "ko": (
            "'{word}'의 뜻이 지식에 없습니다. 무엇을 뜻하나요? 어떤 값이나 기준, 계산인지 "
            "알려 주세요."
        ),
        "en": (
            "The knowledge does not define '{word}'. What do you mean by it? Please say which "
            "values, criteria or calculation it stands for."
        ),
        "ja": (
            "「{word}」の意味はナレッジにありません。どういう意味ですか? どの値や基準、計算を"
            "指すか教えてください。"
        ),
    },
    # How such a word was read (its description), offered to take as it is.
    "as_guessed": {
        "ko": "이렇게 보기",
        "en": "Read it this way",
        "ja": "この読み方にする",
    },
    # Such a word that names one of several things the data holds, each offered as a choice.
    "assumed_which": {
        "ko": "'{word}'은(는) 다음 중 무엇을 말하나요?",
        "en": "Which of these do you mean by '{word}'?",
        "ja": "「{word}」は次のどれを指しますか?",
    },
    # Several such words in one question back. `words`: each quoted (quoted_words).
    "assumed_words": {
        "ko": (
            "다음 말의 뜻이 지식에 없습니다: {words}. 말마다 무엇을 뜻하는지(어떤 값이나 기준, "
            "계산인지) 알려 주세요."
        ),
        "en": (
            "The knowledge does not define these words: {words}. For each, please say what you "
            "mean (which values, criteria or calculation it stands for)."
        ),
        "ja": (
            "次の言葉の意味はナレッジにありません: {words}。それぞれ何を意味するか(どの値や基準、"
            "計算を指すか)教えてください。"
        ),
    },
    # Not questions back: what an answer says when no path answered it (answer.py's
    # REFUSED_BY_SPEC, _PLAN_FAILED, _PLAN_CRASHED, _PATH_FAILED: the same Korean).
    "refused_not_answerable": {
        "ko": "지금의 지식과 데이터로는 이 질문에 답할 수 없다고 판단했습니다.",
        "en": "With the current knowledge and data, this question cannot be answered.",
        "ja": "現在のナレッジとデータでは、この質問に回答できないと判断しました。",
    },
    # A figure the person was asked how to compute, and still nothing says how.
    "formula_unsaid": {
        "ko": (
            "'{word}'은(는) 계산하는 수치인데, 지식에도 답해 주신 말에도 계산식이 없어 답하지 "
            "못했습니다."
        ),
        "en": (
            "'{word}' is a calculated figure, and neither the knowledge nor your answers say "
            "how to calculate it, so it was not answered."
        ),
        "ja": (
            "「{word}」は計算で求める数値ですが、ナレッジにもご回答にも計算式がないため、"
            "回答できませんでした。"
        ),
    },
    # A number for each value of a column, asked back openly (no proposal): a query read
    # them as numbers no one gave, after it was told (direct).
    "mapping": {
        "ko": "'{word}'의 값마다 어떤 수로 계산할까요? 값마다 수를 알려 주세요.",
        "en": "What number should each value of '{word}' count as? Please give one for each value.",
        "ja": "「{word}」の値ごとに、どの数値で計算しますか? 値ごとの数値を教えてください。",
    },
    # A number for each value of a column a figure needs that no one gave (value_mappings):
    # proposed once and not taken, or read by a query that made it up after it was told.
    "mapping_unsaid": {
        "ko": (
            "'{word}'은(는) 값마다의 수가 필요한데, 질문에도 답해 주신 말에도 문서에도 그 수가 "
            "없어 계산하지 않았습니다."
        ),
        "en": (
            "'{word}' needs a number for each value, and neither the question, your answers "
            "nor the documents give one, so it was not calculated."
        ),
        "ja": (
            "「{word}」には値ごとの数値が必要ですが、質問にもご回答にも文書にもその数値が"
            "ないため、計算していません。"
        ),
    },
    # Values of a column that a scale gives no number, rows of them read (value_gaps).
    # `given`: the values it gives one, with their numbers where those may be said; `values`:
    # those it gives none; `rows` of `of` read hold them.
    "unnumbered": {
        "ko": (
            "'{word}'은(는) 값마다 정해진 수로 계산합니다({given}). 그런데 {values}에는 정해진 "
            "수가 없고, 이 질문이 읽는 {of}행 중 {rows}행이 이 값입니다. 얼마로 계산할까요? "
            "계산에서 뺄 수도 있습니다."
        ),
        "en": (
            "'{word}' counts as a number set for each value ({given}). None is set for {values}, "
            "which {rows} of the {of} rows this question reads hold. What number should it count "
            "as? Those rows can also be left out."
        ),
        "ja": (
            "「{word}」は値ごとに決まった数値で計算します({given})。ただし{values}には決まった数値が"
            "なく、この質問が読む{of}行のうち{rows}行がこの値です。いくつとして計算しますか? "
            "計算から外すこともできます。"
        ),
    },
    "unnumbered_each": {
        "ko": (
            "'{word}'은(는) 값마다 정해진 수로 계산합니다({given}). 그런데 {values}에는 정해진 "
            "수가 없고, 이 질문이 읽는 {of}행 중 {rows}행이 이 값들입니다. 값마다 얼마로 "
            "계산할까요? 계산에서 뺄 수도 있습니다."
        ),
        "en": (
            "'{word}' counts as a number set for each value ({given}). None is set for {values}, "
            "which {rows} of the {of} rows this question reads hold. What number should each of "
            "them count as? Those rows can also be left out."
        ),
        "ja": (
            "「{word}」は値ごとに決まった数値で計算します({given})。ただし{values}には決まった数値が"
            "なく、この質問が読む{of}行のうち{rows}行がこれらの値です。それぞれいくつとして計算"
            "しますか? 計算から外すこともできます。"
        ),
    },
    "unnumbered_out": {
        "ko": "계산에서 빼기",
        "en": "Leave them out",
        "ja": "計算から外す",
    },
    "unnumbered_out_described": {
        "ko": "{values}인 행은 이 수를 쓰는 계산에 넣지 않습니다",
        "en": "Rows holding {values} are not part of what this number is used in",
        "ja": "{values}の行は、この数値を使う計算に含めません",
    },
    # What the pick says of the values, as the question is read again with it.
    "unnumbered_out_meant": {
        "ko": "'{word}'이(가) {values}인 행에는 수를 정하지 않고, 그 수를 쓰는 계산에서만 뺀다.",
        "en": (
            "Rows whose '{word}' is {values} get no number, and are left out only of what the "
            "number is used in."
        ),
        "ja": ("「{word}」が{values}の行には数値を決めず、その数値を使う計算からだけ外す。"),
    },
    # What a document says of the figure asked that its writer says it could not hold
    # (QuerySpec.rules_unheld): no answer of this path.
    "rule_unheld": {
        "ko": "문서가 정한 '{word}'을(를) 이 방법으로는 계산에 담을 수 없어 답하지 않았습니다.",
        "en": (
            "This way of calculating cannot hold what the document says ('{word}'), so it was "
            "not answered this way."
        ),
        "ja": (
            "文書が定める「{word}」をこの方法では計算に含められないため、この方法では回答して"
            "いません。"
        ),
    },
    # Rows a number is made of with those of another date, whose own no reading said it means
    # (query/whose_date.py): no answer of this path.
    "two_dates": {
        "ko": (
            "'{word}'을(를) 어느 날짜로 셀지 정하지 못해 이 방법으로는 답하지 않았습니다. 기준이 "
            "되는 날짜를 질문에 적어 주세요."
        ),
        "en": (
            "It is not settled which date '{word}' is counted by, so it was not answered this "
            "way. Name the date to count by in the question."
        ),
        "ja": (
            "「{word}」をどの日付で数えるか決められないため、この方法では回答していません。基準に"
            "する日付を質問に書いてください。"
        ),
    },
    # A choice the person made already, asked back again: stopped, not asked a third time
    # (application question_runner).
    "choice_repeated": {
        "ko": (
            "이미 선택한 조건을 계산에 적용하지 못했습니다. 같은 선택을 다시 요청하지 않고 "
            "중단했습니다."
        ),
        "en": (
            "The choice you already made could not be applied to the calculation. It was "
            "stopped rather than asking for the same choice again."
        ),
        "ja": (
            "すでに選択された条件を計算に適用できませんでした。同じ選択を再度お願いせず、"
            "中止しました。"
        ),
    },
    # The review's doubt written in another language than the reader's, with no words of
    # the question to name it by (answer._doubt_said): what the refusal ends with instead.
    "doubt_unsaid": {
        "ko": "보여 드린 조회를 질문과 대조해 보세요.",
        "en": "please compare the query shown with your question.",
        "ja": "表示したクエリを質問と照らし合わせてください。",
    },
    # A column that shows other ids than its heading says, as the other answers use the word
    # (query/whose_ids.py): those another shows by a word of their own; and by none.
    "id_apart": {
        "ko": "'{word}' 열의 ID는 이 대화의 다른 결과에서 '{own}'(으)로 보인 ID입니다.",
        "en": (
            "The IDs in the '{word}' column are those another result of this conversation "
            "shows as '{own}'."
        ),
        "ja": "「{word}」列のIDは、この会話の別の結果で「{own}」として示したIDです。",
    },
    "id_of_another": {
        "ko": "'{word}' 열의 ID는 이 대화의 다른 결과에 나온 '{word}'과(와) 다른 대상의 ID입니다.",
        "en": (
            "The IDs in the '{word}' column are of another thing than the '{word}' of another "
            "result of this conversation."
        ),
        "ja": "「{word}」列のIDは、この会話の別の結果の「{word}」とは別の対象のIDです。",
    },
    # Two figures of two names with nothing between them (query/figure_twice.py).
    "figure_twice": {
        "ko": "이름이 다른 '{word}'와(과) '{own}'의 계산이 같아, 둘을 나누는 조건이 빠져 있습니다.",
        "en": (
            "'{word}' and '{own}' are one calculation under two names: what tells them apart "
            "is missing."
        ),
        "ja": "「{word}」と「{own}」は名前が違うだけの同じ計算で、両者を分ける条件が抜けています。",
    },
    "refused_shape": {
        "ko": "이 질문의 계산 모양은 아직 표현할 수 없어 답하지 못했습니다.",
        "en": "This question's calculation cannot be expressed yet, so it was not answered.",
        "ja": "この質問の計算の形はまだ表現できないため、回答できませんでした。",
    },
    # What ended the path that writes the SQL itself, after no other could express the
    # calculation (unanswered.ended_words): not that it cannot be calculated.
    "unwritten_length": {
        "ko": (
            "계산할 SQL을 쓰는 중 모델의 답이 길이 한도에 닿아 끝내지 못했습니다. 질문을 나누어 "
            "다시 물어 주세요."
        ),
        "en": (
            "The model reached its length limit while writing the SQL for this calculation, so "
            "it was not finished. Please split the question and ask again."
        ),
        "ja": (
            "計算用のSQLを書いている途中でモデルの回答が長さの上限に達し、終えられませんでした。"
            "質問を分けてもう一度お尋ねください。"
        ),
    },
    "unwritten_time": {
        "ko": (
            "계산할 SQL을 정해진 시간 안에 다 쓰지 못했습니다. 질문을 나누거나 잠시 뒤 다시 물어 "
            "주세요."
        ),
        "en": (
            "The SQL for this calculation was not finished in time. Please split the question, "
            "or ask again in a moment."
        ),
        "ja": (
            "計算用のSQLを時間内に書き終えられませんでした。質問を分けるか、しばらくしてから"
            "もう一度お尋ねください。"
        ),
    },
    "unwritten_busy": {
        "ko": "모델에 요청이 많아 계산을 마치지 못했습니다. 잠시 뒤 다시 물어 주세요.",
        "en": ("The model was too busy to finish this calculation. Please ask again in a moment."),
        "ja": (
            "モデルが混み合っていて計算を終えられませんでした。しばらくしてからもう一度"
            "お尋ねください。"
        ),
    },
    "unwritten": {
        "ko": "모델이 실행할 SQL을 내지 않아 계산하지 못했습니다. 다시 물어 주세요.",
        "en": "The model gave no SQL to run, so nothing was calculated. Please ask again.",
        "ja": (
            "モデルが実行するSQLを返さなかったため、計算できませんでした。もう一度お尋ねください。"
        ),
    },
    "sql_failed": {
        "ko": "계산할 SQL을 썼지만 실행되지 않아 답하지 못했습니다.",
        "en": "The SQL written for this calculation did not run, so it was not answered.",
        "ja": "計算用のSQLを書きましたが実行できず、回答できませんでした。",
    },
    "scan_stopped": {
        "ko": (
            "데이터를 읽는 한도를 넘어 계산을 멈췄습니다. 기간이나 대상을 좁혀 다시 물어 주세요."
        ),
        "en": (
            "The calculation was stopped at its limit on the data it may read. Please narrow "
            "the period or the subject and ask again."
        ),
        "ja": (
            "読み取れるデータ量の上限を超えたため、計算を止めました。期間や対象を絞って"
            "もう一度お尋ねください。"
        ),
    },
    "premise_unmet": {
        "ko": "계산이 기대는 전제를 지금 데이터에서 확인하지 못해 답을 확정하지 못했습니다.",
        "en": (
            "What the calculation rests on could not be confirmed in the data as it is now, so "
            "no answer was settled."
        ),
        "ja": ("計算の前提を現在のデータで確認できなかったため、回答を確定できませんでした。"),
    },
    "plan_failed": {
        "ko": "이 질문의 계산을 만드는 중 오류가 나 이 경로로 답하지 못했습니다.",
        "en": "An error occurred while building this question's calculation, so this path "
        "could not answer it.",
        "ja": "この質問の計算を作成中にエラーが発生したため、この経路では回答できませんでした。",
    },
    "plan_crashed": {
        "ko": "이 질문을 계산하는 중 내부 오류가 났습니다. 오류는 기록되었습니다.",
        "en": "An internal error occurred while calculating this question. It has been recorded.",
        "ja": "この質問の計算中に内部エラーが発生しました。エラーは記録されました。",
    },
    "path_failed": {
        "ko": "질문을 계산하는 중 오류가 나 이 경로로 답하지 못했습니다.",
        "en": "An error occurred while calculating the question, so this path could not answer it.",
        "ja": "質問の計算中にエラーが発生したため、この経路では回答できませんでした。",
    },
    # One of a table's columns a default filter is held on (scope_choice.uncovered_choice).
    "column_scope_option": {"ko": "{word} 기준", "en": "By {word}", "ja": "{word}基準"},
    "column_scope_rows": {
        "ko": "{table}의 {word}이(가) {values}인 행",
        "en": "Rows of {table} whose {word} is {values}",
        "ja": "{table}の{word}が{values}の行",
    },
    "document_definition": {
        "ko": "문서의 정의 ({word})",
        "en": "Document definition ({word})",
        "ja": "文書の定義 ({word})",
    },
    # A document's definition offered where the question's words are not its word but
    # say what it is about (definition_choice.document_options).
    "document_term_option": {
        "ko": "문서 '{document}'의 '{word}'",
        "en": "'{word}' in the document '{document}'",
        "ja": "文書「{document}」の「{word}」",
    },
    # A document's definition a word asked back may be, said in other words (meant_
    # definitions): shown whole to confirm, then the question back as it was asked.
    # `definition`: the document's word; `meaning`: its words (and meant_formula).
    "meant": {
        "ko": (
            "문서 '{document}'에 '{definition}'의 정의가 있습니다: {meaning} "
            "질문의 '{word}'이(가) 이 정의를 말하나요?"
        ),
        "en": (
            "The document '{document}' defines '{definition}': {meaning} "
            "Is that what '{word}' means in your question?"
        ),
        "ja": (
            "文書「{document}」に「{definition}」の定義があります: {meaning} "
            "質問の「{word}」はこの定義のことですか?"
        ),
    },
    "meant_formula": {
        "ko": "(식: {formula})",
        "en": "(formula: {formula})",
        "ja": "(式: {formula})",
    },
    "meant_otherwise": {
        "ko": "아니라면: {question}",
        "en": "If not: {question}",
        "ja": "違う場合: {question}",
    },
    "meant_together": {
        "ko": "이 정의가 맞으면 '{word}' 설명은 건너뛰고 나머지 질문에 답해 주세요.",
        "en": (
            "If this definition fits, skip the question about '{word}' "
            "and answer the remaining questions."
        ),
        "ja": "この定義で合っていれば、「{word}」の説明は省いて残りの質問に答えてください。",
    },
    "formula_inputs": {
        "ko": "계산식에 사용하는 열 이름을 아시면 식에 함께 적어 주세요.",
        "en": "If you know the column names used in a formula, please include them in the formula.",
        "ja": "計算式に使う列名が分かる場合は、式に含めてください。",
    },
    "same_definition": {
        "ko": " (데이터의 '{word}'와 같음)",
        "en": " (same as '{word}' in the data)",
        "ja": " (データの「{word}」と同じ)",
    },
    "whole_word_option": {
        "ko": "'{word}'가 낱말로 든 값만 ({count})",
        "en": "Only values containing '{word}' as a whole word ({count})",
        "ja": "「{word}」を単語として含む値のみ ({count})",
    },
    "substring_option": {
        "ko": "다른 낱말 안에 든 값까지 ({count}: {values})",
        "en": "Also include matches within other words ({count}: {values})",
        "ja": "ほかの単語の一部として含む値も含める ({count}: {values})",
    },
    "substring": {
        "ko": (
            "'{word}'가 다른 낱말 안에만 든 값({values})이 있습니다. "
            "어디까지 셀까요? 값을 골라 좁힐 수도 있습니다."
        ),
        "en": (
            "Some values contain '{word}' only within another word ({values}). "
            "Which matches should be counted? You can also choose specific values."
        ),
        "ja": (
            "「{word}」をほかの単語の一部としてのみ含む値({values})があります。"
            "どこまで数えますか? 値を選んで絞り込むこともできます。"
        ),
    },
    "year_option": {"ko": "{year}년 {word}", "en": "{word}, {year}", "ja": "{year}年{word}"},
    "split_question": {
        "ko": (
            "이 질문은 {count}개 조회로 나뉩니다. 확인할 항목을 선택한 뒤 제출해 주세요: {options}"
        ),
        "en": (
            "This question requires {count} queries. Select the items to run and submit: {options}"
        ),
        "ja": (
            "この質問は{count}件の照会に分かれます。確認する項目を選んで送信してください: {options}"
        ),
    },
    "split_item": {
        "ko": (
            "이 항목은 {count}개 조회로 나뉩니다. 확인할 항목을 선택한 뒤 제출해 주세요: {options}"
        ),
        "en": "This item requires {count} queries. Select the items to run and submit: {options}",
        "ja": (
            "この項目は{count}件の照会に分かれます。確認する項目を選んで送信してください: {options}"
        ),
    },
    "split_disabled": {
        "ko": "이 질문은 여러 계산으로 나뉩니다: {options}. 하나씩 물어 주세요.",
        "en": "This question requires several calculations: {options}. Please ask one at a time.",
        "ja": "この質問は複数の計算に分かれます: {options}。一つずつ質問してください。",
    },
    "split_again": {
        "ko": "이 질문은 다시 여러 계산으로 나뉩니다: {options}. 하나씩 물어 주세요.",
        "en": "This question needs further calculations: {options}. Please ask one at a time.",
        "ja": "この質問はさらに複数の計算に分かれます: {options}。一つずつ質問してください。",
    },
    "split_too_many": {
        "ko": (
            "조회 항목은 최대 {count}개까지 선택할 수 있습니다. "
            "항목을 줄이거나 질문을 더 짧게 작성해 주세요: {options}"
        ),
        "en": (
            "Select at most {count} query items. "
            "Reduce the number of items or shorten the question: {options}"
        ),
        "ja": (
            "照会項目は最大{count}件まで選択できます。"
            "項目を減らすか、質問を短くしてください: {options}"
        ),
    },
    "split_invalid": {
        "ko": (
            "나눈 조회 중 비어 있거나 {count}자를 넘는 항목이 있어 선택지로 "
            "보여 드릴 수 없습니다. 질문을 더 짧게 나누어 다시 물어 주세요: {options}"
        ),
        "en": (
            "Some query items are empty or exceed {count} characters and cannot be offered. "
            "Please split the question into shorter parts: {options}"
        ),
        "ja": (
            "空の項目または{count}文字を超える項目があるため、選択肢を表示できません。"
            "質問を短く分けてください: {options}"
        ),
    },
    "selected_scopes": {
        "ko": "선택한 {count}개 조회 범위를 각각 확인합니다.",
        "en": "Checking each of the {count} selected query scopes.",
        "ja": "選択した{count}件の照会範囲をそれぞれ確認します。",
    },
    "service_rows": {
        "ko": "{word}의 {tables}(으)로 셉니다",
        "en": "Count using {tables} for {word}",
        "ja": "{word}の{tables}を使って数えます",
    },
    "table_rows": {
        "ko": "{word}의 행으로 셉니다",
        "en": "Count rows from {word}",
        "ja": "{word}の行を数えます",
    },
    "each_scope": {
        "ko": "범위마다 따로 보기",
        "en": "Show each scope separately",
        "ja": "範囲ごとに表示",
    },
    "each_scope_description": {
        "ko": "범위마다 값을 하나씩 따로 보여 줍니다(합치지 않습니다)",
        "en": "Show one value for each scope without combining them",
        "ja": "範囲ごとに値を個別に表示します(合算しません)",
    },
    "codes_option": {
        "ko": "{word}의 코드로 봅니다",
        "en": "Use codes from {word}",
        "ja": "{word}のコードを使います",
    },
    "prefix": {
        "ko": "'{word}'(으)로 시작하는 값이 여럿입니다. 어느 값인가요? {options}",
        "en": "Several values begin with '{word}'. Which one do you mean? {options}",
        "ja": "「{word}」で始まる値が複数あります。どの値ですか? {options}",
    },
    "uncovered_scope": {
        "ko": "{table}에서는 '{word}'을(를) 어느 기준으로 볼까요? {options}",
        "en": "In {table}, which column says '{word}'? {options}",
        "ja": "{table}では「{word}」をどの基準で見ますか? {options}",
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
    # How far back a "recently" that says no length goes (relative_days.recent_days).
    "recent": {
        "ko": "'{word}'이(가) 어느 기간인지 정해지지 않았습니다. 어느 기간으로 볼까요? {options}",
        "en": 'How far back does "{word}" go? {options}',
        "ja": "「{word}」がどの期間か決まっていません。どの期間で見ますか? {options}",
    },
    "recent_to": {
        "ko": (
            "데이터는 {newest}까지 있고, '{word}'이(가) 어느 기간인지 정해지지 않았습니다. "
            "어느 기간으로 볼까요? {options}"
        ),
        "en": 'The data runs to {newest}. How far back does "{word}" go? {options}',
        "ja": (
            "データは{newest}まであり、「{word}」がどの期間か決まっていません。"
            "どの期間で見ますか? {options}"
        ),
    },
    "recent_word": {"ko": "최근", "en": "recently", "ja": "最近"},
    "recent_option": {"ko": "최근 {days}일", "en": "Last {days} days", "ja": "直近{days}日間"},
    # Not a question back: what a later path's answer says of the attempt before it, in
    # its reason (claims.held_spec_reason). The note's words (notes.KO, the screen's).
    "other_path": {
        "ko": "구조화 질의로는 이 계산을 표현하지 못해 다른 경로로 계산했습니다.",
        "en": (
            "The structured query could not express this calculation, so another path computed it."
        ),
        "ja": "構造化クエリではこの計算を表せなかったため、別の経路で計算しました。",
    },
    # Not questions back: a path's or a retry's reason, read by an API or MCP reader beside
    # the answer. Korean's words are the web's catalog keys (locales/*/server.ts).
    "ontop_skipped": {
        "ko": "이 대화 차례에서 Ontop이 이미 실패해 건너뜁니다.",
        "en": "Ontop already failed in this conversation turn, so it is skipped.",
        "ja": "この会話のターンではOntopがすでに失敗したためスキップします。",
    },
    "retry_over_budget": {
        "ko": (
            "테이블 {asked}개로 답하지 못해 {picked}개로 넓혀 다시 물으려 했지만, 질문에 싣는 "
            "지식이 재시도 한도(약 {budget} 토큰) 안에 들지 않아 다시 묻지 않았습니다. "
            "첫 시도의 결과입니다."
        ),
        "en": (
            "It could not answer with {asked} tables and tried to ask again with {picked}, but "
            "the knowledge sent with the question did not fit the retry limit (about {budget} "
            "tokens), so it was not asked again. This is the first attempt's result."
        ),
        "ja": (
            "{asked}個のテーブルで回答できず{picked}個に広げて再度尋ねようとしましたが、質問に"
            "載せる知識が再試行の上限(約{budget}トークン)に収まらなかったため再度尋ねません"
            "でした。最初の試行の結果です。"
        ),
    },
    "retry_same_tables": {
        "ko": "넓힌 후보(테이블 {picked}개)가 처음 물은 테이블과 같아 다시 묻지 않았습니다.",
        "en": (
            "The widened candidates ({picked} tables) were the same as the tables first asked "
            "with, so it was not asked again."
        ),
        "ja": (
            "広げた候補(テーブル{picked}個)が最初に尋ねたテーブルと同じだったため、"
            "再度尋ねませんでした。"
        ),
    },
    "retry_same_tables_within": {
        "ko": (
            "넓힌 후보(테이블 {picked}개) 중 한도 안에 드는 것이 처음 물은 테이블과 같아 "
            "다시 묻지 않았습니다."
        ),
        "en": (
            "Of the widened candidates ({picked} tables), those within the limit were the same "
            "as the tables first asked with, so it was not asked again."
        ),
        "ja": (
            "広げた候補(テーブル{picked}個)のうち上限内に収まるものが最初に尋ねたテーブルと"
            "同じだったため、再度尋ねませんでした。"
        ),
    },
    "no_simpler_way": {
        "ko": (
            "더 단순하게 계산할 수 있는 등록 지표나 집계 테이블이 있는지 테이블 {tables}개로 "
            "넓혀 다시 확인했지만, 답을 구하지 못했습니다."
        ),
        "en": (
            "Asked again over {tables} tables, in case a registered metric or a summary table "
            "makes this calculation simpler. It could not be answered."
        ),
        "ja": (
            "より単純に計算できる登録済みの指標や集計テーブルがないか、テーブル{tables}個に広げて"
            "再確認しましたが、答えは得られませんでした。"
        ),
    },
    "retry_failed": {
        "ko": "넓힌 재시도(테이블 {tables}개)도 답하지 못했습니다{why}",
        "en": "The widened retry ({tables} tables) did not answer either{why}",
        "ja": "広げた再試行(テーブル{tables}個)でも回答できませんでした{why}",
    },
    "retry_failed_within": {
        "ko": (
            "넓힌 재시도(테이블 {tables}개, 후보 {picked}개 중 한도 안에 드는 것만)도 "
            "답하지 못했습니다{why}"
        ),
        "en": (
            "The widened retry ({tables} tables, only those of {picked} candidates within the "
            "limit) did not answer either{why}"
        ),
        "ja": (
            "広げた再試行(テーブル{tables}個、候補{picked}個のうち上限内に収まるもののみ)でも"
            "回答できませんでした{why}"
        ),
    },
}


# The tables an option's description names at most; the rest are counted ("외 43개").
SHOWN_TABLES = 3


_QUOTE = {"ja": "「{}」", "ko": "'{}'", "en": "'{}'"}
_LIST = {"ja": "、", "ko": ", ", "en": ", "}


def quoted_words(words: list[str], language: str | None = None) -> str:
    """`words`, each quoted and listed as the reader's language writes them ('a', 'b';
    「a」、「b」)."""
    language = language or READER.get()
    quote = _QUOTE.get(language, _QUOTE["ko"])
    return _LIST.get(language, _LIST["ko"]).join(quote.format(w) for w in words)


def listed(names: list[str], *, most: int = SHOWN_TABLES, language: str | None = None) -> str:
    """`names` as an option says them: the first `most`, the rest counted. A service
    holding 46 tables named every one in its option (2026-11-29)."""
    names = list(dict.fromkeys(n for n in names if n))
    shown = ", ".join(names[:most])
    if len(names) > most:
        shown += asked("more_values", options="", count=str(len(names) - most), language=language)
    return shown


def asked(
    kind: str, *, options: str, word: str = "", language: str | None = None, **parts: str
) -> str:
    """The question back of `kind`, in `language` (default: the reader's, READER); `parts`:
    the other words its sentence is said with."""
    said = _SAID[kind]
    return said.get(language or READER.get(), said["ko"]).format(
        word=word, options=options, **parts
    )


# The language of a field written for the reader, as the schema a model fills says it: the one
# reader_payload names, and Korean where it says nothing.
IN_READER_LANGUAGE = "reader_language가 있으면 그 언어로, 없으면 한국어로"


def reader_payload() -> dict[str, Any]:
    """What a model request says of the reader's language, beside the question: nothing
    for a Korean question (the prompts' examples are Korean); for another, the language
    every word to the reader is written in. A prompt's rule alone was followed now and then
    (2026-12-03: English questions asked back in Korean)."""
    language = READER.get()
    if language == "ko" or language not in LANGUAGE_NAMES:
        return {}
    name = LANGUAGE_NAMES[language][0]
    return {
        "reader_language": {
            "language": name,
            "rule": (
                f"The question is asked in {name}. Write every word meant for the reader in "
                f"{name}: reasons, questions back and their options, labels and output column "
                "names. Values the data or the documents hold stay as they are written."
            ),
        }
    }
