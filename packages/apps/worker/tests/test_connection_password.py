"""A new DB user's password as the provisioner reads it (knoria_worker.connection_password):
an AWS Encryption SDK message, as CloudFront's field-level encryption makes one with the
public half of the install's KMS key (here the SDK's raw RSA key: the padding CloudFront
wraps with), read by the SDK and unwrapped by KMS; anything else refused, nothing of the
value logged."""

import base64
import logging
from types import SimpleNamespace

import pytest
from aws_encryption_sdk import CommitmentPolicy, EncryptionSDKClient
from aws_encryption_sdk.exceptions import InvalidKeyIdError
from aws_encryption_sdk.identifiers import Algorithm, EncryptionKeyType, WrappingAlgorithm
from aws_encryption_sdk.internal.crypto.wrapping_keys import WrappingKey
from aws_encryption_sdk.key_providers.base import MasterKeyProvider, MasterKeyProviderConfig
from aws_encryption_sdk.key_providers.raw import RawMasterKey
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from knoria_worker import connection_password
from knoria_worker.connection_password import LONGEST, PasswordKeys, Unreadable

PROVIDER = "knoria-connections"
FIRST, SECOND = "knoria-apne2-conn-password-1", "knoria-apne2-conn-password-2"
ARN = {
    FIRST: "arn:aws:kms:ap-northeast-2:123456789012:key/11111111-aaaa",
    SECOND: "arn:aws:kms:ap-northeast-2:123456789012:key/22222222-bbbb",
}
# Each escape there is: the form's (`+`, `&`, `%`, `=`), base64's, and UTF-8 beyond ASCII.
PASSWORD = "Pä$$ w0rd+/=&%한"
# The suite CloudFront's SDK may write without key commitment, and the SDK's default.
NOT_COMMITTING = Algorithm.AES_256_GCM_IV12_TAG16_HKDF_SHA384_ECDSA_P384
COMMITTING = Algorithm.AES_256_GCM_HKDF_SHA512_COMMIT_KEY_ECDSA_P384


@pytest.fixture(scope="module")
def private():
    return {name: rsa.generate_private_key(public_exponent=65537, key_size=2048) for name in ARN}


class Kms:
    """KMS's Decrypt with an RSA key whose private half it holds (as no one else does)."""

    def __init__(self, private):
        self.private, self.calls = private, []

    def decrypt(self, KeyId, CiphertextBlob, EncryptionAlgorithm):
        self.calls.append((KeyId, EncryptionAlgorithm))
        name = next((name for name, arn in ARN.items() if arn == KeyId), None)
        oaep = padding.OAEP(
            mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None
        )
        try:
            if EncryptionAlgorithm != "RSAES_OAEP_SHA_256":
                raise ValueError(EncryptionAlgorithm)
            plaintext = self.private[name].decrypt(CiphertextBlob, oaep)
        except KeyError, ValueError:
            raise ClientError(
                {"Error": {"Code": "InvalidCiphertextException", "Message": ""}}, "Decrypt"
            ) from None
        return {"KeyId": KeyId, "Plaintext": plaintext, "EncryptionAlgorithm": EncryptionAlgorithm}


@pytest.fixture
def kms(private):
    return Kms(private)


@pytest.fixture
def keys(kms):
    return PasswordKeys(PROVIDER, {FIRST: ARN[FIRST]}, kms)


def public_key(private_key, name: str, provider: str = PROVIDER) -> RawMasterKey:
    """A CloudFront public key: the name it is uploaded by, under the profile's provider ID."""
    return RawMasterKey(
        provider_id=provider,
        key_id=name.encode(),
        wrapping_key=WrappingKey(
            wrapping_algorithm=WrappingAlgorithm.RSA_OAEP_SHA256_MGF1,
            wrapping_key=private_key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            ),
            wrapping_key_type=EncryptionKeyType.PUBLIC,
        ),
    )


class _Several(MasterKeyProvider):
    provider_id = "several"
    _config_class = MasterKeyProviderConfig

    def _new_master_key(self, key_id):
        raise InvalidKeyIdError(key_id)


