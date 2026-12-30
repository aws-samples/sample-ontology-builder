import json
import re
from pathlib import Path

import pytest

from core.query.notes import KO, Note, note

WEB_KO = Path(__file__).parents[2] / "apps/web/src/i18n/locales/ko/notes.ts"


def _web_messages(text: str) -> dict[str, str]:
    """code -> message of the web's Korean notes (a TS object of nested keys)."""
    found: dict[str, str] = {}
    path: list[str] = []
    pending: str | None = None
    for line in text.splitlines():
        line = line.strip()
        if pending is not None:
            found[".".join([*path, pending])] = _string(line.rstrip(","))
            pending = None
            continue
        if opened := re.fullmatch(r"(\w+): \{", line):
            path.append(opened[1])
        elif line in {"},", "}"} and path:
            path.pop()
        elif leaf := re.fullmatch(r"(\w+): (['\"].*['\"]),?", line):
            found[".".join([*path, leaf[1]])] = _string(leaf[2])
        elif alone := re.fullmatch(r"(\w+):", line):
            pending = alone[1]
        elif inline := re.fullmatch(r"(\w+): \{ (.*) \},?", line):
            for key, value in re.findall(
                r"(\w+): ('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")", inline[2]
            ):
                found[".".join([*path, inline[1], key])] = _string(value)
    return found


def _string(literal: str) -> str:
    if literal.startswith("'"):
        literal = '"' + literal[1:-1].replace('\\"', '"').replace('"', '\\"') + '"'
    return json.loads(literal)


def test_the_web_says_every_note_the_core_says_in_the_same_korean():
    web = _web_messages(WEB_KO.read_text(encoding="utf-8"))
    ours = {code: re.sub(r"\{(\w+)\}", r"{{\1}}", text) for code, text in KO.items()}
    assert web == ours


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_what_a_documents_rule_did_is_said_whole_in_each_language(language: str):
    """Of which table, by which document's rule, and what tells the rows it speaks of."""
    web = _web_messages((WEB_KO.parents[1] / language / "notes.ts").read_text(encoding="utf-8"))
    for code, *values in (
        ("document.rows_once", "table", "document", "each"),
        ("document.copies_out", "table", "document"),
        ("document.rows_every", "table", "document"),
        ("document.rows_left_out", "table", "document", "condition"),
        ("document.rows_left_in", "table", "document", "condition"),
    ):
        assert sorted(re.findall(r"\{\{(\w+)\}\}", web[code])) == sorted(values), code
        assert "\u2014" not in web[code], code


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_what_a_document_s_own_case_comes_to_is_said_whole_in_each_language(language: str):
    """Of which word, and both numbers: a reader told of one would take it for the word's."""
    web = _web_messages((WEB_KO.parents[1] / language / "notes.ts").read_text(encoding="utf-8"))
    said = web["figure.document_example_apart"]
    assert sorted(re.findall(r"\{\{(\w+)\}\}", said)) == ["by_rule", "word", "written"]
    assert "\u2014" not in said
    # So is what its definition leaves open, by the questions its owner is asked.
    said = web["figure.document_left_open"]
    assert sorted(re.findall(r"\{\{(\w+)\}\}", said)) == ["asks", "word"]
    assert "\u2014" not in said


def test_a_note_is_its_code_and_values_and_says_itself_in_korean():
    later = note("later.month", n=1)
    said = note("presence.has", measure="재방문", other="sessions", later=later)
    assert said.text == "재방문: sessions에 1달 뒤에 행이 있는 대상만 셌습니다."
    # Stored and read back as it was: phrases stay notes.
    again = Note.model_validate(json.loads(said.model_dump_json()))
    assert again == said and isinstance(again.params["later"], Note)
    # Words as they were written are a text note.
    assert Note.model_validate("모델이 쓴 가정") == note("text", text="모델이 쓴 가정")
    with pytest.raises(ValueError, match="unknown note"):
        note("no.such.code")


def test_a_stored_note_of_a_code_this_release_does_not_know_reads_as_its_words():
    # A newer release's note, stored with the words it said then: read back as those words.
    stored = {
        "code": "rows_in.later_code",
        "params": {"other": "payments", "unit": {"code": "unit.later", "params": {}, "text": "주"}},
        "text": "payments의 행은 기간과 상관없이 모두 봤습니다.",
    }
    read = Note.model_validate(json.loads(json.dumps(stored)))
    assert read == note("text", text="payments의 행은 기간과 상관없이 모두 봤습니다.")
    assert read.text == stored["text"]
    # Inside a note this release knows, the phrase it does not know is its words too.
    outer = Note.model_validate(
        {"code": "presence.has", "params": {"measure": "재방문", "other": "s", "later": stored}}
    )
    assert outer.params["later"] == note("text", text=stored["text"])
    # A note made here of a code nobody knows is a mistake, not words.
    with pytest.raises(ValueError, match="unknown note"):
        Note(code="no.such.code", params={"other": "payments"})
    with pytest.raises(ValueError, match="unknown note"):
        Note.model_validate({"code": "no.such.code", "params": {}})


def test_the_web_knows_a_group_of_no_value_by_the_words_the_core_shows_it_in():
    """The screen tells the shown NO_VALUE by its Korean words (answer-columns.isNoValue:
    the ko project locale's answer.noValue, in parentheses) to say it in the reader's."""
    from core.query.shown_values import NO_VALUE

    project = (WEB_KO.parent / "project.ts").read_text()
    assert re.search(r"noValue: '([^']+)'", project)[1] == NO_VALUE.strip("()")
