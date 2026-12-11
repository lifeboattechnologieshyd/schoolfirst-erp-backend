import uuid

from django.db import models

from apps.core.models import UserMaster
from apps.school.models import School
from apps.school.models.school import AcademicYear, Grade, Student
from shared.managers import SoftDeleteManager
from shared.mixins import AuditModel


class FeeType(AuditModel):
    objects = SoftDeleteManager()
    all_objects = models.Manager()

    class RefundType(models.TextChoices):
        REFUNDABLE = "REFUNDABLE", "Refundable"
        NON_REFUNDABLE = "NON_REFUNDABLE", "Non Refundable"
        PARTIALLY_REFUNDABLE = "PARTIALLY_REFUNDABLE", "Partially Refundable"


    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="fee_types",
    )

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name="fee_types",
    )

    name = models.CharField(
        max_length=100,
    )

    note = models.TextField(
        null=True,
        blank=True,
    )

    is_optional = models.BooleanField(
        default=False,
    )
    refund_type = models.CharField(
        max_length=30,
        choices=RefundType.choices,
        default=RefundType.NON_REFUNDABLE,
    )

    is_active = models.BooleanField(
        default=True,
    )
    is_transport = models.BooleanField(
        default=False,
    )


    class Meta:
        db_table = "fee_types"

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "school",
                    "academic_year",
                    "name",
                ],
                name="unique_fee_type_school_academic_year_name",
            )
        ]


class FeePlan(AuditModel):
    objects = SoftDeleteManager()
    all_objects = models.Manager()

    class PlanType(models.TextChoices):
        ANNUAL = "ANNUAL", "Annual"
        TERM = "TERM", "Term"
        MONTHLY = "MONTHLY", "Monthly"
        CUSTOM = "CUSTOM", "Custom"

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="fee_plans",
    )

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name="fee_plans",
    )



    name = models.CharField(
        max_length=255
    )

    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
    )

    plan_type = models.CharField(
        max_length=20,
        choices=PlanType.choices,
        default=PlanType.ANNUAL,
    )

    number_of_terms = models.PositiveSmallIntegerField(
        default=1,
    )

    is_active = models.BooleanField(
        default=True,
    )

    class Meta:
        db_table = "fee_plans"

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "school",
                    "academic_year",
                    "name",
                ],
                name="unique_fee_plan",
            )
        ]

class FeePlanGrade(AuditModel):
    objects = SoftDeleteManager()
    all_objects = models.Manager()

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )

    fee_plan = models.ForeignKey(
        FeePlan,
        on_delete=models.CASCADE,
        related_name="grades",
    )

    grade = models.ForeignKey(
        Grade,
        on_delete=models.PROTECT,
        related_name="fee_plans",
    )

    class Meta:
        db_table = "fee_plan_grades"

        constraints = [
            models.UniqueConstraint(
                fields=["fee_plan", "grade"],
                name="unique_fee_plan_grade",
            )
        ]



class FeePlanInstallment(AuditModel):
    objects = SoftDeleteManager()
    all_objects = models.Manager()

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )

    fee_plan = models.ForeignKey(
        FeePlan,
        on_delete=models.CASCADE,
        related_name="installments",
    )

    name = models.CharField(
        max_length=100,
    )

    installment_number = models.PositiveSmallIntegerField()

    allocation_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
    )

    due_date = models.DateField()

    class Meta:
        db_table = "fee_plan_installments"

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "fee_plan",
                    "installment_number",
                ],
                name="unique_fee_plan_installment_number",
            )
        ]

