from django.db.models import Sum, Q

from apps.calendar.models import CalendarEvent, CalendarEventTarget
from apps.fee.models import FeeInstallmentItem, StudentFee, StudentFeeAssignment, FeeTemplateItem, FeeConcession, \
    StudentFeeSummary, StudentFeePayment, StudentFeeInstallmentExtra, FeeTemplateCollectionPlan
from apps.payment.models import PaymentTransactionItem, PaymentTransaction
from shared.utils.calendar import create_calendar_event

from django.db import transaction

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from decimal import Decimal, ROUND_HALF_UP

from shared.utils.logger import application_logger, payment_logger



# def generate_student_fees(
#     *,
#     student,
#     fee_template,
#     concession=None,
# ):
#     application_logger.info(
#         "student_fee_generation_started",
#         extra={
#             "student_id": str(student.id),
#             "school_id": str(student.school_id),
#             "fee_template_id": str(fee_template.id),
#             "concession_id": (
#                 str(concession.id) if concession else None
#             ),
#         },
#     )
#
#     try:
#         with transaction.atomic():
#
#             # ---------------------------------------------------------
#             # Skip if this student already has fees for this template.
#             # Lock the student row first so two runs at the same moment
#             # cannot both pass this check.
#             # ---------------------------------------------------------
#
#             type(student).objects.select_for_update().filter(
#                 id=student.id,
#             ).first()
#
#             already_generated = StudentFee.objects.filter(
#                 student=student,
#                 fee_template=fee_template,
#                 is_deleted=False,
#             ).exists()
#
#             if already_generated:
#
#                 application_logger.info(
#                     "student_fee_generation_skipped",
#                     extra={
#                         "student_id": str(student.id),
#                         "fee_template_id": str(fee_template.id),
#                         "reason": "already_generated",
#                     },
#                 )
#
#                 return []
#
#             # ---------------------------------------------------------
#             # Fetch fee items
#             # ---------------------------------------------------------
#
#             fee_items = list(
#                 FeeTemplateItem.objects
#                 .select_related("fee_type")
#                 .filter(fee_template=fee_template)
#                 .order_by("id")
#             )
#
#             if not fee_items:
#                 raise ValueError(
#                     f"No fee items configured for fee template "
#                     f"'{fee_template.name}'."
#                 )
#
#             # ---------------------------------------------------------
#             # Calculate total fee
#             # ---------------------------------------------------------
#
#             total_fee = sum(
#                 (item.amount for item in fee_items),
#                 Decimal("0.00"),
#             )
#
#             if total_fee <= Decimal("0.00"):
#                 raise ValueError(
#                     "Total fee amount must be greater than zero."
#                 )
#
#             # ---------------------------------------------------------
#             # Calculate total concession
#             # ---------------------------------------------------------
#
#             total_concession = Decimal("0.00")
#
#             if concession:
#                 if concession.concession_type == FeeConcession.Type.FLAT:
#                     total_concession = concession.value
#
#                 elif (
#                     concession.concession_type
#                     == FeeConcession.Type.PERCENTAGE
#                 ):
#                     total_concession = (
#                         total_fee * concession.value
#                     ) / Decimal("100")
#
#                 if total_concession < Decimal("0.00"):
#                     raise ValueError(
#                         "Concession amount cannot be negative."
#                     )
#
#                 total_concession = min(
#                     total_concession,
#                     total_fee,
#                 )
#
#             application_logger.info(
#                 "student_fee_generation_amounts_calculated",
#                 extra={
#                     "student_id": str(student.id),
#                     "school_id": str(student.school_id),
#                     "fee_template_id": str(fee_template.id),
#                     "fee_item_count": len(fee_items),
#                     "total_fee": str(total_fee),
#                     "total_concession": str(total_concession),
#                 },
#             )
#
#             # ---------------------------------------------------------
#             # Prepare StudentFee records
#             # ---------------------------------------------------------
#
#             student_fees = []
#             allocated_concession = Decimal("0.00")
#
#             for index, item in enumerate(fee_items):
#
#                 if index == len(fee_items) - 1:
#                     item_concession = (
#                         total_concession - allocated_concession
#                     )
#                 else:
#                     item_concession = (
#                         total_concession * item.amount
#                     ) / total_fee
#
#                     item_concession = item_concession.quantize(
#                         Decimal("0.01"),
#                         rounding=ROUND_HALF_UP,
#                     )
#
#                 item_concession = min(
#                     item_concession,
#                     item.amount,
#                 )
#
#                 allocated_concession += item_concession
#
#                 student_fees.append(
#                     StudentFee(
#                         school=student.school,
#                         student=student,
#                         fee_template=fee_template,
#                         fee_type=item.fee_type,
#                         concession=concession,
#                         total_amount=item.amount,
#                         concession_amount=item_concession,
#                         late_fee=Decimal("0.00"),
#                         paid_amount=Decimal("0.00"),
#                         due_date=None,
#                         status=StudentFee.Status.PENDING,
#                     )
#                 )
#
#             # ---------------------------------------------------------
#             # Create StudentFee records
#             # ---------------------------------------------------------
#
#             StudentFee.objects.bulk_create(
#                 student_fees,
#                 ignore_conflicts=True,
#             )
#
#             # ---------------------------------------------------------
#             # Recalculate StudentFeeSummary
#             # ---------------------------------------------------------
#
#             academic_year = fee_template.academic_year
#
#             fee_totals = (
#                 StudentFee.objects
#                 .filter(
#                     school=student.school,
#                     student=student,
#                     fee_template__academic_year=academic_year,
#                 )
#                 .exclude(
#                     status=StudentFee.Status.WAIVED,
#                 )
#                 .aggregate(
#                     total_fee=Sum("total_amount"),
#                     total_concession=Sum("concession_amount"),
#                     total_late_fee=Sum("late_fee"),
#                     total_paid=Sum("paid_amount"),
#                 )
#             )
#
#             summary_total_fee = (
#                 fee_totals["total_fee"] or Decimal("0.00")
#             )
#
#             summary_concession = (
#                 fee_totals["total_concession"] or Decimal("0.00")
#             )
#
#             summary_late_fee = (
#                 fee_totals["total_late_fee"] or Decimal("0.00")
#             )
#
#             summary_paid = (
#                 fee_totals["total_paid"] or Decimal("0.00")
#             )
#
#             outstanding_amount = (
#                 summary_total_fee
#                 - summary_concession
#                 + summary_late_fee
#                 - summary_paid
#             )
#
#             summary, _ = StudentFeeSummary.objects.update_or_create(
#                 school=student.school,
#                 student=student,
#                 academic_year=academic_year,
#                 defaults={
#                     "total_fee": summary_total_fee,
#                     "total_concession": summary_concession,
#                     "total_late_fee": summary_late_fee,
#                     "total_paid": summary_paid,
#                     "outstanding_amount": max(
#                         outstanding_amount,
#                         Decimal("0.00"),
#                     ),
#                 },
#             )
#
#             application_logger.info(
#                 "student_fee_generation_completed",
#                 extra={
#                     "student_id": str(student.id),
#                     "school_id": str(student.school_id),
#                     "fee_template_id": str(fee_template.id),
#                     "fee_count": len(student_fees),
#                     "total_fee": str(summary.total_fee),
#                     "total_concession": str(
#                         summary.total_concession
#                     ),
#                     "total_paid": str(summary.total_paid),
#                     "outstanding_amount": str(
#                         summary.outstanding_amount
#                     ),
#                     "summary_id": str(summary.id),
#                 },
#             )
#
#             return student_fees
#
#     except Exception as e:
#         application_logger.exception(
#             "student_fee_generation_failed",
#             extra={
#                 "student_id": str(student.id),
#                 "school_id": str(student.school_id),
#                 "fee_template_id": str(fee_template.id),
#                 "concession_id": (
#                     str(concession.id) if concession else None
#                 ),
#                 "error": str(e),
#             },
#         )
#
#         raise







