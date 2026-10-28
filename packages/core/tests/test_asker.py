"""Who the person says they are (query/asker.py): an identifier after "I am" / "저는" /
"私は"; a role, a view and words that name no one are not taken."""

import pytest

from core.query.asker import asked_as_person, asker, stated_asker


@pytest.mark.parametrize(
    ("text", "who"),
    [
        ("I am user-0042. For the device identified by serial hash…", "user-0042"),
        ("I am logged in as ops@example.com.", "ops@example.com"),
        ("저는 user-07입니다. 단말 몇 대야", "user-07"),
        ("私は admin01 です", "admin01"),
        ("I am user-1. Later: I am user-2.", "user-2"),
    ],
)
def test_an_identity_said_is_taken(text, who):
    assert stated_asker(text) == who


@pytest.mark.parametrize(
    "text",
    [
        "I am looking for devices",
        "저는 궁금한데요",
        "So I am 30 years",
        "단말 수",
        # A role or a view is no identity (2026-10-28: read as one, it asked every answer).
        "I'm an admin.",
        "저는 관리자인데 전체 보여줘",
        "저는 슈퍼 관리자입니다",
        "(관리자 계정으로) 라이선스 목록",
        "라이선스를 정렬해서 보여줘. (관리자 계정 기준)",
        "as an admin, list the licenses",
        "私は管理者です",
    ],
)
def test_words_naming_no_one_are_not(text):
    assert stated_asker(text) == ""


def test_the_identity_is_the_answer_s_while_it_is_answered():
    assert asker() == ""
    with asked_as_person(" user-07 "):
        assert asker() == "user-07"
    assert asker() == ""
