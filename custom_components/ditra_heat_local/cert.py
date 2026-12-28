"""The self-signed certificate the gateway shows; the thermostat doesn't check it."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .const import GATEWAY_HOST


def ensure_certificate(folder: Path) -> tuple[str, str]:
    """Return the certificate and key files, made on first use. Blocking."""
    certificate, key = folder / "gateway.crt", folder / "gateway.key"
    if not (certificate.exists() and key.exists()):
        _generate(folder, certificate, key)
    return str(certificate), str(key)


def _generate(folder: Path, certificate: Path, key: Path) -> None:
    # Comes with Home Assistant; slow to import.
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, GATEWAY_HOST)])
    now = datetime.now(UTC)
    signed = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=36500))
        .sign(private, hashes.SHA256())
    )
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    key.unlink(missing_ok=True)
    with os.fdopen(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(pem)
    certificate.write_bytes(signed.public_bytes(serialization.Encoding.PEM))
