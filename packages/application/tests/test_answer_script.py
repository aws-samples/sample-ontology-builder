"""A Korean reply's slip into Chinese or Japanese characters (application/questions/
answer_script.py): found against what the turn read, replaced only by Hangul."""

from application.questions.answer_script import material, replaced, replacements, stray_runs

READ = material(
    [
        {"role": "user", "content": [{"text": '"1ee32d7b" 기기가 어느 서비스에 등록돼 있는지'}]},
        {"role": "user", "content": [{"text": "rows: JDAI, JAI (Zeno Asset Intelligence), 青空"}]},
        {"role": "assistant", "content": [{"text": "该기기는"}]},
    ]
)


def test_a_run_nothing_read_holds_is_a_slip_and_a_held_name_or_quote_is_not():
    text = (
        "该기기는 **3개 서비스**에 등록돼 있습니다. "
        "제조사 표기는 青空이고, 문서는 「設定」이라고 씁니다."
    )
    # 青空 is in the tools' results; 「設定」 is quoted; 该 is the model's own.
    assert stray_runs(text, "ko", READ) == ["该"]
    assert stray_runs("該当する기기는 3개 서비스에 등록되어 있습니다.", None, READ) == ["該当する"]
    # Not a Korean reply: nothing is read so.
    assert stray_runs("该设备注册了三个服务。", "ko", READ) == []
    assert stray_runs("該当するデバイスは3つのサービスに登録されています。", "ja", READ) == []


def test_only_hangul_words_for_the_runs_found_replace_them():
    words = replacements(
        {"words": [{"run": "该", "korean": "해당"}, {"run": "其他", "korean": "기타"},
                   {"run": "該当する", "korean": "该当"}]},
        ["该", "該当する"],
    )  # fmt: skip
    assert words == {"该": "해당"}
    assert replaced("该기기는 3개입니다.", words) == "해당 기기는 3개입니다."
    assert replacements(None, ["该"]) == {}


def test_the_loop_repairs_a_slip_with_one_short_call_only_when_one_is_found():
    import asyncio
    from types import SimpleNamespace

    from application.questions.agent_loop import AgentLoop, ModelReply

    class Model:
        def __init__(self):
            self.calls = []

        async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
            self.calls.append((messages, forced))
            words = {"words": [{"run": "该", "korean": "해당"}]}
            return ModelReply(
                content=[{"toolUse": {"toolUseId": "t", "name": "record_hangul", "input": words}}],
                input_tokens=1,
                output_tokens=1,
            )

    loop = object.__new__(AgentLoop)
    loop.model = Model()
    turn = SimpleNamespace(
        id="t1", model_id="m", response_language=None, answer_sections=[],
        messages=[{"role": "user", "content": [{"text": "기기가 어느 서비스에 등록돼 있는지"}]}],
        text="该기기는 **3개 서비스**에 등록돼 있습니다. 서비스 이름은 데이터에 있습니다.",
        model_calls=2, limits=SimpleNamespace(model_calls=3),
        input_tokens=10, output_tokens=5, model_usd=0.5,
    )  # fmt: skip
    slipped = SimpleNamespace(**vars(turn))
    asyncio.run(loop._script_checked(turn))
    assert turn.text.startswith("해당 기기는 **3개 서비스**")
    assert len(loop.model.calls) == 1 and loop.model.calls[0][1] == "record_hangul"
    # It is one of the turn's calls: counted with them, and not made past their limit.
    assert (turn.model_calls, turn.input_tokens, turn.output_tokens) == (3, 11, 6)
    slipped.model_calls = 3
    asyncio.run(loop._script_checked(slipped))
    assert slipped.text.startswith("该") and len(loop.model.calls) == 1
    # A reply with no slip costs no call.
    clean = SimpleNamespace(
        **{**vars(turn), "text": "해당 기기는 3개 서비스에 등록돼 있습니다. 확인했습니다."}
    )
    asyncio.run(loop._script_checked(clean))
    assert len(loop.model.calls) == 1


def test_only_the_slip_in_the_prose_is_replaced_never_its_quoted_or_coded_twin():
    """replaced() once changed the whole reply, so "该" quoted or in code was
    rewritten too. Read and replaced only where it stands outside quotes and code."""
    text = '该기기는 3개 서비스에 등록돼 있습니다. 코드 `该`와 인용 "该"는 원문 그대로입니다.'
    assert stray_runs(text, "ko", READ) == ["该"]
    assert replaced(text, {"该": "해당"}) == (
        '해당 기기는 3개 서비스에 등록돼 있습니다. 코드 `该`와 인용 "该"는 원문 그대로입니다.'
    )
    # A slip only in a quote or in code is no slip.
    assert (
        stray_runs('기기는 3개 서비스에 등록돼 있습니다. 인용 "该"와 코드 `该`.', "ko", READ) == []
    )
