"""Public OAuth clients inherit the MCP client's login policy, never the web client's.

IAM grants client create/delete on the whole user pool (it cannot name client IDs), so the
only clients this may create or remove are the ones named with CLIENT_NAME_PREFIX: never
the web sign-in client nor the shared MCP client."""

import boto3
import httpx

RUNS_AS = {"CognitoMcpClientIssuer": ("api",)}


class CognitoMcpClientIssuer:
    def __init__(
        self, user_pool_id: str, template_client_id: str, region: str, resource_url: str
    ) -> None:
        self.pool = user_pool_id
        self.template = template_client_id
        self.client = boto3.client("cognito-idp", region_name=region)
        self.resource_url = resource_url

    def create(self, name: str) -> str:
        from urllib.parse import urlsplit

        from application.mcp_connections import CLIENT_NAME_PREFIX
        from application.refusals import Refused

        if not name.startswith(CLIENT_NAME_PREFIX):
            raise ValueError("Project MCP clients are named with their prefix.")
        resource = urlsplit(self.resource_url)
        metadata = httpx.get(
            f"{resource.scheme}://{resource.netloc}/.well-known/oauth-protected-resource{resource.path}",
            timeout=10,
            follow_redirects=False,
        )
        if metadata.status_code != 200 or metadata.json().get("knoria_project_scopes") is not True:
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
        from application.mcp_connections import CLIENT_NAME_PREFIX

        if client_id == self.template:
            raise ValueError("The shared MCP client cannot be removed.")
        found = self.client.describe_user_pool_client(UserPoolId=self.pool, ClientId=client_id)
        if not str(found["UserPoolClient"].get("ClientName", "")).startswith(CLIENT_NAME_PREFIX):
            raise ValueError("Only project MCP clients made here can be removed.")
        self.client.delete_user_pool_client(UserPoolId=self.pool, ClientId=client_id)