def sent(password: str) -> bytes:
    """The field as the screen sends it (web lib/connections.ts passwordField)."""
    return base64.urlsafe_b64encode(password.encode()).rstrip(b"=")


def encrypted(plaintext: bytes, *keys: RawMasterKey, algorithm: Algorithm = NOT_COMMITTING) -> str:
    """The field as CloudFront forwards it: an Encryption SDK message, base64 encoded."""
    provider: MasterKeyProvider = keys[0]
    if len(keys) > 1:
        provider = _Several()
        for key in keys:
            provider.add_master_key_provider(key)
    client = EncryptionSDKClient(
        commitment_policy=CommitmentPolicy.REQUIRE_ENCRYPT_REQUIRE_DECRYPT
        if algorithm.is_committing()
        else CommitmentPolicy.FORBID_ENCRYPT_ALLOW_DECRYPT
    )
    message, _ = client.encrypt(source=plaintext, key_provider=provider, algorithm=algorithm)
    return base64.b64encode(message).decode()


@pytest.mark.parametrize("algorithm", [NOT_COMMITTING, COMMITTING])
def test_a_field_cloudfront_encrypted_is_read_back_its_data_key_unwrapped_by_kms(
    private, kms, keys, algorithm
):
    field = encrypted(sent(PASSWORD), public_key(private[FIRST], FIRST), algorithm=algorithm)
    assert keys.read(field) == PASSWORD
    # The key named in the message, by the padding CloudFront wraps with.
    assert kms.calls == [(ARN[FIRST], "RSAES_OAEP_SHA_256")]


def test_the_field_reads_the_same_however_the_form_carried_its_base64(private, keys):
    field = encrypted(sent(PASSWORD), public_key(private[FIRST], FIRST))
    assert "+" in field and "/" in field
    for carried in (
        field,
        field.replace("+", " "),  # a `+` CloudFront left unescaped, read by the form as a space
        field.replace("+", "-").replace("/", "_").rstrip("="),  # the URL-safe alphabet
    ):
        assert keys.read(carried) == PASSWORD


def test_while_a_key_is_replaced_a_field_of_either_generation_is_read(private, kms):
    keys = PasswordKeys(PROVIDER, ARN, kms)
    for name in (FIRST, SECOND):
        assert keys.read(encrypted(sent(PASSWORD), public_key(private[name], name))) == PASSWORD
    assert kms.calls == [(ARN[FIRST], "RSAES_OAEP_SHA_256"), (ARN[SECOND], "RSAES_OAEP_SHA_256")]


def test_the_keys_are_the_stacks(monkeypatch, private, kms):
    monkeypatch.setenv("KNORIA_PASSWORD_PROVIDER", PROVIDER)
    monkeypatch.setenv("KNORIA_PASSWORD_KEYS", f"{FIRST}={ARN[FIRST]},{SECOND}={ARN[SECOND]}")
    monkeypatch.setattr(connection_password.boto3, "client", lambda service: kms)
    keys = PasswordKeys.from_environment()
    assert keys.read(encrypted(sent(PASSWORD), public_key(private[SECOND], SECOND))) == PASSWORD


def refused(keys, field: str, caplog) -> list[str]:
    """Unreadable, and what was logged of it: why (each error_type), never the value."""
    caplog.clear()
    with caplog.at_level(logging.DEBUG), pytest.raises(Unreadable):
        keys.read(field)
    # (The SDK's own line on a message cut short says "Footer not read", nothing of it.)
    assert PASSWORD not in caplog.text and (not field or field not in caplog.text)
    return [
        getattr(record, "error_type", "")
        for record in caplog.records
        if record.name == connection_password.__name__
    ]


@pytest.mark.parametrize(
    "field",
    [
        "hunter2",  # a password sent past CloudFront
        sent(PASSWORD).decode(),  # the screen's field, sent past CloudFront
        "",
        "not base64 at all!",
        base64.b64encode(b"\x01\x80" + bytes(range(200))).decode(),  # an SDK header, made up
        base64.b64encode(b"\x02\x05\x78" + bytes(200)).decode(),
    ],
)
def test_a_value_no_edge_encrypted_is_refused(keys, kms, caplog, field):
    assert refused(keys, field, caplog)
    assert kms.calls == []


