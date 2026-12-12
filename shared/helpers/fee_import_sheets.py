"""
Read and clean the school's Excel fee registers (no Django here, so it can
be tested on its own).

    read_receipts(path)     DAILY FEE COLLECTION ... .xlsx  (sheet "Sheet1")
    read_concessions(path)  shamery_foundation ... .xlsx    (Shamary / BM personal / staff lists)
    read_bus_list(path)     BUS_FEE_LIST ... .xlsx          (one sheet per bus)

Matching helpers:
    class_key("VI") -> "6",  class_key("NUR") -> "PP1",  grade_key("Grade 6") -> "6"
    name_match_score("J. SAHAN", "JANNU SAHAN") -> 2  (0 = no match)

Facts about the sheets this code relies on (checked on the 2026-27 files):
  * Dates typed as text are dd/mm/yyyy. Dates Excel turned into real dates
    have day and month swapped (all 1,249 of them have day <= 12), so they
    are swapped back. A year typo (2027 for 2026) is fixed by looking at the
    neighbouring receipts.
  * MODE-A / MODE-B / MODE-C = 1 / 2 / 3 terms. INSTAL I / II / III = term.
  * CASH and SCAN can both be filled on one receipt -> two payment parts.
  * Books price list: NURSERY = PP1, JUNIOR KG = PP2, SENIOR KG = PP3, and
    "NUR" in the register pays the PP1 book price -> NUR is PP1.
"""

import datetime
import difflib
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

import openpyxl

ZERO = Decimal("0.00")

# ---------------------------------------------------------------------
# Fee structure seen in the receipts (2026-27).
# total for MODE-A / MODE-B / MODE-C. Installment split: B 60/40, C 45/35/20.
# Template total = MODE-A, plan charge = MODE-B - A and MODE-C - A.
# Used only with --setup-structure. Edit here if the school says otherwise.
# ---------------------------------------------------------------------
FEE_STRUCTURE = {
    "PP1": (50000, 51000, 52000),
    "PP2": (53000, 54000, 55000),
    "PP3": (57000, 58000, 59000),
    "1": (65500, 67000, 68500),
    "2": (68500, 70000, 71500),
    "3": (71500, 73000, 74500),
    "4": (74000, 76000, 78000),
    "5": (77000, 79000, 81000),
    "6": (81000, 83000, 85000),
    "7": (84500, 87000, 89500),
    "8": (88500, 91000, 93500),
    "9": (92500, 95000, 97500),
    "10": (100000, 103000, 106000),
}

# (terms, plan name, plan_type, [(installment name, percentage, due date)])
COLLECTION_PLANS = {
    1: ("MODE-A (1 Term)", "ANNUAL", [("Full Payment", "100", "2026-04-30")]),
    2: ("MODE-B (2 Terms)", "TERM", [("Term 1", "60", "2026-04-30"),
                                      ("Term 2", "40", "2026-10-31")]),
    3: ("MODE-C (3 Terms)", "TERM", [("Term 1", "45", "2026-04-30"),
                                      ("Term 2", "35", "2026-08-31"),
                                      ("Term 3", "20", "2026-12-31")]),
}

TUITION = "TUITION"
TUITION_FEE_TYPE = "TUITION FEE"
LATE_FEE_TYPE = "LATE FEE"
BUS_FEE_TYPE = "BUS FEE"

# purpose -> fee type name for everything that is not tuition
# (first match wins; checked against the purpose with "/123" removed)
PURPOSE_RULES = [
    (r"^1\s*MONTH", "MONTHLY FEE"),
    (r"^OLD\s+BUS", "OLD BUS FEE DUE"),
    (r"^OL[DF]\s+FEE", "OLD FEE DUE"),
    (r"^OLD", "OLD CERTIFICATE"),
    (r"^BUS", BUS_FEE_TYPE),
    (r"^BOOK", "BOOKS"),
    (r"^UNIFORM", "UNIFORM"),
    (r"^P\.?\s*E\.?\s*T", "P.E.T FEE"),
    (r"^NAR", "NAR"),
    (r"^NAF", "NAF"),
    (r"^(T\.?\s*C|S\.?\s*C)\b", "T.C & S.C"),
    (r"^ADMN\s*CONF", "ADMISSION CONFIRMATION"),
    (r"^ADM", "ADMISSION FEE"),
    (r"^SPORT", "SPORTS FEE"),
    (r"^BONAFIDE", "BONAFIDE CERTIFICATE"),
    (r"^SUMMER", "SUMMER CAMP"),
    (r"^STUDY", "STUDY CERTIFICATE"),
    (r"^CHESS", "CHESS TOURNAMENT"),
    (r"^SKATING", "SKATING"),
    (r"^BELT", "BELT"),
    (r"^JACKET", "JACKET"),
    (r"^NOTE\s*PAD", "NOTEPAD"),
    (r"^DEPOSIT", "DEPOSIT"),
    (r"^D\.?\s*O\.?\s*B", "D.O.B CERTIFICATE"),
    (r"^XTH", "X CLASS IMPROVEMENT"),
    (r"^RETURN", "RETURN AMOUNT"),
]

ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7,
         "VIII": 8, "IX": 9, "X": 10, "XI": 11, "XII": 12}

