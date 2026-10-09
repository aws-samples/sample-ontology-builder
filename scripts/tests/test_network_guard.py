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


def test_a_module_that_makes_a_client_as_it_is_collected_has_no_profile_either(tmp_path):
    """Collection imports a module before any fixture runs: a profile the machine does not
    have (CI has none) must not fail it, nor one it has reach it."""
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).parents[2]
    module = tmp_path / "test_client_at_import.py"
    module.write_text(
        "import boto3\n"
        "CLIENT = boto3.client('sts', region_name='ap-northeast-2')\n\n"
        "def test_collected():\n"
        "    assert CLIENT is not None\n",
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["AWS_PROFILE"] = "no-such-profile-anywhere"
    env["PYTHONPATH"] = str(root)
    # The root conftest as the suite loads it, before any module is collected.
    done = subprocess.run(
        [
            *(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "conftest"),
            *("--rootdir", str(tmp_path), str(module)),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-2000:]