def test_a_message_of_another_key_provider_or_name_or_of_two_keys_is_refused(
    private, kms, keys, caplog
):
    # Same name and provider, another key: KMS cannot unwrap it, and says only its code.
    assert "InvalidCiphertextException" in refused(
        keys, encrypted(sent(PASSWORD), public_key(private[SECOND], FIRST)), caplog
    )
    assert kms.calls == [(ARN[FIRST], "RSAES_OAEP_SHA_256")]
    kms.calls.clear()
    for field in (
        encrypted(sent(PASSWORD), public_key(private[FIRST], FIRST, provider="someone-else")),
        encrypted(sent(PASSWORD), public_key(private[FIRST], "knoria-apne2-conn-password-9")),
        # One public key encrypts a field: a message of two is not read at all.
        encrypted(
            sent(PASSWORD),
            public_key(private[FIRST], FIRST),
            public_key(private[SECOND], SECOND),
        ),
    ):
        assert refused(keys, field, caplog)
    assert kms.calls == []


def test_a_message_altered_or_cut_short_is_refused(private, keys, caplog):
    message = base64.b64decode(encrypted(sent(PASSWORD), public_key(private[FIRST], FIRST)))
    altered = message[:-120] + bytes([message[-120] ^ 1]) + message[-119:]
    for broken in (altered, message[: len(message) // 2], message[:-1]):
        assert refused(keys, base64.b64encode(broken).decode(), caplog)


@pytest.mark.parametrize(
    ("plaintext", "why"),
    [
        (b"not base64url!", "not_a_password"),
        (base64.urlsafe_b64encode(b"\xff\xfe"), "not_a_password"),  # no UTF-8
        (b"", "length"),
        (sent("x" * (LONGEST + 1)), "length"),
    ],
)
def test_a_message_that_is_no_password_once_read_is_refused(private, keys, caplog, plaintext, why):
    assert refused(keys, encrypted(plaintext, public_key(private[FIRST], FIRST)), caplog) == [why]


def test_the_provisioner_makes_no_secret_of_a_value_it_cannot_read_and_logs_none_of_it(
    monkeypatch, caplog, capsys, private, kms
):
    from knoria_worker import connection_provisioner

    made = []

    class Connections:
        def __init__(self, table):
            pass

        def get(self, project_id, connection_id):
            return SimpleNamespace(id=connection_id)

    class Provisioner:
        def __init__(self, install, connections):
            pass

        def make_secret(self, found, username, password):
            made.append((username, password))
            return SimpleNamespace(id=found.id, status="provisioning", error="")

    monkeypatch.setattr(connection_provisioner, "DynamoManagedConnections", Connections)
    monkeypatch.setattr(connection_provisioner, "Provisioner", Provisioner)
    monkeypatch.setattr(connection_provisioner, "install", lambda: None)
    monkeypatch.setattr(connection_password.boto3, "client", lambda service: kms)
    monkeypatch.setenv("KNORIA_TABLE_NAME", "table")
    monkeypatch.setenv("KNORIA_PASSWORD_PROVIDER", PROVIDER)
    monkeypatch.setenv("KNORIA_PASSWORD_KEYS", f"{FIRST}={ARN[FIRST]}")
    caplog.set_level(logging.DEBUG)
    event = {"op": "secret", "project_id": "p", "connection_id": "c0ffee12", "username": "reader"}

    answer = connection_provisioner.handler(event | {"encrypted_password": "hunter2"}, None)
    assert answer == {"status": "refused", "code": "password_unreadable"}
    assert made == []
    field = encrypted(sent(PASSWORD), public_key(private[FIRST], FIRST))
    done = connection_provisioner.handler(event | {"encrypted_password": field}, None)
    assert done == {"status": "provisioning", "error": ""}
    assert made == [("reader", PASSWORD)]
    out, err = capsys.readouterr()
    for logged in (caplog.text, out, err):
        assert "hunter2" not in logged and PASSWORD not in logged and field not in logged
