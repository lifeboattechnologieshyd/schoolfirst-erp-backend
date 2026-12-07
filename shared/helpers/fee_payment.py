


import re

from django.utils.dateparse import parse_date

UTR_MODES = {"UPI", "NEFT", "IMPS", "RTGS"}

# UPI / IMPS: 12 digits. NEFT: 16 alphanumeric. RTGS: 22 alphanumeric.
# Banks are not fully consistent, so accept 12-22 letters/digits.
UTR_PATTERN = re.compile(r"^[A-Z0-9]{12,22}$")
CHEQUE_PATTERN = re.compile(r"^\d{6}$")

REFERENCE_FIELDS = (
    "utr_number",
    "transaction_id",
    "cheque_number",
    "cheque_date",
    "bank_name",
)


def clean_text(value):
    if value in (None, ""):
        return None
    value = str(value).strip()
    return value or None


def normalize_utr(value):
    """'  abcd 1234 5678 ' -> 'ABCD12345678'"""
    value = clean_text(value)
    if value is None:
        return None
    return re.sub(r"[\s-]", "", value).upper()


def validate_payment_references(payment_mode, data):
    """
    Validates the reference fields for a payment mode.

    `data` holds the FINAL values (for an update: current row values
    merged with what the request sent).

    Returns (cleaned_dict, error_message). error_message is None when valid.
    Fields that do not apply to the mode are set to None, so a payment
    changed from CHEQUE to UPI does not keep old cheque details.
    """
    cleaned = {field: None for field in REFERENCE_FIELDS}

    if payment_mode in UTR_MODES:
        utr = normalize_utr(data.get("utr_number"))

        # if not utr:
        #     return None, f"UTR number is required for {payment_mode} payments."

        if not UTR_PATTERN.match(utr):
            return None, "Invalid UTR number. Use 12 to 22 letters or digits."

        cleaned["utr_number"] = utr
        cleaned["bank_name"] = clean_text(data.get("bank_name"))

    elif payment_mode == "CHEQUE":
        cheque_number = clean_text(data.get("cheque_number"))
        bank_name = clean_text(data.get("bank_name"))
        cheque_date = data.get("cheque_date")

        if not cheque_number or not CHEQUE_PATTERN.match(cheque_number):
            return None, "Cheque number is required and must be 6 digits."

        if not bank_name:
            return None, "Bank name is required for cheque payments."

        if cheque_date and not hasattr(cheque_date, "year"):
            cheque_date = parse_date(str(cheque_date))
            if cheque_date is None:
                return None, "Invalid cheque date. Use YYYY-MM-DD."

        if not cheque_date:
            return None, "Cheque date is required for cheque payments."

        cleaned["cheque_number"] = cheque_number
        cleaned["cheque_date"] = cheque_date
        cleaned["bank_name"] = bank_name[:100]

    elif payment_mode == "ONLINE":
        transaction_id = clean_text(data.get("transaction_id"))

        if not transaction_id:
            return None, "Transaction ID is required for online payments."

        cleaned["transaction_id"] = transaction_id[:100]
        cleaned["utr_number"] = normalize_utr(data.get("utr_number"))  # optional

    elif payment_mode == "CARD":
        cleaned["transaction_id"] = clean_text(data.get("transaction_id"))  # optional

    # CASH: no references, everything stays None.

    return cleaned, None


def utr_used_by_other_payment(school, utr_number, exclude_payment_ids=None):
    """
    The same bank transfer must not be recorded twice.
    When editing, pass the ids of the payment's own rows: they share
    the UTR and must not count as a duplicate.
    """
    from apps.fee.models import StudentFeePayment

    if not utr_number:
        return False

    queryset = StudentFeePayment.objects.filter(
        school=school,
        utr_number=utr_number,
        is_cancelled=False,
    )

    if exclude_payment_ids:
        queryset = queryset.exclude(id__in=exclude_payment_ids)

    return queryset.exists()

import uuid


def new_collection_number():
    """COL- + 12 hex chars, e.g. COL-8F3A1C9E2B7D (same style as TXN-...)."""
    return f"COL-{uuid.uuid4().hex[:12].upper()}"


def receipt_number_in_use(school, receipt_number, exclude_collection=None):
    """
    A paper receipt number may belong to only one collection.
    Rows of the collection being edited are excluded.
    """
    from apps.fee.models import StudentFeePayment

    if not receipt_number:
        return False

    queryset = StudentFeePayment.objects.filter(
        school=school,
        receipt_number=receipt_number,
    )

    if exclude_collection:
        queryset = queryset.exclude(collection_number=exclude_collection)

    return queryset.exists()