"""Public API failure contracts for private connection management."""

MANAGEMENT_LEASE_SECONDS = 60


class ManagementUnavailable(RuntimeError):
    def __init__(
        self, message: str = "Management is unavailable.", *, uncertain: bool = False
    ) -> None:
        self.uncertain = uncertain
        super().__init__(message)


class ManagementBusy(RuntimeError):
    def __init__(self, retry_after: int = 2) -> None:
        self.retry_after = retry_after
        super().__init__("MCP connection management is busy for this account.")
