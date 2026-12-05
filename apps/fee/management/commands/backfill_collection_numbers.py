import uuid
from collections import defaultdict

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from apps.fee.models import StudentFeePayment


def new_collection_number():
    return f"COL-{uuid.uuid4().hex[:12].upper()}"


class Command(BaseCommand):
    help = "Fill collection_number for existing student fee payments."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--school", help="Only this school id.")
        parser.add_argument("--batch-size", type=int, default=500)

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        batch_size = options["batch_size"]

        # all_objects: include soft-deleted rows too, so phase 3 NOT NULL
        # does not fail on them.
        queryset = (
            StudentFeePayment.all_objects
            .filter(collection_number__isnull=True)
            .select_related("student_fee")
            .order_by("school_id", "receipt_number", "created_at", "id")
        )

        if options["school"]:
            queryset = queryset.filter(school_id=options["school"])

        groups = defaultdict(list)
        no_receipt = []

        for row in queryset.iterator(chunk_size=2000):
            receipt = (row.receipt_number or "").strip()

            if not receipt:
                no_receipt.append(row.id)
                continue

            key = (row.school_id, receipt, row.student_fee.student_id)
            groups[key].append(row.id)

        # Receipt numbers shared by different students (worth telling the school)
        students_per_receipt = defaultdict(set)
        for school_id, receipt, student_id in groups:
            students_per_receipt[(school_id, receipt)].add(student_id)

        shared = {
            key: students
            for key, students in students_per_receipt.items()
            if len(students) > 1
        }

        total_rows = sum(len(ids) for ids in groups.values()) + len(no_receipt)

        self.stdout.write(
            f"Rows to fill: {total_rows}  |  "
            f"collections from receipts: {len(groups)}  |  "
            f"rows without receipt: {len(no_receipt)}"
        )

        if shared:
            self.stdout.write(self.style.WARNING(
                f"{len(shared)} receipt number(s) are used by more than one "
                "student; each student gets a separate collection:"
            ))
            for (school_id, receipt), students in list(shared.items())[:50]:
                self.stdout.write(
                    f"  school={school_id} receipt={receipt} students={len(students)}"
                )

        if dry_run:
            self.stdout.write(self.style.NOTICE("Dry run: nothing saved."))
            return

        work = list(groups.values()) + [[row_id] for row_id in no_receipt]
        done_rows = 0

        for start in range(0, len(work), batch_size):
            batch = work[start:start + batch_size]

            with transaction.atomic():
                for ids in batch:
                    updated = (
                        StudentFeePayment.all_objects
                        .filter(id__in=ids, collection_number__isnull=True)
                        .update(collection_number=new_collection_number())
                    )
                    done_rows += updated

            self.stdout.write(f"  saved {done_rows}/{total_rows}")

        remaining = StudentFeePayment.all_objects.filter(
            Q(collection_number__isnull=True) | Q(collection_number="")
        ).count()

        if remaining:
            self.stdout.write(self.style.ERROR(
                f"{remaining} row(s) still have no collection_number. "
                "Run again before phase 3."
            ))
        else:
            self.stdout.write(self.style.SUCCESS(
                "Done. All rows have a collection_number - phase 3 can run."
            ))
