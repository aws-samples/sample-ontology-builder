"""The API's call of the provisioner for a new DB user's secret (adapters.execution
.connection_calls): the password goes as CloudFront encrypted it, and a value the
provisioner could not read comes back as the refusal the API says."""

import io
import json

import pytest

from adapters.execution import connection_calls
from application.projects.connection_service import ConnectionRefused


class Lambda:
    def __init__(self, answer: dict):
        self.answer, self.invoked = answer, []

    def invoke(self, **kwargs):
        self.invoked.append(kwargs)
        return {"StatusCode": 200, "Payload": io.BytesIO(json.dumps(self.answer).encode())}


def provisioner(monkeypatch, answer: dict):
    function = Lambda(answer)
    monkeypatch.setattr(connection_calls.boto3, "client", lambda service: function)
    return connection_calls.LambdaProvisioner("knoria-apne2-conn-provisioner"), function


def test_the_secret_is_asked_at_once_with_the_password_as_cloudfront_encrypted_it(monkeypatch):
    made, function = provisioner(monkeypatch, {"status": "provisioning", "error": ""})
    made.secret("p1", "c0ffee12", "reader", "AYADeK+ciphertext/==")
    [call] = function.invoked
    assert "InvocationType" not in call  # at once: its answer is waited for
    assert json.loads(call["Payload"]) == {
        "op": "secret",
        "project_id": "p1",
        "connection_id": "c0ffee12",
        "username": "reader",
        "encrypted_password": "AYADeK+ciphertext/==",
    }


def test_a_password_the_provisioner_could_not_read_is_refused_as_it_said(monkeypatch):
    made, _ = provisioner(monkeypatch, {"status": "refused", "code": "password_unreadable"})
    with pytest.raises(ConnectionRefused) as refused:
        made.secret("p1", "c0ffee12", "reader", "hunter2")
    assert refused.value.code == "password_unreadable"
