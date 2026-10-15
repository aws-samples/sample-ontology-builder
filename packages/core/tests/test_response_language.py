from concurrent.futures import ThreadPoolExecutor

from core.response_language import ResponseLanguageClient, StreamingResponseLanguageClient


def test_language_is_request_local_and_does_not_modify_question_or_shared_prompt():
    class Client:
        def converse(self, **request):
            return request

        converse_stream = converse

    original = {
        "system": [{"text": "Shared instructions"}],
        "messages": [{"role": "user", "content": [{"text": "한국어 질문"}]}],
    }
    client = Client()
    with ThreadPoolExecutor() as pool:
        en, ja = list(
            pool.map(
                lambda language: ResponseLanguageClient(client, language).converse(**original),
                ["en", "ja"],
            )
        )
    assert "English" in en["system"][-1]["text"]
    assert "Japanese" in ja["system"][-1]["text"]
    assert en["messages"] == ja["messages"] == original["messages"]
    assert original["system"] == [{"text": "Shared instructions"}]
    streamed = StreamingResponseLanguageClient(client, "ja").converse_stream(**original)
    assert streamed["system"] == ja["system"]
    changed = ResponseLanguageClient(ResponseLanguageClient(client, "en"), "ja").converse(
        **original
    )
    assert changed["system"] == ja["system"]
