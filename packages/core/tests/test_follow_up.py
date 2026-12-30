"""Whether a turn reads on from the turns before it (query/follow_up.py): a follow-up
refers back, opens with a connective or leaves out what it asks of; an unrelated later
question does none of these. Who the person says they are and their bracketed labels
are no words of the question here."""

import pytest

from core.query.follow_up import own_words, refers_back


@pytest.mark.parametrize(
    "turn",
    [
        "2024년 이전은?",
        "Alpha도",
        "그럼 패치는",
        "I am user-0042. What about the EU ones?",
        "그 기기들의 최근 패치 날짜는 언제야?",
        "Show me those devices by model",
        "では先月は?",
        # A Japanese sentence has no space before the next.
        "東京の店舗を担当しています。では、大阪の店舗の先月の売上はいくらでしたか。",
        "방금 결과를 모델별로 나눠줘",
    ],
)
def test_a_follow_up_reads_on(turn):
    assert refers_back(turn)


@pytest.mark.parametrize(
    "turn",
    [
        "Critical 취약점 노출 단말 중 보안 이슈가 접수된 단말 있어? 번호랑 같이. (abc-test-07)",
        "I am user-0042. Which licenses use at least 95% of their purchased seats?",
        "지난달 신규 가입 고객사 수와 그 중 활성 고객사 비율을 알려줘",
        "List the devices whose last patch is older than the previous month",
    ],
)
def test_an_unrelated_question_does_not(turn):
    assert not refers_back(turn)


def test_the_asker_and_a_label_are_no_words_of_the_question():
    assert own_words("I am user-0042. 단말 수 (abc-test-07)") == "단말 수"
    # A model code in capitals is a value, never a label.
    assert "(NX-C321N)" in own_words("모델 (NX-C321N) 단말 수")
