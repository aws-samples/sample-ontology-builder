"""No test reaches the network: every test runs with fake AWS credentials and no profile
(a machine's own are never what a test asks with), and a connection to anywhere but this
machine fails loudly. A test that must call out says so (@pytest.mark.network)."""

import os
import socket

import boto3
import pytest


def test_a_test_asks_aws_with_fake_credentials_and_no_profile():
    assert os.environ["AWS_ACCESS_KEY_ID"] == "testing"
    assert "AWS_PROFILE" not in os.environ and "AWS_BEARER_TOKEN_BEDROCK" not in os.environ


def test_a_call_to_aws_outside_moto_fails_at_the_connection():
    sts = boto3.client("sts", region_name="ap-northeast-2")
    with pytest.raises(Exception, match="network is closed to tests"):
        sts.get_caller_identity()


def test_this_machine_is_reachable():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    with socket.create_connection(server.getsockname(), timeout=1):
        pass
    server.close()
