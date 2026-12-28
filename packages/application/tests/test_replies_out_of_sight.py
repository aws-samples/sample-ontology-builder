"""What a person replied to a question back is read by what it asked ("yes"), and by every asking
after it. Where they may see one of those no more (answer_scope), the question ends as one whose
question back is not there: no model is told what it asked, nor a reply that says nothing without
it. Synthetic parcels; whose they are is what is kept from the asker."""

import json
import sys
from pathlib import Path

import pytest

from application.questions import question_terms
from application.questions.question_store import AnsweredScope, TermAnswer
from application.refusals import Refused
from core.query.firewall import EVERYTHING, DataScope
from core.query.spec import Clarification, Option

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_join_choices import CLIENTS, COUNTED, PARCELS
from test_relationship_in_words import Talk

WIDE = DataScope(tables=frozenset({CLIENTS, PARCELS}), documents=frozenset({"document:guide"}))
NARROW = DataScope(tables=frozenset({PARCELS}), documents=frozenset({"document:guide"}))
GONE = "되물은 질문을 찾을 수 없습니다."
# A question, a word of it and what is asked back of that, the replies that say nothing without
# it and one that does; another word of it, what is asked of that, and the reply.
SAID = {
    "ko": {
        "question": "최근 무거운 소포는 몇 개야?",
        "word": ("무거운", "'무거운'은 골드 고객이 받은 것을 말하나요?"),
        "options": ("골드가 받은 것", "골드가 보낸 것"),
        "replies": ["네", "두 번째요", "아니요, 7킬로 이상이요"],
        "after": ("최근", "'최근'은 언제부터인가요?", "올해부터요"),
    },
    "en": {
        "question": "How many heavy parcels lately?",
        "word": ("heavy", "Does 'heavy' mean those gold clients got?"),
        "options": ("Those gold clients got", "Those gold clients sent"),
        "replies": ["yes", "The second one", "No, those of 7 kilos or more"],
        "after": ("lately", "Since when is 'lately'?", "this year"),
    },
    "ja": {
        "question": "最近の重い荷物はいくつですか",
        "word": ("重い", "「重い」はゴールド顧客が受け取ったものですか"),
        "options": ("ゴールドの受取", "ゴールドの発送"),
        "replies": ["はい", "2つ目で", "いいえ、7キロ以上です"],
        "after": ("最近", "「最近」はいつからですか", "今年から"),
    },
}
LANGUAGES = [*SAID]


def asks(word: str, question: str, options: tuple[str, ...] = ()) -> dict:
    offered = [Option(label=o, meaning=o) for o in options]
    asking = Clarification(term=word, question=question, reads_as="condition", options=offered)
    return {"answerable": False, "clarify": asking.model_dump(mode="json")}


