from application.questions.agent_loop import system
from application.questions.agent_words import leaks, names_read, untrusted

READ = [
    {"role": "user", "content": [{"text": "AU 정의가 뭐야"}]},
    {
        "role": "user",
        "content": [
            {
                "toolResult": {
                    "toolUseId": "call-1",
                    "status": "success",
                    "content": [
                        {
                            "text": untrusted(
                                {
                                    "metrics": [
                                        {
                                            "id": "knoria_source_ab12.users.active_user_count",
                                            "label": "활성 사용자 수",
                                            "table": "shop.users",
                                            "computes": "count_distinct(id)",
                                        }
                                    ],
                                    "documents": [
                                        {"id": "policy", "name": "운영_정책.txt", "media_type": "x"}
                                    ],
                                    "columns": [{"name": "day"}, {"name": "user_id"}],
                                }
                            )
                        }
                    ],
                }
            }
        ],
    },
]


def test_the_names_a_turn_read_are_its_identifiers_not_words_or_document_names():
    assert names_read(READ) == {
        "knoria_source_ab12.users.active_user_count",
        "shop.users",
        "user_id",
    }


def test_the_words_say_which_internal_names_slipped_through_each_once():
    text = (
        "AU는 `knoria_source_ab12.users.active_user_count`(shop.users에서 "
        "count_distinct(id))일 수 있습니다. 지식 버전 8, user_id를 셉니다."
    )
    assert leaks(text, names_read(READ)) == [
        "knoria_source_ab12.users.active_user_count",
        "shop.users",
        "user_id",
        "count_distinct",
        "지식 버전 8",
    ]


def test_words_in_labels_and_document_names_are_not_flagged():
    text = (
        "**활성 사용자 수**는 하루 동안 접속한 서로 다른 사용자 수입니다. "
        "「운영_정책.txt」과 refund_policy.PDF 문서에 따르면 환불은 7일 이내, "
        "3.5% 수수료가 붙습니다. DAU, e.g."
    )
    assert leaks(text, names_read(READ)) == []


def test_the_system_prompt_asks_for_labels_markdown_and_an_ask_back_over_a_guess():
    words = system()[0]["text"]
    assert "labels" in words and "Never write metric, table, column" in words
    # A definition is asked back with choice buttons; a calculation is the engine's to ask.
    assert "Never guess a shared default" in words and "Ask with clarify (kind term)" in words
    assert "Never write the candidates as a list in prose asking which one" in words
    assert "pass it to ask, even when one of its words matches no definition" in words
    assert "Markdown" in words and "No headings, tables, code or HTML" in words
