from datetime import UTC, datetime

import pytest

from application.documents.document_store import save_analysis, save_segment
from application.projects.access import Role
from application.projects.repository import Project
from application.settings import Settings
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence, Segment
from core.query.firewall import DataScope
from knoria_api.app import create_app
from knoria_api.auth import Principal, Unauthenticated
from knoria_mcp.auth import AuthConfig


class HeaderAuthenticator:
    def authenticate(self, authorization):
        scheme, _, user = authorization.partition(" ")
        if scheme != "Bearer" or not user:
            raise Unauthenticated("missing")
        return Principal(user, user)


def no_translation(items, base):
    """Writes no form. Without it a version would be translated by the model, in a thread
    that outlives the test (and its network guard)."""
    from core.knowledge.translate import Batch

    return Batch()


@pytest.fixture
def api_app():
    app = create_app(
        Settings(auth_mode="dev"),
        authenticator=HeaderAuthenticator(),
        translate_fn=no_translation,
    )
    now = datetime.now(UTC)
    app.state.projects.create(Project("alpha", "Alpha", "", now, now), "alice")
    app.state.projects.create(Project("beta", "Beta", "", now, now), "bob")
    app.state.projects.add_member("alpha", "limited", Role.VIEWER)
    app.state.projects.set_scope("alpha", "limited", DataScope(tables=frozenset({"shop.sales"})))
    for project, owner in (("alpha", "alice"), ("beta", "bob")):
        document = Document(
            id="policy",
            project_id=project,
            name=f"{project}-policy.pdf",
            media_type="application/pdf",
            uploaded_by=owner,
            uploaded_at=now,
            status="analyzed",
            segments=3,
            analysis_version=1,
            sha256=project * 8,
            file_version=f"original-{project}",
            summary="Refund rules",
            concepts={"policy": 1},
        )
        app.state.documents.put(document)
        for index, text in enumerate(
            [
                f"{project} source. Refunds are allowed within seven days.",
                "Fees follow the stated schedule.",
                "Contact the operations team.",
            ]
        ):
            save_segment(
                app.state.document_files,
                project,
                document.id,
                Segment(
                    index=index, kind="page", page=index + 1, title=f"Policy {index + 1}", text=text
                ),
            )
        quote = "Refunds are allowed within seven days."
        start = len(f"{project} source. ")
        save_analysis(
            app.state.document_files,
            DocumentAnalysis(
                project_id=project,
                document_id="policy",
                version=1,
                created_at=now,
                model="test",
                prompt_version="test",
                summary="Refund rules",
                statements=[
                    DocumentStatement(
                        id="s1",
                        kind="rule",
                        text=quote,
                        evidence=Evidence(
                            segment=0, quote=quote, start=start, end=start + len(quote)
                        ),
                    )
                ],
            ),
        )
    return app


@pytest.fixture
def auth_config():
    return AuthConfig(
        issuer="https://issuer.example/pool",
        resource_url="https://knoria.example/api/mcp",
        client_id="mcp-client",
        scope="knoria/mcp",
        allowed_origins=("http://localhost:6274",),
    )
