"""A stack resource is found on any page of the stack, not only the first 100."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from stack_resources import stack_resource


class Pages:
    def __init__(self, *pages):
        self.pages, self.asked = pages, []

    def get_paginator(self, name):
        assert name == "list_stack_resources"
        return self

    def paginate(self, **kwargs):
        self.asked.append(kwargs)
        for page in self.pages:
            yield {"StackResourceSummaries": page}


def resource(logical, physical, kind="AWS::Lambda::Function"):
    return {"LogicalResourceId": logical, "PhysicalResourceId": physical, "ResourceType": kind}


FIRST = [resource(f"Thing{i}", f"thing-{i}", "AWS::SQS::Queue") for i in range(100)]


def test_a_function_on_a_later_page_is_found():
    client = Pages(FIRST, [resource("OperatorWorkerB1A4", "Knoria-App-OperatorWorker-x")])
    assert stack_resource("AWS::Lambda::Function", "OperatorWorker", client) == (
        "Knoria-App-OperatorWorker-x"
    )
    assert client.asked == [{"StackName": "Knoria-App"}]


def test_the_type_tells_a_function_from_its_log_group():
    client = Pages(
        [
            resource("OperatorWorkerLogs29C6", "/aws/lambda/op", "AWS::Logs::LogGroup"),
            resource("OperatorWorkerB1A4", "op-fn"),
        ]
    )
    assert stack_resource("AWS::Logs::LogGroup", "OperatorWorker", client) == "/aws/lambda/op"
    assert stack_resource("AWS::Lambda::Function", "OperatorWorker", client) == "op-fn"


@pytest.mark.parametrize("found", [0, 2])
def test_none_or_several_is_an_error_naming_the_count(found):
    client = Pages(FIRST, [resource(f"AnalysisWorker{i}", f"w{i}") for i in range(found)])
    with pytest.raises(LookupError, match=f"{found} AWS::Lambda::Function resources"):
        stack_resource("AWS::Lambda::Function", "AnalysisWorker", client)
