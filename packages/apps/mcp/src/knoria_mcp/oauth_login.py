"""Browser login transactions and consent; upstream and downstream OAuth state never mix."""

import base64
import hashlib
import hmac
import secrets
from collections.abc import Callable
from typing import Any, Literal, Protocol

from mcp.server.auth.provider import AuthorizationParams, construct_redirect_uri

from application.mcp_oauth.connections import (
    AuditContext,
    ConcurrentState,
    Record,
    Scope,
    audit_change,
    owner_key,
)
from application.mcp_oauth.state import Change, Key, Snapshot, StateStore
from application.mcp_oauth.tokens import SCOPE, Tokens, secret_digest
from application.projects.access import Role, require
from application.projects.repository import ProjectRepository
from core.languages import LANGUAGES, Language
from knoria_mcp.oauth_clients import Clients, RegisteredClient, metadata_hash

FLOW_SECONDS = 600
SESSION_SECONDS = 1800


class Cipher(Protocol):
    def encrypt(self, value: dict[str, Any], transaction_id: str) -> str: ...
    def decrypt(self, value: str, transaction_id: str) -> dict[str, Any]: ...


class LoginIdentity(Record):
    subject: str
    username: str
    revision: int | None = None
    auth_time: int


class IdentityProvider(Protocol):
    def authorize_url(
        self, state: str, nonce: str, challenge: str, language: str = "en"
    ) -> str: ...
    def identity(self, code: str, verifier: str, nonce: str) -> LoginIdentity: ...


class BrowserSession(Record):
    start_flow_digest: str | None = None
    csrf_digest: str | None = None
    owner: str | None = None
    expires_at: int


class LoginFlow(Record):
    client_id: str
    client_name: str
    client_source: Literal["first_party", "cimd", "dcr"] = "dcr"
    client_metadata: dict[str, Any] | None = None
    client_metadata_hash: str
    redirect_uri: str
    external_state: str | None
    challenge: str
    resource: str
    expires_at: int
    stage: Literal["start", "login", "consent", "complete", "denied"] = "start"
    browser_digest: str | None = None
    session_digest: str | None = None
    csrf_digest: str | None = None
    login_secrets: str | None = None
    upstream_digest: str | None = None
    upstream_started_at: int | None = None
    owner: str | None = None
    language: Language = "en"
    owner_label: str | None = None
    project_hint: str | None = None


class BadLogin(Exception):
    pass


def flow_key(raw: str) -> Key:
    return Key(f"FLOW#{secret_digest(raw)}")


def session_key(raw: str) -> Key:
    return Key(f"SESSION#{secret_digest(raw)}")