class PhonePePaymentProcessingMixin:

    # =============================================================
    # PROCESS PHONEPE PAYMENT STATUS
    # =============================================================

    def process_payment_status(
        self,
        payment_transaction_id,
        state,
        gateway_order_id=None,
        gateway_transaction_id=None,
    ):
        """
        Common payment processing method used by:

        1. VerifyPaymentAPIView
        2. PhonePeWebhookAPIView

        The PaymentTransaction row is locked before processing.

        This guarantees that if Webhook and Verify API arrive
        simultaneously, only one of them can process SUCCESS
        and update the student fees.
        """

        with transaction.atomic():

            # -----------------------------------------------------
            # Lock payment transaction
            # -----------------------------------------------------

            payment_transaction = (
                PaymentTransaction.objects
                .select_for_update()
                .select_related(
                    "student",
                    "gateway",
                )
                .get(
                    id=payment_transaction_id,
                )
            )

            current_status = payment_transaction.status

            payment_logger.info(
                "payment_processing_started",
                transaction_id=str(
                    payment_transaction.id
                ),
                transaction_number=(
                    payment_transaction.transaction_number
                ),
                current_status=current_status,
                phonepe_state=state,
            )

            # -----------------------------------------------------
            # Validate gateway order ID
            # -----------------------------------------------------

            if (
                payment_transaction.gateway_order_id
                and gateway_order_id
                and payment_transaction.gateway_order_id
                != gateway_order_id
            ):
                payment_logger.warning(
                    "phonepe_order_id_mismatch",
                    transaction_id=str(
                        payment_transaction.id
                    ),
                    expected_gateway_order_id=(
                        payment_transaction.gateway_order_id
                    ),
                    received_gateway_order_id=(
                        gateway_order_id
                    ),
                )

                raise ValueError(
                    "Payment order mismatch."
                )

            # -----------------------------------------------------
            # IMPORTANT:
            #
            # If another process already completed the payment,
            # DO NOT update student fees again.
            # -----------------------------------------------------

            if (
                current_status
                == PaymentTransaction.Status.SUCCESS
            ):
                payment_logger.info(
                    "payment_already_processed",
                    transaction_id=str(
                        payment_transaction.id
                    ),
                    transaction_number=(
                        payment_transaction.transaction_number
                    ),
                    source="webhook_or_verify",
                )

                return payment_transaction, False

            # -----------------------------------------------------
            # Do not allow a late callback to change a terminal
            # failure/cancellation.
            # -----------------------------------------------------

            if current_status in [
                PaymentTransaction.Status.FAILED,
                PaymentTransaction.Status.CANCELLED,
            ]:

                payment_logger.warning(
                    "payment_already_finalized",
                    transaction_id=str(
                        payment_transaction.id
                    ),
                    current_status=current_status,
                    received_state=state,
                )

                return payment_transaction, False

            # -----------------------------------------------------
            # Store gateway transaction/order ID
            # -----------------------------------------------------

            if gateway_transaction_id:
                payment_transaction.gateway_transaction_id = (
                    gateway_transaction_id
                )

            elif gateway_order_id:
                payment_transaction.gateway_transaction_id = (
                    gateway_order_id
                )

            # =====================================================
            # COMPLETED
            # =====================================================

            if state == "COMPLETED":

                # -------------------------------------------------
                # This process won the race.
                # -------------------------------------------------

                payment_transaction.status = (
                    PaymentTransaction.Status.SUCCESS
                )

                payment_transaction.paid_at = timezone.now()

                payment_transaction.save(
                    update_fields=[
                        "status",
                        "gateway_transaction_id",
                        "paid_at",
                        "updated_at",
                    ]
                )

                # -------------------------------------------------
                # IMPORTANT:
                #
                # Fees are updated only here.
                #
                # Since PaymentTransaction is locked, another
                # webhook/verify request cannot execute this
                # section for the same transaction.
                # -------------------------------------------------

                self.update_student_fees(
                    payment_transaction
                )

                payment_logger.info(
                    "payment_completed",
                    transaction_id=str(
                        payment_transaction.id
                    ),
                    student_id=str(
                        payment_transaction.student_id
                    ),
                    amount=str(
                        payment_transaction.amount
                    ),
                )

                return payment_transaction, True

            # =====================================================
            # FAILED
            # =====================================================

            elif state == "FAILED":

                payment_transaction.status = (
                    PaymentTransaction.Status.FAILED
                )

                payment_transaction.save(
                    update_fields=[
                        "status",
                        "gateway_transaction_id",
                        "updated_at",
                    ]
                )

                payment_logger.info(
                    "payment_failed",
                    transaction_id=str(
                        payment_transaction.id
                    ),
                )

                return payment_transaction, False

            # =====================================================
            # PENDING
            # =====================================================

            elif state == "PENDING":

                payment_transaction.status = (
                    PaymentTransaction.Status.PENDING
                )

                payment_transaction.save(
                    update_fields=[
                        "status",
                        "gateway_transaction_id",
                        "updated_at",
                    ]
                )

                payment_logger.info(
                    "payment_pending",
                    transaction_id=str(
                        payment_transaction.id
                    ),
                )

                return payment_transaction, False

            # =====================================================
            # CANCELLED / UNKNOWN
            # =====================================================

            else:

                payment_transaction.status = (
                    PaymentTransaction.Status.CANCELLED
                )

                payment_transaction.save(
                    update_fields=[
                        "status",
                        "gateway_transaction_id",
                        "updated_at",
                    ]
                )

                payment_logger.info(
                    "payment_cancelled",
                    transaction_id=str(
                        payment_transaction.id
                    ),
                    state=state,
                )

                return payment_transaction, False

    # =============================================================
    # UPDATE STUDENT FEES
    # =============================================================

    def update_student_fees(self, payment_transaction):

        payment_logger.info(
            "student_fee_update_started",
            transaction_id=str(
                payment_transaction.id
            ),
        )

        # ---------------------------------------------------------
        # Lock payment allocations
        # ---------------------------------------------------------

        items = list(
            PaymentTransactionItem.objects
            .select_for_update()
            .filter(
                transaction=payment_transaction,
            )
            .order_by("id")
        )

        if not items:
            raise ValueError(
                "No fee allocations found for this payment transaction."
            )

        # ---------------------------------------------------------
        # Lock student fee rows
        # ---------------------------------------------------------

        fee_ids = [
            item.student_fee_id
            for item in items
        ]

        locked_fees = {
            fee.id: fee
            for fee in (
                StudentFee.objects
                .select_for_update()
                .filter(
                    id__in=fee_ids,
                )
                .order_by("id")
            )
        }

        # ---------------------------------------------------------
        # Update allocated fees
        # ---------------------------------------------------------

        for item in items:

            fee = locked_fees.get(
                item.student_fee_id
            )

            if fee is None:
                raise ValueError(
                    f"Student fee {item.student_fee_id} not found."
                )

            previous_paid_amount = Decimal(
                str(fee.paid_amount or 0)
            )

            allocated_amount = Decimal(
                str(item.amount)
            )

            if allocated_amount <= Decimal("0.00"):
                raise ValueError(
                    "Payment allocation must be greater than zero."
                )

            # -----------------------------------------------------
            # Add payment amount
            # -----------------------------------------------------

            fee.paid_amount = (
                previous_paid_amount
                + allocated_amount
            )

            # -----------------------------------------------------
            # Calculate payable amount
            # -----------------------------------------------------

            payable_amount = (
                Decimal(str(fee.total_amount))
                - Decimal(
                    str(fee.concession_amount or 0)
                )
                + Decimal(
                    str(fee.late_fee or 0)
                )
            )

            # -----------------------------------------------------
            # Update fee status
            # -----------------------------------------------------

            if fee.paid_amount >= payable_amount:

                fee.status = StudentFee.Status.PAID

            elif (
                fee.due_date
                and fee.due_date < timezone.localdate()
            ):

                fee.status = StudentFee.Status.OVERDUE

            else:

                fee.status = StudentFee.Status.PARTIAL

            fee.save(
                update_fields=[
                    "paid_amount",
                    "status",
                    "updated_at",
                ]
            )

            payment_logger.info(
                "student_fee_updated",
                transaction_id=str(
                    payment_transaction.id
                ),
                student_fee_id=str(
                    fee.id
                ),
                previous_paid_amount=str(
                    previous_paid_amount
                ),
                allocated_amount=str(
                    allocated_amount
                ),
                current_paid_amount=str(
                    fee.paid_amount
                ),
                status=fee.status,
            )
            collection_number = payment_transaction.transaction_number

            if not StudentFeePayment.all_objects.filter(
                    school=payment_transaction.school,
                    collection_number=collection_number,
            ).exists():

                for item in items:
                    StudentFeePayment.objects.create(
                        school=payment_transaction.school,
                        student_fee=locked_fees[item.student_fee_id],
                        collection_number=collection_number,
                        receipt_number=None,
                        amount=Decimal(str(item.amount)),
                        payment_mode=StudentFeePayment.PaymentMode.ONLINE,
                        payment_date=payment_transaction.paid_at or timezone.now(),
                        transaction_id=payment_transaction.gateway_transaction_id,
                        gateway_name=payment_transaction.gateway.gateway,  # e.g. "PHONEPE"
                        remarks="Paid online through the parent app.",
                        collected_by=None,  # paid by the parent, not collected by staff
                    )

                payment_logger.info(
                    "online_fee_collection_recorded",
                    transaction_id=str(payment_transaction.id),
                    collection_number=collection_number,
                    row_count=len(items),
                )

        # =========================================================
        # UPDATE STUDENT FEE SUMMARY
        # =========================================================

        student = payment_transaction.student
        academic_year = student.academic_year

        totals = (
            StudentFee.objects
            .filter(
                school=payment_transaction.school,
                student=student,
            )
            .filter(
                Q(
                    fee_template__academic_year=academic_year
                )
                | Q(
                    transport_fee_rule__academic_year=academic_year
                )
            )
            .exclude(
                status=StudentFee.Status.WAIVED,
            )
            .aggregate(
                total_fee=Sum("total_amount"),
                total_concession=Sum("concession_amount"),
                total_late_fee=Sum("late_fee"),
                total_paid=Sum("paid_amount"),
            )
        )

        total_fee = (
            totals["total_fee"]
            or Decimal("0.00")
        )

        total_concession = (
            totals["total_concession"]
            or Decimal("0.00")
        )

        total_late_fee = (
            totals["total_late_fee"]
            or Decimal("0.00")
        )

        total_paid = (
            totals["total_paid"]
            or Decimal("0.00")
        )

        outstanding_amount = (
            total_fee
            - total_concession
            + total_late_fee
            - total_paid
        )

        summary, _ = (
            StudentFeeSummary.objects.update_or_create(
                school=payment_transaction.school,
                student=student,
                academic_year=academic_year,
                defaults={
                    "total_fee": total_fee,
                    "total_concession": total_concession,
                    "total_late_fee": total_late_fee,
                    "total_paid": total_paid,
                    "outstanding_amount": max(
                        outstanding_amount,
                        Decimal("0.00"),
                    ),
                },
            )
        )

        payment_logger.info(
            "student_fee_summary_updated",
            transaction_id=str(
                payment_transaction.id
            ),
            student_id=str(student.id),
            summary_id=str(summary.id),
            total_fee=str(summary.total_fee),
            total_concession=str(
                summary.total_concession
            ),
            total_paid=str(summary.total_paid),
            outstanding_amount=str(
                summary.outstanding_amount
            ),
        )

        payment_logger.info(
            "student_fee_update_completed",
            transaction_id=str(
                payment_transaction.id
            ),
        )



ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def _split(total, weights):
    """Split total over weights; last part takes the rounding so the sum is exact."""
    total = Decimal(total)
    weight_total = sum(weights, ZERO)
    if total == 0 or weight_total == 0:
        return [ZERO for _ in weights]
    parts = [
        (total * weight / weight_total).quantize(CENT, rounding=ROUND_HALF_UP)
        for weight in weights
    ]
    parts[-1] += total - sum(parts, ZERO)
    return parts


