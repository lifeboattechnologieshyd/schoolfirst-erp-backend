import uuid
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Q, Sum, OuterRef, Exists, Count, F, ExpressionWrapper, DecimalField, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.fee.models import FeeType, FeeTemplateItem, FeeTemplate, FeeCollectionPlan, FeeInstallment, \
    FeeInstallmentItem, LateFeeRule, FeeConcession, StudentFeeAssignment, StudentFee, StudentFeePayment, FeePlan, \
    FeePlanInstallment, FeePlanGrade, FeeTemplateCollectionPlan, StudentFeeSummary, StudentFeeInstallmentExtra
from apps.school.models.school import AcademicYear, Grade, Student
from shared.helpers.family_zone import parse_uuid
from shared.helpers.fee_payment import utr_used_by_other_payment, validate_payment_references, REFERENCE_FIELDS, \
    clean_text, receipt_number_in_use, new_collection_number
from shared.mixins import CustomResponse, CustomPageNumberPagination
from shared.permissions import HasPermission
from shared.utils.fee import generate_student_fees, get_template_plan, _split, regenerate_student_fees
from shared.utils.logger import application_logger, audit_logger
from decimal import Decimal, InvalidOperation
from django.db import transaction, IntegrityError


class CreateFeeTypeAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_type.create"

    def post(self, request):

        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found.",
            )

        academic_year_id = request.data.get(
            "academic_year_id"
        )

        if not academic_year_id:
            return CustomResponse.errorResponse(
                description="Academic year is required.",
            )

        try:
            academic_year = AcademicYear.objects.get(
                id=academic_year_id,
                school=school,
            )
        except AcademicYear.DoesNotExist:
            return CustomResponse.errorResponse(
                description="Academic year not found.",
            )

        name = str(
            request.data.get(
                "name",
                "",
            )
        ).strip()

        if not name:
            return CustomResponse.errorResponse(
                description="Fee type name is required.",
            )

        if FeeType.objects.filter(
            school=school,
            academic_year=academic_year,
            name=name,
        ).exists():
            return CustomResponse.errorResponse(
                description="Fee type already exists.",
            )

        is_optional = request.data.get(
            "is_optional",
            False,
        )
        is_transport = request.data.get(
            "is_transport",
            False,
        )

        refund_type = request.data.get(
            "refund_type",
            FeeType.RefundType.NON_REFUNDABLE,
        )

        valid_refund_types = [
            choice[0]
            for choice in FeeType.RefundType.choices
        ]

        if refund_type not in valid_refund_types:
            return CustomResponse.errorResponse(
                description=(
                    "Invalid refund_type. "
                    f"Allowed values: {', '.join(valid_refund_types)}."
                ),
            )

        note = request.data.get("note")

        fee_type = FeeType.objects.create(
            school=school,
            academic_year=academic_year,
            name=name,
            note=note,
            is_optional=is_optional,
            is_transport=is_transport,
            refund_type=refund_type,
        )

        return CustomResponse.successResponse(
            description="Fee type created successfully.",
            data={
                "id": str(fee_type.id),
            },
        )

class FeeTypeListAPIView(APIView):

    permission_classes = [IsAuthenticated,HasPermission,]

    required_permission = "fee_type.view"

    def get(self, request):

        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found.",
            )

        queryset = (
            FeeType.objects
            .select_related("academic_year")
            .filter(
                school=school,
            )
        )

        search = request.GET.get("search")

        academic_year_id = request.GET.get(
            "academic_year_id"
        )

        refund_type = request.GET.get(
            "refund_type"
        )

        is_optional = request.GET.get(
            "is_optional"
        )

        is_active = request.GET.get(
            "is_active"
        )

        if search:
            queryset = queryset.filter(
                name__icontains=search,
            )

        if academic_year_id:
            queryset = queryset.filter(
                academic_year_id=academic_year_id,
            )

        if refund_type:
            queryset = queryset.filter(
                refund_type=refund_type,
            )

        if is_optional:
            is_optional_value = is_optional.lower()

            if is_optional_value not in ["true", "false"]:
                return CustomResponse.errorResponse(
                    description="is_optional must be true or false.",
                )

            queryset = queryset.filter(
                is_optional=is_optional_value == "true",
            )

        if is_active:
            is_active_value = is_active.lower()

            if is_active_value not in ["true", "false"]:
                return CustomResponse.errorResponse(
                    description="is_active must be true or false.",
                )

            queryset = queryset.filter(
                is_active=is_active_value == "true",
            )


        # paginator = CustomPageNumberPagination()
        #
        # queryset = paginator.paginate_queryset(
        #     queryset.order_by("name"),
        #     request,
        # )

        data = []

        for obj in queryset:

            data.append({
                "id": str(obj.id),

                "name": obj.name,

                "academic_year": {
                    "id": str(
                        obj.academic_year.id
                    ),
                    "name": obj.academic_year.name,
                },

                "note": obj.note,

                "is_optional": obj.is_optional,
                "is_transport": obj.is_transport,

                "refund_type": obj.refund_type,

                "refund_type_display": (
                    obj.get_refund_type_display()
                ),

                "is_active": obj.is_active,
            })

        return CustomResponse.successResponse(data=data,description="Fee type list updated successfully.",)


class UpdateFeeTypeAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_type.update"

    def put(
        self,
        request,
        fee_type_id,
    ):

        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found.",
            )

        fee_type = FeeType.objects.filter(
            id=fee_type_id,
            school=school,
        ).first()

        if fee_type is None:
            return CustomResponse.errorResponse(
                description="Fee type not found.",
            )

        name = request.data.get(
            "name",
            fee_type.name,
        )

        name = str(name).strip()

        if not name:
            return CustomResponse.errorResponse(
                description="Fee type name is required.",
            )

        if FeeType.objects.filter(
            school=school,
            academic_year=fee_type.academic_year,
            name=name,
        ).exclude(
            id=fee_type.id,
        ).exists():
            return CustomResponse.errorResponse(
                description="Fee type already exists.",
            )

        if "academic_year_id" in request.data:

            academic_year_id = request.data.get(
                "academic_year_id"
            )

            academic_year = AcademicYear.objects.filter(
                id=academic_year_id,
                school=school,
            ).first()

            if academic_year is None:
                return CustomResponse.errorResponse(
                    description="Academic year not found.",
                )

            fee_type.academic_year = academic_year

        # Check duplicate again if academic year is changed
        if FeeType.objects.filter(
            school=school,
            academic_year=fee_type.academic_year,
            name=name,
        ).exclude(
            id=fee_type.id,
        ).exists():
            return CustomResponse.errorResponse(
                description="Fee type already exists.",
            )

        refund_type = request.data.get(
            "refund_type",
            fee_type.refund_type,
        )

        valid_refund_types = [
            choice[0]
            for choice in FeeType.RefundType.choices
        ]

        if refund_type not in valid_refund_types:
            return CustomResponse.errorResponse(
                description=(
                    "Invalid refund_type. "
                    f"Allowed values: {', '.join(valid_refund_types)}."
                ),
            )

        fee_type.name = name

        fee_type.is_optional = request.data.get(
            "is_optional",
            fee_type.is_optional,
        )

        fee_type.note = request.data.get(
            "note",
            fee_type.note,
        )

        fee_type.refund_type = refund_type

        if "is_active" in request.data:
            fee_type.is_active = request.data.get(
                "is_active"
            )
        if "is_transport" in request.data:
            fee_type.is_transport = request.data.get(
                "is_transport"
            )

        fee_type.save()

        return CustomResponse.successResponse(
            description="Fee type updated successfully.",
        )


class DeleteFeeTypeAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_type.delete"

    def delete(
        self,
        request,
        fee_type_id,
    ):

        school = request.school

        fee_type = FeeType.objects.filter(
            id=fee_type_id,
            school=school,
        ).first()

        if fee_type is None:

            return CustomResponse.errorResponse(
                description="Fee type not found.",
            )

        if FeeTemplateItem.objects.filter(
            fee_type=fee_type,
        ).exists():

            return CustomResponse.errorResponse(
                description="Fee type is already used in fee templates.",
            )

        fee_type.delete()

        return CustomResponse.successResponse(
            description="Fee type deleted successfully.",
        )

class CreateFeeTemplateAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_template.create"

    def post(self, request):

        school = request.school

        if school is None:

            return CustomResponse.errorResponse(
                description="School not found.",
            )

        academic_year = AcademicYear.objects.filter(
            id=request.data.get("academic_year_id"),
            school=school,
        ).first()

        if academic_year is None:

            return CustomResponse.errorResponse(
                description="Academic year not found.",
            )

        grade = Grade.objects.filter(
            id=request.data.get("grade_id"),
            school=school,
        ).first()

        if grade is None:

            return CustomResponse.errorResponse(
                description="Grade not found.",
            )

        name = str(
            request.data.get(
                "name",
                "",
            )
        ).strip()

        if not name:

            return CustomResponse.errorResponse(
                description="Template name is required.",
            )

        if FeeTemplate.objects.filter(
            school=school,
            academic_year=academic_year,
            grade=grade,
            name=name,
        ).exists():

            return CustomResponse.errorResponse(
                description="Fee template already exists.",
            )

        fee_template = FeeTemplate.objects.create(

            school=school,

            academic_year=academic_year,

            grade=grade,

            name=name,

            is_active=request.data.get(
                "is_active",
                True,
            ),

        )

        return CustomResponse.successResponse(

            description="Fee template created successfully.",

            data={
                "id": str(fee_template.id),
            },

        )

class FeeTemplateListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_template.view"

    def get(self, request):

        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required.",
            )

        queryset = (
            FeeTemplate.objects
            .select_related(
                "academic_year",
                "grade",
            )
            .prefetch_related(
                "collection_plan_mappings__collection_plan",
            )
            .filter(
                school=school,
            )
        )

        academic_year_id = request.GET.get(
            "academic_year_id",
        )

        grade_id = request.GET.get(
            "grade_id",
        )

        search = request.GET.get(
            "search",
        )

        if academic_year_id:
            queryset = queryset.filter(
                academic_year_id=academic_year_id,
            )

        if grade_id:
            queryset = queryset.filter(
                grade_id=grade_id,
            )

        if search:
            queryset = queryset.filter(
                name__icontains=search,
            )
        is_active = request.GET.get("is_active")

        if is_active is not None and is_active != "":
            queryset = queryset.filter(
                is_active=str(is_active).lower() == "true",
            )

        total = queryset.count()

        paginator = CustomPageNumberPagination()

        page = paginator.paginate_queryset(
            queryset.order_by(
                "grade__display_order",
                "name",
            ),
            request,
        )

        data = []

        for obj in page:

            collection_plans = [
                {
                    "id": str(mapping.collection_plan.id),
                    "name": mapping.collection_plan.name,
                    "plan_type": mapping.collection_plan.plan_type,
                    "is_active": mapping.collection_plan.is_active,
                }
                for mapping in obj.collection_plan_mappings.all()
            ]

            data.append({
                "id": str(obj.id),

                "name": obj.name,

                "academic_year": {
                    "id": str(obj.academic_year.id),
                    "name": obj.academic_year.name,
                },

                "grade": {
                    "id": str(obj.grade.id),
                    "name": obj.grade.name,
                },

                "is_active": obj.is_active,

                "collection_plans": collection_plans,
            })

        return CustomResponse.successResponse(
            total=total,
            data=data,
        )


class FeeTemplateDetailAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_template.view"

    def get(
        self,
        request,
        fee_template_id,
    ):

        school = request.school

        fee_template = FeeTemplate.objects.select_related(
            "academic_year",
            "grade",
        ).filter(
            id=fee_template_id,
            school=school,
        ).first()

        if fee_template is None:

            return CustomResponse.errorResponse(
                description="Fee template not found.",
            )

        return CustomResponse.successResponse(

            data={

                "id": str(fee_template.id),

                "name": fee_template.name,

                "academic_year": {

                    "id": str(fee_template.academic_year.id),

                    "name": fee_template.academic_year.name,

                },

                "grade": {

                    "id": str(fee_template.grade.id),

                    "name": fee_template.grade.name,

                },

                "is_active": fee_template.is_active,

            }

        )

class UpdateFeeTemplateAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_template.update"

    def put(
        self,
        request,
        fee_template_id,
    ):

        school = request.school

        fee_template = FeeTemplate.objects.filter(
            id=fee_template_id,
            school=school,
        ).first()

        if fee_template is None:
            return CustomResponse.errorResponse(
                description="Fee template not found.",
            )

        name = request.data.get(
            "name",
            fee_template.name,
        ).strip()

        if not name:
            return CustomResponse.errorResponse(
                description="Name is required.",
            )

        if FeeTemplate.objects.filter(
            school=school,
            academic_year=fee_template.academic_year,
            grade=fee_template.grade,
            name=name,
        ).exclude(
            id=fee_template.id,
        ).exists():

            return CustomResponse.errorResponse(
                description="Fee template already exists.",
            )

        is_active = request.data.get(
            "is_active",
            fee_template.is_active,
        )

        if not isinstance(is_active, bool):
            return CustomResponse.errorResponse(
                description="is_active must be a boolean.",
            )

        collection_plan_ids = request.data.get(
            "collection_plan_ids",
        )

        fee_template.name = name
        fee_template.is_active = is_active
        fee_template.save(
            update_fields=[
                "name",
                "is_active",
            ],
        )

        if collection_plan_ids is not None:

            if not isinstance(collection_plan_ids, list):
                return CustomResponse.errorResponse(
                    description="collection_plan_ids must be a list.",
                )

            collection_plans = FeeCollectionPlan.objects.filter(
                id__in=collection_plan_ids,
                school=school,
                is_active=True,
            )

            found_plan_ids = {
                str(plan.id)
                for plan in collection_plans
            }

            requested_plan_ids = {
                str(plan_id)
                for plan_id in collection_plan_ids
            }

            invalid_plan_ids = requested_plan_ids - found_plan_ids

            if invalid_plan_ids:
                return CustomResponse.errorResponse(
                    description="One or more collection plans are invalid.",
                )

            FeeTemplateCollectionPlan.objects.filter(
                fee_template=fee_template,
            ).exclude(
                collection_plan_id__in=collection_plan_ids,
            ).delete()

            existing_plan_ids = set(
                FeeTemplateCollectionPlan.objects.filter(
                    fee_template=fee_template,
                    collection_plan_id__in=collection_plan_ids,
                ).values_list(
                    "collection_plan_id",
                    flat=True,
                )
            )

            mappings = [
                FeeTemplateCollectionPlan(
                    fee_template=fee_template,
                    collection_plan=collection_plan,
                )
                for collection_plan in collection_plans
                if collection_plan.id not in existing_plan_ids
            ]

            if mappings:
                FeeTemplateCollectionPlan.objects.bulk_create(
                    mappings,
                )

        return CustomResponse.successResponse(
            description="Fee template updated successfully.",
        )


class DeleteFeeTemplateAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_template.delete"

    def delete(
        self,
        request,
        fee_template_id,
    ):

        school = request.school

        fee_template = FeeTemplate.objects.filter(
            id=fee_template_id,
            school=school,
        ).first()

        if fee_template is None:

            return CustomResponse.errorResponse(
                description="Fee template not found.",
            )

        if FeeTemplateItem.objects.filter(
            fee_template=fee_template,
        ).exists():

            return CustomResponse.errorResponse(
                description="Fee template contains fee items and cannot be deleted.",
            )

        fee_template.delete()

        return CustomResponse.successResponse(
            description="Fee template deleted successfully.",
        )

class CreateFeeTemplateItemAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_template_item.create"

    def post(self, request):

        school = request.school

        fee_template = FeeTemplate.objects.filter(
            id=request.data.get("fee_template_id"),
            school=school,
        ).first()

        if fee_template is None:

            return CustomResponse.errorResponse(
                description="Fee template not found.",
            )

        fee_type = FeeType.objects.filter(
            id=request.data.get("fee_type_id"),
            school=school,
        ).first()

        if fee_type is None:

            return CustomResponse.errorResponse(
                description="Fee type not found.",
            )

        if FeeTemplateItem.objects.filter(
            fee_template=fee_template,
            fee_type=fee_type,
        ).exists():

            return CustomResponse.errorResponse(
                description="Fee type already added.",
            )

        amount = request.data.get(
            "amount",
        )

        if not amount:

            return CustomResponse.errorResponse(
                description="Amount is required.",
            )

        item = FeeTemplateItem.objects.create(

            fee_template=fee_template,

            fee_type=fee_type,

            amount=amount,

            is_mandatory=request.data.get(
                "is_mandatory",
                True,
            ),

        )

        return CustomResponse.successResponse(

            description="Fee template item created successfully.",

            data={
                "id": str(item.id),
            },

        )

class FeeTemplateItemListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_template_item.view"

    def get(self, request):

        school = request.school

        queryset = FeeTemplateItem.objects.select_related(

            "fee_template",

            "fee_type",

        ).filter(

            fee_template__school=school,

        )

        fee_template_id = request.GET.get(
            "fee_template_id",
        )

        if fee_template_id:

            queryset = queryset.filter(
                fee_template_id=fee_template_id,
            )

        paginator = CustomPageNumberPagination()

        page = paginator.paginate_queryset(
            queryset.order_by(
                "fee_type__name",
            ),
            request,
        )

        data = []

        for obj in page:

            data.append({

                "id": str(obj.id),

                "fee_template": {

                    "id": str(obj.fee_template.id),

                    "name": obj.fee_template.name,

                },

                "fee_type": {

                    "id": str(obj.fee_type.id),

                    "name": obj.fee_type.name,

                },

                "amount": obj.amount,

                "is_mandatory": obj.is_mandatory,

            })

        return CustomResponse.successResponse(

            data=data,

            total=queryset.count(),
            description="Fee template items listed successfully.",

        )
class FeeTemplateItemDetailAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_template_item.view"

    def get(
        self,
        request,
        fee_template_item_id,
    ):

        school = request.school

        item = FeeTemplateItem.objects.select_related(

            "fee_template",

            "fee_type",

        ).filter(

            id=fee_template_item_id,

            fee_template__school=school,

        ).first()

        if item is None:

            return CustomResponse.errorResponse(
                description="Fee template item not found.",
            )

        return CustomResponse.successResponse(

            data={

                "id": str(item.id),

                "fee_template": {

                    "id": str(item.fee_template.id),

                    "name": item.fee_template.name,

                },

                "fee_type": {

                    "id": str(item.fee_type.id),

                    "name": item.fee_type.name,

                },

                "amount": item.amount,

                "is_mandatory": item.is_mandatory,

            }

        )
class UpdateFeeTemplateItemAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_template_item.update"

    def put(self,request,fee_template_item_id,):
        try:

            school = request.school

            item = FeeTemplateItem.objects.select_related(
                "fee_template",
            ).filter(
                id=fee_template_item_id,
                fee_template__school=school,
            ).first()

            if item is None:

                return CustomResponse.errorResponse(
                    description="Fee template item not found.",
                )

            item.amount = request.data.get(
                "amount",
                item.amount,
            )

            item.is_mandatory = request.data.get(
                "is_mandatory",
                item.is_mandatory,
            )

            item.save()

            return CustomResponse.successResponse(
                description="Fee template item updated successfully.",
            )
        except Exception as e:
            return CustomResponse.errorResponse(description="Fee template item update failed.")

class DeleteFeeTemplateItemAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_template_item.delete"

    def delete(
        self,
        request,
        fee_template_item_id,
    ):

        school = request.school

        item = FeeTemplateItem.objects.filter(

            id=fee_template_item_id,

            fee_template__school=school,

        ).first()

        if item is None:

            return CustomResponse.errorResponse(
                description="Fee template item not found.",
            )

        item.delete()

        return CustomResponse.successResponse(
            description="Fee template item deleted successfully.",
        )

