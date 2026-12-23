"""Decode and encode ZATCA e-invoice QR payloads (base64 TLV).

No AI model and no network access: standard library only.
"""

from __future__ import annotations

import base64
import binascii
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

TEXT_TAGS = {
    1: "seller_name",
    2: "vat_number",
    3: "timestamp",
    4: "total_with_vat",
    5: "vat_total",
}
# Phase 2 values are always returned as base64. Tags 8 and 9 hold raw bytes, so
# they are base64-encoded here. Tags 6 and 7 are already base64 text in real
# ZATCA QR codes (checked on a real invoice), so they are returned unchanged
# rather than being encoded twice.
BINARY_TAGS = {
    6: "invoice_hash",
    7: "digital_signature",
    8: "public_key",
    9: "certificate_signature",
}
BASE64_TEXT_TAGS = (6, 7)
FIELD_TAGS_BY_NUMBER = {**TEXT_TAGS, **BINARY_TAGS}
FIELD_TAGS = {name: tag for tag, name in FIELD_TAGS_BY_NUMBER.items()}

REQUIRED_PHASE_1 = (1, 2, 3, 4, 5)
# Tag 9 is used on simplified invoices only, so it is not required.
REQUIRED_PHASE_2 = (6, 7, 8)

MAX_VALUE_LENGTH = 255  # the length is a single byte
MAX_QR_CHARS = 8192  # far above any real payload


def _error(code: str, message: str) -> dict:
    return {"error": code, "message": message}


def decode_zatca_qr(qr_text: str) -> dict:
    """Decode the text of a ZATCA QR code.

    On success returns the invoice fields, ``phase`` (1 or 2) and
    ``warnings`` (a list of strings). On failure returns
    ``{"error": <code>, "message": <text>}``. It does not raise on bad input.

    Phase 2 signatures are extracted, not verified.
    """
    if not isinstance(qr_text, str) or not qr_text.strip():
        return _error("empty_input", "The QR text is empty or not a string.")

    compact = "".join(qr_text.split())
    if len(compact) > MAX_QR_CHARS:
        return _error("too_long", "The QR text is too long to be a ZATCA QR.")

    try:
        data = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError):
        return _error("invalid_base64", "The QR text is not valid base64.")

    values: dict[int, bytes] = {}
    position = 0
    while position < len(data):
        if position + 2 > len(data):
            return _error("truncated", "The data ends inside a tag header.")
        tag, length = data[position], data[position + 1]
        start, end = position + 2, position + 2 + length
        if tag not in TEXT_TAGS and tag not in BINARY_TAGS:
            return _error("unknown_tag", f"Unknown tag {tag}.")
        if end > len(data):
            return _error("truncated", f"The length of tag {tag} runs past the end.")
        if tag in values:
            return _error("duplicate_tag", f"Tag {tag} appears more than once.")
        values[tag] = data[start:end]
        position = end

    phase = 2 if any(tag in values for tag in BINARY_TAGS) else 1
    required = REQUIRED_PHASE_1 + (REQUIRED_PHASE_2 if phase == 2 else ())
    missing = [tag for tag in required if not values.get(tag)]
    if missing:
        names = ", ".join(f"{tag} ({FIELD_TAGS_BY_NUMBER[tag]})" for tag in missing)
        return _error("missing_tag", f"Missing or empty required tag(s): {names}.")

    result: dict = {}
    for tag, value in sorted(values.items()):
        if tag in BINARY_TAGS:
            result[BINARY_TAGS[tag]] = _as_base64(tag, value)
            continue
        try:
            result[TEXT_TAGS[tag]] = value.decode("utf-8")
        except UnicodeDecodeError:
            return _error("invalid_text", f"Tag {tag} is not valid UTF-8 text.")

    result["phase"] = phase
    result["warnings"] = _check_fields(result)
    return result


def _as_base64(tag: int, value: bytes) -> str:
    if tag in BASE64_TEXT_TAGS:
        try:
            text = value.decode("ascii")
            base64.b64decode(text, validate=True)
            return text
        except (UnicodeDecodeError, binascii.Error, ValueError):
            pass  # not base64 text after all: encode the raw bytes
    return base64.b64encode(value).decode("ascii")


def _check_fields(fields: dict) -> list[str]:
    """Flag suspicious values without rejecting the QR."""
    warnings = []
    vat_number = fields["vat_number"]
    if not re.fullmatch(r"[0-9]{15}", vat_number):
        warnings.append("VAT number is not 15 digits.")
    if not (vat_number.startswith("3") and vat_number.endswith("3")):
        warnings.append("VAT number must start and end with 3.")
    try:
        datetime.fromisoformat(fields["timestamp"].replace("Z", "+00:00"))
    except ValueError:
        warnings.append("Timestamp is not ISO 8601.")
    for name in ("total_with_vat", "vat_total"):
        try:
            valid = Decimal(fields[name]).is_finite()
        except InvalidOperation:
            valid = False
        if not valid:
            warnings.append(f"{name} is not a number.")
    return warnings


def encode_zatca_qr(fields: dict) -> str:
    """Build a QR payload from a field dict. Intended for tests.

    Text fields take ``str``. Phase 2 fields take raw ``bytes``.
    Raises ValueError or TypeError on bad input.
    """
    unknown = set(fields) - set(FIELD_TAGS)
    if unknown:
        raise ValueError(f"Unknown field(s): {', '.join(sorted(unknown))}")

    out = bytearray()
    for name in sorted(fields, key=FIELD_TAGS.__getitem__):
        tag, value = FIELD_TAGS[name], fields[name]
        expected = str if tag in TEXT_TAGS else bytes
        if not isinstance(value, expected):
            raise TypeError(f"{name} must be {expected.__name__}")
        raw = value.encode("utf-8") if isinstance(value, str) else value
        if len(raw) > MAX_VALUE_LENGTH:
            raise ValueError(f"{name} is longer than {MAX_VALUE_LENGTH} bytes")
        out += bytes((tag, len(raw))) + raw
    return base64.b64encode(bytes(out)).decode("ascii")