class Logins:
    def __init__(
        self,
        store: StateStore,
        tokens: Tokens,
        clients: Clients,
        projects: ProjectRepository,
        identity: IdentityProvider,
        cipher: Cipher,
        now: Callable[[], int],
        origin: str,
    ) -> None:
        self.store, self.tokens, self.clients, self.projects = store, tokens, clients, projects
        self.identity, self.cipher, self.now, self.origin = identity, cipher, now, origin

    def create(
        self,
        client: RegisteredClient,
        params: AuthorizationParams,
        *,
        language: Language = "en",
        project_hint: str | None = None,
        browser_slot: int = 0,
    ) -> str:
        if params.resource != self.tokens.resource or set(params.scopes or []) != {SCOPE}:
            raise BadLogin
        if params.state is not None and len(params.state) > 2048:
            raise BadLogin
        if len(params.code_challenge) != 43:
            raise BadLogin
        if browser_slot not in range(8):
            raise BadLogin
        raw = f"{browser_slot}." + secrets.token_urlsafe(32)
        flow = LoginFlow(
            client_id=client.client_id,
            client_name=client.client_name or client.client_id,
            client_source=(
                "first_party"
                if client.client_id in self.clients.first_party_ids
                else "cimd"
                if client.client_id.startswith("https://")
                else "dcr"
            ),
            client_metadata_hash=metadata_hash(client),
            client_metadata=client.model_dump(mode="json"),
            redirect_uri=str(params.redirect_uri),
            external_state=params.state,
            challenge=params.code_challenge,
            resource=params.resource,
            expires_at=self.now() + FLOW_SECONDS,
            language=language,
            project_hint=project_hint if project_hint and len(project_hint) <= 240 else None,
        )
        if not self.store.commit(
            [Change(flow_key(raw), None, flow.model_dump(mode="json"), flow.expires_at)]
        ):
            raise ConcurrentState
        return f"{self.origin}/oauth/mcp/consent?flow={raw}"

    def bind_browser(self, raw_flow: str) -> str:
        snapshot, flow = self.flow(raw_flow)
        if flow.stage != "start" or flow.browser_digest is not None:
            raise BadLogin
        secret = secrets.token_urlsafe(32)
        bound = flow.model_copy(update={"browser_digest": secret_digest(secret)})
        if not self.store.commit(
            [Change(snapshot.key, snapshot.version, bound.model_dump(mode="json"), flow.expires_at)]
        ):
            raise ConcurrentState
        return secret

    @staticmethod
    def _browser(flow: LoginFlow, cookie: str) -> None:
        if (
            not cookie
            or not flow.browser_digest
            or not hmac.compare_digest(flow.browser_digest, secret_digest(cookie))
        ):
            raise BadLogin

    def flow(self, raw: str) -> tuple[Snapshot, LoginFlow]:
        snapshot = self.store.read(flow_key(raw))
        if snapshot is None:
            raise BadLogin
        flow = LoginFlow.model_validate(snapshot.value)
        if flow.expires_at <= self.now() or flow.stage in {"complete", "denied"}:
            raise BadLogin
        return snapshot, flow

    def _session(self, raw: str) -> tuple[Snapshot, BrowserSession]:
        snapshot = self.store.read(session_key(raw))
        if snapshot is None:
            raise BadLogin
        session = BrowserSession.model_validate(snapshot.value)
        if session.expires_at <= self.now():
            raise BadLogin
        return snapshot, session

    def view(self, raw_flow: str, cookie: str | None) -> tuple[LoginFlow, str, str]:
        """Returns a fresh form token without replacing the authorize browser binding."""
        snapshot, flow = self.flow(raw_flow)
        if flow.stage not in {"start", "login", "consent"}:
            raise BadLogin
        if flow.stage == "start":
            if cookie is not None:
                self._browser(flow, cookie)
            cookie, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            session = BrowserSession(
                expires_at=flow.expires_at,
                start_flow_digest=secret_digest(raw_flow),
                csrf_digest=secret_digest(csrf),
            )
            if not self.store.commit(
                [
                    Change(
                        session_key(cookie),
                        None,
                        session.model_dump(mode="json"),
                        session.expires_at,
                    )
                ]
            ):
                raise ConcurrentState
            # A passive link preview cannot invalidate another browser's start form.
            # The first explicit POST atomically claims the flow and rotates this secret.
            return flow, cookie, csrf
        if (
            not cookie
            or not flow.session_digest
            or not hmac.compare_digest(flow.session_digest, secret_digest(cookie))
        ):
            raise BadLogin
        _, session = self._session(cookie)
        if flow.stage == "consent" and (not flow.owner or session.owner != flow.owner):
            raise BadLogin
        changes = []
        csrf = secrets.token_urlsafe(32)
        updated = flow.model_copy(
            update={"session_digest": secret_digest(cookie), "csrf_digest": secret_digest(csrf)}
        )
        changes.append(
            Change(snapshot.key, snapshot.version, updated.model_dump(mode="json"), flow.expires_at)
        )
        if not self.store.commit(changes):
            raise ConcurrentState
        return updated, cookie, csrf

    def _form(
        self, raw_flow: str, cookie: str, csrf: str, stage: str
    ) -> tuple[Snapshot, LoginFlow, Snapshot, BrowserSession]:
        snapshot, flow = self.flow(raw_flow)
        session_snapshot, session = self._session(cookie)
        if flow.stage != stage:
            raise BadLogin
        if stage == "start":
            if (
                not session.start_flow_digest
                or not session.csrf_digest
                or not hmac.compare_digest(session.start_flow_digest, secret_digest(raw_flow))
                or not hmac.compare_digest(session.csrf_digest, secret_digest(csrf))
            ):
                raise BadLogin
        elif (
            flow.session_digest is None
            or flow.csrf_digest is None
            or not hmac.compare_digest(flow.session_digest, secret_digest(cookie))
            or not hmac.compare_digest(flow.csrf_digest, secret_digest(csrf))
        ):
            raise BadLogin
        return snapshot, flow, session_snapshot, session

    def begin(
        self,
        raw_flow: str,
        cookie: str,
        csrf: str,
        context: AuditContext,
        *,
        start_nonce: str | None = None,
        language: str | None = None,
    ) -> tuple[str, str]:
        _, current = self.flow(raw_flow)
        if current.stage not in {"start", "login"}:
            raise BadLogin
        if current.stage == "start":
            self._browser(current, cookie)
        credential = (start_nonce or "") if current.stage == "start" else cookie
        snapshot, flow, prior_session, _ = self._form(raw_flow, credential, csrf, current.stage)
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        encrypted = self.cipher.encrypt(
            {"nonce": nonce, "verifier": verifier}, secret_digest(raw_flow)
        )
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        # The language the person chose on the page carries to Cognito and the consent step.
        chosen = language if language is not None and language in LANGUAGES else flow.language
        redirect = self.identity.authorize_url(state, nonce, challenge, language=chosen)
        new_cookie = secrets.token_urlsafe(32)
        new_session = BrowserSession(expires_at=self.now() + SESSION_SECONDS)
        updated = flow.model_copy(
            update={
                "stage": "login",
                "language": chosen,
                "upstream_started_at": self.now(),
                "login_secrets": encrypted,
                "csrf_digest": None,
                "upstream_digest": secret_digest(state),
                "session_digest": secret_digest(new_cookie),
            }
        )
        if not self.store.commit(
            [
                Change(
                    snapshot.key, snapshot.version, updated.model_dump(mode="json"), flow.expires_at
                ),
                Change(
                    Key(f"UPSTREAM#{secret_digest(state)}"),
                    None,
                    {"flow": raw_flow, "expires_at": flow.expires_at},
                    flow.expires_at,
                ),
                Change(prior_session.key, prior_session.version, None),
                Change(
                    session_key(new_cookie),
                    None,
                    new_session.model_dump(mode="json"),
                    new_session.expires_at,
                ),
                audit_change(self.now(), context, "login.started", None),
            ]
        ):
            raise ConcurrentState
        return redirect, new_cookie

    def callback(
        self, state: str, code: str, cookie: str, context: AuditContext
    ) -> tuple[str, str]:
        upstream, raw_flow, snapshot, flow, previous = self._callback_flow(state, cookie)
        if not flow.login_secrets:
            raise BadLogin
        values = self.cipher.decrypt(flow.login_secrets, secret_digest(raw_flow))
        identity = self.identity.identity(code, str(values["verifier"]), str(values["nonce"]))
        if (
            flow.upstream_started_at is None
            or identity.auth_time < flow.upstream_started_at - 30
            or identity.auth_time > self.now() + 30
        ):
            raise BadLogin
        owner = identity.subject
        if not owner or len(owner) > 240:
            raise BadLogin
        account_snapshot, account = self.tokens.connections.owner(owner)
        if not account.active:
            raise BadLogin
        revision_audits: list[Change] = []
        if account.upstream_revision is not None and identity.revision is not None:
            if identity.revision < account.upstream_revision:
                raise BadLogin
            if identity.revision != account.upstream_revision:
                revision_audits.append(
                    audit_change(
                        self.now(),
                        context,
                        "owner.identity_changed",
                        None,
                        owner=owner,
                        owner_epoch=account.epoch + 1,
                        affected_connections=(*account.connections, *account.previous_connections),
                        reason="upstream_revision",
                    )
                )
                account = account.model_copy(
                    update={
                        "epoch": account.epoch + 1,
                        "connections": (),
                        "previous_connections": (),
                    }
                )
        new_cookie = secrets.token_urlsafe(32)
        session = BrowserSession(owner=owner, expires_at=self.now() + SESSION_SECONDS)
        updated = flow.model_copy(
            update={
                "stage": "consent",
                "owner": owner,
                "owner_label": identity.username[:240],
                "session_digest": secret_digest(new_cookie),
                "login_secrets": None,
                "upstream_digest": None,
            }
        )
        if not self.store.commit(
            [
                Change(
                    snapshot.key, snapshot.version, updated.model_dump(mode="json"), flow.expires_at
                ),
                Change(previous.key, previous.version, None),
                Change(
                    session_key(new_cookie),
                    None,
                    session.model_dump(mode="json"),
                    session.expires_at,
                ),
                Change(upstream.key, upstream.version, None),
                Change(
                    owner_key(owner),
                    account_snapshot.version if account_snapshot else None,
                    account.model_copy(
                        update={
                            "upstream_username": identity.username,
                            "upstream_revision": identity.revision,
                            "identity_checked_at": self.now(),
                        }
                    ).model_dump(mode="json"),
                ),
                *revision_audits,
                audit_change(
                    self.now(),
                    context.model_copy(update={"actor_type": "user", "actor_id": owner}),
                    "login.completed",
                    None,
                    owner=owner,
                ),
            ]
        ):
            raise ConcurrentState
        return raw_flow, new_cookie

    def callback_flow(self, state: str) -> str:
        upstream = self.store.read(Key(f"UPSTREAM#{secret_digest(state)}"))
        if upstream is None or int(upstream.value["expires_at"]) <= self.now():
            raise BadLogin
        return str(upstream.value["flow"])

    def _callback_flow(
        self, state: str, cookie: str
    ) -> tuple[Snapshot, str, Snapshot, LoginFlow, Snapshot]:
        raw = self.callback_flow(state)
        upstream = self.store.read(Key(f"UPSTREAM#{secret_digest(state)}"))
        snapshot, flow = self.flow(raw)
        if (
            upstream is None
            or flow.stage != "login"
            or not flow.login_secrets
            or flow.upstream_digest != secret_digest(state)
            or not flow.session_digest
            or not hmac.compare_digest(flow.session_digest, secret_digest(cookie))
        ):
            raise BadLogin
        session, _ = self._session(cookie)
        return upstream, raw, snapshot, flow, session

    def fail_callback(
        self, state: str, cookie: str, context: AuditContext, *, denied: bool = False
    ) -> str:
        upstream, _, snapshot, flow, session = self._callback_flow(state, cookie)
        failed = flow.model_copy(
            update={
                "stage": "denied",
                "login_secrets": None,
                "upstream_digest": None,
                "csrf_digest": None,
            }
        )
        if not self.store.commit(
            [
                Change(
                    snapshot.key, snapshot.version, failed.model_dump(mode="json"), flow.expires_at
                ),
                Change(upstream.key, upstream.version, None),
                Change(session.key, session.version, None),
                audit_change(self.now(), context, "login.failed", None),
            ]
        ):
            raise ConcurrentState
        params = {"error": "access_denied" if denied else "server_error", "iss": self.origin}
        if flow.external_state is not None:
            params["state"] = flow.external_state
        return construct_redirect_uri(flow.redirect_uri, **params)

    def consent(
        self,
        raw_flow: str,
        cookie: str,
        csrf: str,
        scope: Scope,
        context: AuditContext,
    ) -> str:
        snapshot, flow, _, session = self._form(raw_flow, cookie, csrf, "consent")
        if not flow.owner or session.owner != flow.owner:
            raise BadLogin
        client = (
            self.clients.validate(RegisteredClient.model_validate(flow.client_metadata))
            if flow.client_metadata
            else self.clients.get(flow.client_id, fetch_allowed=False)
        )
        if client is None or metadata_hash(client) != flow.client_metadata_hash:
            raise BadLogin
        for project_id in scope.project_ids:
            require(self.projects, project_id, flow.owner, Role.VIEWER)
        completed = flow.model_copy(update={"stage": "complete", "csrf_digest": None})
        code = self.tokens.approve(
            flow.owner,
            flow.client_id,
            flow.redirect_uri,
            flow.challenge,
            scope,
            context.model_copy(update={"actor_type": "user", "actor_id": flow.owner}),
            consent_changes=[
                Change(
                    snapshot.key,
                    snapshot.version,
                    completed.model_dump(mode="json"),
                    flow.expires_at,
                )
            ],
            client_name=flow.client_name,
            client_source=flow.client_source,
            client_metadata=client.model_dump(mode="json"),
        )
        parameters = {"code": code, "iss": self.origin}
        if flow.external_state is not None:
            parameters["state"] = flow.external_state
        return construct_redirect_uri(flow.redirect_uri, **parameters)

    def deny(
        self,
        raw_flow: str,
        cookie: str,
        csrf: str,
        context: AuditContext,
        *,
        start_nonce: str | None = None,
    ) -> str:
        snapshot, flow = self.flow(raw_flow)
        if flow.stage == "start":
            self._browser(flow, cookie)
        credential = (start_nonce or "") if flow.stage == "start" else cookie
        self._form(raw_flow, credential, csrf, flow.stage)
        denied = flow.model_copy(update={"stage": "denied", "csrf_digest": None})
        if not self.store.commit(
            [
                Change(
                    snapshot.key, snapshot.version, denied.model_dump(mode="json"), flow.expires_at
                ),
                audit_change(
                    self.now(), context, "connection.consent_denied", None, owner=flow.owner
                ),
            ]
        ):
            raise ConcurrentState
        parameters = {"error": "access_denied", "iss": self.origin}
        if flow.external_state is not None:
            parameters["state"] = flow.external_state
        return construct_redirect_uri(flow.redirect_uri, **parameters)
