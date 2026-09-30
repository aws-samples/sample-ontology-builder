"""scripts/deploy_env_check.py: a deploy with no AWS profile is refused before AWS is asked,
so a machine without ~/.config/knoria/aws.env cannot deploy as whatever credentials it has."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    import deploy_env_check
finally:
    sys.path.pop(0)


def test_with_no_profile_the_deploy_is_refused_before_aws_is_asked(monkeypatch, capsys):
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setattr(deploy_env_check, "_worker_env", lambda: 1 / 0)

    assert deploy_env_check.main() == 1
    assert "AWS_PROFILE" in capsys.readouterr().out