def get_template_plan(fee_template, collection_plan):
    """
    Plan must be mapped to the template and its installments must total 100%.
    Returns (mapping, installments).
    """
    mapping = FeeTemplateCollectionPlan.objects.filter(
        fee_template=fee_template,
        collection_plan=collection_plan,
    ).first()
    if mapping is None:
        raise ValueError(
            f"Collection plan '{collection_plan.name}' is not added to "
            f"fee template '{fee_template.name}'."
        )
    if not collection_plan.is_active:
        raise ValueError(f"Collection plan '{collection_plan.name}' is inactive.")

    installments = list(collection_plan.installments.order_by("order", "due_date"))
    if not installments:
        raise ValueError(f"Collection plan '{collection_plan.name}' has no installments.")

    total_percentage = sum((i.allocation_percentage for i in installments), ZERO)
    if total_percentage != Decimal("100"):
        raise ValueError(
            f"Installments of '{collection_plan.name}' total {total_percentage}%, must be 100%."
        )
    return mapping, installments


def concession_amount(base_total, concession=None, custom_type=None, custom_value=None):
    """Custom concession wins over the master concession. Never more than base_total."""
    if custom_type and custom_value is not None:
        kind, value = custom_type, Decimal(str(custom_value))
    elif concession:
        kind, value = concession.concession_type, concession.value
    else:
        return ZERO

    if value < 0:
        raise ValueError("Concession amount cannot be negative.")

    amount = value if kind == FeeConcession.Type.FLAT else base_total * value / Decimal("100")
    return min(amount.quantize(CENT, rounding=ROUND_HALF_UP), base_total)


