"""Public OAuth clients inherit the MCP client's login policy, never the web client's.

IAM grants client create/delete on the whole user pool (it cannot name client IDs), so the
only clients this may create or remove are the ones named with CLIENT_NAME_PREFIX: never
the web sign-in client nor the shared MCP client."""

import json
import urllib.request
from urllib.parse import urlsplit

import boto3
from botocore.exceptions import ClientError

RUNS_AS = {"CognitoMcpClientIssuer": ("api",)}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def project_scopes_advertised(resource_url: str) -> bool:
    """Whether the remote MCP server says it enforces project scopes (its protected-resource
    metadata), read without following a redirect. The standard library, as the adapters
    bundle carries no HTTP client of its own."""
    resource = urlsplit(resource_url)
    url = (
        f"{resource.scheme}://{resource.netloc}/.well-known/oauth-protected-resource{resource.path}"
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(url, timeout=10) as response:
            return bool(
                response.status == 200
                and json.loads(response.read()).get("knoria_project_scopes") is True
            )
    except OSError, ValueError:
        return False


class CognitoMcpClientIssuer:
    def __init__(
        self, user_pool_id: str, template_client_id: str, region: str, resource_url: str
    ) -> None:
        self.pool = user_pool_id
        self.template = template_client_id
        self.client = boto3.client("cognito-idp", region_name=region)
        self.resource_url = resource_url

    def create(self, name: str) -> str:
        from application.mcp_connections import CLIENT_NAME_PREFIX
        from application.refusals import Refused

        if not name.startswith(CLIENT_NAME_PREFIX):
            raise ValueError("Project MCP clients are named with their prefix.")
        if not project_scopes_advertised(self.resource_url):
            raise Refused(503, "프로젝트별 MCP 접근 제한이 아직 배포되지 않았습니다.")
        template = self.client.describe_user_pool_client(
            UserPoolId=self.pool, ClientId=self.template
        )["UserPoolClient"]
        if template.get("ClientSecret"):
            raise ValueError("MCP requires a public client.")
        fields = set(
            self.client.meta.service_model.operation_model(
                "CreateUserPoolClient"
            ).input_shape.members
        )
        body = {key: value for key, value in template.items() if key in fields}
        body.update(UserPoolId=self.pool, ClientName=name, GenerateSecret=False)
        made: str = self.client.create_user_pool_client(**body)["UserPoolClient"]["ClientId"]
        try:
            self.client.create_managed_login_branding(
                UserPoolId=self.pool, ClientId=made, UseCognitoProvidedValues=True
            )
        except Exception:
            self.delete(made)
            raise
        return made

    def delete(self, client_id: str) -> None:
        """A client already gone (ResourceNotFound) is deleted: a revoke asked again after
        it stopped past this step finishes the rest."""
        from application.mcp_connections import CLIENT_NAME_PREFIX

        if client_id == self.template:
            raise ValueError("The shared MCP client cannot be removed.")
        try:
            found = self.client.describe_user_pool_client(UserPoolId=self.pool, ClientId=client_id)
            if not str(found["UserPoolClient"].get("ClientName", "")).startswith(
                CLIENT_NAME_PREFIX
            ):
                raise ValueError("Only project MCP clients made here can be removed.")
            self.client.delete_user_pool_client(UserPoolId=self.pool, ClientId=client_id)
        except ClientError as error:
            if error.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
