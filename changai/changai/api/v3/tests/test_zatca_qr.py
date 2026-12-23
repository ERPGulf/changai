import base64
from pathlib import Path

import pytest

from changai.changai.api.v3.zatca_qr import decode_zatca_qr, encode_zatca_qr

PHASE_1 = {
    "seller_name": "Bobs Records",
    "vat_number": "310122393500003",
    "timestamp": "2022-04-25T15:30:00Z",
    "total_with_vat": "1000.00",
    "vat_total": "150.00",
}
PHASE_2 = {
    **PHASE_1,
    "invoice_hash": b"dYobxBzCr9IvTGztb4VV5cSgS45fEuoqlo1cCAfbOME=",
    "digital_signature": b"MEQCIF6GDRGSIYU0FJG+dQHx",
    "public_key": b"\x30\x56\x80",
    "certificate_signature": b"\x30\x44\xfe",
}


# QR of a phase 2 test invoice from saudi-demo, copied from its XML.
REAL_QR_FILE = Path(__file__).with_name("saudi_demo_qr.txt")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


@pytest.mark.parametrize("name", ["Bobs Records", "مؤسسة الاختبار التجارية"])
def test_phase_1_english_and_arabic(name):
    fields = {**PHASE_1, "seller_name": name}
    assert decode_zatca_qr(encode_zatca_qr(fields)) == {**fields, "phase": 1, "warnings": []}


def test_phase_2_values_are_returned_as_base64():
    result = decode_zatca_qr(encode_zatca_qr(PHASE_2))
    assert result["phase"] == 2
    # tags 6 and 7 are base64 text already: returned unchanged
    assert result["invoice_hash"] == PHASE_2["invoice_hash"].decode()
    assert result["digital_signature"] == PHASE_2["digital_signature"].decode()
    # tags 8 and 9 are raw bytes: returned as base64
    assert base64.b64decode(result["public_key"]) == PHASE_2["public_key"]
    assert base64.b64decode(result["certificate_signature"]) == PHASE_2["certificate_signature"]


def test_real_qr_returns_tags_6_and_7_unchanged():
    qr = REAL_QR_FILE.read_text(encoding="ascii").strip()

    # Read the raw tag values here, without using the decoder.
    data, raw, position = base64.b64decode(qr), {}, 0
    while position < len(data):
        tag, length = data[position], data[position + 1]
        raw[tag] = data[position + 2 : position + 2 + length]
        position += 2 + length

    result = decode_zatca_qr(qr)
    assert result.get("phase") == 2, result.get("error")
    assert result["invoice_hash"] == raw[6].decode("ascii")
    assert result["digital_signature"] == raw[7].decode("ascii")
    # They really are base64 text: a SHA-256 hash and a DER signature.
    assert len(base64.b64decode(result["invoice_hash"], validate=True)) == 32
    assert base64.b64decode(result["digital_signature"], validate=True)[:1] == b"\x30"


def test_tags_6_and_7_that_are_raw_bytes_are_still_base64_encoded():
    result = decode_zatca_qr(encode_zatca_qr({**PHASE_2, "invoice_hash": bytes(range(32))}))
    assert base64.b64decode(result["invoice_hash"]) == bytes(range(32))


def test_tag_9_is_optional():
    fields = {k: v for k, v in PHASE_2.items() if k != "certificate_signature"}
    assert decode_zatca_qr(encode_zatca_qr(fields))["phase"] == 2


@pytest.mark.parametrize(
    "text, code",
    [
        ("", "empty_input"),
        ("   ", "empty_input"),
        (None, "empty_input"),
        ("not base64 !!", "invalid_base64"),
        ("مرحبا", "invalid_base64"),
        ("A" * 9000, "too_long"),
        (b64(b"\x01"), "truncated"),
        (b64(b"\x01\x0aabc"), "truncated"),
        (b64(b"\x63\x01a"), "unknown_tag"),
        (b64(b"\x01\x01a\x01\x01b"), "duplicate_tag"),
    ],
)
def test_bad_input(text, code):
    result = decode_zatca_qr(text)
    assert result["error"] == code
    assert result["message"]


def test_cut_off_string():
    whole = base64.b64decode(encode_zatca_qr(PHASE_1))
    assert decode_zatca_qr(b64(whole[:-3]))["error"] == "truncated"


@pytest.mark.parametrize("source, dropped", [(PHASE_1, "vat_total"), (PHASE_2, "public_key")])
def test_missing_required_tag(source, dropped):
    fields = {k: v for k, v in source.items() if k != dropped}
    assert decode_zatca_qr(encode_zatca_qr(fields))["error"] == "missing_tag"


def test_text_tag_that_is_not_utf8():
    data = base64.b64decode(encode_zatca_qr(PHASE_1)).replace(b"Bobs", b"\xff\xfe\xfd\xfc")
    assert decode_zatca_qr(b64(data))["error"] == "invalid_text"


@pytest.mark.parametrize("vat", ["12345", "31012239350000A", "3101223935000030"])
def test_bad_vat_number_is_flagged(vat):
    result = decode_zatca_qr(encode_zatca_qr({**PHASE_1, "vat_number": vat}))
    assert result["vat_number"] == vat
    assert "VAT number is not 15 digits." in result["warnings"]


@pytest.mark.parametrize("vat", ["310122393500002", "210122393500003"])
def test_vat_number_must_start_and_end_with_three(vat):
    result = decode_zatca_qr(encode_zatca_qr({**PHASE_1, "vat_number": vat}))
    assert "VAT number must start and end with 3." in result["warnings"]


def test_bad_date_and_amount_are_flagged():
    fields = {**PHASE_1, "timestamp": "yesterday", "vat_total": "NaN"}
    assert len(decode_zatca_qr(encode_zatca_qr(fields))["warnings"]) == 2


def test_encoder_rejects_long_value():
    with pytest.raises(ValueError):
        encode_zatca_qr({"seller_name": "x" * 256})