class StudentFee(AuditModel):
    objects = SoftDeleteManager()
    all_objects = models.Manager()

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PARTIAL = "PARTIAL", "Partial"
        PAID = "PAID", "Paid"
        OVERDUE = "OVERDUE", "Overdue"
        WAIVED = "WAIVED", "Waived"

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="student_fees",
    )

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="student_fees",
    )

    fee_template = models.ForeignKey(
        "FeeTemplate",
        on_delete=models.PROTECT,
        related_name="student_fees",
        null=True,
        blank=True,
    )

    fee_type = models.ForeignKey(
        FeeType,
        on_delete=models.PROTECT,
        related_name="student_fees",
    )
    transport_fee_rule = models.ForeignKey(
        "transport.TransportFeeRule",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="student_fees",
    )

    concession = models.ForeignKey(
        "FeeConcession",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_fees",
    )

    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
    )

    concession_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    late_fee = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    paid_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    due_date = models.DateField(
        null=True,
        blank=True,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    remarks = models.TextField(
        null=True,
        blank=True,
    )
    installment = models.ForeignKey(
        "FeeInstallment",
        on_delete=models.PROTECT,  # plan installments can't be deleted under generated fees
        null=True,
        blank=True,
        related_name="student_fees",
    )

    class Meta:
        db_table = "student_fees"

        constraints = [
            # no plan -> one row per fee type (same as today)
            models.UniqueConstraint(
                fields=["student", "fee_template", "fee_type"],
                condition=models.Q(installment__isnull=True),
                name="unique_student_fee",
            ),
            # plan -> one row per fee type per installment
            models.UniqueConstraint(
                fields=["student", "installment", "fee_type"],
                condition=models.Q(installment__isnull=False),
                name="unique_student_installment_fee",
            ),
        ]

        indexes = [
            models.Index(fields=["student"]),
            models.Index(fields=["status"]),
            models.Index(fields=["due_date"]),
            models.Index(fields=["student", "status"]),
        ]


class StudentFeeSummary(AuditModel):
    objects = SoftDeleteManager()
    all_objects = models.Manager()

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="student_fee_summaries",
    )

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="fee_summaries",
    )

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name="student_fee_summaries",
    )

    total_fee = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    total_concession = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    total_late_fee = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    total_paid = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    outstanding_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    class Meta:
        db_table = "student_fee_summaries"

        constraints = [
            models.UniqueConstraint(
                fields=["school", "student", "academic_year"],
                name="unique_student_fee_summary_per_year",
            )
        ]

        indexes = [
            models.Index(fields=["school", "academic_year"]),
            models.Index(fields=["student"]),
        ]

    def __str__(self):
        return f"Fee Summary - {self.student_id}"

class StudentFeePayment(AuditModel):
    objects = SoftDeleteManager()
    all_objects = models.Manager()

    class PaymentMode(models.TextChoices):
        CASH = "CASH", "Cash"
        UPI = "UPI", "UPI"
        CARD = "CARD", "Card"
        CHEQUE = "CHEQUE", "Cheque"
        ONLINE = "ONLINE", "Online"
        NEFT = "NEFT", "NEFT"
        IMPS = "IMPS", "IMPS"
        RTGS = "RTGS", "RTGS"

    id = models.UUIDField(
            primary_key=True,
            default=uuid.uuid4,
            editable=False,
        )

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="student_fee_payments",
    )

    student_fee = models.ForeignKey(
        "StudentFee",
        on_delete=models.PROTECT,
        related_name="payments",
    )

    receipt_number = models.CharField(
        max_length=50,
        null=True,
        blank=True,
    )
    collection_number = models.CharField(
        max_length=30,
        null=True,
        blank=True,
        db_index=True,
    )

    utr_number = models.CharField(
        max_length=22,
        null=True,
        blank=True,
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
    )
    cheque_number = models.CharField(
        max_length=10,
        null=True,
        blank=True,
    )

    cheque_date = models.DateField(
        null=True,
        blank=True,
    )

    bank_name = models.CharField(
        max_length=100,
        null=True,
        blank=True,
    )

    payment_mode = models.CharField(
        max_length=20,
        choices=PaymentMode.choices,
    )

    payment_date = models.DateTimeField()

    transaction_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
    )

    gateway_name = models.CharField(
        max_length=50,
        null=True,
        blank=True,
    )

    gateway_response = models.JSONField(
        null=True,
        blank=True,
    )

    remarks = models.TextField(
        null=True,
        blank=True,
    )

    collected_by = models.ForeignKey(
        UserMaster,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="collected_fee_payments",
    )

    is_cancelled = models.BooleanField(
        default=False,
    )

    class Meta:
        db_table = "student_fee_payments"

        constraints = [
            # Unchanged in phase 1 (PostgreSQL treats NULL receipt numbers
            # as distinct, so rows without a receipt never clash).
            models.UniqueConstraint(
                fields=["school", "receipt_number", "student_fee", "payment_mode"],
                name="unique_school_receipt_fee_mode",
            ),
        ]

        indexes = [
            models.Index(fields=["school", "collection_number"]),    # new
            models.Index(fields=["school", "receipt_number"]),
            models.Index(fields=["school", "utr_number"]),
            models.Index(fields=["student_fee"]),
            models.Index(fields=["payment_date"]),
            models.Index(fields=["transaction_id"]),
            models.Index(fields=["is_cancelled"]),
        ]


