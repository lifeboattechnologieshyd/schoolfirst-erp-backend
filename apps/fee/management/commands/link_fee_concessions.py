"""
Fill the fee_concessions master from the per-student concessions the fee
import saved, and link students to it.

    python manage.py link_fee_concessions --school <id> --academic-year <id> [--commit]

For every assignment with a custom concession (custom_concession_type set):
  * master name from the reason + value, e.g.
        "Shamary Foundation 50%", "Staff Concession 75%",
        "Big Master's Personal 100%", "Other Concession 10%",
        "Staff Concession Rs 8110" (flat amounts)
  * get or create that FeeConcession (school, name, type, value)
  * assignment.concession = master; custom type/value cleared
    (concession_reason is kept - it has the staff name / reason)
  * the student's tuition fee rows get concession = master
    (concession_amount is NOT changed - amounts stay exactly as imported)

Dry run unless --commit. Safe to run again (already linked rows are skipped).
"""

import csv
import os
from collections import Counter, defaultdict
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.fee.models import FeeConcession, StudentFee, StudentFeeAssignment
from apps.school.models import School
from apps.school.models.school import AcademicYear


class DryRunRollback(Exception):
    pass


KINDS = [
    ("SHAMARY", "Shamary Foundation"),
    ("STAFF", "Staff Concession"),
    ("MASTER", "Big Master's Personal"),
    ("PERSONAL", "Big Master's Personal"),
]


def concession_kind(reason):
    text = (reason or "").upper()
    for word, kind in KINDS:
        if word in text:
            return kind
    return "Other Concession"


def master_name(kind, ctype, value):
    value = Decimal(value).normalize()
    amount = f"{value:f}"
    return (f"{kind} {amount}%" if ctype == "PERCENTAGE" else f"{kind} Rs {amount}")[:100]


class Command(BaseCommand):
    help = "Create fee_concessions masters from per-student concessions and link students. Dry run unless --commit."

    def add_arguments(self, parser):
        parser.add_argument("--school", required=True)
        parser.add_argument("--academic-year", required=True)
        parser.add_argument("--report-dir", default="fee_concession_report")
        parser.add_argument("--commit", action="store_true")

    def handle(self, *args, **opts):
        school = School.objects.filter(id=opts["school"]).first()
        if not school:
            raise CommandError("School not found.")
        year = AcademicYear.objects.filter(id=opts["academic_year"], school=school).first()
        if not year:
            raise CommandError("Academic year not found for this school.")

        self.stdout.write(self.style.WARNING(
            "COMMIT: data will be saved." if opts["commit"] else "DRY RUN: nothing will be saved."
        ))

        assignments = list(
            StudentFeeAssignment.objects
            .select_related("student", "fee_template")
            .filter(
                student__school=school,
                fee_template__academic_year=year,
                custom_concession_type__isnull=False,
            )
            .order_by("student__name")
        )

        report = []
        counts = Counter()
        per_master = defaultdict(lambda: [0, Decimal("0.00")])

        try:
            with transaction.atomic():
                masters = {}
                for a in assignments:
                    if a.custom_concession_type not in ("PERCENTAGE", "FLAT") or a.custom_concession_value is None:
                        counts["skipped (no value)"] += 1
                        continue

                    kind = concession_kind(a.concession_reason)
                    name = master_name(kind, a.custom_concession_type, a.custom_concession_value)

                    if name not in masters:
                        master = FeeConcession.objects.filter(school=school, name=name).first()
                        if master is None:
                            master = FeeConcession.objects.create(
                                school=school, name=name,
                                concession_type=a.custom_concession_type,
                                value=a.custom_concession_value,
                            )
                            counts["masters created"] += 1
                        elif (master.concession_type != a.custom_concession_type
                              or master.value != a.custom_concession_value):
                            report.append([a.student.name, a.student.admission_number, name,
                                           "CONFLICT: master with this name has another type/value - not linked"])
                            counts["conflicts"] += 1
                            masters[name] = None
                            continue
                        masters[name] = master
                    master = masters[name]
                    if master is None:
                        continue

                    a.concession = master
                    a.custom_concession_type = None
                    a.custom_concession_value = None
                    a.save(update_fields=["concession", "custom_concession_type",
                                          "custom_concession_value", "updated_at"])
                    counts["assignments linked"] += 1

                    fees = StudentFee.objects.filter(
                        student=a.student, fee_template=a.fee_template, is_deleted=False,
                    )
                    rows = fees.exclude(concession=master).update(concession=master)
                    counts["fee rows linked"] += rows

                    total = sum((f.concession_amount or Decimal("0.00") for f in fees), Decimal("0.00"))
                    per_master[name][0] += 1
                    per_master[name][1] += total
                    report.append([a.student.name, a.student.admission_number, name,
                                   f"linked ({rows} fee rows, concession {total})"])

                if not opts["commit"]:
                    raise DryRunRollback()
        except DryRunRollback:
            self.stdout.write("Dry run finished, all changes rolled back.")

        os.makedirs(opts["report_dir"], exist_ok=True)
        with open(os.path.join(opts["report_dir"], "concession_links.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["student", "admission no", "concession master", "result"])
            w.writerows(report)

        self.stdout.write(f"\nStudents with a custom concession: {len(assignments)}")
        for k, v in sorted(counts.items()):
            self.stdout.write(f"  {k:<24}{v}")
        self.stdout.write(f"\n{'Concession master':<40}{'Students':>9}{'Concession (Rs)':>18}")
        for name, (n, total) in sorted(per_master.items()):
            self.stdout.write(f"{name:<40}{n:>9}{total:>18,.0f}")
        self.stdout.write(self.style.SUCCESS(
            f"\nReport: {os.path.abspath(os.path.join(opts['report_dir'], 'concession_links.csv'))}"
        ))
