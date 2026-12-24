import base64
from pathlib import Path

import pikepdf
import pytest

from changai.changai.api.v3.pdf_xml import (
    InvoiceReadError,
    extract_invoice_xml,
    invoice_for_model,
    read_invoice_xml,
    read_pdf_invoice,
)
from changai.changai.api.v3.zatca_qr import encode_zatca_qr

QR = {
    "seller_name": "شركة الاختبار",
    "vat_number": "310122393500003",
    "timestamp": "2026-01-15T10:00:00Z",
    "total_with_vat": "115.00",
    "vat_total": "15.00",
}


def make_xml(total="115.00", qr=QR, currency="SAR", vat="15.00", vat_sar=None):
    second = f"""<cac:TaxTotal><cbc:TaxAmount currencyID="SAR">{vat_sar or vat}</cbc:TaxAmount></cac:TaxTotal>"""
    qr_block = "" if qr is None else f"""
      <cac:AdditionalDocumentReference><cbc:ID>QR</cbc:ID><cac:Attachment>
        <cbc:EmbeddedDocumentBinaryObject mimeCode="text/plain">{encode_zatca_qr(qr)}</cbc:EmbeddedDocumentBinaryObject>
      </cac:Attachment></cac:AdditionalDocumentReference>"""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>INV-001</cbc:ID><cbc:IssueDate>2026-01-15</cbc:IssueDate>
  <cbc:DocumentCurrencyCode>{currency}</cbc:DocumentCurrencyCode>
  <cbc:TaxCurrencyCode>SAR</cbc:TaxCurrencyCode>{qr_block}
  <cac:AccountingSupplierParty><cac:Party>
    <cac:PartyTaxScheme><cbc:CompanyID>310122393500003</cbc:CompanyID></cac:PartyTaxScheme>
    <cac:PartyLegalEntity><cbc:RegistrationName>شركة الاختبار</cbc:RegistrationName></cac:PartyLegalEntity>
  </cac:Party></cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty><cac:Party>
    <cac:PartyLegalEntity><cbc:RegistrationName>Buyer Co</cbc:RegistrationName></cac:PartyLegalEntity>
  </cac:Party></cac:AccountingCustomerParty>
  {second}
  <cac:TaxTotal><cbc:TaxAmount currencyID="{currency}">{vat}</cbc:TaxAmount><cac:TaxSubtotal/></cac:TaxTotal>
  <cac:LegalMonetaryTotal><cbc:TaxInclusiveAmount>{total}</cbc:TaxInclusiveAmount></cac:LegalMonetaryTotal>
  <cac:InvoiceLine><cbc:InvoicedQuantity>2</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount>100.00</cbc:LineExtensionAmount>
    <cac:TaxTotal><cbc:TaxAmount>15.00</cbc:TaxAmount></cac:TaxTotal>
    <cac:Item><cbc:Name>Widget</cbc:Name></cac:Item>
    <cac:Price><cbc:PriceAmount>50.00</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>
