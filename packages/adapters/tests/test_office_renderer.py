"""The renderer Lambda as the worker calls it (adapters.execution.office_renderer)."""

from datetime import UTC, datetime

from adapters.execution import lambdas, office_renderer
from core.documents.model import Document

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


class Files:
    def __init__(self) -> None:
        self.signed: list[tuple] = []

    def view_url(self, key, expires_s, version=None):
        self.signed.append(("get", key, version, expires_s))
        return f"https://docs.s3.ap-northeast-2.amazonaws.com/{key}?get"

    def upload_url(self, key, media_type, expires_s, size=None):
        self.signed.append(("put", key, media_type, expires_s))
        return f"https://docs.s3.ap-northeast-2.amazonaws.com/{key}?put"

    def read(self, key, version=None):
        return b"%PDF-" if key.endswith(".pdf") else b"PK"


def document(media_type: str, name: str) -> Document:
    return Document(
        id="d1",
        project_id="p1",
        name=name,
        media_type=media_type,
        uploaded_by="alice",
        uploaded_at=datetime.now(UTC),
        file_version="v9",
    )


def test_the_renderer_is_given_signed_links_for_this_document_alone(monkeypatch):
    calls = []
    monkeypatch.setattr(
        lambdas, "call", lambda name, event, read_timeout: calls.append(event) or {"reader": "r1"}
    )
    files = Files()
    render = office_renderer.lambda_renderer("renderer", files)
    rendered = render(document(PPTX, "회의.pptx"), 3)
    [event] = calls
    # No bucket, key or credentials of its own: links to read the original and write its PDF.
    assert set(event) == {"suffix", "source_url", "rendered_url"}
    assert event["suffix"] == ".pptx"
    assert files.signed == [
        ("get", "projects/p1/documents/d1/original/회의.pptx", "v9", 600),
        ("put", "projects/p1/documents/d1/content/v0003/rendered.pdf", "application/pdf", 600),
    ]
    assert rendered.pdf == b"%PDF-" and rendered.reader == "r1" and rendered.native is None


def test_an_old_office_format_is_also_given_where_its_modern_form_goes(monkeypatch):
    calls = []
    monkeypatch.setattr(
        lambdas, "call", lambda name, event, read_timeout: calls.append(event) or {"reader": "r1"}
    )
    files = Files()
    rendered = office_renderer.lambda_renderer("renderer", files)(
        document("application/vnd.ms-powerpoint", "회의.ppt"), 1
    )
    assert "converted_url" in calls[0]
    assert files.signed[-1][:3] == (
        "put",
        "projects/p1/documents/d1/content/v0001/converted.pptx",
        PPTX,
    )
    assert rendered.native == b"PK" and rendered.native_media_type == PPTX
    assert office_renderer.lambda_renderer("", files) is None