# class CreateFeeCollectionPlanAPIView(APIView):
#
#     permission_classes = [
#         IsAuthenticated,
#         HasPermission,
#     ]
#
#     required_permission = "fee_collection_plan.create"
#
#     def post(self, request):
#
#         school = request.school
#
#         fee_template = FeeTemplate.objects.filter(
#             id=request.data.get("fee_template_id"),
#             school=school,
#         ).first()
#
#         if fee_template is None:
#
#             return CustomResponse.errorResponse(
#                 description="Fee template not found.",
#             )
#
#         if FeeCollectionPlan.objects.filter(
#             fee_template=fee_template,
#         ).exists():
#
#             return CustomResponse.errorResponse(
#                 description="Collection plan already exists.",
#             )
#
#         plan_type = request.data.get(
#             "plan_type",
#         )
#
#         if plan_type not in FeeCollectionPlan.PlanType.values:
#
#             return CustomResponse.errorResponse(
#                 description="Invalid plan type.",
#             )
#
#         collection_plan = FeeCollectionPlan.objects.create(
#
#             fee_template=fee_template,
#
#             plan_type=plan_type,
#
#         )
#
#         return CustomResponse.successResponse(
#
#             description="Fee collection plan created successfully.",
#
#             data={
#                 "id": str(collection_plan.id),
#             },
#
#         )

class CreateFeeCollectionPlanAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_collection_plan.create"

    @transaction.atomic
    def post(self, request):

        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required.",
            )

        try:
            # ---------------------------------------------------------
            # 1. Validate Name
            # ---------------------------------------------------------

            name = str(
                request.data.get(
                    "name",
                    "",
                )
            ).strip()

            if not name:
                return CustomResponse.errorResponse(
                    description="Collection plan name is required.",
                )

            # ---------------------------------------------------------
            # 2. Check Duplicate Name
            # ---------------------------------------------------------

            if FeeCollectionPlan.objects.filter(
                school=school,
                name=name,
            ).exists():
                return CustomResponse.errorResponse(
                    description="Collection plan already exists.",
                )

            # ---------------------------------------------------------
            # 3. Validate Plan Type
            # ---------------------------------------------------------

            plan_type = request.data.get(
                "plan_type",
            )

            if plan_type not in FeeCollectionPlan.PlanType.values:

                return CustomResponse.errorResponse(
                    description="Invalid plan type.",
                )

            # ---------------------------------------------------------
            # 4. Validate Active Status
            # ---------------------------------------------------------

            is_active = request.data.get(
                "is_active",
                True,
            )

            if not isinstance(
                is_active,
                bool,
            ):
                return CustomResponse.errorResponse(
                    description="Invalid active status.",
                )

            # ---------------------------------------------------------
            # 5. Validate Installments
            # ---------------------------------------------------------

            installments_data = request.data.get(
                "installments",
                [],
            )

            if (
                not isinstance(installments_data, list)
                or not installments_data
            ):
                return CustomResponse.errorResponse(
                    description="At least one installment is required.",
                )

            total_allocation = Decimal("0")

            installment_names = set()
            installment_orders = set()

            validated_installments = []

            for index, installment_data in enumerate(
                installments_data,
                start=1,
            ):

                if not isinstance(
                    installment_data,
                    dict,
                ):
                    return CustomResponse.errorResponse(
                        description=(
                            f"Invalid installment data at position "
                            f"{index}."
                        ),
                    )

                # -----------------------------------------------------
                # Installment Name
                # -----------------------------------------------------

                installment_name = str(
                    installment_data.get(
                        "name",
                        "",
                    )
                ).strip()

                if not installment_name:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "name is required."
                        ),
                    )

                name_key = installment_name.lower()

                if name_key in installment_names:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "duplicate installment name."
                        ),
                    )

                installment_names.add(name_key)

                # -----------------------------------------------------
                # Due Date
                # -----------------------------------------------------

                due_date = installment_data.get(
                    "due_date",
                )

                if not due_date:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "due date is required."
                        ),
                    )

                parsed_due_date = parse_date(
                    str(due_date),
                )

                if not parsed_due_date:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "invalid due date."
                        ),
                    )

                # -----------------------------------------------------
                # Order
                # -----------------------------------------------------

                order = installment_data.get(
                    "order",
                    index,
                )

                try:
                    order = int(order)
                except (TypeError, ValueError):

                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "invalid order."
                        ),
                    )

                if order <= 0:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "order must be greater than 0."
                        ),
                    )

                if order in installment_orders:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "duplicate order."
                        ),
                    )

                installment_orders.add(order)

                # -----------------------------------------------------
                # Allocation Percentage
                # -----------------------------------------------------

                allocation = installment_data.get(
                    "allocation_percentage",
                    0,
                )

                try:
                    allocation = Decimal(
                        str(allocation)
                    )
                except (
                    InvalidOperation,
                    ValueError,
                ):
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "invalid allocation percentage."
                        ),
                    )

                if allocation < 0 or allocation > 100:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "allocation percentage must be "
                            "between 0 and 100."
                        ),
                    )

                total_allocation += allocation

                validated_installments.append({
                    "name": installment_name,
                    "due_date": parsed_due_date,
                    "order": order,
                    "allocation_percentage": allocation,
                })

            # ---------------------------------------------------------
            # 6. Allocation Must Be Exactly 100%
            # ---------------------------------------------------------

            if total_allocation != Decimal("100"):
                return CustomResponse.errorResponse(
                    description=(
                        "Total installment allocation must be 100%. "
                        f"Current allocation is {total_allocation}%."
                    ),
                )

            # ---------------------------------------------------------
            # 7. Create Collection Plan
            # ---------------------------------------------------------

            collection_plan = FeeCollectionPlan.objects.create(
                school=school,
                name=name,
                plan_type=plan_type,
                is_active=is_active,
            )

            # ---------------------------------------------------------
            # 8. Create Installments
            # ---------------------------------------------------------

            created_installments = []

            for installment_data in validated_installments:

                installment = FeeInstallment.objects.create(
                    collection_plan=collection_plan,
                    name=installment_data["name"],
                    due_date=installment_data["due_date"],
                    order=installment_data["order"],
                    allocation_percentage=(
                        installment_data[
                            "allocation_percentage"
                        ]
                    ),
                )

                created_installments.append(
                    installment
                )

            # ---------------------------------------------------------
            # 9. Response
            # ---------------------------------------------------------

            return CustomResponse.successResponse(
                description=(
                    "Fee collection plan created successfully."
                ),
                data={
                    "id": str(collection_plan.id),
                    "name": collection_plan.name,
                    "plan_type": collection_plan.plan_type,
                    "is_active": collection_plan.is_active,
                    "installments": [
                        {
                            "id": str(installment.id),
                            "name": installment.name,
                            "due_date": installment.due_date,
                            "order": installment.order,
                            "allocation_percentage": (
                                installment.allocation_percentage
                            ),
                        }
                        for installment in created_installments
                    ],
                },
            )

        except Exception as e:

            application_logger.exception(
                "fee_collection_plan_create_failed",
                error=str(e),
                school_id=str(school.id),
            )

            return CustomResponse.errorResponse(
                description=(
                    "Failed to create fee collection plan."
                ),
            )


class FeeCollectionPlanListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_collection_plan.view"

    def get(self, request):

        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required.",
            )

        queryset = (
            FeeCollectionPlan.objects
            .filter(
                school=school,
            )
            .prefetch_related(
                "installments__items__fee_template_item__fee_type",
                "template_mappings__fee_template__grade",
                "template_mappings__fee_template__academic_year",
            )
            .order_by("name")
        )

        plan_type = request.GET.get(
            "plan_type",
        )

        is_active = request.GET.get(
            "is_active",
        )

        search = request.GET.get(
            "search",
        )

        if plan_type:
            queryset = queryset.filter(
                plan_type=plan_type,
            )

        if is_active is not None:
            queryset = queryset.filter(
                is_active=is_active.lower() == "true",
            )

        if search:
            queryset = queryset.filter(
                name__icontains=search,
            )

        total = queryset.count()

        paginator = CustomPageNumberPagination()

        page = paginator.paginate_queryset(
            queryset,
            request,
        )

        data = []

        for obj in page:

            # ---------------------------------------------------------
            # Installments
            # ---------------------------------------------------------

            installments = []

            for installment in obj.installments.all():

                items = []

                for item in installment.items.all():

                    template_item = (
                        item.fee_template_item
                    )

                    fee_type = (
                        template_item.fee_type
                    )

                    items.append({
                        "id": str(item.id),

                        "fee_template_item_id": str(
                            template_item.id
                        ),

                        "fee_type": {
                            "id": str(
                                fee_type.id
                            ),
                            "name": fee_type.name,
                        },

                        "amount": item.amount,
                    })

                installments.append({
                    "id": str(
                        installment.id
                    ),

                    "name": installment.name,

                    "due_date": installment.due_date,

                    "order": installment.order,

                    "allocation_percentage": (
                        installment.allocation_percentage
                    ),

                    "items": items,
                })

            # ---------------------------------------------------------
            # Fee Templates
            # ---------------------------------------------------------

            fee_templates = []

            for mapping in obj.template_mappings.all():

                fee_template = mapping.fee_template

                fee_templates.append({
                    "id": str(
                        fee_template.id
                    ),

                    "name": fee_template.name,

                    "grade": {
                        "id": str(
                            fee_template.grade.id
                        ),
                        "name": fee_template.grade.name,
                    },

                    "academic_year": {
                        "id": str(
                            fee_template.academic_year.id
                        ),
                        "name": (
                            fee_template
                            .academic_year
                            .name
                        ),
                    },
                })

            # ---------------------------------------------------------
            # Response
            # ---------------------------------------------------------

            data.append({

                "id": str(obj.id),

                "name": obj.name,

                "plan_type": obj.plan_type,

                "plan_type_display": (
                    obj.get_plan_type_display()
                ),

                "is_active": obj.is_active,

                "fee_templates": fee_templates,

                "installments": installments,
            })

        return CustomResponse.successResponse(
            data=data,
            total=total,
        )

class FeeCollectionPlanDetailAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_collection_plan.view"

    def get(
        self,
        request,
        collection_plan_id,
    ):

        school = request.school

        collection_plan = FeeCollectionPlan.objects.select_related(
            "fee_template",
            "fee_template__grade",
            "fee_template__academic_year",
        ).filter(
            id=collection_plan_id,
            fee_template__school=school,
        ).first()

        if collection_plan is None:

            return CustomResponse.errorResponse(
                description="Collection plan not found.",
            )

        return CustomResponse.successResponse(

            data={

                "id": str(collection_plan.id),

                "plan_type": collection_plan.plan_type,

                "fee_template": {

                    "id": str(collection_plan.fee_template.id),

                    "name": collection_plan.fee_template.name,

                },

                "grade": {

                    "id": str(collection_plan.fee_template.grade.id),

                    "name": collection_plan.fee_template.grade.name,

                },

                "academic_year": {

                    "id": str(collection_plan.fee_template.academic_year.id),

                    "name": collection_plan.fee_template.academic_year.name,

                },

            }

        )


class UpdateFeeCollectionPlanAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_collection_plan.update"

    @transaction.atomic
    def put(
        self,
        request,
        collection_plan_id,
    ):

        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required.",
            )

        try:
            # ---------------------------------------------------------
            # 1. Get Collection Plan
            # ---------------------------------------------------------

            collection_plan = (
                FeeCollectionPlan.objects
                .filter(
                    id=collection_plan_id,
                    school=school,
                )
                .first()
            )

            if collection_plan is None:
                return CustomResponse.errorResponse(
                    description="Collection plan not found.",
                )

            # ---------------------------------------------------------
            # 2. Basic Fields
            # ---------------------------------------------------------

            name = request.data.get(
                "name",
                collection_plan.name,
            )

            name = str(name).strip()

            if not name:
                return CustomResponse.errorResponse(
                    description="Collection plan name is required.",
                )

            # ---------------------------------------------------------
            # 3. Check Duplicate Name
            # ---------------------------------------------------------

            if FeeCollectionPlan.objects.filter(
                school=school,
                name=name,
            ).exclude(
                id=collection_plan.id,
            ).exists():

                return CustomResponse.errorResponse(
                    description="Collection plan already exists.",
                )

            # ---------------------------------------------------------
            # 4. Plan Type
            # ---------------------------------------------------------

            plan_type = request.data.get(
                "plan_type",
                collection_plan.plan_type,
            )

            if plan_type not in FeeCollectionPlan.PlanType.values:

                return CustomResponse.errorResponse(
                    description="Invalid plan type.",
                )

            # ---------------------------------------------------------
            # 5. Active Status
            # ---------------------------------------------------------

            is_active = request.data.get(
                "is_active",
                collection_plan.is_active,
            )

            if not isinstance(
                is_active,
                bool,
            ):

                return CustomResponse.errorResponse(
                    description="Invalid active status.",
                )

            # ---------------------------------------------------------
            # 6. Installments
            # ---------------------------------------------------------

            installments_data = request.data.get(
                "installments",
            )

            if installments_data is None:
                return CustomResponse.errorResponse(
                    description="Installments are required.",
                )

            if (
                not isinstance(
                    installments_data,
                    list,
                )
                or not installments_data
            ):
                return CustomResponse.errorResponse(
                    description=(
                        "At least one installment is required."
                    ),
                )

            total_allocation = Decimal("0")

            installment_names = set()
            installment_orders = set()

            validated_installments = []

            for index, installment_data in enumerate(
                installments_data,
                start=1,
            ):

                if not isinstance(
                    installment_data,
                    dict,
                ):
                    return CustomResponse.errorResponse(
                        description=(
                            f"Invalid installment data at position "
                            f"{index}."
                        ),
                    )

                # -----------------------------------------------------
                # Name
                # -----------------------------------------------------

                installment_name = str(
                    installment_data.get(
                        "name",
                        "",
                    )
                ).strip()

                if not installment_name:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "name is required."
                        ),
                    )

                name_key = installment_name.lower()

                if name_key in installment_names:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "duplicate installment name."
                        ),
                    )

                installment_names.add(
                    name_key
                )

                # -----------------------------------------------------
                # Due Date
                # -----------------------------------------------------

                due_date = installment_data.get(
                    "due_date",
                )

                if not due_date:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "due date is required."
                        ),
                    )

                parsed_due_date = parse_date(
                    str(due_date),
                )

                if not parsed_due_date:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "invalid due date."
                        ),
                    )

                # -----------------------------------------------------
                # Order
                # -----------------------------------------------------

                order = installment_data.get(
                    "order",
                    index,
                )

                try:
                    order = int(order)
                except (
                    TypeError,
                    ValueError,
                ):
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "invalid order."
                        ),
                    )

                if order <= 0:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "order must be greater than 0."
                        ),
                    )

                if order in installment_orders:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "duplicate order."
                        ),
                    )

                installment_orders.add(order)

                # -----------------------------------------------------
                # Allocation
                # -----------------------------------------------------

                allocation = installment_data.get(
                    "allocation_percentage",
                    0,
                )

                try:
                    allocation = Decimal(
                        str(allocation)
                    )
                except (
                    InvalidOperation,
                    ValueError,
                ):
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "invalid allocation percentage."
                        ),
                    )

                if allocation < 0 or allocation > 100:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Installment {index}: "
                            "allocation percentage must be "
                            "between 0 and 100."
                        ),
                    )

                total_allocation += allocation

                validated_installments.append({
                    "name": installment_name,
                    "due_date": parsed_due_date,
                    "order": order,
                    "allocation_percentage": allocation,
                })

            # ---------------------------------------------------------
            # 7. Allocation Validation
            # ---------------------------------------------------------

            if total_allocation != Decimal("100"):
                return CustomResponse.errorResponse(
                    description=(
                        "Total installment allocation must be 100%. "
                        f"Current allocation is "
                        f"{total_allocation}%."
                    ),
                )

            # ---------------------------------------------------------
            # 8. Update Collection Plan
            # ---------------------------------------------------------

            collection_plan.name = name
            collection_plan.plan_type = plan_type
            collection_plan.is_active = is_active

            collection_plan.save(
                update_fields=[
                    "name",
                    "plan_type",
                    "is_active",
                ]
            )

            # ---------------------------------------------------------
            # 9. Replace Installments
            # ---------------------------------------------------------

            FeeInstallment.objects.filter(
                collection_plan=collection_plan,
            ).delete()

            created_installments = []

            for installment_data in validated_installments:

                installment = FeeInstallment.objects.create(
                    collection_plan=collection_plan,
                    name=installment_data["name"],
                    due_date=installment_data["due_date"],
                    order=installment_data["order"],
                    allocation_percentage=(
                        installment_data[
                            "allocation_percentage"
                        ]
                    ),
                )

                created_installments.append(
                    installment
                )

            # ---------------------------------------------------------
            # 10. Response
            # ---------------------------------------------------------

            return CustomResponse.successResponse(
                description=(
                    "Collection plan updated successfully."
                ),
                data={
                    "id": str(
                        collection_plan.id
                    ),
                    "name": collection_plan.name,
                    "plan_type": collection_plan.plan_type,
                    "plan_type_display": (
                        collection_plan.get_plan_type_display()
                    ),
                    "is_active": collection_plan.is_active,
                    "installments": [
                        {
                            "id": str(
                                installment.id
                            ),
                            "name": installment.name,
                            "due_date": installment.due_date,
                            "order": installment.order,
                            "allocation_percentage": (
                                installment
                                .allocation_percentage
                            ),
                        }
                        for installment in created_installments
                    ],
                },
            )

        except Exception as e:

            application_logger.exception(
                "fee_collection_plan_update_failed",
                error=str(e),
                collection_plan_id=str(
                    collection_plan_id
                ),
                school_id=str(
                    school.id
                ),
            )

            return CustomResponse.errorResponse(
                description=(
                    "Failed to update collection plan."
                ),
            )


ZERO = Decimal("0.00")


