"""
Import the school's Excel fee registers into the ERP.

    python manage.py import_fee_records \
        --school <school uuid> --academic-year <academic year uuid> \
        --receipts "DAILY_FEE_COLLECTION_2026-2027.xlsx" \
        --concessions "shamery_foundation.xlsx" \
        --bus "BUS_FEE_LIST_2026-2027.xlsx" \
        --user <user uuid shown as 'collected by'> \
        --setup-structure            # create tuition templates / plans if missing
        [--commit]                   # without it: DRY RUN, nothing is saved

What it does, per student found in the ERP:
  Tuition  -> assignment with MODE-A/B/C plan (+ concession from the lists),
              fees generated per installment, receipts allocated to the
              installment written in the register (I / II / III).
  Others   -> books, uniform, bus, P.E.T, NAR, T.C ... one fee row per
              student per fee type (template "OTHER CHARGES" of the grade),
              total = what was paid, one payment per receipt.
  Late fee -> its own "LATE FEE" row.

Safe to run again: a receipt number already in student_fee_payments for this
school is skipped. A dry run does all the work inside a transaction and rolls
it back, so the report shows exactly what --commit would do.

Reports go to --report-dir (default ./fee_import_report):
  summary.txt, students_matched.csv, receipts_not_imported.csv,
  tuition_issues.csv, concessions.csv, errors.csv
"""

import csv
import re
import datetime
import os
from collections import Counter, defaultdict
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.core.models import UserMaster
from apps.fee.models import (
    FeeCollectionPlan,
    FeeInstallment,
    FeeTemplate,
    FeeTemplateCollectionPlan,
    FeeTemplateItem,
    FeeType,
    StudentFee,
    StudentFeeAssignment,
    StudentFeePayment,
)
from apps.school.models import School
from apps.school.models.school import AcademicYear, Grade, Student
from shared.helpers.fee_import_sheets import class_key as _class_key
from shared.helpers.fee_import_sheets import (
    BUS_FEE_TYPE,
    COLLECTION_PLANS,
    FEE_STRUCTURE,
    LATE_FEE_TYPE,
    TUITION,
    TUITION_FEE_TYPE,
    grade_key,
    name_match_score,
    name_tokens,
    normal_name,
    percentage_from_text,
    read_bus_list,
    read_concessions,
    read_receipt_map,
    read_receipts,
    receipt_key,
)
from shared.helpers.fee_payment import new_collection_number
from shared.utils.fee import generate_student_fees, get_template_plan, refresh_student_fee_summary

IST = ZoneInfo("Asia/Kolkata")
ZERO = Decimal("0.00")
OTHER_TEMPLATE_NAME = "OTHER CHARGES"
EXCESS_FEE_TYPE = "EXCESS FEE PAID"
CONCESSION_WORDS = ("CONCESSION", "SHAMARY", "STAFF", "PERSONAL", "SPONSOR")


class DryRunRollback(Exception):
    pass


class StudentSkip(Exception):
    pass


