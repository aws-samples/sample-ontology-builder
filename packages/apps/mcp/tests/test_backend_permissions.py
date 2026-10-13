"""Exercise the real AWS-backed MCP assembly and inspect the requests it actually makes."""

import asyncio
import json
from datetime import UTC, datetime

import boto3
import httpx
import pytest
from botocore.client import BaseClient
from mcp_contract.client import McpCallError
from moto import mock_aws

from application.knowledge.knowledge_store import KnowledgeVersion
from application.projects.repository import Project
from application.questions.question_intake import QuestionInput
from application.settings import Settings
from knoria_api.auth import Principal
from knoria_api.mcp_backend import backend
from knoria_api.mcp_bridge import project_client
from knoria_mcp.remote import create_app, private_api
from packages.apps.mcp.tests.test_remote import Tokens


@pytest.mark.parametrize("transport", ["remote", "embedded"])
def test_deployed_mcp_intake_uses_only_its_narrow_operations(monkeypatch, auth_config, transport):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="mcp-permissions",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        api = backend(
            Settings(
                auth_mode="dev",
                table_name="mcp-permissions",
                artifact_bucket="mcp-artifacts",
                document_bucket="mcp-documents",
                document_vector_index_arn=(
                    "arn:aws:s3vectors:ap-northeast-2:123456789012:bucket/mcp/index/documents"
                ),
                question_function_name="mcp-questions",
                stop_questions=True,
            )
        )
        now = datetime.now(UTC)
        api.state.projects.create(Project("alpha", "Alpha", "", now, now), "alice")
        version = KnowledgeVersion(
            project_id="alpha",
            version=1,
            created_at=now,
            origin="fixture",
            applied="approved",
            snapshot_key="snapshot",
            ontology_key="ontology",
            mapping_key="mapping",
            tables=0,
            joins=0,
            metrics=0,
            valid_metrics=0,
        )
        api.state.knowledge.put_version(version)
        api.state.knowledge.activate(version, None)
        assert not hasattr(api.state, "analysis_starter")
        assert not hasattr(api.state, "document_starter")
        assert not hasattr(api.state, "project_eraser")
        private = private_api(api, auth_config)
        paths = private.openapi()["paths"]
        assert paths and all("delete" not in methods for methods in paths.values())
        assert not any(path.endswith("/members") for path in paths)
        assert "post" not in paths["/projects"]

        calls, transactions = [], []
        original = BaseClient._make_api_call

        def guarded(client, operation, parameters):
            service = client.meta.service_model.service_name
            calls.append((service, operation))
            assert service not in {"glue", "sts", "stepfunctions", "bedrock", "bedrock-runtime"}
            if service == "lambda":
                assert operation == "Invoke" and parameters["FunctionName"] == "mcp-questions"
                assert set(json.loads(parameters["Payload"])) == {
                    "action",
                    "project_id",
                    "question_id",
                }
                assert json.loads(parameters["Payload"])["action"] == "ask"
                return {"StatusCode": 202}
            assert service == "dynamodb"  # a small intake needs no S3 body at all
            assert parameters.get("TableName", "mcp-permissions") == "mcp-permissions"
            assert operation in {"GetItem", "PutItem", "UpdateItem", "TransactWriteItems"}
            if operation == "TransactWriteItems":
                actions = {next(iter(item)) for item in parameters["TransactItems"]}
                assert actions <= {"Put", "Update"}
                transactions.append(actions)
            return original(client, operation, parameters)

        monkeypatch.setattr(BaseClient, "_make_api_call", guarded)

        async def scenario():
            if transport == "embedded":
                async with project_client(api, Principal("alice", "alice"), "alpha") as client:
                    for index in range(3):
                        if index < 2:
                            assert (await client.ask(QuestionInput(question="Amount?")))[
                                "status"
                            ] == "running"
                        else:
                            with pytest.raises(McpCallError) as refused:
                                await client.ask(QuestionInput(question="Amount?"))
                            assert refused.value.status == 429
                return
            app = create_app(api=api, config=auth_config, token_verifier=Tokens(auth_config))
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="https://knoria.example",
                    headers={
                        "Authorization": "Bearer alice",
                        "Accept": "application/json, text/event-stream",
                    },
                ) as client,
            ):
                for index in range(3):
                    response = await client.post(
                        "/api/mcp",
                        json={
                            "jsonrpc": "2.0",
                            "id": index + 1,
                            "method": "tools/call",
                            "params": {
                                "name": "ask",
                                "arguments": {"project_id": "alpha", "question": "Amount?"},
                            },
                        },
                    )
                    result = response.json()["result"]
                    assert bool(result.get("isError")) == (index == 2), result
                    if index == 2:
                        assert "429" in str(result)

        asyncio.run(scenario())
        assert calls.count(("lambda", "Invoke")) == 2
        assert transactions and set.union(*transactions) == {"Put", "Update"}