def generate_student_fees(*, student, fee_template, assignment=None, concession=None):
    """
    assignment (StudentFeeAssignment) carries the student's choices:
    collection_plan, master/custom concession, installment extras.
    Without an assignment: one row per fee type, like today.
    """
    collection_plan = None
    custom_type = custom_value = None

    if assignment is not None:
        collection_plan = assignment.collection_plan
        concession = assignment.concession
        custom_type = assignment.custom_concession_type
        custom_value = assignment.custom_concession_value

    application_logger.info(
        "student_fee_generation_started",
        extra={
            "student_id": str(student.id),
            "school_id": str(student.school_id),
            "fee_template_id": str(fee_template.id),
            "collection_plan_id": str(collection_plan.id) if collection_plan else None,
            "concession_id": str(concession.id) if concession else None,
            "custom_concession": bool(custom_type),
        },
    )

    try:
        with transaction.atomic():

            type(student).objects.select_for_update().filter(id=student.id).first()

            if StudentFee.objects.filter(
                student=student,
                fee_template=fee_template,
                is_deleted=False,
            ).exists():
                application_logger.info(
                    "student_fee_generation_skipped",
                    extra={
                        "student_id": str(student.id),
                        "fee_template_id": str(fee_template.id),
                        "reason": "already_generated",
                    },
                )
                return []

            fee_items = list(
                FeeTemplateItem.objects
                .select_related("fee_type")
                .filter(fee_template=fee_template)
                .order_by("id")
            )
            if not fee_items:
                raise ValueError(
                    f"No fee items configured for fee template '{fee_template.name}'."
                )

            template_total = sum((item.amount for item in fee_items), ZERO)
            if template_total <= 0:
                raise ValueError("Total fee amount must be greater than zero.")

            weights = [item.amount for item in fee_items]

            # rows: (base, extra, fee_type, due_date, installment)
            rows = []

            if collection_plan:
                mapping, installments = get_template_plan(fee_template, collection_plan)
                base_total = template_total + mapping.plan_charge

                extras = {
                    extra.installment_id: extra.amount
                    for extra in StudentFeeInstallmentExtra.objects.filter(assignment=assignment)
                }
                if set(extras) - {i.id for i in installments}:
                    raise ValueError("Installment extras don't belong to the selected plan.")

                installment_amounts = _split(
                    base_total,
                    [i.allocation_percentage for i in installments],
                )

                for installment, installment_amount in zip(installments, installment_amounts):
                    base_parts = _split(installment_amount, weights)
                    extra_parts = _split(extras.get(installment.id, ZERO), weights)

                    for item, base, extra in zip(fee_items, base_parts, extra_parts):
                        rows.append((base, extra, item.fee_type, installment.due_date, installment))
            else:
                if assignment is not None and assignment.installment_extras.exists():
                    raise ValueError("Installment extras need a collection plan.")
                base_total = template_total
                for item in fee_items:
                    rows.append((item.amount, ZERO, item.fee_type, None, None))

            total_concession = concession_amount(base_total, concession, custom_type, custom_value)
            row_concessions = _split(total_concession, [row[0] for row in rows])

            student_fees = [
                StudentFee(
                    school=student.school,
                    student=student,
                    fee_template=fee_template,
                    fee_type=fee_type,
                    installment=installment,
                    concession=concession,
                    total_amount=base + extra,
                    concession_amount=min(row_concession, base),
                    late_fee=ZERO,
                    paid_amount=ZERO,
                    due_date=due_date,
                    status=StudentFee.Status.PENDING,
                    remarks=f"Includes extra {extra}" if extra > 0 else None,
                )
                for (base, extra, fee_type, due_date, installment), row_concession
                in zip(rows, row_concessions)
            ]

            StudentFee.objects.bulk_create(student_fees)     # no ignore_conflicts: a clash should fail loudly

            summary = refresh_student_fee_summary(student, fee_template.academic_year)

            application_logger.info(
                "student_fee_generation_completed",
                extra={
                    "student_id": str(student.id),
                    "school_id": str(student.school_id),
                    "fee_template_id": str(fee_template.id),
                    "collection_plan_id": str(collection_plan.id) if collection_plan else None,
                    "fee_count": len(student_fees),
                    "plan_total": str(base_total),
                    "extras_total": str(sum((row[1] for row in rows), ZERO)),
                    "total_concession": str(total_concession),
                    "outstanding_amount": str(summary.outstanding_amount),
                },
            )
            return student_fees

    except Exception as exc:
        application_logger.exception(
            "student_fee_generation_failed",
            extra={
                "student_id": str(student.id),
                "fee_template_id": str(fee_template.id),
                "error": str(exc),
            },
        )
        raise


