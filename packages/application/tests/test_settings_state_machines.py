"""A deployed process is given each state machine by name, its ARN's common part once: the
setting reads the whole ARN; one given whole, or none, is as it was."""

from application.settings import Settings

PREFIX = "arn:aws:states:ap-northeast-2:123456789012:stateMachine:"


def test_a_named_state_machine_reads_as_its_arn(monkeypatch):
    monkeypatch.setenv("KNORIA_STATE_MACHINE_PREFIX", PREFIX)
    monkeypatch.setenv("KNORIA_ANALYSIS_STATE_MACHINE_ARN", "Analysis1EFE71")
    monkeypatch.setenv("KNORIA_DOCUMENT_QUEUE_DISPATCHER_ARN", f"{PREFIX}Whole")
    settings = Settings(auth_mode="dev")
    assert settings.analysis_state_machine_arn == f"{PREFIX}Analysis1EFE71"
    assert settings.document_queue_dispatcher_arn == f"{PREFIX}Whole"
    assert settings.csv_import_state_machine_arn == ""


def test_without_a_prefix_a_value_is_as_given(monkeypatch):
    monkeypatch.delenv("KNORIA_STATE_MACHINE_PREFIX", raising=False)
    monkeypatch.setenv("KNORIA_ANALYSIS_STATE_MACHINE_ARN", "arn:aws:states:x")
    assert Settings(auth_mode="dev").analysis_state_machine_arn == "arn:aws:states:x"
