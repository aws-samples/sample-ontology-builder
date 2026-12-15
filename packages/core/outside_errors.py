"""What a failure of an outside system says, read without its SDK. The adapters raise the
AWS SDK's own errors (botocore's ClientError, BotoCoreError); core and application, which
import no SDK (docs/engineering/architecture.md), read them by what they carry: a service's answer
carries its error code and message (`response["Error"]`), the SDK's own failures (a
connection lost, a read timed out) are botocore's classes, named."""


def error_code(error: BaseException) -> str | None:
    """The code a service answered a call with (NoSuchKey, AccessDenied, ...): a
    ClientError's; None for any other error."""
    response = getattr(error, "response", None)
    if not isinstance(response, dict):
        return None
    code = response.get("Error", {}).get("Code")
    return code if isinstance(code, str) else None


def error_message(error: BaseException) -> str:
    """What a service said with its error code ("" for any other error)."""
    response = getattr(error, "response", None)
    if not isinstance(response, dict):
        return ""
    message = response.get("Error", {}).get("Message", "")
    return message if isinstance(message, str) else ""


def answered(error: BaseException) -> bool:
    """A service answered the call with an error (botocore's ClientError)."""
    return error_code(error) is not None


def sdk_failed(error: BaseException, *kinds: str) -> bool:
    """The SDK itself failed the call, no answer read: botocore's BotoCoreError, or (kinds
    named) one of those of its classes (ReadTimeoutError, ConnectionError), a subclass too."""
    names = kinds or ("BotoCoreError",)
    return any(
        c.__module__.startswith("botocore") and c.__name__ in names for c in type(error).__mro__
    )
