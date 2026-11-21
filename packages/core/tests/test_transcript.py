"""A recording read from its transcript (core.documents.transcript)."""

import json

from core.documents.prepare import prepare
from core.documents.transcript import TRANSCRIPT_TYPES, clock, transcript_segments


class Talk:
    """A transcript as Amazon Transcribe writes it: words with their times and speakers."""

    def __init__(self, language: str = "ko-KR") -> None:
        self.language, self.items, self.at = language, [], 0.0

    def say(self, speaker: str, words: str, *, each: float = 0.4, then: str = ".") -> Talk:
        for word in words.split():
            self.items.append(
                {
                    "type": "pronunciation",
                    "start_time": f"{self.at:.2f}",
                    "end_time": f"{self.at + each:.2f}",
                    "speaker_label": speaker,
                    "alternatives": [{"confidence": "0.98", "content": word}],
                }
            )
            self.at += each + 0.1
        if then:
            self.items.append({"type": "punctuation", "alternatives": [{"content": then}]})
        return self

    def pause(self, seconds: float) -> Talk:
        self.at += seconds
        return self

    def json(self) -> bytes:
        results = {"language_code": self.language, "items": self.items}
        return json.dumps({"results": results}).encode()


def test_each_turn_is_a_line_with_when_it_starts_and_who_speaks():
    talk = Talk().say("spk_0", "이번 회의를 시작하겠습니다")
    talk.say("spk_1", "강남점 매출은 5% 늘었습니다")
    [segment] = prepare("회의.mp3", TRANSCRIPT_TYPES["audio"], talk.json()).segments
    assert segment.kind == "audio" and segment.start_s == 0.0
    assert segment.text == (
        "[00:00 S1] 이번 회의를 시작하겠습니다.\n[00:01 S2] 강남점 매출은 5% 늘었습니다."
    )
    # Each line knows when it is said: a quote's moment is its line's.
    assert [(b.start_s, b.end_s) for b in segment.blocks] == [(0.0, 1.4), (1.5, 3.4)]
    assert segment.title == "00:00-00:03"


def test_a_pause_or_a_long_monologue_starts_a_new_line_and_a_long_talk_new_segments():
    talk = Talk().say("spk_0", "첫 안건입니다").pause(4).say("spk_0", "다음 안건입니다")
    lines = transcript_segments(talk.json(), "audio")[0].text.splitlines()
    assert [line.split("]")[0] for line in lines] == ["[00:00 S1", "[00:05 S1"]

    monologue = Talk()
    for _ in range(40):  # about 1.5 s a sentence: a minute of one speaker
        monologue.say("spk_0", "매출이 늘었습니다 이어서")
    lines = transcript_segments(monologue.json(), "video")[0].text.splitlines()
    assert len(lines) == 2  # lined at a sentence's end once it ran 30 s

    hours = Talk()
    for _ in range(200):  # ten minutes in turns
        hours.say("spk_0", "가 " * 5).say("spk_1", "나 " * 5)
    segments = transcript_segments(hours.json(), "audio")
    assert len(segments) > 2
    assert all(s.end_s - s.start_s <= 180 for s in segments)
    assert [s.index for s in segments] == list(range(len(segments)))
    assert segments[1].start_s >= segments[0].end_s


def test_unspaced_languages_and_unlabelled_speakers_read_as_spoken():
    talk = Talk("ja-JP")
    talk.items = [
        {"type": "pronunciation", "start_time": "0.0", "end_time": "0.3",
         "alternatives": [{"content": "売上"}]},
        {"type": "pronunciation", "start_time": "0.3", "end_time": "0.6",
         "alternatives": [{"content": "です"}]},
        {"type": "punctuation", "alternatives": [{"content": "。"}]},
    ]  # fmt: skip
    [segment] = transcript_segments(talk.json(), "audio")
    assert segment.text == "[00:00] 売上です。"
    assert clock(3725) == "1:02:05"
    assert transcript_segments(json.dumps({"results": {"items": []}}).encode(), "audio") == []