class FeeTemplate(AuditModel):
    objects = SoftDeleteManager()

    all_objects = models.Manager()
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)


    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
    )

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
    )

    grade = models.ForeignKey(
        Grade,
        on_delete=models.CASCADE,
    )

    name = models.CharField(
        max_length=100,
    )

    is_active = models.BooleanField(
        default=True,
    )

    class Meta:
        db_table = "fee_templates"

        constraints = [

            models.UniqueConstraint(
                fields=[
                    "school",
                    "academic_year",
                    "grade",
                    "name",
                ],
                name="unique_fee_template",
            )

        ]

        indexes = [

            models.Index(
                fields=[
                    "school",
                    "academic_year",
                ]
            ),

            models.Index(
                fields=[
                    "grade",
                ]
            ),

        ]

class FeeTemplateItem(AuditModel):
    objects = SoftDeleteManager()

    all_objects = models.Manager()
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)


    fee_template = models.ForeignKey(
        FeeTemplate,
        on_delete=models.CASCADE,
        related_name="items",
    )

    fee_type = models.ForeignKey(
        FeeType,
        on_delete=models.CASCADE,
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    is_mandatory = models.BooleanField(
        default=True,
    )

    class Meta:
        db_table = "fee_template_items"

        constraints = [

            models.UniqueConstraint(
                fields=[
                    "fee_template",
                    "fee_type",
                ],
                name="unique_fee_template_item",
            )

        ]

        indexes = [

            models.Index(
                fields=[
                    "fee_template",
                ]
            ),

            models.Index(
                fields=[
                    "fee_type",
                ]
            ),

        ]

class FeeCollectionPlan(AuditModel):
    objects = SoftDeleteManager()
    all_objects = models.Manager()

    class PlanType(models.TextChoices):
        ANNUAL = "ANNUAL", "Annual"
        TERM = "TERM", "Term"
        MONTHLY = "MONTHLY", "Monthly"
        QUARTERLY = "QUARTERLY", "Quarterly"
        CUSTOM = "CUSTOM", "Custom"

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="fee_collection_plans",
    )

    name = models.CharField(
        max_length=100,
    )

    plan_type = models.CharField(
        max_length=20,
        choices=PlanType.choices,
    )

    is_active = models.BooleanField(
        default=True,
    )

    class Meta:
        db_table = "fee_collection_plans"

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "school",
                    "name",
                ],
                name="unique_fee_collection_plan",
            )
        ]

class FeeTemplateCollectionPlan(AuditModel):
    objects = SoftDeleteManager()
    all_objects = models.Manager()

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    plan_charge = models.DecimalField(  # extra for choosing this plan on this template
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    fee_template = models.ForeignKey(
        FeeTemplate,
        on_delete=models.CASCADE,
        related_name="collection_plan_mappings",
    )

    collection_plan = models.ForeignKey(
        FeeCollectionPlan,
        on_delete=models.CASCADE,
        related_name="template_mappings",
    )

    class Meta:
        db_table = "fee_template_collection_plans"

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "fee_template",
                    "collection_plan",
                ],
                name="unique_fee_template_collection_plan",
            )
        ]

