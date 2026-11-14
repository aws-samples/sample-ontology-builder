"""Observe the actual provider request, after forced-tool/language transformations."""

import time
from typing import Any

from adapters.models.prompt_cache import request_with_ttl
from adapters.models.provider_budget import provider_call
from core.model_budget import has_budget
from core.query.execution_trace import model_input, observing, span, start_span

RUNS_AS = {
    "ObservedClient": ("api", "worker", "answerer", "steward"),
    "ObservedStreamingClient": ("answerer",),
}


class ObservedClient:
    def __init__(self, client: Any) -> None:
        self.client = client

    def __getattr__(self, name: str) -> Any:
        return getattr(self.client, name)

    def table_pick_cache_key(self, request: dict[str, Any]) -> Any:
        from core.query.table_pick_cache import digest

        meta = getattr(self.client, "meta", None)
        config = getattr(meta, "config", None)
        settings = {
            "endpoint": getattr(meta, "endpoint_url", None),
            "region": getattr(meta, "region_name", None),
            "config": {
                name: getattr(config, name, None)
                for name in ("region_name", "signature_version", "retries", "read_timeout")
            },
        }
        return self.client, digest([settings, request_with_ttl(request)])

    def converse(self, **request: Any) -> Any:
        request = request_with_ttl(request)
        with provider_call(self.client, request) as finish:
            response = self._converse(request)
            finish(response)
            return response

    def _converse(self, request: dict[str, Any]) -> Any:
        if not observing():
            return self.client.converse(**request)
        with span("model", **model_input(request)) as record:
            response = self.client.converse(**request)
            record["usage"] = response.get("usage")  # missing is unknown, never zero
            record["provider"] = {
                k: response.get("ResponseMetadata", {}).get(k)
                for k in ("RequestId", "RetryAttempts")
            }
            record["stop"] = response.get("stopReason")
            return response


class ObservedStreamingClient(ObservedClient):
    def converse_stream(self, **request: Any) -> Any:
        request = request_with_ttl(request)
        if not observing() and not has_budget():
            return self.client.converse_stream(**request)
        started = time.monotonic()
        record, finish = start_span("model_stream", **model_input(request))
        config = getattr(getattr(self.client, "meta", None), "config", None)
        if config is not None:
            record["transport"] = {
                "connect_timeout": config.connect_timeout,
                "read_timeout": config.read_timeout,
                "total_max_attempts": (config.retries or {}).get("total_max_attempts"),
            }
        record["phase"] = "opening"
        try:
            with provider_call(self.client, request) as paid:
                response = self.client.converse_stream(**request)
        except BaseException as error:
            finish(error)
            raise
        source = response["stream"]
        record["connect_ms"] = round((time.monotonic() - started) * 1000, 3)
        record["phase"] = "streaming"

        class Events:
            def __iter__(self) -> Any:
                try:
                    for event in source:
                        if "contentBlockDelta" in event:
                            if "first_token_ms" not in record:
                                record["first_token_ms"] = round(
                                    (time.monotonic() - started) * 1000, 3
                                )
                            # Measure the text channel separately from reasoning/tool deltas.
                            # Validation and UI delivery happen later; never record content.
                            text = event["contentBlockDelta"].get("delta", {}).get("text")
                            if isinstance(text, str) and text and "first_text_ms" not in record:
                                record["first_text_ms"] = round(
                                    (time.monotonic() - started) * 1000, 3
                                )
                        if "messageStop" in event:
                            record["stop"] = event["messageStop"].get("stopReason")
                        if "metadata" in event:
                            record["usage"] = event["metadata"].get("usage")
                        if any(k.endswith("Exception") for k in event):
                            finish(RuntimeError())
                        yield event
                    finish(None)
                except BaseException as error:
                    finish(error)
                    raise
                finally:
                    source.close()
                    paid({"usage": record["usage"]} if record.get("usage") else None)

            def close(self) -> None:
                try:
                    source.close()
                finally:
                    # Safe even when called by the event loop rather than its worker.
                    record["closed"] = True
                    finish(InterruptedError())
                    paid({"usage": record["usage"]} if record.get("usage") else None)

        return response | {"stream": Events()}