class Command(BaseCommand):
    help = "Import Excel fee registers (receipts, concessions, bus list). Dry run unless --commit."

    # ------------------------------------------------------------------
    def add_arguments(self, parser):
        parser.add_argument("--school", required=True, help="School id")
        parser.add_argument("--academic-year", required=True, help="Academic year id")
        parser.add_argument("--receipts", required=True, help="DAILY FEE COLLECTION .xlsx")
        parser.add_argument("--receipts-sheet", default="Sheet1")
        parser.add_argument("--concessions", help="Concession lists .xlsx (Shamary / BM / staff)")
        parser.add_argument("--bus", help="BUS FEE LIST .xlsx (sets the bus fee total)")
        parser.add_argument("--user", help="User id saved as 'collected by' / 'assigned by'")
        parser.add_argument("--receipt-map",
                            help="School's list: Receipt No. | Admission Number | Full Name | Class (.xlsx)")
        parser.add_argument("--student-map", help="CSV: sheet_name,class,admission_number (manual matches)")
        parser.add_argument("--overrides",
                            help="CSV: admission_number,mode,concession_type,concession_value,reason "
                                 "(mode A/B/C; concession_type FLAT/PERCENTAGE/NONE; empty = use the sheets)")
        parser.add_argument("--skip-students",
                            help="Admission numbers to leave without fees, comma separated (e.g. test accounts). "
                                 "Their unpaid fee rows are removed with --replace-unpaid-fees.")
        parser.add_argument("--grade-map", help="Override class -> ERP grade name, e.g. 'PP1=Nursery,PP2=LKG'")
        parser.add_argument("--setup-structure", action="store_true",
                            help="Create tuition fee type, templates, MODE-A/B/C plans and plan charges if missing")
        parser.add_argument("--replace-unpaid-fees", action="store_true",
                            help="Fee rows already in SchoolFirst for the tuition template with NO payment are "
                                 "deleted and generated again from the sheet (plan + concession)")
        parser.add_argument("--categories",
                            help="Only these, comma separated, e.g. 'TUITION,BOOKS,BUS FEE'")
        parser.add_argument("--limit", type=int, help="Only the first N matched students (for testing)")
        parser.add_argument("--report-dir", default="fee_import_report")
        parser.add_argument("--commit", action="store_true", help="Save. Without it nothing is written.")

    # ------------------------------------------------------------------
    def handle(self, *args, **opts):
        self.opts = opts
        self.commit = opts["commit"]
        self.today = timezone.now().astimezone(IST).date()

        self.school = School.objects.filter(id=opts["school"]).first()
        if not self.school:
            raise CommandError("School not found.")
        self.year = AcademicYear.objects.filter(id=opts["academic_year"], school=self.school).first()
        if not self.year:
            raise CommandError("Academic year not found for this school.")
        self.user = UserMaster.objects.filter(id=opts["user"]).first() if opts.get("user") else None
        if opts.get("user") and not self.user:
            raise CommandError("User not found.")

        self.categories = (
            {c.strip().upper() for c in opts["categories"].split(",")} if opts.get("categories") else None
        )

        # reports
        self.matched_rows = []
        self.not_imported = []          # receipts
        self.tuition_issues = []
        self.concession_rows = []
        self.errors = []
        self.template_changes = []
        self.created = Counter()
        self._seen_match = set()
        self.imported_money = defaultdict(lambda: defaultdict(lambda: ZERO))   # category -> mode -> amount

        self.stdout.write(self.style.WARNING(
            "COMMIT: data will be saved." if self.commit else "DRY RUN: nothing will be saved."
        ))

        self.load_sheets()
        self.load_erp()
        self.match_everything()

        try:
            with transaction.atomic():
                self.prepare_structure()
                self.import_students()
                if not self.commit:
                    raise DryRunRollback()
        except DryRunRollback:
            self.stdout.write("Dry run finished, all changes rolled back.")

        self.write_reports()

    # ------------------------------------------------------------------
    # 1. sheets
    # ------------------------------------------------------------------
    def load_sheets(self):
        self.receipts = read_receipts(self.opts["receipts"], self.opts["receipts_sheet"])
        self.concessions = read_concessions(self.opts["concessions"]) if self.opts.get("concessions") else []
        self.bus_rows = read_bus_list(self.opts["bus"]) if self.opts.get("bus") else []
        self.receipt_map = read_receipt_map(self.opts["receipt_map"]) if self.opts.get("receipt_map") else {}

        self.sheet_money = defaultdict(lambda: defaultdict(lambda: ZERO))
        for r in self.receipts:
            if r.category:
                self.sheet_money[r.category]["CASH"] += r.cash or ZERO
                self.sheet_money[r.category]["UPI"] += r.scan or ZERO
            if r.late_fee and r.late_fee > 0:
                self.sheet_money[LATE_FEE_TYPE]["ANY"] += r.late_fee

        self.stdout.write(
            f"Read {len(self.receipts)} receipts, {len(self.concessions)} concession rows, "
            f"{len(self.bus_rows)} bus rows, {len(self.receipt_map)} receipts in the receipt list."
        )

    # ------------------------------------------------------------------
    # 2. ERP grades and students
    # ------------------------------------------------------------------
    def load_erp(self):
        grades = list(Grade.objects.filter(school=self.school, academic_year=self.year))
        self.grade_by_key = {}
        duplicate_keys = defaultdict(list)
        for g in grades:
            key = grade_key(g.name)
            if key:
                duplicate_keys[key].append(g)
                self.grade_by_key.setdefault(key, g)

        for item in (self.opts.get("grade_map") or "").split(","):
            if "=" in item:
                key, name = (x.strip() for x in item.split("=", 1))
                grade = next((g for g in grades if g.name.strip().lower() == name.lower()), None)
                if not grade:
                    raise CommandError(f"--grade-map: grade '{name}' not found.")
                self.grade_by_key[key.upper()] = grade
                duplicate_keys.pop(key.upper(), None)

        for key, items in duplicate_keys.items():
            if len(items) > 1:
                self.stdout.write(self.style.WARNING(
                    f"Class {key} matches several grades {[g.name for g in items]}; "
                    f"using '{self.grade_by_key[key].name}'. Use --grade-map to choose."
                ))

        unmapped = [g.name for g in grades if not grade_key(g.name)]
        self.stdout.write("Grades: " + ", ".join(
            f"{k}={g.name}" for k, g in sorted(self.grade_by_key.items(), key=lambda kv: kv[0])
        ))
        if unmapped:
            self.stdout.write(self.style.WARNING(f"Grades not understood (use --grade-map): {unmapped}"))

        self.students = list(
            Student.objects.filter(school=self.school, academic_year=self.year)
            .select_related("grade")
        )
        self.student_by_id = {s.id: s for s in self.students}
        self.students_by_grade = defaultdict(list)
        for s in self.students:
            self.students_by_grade[s.grade_id].append(s)
        self.student_by_admission = {
            str(s.admission_number).strip().upper(): s for s in self.students if s.admission_number
        }
        self.stdout.write(f"ERP students in this academic year: {len(self.students)}")

        self.manual = {}
        if self.opts.get("student_map"):
            with open(self.opts["student_map"], newline="", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    adm = (row.get("admission_number") or "").strip().upper()
                    student = self.student_by_admission.get(adm)
                    if not student:
                        raise CommandError(f"--student-map: admission number {adm} not found.")
                    key = (normal_name(row.get("sheet_name")), (row.get("class") or "").strip().upper())
                    self.manual[key] = student

        self.skip_ids = set()
        for adm in (self.opts.get("skip_students") or "").split(","):
            adm = adm.strip().upper()
            if not adm:
                continue
            student = self.student_by_admission.get(adm)
            if not student:
                raise CommandError(f"--skip-students: admission number {adm} not found.")
            self.skip_ids.add(student.id)
        if self.skip_ids:
            self.stdout.write(f"Skipping {len(self.skip_ids)} students (no fees).")

        self.overrides = {}
        if self.opts.get("overrides"):
            with open(self.opts["overrides"], newline="", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    adm = (row.get("admission_number") or "").strip().upper()
                    if not adm:
                        continue
                    student = self.student_by_admission.get(adm)
                    if not student:
                        raise CommandError(f"--overrides: admission number {adm} not found.")
                    mode = (row.get("mode") or "").strip().upper().replace("MODE-", "").replace("MODE ", "")
                    terms = {"A": 1, "B": 2, "C": 3, "1": 1, "2": 2, "3": 3}.get(mode) if mode else None
                    if mode and terms is None:
                        raise CommandError(f"--overrides: {adm} mode '{row.get('mode')}' must be A, B or C.")
                    ctype = (row.get("concession_type") or "").strip().upper() or None
                    if ctype not in (None, "FLAT", "PERCENTAGE", "NONE"):
                        raise CommandError(f"--overrides: {adm} concession_type must be FLAT, PERCENTAGE or NONE.")
                    cvalue = None
                    if ctype in ("FLAT", "PERCENTAGE"):
                        try:
                            cvalue = Decimal(str(row.get("concession_value")).strip())
                        except Exception:
                            raise CommandError(f"--overrides: {adm} concession_value must be a number.")
                        if cvalue <= 0 or (ctype == "PERCENTAGE" and cvalue > 100):
                            raise CommandError(f"--overrides: {adm} concession_value out of range.")
                    self.overrides[student.id] = {
                        "terms": terms, "ctype": ctype, "cvalue": cvalue,
                        "reason": (row.get("reason") or "").strip() or "Override from accounts",
                    }
            self.stdout.write(f"Overrides loaded: {len(self.overrides)}")

    # ------------------------------------------------------------------
    # 3. matching
    # ------------------------------------------------------------------
    def find_student(self, name, class_label, class_key_value, admission_no="", next_class_ok=False):
        """-> (student or None, how, note)"""
        key = (normal_name(name), (class_label or "").strip().upper())
        if key in self.manual:
            return self.manual[key], "manual map", ""

        if admission_no:
            student = self.student_by_admission.get(admission_no.strip().upper())
            # the register's ADMN NO column has typos: trust it only if the name agrees
            if student and name_match_score(name, student.name) > 0:
                return student, "admission number", ""

        if not name_tokens(name):
            return None, "", "no name"

        def search(students):
            scored = [(name_match_score(name, s.name), s) for s in students]
            scored = [x for x in scored if x[0] > 0]
            if not scored:
                return None, 0, []
            best = max(x[0] for x in scored)
            top = [s for score, s in scored if score == best]
            return (top[0] if len(top) == 1 else None), best, top

        keys = [class_key_value] if class_key_value else []
        if next_class_ok and class_key_value:
            keys.append(_next_class(class_key_value))       # last year's lists

        for i, k in enumerate(keys):
            grade = self.grade_by_key.get(k)
            if not grade:
                continue
            student, score, top = search(self.students_by_grade[grade.id])
            if student:
                how = {3: "same name", 2: "name with initials", 1: "partial name"}[score]
                return student, how + (" (next class)" if i else ""), ""
            if len(top) > 1:
                return None, "", "ambiguous: " + "; ".join(
                    f"{s.name} ({s.admission_number})" for s in top[:5]
                )

        # one class up / down (register class typos), exact name only
        near_keys = {_next_class(class_key_value), _previous_class(class_key_value)} if class_key_value else set()
        near_grades = {self.grade_by_key[k].id for k in near_keys if k in self.grade_by_key}
        exact = [
            s for s in self.students
            if (s.grade_id in near_grades or not class_key_value) and name_match_score(name, s.name) == 3
        ]
        if len(exact) == 1:
            return exact[0], "same name, next/previous class", f"ERP grade {exact[0].grade.name}"
        if len(exact) > 1:
            return None, "", "ambiguous (other grades): " + "; ".join(
                f"{s.name} {s.grade.name} ({s.admission_number})" for s in exact[:5]
            )
        if class_key_value and class_key_value not in self.grade_by_key:
            return None, "", f"class '{class_label}' has no ERP grade"
        return None, "", "no student with this name in the class"

    def match_everything(self):
        cache = {}
        self.receipts_by_student = defaultdict(list)
        self.map_problems = []
        learned = {}        # (register name, class) -> student, learned from the receipt list

        wanted = []
        for r in self.receipts:
            if self.categories and (r.category or "").upper() not in self.categories:
                continue
            if r.category is None:
                self.skip_receipt(r, "no purpose")
                continue
            if r.amount <= 0 and not (r.late_fee and r.late_fee > 0):
                self.skip_receipt(r, "no amount")
                continue
            wanted.append(r)

        trusted = set()     # (register name, class, student) confirmed by the receipt list

        def assign(r, student, how, note=""):
            self.receipts_by_student[student.id].append(r)
            if how.startswith(("receipt list", "same register name as", "manual map")):
                trusted.add((normal_name(r.name), r.class_key, student.id))
            key = (normal_name(r.name), r.class_key, student.id)
            if key not in self._seen_match:
                self._seen_match.add(key)
                self.matched_rows.append([
                    "receipts", r.name, r.class_label, student.name, student.admission_number,
                    student.grade.name, how, note,
                ])

        # pass 1: receipts in the school's receipt list (receipt no -> admission no)
        rest = []
        for r in wanted:
            owner = self.receipt_map.get(receipt_key(r.receipt_no))
            if owner is None:
                rest.append(r)
                continue
            student = self.student_by_admission.get(owner.admission_no.upper())
            if student and (
                name_match_score(owner.full_name, student.name) > 0
                or name_match_score(r.name, student.name) > 0
            ):
                assign(r, student, "receipt list")
                learned.setdefault((normal_name(r.name), r.class_key), student)
                continue
            # list and ERP disagree: report, then try the list's full name, then the register name
            erp = f"ERP {owner.admission_no} = {student.name} ({student.grade.name})" if student \
                else f"admission {owner.admission_no} not in ERP"
            self.map_problems.append([
                r.receipt_no, r.name, r.class_label, owner.admission_no, owner.full_name,
                owner.class_label, erp,
            ])
            student, how, note = self.find_student(
                owner.full_name or r.name, owner.class_label or r.class_label,
                _class_key(owner.class_label) or r.class_key,
            )
            if student is None:
                student, how, note = self.find_student(r.name, r.class_label, r.class_key, r.admission_no)
            if student:
                assign(r, student, how + " (receipt list didn't match ERP)", note)
            else:
                self.skip_receipt(r, f"receipt list: {erp}; name: {note}")

        # same register name, class one up/down (NAR / NAF receipts often carry next year's class)
        learned_by_name = defaultdict(set)
        for (name_key, ck), student in learned.items():
            learned_by_name[name_key].add((ck, student))

        def learned_near(r):
            near = {_next_class(r.class_key), _previous_class(r.class_key)} if r.class_key else set()
            hits = {st for ck, st in learned_by_name.get(normal_name(r.name), ()) if ck in near}
            return next(iter(hits)) if len(hits) == 1 else None

        # pass 2: everything else - first what the receipt list taught us, then names
        for r in rest:
            student = learned.get((normal_name(r.name), r.class_key))
            if student:
                assign(r, student, "same register name as a receipt-list receipt")
                continue
            student = learned_near(r)
            if student:
                assign(r, student, "same register name as a receipt-list receipt (class one off)")
                continue
            key = (normal_name(r.name), r.class_key, r.admission_no)
            if key not in cache:
                cache[key] = self.find_student(r.name, r.class_label, r.class_key, r.admission_no)
            student, how, note = cache[key]
            if student is None:
                self.skip_receipt(r, note)
                continue
            assign(r, student, how, note)

        # register names that don't look like the ERP name and weren't confirmed by the list
        doubtful = defaultdict(set)
        for student_id, rs in self.receipts_by_student.items():
            student = self.student_by_id[student_id]
            for r in rs:
                key = (normal_name(r.name), r.class_key, student_id)
                if key not in trusted and name_match_score(r.name, student.name) < 2:
                    doubtful[student_id].add((r.name, r.class_label))
        for sid, names in doubtful.items():
            s = self.student_by_id[sid]
            self.tuition_issues.append([
                s.name, s.admission_number, s.grade.name,
                "check match (name only partly matches)",
                "; ".join(f"{n} ({c})" for n, c in sorted(names)),
            ])

        # concessions: prefer this year's lists, then workbook order
        self.concession_by_student = {}
        ordered = sorted(self.concessions, key=lambda c: (0 if "2026" in c.sheet else 1))
        for c in ordered:
            student, how, note = self.find_student(c.name, c.class_label, c.class_key, next_class_ok=True)
            status = ""
            if student is None:
                status = "not matched: " + note
            elif c.problem:
                status = "not applied: " + c.problem
            elif student.id in self.concession_by_student:
                status = "duplicate (another list already used)"
            else:
                self.concession_by_student[student.id] = c
                status = "matched"
            self.concession_rows.append([
                c.sheet, c.row, c.name, c.class_label, c.kind, c.concession_type or "",
                c.concession_value or "", student.name if student else "",
                student.admission_number if student else "", how, status,
            ])

        # bus list totals
        self.bus_total_by_student = {}
        for b in self.bus_rows:
            student, how, note = self.find_student(b.name, b.class_label, b.class_key, next_class_ok=True)
            if student and b.total:
                self.bus_total_by_student[student.id] = max(
                    b.total, self.bus_total_by_student.get(student.id, ZERO)
                )
            self.matched_rows.append([
                f"bus:{b.sheet}", b.name, b.class_label, student.name if student else "",
                student.admission_number if student else "", student.grade.name if student else "",
                how, note,
            ])

        # receipts already in the ERP
        numbers = {r.receipt_no for rs in self.receipts_by_student.values() for r in rs if r.receipt_no}
        self.existing_receipts = set(
            StudentFeePayment.all_objects.filter(school=self.school, receipt_number__in=numbers)
            .values_list("receipt_number", flat=True)
        )

        self.stdout.write(
            f"Matched {len(self.receipts_by_student)} students; "
            f"{len(self.not_imported)} receipts can't be matched; "
            f"{len(self.concession_by_student)} concessions matched; "
            f"{len(self.existing_receipts)} receipt numbers already in ERP (skipped)."
        )

    def skip_receipt(self, r, reason, extra=""):
        self.not_imported.append([
            r.row, r.receipt_no, r.date, r.name, r.class_label, r.purpose, r.category,
            r.cash or "", r.scan or "", r.late_fee or "", reason, extra, "; ".join(r.warnings),
        ])

    # ------------------------------------------------------------------
    # 4. tuition structure
    # ------------------------------------------------------------------
    def prepare_structure(self):
        setup = self.opts["setup_structure"]

        self.tuition_type = None

        # plans by number of terms
        self.plans = {}
        for terms, (name, plan_type, installments) in COLLECTION_PLANS.items():
            plan = FeeCollectionPlan.objects.filter(school=self.school, name=name).first()
            if plan is None and setup:
                plan = FeeCollectionPlan.objects.create(
                    school=self.school, name=name, plan_type=plan_type, is_active=True,
                )
                for order, (inst_name, pct, due) in enumerate(installments, start=1):
                    FeeInstallment.objects.create(
                        collection_plan=plan, name=inst_name, order=order,
                        allocation_percentage=Decimal(pct),
                        due_date=datetime.date.fromisoformat(due),
                    )
                self.created["collection plans"] += 1
            if plan:
                self.plans[terms] = plan
        missing = [COLLECTION_PLANS[t][0] for t in COLLECTION_PLANS if t not in self.plans]
        if missing:
            self.stdout.write(self.style.WARNING(
                f"Collection plans missing: {missing}. Tuition needs them (use --setup-structure)."
            ))

        # tuition template per grade (+ plan mapping with plan charge)
        self.tuition_template = {}
        for key, grade in self.grade_by_key.items():
            template = self.find_tuition_template(grade)
            structure = FEE_STRUCTURE.get(key)

            if template is None and setup and structure:
                self.tuition_type = self.tuition_type or self.fee_type(TUITION_FEE_TYPE)
                template = FeeTemplate.objects.create(
                    school=self.school, academic_year=self.year, grade=grade,
                    name=f"TUITION FEE {self.year.name}"[:100], is_active=True,
                )
                FeeTemplateItem.objects.create(
                    fee_template=template, fee_type=self.tuition_type,
                    amount=Decimal(structure[0]), is_mandatory=True,
                )
                self.created["tuition templates"] += 1
            if template is None:
                continue
            if setup and structure:
                self.fix_template(template, grade, structure)
            self.tuition_template[grade.id] = template

            for terms, plan in self.plans.items():
                mapping = FeeTemplateCollectionPlan.objects.filter(
                    fee_template=template, collection_plan=plan,
                ).first()
                if mapping is None and setup:
                    charge = ZERO
                    if structure:
                        charge = Decimal(structure[terms - 1] - structure[0])
                    FeeTemplateCollectionPlan.objects.create(
                        fee_template=template, collection_plan=plan, plan_charge=charge,
                    )
                    self.created["plan mappings"] += 1

    def fix_template(self, template, grade, structure):
        """
        The sheet is final: tuition template = one tuition item at the MODE-A price.
        Books are charged only when bought (one-off rows), so a BOOKS item is removed.
        """
        items = list(FeeTemplateItem.objects.select_related("fee_type").filter(fee_template=template))
        tuition = [i for i in items if re.search(r"TU\w*TION", i.fee_type.name.upper())]
        books = [i for i in items if "BOOK" in i.fee_type.name.upper()]
        others = [i for i in items if i not in tuition and i not in books]

        if len(tuition) != 1:
            self.stdout.write(self.style.WARNING(
                f"{template.name}: expected one tuition item, found {[i.fee_type.name for i in items]} - not changed."
            ))
            return
        item = tuition[0]
        self.tuition_type = self.tuition_type or item.fee_type
        mode_a = Decimal(structure[0])
        if item.amount != mode_a:
            self.template_changes.append([grade.name, template.name, item.fee_type.name,
                                          f"amount {item.amount} -> {mode_a} (MODE-A price)"])
            item.amount = mode_a
            item.save(update_fields=["amount", "updated_at"])
            self.created["template items changed"] += 1
        for b in books:
            self.template_changes.append([grade.name, template.name, b.fee_type.name,
                                          f"removed ({b.amount}) - books charged only when bought"])
            b.delete()
            self.created["template items removed"] += 1
        for o in others:
            self.template_changes.append([grade.name, template.name, o.fee_type.name,
                                          f"kept ({o.amount}) - not tuition/books, please check"])

    def find_tuition_template(self, grade):
        templates = list(
            FeeTemplate.objects.filter(
                school=self.school, academic_year=self.year, grade=grade, is_active=True,
            ).exclude(name=OTHER_TEMPLATE_NAME)
        )
        if len(templates) == 1:
            return templates[0]
        named = [t for t in templates if "TUITION" in t.name.upper()]
        if len(named) == 1:
            return named[0]
        if len(templates) > 1:
            self.stdout.write(self.style.WARNING(
                f"{grade.name}: {len(templates)} active templates, can't pick the tuition one: "
                f"{[t.name for t in templates]}"
            ))
        return None

    FEE_TYPE_ALIASES = {"BOOKS": ["BOOKS FEE", "BOOK FEE"], "TUITION FEE": ["TUTION FEE"]}

    def fee_type(self, name, create=True, is_transport=False):
        fee_type = None
        for candidate in [name] + self.FEE_TYPE_ALIASES.get(name, []):
            fee_type = FeeType.objects.filter(
                school=self.school, academic_year=self.year, name__iexact=candidate,
            ).first()
            if fee_type:
                break
        if fee_type is None and create:
            fee_type = FeeType.objects.create(
                school=self.school, academic_year=self.year, name=name,
                is_optional=name != TUITION_FEE_TYPE, is_transport=is_transport,
            )
            self.created["fee types"] += 1
        return fee_type

    def other_template(self, grade):
        cache = self.__dict__.setdefault("_other_templates", {})
        if grade.id not in cache:
            template = FeeTemplate.objects.filter(
                school=self.school, academic_year=self.year, grade=grade, name=OTHER_TEMPLATE_NAME,
            ).first()
            if template is None:
                # inactive: "generate fees" can't be run on it; it only holds one-off charges
                template = FeeTemplate.objects.create(
                    school=self.school, academic_year=self.year, grade=grade,
                    name=OTHER_TEMPLATE_NAME, is_active=False,
                )
                self.created["other-charges templates"] += 1
            cache[grade.id] = template
        return cache[grade.id]

    # ------------------------------------------------------------------
    # 5. students
    # ------------------------------------------------------------------
    def import_students(self):
        student_ids = list(self.receipts_by_student)
        if self.opts.get("limit"):
            student_ids = student_ids[: self.opts["limit"]]

        for sid in [i for i in student_ids if i in self.skip_ids]:
            for r in self.receipts_by_student[sid]:
                self.skip_receipt(r, "student in --skip-students")
        student_ids = [i for i in student_ids if i not in self.skip_ids]

        for n, student_id in enumerate(student_ids, start=1):
            student = self.student_by_id[student_id]
            receipts = sorted(
                self.receipts_by_student[student_id],
                key=lambda r: (r.date or datetime.date.min, r.receipt_no),
            )
            snapshot = self.snapshot()
            try:
                with transaction.atomic():
                    self.import_student(student, receipts)
            except StudentSkip as exc:
                self.restore(snapshot)
                for r in receipts:
                    self.skip_receipt(r, f"student skipped: {exc}")
            except Exception as exc:
                self.restore(snapshot)
                self.errors.append([student.name, student.admission_number, type(exc).__name__, str(exc)])
                for r in receipts:
                    self.skip_receipt(r, f"error: {exc}")
            if n % 50 == 0:
                self.stdout.write(f"  {n}/{len(student_ids)} students")

        if self.opts.get("replace_unpaid_fees") and not self.opts.get("limit"):
            self.rebuild_students_without_tuition_receipts()

    def rebuild_students_without_tuition_receipts(self):
        """
        Students with no tuition receipt in the register: their old unpaid rows
        (e.g. tuition + books from 9 Dec) are generated again from the fixed
        template - no plan (MODE not known), concession from the lists if any.
        """
        with_tuition = {
            sid for sid, rs in self.receipts_by_student.items() if any(r.category == TUITION for r in rs)
        }
        for student in self.students:
            template = self.tuition_template.get(student.grade_id)
            if template is None:
                continue
            if student.id in self.skip_ids:
                with transaction.atomic():
                    if not self.replace_unpaid(student, template):
                        refresh_student_fee_summary(student, self.year)
                        self.issue(student, "skipped (--skip-students) - unpaid fee rows removed, no fees", "")
                continue
            if student.id in with_tuition:
                continue
            snapshot = self.snapshot()
            try:
                with transaction.atomic():
                    if self.replace_unpaid(student, template):
                        continue                         # has payments: keep
                    had_rows = self.created["old unpaid fee rows replaced"] != snapshot[0]["old unpaid fee rows replaced"]
                    if not had_rows:
                        continue                         # never had fees: leave as is
                    c = self.concession_by_student.get(student.id)
                    assignment = StudentFeeAssignment.objects.filter(student=student, fee_template=template).first()
                    if assignment is None:
                        assignment = StudentFeeAssignment.objects.create(
                            student=student, fee_template=template, assigned_by=self.user,
                            custom_concession_type=c.concession_type if c else None,
                            custom_concession_value=c.concession_value if c else None,
                            concession_reason=c.reason if c else None,
                        )
                        self.created["assignments"] += 1
                    generate_student_fees(student=student, fee_template=template, assignment=assignment)
                    refresh_student_fee_summary(student, self.year)
                    self.issue(student, "no tuition receipt in register - fees rebuilt without a plan",
                               "set MODE later with the assignment update API")
            except Exception as exc:
                self.restore(snapshot)
                self.errors.append([student.name, student.admission_number, type(exc).__name__, str(exc)])

    def snapshot(self):
        """Counters/reports before a student, so a rolled-back student leaves no trace."""
        return (
            Counter(self.created),
            {c: dict(m) for c, m in self.imported_money.items()},
            len(self.not_imported),
            len(self.tuition_issues),
        )

    def restore(self, snap):
        created, money, n_not, n_issues = snap
        self.created = created
        self.imported_money = defaultdict(lambda: defaultdict(lambda: ZERO))
        for c, m in money.items():
            self.imported_money[c].update(m)
        del self.not_imported[n_not:]
        del self.tuition_issues[n_issues:]

    def import_student(self, student, receipts):
        fresh = []
        for r in receipts:
            if r.receipt_no and r.receipt_no in self.existing_receipts:
                self.skip_receipt(r, "receipt number already in ERP")
            else:
                fresh.append(r)

        tuition = [r for r in fresh if r.category == TUITION]
        others = [r for r in fresh if r.category != TUITION]

        if tuition:
            self.import_tuition(student, tuition)

        by_type = defaultdict(list)
        for r in others:
            if r.amount > 0:
                by_type[r.fee_type_name].append(r)
        for fee_type_name, rs in by_type.items():
            bus_total = self.bus_total_by_student.get(student.id) if fee_type_name == BUS_FEE_TYPE else None
            self.import_one_off(student, fee_type_name, rs, [(r, None) for r in rs], bus_total)

        late = [r for r in fresh if r.late_fee and r.late_fee > 0]
        if late and (not self.categories or LATE_FEE_TYPE in self.categories or TUITION in self.categories):
            self.import_one_off(student, LATE_FEE_TYPE, late, [(r, r.late_fee) for r in late])

        refresh_student_fee_summary(student, self.year)

    # ---------------- tuition ----------------
    def issue(self, student, text, detail=""):
        self.tuition_issues.append([student.name, student.admission_number, student.grade.name, text, detail])

    def import_tuition(self, student, receipts):
        template = self.tuition_template.get(student.grade_id)
        if template is None:
            self.issue(student, "no tuition template for grade", student.grade.name)
            for r in receipts:
                self.skip_receipt(r, "no tuition template for the student's grade")
            return

        modes = [r.terms for r in receipts if r.terms]
        terms = modes[0] if modes else None
        override = self.overrides.get(student.id, {})
        if override.get("terms"):
            terms = override["terms"]
        elif len(set(modes)) > 1:
            self.issue(student, "different MODE on receipts, used the first",
                       ", ".join(f"{r.receipt_no}:{r.terms}" for r in receipts if r.terms))

        assignment = StudentFeeAssignment.objects.filter(student=student, fee_template=template).first()
        has_fees = self.replace_unpaid(student, template)

        if terms is None and assignment and assignment.collection_plan_id:
            terms = next((t for t, p in self.plans.items() if p.id == assignment.collection_plan_id), None)
        if terms is None and not has_fees:
            self.issue(student, "no MODE on any tuition receipt", "receipts not imported")
            for r in receipts:
                self.skip_receipt(r, "tuition without MODE-A/B/C (add a manual mode)")
            return

        plan = self.plans.get(terms) if terms else None
        if terms and plan is None:
            raise StudentSkip(f"collection plan for {terms} term(s) missing")

        if plan is not None and not has_fees:
            get_template_plan(template, plan)          # raises if plan not mapped / not 100%

        concession_type, concession_value, reason = self.concession_for(student, receipts)

        if assignment is None:
            assignment = StudentFeeAssignment.objects.create(
                student=student,
                fee_template=template,
                assigned_by=self.user,
                collection_plan=plan,
                custom_concession_type=concession_type,
                custom_concession_value=concession_value,
                concession_reason=reason,
            )
            self.created["assignments"] += 1
        elif not has_fees:
            changed = []
            if assignment.collection_plan_id is None and plan:
                assignment.collection_plan = plan
                changed.append("collection_plan")
            if not assignment.concession_id and not assignment.custom_concession_type and concession_type:
                assignment.custom_concession_type = concession_type
                assignment.custom_concession_value = concession_value
                assignment.concession_reason = reason
                changed += ["custom_concession_type", "custom_concession_value", "concession_reason"]
            if changed:
                assignment.save(update_fields=changed + ["updated_at"])
            if plan and assignment.collection_plan_id != plan.id:
                self.issue(student, "existing assignment has another plan, kept it",
                           f"sheet MODE {terms}")
        if has_fees:
            self.issue(student, "tuition fees already in ERP with payments, only receipts added", "")

        if not has_fees:
            created = generate_student_fees(student=student, fee_template=template, assignment=assignment)
            if created:
                self.created["tuition fee rows"] += len(created)

        for r in receipts:
            self.allocate_tuition(student, template, r)

    def replace_unpaid(self, student, template):
        """
        -> True if tuition fee rows remain (have payments), False if none (or replaced).
        With --replace-unpaid-fees, rows with no payment at all are deleted so they
        can be generated again from the sheet.
        """
        existing = StudentFee.objects.filter(student=student, fee_template=template, is_deleted=False)
        if not existing.exists():
            return False
        paid = existing.filter(paid_amount__gt=0).exists() or StudentFeePayment.all_objects.filter(
            student_fee__in=StudentFee.all_objects.filter(student=student, fee_template=template),
        ).exists()
        if paid or not self.opts.get("replace_unpaid_fees"):
            return True
        n = existing.count()
        StudentFee.all_objects.filter(student=student, fee_template=template).delete()
        self.created["old unpaid fee rows replaced"] += n
        return False

    def concession_for(self, student, receipts):
        override = self.overrides.get(student.id, {})
        if override.get("ctype") == "NONE":
            return None, None, None
        if override.get("ctype"):
            return override["ctype"], override["cvalue"], override["reason"][:255]
        c = self.concession_by_student.get(student.id)
        if c:
            return c.concession_type, c.concession_value, c.reason
        for r in receipts:
            text = (r.remarks or "").upper()
            pct = percentage_from_text(r.remarks)
            if pct and (any(w in text for w in CONCESSION_WORDS) or "%" not in text):
                self.issue(student, "concession taken from receipt remarks", r.remarks)
                return "PERCENTAGE", pct, f"From fee register: {r.remarks}"[:255]
        return None, None, None

    def allocate_tuition(self, student, template, receipt):
        fees = list(
            StudentFee.objects.select_for_update(of=("self",))
            .select_related("installment", "fee_type")
            .filter(student=student, fee_template=template, is_deleted=False)
            .exclude(status=StudentFee.Status.WAIVED)
        )
        fees.sort(key=lambda f: (
            f.installment.order if f.installment_id else 0,
            f.due_date or datetime.date.max,
            f.fee_type.name,
        ))
        if receipt.installment:
            first = [f for f in fees if f.installment_id and f.installment.order == receipt.installment]
            fees = first + [f for f in fees if f not in first]

        self.pay(student, fees, receipt, self.parts(receipt), TUITION)

    # ---------------- one-off charges ----------------
    def import_one_off(self, student, fee_type_name, receipts, payments, bus_total=None):
        """payments: [(receipt, amount or None = receipt's cash/scan)]"""
        fee_type = self.fee_type(fee_type_name, is_transport=fee_type_name == BUS_FEE_TYPE)
        template = self.other_template(student.grade)

        new_total = sum(
            (amount if amount is not None else r.amount for r, amount in payments), ZERO,
        )
        fee = StudentFee.objects.select_for_update(of=("self",)).filter(
            student=student, fee_template=template, fee_type=fee_type,
            installment__isnull=True, is_deleted=False,
        ).first()

        if fee is None:
            total = max(new_total, bus_total or ZERO)
            fee = StudentFee.objects.create(
                school=self.school, student=student, fee_template=template, fee_type=fee_type,
                total_amount=total, concession_amount=ZERO, late_fee=ZERO, paid_amount=ZERO,
                due_date=receipts[0].date, status=StudentFee.Status.PENDING,
                remarks="Imported from fee register",
            )
            self.created["one-off fee rows"] += 1
        else:
            fee.total_amount = (fee.total_amount or ZERO) + new_total
            fee.save(update_fields=["total_amount", "updated_at"])

        for r, amount in payments:
            parts = self.parts(r) if amount is None else [(self.main_mode(r), amount)]
            self.pay(student, [fee], r, parts, fee_type_name)

    # ---------------- payments ----------------
    @staticmethod
    def parts(r):
        out = []
        if r.cash:
            out.append((StudentFeePayment.PaymentMode.CASH, r.cash))
        if r.scan:
            out.append((StudentFeePayment.PaymentMode.UPI, r.scan))
        return out

    @staticmethod
    def main_mode(r):
        if r.scan and (not r.cash or r.scan >= r.cash):
            return StudentFeePayment.PaymentMode.UPI
        return StudentFeePayment.PaymentMode.CASH

    def pay(self, student, fees, receipt, parts, category):
        """Allocate parts over fees in order (like collect/fee), create payments, update fees."""
        state = {f.id: {"fee": f, "paid": f.paid_amount or ZERO, "added": ZERO} for f in fees}
        collection_number = self.__dict__.setdefault("_collections", {}).setdefault(
            receipt.row, new_collection_number(),
        )
        payment_date = datetime.datetime.combine(
            receipt.date or self.today, datetime.time(10, 0), tzinfo=IST,
        )
        remarks = f"Imported from fee register row {receipt.row}: {receipt.purpose}"
        if receipt.remarks:
            remarks += f" | {receipt.remarks}"

        for mode, amount in parts:
            remaining = amount
            for f in fees:
                if remaining <= 0:
                    break
                s = state[f.id]
                payable = (f.total_amount or ZERO) - (f.concession_amount or ZERO) + (f.late_fee or ZERO)
                outstanding = payable - s["paid"] - s["added"]
                if outstanding <= 0:
                    continue
                part = min(remaining, outstanding)
                StudentFeePayment.objects.create(
                    school=self.school,
                    student_fee=f,
                    collection_number=collection_number,
                    receipt_number=receipt.receipt_no or None,
                    amount=part,
                    payment_mode=mode,
                    payment_date=payment_date,
                    remarks=remarks,
                    collected_by=self.user,
                )
                s["added"] += part
                remaining -= part
                self.imported_money[category][mode] += part
                self.created["payments"] += 1

            if remaining > 0 and category == TUITION:
                # the sheet is final: keep the money, visibly, on its own row
                self.excess_paid(student, receipt, mode, remaining, collection_number, payment_date, remarks)
                self.issue(student, "paid more than the calculated fee - kept as EXCESS FEE PAID",
                           f"receipt {receipt.receipt_no}: {remaining} {mode}")
            elif remaining > 0:
                self.skip_receipt(receipt, "amount more than the fee due", f"{mode} {remaining} not imported")
                self.issue(student, "paid more than the fee",
                           f"receipt {receipt.receipt_no}: {remaining} {mode} left over")

        for s in state.values():
            if s["added"] <= 0:
                continue
            f = s["fee"]
            f.paid_amount = s["paid"] + s["added"]
            payable = (f.total_amount or ZERO) - (f.concession_amount or ZERO) + (f.late_fee or ZERO)
            if payable - f.paid_amount <= 0:
                f.status = StudentFee.Status.PAID
            elif f.due_date and f.due_date < self.today:
                f.status = StudentFee.Status.OVERDUE
            else:
                f.status = StudentFee.Status.PARTIAL
            f.save(update_fields=["paid_amount", "status", "updated_at"])

    def excess_paid(self, student, receipt, mode, amount, collection_number, payment_date, remarks):
        fee_type = self.fee_type(EXCESS_FEE_TYPE)
        template = self.other_template(student.grade)
        fee = StudentFee.objects.select_for_update(of=("self",)).filter(
            student=student, fee_template=template, fee_type=fee_type,
            installment__isnull=True, is_deleted=False,
        ).first()
        if fee is None:
            fee = StudentFee.objects.create(
                school=self.school, student=student, fee_template=template, fee_type=fee_type,
                total_amount=ZERO, concession_amount=ZERO, late_fee=ZERO, paid_amount=ZERO,
                due_date=receipt.date, status=StudentFee.Status.PENDING,
                remarks="Tuition paid above the calculated fee (fee register). Accounts to review.",
            )
            self.created["excess-paid rows"] += 1
        StudentFeePayment.objects.create(
            school=self.school, student_fee=fee, collection_number=collection_number,
            receipt_number=receipt.receipt_no or None, amount=amount, payment_mode=mode,
            payment_date=payment_date, remarks=remarks + " | excess over calculated fee",
            collected_by=self.user,
        )
        fee.total_amount = (fee.total_amount or ZERO) + amount
        fee.paid_amount = (fee.paid_amount or ZERO) + amount
        fee.status = StudentFee.Status.PAID
        fee.save(update_fields=["total_amount", "paid_amount", "status", "updated_at"])
        self.imported_money[TUITION][mode] += amount
        self.created["payments"] += 1

    # ------------------------------------------------------------------
    # 6. reports
    # ------------------------------------------------------------------
    def write_reports(self):
        folder = self.opts["report_dir"]
        os.makedirs(folder, exist_ok=True)

        def write(name, header, rows):
            with open(os.path.join(folder, name), "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(header)
                w.writerows(rows)

        write("students_matched.csv",
              ["source", "sheet name", "sheet class", "erp name", "admission no", "erp grade", "how", "note"],
              self.matched_rows)
        write("receipts_not_imported.csv",
              ["excel row", "receipt", "date", "name", "class", "purpose", "category", "cash", "scan",
               "late fee", "reason", "detail", "sheet warnings"],
              self.not_imported)
        write("tuition_issues.csv", ["student", "admission no", "grade", "issue", "detail"], self.tuition_issues)
        write("concessions.csv",
              ["sheet", "row", "name", "class", "kind", "type", "value", "erp name", "admission no", "how",
               "status"],
              self.concession_rows)
        write("errors.csv", ["student", "admission no", "error", "message"], self.errors)
        write("template_changes.csv", ["grade", "template", "fee type", "change"], self.template_changes)
        write("receipt_list_problems.csv",
              ["receipt", "register name", "register class", "list admission no", "list full name",
               "list class", "ERP says"],
              getattr(self, "map_problems", []))

        lines = [
            ("COMMIT" if self.commit else "DRY RUN (nothing saved)") + f"  -  {timezone.now():%Y-%m-%d %H:%M}",
            f"School: {self.school}   Academic year: {self.year.name}",
            "",
            f"Receipts read:            {len(self.receipts)}",
            f"Students matched:         {len(self.receipts_by_student)}",
            f"Receipts not imported:    {len({r[0] for r in self.not_imported})} rows "
            f"(see receipts_not_imported.csv)",
            f"Tuition issues:           {len(self.tuition_issues)}",
            f"Student errors:           {len(self.errors)}",
            "",
            "Created / " + ("would create:" if not self.commit else "created:"),
        ]
        lines += [f"  {k:<26}{v}" for k, v in sorted(self.created.items())]
        lines += ["", f"{'Category':<26}{'Sheet cash':>14}{'Sheet scan':>14}{'Imported cash':>15}{'Imported UPI':>14}"]
        for cat in sorted(set(self.sheet_money) | set(self.imported_money)):
            sheet = self.sheet_money.get(cat, {})
            imp = self.imported_money.get(cat, {})
            lines.append(
                f"{cat[:25]:<26}{sheet.get('CASH', ZERO) + sheet.get('ANY', ZERO):>14,.0f}"
                f"{sheet.get('UPI', ZERO):>14,.0f}"
                f"{imp.get('CASH', ZERO):>15,.0f}{imp.get('UPI', ZERO):>14,.0f}"
            )
        text = "\n".join(lines)
        with open(os.path.join(folder, "summary.txt"), "w", encoding="utf-8") as f:
            f.write(text + "\n")
        self.stdout.write("\n" + text)
        self.stdout.write(self.style.SUCCESS(f"\nReports written to {os.path.abspath(folder)}"))


CLASS_ORDER = ["PP1", "PP2", "PP3"] + [str(i) for i in range(1, 13)]


def _next_class(key):
    return CLASS_ORDER[CLASS_ORDER.index(key) + 1] if key in CLASS_ORDER and key != "12" else None


def _previous_class(key):
    return CLASS_ORDER[CLASS_ORDER.index(key) - 1] if key in CLASS_ORDER and key != "PP1" else None