def _money(value, label, allow_zero=False):
    """Decimal with 2 places, or (None, error)."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None, f"{label} must be a number."
    if not number.is_finite():
        return None, f"{label} must be a number."
    if number < 0 or (number == 0 and not allow_zero):
        return None, f"{label} must be {'0 or more' if allow_zero else 'greater than 0'}."
    return number.quantize(Decimal("0.01")), None


class AddFeeCollectionPlansAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "fee_template.update"

    def post(self, request, fee_template_id):
        school = request.school
        data = request.data

        if not school:
            return CustomResponse.errorResponse(description="School is required.")

        fee_template = (
            FeeTemplate.objects
            .select_related("academic_year", "grade")
            .filter(id=fee_template_id, school=school, is_active=True)
            .first()
        )
        if not fee_template:
            return CustomResponse.errorResponse(description="Fee template not found.")

        # ---------- plan ids ----------
        raw_ids = data.get("collection_plan_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return CustomResponse.errorResponse(
                description="collection_plan_ids must be a non-empty list.",
            )

        plan_ids = []
        for raw_id in raw_ids:
            plan_uuid = parse_uuid(raw_id)
            if plan_uuid is None:
                return CustomResponse.errorResponse(
                    description=f"Invalid collection plan id: {raw_id}.",
                )
            if plan_uuid not in plan_ids:
                plan_ids.append(plan_uuid)

        plans = {
            plan.id: plan
            for plan in FeeCollectionPlan.objects.filter(
                id__in=plan_ids, school=school, is_active=True,
            ).prefetch_related("installments")
        }
        missing = [str(plan_id) for plan_id in plan_ids if plan_id not in plans]
        if missing:
            return CustomResponse.errorResponse(
                description="Invalid or inactive collection plan(s): " + ", ".join(missing),
            )

        # every plan must be usable for fee generation
        for plan in plans.values():
            installments = list(plan.installments.all())
            if not installments:
                return CustomResponse.errorResponse(
                    description=f"Collection plan '{plan.name}' has no installments.",
                )
            total_percentage = sum((i.allocation_percentage for i in installments), ZERO)
            if total_percentage != Decimal("100"):
                return CustomResponse.errorResponse(
                    description=(
                        f"Installments of '{plan.name}' total {total_percentage}%. "
                        "They must total 100%."
                    ),
                )

        # ---------- plan charges ----------
        raw_charges = data.get("plan_charges") or {}
        if not isinstance(raw_charges, dict):
            return CustomResponse.errorResponse(description="plan_charges must be an object.")

        charges = {}
        for raw_id, raw_charge in raw_charges.items():
            plan_uuid = parse_uuid(raw_id)
            if plan_uuid not in plans:
                return CustomResponse.errorResponse(
                    description=f"plan_charges: {raw_id} is not in collection_plan_ids.",
                )
            charge, error = _money(raw_charge, f"Plan charge for '{plans[plan_uuid].name}'", allow_zero=True)
            if error:
                return CustomResponse.errorResponse(description=error)
            charges[plan_uuid] = charge

        try:
            with transaction.atomic():
                existing = {
                    mapping.collection_plan_id: mapping
                    for mapping in FeeTemplateCollectionPlan.objects
                    .select_for_update()
                    .filter(fee_template=fee_template, collection_plan_id__in=plan_ids)
                }

                added, charge_updated = [], []

                for plan_id in plan_ids:
                    mapping = existing.get(plan_id)

                    if mapping is None:
                        FeeTemplateCollectionPlan.objects.create(
                            fee_template=fee_template,
                            collection_plan=plans[plan_id],
                            plan_charge=charges.get(plan_id, ZERO),
                        )
                        added.append(str(plan_id))
                        continue

                    if plan_id not in charges or mapping.plan_charge == charges[plan_id]:
                        continue

                    if StudentFee.objects.filter(
                        fee_template=fee_template,
                        installment__collection_plan_id=plan_id,
                        is_deleted=False,
                    ).exists():
                        transaction.set_rollback(True)
                        return CustomResponse.errorResponse(
                            description=(
                                f"Fees are already generated on '{plans[plan_id].name}' for this "
                                "template, so its plan charge can't be changed."
                            ),
                        )

                    mapping.plan_charge = charges[plan_id]
                    mapping.save(update_fields=["plan_charge", "updated_at"])
                    charge_updated.append(str(plan_id))

        except IntegrityError:
            return CustomResponse.errorResponse(
                description="A collection plan was added at the same time. Please try again.",
            )
        except Exception as e:
            application_logger.exception(
                "fee_collection_plans_add_to_template_failed",
                school_id=str(school.id),
                fee_template_id=str(fee_template.id),
                error=str(e),
            )
            return CustomResponse.errorResponse(
                description="Failed to add collection plans to fee template.",
            )

        application_logger.info(
            "fee_collection_plans_added_to_template",
            school_id=str(school.id),
            fee_template_id=str(fee_template.id),
            added=added,
            charge_updated=charge_updated,
            user_id=str(request.user.id),
        )

        # ---------- response: all plans on this template ----------
        template_total = (
            FeeTemplateItem.objects.filter(fee_template=fee_template)
            .aggregate(total=Sum("amount"))["total"]
            or ZERO
        )

        mappings = (
            FeeTemplateCollectionPlan.objects
            .filter(fee_template=fee_template)
            .select_related("collection_plan")
            .order_by("collection_plan__name")
        )

        return CustomResponse.successResponse(
            description="Collection plans added to fee template successfully.",
            data={
                "fee_template": {
                    "id": str(fee_template.id),
                    "name": fee_template.name,
                    "grade": fee_template.grade.name,
                    "academic_year": fee_template.academic_year.name,
                    "template_total": template_total,
                },
                "collection_plans": [
                    {
                        "id": str(mapping.collection_plan_id),
                        "name": mapping.collection_plan.name,
                        "plan_type": mapping.collection_plan.plan_type,
                        "plan_type_display": mapping.collection_plan.get_plan_type_display(),
                        "is_active": mapping.collection_plan.is_active,
                        "plan_charge": mapping.plan_charge,
                        "plan_total": template_total + mapping.plan_charge,
                    }
                    for mapping in mappings
                ],
            },
        )

class CreateFeeInstallmentAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_installment.create"

    def post(self, request):

        school = request.school

        collection_plan = FeeCollectionPlan.objects.select_related(
            "fee_template",
        ).filter(
            id=request.data.get("collection_plan_id"),
            fee_template__school=school,
        ).first()

        if collection_plan is None:

            return CustomResponse.errorResponse(
                description="Collection plan not found.",
            )

        name = str(
            request.data.get(
                "name",
                "",
            )
        ).strip()

        if not name:

            return CustomResponse.errorResponse(
                description="Installment name is required.",
            )

        if FeeInstallment.objects.filter(
            collection_plan=collection_plan,
            name=name,
        ).exists():

            return CustomResponse.errorResponse(
                description="Installment already exists.",
            )

        installment = FeeInstallment.objects.create(

            collection_plan=collection_plan,

            name=name,

            due_date=request.data.get(
                "due_date",
            ),

            order=request.data.get(
                "order",
                1,
            ),

        )

        return CustomResponse.successResponse(

            description="Fee installment created successfully.",

            data={
                "id": str(installment.id),
            },

        )

class FeeInstallmentListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_installment.view"

    def get(self, request):

        school = request.school

        queryset = FeeInstallment.objects.select_related(
            "collection_plan",
            "collection_plan__fee_template",
        ).filter(
            collection_plan__fee_template__school=school,
        )

        collection_plan_id = request.GET.get(
            "collection_plan_id",
        )

        if collection_plan_id:

            queryset = queryset.filter(
                collection_plan_id=collection_plan_id,
            )

        paginator = CustomPageNumberPagination()

        page = paginator.paginate_queryset(
            queryset.order_by(
                "order",
            ),
            request,
        )

        data = []

        for obj in page:

            data.append({

                "id": str(obj.id),

                "name": obj.name,

                "due_date": obj.due_date,

                "order": obj.order,

                "collection_plan": {

                    "id": str(obj.collection_plan.id),

                    "plan_type": obj.collection_plan.plan_type,

                },

            })

        return CustomResponse.successResponse(
            data=data,
            total=queryset.count(),
        )

class FeeInstallmentDetailAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_installment.view"

    def get(
        self,
        request,
        installment_id,
    ):

        school = request.school

        installment = FeeInstallment.objects.select_related(
            "collection_plan",
            "collection_plan__fee_template",
        ).filter(
            id=installment_id,
            collection_plan__fee_template__school=school,
        ).first()

        if installment is None:

            return CustomResponse.errorResponse(
                description="Fee installment not found.",
            )

        return CustomResponse.successResponse(

            data={

                "id": str(installment.id),

                "name": installment.name,

                "due_date": installment.due_date,

                "order": installment.order,

                "collection_plan": {

                    "id": str(installment.collection_plan.id),

                    "plan_type": installment.collection_plan.plan_type,

                },

            },

        )

class UpdateFeeInstallmentAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_installment.update"

    def put(
        self,
        request,
        installment_id,
    ):

        school = request.school

        installment = FeeInstallment.objects.select_related(
            "collection_plan",
            "collection_plan__fee_template",
        ).filter(
            id=installment_id,
            collection_plan__fee_template__school=school,
        ).first()

        if installment is None:

            return CustomResponse.errorResponse(
                description="Fee installment not found.",
            )

        name = request.data.get(
            "name",
            installment.name,
        ).strip()

        if FeeInstallment.objects.filter(
            collection_plan=installment.collection_plan,
            name=name,
        ).exclude(
            id=installment.id,
        ).exists():

            return CustomResponse.errorResponse(
                description="Installment already exists.",
            )

        installment.name = name

        installment.due_date = request.data.get(
            "due_date",
            installment.due_date,
        )

        installment.order = request.data.get(
            "order",
            installment.order,
        )

        installment.save()

        return CustomResponse.successResponse(
            description="Fee installment updated successfully.",
        )

class CreateFeeInstallmentItemAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "fee_installment_item.create"

    def post(self, request):
        school = request.school
        data = request.data

        if not school:
            return CustomResponse.errorResponse(description="School is required.")

        installment_uuid = parse_uuid(data.get("installment_id"))
        template_item_uuid = parse_uuid(data.get("fee_template_item_id"))

        if installment_uuid is None:
            return CustomResponse.errorResponse(description="Valid installment_id is required.")
        if template_item_uuid is None:
            return CustomResponse.errorResponse(description="Valid fee_template_item_id is required.")

        installment = (
            FeeInstallment.objects
            .select_related("collection_plan")
            .filter(id=installment_uuid, collection_plan__school=school)
            .first()
        )
        if installment is None:
            return CustomResponse.errorResponse(description="Installment not found.")

        fee_template_item = (
            FeeTemplateItem.objects
            .select_related("fee_template", "fee_type")
            .filter(id=template_item_uuid, fee_template__school=school)
            .first()
        )
        if fee_template_item is None:
            return CustomResponse.errorResponse(description="Fee template item not found.")

        mapping = FeeTemplateCollectionPlan.objects.filter(
            fee_template_id=fee_template_item.fee_template_id,
            collection_plan_id=installment.collection_plan_id,
        ).first()
        if mapping is None:
            return CustomResponse.errorResponse(
                description=(
                    f"Collection plan '{installment.collection_plan.name}' is not added to "
                    f"fee template '{fee_template_item.fee_template.name}'."
                ),
            )

        amount, error = _money(data.get("amount"), "Amount")
        if error:
            return CustomResponse.errorResponse(description=error)

        # cap: this fee type's total over the plan's installments
        template_total = (
            FeeTemplateItem.objects.filter(fee_template_id=fee_template_item.fee_template_id)
            .aggregate(total=Sum("amount"))["total"]
            or ZERO
        )
        charge_share = (
            (mapping.plan_charge * fee_template_item.amount / template_total).quantize(Decimal("0.01"))
            if template_total else ZERO
        )
        item_limit = fee_template_item.amount + charge_share

        try:
            with transaction.atomic():
                # lock this fee type's items in the plan so two requests can't both pass the cap
                plan_items = list(
                    FeeInstallmentItem.objects
                    .select_for_update()
                    .filter(
                        fee_template_item=fee_template_item,
                        installment__collection_plan_id=installment.collection_plan_id,
                    )
                )

                if any(item.installment_id == installment.id for item in plan_items):
                    return CustomResponse.errorResponse(
                        description="Fee installment item already exists.",
                    )

                already_allocated = sum((item.amount for item in plan_items), ZERO)
                if already_allocated + amount > item_limit:
                    return CustomResponse.errorResponse(
                        description=(
                            f"'{fee_template_item.fee_type.name}' can be at most {item_limit} across "
                            f"'{installment.collection_plan.name}'. Already allocated "
                            f"{already_allocated}, remaining {item_limit - already_allocated}."
                        ),
                    )

                item = FeeInstallmentItem.objects.create(
                    installment=installment,
                    fee_template_item=fee_template_item,
                    amount=amount,
                )

        except IntegrityError:
            return CustomResponse.errorResponse(description="Fee installment item already exists.")
        except Exception as e:
            application_logger.exception(
                "fee_installment_item_create_failed",
                school_id=str(school.id),
                installment_id=str(installment.id),
                fee_template_item_id=str(fee_template_item.id),
                error=str(e),
            )
            return CustomResponse.errorResponse(description="Failed to create fee installment item.")

        application_logger.info(
            "fee_installment_item_created",
            school_id=str(school.id),
            installment_item_id=str(item.id),
            installment_id=str(installment.id),
            fee_template_item_id=str(fee_template_item.id),
            amount=str(amount),
            user_id=str(request.user.id),
        )

        return CustomResponse.successResponse(
            description="Fee installment item created successfully.",
            data={
                "id": str(item.id),
                "installment_id": str(installment.id),
                "installment_name": installment.name,
                "collection_plan_id": str(installment.collection_plan_id),
                "collection_plan_name": installment.collection_plan.name,
                "fee_template_id": str(fee_template_item.fee_template_id),
                "fee_template_item_id": str(fee_template_item.id),
                "fee_type": fee_template_item.fee_type.name,
                "amount": item.amount,
                "allocated_for_fee_type": already_allocated + amount,
                "limit_for_fee_type": item_limit,
            },
        )


class FeeInstallmentItemListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_installment_item.view"

    def get(self, request):

        school = request.school

        queryset = FeeInstallmentItem.objects.select_related(
            "installment",
            "fee_template_item",
            "fee_template_item__fee_type",
            "fee_template_item__fee_template",
        ).filter(
            installment__collection_plan__fee_template__school=school,
        )

        installment_id = request.GET.get(
            "installment_id",
        )

        if installment_id:

            queryset = queryset.filter(
                installment_id=installment_id,
            )

        paginator = CustomPageNumberPagination()

        page = paginator.paginate_queryset(
            queryset.order_by(
                "fee_template_item__fee_type__name",
            ),
            request,
        )

        data = []

        for obj in page:

            data.append({

                "id": str(obj.id),

                "installment": {

                    "id": str(obj.installment.id),

                    "name": obj.installment.name,

                },

                "fee_template_item": {

                    "id": str(obj.fee_template_item.id),

                    "fee_type": obj.fee_template_item.fee_type.name,

                },

                "amount": obj.amount,

            })

        return CustomResponse.successResponse(
            data=data,
            total=queryset.count(),
        )
class FeeInstallmentItemDetailAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_installment_item.view"

    def get(
        self,
        request,
        installment_item_id,
    ):

        school = request.school

        item = FeeInstallmentItem.objects.select_related(
            "installment",
            "fee_template_item",
            "fee_template_item__fee_type",
        ).filter(
            id=installment_item_id,
            installment__collection_plan__fee_template__school=school,
        ).first()

        if item is None:

            return CustomResponse.errorResponse(
                description="Fee installment item not found.",
            )

        return CustomResponse.successResponse(

            data={

                "id": str(item.id),

                "installment": {

                    "id": str(item.installment.id),

                    "name": item.installment.name,

                },

                "fee_template_item": {

                    "id": str(item.fee_template_item.id),

                    "fee_type": item.fee_template_item.fee_type.name,

                },

                "amount": item.amount,

            },

        )


class UpdateFeeInstallmentItemAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_installment_item.update"

    def put(self,request,installment_item_id,):
        try:

            school = request.school

            item = FeeInstallmentItem.objects.select_related(
                "installment",
                "installment__collection_plan",
                "installment__collection_plan__fee_template",
            ).filter(
                id=installment_item_id,
                installment__collection_plan__fee_template__school=school,
            ).first()

            if item is None:

                return CustomResponse.errorResponse(
                    description="Fee installment item not found.",
                )

            item.amount = request.data.get(
                "amount",
                item.amount,
            )

            item.save()

            return CustomResponse.successResponse(
                description="Fee installment item updated successfully.",
            )
        except Exception as e:
            return CustomResponse.errorResponse(description="Fee installment item update failed.",)

class CreateLateFeeRuleAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "late_fee_rule.create"

    def post(self, request):

        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required.",
            )

        # ---------------------------------------------------------
        # 1. Validate Rule Type
        # ---------------------------------------------------------

        rule_type = request.data.get(
            "rule_type",
        )

        if rule_type not in LateFeeRule.RuleType.values:
            return CustomResponse.errorResponse(
                description="Invalid rule type.",
            )

        # ---------------------------------------------------------
        # 2. Validate Days
        # ---------------------------------------------------------

        from_day = request.data.get(
            "from_day",
        )

        to_day = request.data.get(
            "to_day",
        )

        if from_day is None or to_day is None:
            return CustomResponse.errorResponse(
                description="from_day and to_day are required.",
            )

        try:
            from_day = int(from_day)
            to_day = int(to_day)
        except (TypeError, ValueError):
            return CustomResponse.errorResponse(
                description="from_day and to_day must be integers.",
            )

        if from_day < 0 or to_day < 0:
            return CustomResponse.errorResponse(
                description="from_day and to_day cannot be negative.",
            )

        if from_day > to_day:
            return CustomResponse.errorResponse(
                description=(
                    "from_day should be less than or equal to to_day."
                ),
            )

        # ---------------------------------------------------------
        # 3. Check Overlapping Rule
        # ---------------------------------------------------------

        overlap = LateFeeRule.objects.filter(
            school=school,
            from_day__lte=to_day,
            to_day__gte=from_day,
        ).exists()

        if overlap:
            return CustomResponse.errorResponse(
                description=(
                    "Late fee range overlaps existing rule."
                ),
            )

        # ---------------------------------------------------------
        # 4. Validate Value
        # ---------------------------------------------------------

        value = request.data.get(
            "value",
        )

        if value is None:
            return CustomResponse.errorResponse(
                description="Value is required.",
            )

        try:
            value = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return CustomResponse.errorResponse(
                description="Invalid late fee value.",
            )

        if value < 0:
            return CustomResponse.errorResponse(
                description="Late fee value cannot be negative.",
            )

        # Percentage validation
        if (
            rule_type == LateFeeRule.RuleType.PERCENTAGE
            and value > 100
        ):
            return CustomResponse.errorResponse(
                description=(
                    "Percentage value cannot be greater than 100."
                ),
            )

        # ---------------------------------------------------------
        # 5. Active / Enabled
        # ---------------------------------------------------------

        is_active = request.data.get(
            "is_active",
            True,
        )

        is_enabled = request.data.get(
            "is_enabled",
            True,
        )

        if not isinstance(is_active, bool):
            return CustomResponse.errorResponse(
                description="Invalid active status.",
            )

        if not isinstance(is_enabled, bool):
            return CustomResponse.errorResponse(
                description="Invalid enabled status.",
            )

        # ---------------------------------------------------------
        # 6. Create Rule
        # ---------------------------------------------------------

        late_fee_rule = LateFeeRule.objects.create(
            school=school,
            from_day=from_day,
            to_day=to_day,
            rule_type=rule_type,
            value=value,
            description=request.data.get(
                "description",
            ),
            is_active=is_active,
            is_enabled=is_enabled,
        )

        return CustomResponse.successResponse(
            description="Late fee rule created successfully.",
            data={
                "id": str(
                    late_fee_rule.id
                ),
            },
        )


class LateFeeRuleListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "late_fee_rule.view"

    def get(self, request):
        school = request.school

        application_logger.info(
            "Late fee rule list requested",
            extra={
                "school_id": str(school.id) if school else None,
                "user_id": str(request.user.id),
            },
        )

        if not school:
            return CustomResponse.errorResponse(
                description="School is required.",
            )

        application_logger.info(
            "Before late fee queryset",
            extra={
                "school_id": str(school.id),
            },
        )

        queryset = LateFeeRule.objects.filter(
            school=school,
        )

        application_logger.info(
            "After late fee queryset",
            extra={
                "school_id": str(school.id),
            },
        )

        total = queryset.count()

        application_logger.info(
            "Late fee rule count completed",
            extra={
                "school_id": str(school.id),
                "total": total,
            },
        )

        paginator = CustomPageNumberPagination()

        application_logger.info(
            "Before late fee pagination",
            extra={
                "school_id": str(school.id),
            },
        )

        page = paginator.paginate_queryset(
            queryset.order_by("from_day"),
            request,
        )

        application_logger.info(
            "After late fee pagination",
            extra={
                "school_id": str(school.id),
            },
        )

        data = [
            {
                "id": str(obj.id),
                "from_day": obj.from_day,
                "to_day": obj.to_day,
                "rule_type": obj.rule_type,
                "rule_type_display": obj.get_rule_type_display(),
                "value": obj.value,
                "description": obj.description,
                "is_active": obj.is_active,
                "is_enabled": obj.is_enabled,
            }
            for obj in page
        ]

        application_logger.info(
            "Late fee rule list completed",
            extra={
                "school_id": str(school.id),
                "user_id": str(request.user.id),
                "total": total,
            },
        )

        return CustomResponse.successResponse(
            data=data,
            total=total,
        )

class LateFeeRuleDetailAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "late_fee_rule.view"

    def get(
        self,
        request,
        late_fee_rule_id,
    ):

        school = request.school

        rule = LateFeeRule.objects.select_related(
            "collection_plan",
            "collection_plan__fee_template",
        ).filter(
            id=late_fee_rule_id,
            collection_plan__fee_template__school=school,
        ).first()

        if rule is None:

            return CustomResponse.errorResponse(
                description="Late fee rule not found.",
            )

        return CustomResponse.successResponse(

            data={

                "id": str(rule.id),

                "collection_plan": {

                    "id": str(rule.collection_plan.id),

                    "plan_type": rule.collection_plan.plan_type,

                },

                "from_day": rule.from_day,

                "to_day": rule.to_day,

                "rule_type": rule.rule_type,

                "value": rule.value,

            },

        )

class UpdateLateFeeRuleAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "late_fee_rule.update"

    def put(
        self,
        request,
        late_fee_rule_id,
    ):

        school = request.school

        application_logger.info(
            "Late fee rule update requested",
            extra={
                "school_id": str(school.id) if school else None,
                "user_id": str(request.user.id),
                "late_fee_rule_id": str(late_fee_rule_id),
            },
        )

        if not school:
            application_logger.warning(
                "Late fee rule update failed: school not found",
                extra={
                    "user_id": str(request.user.id),
                    "late_fee_rule_id": str(late_fee_rule_id),
                },
            )

            return CustomResponse.errorResponse(
                description="School is required.",
            )

        rule = LateFeeRule.objects.filter(
            id=late_fee_rule_id,
            school=school,
        ).first()

        if rule is None:

            application_logger.warning(
                "Late fee rule not found",
                extra={
                    "school_id": str(school.id),
                    "user_id": str(request.user.id),
                    "late_fee_rule_id": str(late_fee_rule_id),
                },
            )

            return CustomResponse.errorResponse(
                description="Late fee rule not found.",
            )

        from_day = request.data.get(
            "from_day",
            rule.from_day,
        )

        to_day = request.data.get(
            "to_day",
            rule.to_day,
        )

        try:
            from_day = int(from_day)
            to_day = int(to_day)
        except (TypeError, ValueError):

            application_logger.warning(
                "Late fee rule update failed: invalid day range",
                extra={
                    "school_id": str(school.id),
                    "user_id": str(request.user.id),
                    "late_fee_rule_id": str(rule.id),
                },
            )

            return CustomResponse.errorResponse(
                description="from_day and to_day must be valid integers.",
            )

        if from_day < 0 or to_day < 0:
            return CustomResponse.errorResponse(
                description="from_day and to_day cannot be negative.",
            )

        if from_day > to_day:

            application_logger.warning(
                "Late fee rule update failed: invalid day range",
                extra={
                    "school_id": str(school.id),
                    "user_id": str(request.user.id),
                    "late_fee_rule_id": str(rule.id),
                    "from_day": from_day,
                    "to_day": to_day,
                },
            )

            return CustomResponse.errorResponse(
                description="from_day should be less than or equal to to_day.",
            )

        overlap = LateFeeRule.objects.filter(
            school=school,
            from_day__lte=to_day,
            to_day__gte=from_day,
        ).exclude(
            id=rule.id,
        ).exists()

        if overlap:

            application_logger.warning(
                "Late fee rule update failed: overlapping range",
                extra={
                    "school_id": str(school.id),
                    "user_id": str(request.user.id),
                    "late_fee_rule_id": str(rule.id),
                    "from_day": from_day,
                    "to_day": to_day,
                },
            )

            return CustomResponse.errorResponse(
                description="Late fee range overlaps existing rule.",
            )

        rule_type = request.data.get(
            "rule_type",
            rule.rule_type,
        )

        if rule_type not in LateFeeRule.RuleType.values:

            application_logger.warning(
                "Late fee rule update failed: invalid rule type",
                extra={
                    "school_id": str(school.id),
                    "user_id": str(request.user.id),
                    "late_fee_rule_id": str(rule.id),
                    "rule_type": rule_type,
                },
            )

            return CustomResponse.errorResponse(
                description="Invalid rule type.",
            )

        value = request.data.get(
            "value",
            rule.value,
        )

        try:
            value = Decimal(str(value))
        except (TypeError, ValueError, InvalidOperation):

            return CustomResponse.errorResponse(
                description="Value must be a valid number.",
            )

        if value < 0:
            return CustomResponse.errorResponse(
                description="Value cannot be negative.",
            )

        if (
            rule_type == LateFeeRule.RuleType.PERCENTAGE
            and value > 100
        ):
            return CustomResponse.errorResponse(
                description="Percentage value cannot exceed 100.",
            )

        description = request.data.get(
            "description",
            rule.description,
        )

        is_active = request.data.get(
            "is_active",
            rule.is_active,
        )

        is_enabled = request.data.get(
            "is_enabled",
            rule.is_enabled,
        )

        if not isinstance(is_active, bool):
            return CustomResponse.errorResponse(
                description="is_active must be a boolean.",
            )

        if not isinstance(is_enabled, bool):
            return CustomResponse.errorResponse(
                description="is_enabled must be a boolean.",
            )

        rule.from_day = from_day
        rule.to_day = to_day
        rule.rule_type = rule_type
        rule.value = value
        rule.description = description
        rule.is_active = is_active
        rule.is_enabled = is_enabled

        rule.save()

        application_logger.info(
            "Late fee rule updated successfully",
            extra={
                "school_id": str(school.id),
                "user_id": str(request.user.id),
                "late_fee_rule_id": str(rule.id),
                "from_day": from_day,
                "to_day": to_day,
                "rule_type": rule_type,
            },
        )

        return CustomResponse.successResponse(
            description="Late fee rule updated successfully.",
        )


class CreateFeeConcessionAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_concession.create"

    def post(self, request):

        school = request.school

        name = str(
            request.data.get(
                "name",
                "",
            )
        ).strip()

        if not name:

            return CustomResponse.errorResponse(
                description="Concession name is required.",
            )

        if FeeConcession.objects.filter(
            school=school,
            name=name,
        ).exists():

            return CustomResponse.errorResponse(
                description="Fee concession already exists.",
            )

        concession_type = request.data.get(
            "concession_type",
        )

        if concession_type not in FeeConcession.Type.values:

            return CustomResponse.errorResponse(
                description="Invalid concession type.",
            )

        value = request.data.get(
            "value",
        )

        if value in [None, ""]:

            return CustomResponse.errorResponse(
                description="Value is required.",
            )

        concession = FeeConcession.objects.create(

            school=school,

            name=name,

            concession_type=concession_type,

            value=value,

        )

        return CustomResponse.successResponse(

            description="Fee concession created successfully.",

            data={
                "id": str(concession.id),
            },

        )

class FeeConcessionListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_concession.view"

    def get(self, request):

        school = request.school

        queryset = FeeConcession.objects.filter(
            school=school,
        ).order_by(
            "name",
        )

        search = request.GET.get(
            "search",
        )

        if search:

            queryset = queryset.filter(
                name__icontains=search,
            )

        paginator = CustomPageNumberPagination()

        page = paginator.paginate_queryset(
            queryset,
            request,
        )

        data = []

        for obj in page:

            data.append({

                "id": str(obj.id),

                "name": obj.name,

                "concession_type": obj.concession_type,

                "value": obj.value,

            })

        return CustomResponse.successResponse(

            data=data,

            total=queryset.count(),

        )

class UpdateFeeConcessionAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_concession.update"

    def put(
        self,
        request,
        concession_id,
    ):

        school = request.school

        concession = FeeConcession.objects.filter(
            id=concession_id,
            school=school,
        ).first()

        if concession is None:

            return CustomResponse.errorResponse(
                description="Fee concession not found.",
            )

        name = request.data.get(
            "name",
            concession.name,
        ).strip()

        if FeeConcession.objects.filter(
            school=school,
            name=name,
        ).exclude(
            id=concession.id,
        ).exists():

            return CustomResponse.errorResponse(
                description="Fee concession already exists.",
            )

        concession_type = request.data.get(
            "concession_type",
            concession.concession_type,
        )

        if concession_type not in FeeConcession.Type.values:

            return CustomResponse.errorResponse(
                description="Invalid concession type.",
            )

        concession.name = name

        concession.concession_type = concession_type

        concession.value = request.data.get(
            "value",
            concession.value,
        )

        concession.save()

        return CustomResponse.successResponse(
            description="Fee concession updated successfully.",
        )

class AssignmentError(Exception):
    pass


def _decimal(value, label):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise AssignmentError(f"{label} must be a number.")
    if not number.is_finite() or number <= 0:
        raise AssignmentError(f"{label} must be greater than 0.")
    return number.quantize(Decimal("0.01"))


def apply_assignment_options(assignment, data, school):
    """Only keys present in data are changed."""
    fee_template = assignment.fee_template

    # ---------- collection plan ----------
    if "collection_plan_id" in data:
        plan = None
        if data.get("collection_plan_id"):
            plan_uuid = parse_uuid(data.get("collection_plan_id"))
            if plan_uuid is None:
                raise AssignmentError("Invalid collection_plan_id.")
            plan = FeeCollectionPlan.objects.filter(id=plan_uuid, school=school).first()
            if plan is None:
                raise AssignmentError("Collection plan not found.")
            try:
                get_template_plan(fee_template, plan)
            except ValueError as exc:
                raise AssignmentError(str(exc))

        if plan != assignment.collection_plan:
            StudentFeeInstallmentExtra.all_objects.filter(assignment=assignment).delete()
        assignment.collection_plan = plan

    # ---------- concession ----------
    if data.get("concession_id") and data.get("custom_concession"):
        raise AssignmentError("Send either concession_id or custom_concession, not both.")

    if "concession_id" in data:
        if data.get("concession_id"):
            concession_uuid = parse_uuid(data.get("concession_id"))
            concession = FeeConcession.objects.filter(id=concession_uuid, school=school).first() if concession_uuid else None
            if concession is None:
                raise AssignmentError("Concession not found.")
            assignment.concession = concession
            assignment.custom_concession_type = None
            assignment.custom_concession_value = None
            assignment.concession_reason = None
        else:
            assignment.concession = None

    if "custom_concession" in data:
        custom = data.get("custom_concession")
        if not custom:
            assignment.custom_concession_type = None
            assignment.custom_concession_value = None
            assignment.concession_reason = None
        else:
            if not isinstance(custom, dict):
                raise AssignmentError("custom_concession must be an object.")

            kind = custom.get("type")
            if kind not in StudentFeeAssignment.CustomConcessionType.values:
                raise AssignmentError("custom_concession.type must be FLAT or PERCENTAGE.")

            value = _decimal(custom.get("value"), "custom_concession.value")
            if kind == "PERCENTAGE" and value > 100:
                raise AssignmentError("Percentage concession can't be more than 100.")

            reason = str(custom.get("reason") or "").strip()
            if not reason:
                raise AssignmentError("custom_concession.reason is required.")

            assignment.concession = None
            assignment.custom_concession_type = kind
            assignment.custom_concession_value = value
            assignment.concession_reason = reason[:255]

    assignment.save()

    # ---------- installment extras (full list each time) ----------
    if "installment_extras" in data:
        extras = data.get("installment_extras") or []
        if not isinstance(extras, list):
            raise AssignmentError("installment_extras must be a list.")
        if extras and not assignment.collection_plan:
            raise AssignmentError("Choose a collection plan before adding installment extras.")

        plan_installments = (
            {i.id: i for i in assignment.collection_plan.installments.all()}
            if assignment.collection_plan else {}
        )

        rows, seen = [], set()
        for index, extra in enumerate(extras, start=1):
            if not isinstance(extra, dict):
                raise AssignmentError(f"Extra {index}: invalid data.")

            installment = plan_installments.get(parse_uuid(extra.get("installment_id")))
            if installment is None:
                raise AssignmentError(f"Extra {index}: installment not found in the selected plan.")
            if installment.id in seen:
                raise AssignmentError(f"Extra {index}: same installment sent twice.")
            seen.add(installment.id)

            amount = _decimal(extra.get("amount"), f"Extra {index}: amount")

            reason = str(extra.get("reason") or "").strip()
            if not reason:
                raise AssignmentError(f"Extra {index}: reason is required.")

            rows.append(StudentFeeInstallmentExtra(
                assignment=assignment,
                installment=installment,
                amount=amount,
                reason=reason[:255],
            ))

        StudentFeeInstallmentExtra.all_objects.filter(assignment=assignment).delete()
        StudentFeeInstallmentExtra.objects.bulk_create(rows)


def assignment_data(assignment):
    plan = assignment.collection_plan
    template_total = sum(
        (item.amount for item in FeeTemplateItem.objects.filter(fee_template=assignment.fee_template)),
        Decimal("0.00"),
    )

    plan_data = None
    if plan:
        mapping = FeeTemplateCollectionPlan.objects.filter(
            fee_template=assignment.fee_template, collection_plan=plan,
        ).first()
        plan_charge = mapping.plan_charge if mapping else Decimal("0.00")
        plan_total = template_total + plan_charge
        extras = {e.installment_id: e for e in assignment.installment_extras.all()}
        installments = list(plan.installments.order_by("order", "due_date"))
        amounts = _split(plan_total, [i.allocation_percentage for i in installments])

        plan_data = {
            "id": str(plan.id),
            "name": plan.name,
            "plan_type": plan.plan_type,
            "template_total": template_total,
            "plan_charge": plan_charge,
            "plan_total": plan_total,
            "installments": [
                {
                    "id": str(i.id),
                    "name": i.name,
                    "order": i.order,
                    "due_date": i.due_date,
                    "allocation_percentage": i.allocation_percentage,
                    "amount": amount,
                    "extra_amount": extras[i.id].amount if i.id in extras else Decimal("0.00"),
                    "extra_reason": extras[i.id].reason if i.id in extras else None,
                    "student_amount": amount + (extras[i.id].amount if i.id in extras else Decimal("0.00")),
                }
                for i, amount in zip(installments, amounts)
            ],
        }

    return {
        "id": str(assignment.id),
        "student_id": str(assignment.student_id),
        "fee_template_id": str(assignment.fee_template_id),
        "collection_plan": plan_data,
        "concession": (
            {
                "id": str(assignment.concession_id),
                "name": assignment.concession.name,
                "type": assignment.concession.concession_type,
                "value": assignment.concession.value,
            }
            if assignment.concession_id else None
        ),
        "custom_concession": (
            {
                "type": assignment.custom_concession_type,
                "value": assignment.custom_concession_value,
                "reason": assignment.concession_reason,
            }
            if assignment.custom_concession_type else None
        ),
    }
class CreateStudentFeeAssignmentAPIView(APIView):
    """
    POST backoffice/student-fee-assignments/create
    {
      "student_id": "...", "fee_template_id": "...",
      "collection_plan_id": "...",                         optional
      "concession_id": "...",                              optional
      "custom_concession": {"type": "FLAT", "value": 3700, "reason": "Single parent"},   optional
      "installment_extras": [{"installment_id": "...", "amount": 1500, "reason": "Excursion"}]   optional
    }
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_fee_assignment.create"

    def post(self, request):
        school = request.school
        data = request.data

        if school is None:
            return CustomResponse.errorResponse(description="School is required.")

        student_uuid = parse_uuid(data.get("student_id"))
        template_uuid = parse_uuid(data.get("fee_template_id"))
        if student_uuid is None or template_uuid is None:
            return CustomResponse.errorResponse(description="Valid student_id and fee_template_id are required.")

        student = Student.objects.filter(id=student_uuid, school=school).first()
        if student is None:
            return CustomResponse.errorResponse(description="Student not found.")

        fee_template = FeeTemplate.objects.filter(id=template_uuid, school=school).first()
        if fee_template is None:
            return CustomResponse.errorResponse(description="Fee template not found.")

        if student.grade_id != fee_template.grade_id:
            return CustomResponse.errorResponse(description="This fee template is for another grade.")

        if StudentFeeAssignment.objects.filter(student=student, fee_template=fee_template).exists():
            return CustomResponse.errorResponse(
                description="Fee template already assigned. Use the update API to change it.",
            )

        try:
            with transaction.atomic():
                assignment = StudentFeeAssignment.objects.create(
                    student=student,
                    fee_template=fee_template,
                    assigned_by=request.user,
                )
                apply_assignment_options(assignment, data, school)

        except AssignmentError as exc:
            return CustomResponse.errorResponse(description=str(exc))

        except Exception as e:
            application_logger.exception(
                "student_fee_assignment_create_failed",
                school_id=str(school.id),
                student_id=str(student.id),
                fee_template_id=str(fee_template.id),
                error=str(e),
            )
            return CustomResponse.errorResponse(description="Failed to assign fee template.")

        application_logger.info(
            "student_fee_assignment_created",
            school_id=str(school.id),
            assignment_id=str(assignment.id),
            student_id=str(student.id),
            collection_plan_id=str(assignment.collection_plan_id) if assignment.collection_plan_id else None,
            custom_concession=bool(assignment.custom_concession_type),
            assigned_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            description="Fee template assigned successfully.",
            data=assignment_data(assignment),
        )