def refresh_student_fee_summary(student, academic_year):
    """Same calculation generate_student_fees does today, moved into a function."""
    totals = (
        StudentFee.objects
        .filter(
            school=student.school,
            student=student,
            fee_template__academic_year=academic_year,
        )
        .exclude(status=StudentFee.Status.WAIVED)
        .aggregate(
            total_fee=Sum("total_amount"),
            total_concession=Sum("concession_amount"),
            total_late_fee=Sum("late_fee"),
            total_paid=Sum("paid_amount"),
        )
    )
    total_fee = totals["total_fee"] or ZERO
    total_concession = totals["total_concession"] or ZERO
    total_late_fee = totals["total_late_fee"] or ZERO
    total_paid = totals["total_paid"] or ZERO

    summary, _ = StudentFeeSummary.objects.update_or_create(
        school=student.school,
        student=student,
        academic_year=academic_year,
        defaults={
            "total_fee": total_fee,
            "total_concession": total_concession,
            "total_late_fee": total_late_fee,
            "total_paid": total_paid,
            "outstanding_amount": max(
                total_fee - total_concession + total_late_fee - total_paid, ZERO,
            ),
        },
    )
    return summary


def regenerate_student_fees(assignment):
    """
    After the assignment changes: delete this student's fees for the template
    and generate again. Only while nothing is paid. Returns None if fees
    were never generated.
    """
    fees = StudentFee.objects.select_for_update().filter(
        student=assignment.student,
        fee_template=assignment.fee_template,
        is_deleted=False,
    )
    if not fees.exists():
        return None

    if (
        fees.filter(paid_amount__gt=0).exists()
        or StudentFeePayment.objects.filter(student_fee__in=fees).exists()
    ):
        raise ValueError(
            "Payments already exist for this student's fees, so plan, "
            "concession and extras can't be changed now."
        )

    fees.delete()            # queryset delete = hard delete; safe, nothing points to unpaid rows
    return generate_student_fees(
        student=assignment.student,
        fee_template=assignment.fee_template,
        assignment=assignment,
    )






