"""A request a flow refuses (no such project, no right to it, a question not waiting for an
answer): what to say and the HTTP status it is answered with. application raises it,
having no web framework of its own; the apps answer it as they answer their own refusals
(the API: `{"detail": ...}` with that status, as FastAPI answers an HTTPException; the
answerer and the steward: an error event with both)."""


class Refused(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(status_code, detail)
        self.status_code = status_code
        self.detail = detail