class FeeInstallment(AuditModel):
    objects = SoftDeleteManager()

    all_objects = models.Manager()
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)


    collection_plan = models.ForeignKey(
        FeeCollectionPlan,
        on_delete=models.CASCADE,
        related_name="installments",
    )

    name = models.CharField(
        max_length=50,
    )

    due_date = models.DateField()

    order = models.PositiveIntegerField(
        default=1,
    )
    allocation_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
    )

    class Meta:
        db_table = "fee_installments"

        constraints = [

            models.UniqueConstraint(
                fields=[
                    "collection_plan",
                    "name",
                ],
                name="unique_installment_name",
            )

        ]

        indexes = [

            models.Index(
                fields=[
                    "collection_plan",
                ]
            ),

            models.Index(
                fields=[
                    "due_date",
                ]
            ),

            models.Index(
                fields=[
                    "collection_plan",
                    "order",
                ]
            ),

        ]

class FeeInstallmentItem(AuditModel):
    objects = SoftDeleteManager()

    all_objects = models.Manager()
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)


    installment = models.ForeignKey(
        FeeInstallment,
        on_delete=models.CASCADE,
        related_name="items",
    )

    fee_template_item = models.ForeignKey(
        FeeTemplateItem,
        on_delete=models.CASCADE,
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    class Meta:
        db_table = "fee_installment_items"

        constraints = [

            models.UniqueConstraint(
                fields=[
                    "installment",
                    "fee_template_item",
                ],
                name="unique_installment_fee_item",
            )

        ]

        indexes = [

            models.Index(
                fields=[
                    "installment",
                ]
            ),

            models.Index(
                fields=[
                    "fee_template_item",
                ]
            ),

        ]



class LateFeeRule(AuditModel):
    objects = SoftDeleteManager()

    all_objects = models.Manager()
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="late_fee_rules",
    )


    class RuleType(models.TextChoices):

        FLAT = "FLAT"

        PER_DAY = "PER_DAY"

        PERCENTAGE = "PERCENTAGE"



    from_day = models.PositiveIntegerField()

    to_day = models.PositiveIntegerField()

    rule_type = models.CharField(
        max_length=20,
        choices=RuleType.choices,
    )

    value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )
    description = models.TextField(
        null=True,
        blank=True,
    )
    is_active = models.BooleanField(
        default=True,
    )
    is_enabled = models.BooleanField(
        default=True,
    )


    class Meta:
        db_table = "late_fee_rules"

        constraints = [

            models.UniqueConstraint(
                fields=[
                    "from_day",
                    "to_day",
                    "school"
                ],
                name="unique_late_fee_rule",
            )

        ]

        indexes = [



            models.Index(
                fields=[
                    "from_day",
                    "to_day",
                ]
            ),

        ]


class FeeConcession(AuditModel):
    objects = SoftDeleteManager()

    all_objects = models.Manager()
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)


    class Type(models.TextChoices):

        FLAT = "FLAT"

        PERCENTAGE = "PERCENTAGE"

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
    )

    name = models.CharField(
        max_length=100,
    )

    concession_type = models.CharField(
        max_length=20,
        choices=Type.choices,
    )

    value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    class Meta:
        db_table = "fee_concessions"

        constraints = [

            models.UniqueConstraint(
                fields=[
                    "school",
                    "name",
                ],
                name="unique_fee_concession",
            )

        ]

        indexes = [

            models.Index(
                fields=[
                    "school",
                ]
            ),

        ]