</Invoice>"""


def make_pdf(path, attachments=()):
    """A one-page PDF with no text layer, like a scan, plus optional files."""
    pdf = pikepdf.new()
    pdf.add_blank_page()
    for name, data in attachments:
        pdf.attachments[name] = data
    pdf.save(path)
    return path


def test_reads_invoice_from_pdf(tmp_path):
    path = make_pdf(tmp_path / "a.pdf", [("notes.txt", b"hello"), ("inv.xml", make_xml().encode())])
    result = read_pdf_invoice(path)
    assert result["status"] == "ok"
    invoice = result["invoice"]
    assert invoice["invoice_number"] == "INV-001"
    assert invoice["issue_date"] == "2026-01-15"
    assert invoice["seller_name"] == "شركة الاختبار"
    assert invoice["seller_vat_number"] == "310122393500003"
    assert invoice["buyer"] == {"name": "Buyer Co", "vat_number": None}
    assert (invoice["total_with_vat"], invoice["vat_total"]) == ("115.00", "15.00")
    line = invoice["lines"][0]
    assert (line["item"], line["quantity"], line["price"], line["vat"]) == ("Widget", "2", "50.00", "15.00")
    assert invoice["qr"]["phase"] == 1
    assert invoice["warnings"] == []


def test_different_totals_keep_both_and_warn():
    invoice = read_invoice_xml(make_xml(total="999.00"))
    assert invoice["total_with_vat"] == "999.00"
    assert invoice["qr"]["total_with_vat"] == "115.00"
    assert invoice["warnings"] == ["Total with VAT differs: XML=999.00, QR=115.00."]


def test_same_amount_written_differently_is_not_a_difference():
    assert read_invoice_xml(make_xml(total="115"))["warnings"] == []


def test_foreign_currency_compares_vat_in_sar():
    invoice = read_invoice_xml(make_xml(currency="USD", vat="4.00", vat_sar="15.00"))
    assert (invoice["vat_total"], invoice["vat_total_tax_currency"]) == ("4.00", "15.00")
    assert invoice["warnings"] == []


@pytest.mark.parametrize("qr_text", [None, "broken"])
def test_missing_or_broken_qr_warns(qr_text):
    xml = make_xml(qr=None)
    if qr_text:
        block = ("<cac:AdditionalDocumentReference><cbc:ID>QR</cbc:ID><cac:Attachment>"
                 f"<cbc:EmbeddedDocumentBinaryObject>{qr_text}</cbc:EmbeddedDocumentBinaryObject>"
                 "</cac:Attachment></cac:AdditionalDocumentReference>")
        xml = xml.replace("<cac:AccountingSupplierParty>", block + "<cac:AccountingSupplierParty>")
    assert len(read_invoice_xml(xml)["warnings"]) == 1


def test_scan_returns_none(tmp_path):
    path = make_pdf(tmp_path / "scan.pdf")
    assert extract_invoice_xml(path) is None
    assert read_pdf_invoice(path) == {"status": "no_xml"}


def test_unrelated_xml_is_ignored(tmp_path):
    assert extract_invoice_xml(make_pdf(tmp_path / "a.pdf", [("x.xml", b"<other/>")])) is None


def test_two_different_invoices_is_an_error(tmp_path):
    files = [("a.xml", make_xml().encode()), ("b.xml", make_xml(total="1.00").encode())]
    assert read_pdf_invoice(make_pdf(tmp_path / "a.pdf", files))["status"] == "error"


@pytest.mark.parametrize("content", [b"", b"not a pdf", b"%PDF-1.7\n\x00\x01garbage"])
def test_damaged_pdf(tmp_path, content):
    path = tmp_path / "bad.pdf"
    path.write_bytes(content)
    with pytest.raises(InvoiceReadError):
        extract_invoice_xml(path)
    assert read_pdf_invoice(path)["status"] == "error"


def test_missing_file(tmp_path):
    assert read_pdf_invoice(tmp_path / "none.pdf")["status"] == "error"


@pytest.mark.parametrize("xml", [
    "<broken",
    "<other/>",
    '<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a>&x;</a>',
])
def test_bad_or_hostile_xml(xml):
    with pytest.raises(InvoiceReadError):
        read_invoice_xml(xml)


# PDF/A-3 of test invoice ACC-SINV-2026-00431, made on saudi-demo.
REAL_PDF = Path(__file__).with_name("saudi_demo_invoice.pdf")


def test_real_pdf_from_zatca_erpgulf():
    result = read_pdf_invoice(REAL_PDF)
    assert result["status"] == "ok"
    invoice = result["invoice"]
    assert invoice["invoice_number"] == "ACC-SINV-2026-00431"
    assert invoice["uuid"]
    assert invoice["document_type"] == "invoice"
    assert invoice["invoice_category"] in ("standard", "simplified")
    assert (invoice["total_with_vat"], invoice["vat_total"]) == ("1150.0", "150.00")
    assert invoice["qr"]["phase"] == 2
    assert invoice["warnings"] == []


def test_model_copy_has_no_signature_data():
    result = read_pdf_invoice(REAL_PDF)
    safe = invoice_for_model(result)["invoice"]["qr"]
    for name in ("invoice_hash", "digital_signature", "public_key", "certificate_signature"):
        assert name not in safe
        assert name in result["invoice"]["qr"] or name == "certificate_signature"
    assert safe["total_with_vat"] == result["invoice"]["qr"]["total_with_vat"]


@pytest.mark.parametrize("result", [{"status": "no_xml"}, {"status": "error", "message": "x"}])
def test_model_copy_of_a_failed_read(result):
    assert invoice_for_model(result) == result


@pytest.mark.parametrize("code, subtype, expected", [
    ("388", "0100000", ("invoice", "standard")),
    ("381", "0200000", ("credit_note", "simplified")),
    ("383", "0100000", ("debit_note", "standard")),
])
def test_type_uuid_and_buyer_vat(code, subtype, expected):
    extra = f'<cbc:UUID>abc-123</cbc:UUID><cbc:InvoiceTypeCode name="{subtype}">{code}</cbc:InvoiceTypeCode>'
    xml = make_xml().replace("<cbc:ID>INV-001</cbc:ID>", "<cbc:ID>INV-001</cbc:ID>" + extra)
    xml = xml.replace(
        "<cac:PartyLegalEntity><cbc:RegistrationName>Buyer Co",
        "<cac:PartyTaxScheme><cbc:CompanyID>399999999900003</cbc:CompanyID></cac:PartyTaxScheme>"
        "<cac:PartyLegalEntity><cbc:RegistrationName>Buyer Co",
    )
    invoice = read_invoice_xml(xml)
    assert (invoice["document_type"], invoice["invoice_category"]) == expected
    assert (invoice["uuid"], invoice["buyer"]["vat_number"]) == ("abc-123", "399999999900003")
