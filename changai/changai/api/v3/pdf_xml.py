"""Read the UBL 2.1 XML embedded in a ZATCA PDF invoice.

No AI model and no network access.

The XML signature and the PDF's origin are NOT verified: treat the result as
what the file says, not as proof of what ZATCA received.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path

import pikepdf
from lxml import etree

from .zatca_qr import BINARY_TAGS, decode_zatca_qr

MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_XML_BYTES = 10 * 1024 * 1024

UBL = "urn:oasis:names:specification:ubl:schema:xsd:"
NS = {
    "cac": UBL + "CommonAggregateComponents-2",
    "cbc": UBL + "CommonBasicComponents-2",
}
ROOT_TAGS = {f"{{{UBL}{name}-2}}{name}" for name in ("Invoice", "CreditNote", "DebitNote")}

# UN/CEFACT codes ZATCA uses in cbc:InvoiceTypeCode.
DOCUMENT_TYPES = {"388": "invoice", "381": "credit_note", "383": "debit_note"}
# The first two digits of the code's "name" attribute.
INVOICE_CATEGORIES = {"01": "standard", "02": "simplified"}


class InvoiceReadError(Exception):
    """The PDF or XML could not be read."""


def _parse(data: bytes, encoding: str | None = None) -> etree._Element:
    """Parse untrusted XML: no DTD, no entity expansion, no network."""
    parser = etree.XMLParser(
        encoding=encoding, resolve_entities=False, load_dtd=False, no_network=True
    )
    try:
        root = etree.fromstring(data, parser)
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise InvoiceReadError(f"The XML is not well formed: {exc}") from exc
    if root.getroottree().docinfo.doctype:
        raise InvoiceReadError("XML with a DOCTYPE is not allowed.")
    return root


def extract_invoice_xml(pdf_path: str | Path) -> str | None:
    """Return the text of the invoice XML attached to the PDF.

    Returns None if the PDF has no attached UBL invoice (for example a scan).
    Raises InvoiceReadError if the PDF is missing, damaged, encrypted or too
    large, so that "no XML" and "cannot read" are never confused.
    """
    path = Path(pdf_path)
    try:
        if path.stat().st_size > MAX_PDF_BYTES:
            raise InvoiceReadError("The PDF is too large.")
        with pikepdf.open(path) as pdf:
            found = list(_invoice_attachments(pdf))
    except InvoiceReadError:
        raise
    except Exception as exc:  # damaged files can fail in many different ways
        raise InvoiceReadError(f"Cannot read the PDF: {exc}") from exc

    if len(set(found)) > 1:
        raise InvoiceReadError("The PDF holds more than one different invoice XML.")
    return found[0] if found else None


def _invoice_attachments(pdf: pikepdf.Pdf):
    """Yield the text of every attached file that is a UBL invoice."""
    for name in pdf.attachments:
        data = pdf.attachments[name].get_file().read_bytes()
        if len(data) > MAX_XML_BYTES:
            continue
        try:
            root = _parse(data)
        except InvoiceReadError:
            continue  # another kind of attachment
        if root.tag in ROOT_TAGS:
            yield etree.tostring(root, encoding="unicode")


def _text(node: etree._Element, path: str) -> str | None:
    found = node.find(path, NS)
    if found is None or found.text is None:
        return None
    return found.text.strip() or None


def _party(root: etree._Element, role: str) -> dict:
    party = root.find(f"cac:{role}/cac:Party", NS)
    if party is None:
        return {"name": None, "vat_number": None}
    return {
        "name": _text(party, "cac:PartyLegalEntity/cbc:RegistrationName")
        or _text(party, "cac:PartyName/cbc:Name"),
        "vat_number": _text(party, "cac:PartyTaxScheme/cbc:CompanyID"),
    }


def _line(line: etree._Element) -> dict:
    quantity = line.find("cbc:InvoicedQuantity", NS)
    if quantity is None:
        quantity = line.find("cbc:CreditedQuantity", NS)
    if quantity is None:
        quantity = line.find("cbc:DebitedQuantity", NS)
    return {
        "item": _text(line, "cac:Item/cbc:Name"),
        "quantity": quantity.text if quantity is not None else None,
        "price": _text(line, "cac:Price/cbc:PriceAmount"),
        "price_base_quantity": _text(line, "cac:Price/cbc:BaseQuantity"),
        "net_amount": _text(line, "cbc:LineExtensionAmount"),
        "vat_rate": _text(line, "cac:Item/cac:ClassifiedTaxCategory/cbc:Percent"),
        "vat": _text(line, "cac:TaxTotal/cbc:TaxAmount"),
    }


def _vat_totals(root: etree._Element) -> tuple[str | None, str | None]:
    """Return (VAT in invoice currency, VAT in tax currency).

    ZATCA invoices carry two TaxTotal blocks. The one with a TaxSubtotal is
    in the invoice currency; the other is in the tax (accounting) currency.
    """
    currency = _text(root, "cbc:DocumentCurrencyCode")
    tax_currency = _text(root, "cbc:TaxCurrencyCode") or currency
    totals = root.findall("cac:TaxTotal", NS)
    main = next((t for t in totals if t.find("cac:TaxSubtotal", NS) is not None), None)
    if main is None and totals:
        main = totals[0]
    in_document = _text(main, "cbc:TaxAmount") if main is not None else None

    in_tax_currency = in_document
    if tax_currency != currency:
        in_tax_currency = None
        for total in totals:
            amount = total.find("cbc:TaxAmount", NS)
            if amount is not None and amount.get("currencyID") == tax_currency:
                in_tax_currency = (amount.text or "").strip() or None
    return in_document, in_tax_currency


def _decimal(value: str | None) -> Decimal | None:
    try:
        number = Decimal(value)
    except (InvalidOperation, TypeError):
        return None
    return number if number.is_finite() else None


def _invoice_type(root: etree._Element) -> dict:
    code = _text(root, "cbc:InvoiceTypeCode")
    node = root.find("cbc:InvoiceTypeCode", NS)
    subtype = node.get("name") if node is not None else None
    return {
        "invoice_type_code": code,
        "invoice_subtype": subtype,
        "document_type": DOCUMENT_TYPES.get(code),
        "invoice_category": INVOICE_CATEGORIES.get((subtype or "")[:2]),
    }


def read_invoice_xml(xml_text: str) -> dict:
    """Return the main fields of a UBL invoice, plus its QR code fields.

    Missing values are None. Amounts stay as strings, exactly as written.
    If the XML and QR disagree, both are returned and a warning is added.
    Raises InvoiceReadError if the text is not a UBL invoice.
    """
    # We hold text, so override whatever encoding the XML declaration names.
    root = _parse(xml_text.encode("utf-8"), encoding="utf-8")
    if root.tag not in ROOT_TAGS:
        raise InvoiceReadError("The XML is not a UBL invoice.")

    seller = _party(root, "AccountingSupplierParty")
    vat_total, vat_in_tax_currency = _vat_totals(root)
    lines = []
    for tag in ("InvoiceLine", "CreditNoteLine", "DebitNoteLine"):
        lines += [_line(line) for line in root.findall(f"cac:{tag}", NS)]

    result = {
        "invoice_number": _text(root, "cbc:ID"),
        "uuid": _text(root, "cbc:UUID"),
        **_invoice_type(root),
        "issue_date": _text(root, "cbc:IssueDate"),
        "issue_time": _text(root, "cbc:IssueTime"),
        "currency": _text(root, "cbc:DocumentCurrencyCode"),
        "seller_name": seller["name"],
        "seller_vat_number": seller["vat_number"],
        "buyer": _party(root, "AccountingCustomerParty"),
        "lines": lines,
        "total_with_vat": _text(root, "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount"),
        "vat_total": vat_total,
        "vat_total_tax_currency": vat_in_tax_currency,
        "qr": None,
        "warnings": [],
    }
    warnings = result["warnings"]

    for name in ("invoice_number", "issue_date", "seller_name",
                 "seller_vat_number", "total_with_vat", "vat_total"):
        if result[name] is None:
            warnings.append(f"XML has no {name}.")

    qr_text = None
    for reference in root.findall("cac:AdditionalDocumentReference", NS):
        if _text(reference, "cbc:ID") == "QR":
            qr_text = _text(reference, "cac:Attachment/cbc:EmbeddedDocumentBinaryObject")
    if qr_text is None:
        warnings.append("XML has no QR code, so totals were not cross-checked.")
        return result

    qr = result["qr"] = decode_zatca_qr(qr_text)
    if "error" in qr:
        warnings.append(f"QR could not be decoded: {qr['message']}")
        return result
    warnings.extend(f"QR: {warning}" for warning in qr["warnings"])
    _compare(result, qr, warnings)
    return result


def _compare(result: dict, qr: dict, warnings: list[str]) -> None:
    checks = (
        ("Total with VAT", result["total_with_vat"], qr["total_with_vat"]),
        ("VAT total", result["vat_total_tax_currency"], qr["vat_total"]),
    )
    for label, xml_value, qr_value in checks:
        xml_number, qr_number = _decimal(xml_value), _decimal(qr_value)
        if xml_number is None or qr_number is None:
            warnings.append(f"{label} could not be compared: XML={xml_value}, QR={qr_value}.")
        elif xml_number != qr_number:
            warnings.append(f"{label} differs: XML={xml_value}, QR={qr_value}.")

    xml_vat = result["seller_vat_number"]
    if xml_vat is not None and xml_vat != qr["vat_number"]:
        warnings.append(f"Seller VAT number differs: XML={xml_vat}, QR={qr['vat_number']}.")


def read_pdf_invoice(pdf_path: str | Path) -> dict:
    """Run extraction and reading in one call. Does not raise on a bad file.

    ``status`` is "ok" (fields in ``invoice``), "no_xml" (fall back to the QR
    image or vision model) or "error" (see ``message``).
    """
    try:
        xml_text = extract_invoice_xml(pdf_path)
        if xml_text is None:
            return {"status": "no_xml"}
        return {"status": "ok", "invoice": read_invoice_xml(xml_text)}
    except InvoiceReadError as exc:
        return {"status": "error", "message": str(exc)}


def invoice_for_model(result: dict) -> dict:
    """Return a copy of a read_pdf_invoice result that is safe to send to a model.

    The QR's hash, signature and key fields are left out. ``result`` itself is
    not changed, so the server keeps the full data.
    """
    invoice = result.get("invoice")
    if not invoice or not invoice.get("qr"):
        return dict(result)
    hidden = set(BINARY_TAGS.values())
    qr = {name: value for name, value in invoice["qr"].items() if name not in hidden}
    return {**result, "invoice": {**invoice, "qr": qr}}