class StudentFeeAssignment(AuditModel):
    objects = SoftDeleteManager()

    all_objects = models.Manager()
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class CustomConcessionType(models.TextChoices):
        FLAT = "FLAT", "Flat amount"
        PERCENTAGE = "PERCENTAGE", "Percentage"

    collection_plan = models.ForeignKey(
        FeeCollectionPlan,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="student_assignments",
    )
    custom_concession_type = models.CharField(
        max_length=20,
        choices=CustomConcessionType.choices,
        null=True,
        blank=True,
    )
    custom_concession_value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    concession_reason = models.CharField(
        max_length=255,
        null=True,
        blank=True,
    )


    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
    )

    fee_template = models.ForeignKey(
        FeeTemplate,
        on_delete=models.CASCADE,
    )
    concession = models.ForeignKey(

        FeeConcession,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )

    assigned_date = models.DateField(
        auto_now_add=True,
    )

    assigned_by = models.ForeignKey(
        UserMaster,
        on_delete=models.SET_NULL,
        null=True,
    )

    class Meta:
        db_table = "student_fee_assignments"

        constraints = [

            models.UniqueConstraint(
                fields=[
                    "student",
                    "fee_template",
                ],
                name="unique_student_fee_assignment",
            )

        ]

        indexes = [

            models.Index(
                fields=[
                    "student",
                ]
            ),

            models.Index(
                fields=[
                    "fee_template",
                ]
            ),

        ]

# class StudentFee(AuditModel):
#     objects = SoftDeleteManager()
#
#     all_objects = models.Manager()
#
#     class Status(models.TextChoices):
#
#         PENDING = "PENDING"
#
#         PARTIAL = "PARTIAL"
#
#         PAID = "PAID"
#
#         OVERDUE = "OVERDUE"
#
#         WAIVED = "WAIVED"
#
#     id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
#
#
#     student = models.ForeignKey(
#         Student,
#         on_delete=models.CASCADE,
#     )
#
#     installment_item = models.ForeignKey(
#         FeeInstallmentItem,
#         on_delete=models.CASCADE,
#     )
#
#     due_date = models.DateField()
#
#     amount = models.DecimalField(
#         max_digits=10,
#         decimal_places=2,
#     )
#
#     # concession = models.ForeignKey(
#     #     FeeConcession,
#     #     on_delete=models.SET_NULL,
#     #     null=True,
#     #     blank=True,
#     # )
#
#     # scholarship = models.DecimalField(
#     #     max_digits=10,
#     #     decimal_places=2,
#     #     default=0,
#     # )
#
#     late_fee = models.DecimalField(
#         max_digits=10,
#         decimal_places=2,
#         default=0,
#     )
#
#     paid_amount = models.DecimalField(
#         max_digits=10,
#         decimal_places=2,
#         default=0,
#     )
#
#     status = models.CharField(
#         max_length=20,
#         choices=Status.choices,
#         default=Status.PENDING,
#     )
#
#     class Meta:
#         db_table = "student_fees"
#
#         constraints = [
#
#             models.UniqueConstraint(
#                 fields=[
#                     "student",
#                     "installment_item",
#                 ],
#                 name="unique_student_installment_fee",
#             )
#
#         ]
#
#         indexes = [
#
#             models.Index(
#                 fields=[
#                     "student",
#                 ]
#             ),
#
#             models.Index(
#                 fields=[
#                     "status",
#                 ]
#             ),
#
#             models.Index(
#                 fields=[
#                     "due_date",
#                 ]
#             ),
#
#             models.Index(
#                 fields=[
#                     "student",
#                     "status",
#                 ]
#             ),
#
#         ]
#
#     @property
#     def concession_amount(self):
#         fee_template = (
#         self.installment_item.installment
#         .collection_plan.fee_template
#         )
#         assignment = StudentFeeAssignment.objects.filter(
#         student=self.student,
#         fee_template=fee_template,
#     ).select_related(
#         "concession",
#     ).first()
#         if not assignment:
#                     return 0
#         if not assignment.concession:
#             return 0
#         concession = assignment.concession
#         if (
#         concession.concession_type
#         == FeeConcession.Type.PERCENTAGE):
#             return (
#             self.amount * concession.value
#         ) / 100
#         return concession.value
#
#
#     @property
#     def payable_amount(self):
#
#         return (
#             self.amount
#             - self.concession_amount
#             + self.late_fee
#             - self.paid_amount
#         )
#
#     def __str__(self):
#
#         return f"{self.student.name}"