# register label -> canonical class key
CLASS_ALIASES = {
    "NUR": "PP1", "NURSERY": "PP1", "PP1": "PP1", "PPI": "PP1", "LKG": "PP2",
    "JUNIORKG": "PP2", "PP2": "PP2", "PPII": "PP2", "UKG": "PP3",
    "SENIORKG": "PP3", "PP3": "PP3", "PPIII": "PP3",
}


# ---------------------------------------------------------------------
# small parsers
# ---------------------------------------------------------------------
def money(value):
    """Cell -> Decimal or None. '12,500/-' -> 12500."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return Decimal(str(value)).quantize(Decimal("0.01"))
    text = re.sub(r"[,\s/\-₹]", "", str(value))
    if not text:
        return None
    try:
        return Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def raw_date(value):
    """Cell -> date (day/month swapped back for real Excel dates)."""
    if isinstance(value, datetime.datetime):
        try:
            return datetime.date(value.year, value.day, value.month)
        except ValueError:
            return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        parts = re.split(r"[/.\-]", value.strip())
        if len(parts) == 3:
            try:
                day, month, year = (int(p) for p in parts)
                if year < 100:
                    year += 2000
                return datetime.date(year, month, day)
            except ValueError:
                return None
    return None


def class_key(label):
    """'VI' / '6' / 'Class VI' / 'NUR' / 'PP-1' -> '6' / 'PP1'. None if unknown."""
    if label in (None, ""):
        return None
    if isinstance(label, (int, float)):
        number = int(label)
        return str(number) if 1 <= number <= 12 else None

    text = str(label).upper().strip()
    text = re.sub(r"^(GRADE|CLASS|STD|STANDARD)\b", "", text).strip()
    compact = re.sub(r"[^A-Z0-9]", "", text)

    if compact in CLASS_ALIASES:
        return CLASS_ALIASES[compact]
    if compact in ROMAN:
        return str(ROMAN[compact])

    match = re.fullmatch(r"(\d{1,2})(ST|ND|RD|TH)?", compact)
    if match and 1 <= int(match.group(1)) <= 12:
        return str(int(match.group(1)))
    return None


def grade_key(grade_name):
    """ERP grade name -> same key as class_key()."""
    return class_key(grade_name)


def mode_terms(value):
    text = re.sub(r"\s", "", str(value or "")).upper()
    return {"MODE-A": 1, "MODE-B": 2, "MODE-C": 3, "C-III": 3, "C-II": 2, "C-I": 1}.get(text)


def installment_number(value):
    return ROMAN.get(str(value or "").strip().upper()) if str(value or "").strip().upper() in ("I", "II", "III") else None


def classify_purpose(purpose):
    """-> (category, fee_type_name). Tuition -> (TUITION, TUITION_FEE_TYPE)."""
    text = re.sub(r"\s+", " ", str(purpose or "").upper()).strip()
    if not text:
        return None, None
    if re.match(r"^FE+S?\s*(/|$|\d)", text) or re.match(r"^TU(I)?TION", text):
        return TUITION, TUITION_FEE_TYPE

    base = re.sub(r"[/\s]*\d+\s*$", "", text).strip(" /")
    for pattern, name in PURPOSE_RULES:
        if re.match(pattern, base):
            return name, name

    name = re.sub(r"\s+", " ", base)[:100] or "OTHER"
    return name, name


def percentage_from_text(text):
    """'SHAMARY FOUNDATION 50%' -> 50, '0.25' -> 25, 'TOTAL CONCESSION' -> None."""
    if text in (None, ""):
        return None
    if isinstance(text, (int, float)):
        value = Decimal(str(text))
        return (value * 100).quantize(Decimal("0.01")) if 0 < value <= 1 else None
    s = str(text).upper()
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", s)
    if match:
        return Decimal(match.group(1))
    match = re.fullmatch(r"\s*(0?\.\d+)\s*", s)
    if match:
        return (Decimal(match.group(1)) * 100).quantize(Decimal("0.01"))
    if "FULL" in s or "TOTAL CONCESSION" in s:
        return Decimal("100")
    return None


# ---------------------------------------------------------------------
# names
# ---------------------------------------------------------------------
NAME_ALIASES = {
    "MD": "MOHAMMED", "MOHD": "MOHAMMED", "MOHAMMAD": "MOHAMMED", "MUHAMMAD": "MOHAMMED",
    "MUHAMMED": "MOHAMMED", "MAHAMMAD": "MOHAMMED", "MOHAMED": "MOHAMMED", "MOHMMED": "MOHAMMED",
    "SK": "SHAIK", "SHAIKH": "SHAIK", "SHEIK": "SHAIK", "SHAIKE": "SHAIK",
    "SYD": "SYED", "SAYED": "SYED",
}


def name_tokens(name):
    """'J. SAHAN' -> ['J', 'SAHAN'];  'MD.SHAYAN' -> ['MOHAMMED', 'SHAYAN']"""
    text = re.sub(r"[^A-Z ]", " ", str(name or "").upper())
    return [NAME_ALIASES.get(t, t) for t in text.split() if t]


def normal_name(name):
    return " ".join(name_tokens(name))


def _soft(token, drop_vowels=True):
    """Sound-alike form: SHRESTA / SRESHTA -> SRESTA, SIYONA / SEYONA -> SIONA."""
    t = token
    for a, b in (("TH", "T"), ("SH", "S"), ("PH", "F"), ("KH", "K"), ("EE", "I"),
                 ("OO", "U"), ("Y", "I"), ("W", "V"), ("Z", "S"), ("Q", "K")):
        t = t.replace(a, b)
    t = re.sub(r"(.)\1+", r"\1", t)              # double letters
    if drop_vowels:
        t = re.sub(r"(?<=.)[AEIOU]", "", t)         # vowels after the first letter
    return t


def _token_equal(a, b):
    """Same word, allowing spelling / sound differences in longer words."""
    if a == b:
        return True
    if min(len(a), len(b)) == 3 and _soft(a, drop_vowels=False) == _soft(b, drop_vowels=False):
        return True                                  # SREE = SRI, but SAI != SIA
    if len(a) >= 4 and len(b) >= 4:
        if _soft(a) == _soft(b):
            return True
        if len(a) >= 5 and len(b) >= 5:
            return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85
    return False


def _is_short_form(token):
    """'J', 'CH', 'SS', 'RR': an initial or a few consonants written as an initial."""
    return len(token) == 1 or (len(token) <= 3 and not re.search(r"[AEIOUY]", token))


def _short_form_of(short, word):
    """'J' for JANNU, 'CH' for CHENNURI, 'SS' for S S / SS."""
    if not _is_short_form(short):
        return False
    if len(short) == 1 or len(word) == 1:
        return short[0] == word[0]
    return word.startswith(short) or (_is_short_form(word) and word == short)


def _covers(src, dst):
    """
    Every token of src matches a different token of dst.
    -> (ok, number of full-word matches)
    An initial matches a word with that first letter. A full word may match
    an initial in dst only if the names also share at least one full word
    (checked by the caller via the count).
    """
    free = list(dst)
    full_matches = 0
    # full words first (so they take the full words), initials last
    for token in sorted(src, key=len, reverse=True):
        hit = None
        if not _is_short_form(token):
            for i, other in enumerate(free):
                if not _is_short_form(other) and _token_equal(token, other):
                    hit = i
                    full_matches += 1
                    break
        if hit is None:
            for i, other in enumerate(free):
                if _short_form_of(token, other) or _short_form_of(other, token):
                    hit = i
                    break
        if hit is None:
            return False, 0
        free.pop(hit)
    return True, full_matches


def name_match_score(sheet_name, erp_name):
    """
    3 = same words (any order)
    2 = same number of words, initials allowed ('J SAHAN' = 'JANNU SAHAN')
    1 = one name is a shorter form of the other ('FARHAN ALI' = 'MOHAMMED FARHAN ALI')
    0 = no match
    Always needs at least one full word in common, so 'S ASHWITH' never
    matches 'SAFOORA' and 'H SANVITHA' never matches 'S HANSINI'.
    """
    a, b = name_tokens(sheet_name), name_tokens(erp_name)
    if not a or not b:
        return 0
    if sorted(a) == sorted(b):
        return 3
    if "".join(a) == "".join(b):                     # 'NUHARIFAH' = 'NUHA RIFAH'
        return 3

    if len(a) == len(b):
        ok, full = _covers(a, b)
        if ok and full >= 1:
            return 2

    shorter, longer = (a, b) if len(a) < len(b) else (b, a)
    ok, full = _covers(shorter, longer)
    long_in_shorter = sum(1 for t in shorter if not _is_short_form(t))
    # partial: every full word of the shorter name must be a full word in the longer one
    if ok and full >= 1 and full == long_in_shorter:
        return 1
    return 0


# ---------------------------------------------------------------------
# rows
# ---------------------------------------------------------------------
@dataclass
class Receipt:
    row: int                    # Excel row number
    receipt_no: str
    date: datetime.date
    purpose: str
    category: str               # TUITION / BOOKS / BUS FEE / ...
    fee_type_name: str
    admission_no: str
    name: str
    class_label: str
    class_key: str
    terms: int                  # 1/2/3 (tuition only)
    installment: int            # 1/2/3 (tuition only)
    cash: Decimal
    scan: Decimal
    late_fee: Decimal
    remarks: str
    warnings: list = field(default_factory=list)

    @property
    def amount(self):
        return (self.cash or ZERO) + (self.scan or ZERO)


@dataclass
class Concession:
    sheet: str
    row: int
    name: str
    class_label: str
    class_key: str
    kind: str                   # SHAMARY FOUNDATION / BIG MASTER'S PERSONAL / STAFF CONCESSION / ...
    percentage: Decimal         # 50 for 50%
    total_fee: Decimal
    concession_amount: Decimal
    terms: int
    reason: str
    concession_type: str = None     # PERCENTAGE / FLAT / None (= don't apply)
    concession_value: Decimal = None
    problem: str = None             # why it can't be applied automatically


KNOWN_KINDS = ("SHAMARY", "MASTER", "STAFF", "CONCESSION", "PERSONAL")


@dataclass
class BusRow:
    sheet: str
    row: int
    name: str
    class_label: str
    class_key: str
    total: Decimal
    paid: Decimal


def _header_index(header, *names):
    """Position of the first header cell containing any of names."""
    for i, cell in enumerate(header):
        text = re.sub(r"\s+", " ", str(cell or "").upper()).strip()
        if any(n in text for n in names):
            return i
    return None


def read_receipts(path, sheet="Sheet1"):
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    ws = wb[sheet]

    rows = list(ws.iter_rows(values_only=True))
    header_row = next(
        i for i, r in enumerate(rows)
        if r and any(str(c or "").strip().upper() == "PURPOSE" for c in r)
    )
    h = rows[header_row]
    col = {
        "date": _header_index(h, "DATE"),
        "receipt": _header_index(h, "RECEIPT", "RC NO"),
        "purpose": _header_index(h, "PURPOSE"),
        "admn": _header_index(h, "ADMN"),
        "name": _header_index(h, "STUDENT"),
        "class": _header_index(h, "CLASS"),
        "mode": _header_index(h, "MODE"),
        "inst": _header_index(h, "INSTAL"),
        "cash": _header_index(h, "CASH"),
        "scan": _header_index(h, "SCAN"),
        "late": _header_index(h, "LATE"),
        "remarks": _header_index(h, "REMARK"),
    }

    def cell(r, key):
        i = col[key]
        return r[i] if i is not None and i < len(r) else None

    receipts = []
    for offset, r in enumerate(rows[header_row + 1:], start=header_row + 2):
        if not r or not any(v not in (None, "") for v in r):
            continue
        purpose = str(cell(r, "purpose") or "").strip()
        name = str(cell(r, "name") or "").strip()
        cash, scan = money(cell(r, "cash")), money(cell(r, "scan"))
        if not purpose and not name and not cash and not scan:
            continue

        category, fee_type_name = classify_purpose(purpose)
        warnings = []
        if category is None:
            warnings.append("no purpose")
        for label, raw, parsed in (("CASH", cell(r, "cash"), cash), ("SCAN", cell(r, "scan"), scan)):
            if raw not in (None, "") and parsed is None:
                warnings.append(f"{label} not a number: {raw!r}")
            if parsed is not None and parsed < 0:
                warnings.append(f"{label} is negative")

        terms = mode_terms(cell(r, "mode")) if category == TUITION else None
        if category == TUITION and terms is None and cell(r, "mode"):
            warnings.append(f"unknown MODE {cell(r, 'mode')!r}")

        admn = cell(r, "admn")
        receipts.append(Receipt(
            row=offset,
            receipt_no=str(cell(r, "receipt") or "").strip(),
            date=raw_date(cell(r, "date")),
            purpose=purpose,
            category=category,
            fee_type_name=fee_type_name,
            admission_no=str(int(admn) if isinstance(admn, float) else admn).strip() if admn not in (None, "") else "",
            name=name,
            class_label=str(cell(r, "class") or "").strip(),
            class_key=class_key(cell(r, "class")),
            terms=terms,
            installment=installment_number(cell(r, "inst")) if category == TUITION else None,
            cash=cash if cash and cash > 0 else None,
            scan=scan if scan and scan > 0 else None,
            late_fee=money(cell(r, "late")),
            remarks=str(cell(r, "remarks") or "").strip(),
            warnings=warnings,
        ))

    _fix_dates(receipts)
    return receipts


def _fix_dates(receipts, today=None):
    """Missing / impossible dates -> date of the previous receipt (register is in order)."""
    today = today or datetime.date.today()
    previous = None
    for receipt in receipts:
        d = receipt.date
        if d and d > today:
            try:
                fixed = d.replace(year=d.year - 1)
            except ValueError:
                fixed = None
            if fixed and (previous is None or fixed >= previous - datetime.timedelta(days=45)) and fixed <= today:
                receipt.warnings.append(f"date {d} fixed to {fixed}")
                d = fixed
            else:
                d = None
        if d is None:
            if previous:
                receipt.warnings.append(f"no/invalid date, used previous {previous}")
            d = previous
        receipt.date = d
        if d:
            previous = d


def read_concessions(path):
    """
    All concession tables in the workbook. A sheet can hold more than one
    table; a new header row (with 'CLASS' and a name column) restarts the
    column map. Summary sheets without names are skipped.
    """
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out = []
    titles = {ws.title for ws in wb.worksheets}

    for ws in wb.worksheets:
        title = ws.title
        # "BM PERSONAL 24-25 (2)" is an older copy of "BM PERSONAL 24-25"
        base = re.sub(r"\s*\(\d+\)\s*$", "", title)
        if base != title and base in titles:
            continue
        sheet_kind = (
            "SHAMARY FOUNDATION" if "SHAM" in title.upper() or "2025" in title or "2026" in title
            else None
        )
        col = None
        for row_no, r in enumerate(ws.iter_rows(values_only=True), start=1):
            if not r:
                continue
            cells = [str(c or "").upper() for c in r]
            if any("CLASS" == c.strip() for c in cells) and any("NAME" in c for c in cells):
                col = {
                    "class": _header_index(r, "CLASS"),
                    "name": _header_index(r, "STUDENT NAME", "NAME OF THE STUDENT"),
                    "staff": _header_index(r, "STAFF NAME"),
                    "nature": _header_index(r, "NATURE"),
                    "pct": _header_index(r, "PERCENTAGE"),
                    "mode": _header_index(r, "MODE"),
                    "total": _header_index(r, "TOTAL FEE"),
                    "conc": _header_index(r, "CONCESSION AMOUNT"),
                    "reason": _header_index(r, "REASON", "REMARK"),
                }
                continue
            if col is None or col["name"] is None or not isinstance(r[0], (int, float)):
                continue

            def cell(key):
                i = col[key]
                return r[i] if i is not None and i < len(r) else None

            name = str(cell("name") or "").strip()
            if not name:
                continue

            nature = str(cell("nature") or "").strip().upper()
            problem = None
            if nature and re.fullmatch(r"[\d\s+]+", nature):
                problem = "columns don't match this table's header (row from another list?)"
            if not nature or not any(k in nature for k in KNOWN_KINDS):
                nature = ""
            kind = nature or sheet_kind or "OTHER CONCESSION"

            raw_pct = cell("pct")
            pct = percentage_from_text(raw_pct)
            total = money(cell("total"))
            conc = money(cell("conc"))

            if isinstance(raw_pct, (int, float)) and raw_pct > 1:
                problem = problem or f"PERCENTAGE column has {raw_pct} (columns shifted?)"
            if raw_pct in (None, "") and total and conc is not None and not problem:
                pct = (conc * 100 / total).quantize(Decimal("0.01"))

            concession_type = concession_value = None
            if not problem and total and conc is not None and conc >= total > 0:
                pct = Decimal("100")                     # full concession
            if not problem:
                if total and conc is not None and conc > 0 and (
                    pct is None or abs(total * pct / 100 - conc) > 1
                ):
                    concession_type, concession_value = "FLAT", conc
                elif pct is not None and pct > 0:
                    concession_type, concession_value = "PERCENTAGE", min(pct, Decimal("100"))
                else:
                    problem = "no percentage or concession amount"

            label = kind.title()
            if concession_type == "PERCENTAGE":
                label += f" {concession_value.normalize():f}%"
            elif concession_type == "FLAT":
                label += f" Rs {concession_value.normalize():f}"
            reason_parts = [label]
            if cell("staff"):
                reason_parts.append(f"staff: {str(cell('staff')).strip()}")
            if cell("reason"):
                reason_parts.append(str(cell("reason")).strip())

            out.append(Concession(
                sheet=title,
                row=row_no,
                name=name,
                class_label=str(cell("class") or "").strip(),
                class_key=class_key(cell("class")),
                kind=kind,
                percentage=pct,
                total_fee=total,
                concession_amount=conc,
                terms=mode_terms(cell("mode")),
                reason=" - ".join(reason_parts)[:255],
                concession_type=concession_type,
                concession_value=concession_value,
                problem=problem,
            ))
    return out


def receipt_key(value):
    """'0004' / '004' / 4 -> '4' (so register and other lists compare)."""
    digits = re.sub(r"\D", "", str(value or ""))
    return str(int(digits)) if digits else None


@dataclass
class ReceiptOwner:
    receipt_key: str
    admission_no: str
    full_name: str
    class_label: str
    row: int


def read_receipt_map(path):
    """
    School's list: Receipt No. | Admission Number | Full Name | Class ...
    -> {receipt_key: ReceiptOwner}. Rows without receipt or admission number are skipped.
    """
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out = {}
    for ws in wb.worksheets:
        col = None
        for row_no, r in enumerate(ws.iter_rows(values_only=True), start=1):
            if not r:
                continue
            if col is None:
                header = [str(c or "").upper() for c in r]
                if any("RECEIPT" in c for c in header) and any("ADMISSION" in c for c in header):
                    col = {
                        "receipt": _header_index(r, "RECEIPT"),
                        "adm": _header_index(r, "ADMISSION"),
                        "name": _header_index(r, "FULL NAME", "NAME"),
                        "class": _header_index(r, "CLASS"),
                    }
                continue
            key = receipt_key(r[col["receipt"]])
            adm = r[col["adm"]]
            if not key or adm in (None, ""):
                continue
            adm = str(int(adm) if isinstance(adm, float) else adm).strip()
            out[key] = ReceiptOwner(
                receipt_key=key,
                admission_no=adm,
                full_name=str(r[col["name"]] or "").strip() if col["name"] is not None else "",
                class_label=str(r[col["class"]] or "").strip() if col["class"] is not None else "",
                row=row_no,
            )
    return out


def read_bus_list(path):
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out = []
    for ws in wb.worksheets:
        col = None
        for row_no, r in enumerate(ws.iter_rows(values_only=True), start=1):
            if not r:
                continue
            if any("NAME OF THE STUDENT" in str(c or "").upper() for c in r):
                col = {
                    "name": _header_index(r, "NAME OF THE STUDENT"),
                    "class": _header_index(r, "CLASS"),
                    "total": _header_index(r, "TOTAL BUS FEE", "TOTAL"),
                    "paid": _header_index(r, "PAID"),
                }
                continue
            if col is None or not isinstance(r[0], (int, float)):
                continue
            name = str(r[col["name"]] or "").strip()
            if not name:
                continue
            out.append(BusRow(
                sheet=ws.title,
                row=row_no,
                name=name,
                class_label=str(r[col["class"]] or "").strip(),
                class_key=class_key(r[col["class"]]),
                total=money(r[col["total"]]),
                paid=money(r[col["paid"]]) if col["paid"] is not None else None,
            ))
    return out
