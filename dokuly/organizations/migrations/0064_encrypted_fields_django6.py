import hashlib
import hmac
import os
import pickle
import struct
import time

import encrypted_model_fields.fields
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from django.conf import settings
from django.db import migrations


def _as_bytes(value):
    return value.encode("utf-8") if isinstance(value, str) else bytes(value)


def _secret_key():
    return _as_bytes(settings.SECRET_KEY)


def _legacy_encryption_key():
    key = os.environ.get("CRYPTOGRAPHY_KEY")
    if key is None:
        configured_key = getattr(settings, "CRYPTOGRAPHY_KEY", None)
        # django-appconf replaces this setting with the derived key on import.
        key = configured_key if isinstance(configured_key, str) else None
    if key is None:
        key = settings.SECRET_KEY
    return PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"django-cryptography",
        iterations=30000,
    ).derive(_as_bytes(key))


def _decrypt_legacy(value):
    data = bytes(value)
    if len(data) < 73:
        raise ValueError("Invalid legacy encrypted value")

    payload, signature = data[:-32], data[-32:]
    expected = hmac.new(_secret_key(), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected):
        raise ValueError("Legacy encrypted value signature does not match")

    version, _ = struct.unpack(">cQ", payload[:9])
    if version != b"\x80":
        raise ValueError("Unsupported legacy encrypted value version")

    iv = payload[9:25]
    ciphertext = payload[25:]
    decryptor = Cipher(
        algorithms.AES(_legacy_encryption_key()), modes.CBC(iv)
    ).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    unpadder = padding.PKCS7(algorithms.AES.block_size).unpadder()
    plaintext = unpadder.update(padded) + unpadder.finalize()
    return pickle.loads(plaintext)


def _encrypt_legacy(value):
    plaintext = pickle.dumps(value)
    iv = os.urandom(16)
    padder = padding.PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(plaintext) + padder.finalize()
    encryptor = Cipher(
        algorithms.AES(_legacy_encryption_key()), modes.CBC(iv)
    ).encryptor()
    ciphertext = encryptor.update(padded) + encryptor.finalize()
    payload = struct.pack(">cQ", b"\x80", int(time.time())) + iv + ciphertext
    signature = hmac.new(_secret_key(), payload, hashlib.sha256).digest()
    return payload + signature


def _convert_column(apps, schema_editor, model_name, field_name, reverse=False):
    model = apps.get_model("organizations", model_name)
    table = model._meta.db_table
    primary_key = model._meta.pk.column
    column = model._meta.get_field(field_name).column
    temporary_column = f"__django6_{field_name}"
    quote = schema_editor.quote_name
    connection = schema_editor.connection

    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT {quote(primary_key)}, {quote(column)} FROM {quote(table)}"
        )
        rows = cursor.fetchall()
        column_type = "bytea" if reverse else "text"
        cursor.execute(
            f"ALTER TABLE {quote(table)} "
            f"ADD COLUMN {quote(temporary_column)} {column_type} NULL"
        )

        for row_id, value in rows:
            if value is None:
                continue
            if reverse:
                plaintext = encrypted_model_fields.fields.decrypt_str(value)
                converted = connection.Database.Binary(_encrypt_legacy(plaintext))
            else:
                plaintext = _decrypt_legacy(value)
                converted = encrypted_model_fields.fields.encrypt_str(
                    plaintext
                ).decode("ascii")
            cursor.execute(
                f"UPDATE {quote(table)} SET {quote(temporary_column)} = %s "
                f"WHERE {quote(primary_key)} = %s",
                [converted, row_id],
            )

        cursor.execute(f"ALTER TABLE {quote(table)} DROP COLUMN {quote(column)}")
        cursor.execute(
            f"ALTER TABLE {quote(table)} "
            f"RENAME COLUMN {quote(temporary_column)} TO {quote(column)}"
        )


def convert_forward(apps, schema_editor):
    _convert_column(apps, schema_editor, "Organization", "component_vault_api_key")
    _convert_column(apps, schema_editor, "OrganizationAPIKey", "encrypted_api_key")


def convert_backward(apps, schema_editor):
    _convert_column(
        apps, schema_editor, "Organization", "component_vault_api_key", reverse=True
    )
    _convert_column(
        apps, schema_editor, "OrganizationAPIKey", "encrypted_api_key", reverse=True
    )


class Migration(migrations.Migration):
    dependencies = [
        ("organizations", "0063_integrationsettings_email_host_and_more"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(convert_forward, convert_backward),
            ],
            state_operations=[
                migrations.AlterField(
                    model_name="organization",
                    name="component_vault_api_key",
                    field=encrypted_model_fields.fields.EncryptedCharField(
                        blank=True, null=True
                    ),
                ),
                migrations.AlterField(
                    model_name="organizationapikey",
                    name="encrypted_api_key",
                    field=encrypted_model_fields.fields.EncryptedCharField(
                        blank=True, null=True
                    ),
                ),
            ],
        ),
    ]