# class StudentFeePayment(AuditModel):
#     objects = SoftDeleteManager()
#
#     all_objects = models.Manager()
#
#     class PaymentMode(models.TextChoices):
#
#         CASH = "CASH"
#
#         UPI = "UPI"
#
#         CARD = "CARD"
#
#         CHEQUE = "CHEQUE"
#
#         ONLINE = "ONLINE"
#
#         NEFT = "NEFT"
#     id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
#
#
#     student_fee = models.ForeignKey(
#         StudentFee,
#         on_delete=models.CASCADE,
#         related_name="payments",
#     )
#
#     receipt_number = models.CharField(
#         max_length=50,
#         unique=True,
#     )
#
#     amount = models.DecimalField(
#         max_digits=10,
#         decimal_places=2,
#     )
#
#     payment_mode = models.CharField(
#         max_length=20,
#         choices=PaymentMode.choices,
#     )
#
#     payment_date = models.DateTimeField(
#         auto_now_add=True,
#     )
#
#     transaction_id = models.CharField(
#         max_length=100,
#         blank=True,
#         null=True,
#     )
#     gateway_name = models.CharField(
#         max_length=50,
#         null=True,
#         blank=True,
#     )
#
#     gateway_response = models.JSONField(
#         null=True,
#         blank=True,
#     )
#
#     remarks = models.TextField(
#         blank=True,
#         null=True,
#     )
#
#     collected_by = models.ForeignKey(
#         UserMaster,
#         on_delete=models.SET_NULL,
#         null=True,
#     )
#
#     is_cancelled = models.BooleanField(
#         default=False,
#     )
#
#     class Meta:
#         db_table = "student_fee_payments"
#
#         indexes = [models.Index(fields=["student_fee",]),
#             models.Index(fields=["payment_date",]),
#             models.Index(fields=["receipt_number",]),
#             models.Index(fields=["transaction_id",]),
#             models.Index(fields=["is_cancelled",]),]



class SchoolPaymentGateway(AuditModel):
    objects = SoftDeleteManager()

    all_objects = models.Manager()

    class Gateway(models.TextChoices):

        RAZORPAY = "RAZORPAY"

        PHONEPE = "PHONEPE"

        STRIPE = "STRIPE"

        PAYTM = "PAYTM"

        CASHFREE = "CASHFREE"
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)


    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
    )

    gateway = models.CharField(
        max_length=50,
        choices=Gateway.choices,
    )

    merchant_id = models.CharField(
        max_length=255,
    )

    api_key = models.CharField(
        max_length=500,
    )

    secret_key = models.CharField(max_length=500,
    )

    is_active = models.BooleanField(
        default=True,
    )
    class Meta:

        db_table = "school_payment_gateways"
        constraints = [
            models.UniqueConstraint(fields=["school","gateway",],name="unique_school_gateway",)]
        indexes = [
            models.Index(fields=["school",]),
            models.Index(fields=["gateway",]),
            models.Index(fields=["is_active",]),
            models.Index(fields=["school","is_active",]),]



class StudentFeeInstallmentExtra(AuditModel):
    objects = SoftDeleteManager()
    all_objects = models.Manager()

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    assignment = models.ForeignKey(
        StudentFeeAssignment,
        on_delete=models.CASCADE,
        related_name="installment_extras",
    )
    installment = models.ForeignKey(
        FeeInstallment,
        on_delete=models.PROTECT,
        related_name="student_extras",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.CharField(max_length=255)

    class Meta:
        db_table = "student_fee_installment_extras"
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "installment"],
                name="unique_student_installment_extra",
            ),
        ]