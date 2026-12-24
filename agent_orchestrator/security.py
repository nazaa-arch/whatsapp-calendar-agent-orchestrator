"""Webhook HMAC-SHA256 signature generation and constant-time verification."""

from __future__ import annotations

import hashlib
import hmac
from typing import Optional


def sign_payload(secret: str, payload: bytes, prefix: str = "sha256=") -> str:
    """Compute an HMAC-SHA256 signature for raw request bytes."""
    if not secret:
        raise ValueError("Webhook signing secret must not be empty.")
    digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return f"{prefix}{digest}" if prefix else digest


def verify_hmac_signature(
    secret: str,
    payload: bytes,
    signature_header: Optional[str],
    *,
    require_prefix: bool = True,
    prefix: str = "sha256=",
) -> bool:
    """Verify an incoming HMAC-SHA256 webhook signature using constant-time comparison.

    Supports Meta / WhatsApp Cloud API ``X-Hub-Signature-256: sha256=<hex>`` headers
    as well as raw hex digests when ``require_prefix=False``.
    """
    if not secret or not signature_header:
        return False

    candidate = signature_header.strip()
    if prefix:
        if candidate.startswith(prefix):
            candidate_hex = candidate[len(prefix) :]
        elif require_prefix:
            return False
        else:
            candidate_hex = candidate
    else:
        candidate_hex = candidate

    if not candidate_hex:
        return False

    expected_hex = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected_hex.lower(), candidate_hex.lower())
