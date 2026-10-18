"""Reserve each SDK HTTP attempt, including retries whose usage was lost."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from typing import Any

from botocore.client import BaseClient

from core.model_budget import begin_model_call, has_budget

_attempt: ContextVar[Callable[[], None] | None] = ContextVar("model_http_attempt", default=None)
_registration_lock = Lock()


def before_send(**_kwargs: Any) -> None:
    start = _attempt.get()
    if start is not None:
        start()


@contextmanager
def provider_call(client: Any, request: dict[str, Any]) -> Iterator[Callable[[Any], None]]:
    if not has_budget() or not isinstance(client, BaseClient):
        complete = begin_model_call(request)
        try:
            yield complete
        except BaseException:
            complete(None)
            raise
        return

    # The handler is inert outside this invocation's context, including other
    # threads sharing the SDK client. Registration does not change retry policy.
    with _registration_lock:
        client.meta.events.register(
            "before-send.bedrock-runtime", before_send, unique_id="knoria-model-budget"
        )
    pending: Callable[[Any], None] | None = None

    def start() -> None:
        nonlocal pending
        if pending is not None:
            pending(None)  # Previous HTTP attempt may have incurred provider cost.
            pending = None
        pending = begin_model_call(request)  # May refuse before the next HTTP send.

    def finish(response: Any) -> None:
        if pending is not None:
            pending(response)

    token = _attempt.set(start)
    try:
        yield finish
    except BaseException:
        finish(None)
        raise
    finally:
        _attempt.reset(token)