class UpdateStudentFeeAssignmentAPIView(APIView):
    """
    PUT backoffice/student-fee-assignments/<assignment_id>
    Send only what changes:
      "collection_plan_id": "..." | null       (changing plan removes old extras)
      "concession_id": "..." | null
      "custom_concession": {...} | null
      "installment_extras": [...]              (full list; [] removes all)
    Fees already generated + nothing paid -> regenerated.
    Any payment -> refused.
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_fee_assignment.update"

    EDITABLE = {"collection_plan_id", "concession_id", "custom_concession", "installment_extras"}

    def put(self, request, assignment_id):
        school = request.school
        data = request.data

        if school is None:
            return CustomResponse.errorResponse(description="School is required.")
        if not data:
            return CustomResponse.errorResponse(description="Nothing to update.")

        invalid = set(data.keys()) - self.EDITABLE
        if invalid:
            return CustomResponse.errorResponse(
                description=f"Fields cannot be updated: {', '.join(sorted(invalid))}.",
            )

        try:
            with transaction.atomic():
                assignment = (
                    StudentFeeAssignment.objects
                    .select_for_update(of=("self",))           # joins nullable FKs
                    .select_related("student", "fee_template", "collection_plan", "concession")
                    .filter(id=assignment_id, student__school=school)
                    .first()
                )
                if assignment is None:
                    return CustomResponse.errorResponse(description="Fee assignment not found.")

                apply_assignment_options(assignment, data, school)

                try:
                    regenerated = regenerate_student_fees(assignment)
                except ValueError as exc:
                    raise AssignmentError(str(exc))

        except AssignmentError as exc:
            return CustomResponse.errorResponse(description=str(exc))

        except Exception as e:
            application_logger.exception(
                "student_fee_assignment_update_failed",
                school_id=str(school.id),
                assignment_id=str(assignment_id),
                error=str(e),
            )
            return CustomResponse.errorResponse(description="Failed to update fee assignment.")

        application_logger.info(
            "student_fee_assignment_updated",
            school_id=str(school.id),
            assignment_id=str(assignment.id),
            student_id=str(assignment.student_id),
            fields=sorted(data.keys()),
            fees_regenerated=regenerated is not None,
            updated_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            description=(
                "Fee assignment updated and fees regenerated."
                if regenerated is not None else "Fee assignment updated."
            ),
            data={**assignment_data(assignment), "fees_regenerated": regenerated is not None},
        )

class StudentFeeAssignmentListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "student_fee_assignment.view"

    def get(self, request):

        school = request.school

        queryset = StudentFeeAssignment.objects.select_related(
            "student",
            "fee_template",
        ).filter(
            student__school=school,
        )

        student_id = request.GET.get(
            "student_id",
        )

        if student_id:

            queryset = queryset.filter(
                student_id=student_id,
            )

        paginator = CustomPageNumberPagination()

        page = paginator.paginate_queryset(
            queryset,
            request,
        )

        data = []

        for obj in page:

            data.append({

                "id": str(obj.id),

                "student": {

                    "id": str(obj.student.id),

                    "name": obj.student.name,

                    "admission_number": obj.student.admission_number,

                },

                "fee_template": {

                    "id": str(obj.fee_template.id),

                    "name": obj.fee_template.name,

                },

                "assigned_date": obj.assigned_date,

            })

        return CustomResponse.successResponse(
            data=data,
            total=queryset.count(),
        )






PENDING_FEE_STATUSES = [
    StudentFee.Status.PENDING,
    StudentFee.Status.PARTIAL,
    StudentFee.Status.OVERDUE,
]


def build_installment_schedules(fees):
    """
    For the fees on this page, returns:
        {(fee_template_id, fee_type_id): {"plan": {...}, "installments": [...]}}
    using ONE query for plans and ONE for installment items.
    Templates linked to 0 or 2+ active plans get no schedule.
    """

    template_ids = {fee.fee_template_id for fee in fees if fee.fee_template_id}

    if not template_ids:
        return {}

    # template -> active plans
    plans_by_template = {}

    for mapping in FeeTemplateCollectionPlan.objects.select_related(
        "collection_plan",
    ).filter(
        fee_template_id__in=template_ids,
        collection_plan__is_active=True,
        collection_plan__is_deleted=False,
    ):
        plans_by_template.setdefault(mapping.fee_template_id, []).append(
            mapping.collection_plan
        )

    single_plan_by_template = {
        template_id: plans[0]
        for template_id, plans in plans_by_template.items()
        if len(plans) == 1
    }

    if not single_plan_by_template:
        return {}

    items = FeeInstallmentItem.objects.select_related(
        "installment",
        "fee_template_item",
    ).filter(
        installment__collection_plan_id__in=[
            plan.id for plan in single_plan_by_template.values()
        ],
        installment__is_deleted=False,
        fee_template_item__fee_template_id__in=single_plan_by_template.keys(),
        fee_template_item__is_deleted=False,
    ).order_by(
        "installment__order",
        "installment__due_date",
    )

    schedules = {}

    for item in items:

        template_id = item.fee_template_item.fee_template_id
        plan = single_plan_by_template.get(template_id)

        # only installments of THIS template's plan
        if plan is None or item.installment.collection_plan_id != plan.id:
            continue

        key = (template_id, item.fee_template_item.fee_type_id)

        schedule = schedules.setdefault(
            key,
            {
                "plan": {
                    "id": str(plan.id),
                    "name": plan.name,
                    "plan_type": plan.plan_type,
                },
                "installments": [],
            },
        )

        schedule["installments"].append(
            {
                "id": str(item.installment.id),
                "name": item.installment.name,
                "due_date": item.installment.due_date,
                "amount": item.amount,
            }
        )

    return schedules


def apply_payments_to_schedule(installments, covered_amount):
    """
    Marks each installment PAID / PARTIAL / PENDING using the running total,
    and returns (installments_with_status, next_due_date).
    """

    running_total = Decimal("0.00")
    next_due_date = None
    result = []

    for installment in installments:

        start = running_total
        running_total += installment["amount"]

        if covered_amount >= running_total:
            installment_status = "PAID"
        elif covered_amount > start:
            installment_status = "PARTIAL"
        else:
            installment_status = "PENDING"

        if installment_status != "PAID" and next_due_date is None:
            next_due_date = installment["due_date"]

        result.append({**installment, "status": installment_status})

    return result, next_due_date


class StudentFeeListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "student_fee.view"

    pagination_class = CustomPageNumberPagination

    def get(self, request):

        school = request.school
        params = request.query_params

        student_id = params.get("student_id")
        fee_status = params.get("status")
        grade_id = params.get("grade_id")
        fee_template_id = params.get("fee_template_id")
        fee_type_id = params.get("fee_type_id")
        search = (params.get("search") or "").strip()

        application_logger.info(
            "student_fee_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            student_id=student_id,
            status=fee_status,
            grade_id=grade_id,
            fee_template_id=fee_template_id,
            fee_type_id=fee_type_id,
            search=search,
        )

        try:

            if not school:
                return CustomResponse.errorResponse(
                    description="School is required.",
                )

            # -------------------------------------------------
            # Validate UUID filters (bad value -> 400, not 500)
            # -------------------------------------------------

            uuid_filters = {
                "student_id": student_id,
                "grade_id": grade_id,
                "fee_template_id": fee_template_id,
                "fee_type_id": fee_type_id,
            }

            parsed = {}

            for name, value in uuid_filters.items():
                if value:
                    parsed[name] = parse_uuid(value)
                    if parsed[name] is None:
                        return CustomResponse.errorResponse(
                            description=f"Invalid {name}.",
                        )

            if fee_status and fee_status not in StudentFee.Status.values:
                return CustomResponse.errorResponse(
                    description=(
                        "Invalid status. Allowed values: "
                        + ", ".join(StudentFee.Status.values)
                        + "."
                    ),
                )

            # -------------------------------------------------
            # Base query
            # -------------------------------------------------

            queryset = StudentFee.objects.select_related(
                "student",
                "student__section",
                "fee_template",
                "fee_template__academic_year",
                "fee_template__grade",
                "fee_type",
                "concession",
            ).prefetch_related(
                "payments",
            ).filter(
                school=school,
            )

            # -------------------------------------------------
            # Filters
            # -------------------------------------------------

            if parsed.get("student_id"):
                queryset = queryset.filter(student_id=parsed["student_id"])

            if fee_status:
                queryset = queryset.filter(status=fee_status)

            if parsed.get("grade_id"):
                queryset = queryset.filter(fee_template__grade_id=parsed["grade_id"])

            if parsed.get("fee_template_id"):
                queryset = queryset.filter(fee_template_id=parsed["fee_template_id"])

            if parsed.get("fee_type_id"):
                queryset = queryset.filter(fee_type_id=parsed["fee_type_id"])

            if search:
                queryset = queryset.filter(
                    Q(student__name__icontains=search)
                    | Q(student__admission_number__icontains=search)
                    | Q(fee_type__name__icontains=search)
                    | Q(fee_template__name__icontains=search)
                )

            queryset = queryset.order_by(
                "due_date",
                "student__name",
                "fee_type__name",
                "id",
            )

            total_count = queryset.count()

            # -------------------------------------------------
            # Totals for ALL filtered fees (not just this page)
            # e.g. ?student_id=... -> that student's total fee
            #      and total pending amount
            # -------------------------------------------------

            money = DecimalField(max_digits=12, decimal_places=2)
            zero = Value(Decimal("0.00"), output_field=money)

            balance_expression = ExpressionWrapper(
                F("total_amount")
                - F("concession_amount")
                + F("late_fee")
                - F("paid_amount"),
                output_field=money,
            )

            totals = queryset.order_by().aggregate(
                total_fee=Coalesce(Sum("total_amount"), zero),
                total_concession=Coalesce(Sum("concession_amount"), zero),
                total_late_fee=Coalesce(Sum("late_fee"), zero),
                total_paid=Coalesce(Sum("paid_amount"), zero),
                total_pending=Coalesce(
                    Sum(balance_expression, filter=Q(status__in=PENDING_FEE_STATUSES)),
                    zero,
                ),
                pending_fee_count=Count("id", filter=Q(status__in=PENDING_FEE_STATUSES)),
            )

            summary = {
                "total_fee": totals["total_fee"],
                "total_concession": totals["total_concession"],
                "total_late_fee": totals["total_late_fee"],
                "net_payable": (
                    totals["total_fee"]
                    - totals["total_concession"]
                    + totals["total_late_fee"]
                ),
                "total_paid": totals["total_paid"],
                "total_pending": totals["total_pending"],
                "pending_fee_count": totals["pending_fee_count"],
            }


            # -------------------------------------------------
            # Pagination (page past the end -> empty list)
            # -------------------------------------------------

            paginator = self.pagination_class()

            try:
                page = paginator.paginate_queryset(
                    queryset,
                    request,
                    view=self,
                )
            except NotFound:
                page = []

            page = list(page or [])

            # -------------------------------------------------
            # Installment schedules for this page (2 queries)
            # -------------------------------------------------

            schedules = build_installment_schedules(page)

            # -------------------------------------------------
            # Student-wise totals for the students on this page
            # (ALL of each student's fees in this school, 1 query)
            # -------------------------------------------------

            student_totals = {
                row["student_id"]: {
                    "total_fee": row["total_fee"],
                    "total_paid": row["total_paid"],
                    "total_pending": row["total_pending"],
                    "pending_fee_count": row["pending_fee_count"],
                }
                for row in (
                    StudentFee.objects
                    .filter(
                        school=school,
                        student_id__in={fee.student_id for fee in page},
                    )
                    .values("student_id")
                    .annotate(
                        total_fee=Coalesce(Sum("total_amount"), zero),
                        total_paid=Coalesce(Sum("paid_amount"), zero),
                        total_pending=Coalesce(
                            Sum(balance_expression, filter=Q(status__in=PENDING_FEE_STATUSES)),
                            zero,
                        ),
                        pending_fee_count=Count("id", filter=Q(status__in=PENDING_FEE_STATUSES)),
                    )
                    .order_by()
                )
            }

            # -------------------------------------------------
            # Response
            # -------------------------------------------------

            data = []

            for fee in page:

                template = fee.fee_template

                balance = (
                    fee.total_amount
                    - fee.concession_amount
                    + fee.late_fee
                    - fee.paid_amount
                )

                # Due date: saved value, else next unpaid installment
                schedule = schedules.get((fee.fee_template_id, fee.fee_type_id))
                installments = []
                next_due_date = None

                if schedule:
                    installments, next_due_date = apply_payments_to_schedule(
                        schedule["installments"],
                        fee.paid_amount + fee.concession_amount,
                    )

                due_date = fee.due_date or next_due_date

                is_overdue = bool(
                    due_date
                    and balance > 0
                    and due_date < timezone.localdate()
                )

                data.append(
                    {
                        "student": {
                            "id": str(fee.student.id),
                            "name": fee.student.name,
                            "admission_number": fee.student.admission_number,
                            "grade_name": (
                                template.grade.name
                                if template and template.grade
                                else None
                            ),
                            "section_name": (
                                fee.student.section.name
                                if fee.student.section
                                else None
                            ),
                            # this student's totals across ALL their fees
                            "total_fee": student_totals.get(fee.student_id, {}).get("total_fee", Decimal("0.00")),
                            "total_paid": student_totals.get(fee.student_id, {}).get("total_paid", Decimal("0.00")),
                            "total_pending": student_totals.get(fee.student_id, {}).get("total_pending", Decimal("0.00")),
                            "pending_fee_count": student_totals.get(fee.student_id, {}).get("pending_fee_count", 0),
                        },

                        "fee_template": (
                            {
                                "id": str(template.id),
                                "name": template.name,
                                "academic_year_id": (
                                    str(template.academic_year_id)
                                    if template.academic_year_id
                                    else None
                                ),
                                "academic_year_name": (
                                    template.academic_year.name
                                    if template.academic_year
                                    else None
                                ),
                                "grade_id": (
                                    str(template.grade_id)
                                    if template.grade_id
                                    else None
                                ),
                                "is_active": template.is_active,
                            }
                            if template
                            else None
                        ),

                        "fee_type": {
                            "id": str(fee.fee_type.id),
                            "name": fee.fee_type.name,
                            "is_optional": fee.fee_type.is_optional,
                            "note": fee.fee_type.note,
                            "refund_type": fee.fee_type.refund_type,
                        },

                        "student_fee": {
                            "id": str(fee.id),
                            "due_date": due_date,
                            "is_overdue": is_overdue,
                            "total_amount": fee.total_amount,
                            "concession_amount": fee.concession_amount,
                            "late_fee": fee.late_fee,
                            "paid_amount": fee.paid_amount,
                            "balance": balance,
                            "status": fee.status,
                            "remarks": fee.remarks,
                        },

                        "collection_plan": schedule["plan"] if schedule else None,

                        "installments": installments,

                        "concession": (
                            {
                                "id": str(fee.concession.id),
                                "name": fee.concession.name,
                                "type": fee.concession.concession_type,
                                "value": fee.concession.value,
                            }
                            if fee.concession
                            else None
                        ),

                        "payments": [
                            {
                                "id": str(payment.id),
                                "receipt_number": payment.receipt_number,
                                "amount": payment.amount,
                                "payment_mode": payment.payment_mode,
                                "payment_date": payment.payment_date,
                                "transaction_id": payment.transaction_id,
                                "gateway_name": payment.gateway_name,
                                "remarks": payment.remarks,
                                "collected_by": (
                                    str(payment.collected_by_id)
                                    if payment.collected_by_id
                                    else None
                                ),
                                "is_cancelled": payment.is_cancelled,
                            }
                            for payment in fee.payments.all()
                        ],
                    }
                )

            application_logger.info(
                "student_fee_list_completed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                total_count=total_count,
                returned_count=len(data),
            )

            return CustomResponse.successResponse(
                data=data,
                total=total_count,
                summary=summary,
                description="Student fees fetched successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "student_fee_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to fetch student fees.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )




class StudentFeeDetailAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "student_fee.view"

    def get(self, request, fee_id):

        fee = StudentFee.objects.select_related(
            "student",
            "concession",
            "installment_item",
            "installment_item__installment",
            "installment_item__fee_template_item",
            "installment_item__fee_template_item__fee_type",
        ).filter(
            id=fee_id,
        ).first()

        if fee is None:

            return CustomResponse.errorResponse(
                description="Student fee not found.",
            )

        return CustomResponse.successResponse(
            data={
                "id": str(fee.id),
                "student": fee.student.name,
                "fee_type": fee.installment_item.fee_template_item.fee_type.name,
                "installment": fee.installment_item.installment.name,
                "amount": fee.amount,
                "concession": (
                    fee.concession.name
                    if fee.concession
                    else None
                ),
                "concession_amount": fee.concession_amount,
                "late_fee": fee.late_fee,
                "paid_amount": fee.paid_amount,
                "balance": fee.payable_amount,
                "due_date": fee.due_date,
                "status": fee.status,
            }
        )
DEFAULT_FEE_BATCH_SIZE = 50
MAX_FEE_BATCH_SIZE = 200


class GenerateStudentFeesAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "student_fee.create"

    def post(self, request):

        school = request.school
        fee_template_id = request.data.get("fee_template_id")

        application_logger.info(
            "generate_student_fees_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            fee_template_id=fee_template_id,
        )

        try:

            # --------------------------------------------------
            # Batch size
            # --------------------------------------------------

            try:
                batch_size = int(request.data.get("batch_size") or DEFAULT_FEE_BATCH_SIZE)
            except (TypeError, ValueError):
                return CustomResponse.errorResponse(
                    description="batch_size must be a number.",
                    status=status.HTTP_400_BAD_REQUEST,
                )

            batch_size = max(1, min(batch_size, MAX_FEE_BATCH_SIZE))

            # --------------------------------------------------
            # Fee template
            # --------------------------------------------------

            if not fee_template_id:
                return CustomResponse.errorResponse(
                    description="fee_template_id is required.",
                    status=status.HTTP_400_BAD_REQUEST,
                )

            fee_template_uuid = parse_uuid(fee_template_id)

            if fee_template_uuid is None:
                return CustomResponse.errorResponse(
                    description="Invalid fee_template_id.",
                    status=status.HTTP_400_BAD_REQUEST,
                )

            fee_template = FeeTemplate.objects.select_related(
                "grade",
                "academic_year",
            ).filter(
                id=fee_template_uuid,
                school=school,
            ).first()

            if fee_template is None:
                return CustomResponse.errorResponse(
                    description="Fee template not found.",
                    status=status.HTTP_404_NOT_FOUND,
                )

            if not fee_template.is_active:
                return CustomResponse.errorResponse(
                    description="Fee template is inactive. Activate it before generating fees.",
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if not FeeTemplateItem.objects.filter(
                fee_template=fee_template,
            ).exists():
                return CustomResponse.errorResponse(
                    description="Add fee items to this template before generating fees.",
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # --------------------------------------------------
            # Students: ACTIVE in this grade/year, split into
            # "already have fees" and "pending" in ONE query
            # --------------------------------------------------

            active_students = Student.objects.filter(
                school=school,
                academic_year=fee_template.academic_year,
                grade=fee_template.grade,
                status=Student.Status.ACTIVE,
            )

            total_students = active_students.count()

            if total_students == 0:
                return CustomResponse.errorResponse(
                    description="No active students found in this grade for this academic year.",
                    status=status.HTTP_400_BAD_REQUEST,
                )

            has_fees = StudentFee.objects.filter(
                student_id=OuterRef("pk"),
                fee_template=fee_template,
                is_deleted=False,
            )

            pending_students = active_students.annotate(
                has_fees=Exists(has_fees),
            ).filter(
                has_fees=False,
            ).order_by(
                "name",
                "id",
            )

            batch = list(pending_students[:batch_size])

            # --------------------------------------------------
            # Concession per student (StudentFeeAssignment)
            # --------------------------------------------------

            assignment_by_student = {
                assignment.student_id: assignment
                for assignment in StudentFeeAssignment.objects.select_related(
                    "concession",
                    "collection_plan",
                ).filter(
                    fee_template=fee_template,
                    student_id__in=[student.id for student in batch],
                    is_deleted=False,
                )
            }

            # --------------------------------------------------
            # Generate this batch
            # --------------------------------------------------

            generated = 0
            failed_students = []

            for student in batch:

                try:

                    created_fees = generate_student_fees(
                        student=student,
                        fee_template=fee_template,
                        assignment=assignment_by_student.get(student.id),
                    )

                    if created_fees:
                        generated += 1

                except Exception as student_error:

                    failed_students.append(
                        {
                            "student_id": str(student.id),
                            "name": student.name,
                            "admission_number": student.admission_number,
                            "error": str(student_error),
                        }
                    )

            remaining = pending_students.count()
            is_complete = remaining == 0

            application_logger.info(
                "generate_student_fees_batch_completed",
                user_id=str(request.user.id),
                school_id=str(school.id),
                fee_template_id=str(fee_template.id),
                total_students=total_students,
                processed=len(batch),
                generated=generated,
                failed=len(failed_students),
                remaining=remaining,
            )

            if is_complete:
                description = "Fees generated for all students."
            elif failed_students and not generated:
                description = "Fee generation failed for this batch. Check failed students."
            else:
                description = f"Batch done. {remaining} students remaining."

            return CustomResponse.successResponse(
                description=description,
                data={
                    "fee_template": {
                        "id": str(fee_template.id),
                        "name": fee_template.name,
                        "grade": fee_template.grade.name,
                        "academic_year": fee_template.academic_year.name,
                    },
                    "total_students": total_students,
                    "processed": len(batch),
                    "generated": generated,
                    "failed": len(failed_students),
                    "failed_students": failed_students,
                    "remaining": remaining,
                    "is_complete": is_complete,
                },
            )

        except Exception as e:

            application_logger.exception(
                "generate_student_fees_failed",
                user_id=str(request.user.id),
                fee_template_id=fee_template_id,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while generating student fees.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

class CollectFeeAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "student_fee.collect"

    def post(self, request):

        fee = StudentFee.objects.filter(
            id=request.data.get(
                "student_fee_id",
            )
        ).first()

        if fee is None:

            return CustomResponse.errorResponse(
                description="Student fee not found.",
            )

        amount = Decimal(
            request.data.get(
                "amount",
                0,
            )
        )

        if amount <= 0:

            return CustomResponse.errorResponse(
                description="Invalid amount.",
            )

        if amount > fee.payable_amount:

            return CustomResponse.errorResponse(
                description="Amount exceeds balance.",
            )

        payment = StudentFeePayment.objects.create(

            student_fee=fee,

            receipt_number=uuid.uuid4().hex[:12].upper(),

            amount=amount,

            payment_mode=request.data.get(
                "payment_mode",
            ),

            transaction_id=request.data.get(
                "transaction_id",
            ),

            remarks=request.data.get(
                "remarks",
            ),

            collected_by=request.user,

        )

        fee.paid_amount += amount

        if fee.payable_amount <= 0:

            fee.status = StudentFee.Status.PAID

        else:

            fee.status = StudentFee.Status.PARTIAL

        fee.save()

        return CustomResponse.successResponse(
            description="Fee collected successfully.",
            data={
                "receipt_number": payment.receipt_number,
            },
        )

class PaymentHistoryAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "student_fee.view"

    def get(self, request):

        student_id = request.query_params.get(
            "student_id"
        )

        payments = StudentFeePayment.objects.select_related(
            "student_fee",
            "student_fee__student",
        )

        if student_id:

            payments = payments.filter(
                student_fee__student_id=student_id,
            )

        data = []

        for payment in payments:

            data.append({

                "receipt_number": payment.receipt_number,

                "student": payment.student_fee.student.name,

                "amount": payment.amount,

                "payment_mode": payment.payment_mode,

                "payment_date": payment.payment_date,

                "is_cancelled": payment.is_cancelled,

            })

        return CustomResponse.successResponse(
            data=data,
        )
class OutstandingFeesAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "student_fee.view"

    def get(self, request):

        fees = StudentFee.objects.filter(
            status__in=[
                StudentFee.Status.PENDING,
                StudentFee.Status.PARTIAL,
                StudentFee.Status.OVERDUE,
            ]
        )

        data = []

        for fee in fees:

            data.append({

                "student": fee.student.name,

                "balance": fee.payable_amount,

                "due_date": fee.due_date,

            })

        return CustomResponse.successResponse(
            data=data,
        )

class FeeDefaultersAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "student_fee.view"

    def get(self, request):

        today = timezone.now().date()

        fees = StudentFee.objects.filter(
            due_date__lt=today,
            status__in=[
                StudentFee.Status.PENDING,
                StudentFee.Status.PARTIAL,
            ],
        )

        data = []

        for fee in fees:

            data.append({

                "student": fee.student.name,

                "amount_due": fee.payable_amount,

                "due_date": fee.due_date,

            })

        return CustomResponse.successResponse(
            data=data,
        )

class PendingStudentFeeAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
    ]

    def get(self, request):

        student = Student.objects.filter(
            id=request.query_params.get("student_id"),
        ).first()

        if student is None:

            return CustomResponse.errorResponse(
                description="Student not found.",
            )

        fees = StudentFee.objects.select_related(
            "installment_item",
            "installment_item__fee_template_item",
            "installment_item__fee_template_item__fee_type",
            "installment_item__installment",
        ).filter(
            student=student,
        ).exclude(
            status=StudentFee.Status.PAID,
        ).order_by(
            "due_date",
        )

        total_amount = 0

        data = []

        for fee in fees:

            payable = fee.payable_amount

            total_amount += payable

            data.append({

                "student_fee_id": str(fee.id),

                "fee_type": fee.installment_item.fee_template_item.fee_type.name,

                "installment": fee.installment_item.installment.name,

                "amount": fee.amount,

                "concession": fee.concession_amount,

                "late_fee": fee.late_fee,

                "paid_amount": fee.paid_amount,

                "payable_amount": payable,

                "due_date": fee.due_date,

                "status": fee.status,

            })

        return CustomResponse.successResponse(

            data={

                "student": {

                    "id": str(student.id),

                    "name": student.name,

                    "admission_number": student.admission_number,

                },

                "fees": data,

                "total_payable_amount": total_amount,

            }

        )



class FeePlanCreateAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_plan.create"

    def post(self, request):

        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required."
            )

        try:

            # =========================================================
            # REQUEST DATA
            # =========================================================

            academic_year_id = request.data.get("academic_year_id")
            grade_id = request.data.get("grade_id")
            name = request.data.get("name")
            total_amount = request.data.get("total_amount")
            plan_type = request.data.get(
                "plan_type",
                FeePlan.PlanType.ANNUAL,
            )
            number_of_terms = request.data.get(
                "number_of_terms",
                1,
            )

            # =========================================================
            # VALIDATION
            # =========================================================

            if not academic_year_id:
                return CustomResponse.errorResponse(
                    description="Academic year is required."
                )

            if not grade_id:
                return CustomResponse.errorResponse(
                    description="Grade is required."
                )

            if not name:
                return CustomResponse.errorResponse(
                    description="Plan name is required."
                )

            if total_amount is None:
                return CustomResponse.errorResponse(
                    description="Total amount is required."
                )

            # =========================================================
            # AMOUNT
            # =========================================================

            try:
                total_amount = Decimal(str(total_amount))
            except (InvalidOperation, ValueError):

                return CustomResponse.errorResponse(
                    description="Invalid total amount."
                )

            if total_amount <= 0:
                return CustomResponse.errorResponse(
                    description="Total amount must be greater than zero."
                )

            # =========================================================
            # NUMBER OF TERMS
            # =========================================================

            try:
                number_of_terms = int(number_of_terms)
            except (TypeError, ValueError):

                return CustomResponse.errorResponse(
                    description="Invalid number of terms."
                )

            if number_of_terms <= 0:
                return CustomResponse.errorResponse(
                    description="Number of terms must be greater than zero."
                )

            # =========================================================
            # PLAN TYPE
            # =========================================================

            if plan_type not in FeePlan.PlanType.values:

                return CustomResponse.errorResponse(
                    description="Invalid plan type."
                )

            # =========================================================
            # ACADEMIC YEAR
            # =========================================================

            academic_year = (
                AcademicYear.objects
                .filter(
                    id=academic_year_id,
                    school=school,
                )
                .first()
            )

            if not academic_year:

                return CustomResponse.errorResponse(
                    description="Academic year not found."
                )

            # =========================================================
            # GRADE
            # =========================================================

            grade = (
                Grade.objects
                .filter(
                    id=grade_id,
                    school=school,
                    academic_year=academic_year,
                )
                .first()
            )

            if not grade:

                return CustomResponse.errorResponse(
                    description="Grade not found."
                )

            # =========================================================
            # DUPLICATE FEE PLAN
            # =========================================================

            fee_plan_exists = (
                FeePlan.objects
                .filter(
                    school=school,
                    academic_year=academic_year,
                    name=name,
                )
                .exists()
            )

            if fee_plan_exists:

                return CustomResponse.errorResponse(
                    description="Fee plan already exists."
                )

            # =========================================================
            # CREATE
            # =========================================================

            with transaction.atomic():

                fee_plan = FeePlan.objects.create(
                    school=school,
                    academic_year=academic_year,
                    name=name,
                    total_amount=total_amount,
                    plan_type=plan_type,
                    number_of_terms=number_of_terms,
                    is_active=True,
                )

                fee_plan_grade = FeePlanGrade.objects.create(
                    fee_plan=fee_plan,
                    grade=grade,
                )

            # =========================================================
            # LOG
            # =========================================================

            application_logger.info(
                "fee_plan_created",
                fee_plan_id=str(fee_plan.id),
                fee_plan_grade_id=str(fee_plan_grade.id),
                school_id=str(school.id),
                academic_year_id=str(academic_year.id),
                grade_id=str(grade.id),
            )

            # =========================================================
            # RESPONSE
            # =========================================================

            return CustomResponse.successResponse(
                data={
                    "id": str(fee_plan.id),

                    "name": fee_plan.name,

                    "academic_year": {
                        "id": str(academic_year.id),
                        "name": academic_year.name,
                    },

                    "grade": {
                        "id": str(grade.id),
                        "name": grade.name,
                    },

                    "total_amount": fee_plan.total_amount,

                    "plan_type": fee_plan.plan_type,

                    "plan_type_display": (
                        fee_plan.get_plan_type_display()
                    ),

                    "number_of_terms": (
                        fee_plan.number_of_terms
                    ),

                    "is_active": fee_plan.is_active,
                },
                description="Fee plan created successfully.",
            )

        except IntegrityError:

            return CustomResponse.errorResponse(
                description="Fee plan already exists."
            )

        except Exception as e:

            application_logger.exception(
                "fee_plan_create_failed",
                error=str(e),
                error_type=type(e).__name__,
                school_id=str(school.id),
            )

            return CustomResponse.errorResponse(
                description=f"{type(e).__name__}: {str(e)}",
            )

class FeePlanListAPIView(APIView):
    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_plan.view"

    def get(self, request):
        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required."
            )

        try:
            queryset = (
                FeePlan.objects
                .select_related(
                    "academic_year",
                )
                .prefetch_related(
                    "grades__grade",
                    "installments",
                )
                .filter(
                    school=school,
                )
                .order_by("-id")
            )

            academic_year_id = request.query_params.get(
                "academic_year_id"
            )
            grade_id = request.query_params.get("grade_id")
            plan_type = request.query_params.get("plan_type")
            is_active = request.query_params.get("is_active")

            if academic_year_id:
                queryset = queryset.filter(
                    academic_year_id=academic_year_id
                )

            if grade_id:
                queryset = queryset.filter(
                    grades__grade_id=grade_id
                )

            if plan_type:
                queryset = queryset.filter(
                    plan_type=plan_type
                )

            if is_active is not None:
                queryset = queryset.filter(
                    is_active=is_active.lower() == "true"
                )

            # Avoid duplicate FeePlans when filtering through grades
            queryset = queryset.distinct()

            total_count = queryset.count()

            data = []

            for plan in queryset:
                installments = plan.installments.all()
                fee_plan_grades = plan.grades.all()

                scheduled_amount = sum(
                    (
                        installment.amount
                        for installment in installments
                    ),
                    Decimal("0"),
                )

                remaining_schedule_amount = (
                    plan.total_amount - scheduled_amount
                )

                data.append({
                    "id": str(plan.id),

                    "name": plan.name,

                    "academic_year": {
                        "id": str(
                            plan.academic_year.id
                        ),
                        "name": plan.academic_year.name,
                    },

                    "grades": [
                        {
                            "id": str(
                                fee_plan_grade.grade.id
                            ),
                            "name": (
                                fee_plan_grade.grade.name
                            ),
                        }
                        for fee_plan_grade in fee_plan_grades
                    ],

                    "total_amount": plan.total_amount,

                    "plan_type": plan.plan_type,

                    "number_of_terms": (
                        plan.number_of_terms
                    ),

                    "is_active": plan.is_active,

                    "installment_summary": {
                        "scheduled_amount": scheduled_amount,
                        "remaining_amount": (
                            remaining_schedule_amount
                        ),
                    },

                    "installments": [
                        {
                            "id": str(
                                installment.id
                            ),
                            "name": installment.name,
                            "installment_number": (
                                installment.installment_number
                            ),
                            "amount": installment.amount,
                            "due_date": installment.due_date,
                        }
                        for installment in installments
                    ],
                })

            return CustomResponse.successResponse(
                data=data,
                total=total_count,
                description="Fee plans fetched successfully.",
            )

        except Exception as e:
            application_logger.exception(
                "fee_plan_list_failed",
                error=str(e),
                school_id=str(school.id),
            )

            return CustomResponse.errorResponse(
                description="Failed to fetch fee plans."
            )


class FeePlanUpdateAPIView(APIView):
    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_plan.update"

    def put(self, request, fee_plan_id):
        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required."
            )

        try:
            fee_plan = FeePlan.objects.filter(
                id=fee_plan_id,
                school=school,
            ).first()

            if not fee_plan:
                return CustomResponse.errorResponse(
                    description="Fee plan not found."
                )

            name = request.data.get("name")
            total_amount = request.data.get("total_amount")
            plan_type = request.data.get("plan_type")
            number_of_terms = request.data.get("number_of_terms")

            if name is not None:
                if not name.strip():
                    return CustomResponse.errorResponse(
                        description="Plan name cannot be empty."
                    )
                fee_plan.name = name.strip()

            if total_amount is not None:
                try:
                    total_amount = Decimal(
                        str(total_amount)
                    )
                except (InvalidOperation, ValueError):
                    return CustomResponse.errorResponse(
                        description="Invalid total amount."
                    )

                if total_amount <= 0:
                    return CustomResponse.errorResponse(
                        description="Total amount must be greater than zero."
                    )

                fee_plan.total_amount = total_amount

            if plan_type is not None:
                if plan_type not in FeePlan.PlanType.values:
                    return CustomResponse.errorResponse(
                        description="Invalid plan type."
                    )

                fee_plan.plan_type = plan_type

            if number_of_terms is not None:
                try:
                    number_of_terms = int(number_of_terms)
                except (TypeError, ValueError):
                    return CustomResponse.errorResponse(
                        description="Invalid number of terms."
                    )

                if number_of_terms <= 0:
                    return CustomResponse.errorResponse(
                        description=(
                            "Number of terms must be greater than zero."
                        )
                    )

                fee_plan.number_of_terms = number_of_terms

            fee_plan.save()

            application_logger.info(
                "fee_plan_updated",
                fee_plan_id=str(fee_plan.id),
                school_id=str(school.id),
            )

            return CustomResponse.successResponse(
                data={
                    "id": str(fee_plan.id),
                    "name": fee_plan.name,
                    "total_amount": fee_plan.total_amount,
                    "plan_type": fee_plan.plan_type,
                    "number_of_terms": fee_plan.number_of_terms,
                    "is_active": fee_plan.is_active,
                },
                description="Fee plan updated successfully.",
            )

        except Exception as e:
            application_logger.exception(
                "fee_plan_update_failed",
                error=str(e),
                fee_plan_id=str(fee_plan_id),
                school_id=str(school.id),
            )

            return CustomResponse.errorResponse(
                description="Failed to update fee plan."
            )


class FeePlanInstallmentCreateAPIView(APIView):
    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_plan_installment.create"

    def post(self, request, fee_plan_id):
        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required."
            )

        try:
            name = request.data.get("name")
            installment_number = request.data.get(
                "installment_number"
            )
            amount = request.data.get("amount")
            due_date = request.data.get("due_date")

            if not name:
                return CustomResponse.errorResponse(
                    description="Installment name is required."
                )

            if installment_number is None:
                return CustomResponse.errorResponse(
                    description="Installment number is required."
                )

            if amount is None:
                return CustomResponse.errorResponse(
                    description="Installment amount is required."
                )

            if not due_date:
                return CustomResponse.errorResponse(
                    description="Due date is required."
                )

            try:
                installment_number = int(
                    installment_number
                )
            except (TypeError, ValueError):
                return CustomResponse.errorResponse(
                    description="Invalid installment number."
                )

            if installment_number <= 0:
                return CustomResponse.errorResponse(
                    description=(
                        "Installment number must be greater than zero."
                    )
                )

            try:
                amount = Decimal(str(amount))
            except (InvalidOperation, ValueError):
                return CustomResponse.errorResponse(
                    description="Invalid installment amount."
                )

            if amount <= 0:
                return CustomResponse.errorResponse(
                    description=(
                        "Installment amount must be greater than zero."
                    )
                )

            fee_plan = FeePlan.objects.filter(
                id=fee_plan_id,
                school=school,
            ).first()

            if not fee_plan:
                return CustomResponse.errorResponse(
                    description="Fee plan not found."
                )

            if not fee_plan.is_active:
                return CustomResponse.errorResponse(
                    description="Cannot modify an inactive fee plan."
                )

            if FeePlanInstallment.objects.filter(
                fee_plan=fee_plan,
                installment_number=installment_number,
            ).exists():
                return CustomResponse.errorResponse(
                    description="Installment number already exists."
                )

            existing_total = (
                FeePlanInstallment.objects
                .filter(fee_plan=fee_plan)
                .aggregate(total=Sum("amount"))
                ["total"]
                or Decimal("0")
            )

            if existing_total + amount > fee_plan.total_amount:
                return CustomResponse.errorResponse(
                    description=(
                        "Installment total cannot exceed "
                        "the fee plan total amount."
                    )
                )

            installment = FeePlanInstallment.objects.create(
                school=school,
                fee_plan=fee_plan,
                name=name,
                installment_number=installment_number,
                amount=amount,
                due_date=due_date,
            )

            application_logger.info(
                "fee_plan_installment_created",
                installment_id=str(installment.id),
                fee_plan_id=str(fee_plan.id),
                school_id=str(school.id),
            )

            return CustomResponse.successResponse(
                data={
                    "id": str(installment.id),
                    "fee_plan_id": str(fee_plan.id),
                    "name": installment.name,
                    "installment_number": (
                        installment.installment_number
                    ),
                    "amount": installment.amount,
                    "due_date": installment.due_date,
                },
                description="Fee plan installment created successfully.",
            )

        except IntegrityError:
            return CustomResponse.errorResponse(
                description="Installment number already exists."
            )

        except Exception as e:
            application_logger.exception(
                "fee_plan_installment_create_failed",
                error=str(e),
                fee_plan_id=str(fee_plan_id),
                school_id=str(school.id),
            )

            return CustomResponse.errorResponse(
                description="Failed to create fee plan installment."
            )


class FeePlanInstallmentListAPIView(APIView):
    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_plan_installment.view"

    def get(self, request, fee_plan_id):
        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required."
            )

        try:
            fee_plan = FeePlan.objects.filter(
                id=fee_plan_id,
                school=school,
            ).first()

            if not fee_plan:
                return CustomResponse.errorResponse(
                    description="Fee plan not found."
                )

            queryset = (
                FeePlanInstallment.objects
                .filter(
                    fee_plan=fee_plan,
                    school=school,
                )
                .order_by("installment_number")
            )

            total_installment_amount = (
                queryset.aggregate(
                    total=Sum("amount")
                )["total"]
                or Decimal("0")
            )

            data = [
                {
                    "id": str(installment.id),
                    "name": installment.name,
                    "installment_number": (
                        installment.installment_number
                    ),
                    "amount": installment.amount,
                    "due_date": installment.due_date,
                }
                for installment in queryset
            ]

            return CustomResponse.successResponse(
                data={
                    "fee_plan": {
                        "id": str(fee_plan.id),
                        "name": fee_plan.name,
                        "total_amount": fee_plan.total_amount,
                    },
                    "total_installment_amount": (
                        total_installment_amount
                    ),
                    "remaining_amount": (
                        fee_plan.total_amount
                        - total_installment_amount
                    ),
                    "installments": data,
                },
                total=queryset.count(),
                description="Fee plan installments fetched successfully.",
            )

        except Exception as e:
            application_logger.exception(
                "fee_plan_installment_list_failed",
                error=str(e),
                fee_plan_id=str(fee_plan_id),
                school_id=str(school.id),
            )

            return CustomResponse.errorResponse(
                description="Failed to fetch fee plan installments."
            )


class FeePlanInstallmentUpdateAPIView(APIView):
    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "fee_plan_installment.update"

    def put(self, request, fee_plan_id, installment_id):
        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required."
            )

        try:
            installment = (
                FeePlanInstallment.objects
                .filter(
                    id=installment_id,
                    fee_plan_id=fee_plan_id,
                    school=school,
                )
                .select_related("fee_plan")
                .first()
            )

            if not installment:
                return CustomResponse.errorResponse(
                    description="Fee plan installment not found."
                )

            name = request.data.get("name")
            amount = request.data.get("amount")
            due_date = request.data.get("due_date")
            installment_number = request.data.get(
                "installment_number"
            )

            if name is not None:
                if not name.strip():
                    return CustomResponse.errorResponse(
                        description="Installment name cannot be empty."
                    )

                installment.name = name.strip()

            if installment_number is not None:
                try:
                    installment_number = int(
                        installment_number
                    )
                except (TypeError, ValueError):
                    return CustomResponse.errorResponse(
                        description="Invalid installment number."
                    )

                if installment_number <= 0:
                    return CustomResponse.errorResponse(
                        description=(
                            "Installment number must be greater than zero."
                        )
                    )

                duplicate = (
                    FeePlanInstallment.objects
                    .filter(
                        fee_plan_id=fee_plan_id,
                        installment_number=installment_number,
                    )
                    .exclude(id=installment.id)
                    .exists()
                )

                if duplicate:
                    return CustomResponse.errorResponse(
                        description="Installment number already exists."
                    )

                installment.installment_number = (
                    installment_number
                )

            if amount is not None:
                try:
                    amount = Decimal(str(amount))
                except (InvalidOperation, ValueError):
                    return CustomResponse.errorResponse(
                        description="Invalid installment amount."
                    )

                if amount <= 0:
                    return CustomResponse.errorResponse(
                        description=(
                            "Installment amount must be greater than zero."
                        )
                    )

                existing_total = (
                    FeePlanInstallment.objects
                    .filter(fee_plan_id=fee_plan_id)
                    .exclude(id=installment.id)
                    .aggregate(total=Sum("amount"))
                    ["total"]
                    or Decimal("0")
                )

                if (
                    existing_total + amount
                    > installment.fee_plan.total_amount
                ):
                    return CustomResponse.errorResponse(
                        description=(
                            "Installment total cannot exceed "
                            "the fee plan total amount."
                        )
                    )

                installment.amount = amount

            if due_date is not None:
                installment.due_date = due_date

            installment.save()

            application_logger.info(
                "fee_plan_installment_updated",
                installment_id=str(installment.id),
                fee_plan_id=str(fee_plan_id),
                school_id=str(school.id),
            )

            return CustomResponse.successResponse(
                data={
                    "id": str(installment.id),
                    "name": installment.name,
                    "installment_number": (
                        installment.installment_number
                    ),
                    "amount": installment.amount,
                    "due_date": installment.due_date,
                },
                description="Fee plan installment updated successfully.",
            )

        except Exception as e:
            application_logger.exception(
                "fee_plan_installment_update_failed",
                error=str(e),
                installment_id=str(installment_id),
                school_id=str(school.id),
            )

            return CustomResponse.errorResponse(
                description="Failed to update fee plan installment."
            )


SCHOOL_TIME_ZONE = ZoneInfo("Asia/Kolkata")
ZERO = Decimal("0.00")
MAX_PAYMENT_PARTS = 5


def _fee_payable(fee):
    """total - concession + late fee"""
    return (
        Decimal(str(fee.total_amount or 0))
        - Decimal(str(fee.concession_amount or 0))
        + Decimal(str(fee.late_fee or 0))
    )


def _fee_outstanding(fee):
    return _fee_payable(fee) - Decimal(str(fee.paid_amount or 0))


def _parse_amount(value):
    """Returns (Decimal, error)."""
    if value in (None, ""):
        return None, "amount is required."

    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None, "Invalid amount."

    if (
        not amount.is_finite()
        or amount <= ZERO
        or amount.as_tuple().exponent < -2
    ):
        return None, "Amount must be positive and have at most two decimal places."

    return amount, None


def _student_year_filter(academic_year_id):
    """
    Fees of the student's academic year.
    Template fees have fee_template; transport fees have
    transport_fee_rule (and no fee_template). Match either.
    """
    return (
        Q(fee_template__academic_year_id=academic_year_id)
        | Q(transport_fee_rule__academic_year_id=academic_year_id)
    )


class StudentFeePaymentCreateAPIView(APIView):
    """
    POST collect/fee

    One collection = one collection_number (+ optional receipt_number),
    one or more payment parts
    (each with its own mode). The total is allocated to the student's
    oldest outstanding fees first, part by part (in the order sent).
    One StudentFeePayment row is created per (fee, part).
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_fee_payment.create"

    def post(self, request):
        school = request.school
        data = request.data

        student_id = data.get("student_id")
        receipt_number = clean_text(data.get("receipt_number"))
        payment_date = data.get("payment_date")
        remarks = clean_text(data.get("remarks"))

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        application_logger.info(
            "student_fee_payment_started",
            school_id=str(school.id),
            student_id=str(student_id),
            receipt_number=receipt_number,
            split=isinstance(data.get("payments"), list),
            requested_by=str(request.user.id),
        )

        # --------------------------------------------------
        # Required fields
        # --------------------------------------------------
        student_uuid = parse_uuid(student_id)

        if student_uuid is None:
            return CustomResponse.errorResponse(
                description="Valid student ID is required."
            )

        # receipt_number is optional (paper receipt). collection_number
        # is what identifies the collection.
        if receipt_number and len(receipt_number) > 50:
            return CustomResponse.errorResponse(
                description="Receipt number can be at most 50 characters."
            )

        # --------------------------------------------------
        # Payment parts
        # --------------------------------------------------
        raw_parts = data.get("payments")

        if raw_parts is None:
            # Old single-mode body: the whole request is one part.
            raw_parts = [data]
        elif not isinstance(raw_parts, list) or not raw_parts:
            return CustomResponse.errorResponse(
                description="payments must be a non-empty list."
            )

        if len(raw_parts) > MAX_PAYMENT_PARTS:
            return CustomResponse.errorResponse(
                description=f"A receipt can have at most {MAX_PAYMENT_PARTS} payment parts."
            )

        parts = []
        seen_modes = set()
        seen_utrs = set()

        for index, raw in enumerate(raw_parts, start=1):
            label = f"Payment {index}" if len(raw_parts) > 1 else "Payment"

            if not isinstance(raw, dict):
                return CustomResponse.errorResponse(
                    description=f"{label}: invalid data."
                )

            payment_mode = raw.get("payment_mode")

            if not payment_mode:
                return CustomResponse.errorResponse(
                    description=f"{label}: payment mode is required."
                )

            if payment_mode not in StudentFeePayment.PaymentMode.values:
                return CustomResponse.errorResponse(
                    description=(
                        f"{label}: invalid payment mode. Use "
                        f"{', '.join(StudentFeePayment.PaymentMode.values)}."
                    )
                )

            if payment_mode in seen_modes:
                return CustomResponse.errorResponse(
                    description=(
                        f"{label}: {payment_mode} is already used in this receipt. "
                        "Combine the amounts or use a separate receipt."
                    )
                )

            seen_modes.add(payment_mode)

            amount, amount_error = _parse_amount(raw.get("amount"))

            if amount_error:
                return CustomResponse.errorResponse(
                    description=f"{label}: {amount_error}"
                )

            references, reference_error = validate_payment_references(
                payment_mode,
                raw,
            )

            if reference_error:
                return CustomResponse.errorResponse(
                    description=f"{label}: {reference_error}"
                )

            utr = references["utr_number"]

            if utr:
                if utr in seen_utrs:
                    return CustomResponse.errorResponse(
                        description=f"{label}: the same UTR number is used twice."
                    )
                seen_utrs.add(utr)

            gateway_name = clean_text(raw.get("gateway_name"))

            if gateway_name and len(gateway_name) > 50:
                return CustomResponse.errorResponse(
                    description=f"{label}: gateway_name can be at most 50 characters."
                )

            parts.append({
                "payment_mode": payment_mode,
                "amount": amount,
                "references": references,
                "gateway_name": gateway_name,
            })

        payment_amount = sum((part["amount"] for part in parts), ZERO)

        # --------------------------------------------------
        # Payment date
        # --------------------------------------------------
        if payment_date:
            parsed_payment_date = parse_datetime(str(payment_date))

            if (
                parsed_payment_date is None
                or timezone.is_naive(parsed_payment_date)
            ):
                return CustomResponse.errorResponse(
                    description="Payment date must be valid and include a timezone."
                )

            if parsed_payment_date > timezone.now():
                return CustomResponse.errorResponse(
                    description="Payment date cannot be in the future."
                )
        else:
            parsed_payment_date = timezone.now()

        # --------------------------------------------------
        # Student
        # --------------------------------------------------
        student = (
            Student.objects
            .filter(id=student_uuid, school=school)
            .select_related("academic_year")
            .first()
        )

        if student is None:
            return CustomResponse.errorResponse(
                description="Student not found."
            )

        if student.academic_year_id is None:
            return CustomResponse.errorResponse(
                description="Student has no academic year assigned."
            )

        year_filter = _student_year_filter(student.academic_year_id)
        today = timezone.now().astimezone(SCHOOL_TIME_ZONE).date()

        # --------------------------------------------------
        # Save
        # --------------------------------------------------
        try:
            with transaction.atomic():

                # Lock the student's fees so two counters cannot
                # collect against the same balance at the same time.
                student_fees = list(
                    StudentFee.objects
                    # Lock only student_fees rows: the year filter LEFT JOINs
                    # nullable fee_template / transport_fee_rule, and
                    # PostgreSQL cannot lock the nullable side of a join.
                    .select_for_update(of=("self",))
                    .filter(year_filter, school=school, student=student)
                    .exclude(status=StudentFee.Status.WAIVED)
                    .order_by("due_date", "created_at", "id")
                )

                if not student_fees:
                    return CustomResponse.errorResponse(
                        description="No student fee records found."
                    )

                if receipt_number_in_use(school, receipt_number):
                    return CustomResponse.errorResponse(
                        description="Receipt number already exists."
                    )

                collection_number = new_collection_number()

                for utr in seen_utrs:
                    if utr_used_by_other_payment(school, utr):
                        return CustomResponse.errorResponse(
                            description=(
                                f"UTR number {utr} is already recorded "
                                "for another payment."
                            )
                        )

                # ------------------------------------------
                # Outstanding
                # ------------------------------------------
                fee_state = []

                for fee in student_fees:
                    outstanding = _fee_outstanding(fee)

                    if outstanding > ZERO:
                        fee_state.append({
                            "fee": fee,
                            "payable": _fee_payable(fee),
                            "paid": Decimal(str(fee.paid_amount or 0)),
                            "outstanding": outstanding,
                            "allocated": ZERO,
                        })

                total_outstanding = sum(
                    (state["outstanding"] for state in fee_state),
                    ZERO,
                )

                if total_outstanding <= ZERO:
                    return CustomResponse.errorResponse(
                        description="The student has no outstanding fees."
                    )

                if payment_amount > total_outstanding:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Payment total {payment_amount:.2f} exceeds the "
                            f"outstanding amount of {total_outstanding:.2f}."
                        )
                    )

                # ------------------------------------------
                # Allocate: part by part, oldest fee first
                # ------------------------------------------
                created_payments = []

                for part in parts:
                    remaining = part["amount"]

                    for state in fee_state:
                        if remaining <= ZERO:
                            break

                        if state["outstanding"] <= ZERO:
                            continue

                        allocated_amount = min(remaining, state["outstanding"])

                        payment = StudentFeePayment.objects.create(
                            school=school,
                            student_fee=state["fee"],
                            collection_number=collection_number,
                            receipt_number=receipt_number,
                            amount=allocated_amount,
                            payment_mode=part["payment_mode"],
                            payment_date=parsed_payment_date,
                            gateway_name=part["gateway_name"],
                            remarks=remarks,
                            collected_by=request.user,
                            **part["references"],
                        )

                        state["outstanding"] -= allocated_amount
                        state["allocated"] += allocated_amount
                        remaining -= allocated_amount

                        created_payments.append({
                            "payment_id": str(payment.id),
                            "student_fee_id": str(state["fee"].id),
                            "due_date": (
                                state["fee"].due_date.isoformat()
                                if state["fee"].due_date else None
                            ),
                            "payment_mode": part["payment_mode"],
                            "amount": str(allocated_amount),
                        })

                    if remaining != ZERO:
                        # Rolls back every row created above.
                        raise ValueError("Unable to allocate the entire payment.")

                # ------------------------------------------
                # Update each fee once
                # ------------------------------------------
                fee_status_by_id = {}

                for state in fee_state:
                    if state["allocated"] <= ZERO:
                        continue

                    fee = state["fee"]
                    fee.paid_amount = state["paid"] + state["allocated"]

                    if state["payable"] - fee.paid_amount <= ZERO:
                        fee.status = StudentFee.Status.PAID
                    elif fee.due_date and fee.due_date < today:
                        fee.status = StudentFee.Status.OVERDUE
                    else:
                        fee.status = StudentFee.Status.PARTIAL

                    fee.save(update_fields=["paid_amount", "status", "updated_at"])
                    fee_status_by_id[str(fee.id)] = fee.status

                for row in created_payments:
                    row["fee_status"] = fee_status_by_id[row["student_fee_id"]]

                # ------------------------------------------
                # Recalculate StudentFeeSummary
                # ------------------------------------------
                fee_totals = (
                    StudentFee.objects
                    .filter(year_filter, school=school, student=student)
                    .exclude(status=StudentFee.Status.WAIVED)
                    .aggregate(
                        total_fee=Sum("total_amount"),
                        total_concession=Sum("concession_amount"),
                        total_late_fee=Sum("late_fee"),
                        total_paid=Sum("paid_amount"),
                    )
                )

                total_fee = fee_totals["total_fee"] or ZERO
                total_concession = fee_totals["total_concession"] or ZERO
                total_late_fee = fee_totals["total_late_fee"] or ZERO
                total_paid = fee_totals["total_paid"] or ZERO

                summary, _ = StudentFeeSummary.objects.update_or_create(
                    school=school,
                    student=student,
                    academic_year_id=student.academic_year_id,
                    defaults={
                        "total_fee": total_fee,
                        "total_concession": total_concession,
                        "total_late_fee": total_late_fee,
                        "total_paid": total_paid,
                        "outstanding_amount": max(
                            total_fee - total_concession + total_late_fee - total_paid,
                            ZERO,
                        ),
                    },
                )

        except IntegrityError as exc:
            application_logger.warning(
                "student_fee_payment_integrity_error",
                school_id=str(school.id),
                receipt_number=receipt_number,
                error=str(exc),
            )

            return CustomResponse.errorResponse(
                description=(
                    "This payment could not be saved because it conflicts "
                    "with another payment. Please check the receipt number "
                    "and try again."
                )
            )

        except ValueError as exc:
            application_logger.warning(
                "student_fee_payment_validation_failed",
                school_id=str(school.id),
                student_id=str(student.id),
                receipt_number=receipt_number,
                error=str(exc),
            )

            return CustomResponse.errorResponse(description=str(exc))

        except Exception:
            application_logger.exception(
                "student_fee_payment_failed",
                school_id=str(school.id),
                student_id=str(student.id),
                receipt_number=receipt_number,
            )

            return CustomResponse.errorResponse(
                description="Failed to record student fee payment."
            )

        payment_parts = [
            {
                "payment_mode": part["payment_mode"],
                "amount": str(part["amount"]),
                "utr_number": part["references"]["utr_number"],
                "transaction_id": part["references"]["transaction_id"],
                "cheque_number": part["references"]["cheque_number"],
                "cheque_date": (
                    part["references"]["cheque_date"].isoformat()
                    if part["references"]["cheque_date"] else None
                ),
                "bank_name": part["references"]["bank_name"],
                "gateway_name": part["gateway_name"],
            }
            for part in parts
        ]

        application_logger.info(
            "student_fee_payment_completed",
            school_id=str(school.id),
            student_id=str(student.id),
            collection_number=collection_number,
            receipt_number=receipt_number,
            total_payment=str(payment_amount),
            modes=[part["payment_mode"] for part in parts],
            row_count=len(created_payments),
            outstanding_amount=str(summary.outstanding_amount),
            collected_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            description="Student fee payment recorded successfully.",
            data={
                "student_id": str(student.id),
                "student_name": student.name,
                "collection_number": collection_number,
                "receipt_number": receipt_number,
                "payment_date": parsed_payment_date.isoformat(),
                "payment_amount": str(payment_amount),
                "is_split": len(parts) > 1,
                # What the printed receipt shows: one line per mode
                "payment_parts": payment_parts,
                # How the money was applied to fees
                "payments": created_payments,
                "fee_summary": {
                    "total_fee": str(summary.total_fee),
                    "total_concession": str(summary.total_concession),
                    "total_late_fee": str(summary.total_late_fee),
                    "total_paid": str(summary.total_paid),
                    "outstanding_amount": str(summary.outstanding_amount),
                },
            },
        )


        


