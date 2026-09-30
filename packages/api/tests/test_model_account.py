"""scripts/model_account.py: a Bedrock API key in the environment is dropped before the
model is asked, and the account the profile answers as is said."""

import os
import sys
from pathlib import Path

import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
from model_account import KEY, as_profile


@pytest.mark.parametrize("held", [True, False])
def test_the_model_is_asked_as_the_profile_with_no_bedrock_key_left(
    monkeypatch, capsys, tmp_path, held
):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.delenv("AWS_REGION", raising=False)
    config = tmp_path / "config"
    config.write_text("[profile operator]\naws_access_key_id = a\naws_secret_access_key = b\n")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(config))
    monkeypatch.setenv("AWS_PROFILE", "operator")
    if held:
        monkeypatch.setenv(KEY, "a-key-of-another-account")
    else:
        monkeypatch.delenv(KEY, raising=False)
    with mock_aws():
        account = as_profile()
    assert KEY not in os.environ
    said = capsys.readouterr().err
    assert f"model asked as account {account}" in said
    assert ("dropped" in said) == held


def test_with_no_profile_the_model_is_not_asked(monkeypatch):
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with pytest.raises(SystemExit, match="AWS_PROFILE"):
        as_profile()
