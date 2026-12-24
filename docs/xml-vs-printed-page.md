# If the XML and the printed page disagree, which do we trust?

**Use the XML as the working data, and always tell the user about the difference.**

- The XML is structured data. Reading it involves no guessing, while reading
  the page needs OCR or a vision model, which can misread digits.
- For a **standard (B2B) phase 2 invoice**, ZATCA clears the XML before the
  invoice reaches the buyer, so the cleared XML is the authoritative record.
- For a **simplified (B2C) invoice**, the XML is *reported* to ZATCA within
  24 hours rather than cleared first.
- A difference is a red flag: a template bug, an edited page, or a replaced
  attachment. Show both values and let the user decide before anything is
  booked. Never fix it silently.

**Limit:** this code does not verify the XML signature or ask ZATCA anything.
An XML file inside a PDF is not proof that it is the one ZATCA received.

**Not yet done:** the code does not read the printed page, so it cannot detect
a page/XML difference. It compares the XML with the QR inside the XML. A later
step (QR image or vision reading) is needed to check the page.