def _text_or_none(value):
    if value in (None, ""):
        return None
    value = str(value).strip()
    return value or None


def _receipt_parts(rows):
    """Group a collection's rows by mode -> one entry per part."""
    parts = {}

    for row in rows:
        part = parts.setdefault(row.payment_mode, {
            "payment_mode": row.payment_mode,
            "amount": Decimal("0.00"),
            "utr_number": row.utr_number,
            "transaction_id": row.transaction_id,
            "cheque_number": row.cheque_number,
            "cheque_date": (
                row.cheque_date.isoformat() if row.cheque_date else None
            ),
            "bank_name": row.bank_name,
            "gateway_name": row.gateway_name,
            "payment_ids": [],
        })
        part["amount"] += row.amount
        part["payment_ids"].append(str(row.id))

    return [
        {**part, "amount": str(part["amount"])}
        for part in parts.values()
    ]


class StudentFeePaymentUpdateAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_fee_payment.update"

    LOOKUP_FIELDS = {"collection_number", "receipt_number", "payment_id", "part_mode"}

    RECEIPT_FIELDS = {"new_receipt_number", "payment_date", "remarks"}

    PART_FIELDS = {
        "payment_mode",
        "utr_number",
        "transaction_id",
        "cheque_number",
        "cheque_date",
        "bank_name",
        "gateway_name",
    }

    def put(self, request):
        school = request.school
        data = request.data

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        collection_number = str(data.get("collection_number") or "").strip()
        receipt_number = str(data.get("receipt_number") or "").strip()
        payment_id_input = data.get("payment_id")
        payment_uuid = parse_uuid(payment_id_input)
        part_mode = _text_or_none(data.get("part_mode"))

        application_logger.info(
            "student_fee_payment_update_requested",
            school_id=str(school.id),
            collection_number=collection_number,
            receipt_number=receipt_number,
            payment_id=str(payment_id_input) if payment_id_input else None,
            part_mode=part_mode,
            fields=sorted(set(data.keys()) - self.LOOKUP_FIELDS),
            requested_by=str(request.user.id),
        )

        if payment_id_input and payment_uuid is None:
            return CustomResponse.errorResponse(
                description="Invalid payment ID."
            )

        if not (collection_number or receipt_number or payment_uuid):
            return CustomResponse.errorResponse(
                description=(
                    "collection_number, receipt_number or payment_id is required."
                )
            )

        if part_mode and part_mode not in StudentFeePayment.PaymentMode.values:
            return CustomResponse.errorResponse(
                description="Invalid part_mode."
            )

        # --------------------------------------------------
        # Allowed fields only
        # --------------------------------------------------
        update_keys = set(data.keys()) - self.LOOKUP_FIELDS
        editable = self.RECEIPT_FIELDS | self.PART_FIELDS

        if not update_keys:
            return CustomResponse.errorResponse(
                description="Provide at least one field to update."
            )

        invalid_fields = update_keys - editable

        if invalid_fields:
            return CustomResponse.errorResponse(
                description=(
                    f"Fields cannot be updated: "
                    f"{', '.join(sorted(invalid_fields))}. "
                    f"Allowed: {', '.join(sorted(editable))}."
                )
            )

        receipt_changes = {}
        part_changes = {}

        # --------------------------------------------------
        # Receipt fields
        # --------------------------------------------------
        if "new_receipt_number" in update_keys:
            # "" / null removes the paper receipt number (it is optional).
            new_receipt_number = _text_or_none(data.get("new_receipt_number"))

            if new_receipt_number and len(new_receipt_number) > 50:
                return CustomResponse.errorResponse(
                    description="Receipt number can be at most 50 characters."
                )

            receipt_changes["receipt_number"] = new_receipt_number

        if "payment_date" in update_keys:
            parsed_payment_date = parse_datetime(
                str(data.get("payment_date") or "")
            )

            if (
                parsed_payment_date is None
                or timezone.is_naive(parsed_payment_date)
            ):
                return CustomResponse.errorResponse(
                    description="Payment date must be valid and include a timezone."
                )

            if parsed_payment_date > timezone.now():
                return CustomResponse.errorResponse(
                    description="Payment date cannot be in the future."
                )

            receipt_changes["payment_date"] = parsed_payment_date

        if "remarks" in update_keys:
            receipt_changes["remarks"] = _text_or_none(data.get("remarks"))

        # --------------------------------------------------
        # Part fields (references are checked later, against
        # the part's final mode)
        # --------------------------------------------------
        if "payment_mode" in update_keys:
            new_mode = data.get("payment_mode")

            if new_mode not in StudentFeePayment.PaymentMode.values:
                return CustomResponse.errorResponse(
                    description=(
                        "Invalid payment mode. Use "
                        f"{', '.join(StudentFeePayment.PaymentMode.values)}."
                    )
                )

            part_changes["payment_mode"] = new_mode

        if "gateway_name" in update_keys:
            gateway_name = _text_or_none(data.get("gateway_name"))

            if gateway_name and len(gateway_name) > 50:
                return CustomResponse.errorResponse(
                    description="gateway_name can be at most 50 characters."
                )

            part_changes["gateway_name"] = gateway_name

        reference_keys = update_keys & set(REFERENCE_FIELDS)
        part_edit = bool(update_keys & self.PART_FIELDS)

        # --------------------------------------------------
        # Load and update
        # --------------------------------------------------
        try:
            with transaction.atomic():

                base_queryset = (
                    StudentFeePayment.objects
                    .select_for_update()
                    .select_related("student_fee__student")
                    .order_by("created_at", "id")
                )

                anchor = None

                if payment_uuid is not None:
                    anchor = base_queryset.filter(
                        id=payment_uuid,
                        school=school,
                    ).first()

                    if anchor is None:
                        return CustomResponse.errorResponse(
                            description="Payment not found."
                        )

                    current_collection = anchor.collection_number

                    # Before the backfill a row may have no collection
                    # number yet: it is edited on its own.
                    receipt_rows = (
                        list(base_queryset.filter(
                            school=school,
                            collection_number=current_collection,
                        ))
                        if current_collection
                        else [anchor]
                    )

                elif collection_number:
                    current_collection = collection_number
                    receipt_rows = list(base_queryset.filter(
                        school=school,
                        collection_number=collection_number,
                    ))

                else:
                    matches = list(base_queryset.filter(
                        school=school,
                        receipt_number=receipt_number,
                    ))
                    collections = {row.collection_number for row in matches}

                    if len(collections) > 1:
                        return CustomResponse.errorResponse(
                            description=(
                                "This receipt number belongs to more than one "
                                "collection. Send collection_number instead."
                            )
                        )

                    current_collection = next(iter(collections), None)
                    receipt_rows = matches

                if not receipt_rows:
                    return CustomResponse.errorResponse(
                        description="Payment not found."
                    )

                current_receipt = receipt_rows[0].receipt_number

                if any(row.is_cancelled for row in receipt_rows):
                    return CustomResponse.errorResponse(
                        description="Cancelled payments cannot be edited."
                    )

                receipt_modes = sorted({row.payment_mode for row in receipt_rows})

                if receipt_changes.get("receipt_number") == current_receipt:
                    receipt_changes.pop("receipt_number")

                # ------------------------------------------
                # Pick the part
                # ------------------------------------------
                part_rows = []
                selected_mode = None

                if part_edit:
                    if anchor is not None:
                        selected_mode = anchor.payment_mode

                        if part_mode and part_mode != selected_mode:
                            return CustomResponse.errorResponse(
                                description=(
                                    "part_mode does not match the payment_id. "
                                    "Send one of them."
                                )
                            )
                    elif part_mode:
                        if part_mode not in receipt_modes:
                            return CustomResponse.errorResponse(
                                description=(
                                    f"This collection has no {part_mode} part. "
                                    f"Parts: {', '.join(receipt_modes)}."
                                )
                            )
                        selected_mode = part_mode
                    elif len(receipt_modes) == 1:
                        selected_mode = receipt_modes[0]
                    else:
                        return CustomResponse.errorResponse(
                            description=(
                                f"This collection is split into "
                                f"{' + '.join(receipt_modes)}. Send part_mode "
                                "to choose which part to edit."
                            )
                        )

                    part_rows = [
                        row for row in receipt_rows
                        if row.payment_mode == selected_mode
                    ]

                    # Changing CASH -> UPI when the receipt already has a
                    # UPI part would merge two parts.
                    new_mode = part_changes.get("payment_mode")

                    if new_mode == selected_mode:
                        part_changes.pop("payment_mode")
                    elif new_mode and new_mode in receipt_modes:
                        return CustomResponse.errorResponse(
                            description=(
                                f"This collection already has a {new_mode} part. "
                                "Edit that part instead."
                            )
                        )

                    # References: validate the part's FINAL state
                    first_part_row = part_rows[0]
                    final_mode = part_changes.get(
                        "payment_mode",
                        first_part_row.payment_mode,
                    )

                    if "payment_mode" in part_changes or reference_keys:
                        merged = {
                            field: (
                                data.get(field)
                                if field in reference_keys
                                else getattr(first_part_row, field)
                            )
                            for field in REFERENCE_FIELDS
                        }

                        references, reference_error = validate_payment_references(
                            final_mode,
                            merged,
                        )

                        if reference_error:
                            return CustomResponse.errorResponse(
                                description=reference_error
                            )

                        for field, value in references.items():
                            if getattr(first_part_row, field) != value:
                                part_changes[field] = value

                        if (
                            part_changes.get("utr_number")
                            and utr_used_by_other_payment(
                                school,
                                part_changes["utr_number"],
                                exclude_payment_ids=[row.id for row in part_rows],
                            )
                        ):
                            return CustomResponse.errorResponse(
                                description=(
                                    "This UTR number is already recorded "
                                    "for another payment."
                                )
                            )

                    if (
                        "gateway_name" in part_changes
                        and part_changes["gateway_name"] == first_part_row.gateway_name
                    ):
                        part_changes.pop("gateway_name")

                # Drop receipt changes that equal current values
                first_row = receipt_rows[0]
                for field in ("payment_date", "remarks"):
                    if (
                        field in receipt_changes
                        and receipt_changes[field] == getattr(first_row, field)
                    ):
                        receipt_changes.pop(field)

                if not receipt_changes and not part_changes:
                    return CustomResponse.errorResponse(
                        description="Nothing to update. Values are the same."
                    )

                if (
                    receipt_changes.get("receipt_number")
                    and (
                        receipt_number_in_use(
                            school,
                            receipt_changes["receipt_number"],
                            exclude_collection=current_collection,
                        )
                        if current_collection
                        else StudentFeePayment.objects.filter(
                            school=school,
                            receipt_number=receipt_changes["receipt_number"],
                        ).exclude(id__in=[row.id for row in receipt_rows]).exists()
                    )
                ):
                    return CustomResponse.errorResponse(
                        description="New receipt number already exists."
                    )

                def snapshot(row, fields):
                    return {
                        field: (
                            str(getattr(row, field))
                            if getattr(row, field) is not None else None
                        )
                        for field in fields
                    }

                old_values = {
                    "receipt": snapshot(first_row, receipt_changes),
                    "part": (
                        snapshot(part_rows[0], part_changes) if part_rows else {}
                    ),
                }

                # ------------------------------------------
                # Save
                # ------------------------------------------
                part_row_ids = {row.id for row in part_rows}

                for row in receipt_rows:
                    changed = []

                    for field, value in receipt_changes.items():
                        setattr(row, field, value)
                        changed.append(field)

                    if row.id in part_row_ids:
                        for field, value in part_changes.items():
                            setattr(row, field, value)
                            changed.append(field)

                    if changed:
                        row.save(update_fields=[*changed, "updated_at"])

        except IntegrityError as exc:
            application_logger.warning(
                "student_fee_payment_update_integrity_error",
                school_id=str(school.id),
                collection_number=collection_number,
                receipt_number=receipt_number,
                error=str(exc),
            )

            return CustomResponse.errorResponse(
                description=(
                    "This change conflicts with another payment. "
                    "Please check the receipt number and try again."
                )
            )

        except Exception:
            application_logger.exception(
                "student_fee_payment_update_failed",
                school_id=str(school.id),
                receipt_number=receipt_number,
                payment_id=str(payment_uuid) if payment_uuid else None,
                requested_by=str(request.user.id),
            )

            return CustomResponse.errorResponse(
                description="Failed to update student fee payment."
            )

        student = first_row.student_fee.student

        def stringify(values):
            return {
                field: (str(value) if value is not None else None)
                for field, value in values.items()
            }

        # Money record edited: keep before/after in the audit log.
        audit_logger.info(
            "student_fee_payment_edited",
            school_id=str(school.id),
            collection_number=first_row.collection_number,
            receipt_number=first_row.receipt_number,
            part_mode=selected_mode,
            student_id=str(student.id),
            old_values=old_values,
            new_values={
                "receipt": stringify(receipt_changes),
                "part": stringify(part_changes),
            },
            edited_by=str(request.user.id),
        )

        application_logger.info(
            "student_fee_payment_updated",
            school_id=str(school.id),
            collection_number=first_row.collection_number,
            old_receipt_number=current_receipt or None,
            receipt_number=first_row.receipt_number,
            part_mode=selected_mode,
            student_id=str(student.id),
            updated_fields=sorted([*receipt_changes, *part_changes]),
            updated_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            description="Student fee payment updated successfully.",
            data={
                "student_id": str(student.id),
                "student_name": student.name,
                "collection_number": first_row.collection_number,
                "receipt_number": first_row.receipt_number,
                "payment_date": first_row.payment_date.isoformat(),
                "remarks": first_row.remarks,
                "total_amount": str(
                    sum((row.amount for row in receipt_rows), Decimal("0.00"))
                ),
                "is_split": len({row.payment_mode for row in receipt_rows}) > 1,
                "edited_part": (
                    part_changes.get("payment_mode", selected_mode)
                    if part_edit else None
                ),
                "updated_fields": sorted([*receipt_changes, *part_changes]),
                "payment_parts": _receipt_parts(receipt_rows),
            },
        )