class Resolves:
    """The model a reply is read by: what it says is what it was asked, as "yes" says it."""

    def __init__(self):
        self.heard = []

    def converse(self, **request):
        given = json.loads(request["messages"][0]["content"][0]["text"])
        self.heard.append(given)
        draft = {"meaning": f"{given['asked']} {given['answer']}"}
        call = {"toolUseId": "r", "name": "record_term", "input": draft}
        return {
            "stopReason": "tool_use",
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


class Kept(Talk):
    """A question that asks back twice, and is then answered; what its asker may see is `scope` as
    each is asked."""

    def __init__(self, language, *specs, options=False):
        said = SAID[language]
        first = asks(*said["word"], said["options"] if options else ())
        counted = {"answerable": True, "measures": [COUNTED]}
        super().__init__(
            language, *(specs or (first, asks(*said["after"][:2]), counted)), reader=Resolves()
        )
        self.question, self.scope = said["question"], WIDE

    @property
    def told(self) -> list[int]:
        """How often a model was asked, to read a reply and to write the question."""
        return [len(self.reader.heard), len(self.writer.asked)]


def said_of(talk: Kept) -> str:
    """All that a model was given of the replies."""
    given = [request.answered for request in talk.writer.asked]
    return json.dumps([given, talk.reader.heard], ensure_ascii=False)


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("reply", [0, 1, 2, "clicked"])
def test_a_reply_is_read_by_no_model_where_what_it_was_asked_is_out_of_sight(reply, language):
    """The scope narrows as the reply is sent: its question back would be refused it (404)."""
    talk = Kept(language, options=reply != 0)
    assert talk.turn().status == "needs_clarification"
    talk.scope, before = NARROW, talk.told
    given = {"option": 1} if reply == "clicked" else {"text": SAID[language]["replies"][reply]}
    with pytest.raises(LookupError) as ended:
        talk.turn(given)
    # The same is said of one that never was: not that anything is kept from them.
    assert (str(ended.value), talk.told) == (GONE, before)


@pytest.mark.parametrize("seen", ["q2", "q1"], ids=["the first of two", "the last of two"])
@pytest.mark.parametrize("language", LANGUAGES)
def test_nor_where_one_of_all_it_was_asked_is(language, seen):
    """Of two it asked back the first was told again with every reply after it, for as long as the
    question went on (2026-12-28). A release before this went on past the first, within less; and
    a person may have seen more when the last was asked than before it and since."""
    said, talk = SAID[language], Kept(language)
    talk.turn()
    assert talk.turn({"text": said["replies"][0]}).clarification.term == said["after"][0]
    kept = talk.store.get("p", seen)
    talk.store.put(kept.model_copy(update={"answered_within": AnsweredScope.of(NARROW)}))
    talk.scope, before = NARROW, talk.told
    with pytest.raises(LookupError, match=GONE):
        talk.turn({"text": said["after"][2]})
    assert talk.told == before


@pytest.mark.parametrize("scope", [WIDE, EVERYTHING], ids=["the same", "more since"])
@pytest.mark.parametrize("language", LANGUAGES)
def test_every_one_of_them_in_sight_is_read_with_the_replies_as_it_was(language, scope):
    said, talk = SAID[language], Kept(language)
    talk.turn()
    talk.turn({"text": said["replies"][0]})
    talk.scope = scope
    assert talk.turn({"text": said["after"][2]}).status == "answered"
    asked, after = said["word"][1], said["after"]
    assert talk.writer.asked[-1].answered == [
        {
            "term": said["word"][0],
            "meaning": f"{asked} {said['replies'][0]}\n«{said['replies'][0]}»",
            "asked": "meaning",
            "replies_to": asked,
        },
        {
            "term": after[0],
            "meaning": f"{after[1]} {after[2]}\n«{after[2]}»",
            "asked": "meaning",
            "replies_to": after[1],
        },
    ]


@pytest.mark.parametrize("language", LANGUAGES)
def test_asked_anew_it_is_asked_back_and_answered_in_what_they_see(language):
    said, counted = SAID[language], {"answerable": True, "measures": [COUNTED]}
    now = asks(said["word"][0], said["after"][1])
    talk = Kept(language, asks(*said["word"]), now, counted)
    talk.turn()
    talk.scope = NARROW
    with pytest.raises(LookupError):
        talk.turn({"text": said["replies"][0]})
    talk.reader.heard.clear()
    del talk.writer.asked[:]
    assert talk.turn().clarification.question == said["after"][1]
    found = talk.turn({"text": said["replies"][2]})
    assert (found.status, found.rows) == ("answered", [["6"]])
    assert said["word"][1] not in said_of(talk)


@pytest.mark.parametrize("before", [False, True], ids=["the last", "one before it"])
def test_one_made_with_a_document_they_may_open_no_more_ends_it_too(before):
    """The last is refused as one whose sources changed, as it was; one before it was read on."""
    talk = Kept("en")
    talk.scope = DataScope(
        tables=WIDE.tables, documents=frozenset({"document:guide", "document:manual"})
    )
    talk.turn()
    if before:
        talk.turn({"text": "yes"})
        kept = talk.store.get("p", "q2")
        talk.store.put(kept.model_copy(update={"answered_within": AnsweredScope.of(WIDE)}))
    talk.scope, heard = WIDE, talk.told
    with pytest.raises(LookupError if before else Refused):
        talk.turn({"text": "yes"})
    assert talk.told == heard


def test_what_ends_it_is_said_to_its_asker_in_words_alone():
    """A refusal was kept as `(409, '...')`, which no screen has the words of."""
    talk = Kept("en")
    talk.runner.scopes = lambda *_: talk.scope
    talk.turn()
    asked = talk.store.get("p", "q1")

    def ended(scope: DataScope) -> str:
        reply = {"question_id": "q1", "text": "yes"}
        again = asked.model_copy(
            update={"id": f"r{len(scope.tables or ())}", "status": "running", "answer": None}
        ).model_copy(update={"term_answer": TermAnswer.model_validate(reply)})
        talk.store.put(again)
        talk.scope = scope
        talk.runner.run({"project_id": "p", "question_id": again.id})
        kept = talk.store.get("p", again.id)
        assert kept.status == "failed" and kept.answer is None
        return kept.error

    assert ended(NARROW) == GONE
    no_document = DataScope(tables=WIDE.tables)
    changed = "답변에 사용한 자료의 버전이나 판단이 바뀌었습니다. 다시 질문해 주세요."
    assert ended(no_document) == changed


def test_a_question_back_served_without_what_it_asked_is_not_there():
    still_asked, talk = question_terms.still_asked, Kept("en")
    bare = talk.turn().model_copy(update={"clarification": None})
    kept = talk.store.get("p", "q1")
    assert still_asked(kept)
    assert still_asked(kept.model_copy(update={"projection_scope": "some"}))
    assert not still_asked(kept.model_copy(update={"withheld": "access.narrowed"}))
    for left in (bare, None):
        assert not still_asked(kept.model_copy(update={"projection_scope": "some", "answer": left}))
        # Nothing of it was left out: it is read as it was.
        assert still_asked(kept.model_copy(update={"answer": left}))
