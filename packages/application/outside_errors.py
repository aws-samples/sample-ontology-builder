"""What a failure of an outside system says, read without its SDK. The adapters raise the
AWS SDK's own errors (botocore's ClientError, BotoCoreError); application, which imports
no SDK (docs/ARCHITECTURE.md), reads them by what they carry: a service's answer carries
its error code (`response["Error"]["Code"]`), the SDK's own failures (a connection lost, a
read timed out) are botocore's classes."""


def error_code(error: BaseException) -> str | None:
    """The code a service answered a call with (NoSuchKey, AccessDenied, ...): a
    ClientError's; None for any other error."""
    response = getattr(error, "response", None)
    if not isinstance(response, dict):
        return None
    code = response.get("Error", {}).get("Code")
    return code if isinstance(code, str) else None


def answered(error: BaseException) -> bool:
    """A service answered the call with an error (botocore's ClientError)."""
    return error_code(error) is not None


def sdk_failed(error: BaseException) -> bool:
    """The SDK itself failed the call, no answer read (botocore's BotoCoreError)."""
    return any(
        c.__module__.startswith("botocore") and c.__name__ == "BotoCoreError"
        for c in type(error).__mro__
    )