class StudentFeePaymentListAPIView(APIView):
    """
    GET fee/payments?page=1&page_size=20

    Row view (default):        one page = page_size payment rows
    group_by=collection:       one page = page_size COLLECTIONS
                               (a collection is never split across pages)

    `total` (top level) = number of rows / collections across all pages.
    `data.total_amount` = sum of the whole filtered result, not just the page.
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_fee_payment.view"
    pagination_class = CustomPageNumberPagination

    def get(self, request):
        school = request.school
        params = request.query_params

        grade_id = params.get("grade_id")
        student_id = params.get("student_id")
        receipt_number = params.get("receipt_number")
        collection_number = params.get("collection_number")
        payment_mode = params.get("payment_mode")
        start_date = params.get("start_date")
        end_date = params.get("end_date")
        group_by = params.get("group_by")

        if group_by == "receipt":
            group_by = "collection"

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        application_logger.info(
            "student_fee_payment_list_requested",
            school_id=str(school.id),
            grade_id=grade_id,
            student_id=student_id,
            receipt_number=receipt_number,
            payment_mode=payment_mode,
            group_by=group_by,
            requested_by=str(request.user.id),
        )

        # --------------------------------------------------
        # Validate filters
        # --------------------------------------------------
        parsed_start_date = parse_date(start_date) if start_date else None
        parsed_end_date = parse_date(end_date) if end_date else None

        if start_date and parsed_start_date is None:
            return CustomResponse.errorResponse(
                description="Invalid start_date. Use YYYY-MM-DD."
            )

        if end_date and parsed_end_date is None:
            return CustomResponse.errorResponse(
                description="Invalid end_date. Use YYYY-MM-DD."
            )

        if parsed_start_date and parsed_end_date and parsed_start_date > parsed_end_date:
            return CustomResponse.errorResponse(
                description="start_date cannot be later than end_date."
            )

        if payment_mode and payment_mode not in StudentFeePayment.PaymentMode.values:
            return CustomResponse.errorResponse(
                description="Invalid payment mode."
            )

        if group_by not in (None, "", "collection"):
            return CustomResponse.errorResponse(
                description="Invalid group_by. Use collection."
            )

        grade_uuid = parse_uuid(grade_id) if grade_id else None
        student_uuid = parse_uuid(student_id) if student_id else None

        if grade_id and grade_uuid is None:
            return CustomResponse.errorResponse(description="Invalid grade_id.")

        if student_id and student_uuid is None:
            return CustomResponse.errorResponse(description="Invalid student_id.")

        try:
            queryset = (
                StudentFeePayment.objects
                .filter(school=school, is_cancelled=False)
                .select_related(
                    "student_fee",
                    "student_fee__student",
                    "student_fee__student__grade",
                    "student_fee__fee_type",
                    "collected_by",
                )
                .order_by("-payment_date", "-created_at")
            )

            if grade_uuid:
                queryset = queryset.filter(student_fee__student__grade_id=grade_uuid)

            if student_uuid:
                queryset = queryset.filter(student_fee__student_id=student_uuid)

            if receipt_number:
                queryset = queryset.filter(receipt_number__icontains=receipt_number)

            if collection_number:
                queryset = queryset.filter(collection_number=collection_number.strip())

            if payment_mode:
                if group_by == "collection":
                    # Keep whole collections that CONTAIN this mode, so a
                    # split collection still shows all its parts.
                    collections_with_mode = (
                        StudentFeePayment.objects
                        .filter(
                            school=school,
                            payment_mode=payment_mode,
                            is_cancelled=False,
                            collection_number__isnull=False,
                        )
                        .values("collection_number")
                    )
                    queryset = queryset.filter(collection_number__in=collections_with_mode)
                else:
                    queryset = queryset.filter(payment_mode=payment_mode)

            if parsed_start_date:
                queryset = queryset.filter(payment_date__date__gte=parsed_start_date)

            if parsed_end_date:
                queryset = queryset.filter(payment_date__date__lte=parsed_end_date)

            total_amount = queryset.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
            paginator = self.pagination_class()

            if group_by == "collection":
                # Paginate collection KEYS, then load only their rows.
                # Rows not yet backfilled (collection_number NULL) use
                # their own id as key, so they are not merged together.
                collection_keys = (
                    queryset
                    .annotate(
                        group_key=Coalesce(
                            "collection_number",
                            Cast("id", output_field=CharField()),
                        )
                    )
                    .values("group_key")
                    .annotate(
                        latest_date=Max("payment_date"),
                        latest_created=Max("created_at"),
                    )
                    .order_by("-latest_date", "-latest_created", "group_key")
                )

                total = collection_keys.count()
                page_keys = paginator.paginate_queryset(collection_keys, request, view=self)
                page_keys = [item["group_key"] for item in (page_keys or collection_keys)]

                rows = list(
                    queryset
                    .annotate(
                        group_key=Coalesce(
                            "collection_number",
                            Cast("id", output_field=CharField()),
                        )
                    )
                    .filter(group_key__in=page_keys)
                )

                data = self.build_collections(rows, total_amount, total, page_keys)

            else:
                total = queryset.count()
                page = paginator.paginate_queryset(queryset, request, view=self)
                rows = list(page if page is not None else queryset)

                data = {
                    "total_count": total,
                    "total_amount": str(total_amount),
                    "payments": [self.row_data(row) for row in rows],
                }

        except Exception:
            application_logger.exception(
                "student_fee_payment_list_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )

            return CustomResponse.errorResponse(
                description="Failed to fetch student fee payments."
            )

        application_logger.info(
            "student_fee_payment_list_fetched",
            school_id=str(school.id),
            row_count=len(rows),
            total=total,
            total_amount=str(total_amount),
            group_by=group_by,
            requested_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            description="Student fee payments fetched successfully.",
            data=data,
            total=total,
        )

    # --------------------------------------------------
    # Response builders
    # --------------------------------------------------
    @staticmethod
    def student_data(student):
        return {
            "id": str(student.id),
            "name": student.name,
            "admission_number": student.admission_number,
            "grade": (
                {"id": str(student.grade_id), "name": student.grade.name}
                if student.grade_id else None
            ),
        }

    @classmethod
    def row_data(cls, payment):
        fee = payment.student_fee
        student = fee.student

        return {
            "payment_id": str(payment.id),
            "collection_number": payment.collection_number,
            "receipt_number": payment.receipt_number,
            "student": cls.student_data(student),
            "grade": cls.student_data(student)["grade"],   # kept for old frontend
            "student_fee": {
                "id": str(fee.id),
                "fee_type": fee.fee_type.name,
                "total_amount": str(fee.total_amount),
                "concession_amount": str(fee.concession_amount),
                "late_fee": str(fee.late_fee),
                "paid_amount": str(fee.paid_amount),
                "status": fee.status,
            },
            "amount": str(payment.amount),
            "payment_mode": payment.payment_mode,
            "payment_date": payment.payment_date,
            "utr_number": payment.utr_number,
            "transaction_id": payment.transaction_id,
            "cheque_number": payment.cheque_number,
            "cheque_date": payment.cheque_date,
            "bank_name": payment.bank_name,
            "gateway_name": payment.gateway_name,
            "remarks": payment.remarks,
            "collected_by": (
                str(payment.collected_by_id) if payment.collected_by_id else None
            ),
        }

    @classmethod
    def build_collections(cls, rows, total_amount, total, page_keys):
        collections = {key: [] for key in page_keys}   # keeps page order

        for row in rows:
            collections[row.group_key].append(row)

        results = []

        for receipt_rows in collections.values():
            if not receipt_rows:
                continue

            first = receipt_rows[0]
            student = first.student_fee.student

            fees = {}
            for row in receipt_rows:
                fee = row.student_fee
                entry = fees.setdefault(fee.id, {
                    "student_fee_id": str(fee.id),
                    "fee_type": fee.fee_type.name,
                    "due_date": fee.due_date.isoformat() if fee.due_date else None,
                    "status": fee.status,
                    "amount": Decimal("0.00"),
                })
                entry["amount"] += row.amount

            results.append({
                "collection_number": first.collection_number,
                "receipt_number": first.receipt_number or None,
                "payment_date": first.payment_date,
                "student": cls.student_data(student),
                "total_amount": str(
                    sum((row.amount for row in receipt_rows), Decimal("0.00"))
                ),
                "is_split": len({row.payment_mode for row in receipt_rows}) > 1,
                "payment_parts": _receipt_parts(receipt_rows),
                "fees": [
                    {**entry, "amount": str(entry["amount"])}
                    for entry in fees.values()
                ],
                "remarks": first.remarks,
                "collected_by": (
                    str(first.collected_by_id) if first.collected_by_id else None
                ),
            })

        return {
            "total_count": total,
            "total_amount": str(total_amount),
            "collections": results,
        }
