"""A new DB user's password as the provisioner receives it: encrypted at CloudFront's edge
(field-level encryption, packages/infra/constructs/password-field-encryption.ts) with the
public half of a KMS key. The private half never leaves KMS, and the key's policy lets no
principal but the provisioner's role decrypt with it: the API, the requests on the way and
every log carry only the ciphertext.

The field holds an AWS Encryption SDK message, base64 encoded, read here by the SDK, never
by hand. Its data key is wrapped with RSA-OAEP (SHA-256, and SHA-256 for MGF1) under the key
CloudFront names by its public key's name and the profile's provider ID; KMS unwraps it
(RSAES_OAEP_SHA_256, the same padding). The screen sends the password base64url encoded,
unpadded (web lib/connections.ts passwordField): an alphabet no form encoding changes, so
what CloudFront encrypts is the same whether it reads the field escaped or not.

Anything else is refused (`Unreadable`): a value encrypted at no edge (sent past CloudFront,
or made up), one of another key or provider, or one that is no password once read.
"""

import base64
import logging
import os
from typing import Any

import attr
import boto3
from aws_encryption_sdk import CommitmentPolicy, EncryptionSDKClient
from aws_encryption_sdk.exceptions import (
    AWSEncryptionSDKClientError,
    DecryptKeyError,
    InvalidKeyIdError,
)
from aws_encryption_sdk.key_providers.base import (
    MasterKey,
    MasterKeyConfig,
    MasterKeyProvider,
    MasterKeyProviderConfig,
)
from aws_encryption_sdk.structures import DataKey
from botocore.exceptions import BotoCoreError, ClientError
from cryptography.exceptions import InvalidSignature, InvalidTag

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "_UnwrappedByKms": ("provisioner",),
    "PasswordKeys": ("provisioner",),
}

log = logging.getLogger(__name__)

# KMS's name for the padding CloudFront wraps a data key with
# (RSA/ECB/OAEPWithSHA-256AndMGF1Padding: SHA-256 for the hash and for MGF1).
ALGORITHM = "RSAES_OAEP_SHA_256"
# The longest password taken, as the API took one before it came encrypted.
LONGEST = 512


class Unreadable(Exception):
    """No password CloudFront encrypted with one of the install's keys."""

    code = "password_unreadable"


@attr.s(hash=True)
class _KeyConfig(MasterKeyConfig):  # type: ignore[misc]
    provider_id = attr.ib(hash=True, validator=attr.validators.instance_of(str))
    key_arn = attr.ib(hash=True, validator=attr.validators.instance_of(str))
    kms = attr.ib(hash=False, eq=False)


class _UnwrappedByKms(MasterKey):  # type: ignore[misc]
    """One of the install's keys, by its public key's name (key_id): a data key CloudFront
    wrapped with that public key, unwrapped by KMS. It decrypts only: CloudFront encrypts."""

    provider_id = None
    _config_class = _KeyConfig

    def _decrypt_data_key(self, encrypted_data_key: Any, algorithm: Any, encryption_context: Any):
        try:
            plaintext = self.config.kms.decrypt(
                KeyId=self.config.key_arn,
                CiphertextBlob=encrypted_data_key.encrypted_data_key,
                EncryptionAlgorithm=ALGORITHM,
            )["Plaintext"]
        except (ClientError, BotoCoreError) as error:
            # Said here: the SDK tells only that no key decrypted. KMS's code (refused,
            # throttled, a ciphertext not its key's), nothing of the value.
            code = error.response["Error"]["Code"] if isinstance(error, ClientError) else ""
            log.warning(
                "password.unwrap_failed", extra={"error_type": code or type(error).__name__}
            )
            raise DecryptKeyError(type(error).__name__) from error
        return DataKey(
            key_provider=encrypted_data_key.key_provider,
            data_key=plaintext,
            encrypted_data_key=encrypted_data_key.encrypted_data_key,
        )

    def _generate_data_key(self, algorithm: Any, encryption_context: Any):
        raise NotImplementedError("decrypts only")

    def _encrypt_data_key(self, data_key: Any, algorithm: Any, encryption_context: Any):
        raise NotImplementedError("decrypts only")


class _InstallKeys(MasterKeyProvider):  # type: ignore[misc]
    """The install's keys, each tried by the provider ID and name the message's data key
    says; no other is made up on the way."""

    provider_id = "knoria-install-keys"
    _config_class = MasterKeyProviderConfig
    vend_masterkey_on_decrypt = False

    def _new_master_key(self, key_id: bytes):
        raise InvalidKeyIdError("the install's keys only")


class PasswordKeys:
    """The keys CloudFront encrypts the password with, as the stack names them: the
    profile's provider ID (KNORIA_PASSWORD_PROVIDER) and each key generation's public key
    name with its KMS key (KNORIA_PASSWORD_KEYS: name=arn, comma separated; more than one
    while a key is replaced, docs/operations/security.md)."""

    def __init__(self, provider_id: str, keys: dict[str, str], kms: Any) -> None:
        self._provider = _InstallKeys()
        for name, arn in keys.items():
            self._provider.add_master_key_provider(
                _UnwrappedByKms(key_id=name, provider_id=provider_id, key_arn=arn, kms=kms)
            )
        # CloudFront's messages may be of a suite without key commitment; one data key each
        # (one public key encrypts a field), so a message of many is refused unread.
        self._client = EncryptionSDKClient(
            commitment_policy=CommitmentPolicy.REQUIRE_ENCRYPT_ALLOW_DECRYPT,
            max_encrypted_data_keys=1,
        )

    @classmethod
    def from_environment(cls) -> PasswordKeys:
        env = os.environ
        pairs = (pair.partition("=") for pair in env["KNORIA_PASSWORD_KEYS"].split(","))
        return cls(
            env["KNORIA_PASSWORD_PROVIDER"],
            {name: arn for name, _, arn in pairs},
            boto3.client("kms"),
        )

    def read(self, field: str) -> str:
        """The password the field carries, or Unreadable."""
        # Base64, as CloudFront writes it; a `+` left unescaped in the form is read as a
        # space, and the URL-safe alphabet is the same value.
        text = field.replace(" ", "+").replace("-", "+").replace("_", "/")
        try:
            message = base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
            plaintext, _ = self._client.decrypt(source=message, key_provider=self._provider)
        except (ValueError, AWSEncryptionSDKClientError, InvalidTag, InvalidSignature) as error:
            # What failed, never the value (nor the message's context). The SDK raises its
            # own errors, and cryptography's for a message altered after it was made.
            log.warning("password.unreadable", extra={"error_type": type(error).__name__})
            raise Unreadable from None
        try:
            sent = plaintext.decode("ascii")
            password = base64.b64decode(
                sent + "=" * (-len(sent) % 4), altchars=b"-_", validate=True
            ).decode("utf-8")
        except ValueError:
            log.warning("password.unreadable", extra={"error_type": "not_a_password"})
            raise Unreadable from None
        if not password or len(password) > LONGEST:
            log.warning("password.unreadable", extra={"error_type": "length"})
            raise Unreadable
        return password
