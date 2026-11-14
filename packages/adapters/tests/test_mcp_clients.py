from types import SimpleNamespace

import pytest

from adapters.mcp_clients import CognitoMcpClientIssuer
from application.refusals import Refused


class Cognito:
    def __init__(self, branding_fails=False):
        self.created = []
        self.deleted = []
        self.branding_fails = branding_fails
        self.others = {"web-client": "knoria-web"}
        self.template = {
            "UserPoolId": "pool",
            "ClientId": "template",
            "ClientName": "original",
            "AllowedOAuthScopes": ["openid", "knoria/access"],
            "AllowedOAuthFlows": ["code"],
            "AllowedOAuthFlowsUserPoolClient": True,
            "CallbackURLs": ["http://localhost:4402/mcp/callback"],
            "AccessTokenValidity": 15,
            "EnableTokenRevocation": True,
        }
        fields = (set(self.template) - {"ClientId"}) | {"GenerateSecret"}
        self.meta = SimpleNamespace(
            service_model=SimpleNamespace(
                operation_model=lambda _: SimpleNamespace(
                    input_shape=SimpleNamespace(members=fields)
                ),
            )
        )

    def describe_user_pool_client(self, **body):
        made = {"new-client": self.created[-1]["ClientName"]} if self.created else {}
        made.update(self.others)
        if body["ClientId"] in made:
            return {
                "UserPoolClient": {
                    "ClientId": body["ClientId"],
                    "ClientName": made[body["ClientId"]],
                }
            }
        return {"UserPoolClient": self.template}

    def create_user_pool_client(self, **body):
        self.created.append(body)
        return {"UserPoolClient": {"ClientId": "new-client"}}

    def create_managed_login_branding(self, **body):
        assert body == {
            "UserPoolId": "pool",
            "ClientId": "new-client",
            "UseCognitoProvidedValues": True,
        }
        if self.branding_fails:
            raise RuntimeError("branding unavailable")

    def delete_user_pool_client(self, **body):
        self.deleted.append(body["ClientId"])


def issuer(monkeypatch, client, supported=True):
    monkeypatch.setattr("adapters.mcp_clients.boto3.client", lambda *a, **kw: client)
    monkeypatch.setattr("adapters.mcp_clients.project_scopes_advertised", lambda url: supported)
    return CognitoMcpClientIssuer("pool", "template", "region", "https://knoria.example/api/mcp")


def test_project_clients_inherit_the_public_mcp_login_policy(monkeypatch):
    client = Cognito()
    create = issuer(monkeypatch, client)
    assert create.create("knoria-projects-restricted") == "new-client"
    body = client.created[0]
    assert body["GenerateSecret"] is False
    assert body["ClientName"] == "knoria-projects-restricted"
    assert "ClientId" not in body
    for key in ["AllowedOAuthScopes", "AllowedOAuthFlows", "CallbackURLs", "AccessTokenValidity"]:
        assert body[key] == client.template[key]
    assert client.deleted == []


def test_no_client_is_issued_until_the_remote_server_enforces_project_scopes(monkeypatch):
    client = Cognito()
    create = issuer(monkeypatch, client, supported=False)
    with pytest.raises(Refused):
        create.create("knoria-projects-restricted")
    assert not client.created


def test_an_incomplete_client_is_removed_but_the_template_is_never_deleted(monkeypatch):
    client = Cognito(branding_fails=True)
    create = issuer(monkeypatch, client)
    with pytest.raises(RuntimeError):
        create.create("knoria-projects-restricted")
    assert client.deleted == ["new-client"]
    with pytest.raises(ValueError):
        create.delete("template")
    assert client.deleted == ["new-client"]


def test_only_clients_it_named_are_ever_created_or_removed(monkeypatch):
    client = Cognito()
    create = issuer(monkeypatch, client)
    with pytest.raises(ValueError):
        create.create("knoria-web")
    assert not client.created
    # The web sign-in client shares the user pool (and the IAM grant): never removed.
    with pytest.raises(ValueError):
        create.delete("web-client")
    assert client.deleted == []


def test_a_client_already_gone_counts_as_deleted_and_other_failures_still_raise(monkeypatch):
    from botocore.exceptions import ClientError

    def missing(code):
        def call(**_):
            raise ClientError({"Error": {"Code": code, "Message": "x"}}, "DescribeUserPoolClient")

        return call

    client = Cognito()
    create = issuer(monkeypatch, client)
    client.describe_user_pool_client = missing("ResourceNotFoundException")
    create.delete("knoria-projects-gone")
    # Gone between the check and the deletion (a concurrent revoke): deleted as well.
    client = Cognito()
    client.others["raced"] = "knoria-projects-raced"
    client.delete_user_pool_client = missing("ResourceNotFoundException")
    issuer(monkeypatch, client).delete("raced")
    client = Cognito()
    client.describe_user_pool_client = missing("AccessDeniedException")
    with pytest.raises(ClientError):
        issuer(monkeypatch, client).delete("knoria-projects-denied")
    assert client.deleted == []
