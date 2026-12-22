# Pack Checker Report (`check_pack.py`)

**Branch:** `intern2/pack-checker`  
**Script:** `docs/knowledge-packs/tools/check_pack.py`

---

## 1. Summary

I ran `check_pack.py` against the `zatca_erpgulf` and `einvoice_erpgulf` sample knowledge packs from inside their app folders. Both packs passed with **0 errors**, with informational notes for metrics and reports that are not yet covered by example questions.

I then added a new validation check to `check_pack.py` that verifies metric `fixed_filters` on status fields against the pack's allowed status values, added a small broken sample pack to test it, and confirmed both real sample packs continue to pass.

---

## 2. Sample Pack Check Results

### `zatca_erpgulf_knowledge_pack.yaml`
- **Status:** `OK` (`0` problems, `13` examples, `12` metrics, `5` reports)
- **Notes (`11`):**
  - **Unused metrics (8):** `B2B VAT`, `B2C VAT`, `Invoices Cleared`, `Invoices Reported`, `Invoices with ZATCA 503`, `Sales Reported to ZATCA`, `ZATCA B2B Sales`, `ZATCA B2C Sales`
  - **Unused reports (3):** `ZATCA Duplicate UUID Invoices`, `ZATCA POS Invoices with warnings`, `Zatca Status Report`
- **Assessment:** All 11 notes reflect missing example coverage in the pack (as recommended by `format-reference.md`), not issues in `check_pack.py`.

### `einvoice_erpgulf_knowledge_pack.yaml`
- **Status:** `OK` (`0` problems, `15` examples, `8` metrics, `2` reports)
- **Notes (`7`):**
  - **Unused metrics (6):** `Purchase Invoices Accepted by Provider`, `Purchase Invoices Failed`, `Purchase Invoices Not Submitted`, `Sales Invoices Accepted by Provider`, `Sales Invoices Failed`, `Sales Invoices Not Submitted`
  - **Unused report (1):** `E-Invoice Purchase Status Report`
- **Assessment:** All 7 notes are also example-coverage gaps in the draft pack, not checker bugs.

---

## 3. New Check Added: Metric Status Filter Validation

### Why it was added
In a knowledge pack, status values are listed in `status_field` or `status_fields` exactly as stored in the database (for example, `"CLEARED"` in uppercase). Metrics can also filter by those status fields in `fixed_filters` (for example, `[[custom_zatca_status, "=", "Cleared"]]`).

Previously, `check_pack.py` did not check whether the value inside `fixed_filters` actually existed in the pack's status values list. A typo or wrong letter case (such as `"Cleared"` instead of `"CLEARED"`) would pass the checker and return zero results at runtime.

### How it works
In `docs/knowledge-packs/tools/check_pack.py` (`main()`):
- Reads the pack's status definitions from `status_entries(pack)` (`status_field` and `status_fields`).
- Checks each metric's `fixed_filters` (`[field, operator, value]`).
- When `field` matches a status entry's `fieldname` (and the metric's `source` or `metric_defaults.source` matches `doctypes`), and the operator is `=` or `in`, it verifies that every filter value exists in that status entry's `values` map.
- Reports a `PROBLEM` if any value is missing.

---

## 4. Verification

- **Broken test pack (`docs/knowledge-packs/tools/broken_status_filter_sample.yaml`):**  
  Contains a metric filtering with `custom_zatca_status = "Cleared"` while `status_field.values` only defines `"Not Submitted"` and `"CLEARED"`. Running `check_pack.py` catches this and exits with code `1`:
  - `PROBLEM: metric 'Invoices With Bad Status': fixed_filters custom_zatca_status uses 'Cleared', which is not listed in status values`
- **Real sample packs:**  
  Both `zatca_erpgulf_knowledge_pack.yaml` and `einvoice_erpgulf_knowledge_pack.yaml` have no status-filter mismatches and pass with `0` problems.
