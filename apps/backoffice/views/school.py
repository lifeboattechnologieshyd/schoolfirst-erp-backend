import uuid
from collections import Counter
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from datetime import datetime, date, timedelta
from django.core.exceptions import ValidationError
from django.core.validators import validate_email


from django.core.validators import validate_email
from django.db.models import Q, Prefetch, Count
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status

from apps.attendance.models import Leave, StaffAttendance, StudentAttendance
from apps.core.models import Roles, UserMaster, UserRoles
from apps.fee.models import FeeTemplate, StudentFeeAssignment, FeeConcession
from apps.homework.models import AssignmentSubmission, Assignment, HomeworkSubmission, Homework
from apps.school.models import School
from apps.school.models.school import AcademicYear, Grade, Section, Student, StudentDocument, Staff, StaffDocument, \
    Branch, Subject, SchoolDocumentType, SchoolDocument, SubjectGrade, SchoolBanner
from apps.timetable.models import TimetableEntry, Timetable, TimetableSubstitution
from apps.vocabbee.models import Grades
from shared.enums.roles import RolesEnum
from shared.helpers.family_zone import parse_uuid
from shared.helpers.rbac import check_permission
from shared.helpers.student import get_or_create_parent
from shared.mixins import CustomResponse, CustomPageNumberPagination
from shared.permissions import HasPermission
from openpyxl import load_workbook
from django.conf import settings

from openpyxl.styles import Font, PatternFill, Alignment
from django.http import HttpResponse
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from django.db import IntegrityError
from apps.core.models import (
    Roles,
    UserRoles,
)
from shared.permissions.rbac import HasPermission
from shared.enums.roles import RolesEnum
from django.db import transaction

from shared.utils.fee import generate_student_fees
from io import BytesIO

from openpyxl import Workbook

from django.http import HttpResponse, FileResponse

from rest_framework.views import APIView

from rest_framework.permissions import IsAuthenticated

from shared.utils.logger import audit_logger, application_logger



class SchoolAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "school.view"

    def get(self, request):

        school = request.school

        application_logger.info(
            "school_list_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        if school is None:

            application_logger.warning(
                "school_list_failed",
                reason="school_not_found",
                user_id=str(request.user.id),
            )

            return CustomResponse.errorResponse(
                description="School not found.",
            )

        try:

            check_permission(
                request,
                "school.view",
                school.id,
            )

            school = (
                School.objects
                .select_related("organization")
                .prefetch_related("branches")
                .filter(id=school.id)
                .first()
            )

            if school is None:

                application_logger.warning(
                    "school_list_failed",
                    reason="school_not_found",
                    school_id=str(request.school.id),
                    user_id=str(request.user.id),
                )

                return CustomResponse.errorResponse(
                    description="School not found.",
                )

            branches = []

            for branch in school.branches.all():

                branches.append({
                    "id": str(branch.id),
                    "name": branch.name,
                    "code": branch.code,
                    "status": branch.status,
                })

            data = {
                "id": str(school.id),
                "name": school.name,
                "code": school.code,
                "organization_name": (
                    school.organization.name
                    if school.organization
                    else None
                ),
                "address": school.address,
                "logo": school.logo,
                "city": school.city,
                "primary_color": school.primary_color,
                "secondary_color": school.secondary_color,
                "board": school.board,
                "email": school.email,
                "phone_number": school.phone_number,
                "principal_name": school.principal_name,
                "principal_email": school.principal_email,
                "established_year": school.established_year,
                "pincode": school.pincode,
                "website": school.website,
                "state": school.state,
                "country": school.country,
                "is_email_verified": school.is_email_verified,
                "is_phone_verified": school.is_phone_verified,
                "status": school.status,
                "latitude": school.latitude,
                "longitude": school.longitude,
                "branches": branches,
            }

            application_logger.info(
                "school_list_fetched",
                user_id=str(request.user.id),
                school_id=str(school.id),
                branch_count=len(branches),
            )

            return CustomResponse.successResponse(
                data=data,
            )

        except Exception as e:

            application_logger.exception(
                "school_list_failed",
                user_id=str(request.user.id),
                school_id=str(school.id) if school else None,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while fetching school.",
            )

class SchoolUpdateAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "school.update"

    def put(self, request):

        school = request.school

        application_logger.info(
            "school_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        if school is None:

            application_logger.warning(
                "school_update_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found.",
            )

        try:

            check_permission(
                request,
                "school.update",
                school.id,
            )

            school = School.objects.filter(
                id=school.id,
            ).first()

            if school is None:

                application_logger.warning(
                    "school_update_failed",
                    requested_by=str(request.user.id),
                    reason="school_not_found",
                )

                return CustomResponse.errorResponse(
                    description="School not found.",
                )

            school.name = request.data.get(
                "name",
                school.name,
            )

            school.address = request.data.get(
                "address",
                school.address,
            )

            school.city = request.data.get(
                "city",
                school.city,
            )

            school.state = request.data.get(
                "state",
                school.state,
            )

            school.status = request.data.get(
                "status",
                school.status,
            )

            school.primary_color = request.data.get(
                "primary_color",
                school.primary_color,
            )

            school.secondary_color = request.data.get(
                "secondary_color",
                school.secondary_color,
            )

            school.principal_name = request.data.get(
                "principal_name",
                school.principal_name,
            )

            school.principal_email = request.data.get(
                "principal_email",
                school.principal_email,
            )

            school.email = request.data.get(
                "email",
                school.email,
            )

            school.logo = request.data.get(
                "logo",
                school.logo,
            )

            school.board = request.data.get(
                "board",
                school.board,
            )

            school.website = request.data.get(
                "website",
                school.website,
            )

            school.country = request.data.get(
                "country",
                school.country,
            )

            school.pincode = request.data.get(
                "pincode",
                school.pincode,
            )
            school.latitude = request.data.get(
                "latitude",
                school.latitude,
            )
            school.longitude = request.data.get(
                "longitude",
                school.longitude,
            )

            school.save()

            application_logger.info(
                "school_updated",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                school_name=school.name,
            )

            return CustomResponse.successResponse(
                description="School updated successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "school_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )


class BranchAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "branch.create"

    def post(self, request):

        school = request.school

        application_logger.info(
            "branch_create_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            branch_name=request.data.get("name"),
        )

        if school is None:

            application_logger.warning(
                "branch_create_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found.",
            )

        try:

            check_permission(
                request,
                "branch.create",
                school.id,
            )

            branch = Branch.objects.create(
                school=school,
                name=request.data.get("name"),
                code=request.data.get("code"),
                email=request.data.get("email"),
                phone_number=request.data.get("phone_number"),
                address=request.data.get("address"),
                city=request.data.get("city"),
                state=request.data.get("state"),
                country=request.data.get("country", "India"),
                pincode=request.data.get("pincode"),
                branch_head_name=request.data.get("branch_head_name"),
                status=request.data.get(
                    "status",
                    Branch.Status.ACTIVE,
                ),
            )

            application_logger.info(
                "branch_created",
                requested_by=str(request.user.id),
                branch_id=str(branch.id),
                branch_name=branch.name,
                school_id=str(school.id),
            )

            return CustomResponse.successResponse(
                description="Branch created successfully.",
                data={
                    "id": str(branch.id),
                },
            )

        except Exception as e:

            application_logger.exception(
                "branch_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                branch_name=request.data.get("name"),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )


class BranchLISTAPIView(APIView):
    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "branch.view"

    def get(self, request):
        school = request.school
        search = request.query_params.get("search")

        application_logger.info(
            "branch_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            search=search,
        )

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found.",
            )

        try:
            check_permission(
                request,
                "branch.view",
                school.id,
            )

            queryset = (
                Branch.objects.filter(school=school)
                .select_related("school")
                .annotate(
                    total_students=Count("students", distinct=True),
                    total_staffs=Count("staffs", distinct=True),
                )
            )

            if search:
                queryset = queryset.filter(
                    name__icontains=search,
                )

            data = []

            for branch in queryset:
                data.append({
                    "id": str(branch.id),
                    "school_id": str(branch.school_id),
                    "school_name": branch.school.name,
                    "name": branch.name,
                    "code": branch.code,
                    "email": branch.email,
                    "phone_number": branch.phone_number,
                    "city": branch.city,
                    "address": branch.address,
                    "state": branch.state,
                    "country": branch.country,
                    "pincode": branch.pincode,
                    "branch_head_name": branch.branch_head_name,
                    "status": branch.status,
                    "total_students": branch.total_students,
                    "total_staffs": branch.total_staffs,
                })

            application_logger.info(
                "branch_list_fetched",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                search=search,
                returned_count=len(data),
            )

            return CustomResponse.successResponse(
                description="Branch list fetched successfully.",
                data=data,
            )

        except Exception as e:
            application_logger.exception(
                "branch_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                search=search,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )



class BranchUpdateAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "branch.update"

    def put(
        self,
        request,
        branch_id,
    ):

        school = request.school

        application_logger.info(
            "branch_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            branch_id=str(branch_id),
        )

        if school is None:

            return CustomResponse.errorResponse(
                description="School not found.",
            )

        try:

            check_permission(
                request,
                "branch.update",
                school.id,
            )

            branch = Branch.objects.filter(
                id=branch_id,
                school=school,
            ).first()

            if branch is None:

                application_logger.warning(
                    "branch_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    branch_id=str(branch_id),
                    reason="branch_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Branch not found.",
                )

            branch.name = request.data.get(
                "name",
                branch.name,
            )

            branch.address = request.data.get(
                "address",
                branch.address,
            )

            branch.city = request.data.get(
                "city",
                branch.city,
            )

            branch.state = request.data.get(
                "state",
                branch.state,
            )

            branch.country = request.data.get(
                "country",
                branch.country,
            )

            branch.pincode = request.data.get(
                "pincode",
                branch.pincode,
            )

            branch.email = request.data.get(
                "email",
                branch.email,
            )

            branch.phone_number = request.data.get(
                "phone_number",
                branch.phone_number,
            )

            branch.branch_head_name = request.data.get(
                "branch_head_name",
                branch.branch_head_name,
            )

            branch.status = request.data.get(
                "status",
                branch.status,
            )

            branch.save()

            application_logger.info(
                "branch_updated",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                branch_id=str(branch.id),
                branch_name=branch.name,
            )

            return CustomResponse.successResponse(
                description="Branch updated successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "branch_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                branch_id=str(branch_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )


class CreateAcademicYearAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "academic_year.create"

    def post(self, request):

        school = request.school

        audit_logger.info(
            "academic_year_create_started",
            performed_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        if school is None:
            audit_logger.warning(
                "academic_year_create_failed",
                performed_by=str(request.user.id),
                reason="school_not_found",
            )
            return CustomResponse.errorResponse(description="School not found.")

        academic_year = AcademicYear.objects.create(
            school=school,
            name=request.data.get("name"),
            start_date=request.data.get("start_date"),
            end_date=request.data.get("end_date"),
            status=request.data.get("status", "ACTIVE"),
        )

        audit_logger.info(
            "academic_year_created",
            performed_by=str(request.user.id),
            academic_year_id=str(academic_year.id),
            school_id=str(school.id),
            name=academic_year.name,
            status=academic_year.status,
        )

        return CustomResponse.successResponse(
            description="Academic year created successfully",
            data={"id": academic_year.id},
        )


class AcademicYearListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "academic_year.view"

    def get(self, request):

        school = request.school

        application_logger.info(
            "academic_years_fetch_started",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        queryset = AcademicYear.objects.filter(school=school).order_by("-created_at")

        data = [
            {
                "id": obj.id,
                "name": obj.name,
                "start_date": obj.start_date,
                "end_date": obj.end_date,
                "status": obj.status,
            }
            for obj in queryset
        ]

        application_logger.info(
            "academic_years_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            total_count=len(data),
        )

        return CustomResponse.successResponse(data=data)



class UpdateAcademicYearAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "academic_year.update"

    def put(self, request, academic_year_id):

        school = request.school

        audit_logger.info(
            "academic_year_update_started",
            performed_by=str(request.user.id),
            academic_year_id=str(academic_year_id),
            school_id=str(school.id) if school else None,
        )

        academic_year = AcademicYear.objects.filter(id=academic_year_id, school=school).first()

        if academic_year is None:
            audit_logger.warning(
                "academic_year_update_failed",
                performed_by=str(request.user.id),
                academic_year_id=str(academic_year_id),
                school_id=str(school.id) if school else None,
                reason="academic_year_not_found",
            )
            return CustomResponse.errorResponse(description="Academic year not found.")

        old_status = academic_year.status

        academic_year.name = request.data.get("name", academic_year.name)
        academic_year.start_date = request.data.get("start_date", academic_year.start_date)
        academic_year.end_date = request.data.get("end_date", academic_year.end_date)
        academic_year.status = request.data.get("status", academic_year.status)
        academic_year.save()

        audit_logger.info(
            "academic_year_updated",
            performed_by=str(request.user.id),
            academic_year_id=str(academic_year.id),
            school_id=str(school.id),
            name=academic_year.name,
            old_status=old_status,
            new_status=academic_year.status,
        )

        return CustomResponse.successResponse(description="Academic year updated successfully")

class CreateGradeAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "grade.create"

    def post(self, request):

        school = request.school

        audit_logger.info(
            "grade_create_started",
            performed_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        academic_year = AcademicYear.objects.filter(id=request.data.get("academic_year_id"), school=school).first()

        if academic_year is None:
            audit_logger.warning(
                "grade_create_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                academic_year_id=request.data.get("academic_year_id"),
                reason="academic_year_not_found",
            )
            return CustomResponse.errorResponse(description="Academic Year not found.")
        branch_id = request.data.get("branch_id")
        branch = None

        if branch_id:
            branch = Branch.objects.filter(
                id=branch_id,
                school=school,
            ).first()

            if branch is None:
                audit_logger.warning(
                    "grade_create_failed",
                    performed_by=str(request.user.id),
                    school_id=str(school.id),
                    branch_id=str(branch_id),
                    reason="branch_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Branch not found."
                )
        standard_grade_id = request.data.get("standard_grade_id")
        standard_grade = None

        if standard_grade_id:
            standard_grade = Grades.objects.filter(
                id=standard_grade_id,
                is_active=True,
                is_deleted=False,
            ).first()

            if standard_grade is None:
                audit_logger.warning(
                    "grade_create_failed",
                    performed_by=str(request.user.id),
                    school_id=str(school.id),
                    standard_grade_id=str(standard_grade_id),
                    reason="standard_grade_not_found",
                )
                return CustomResponse.errorResponse(
                    description="Standard grade not found."
                )

        grade_name = request.data.get("name")

        if Grade.objects.filter(school=school, academic_year=academic_year, name=grade_name,branch=branch).exists():
            audit_logger.warning(
                "grade_create_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                academic_year_id=str(academic_year.id),
                grade_name=grade_name,
                reason="grade_already_exists",
            )
            return CustomResponse.errorResponse(description="Grade already exists.")

        grade = Grade.objects.create(
            school=school,
            academic_year=academic_year,
            branch=branch,
            name=grade_name,
            display_order=request.data.get("display_order"),
            standard_grade=standard_grade,
            status=request.data.get("status", Grade.Status.ACTIVE),
        )

        audit_logger.info(
            "grade_created",
            performed_by=str(request.user.id),
            grade_id=str(grade.id),
            school_id=str(school.id),
            academic_year_id=str(academic_year.id),
            grade_name=grade.name,
            status=grade.status,
            standard_grade_id=str(standard_grade.id) if standard_grade else None,

        )

        return CustomResponse.successResponse(
            description="Grade created successfully.",
            data={"id": str(grade.id)},
        )

class GradeListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "grade.view"

    def get(self, request):

        school = request.school
        branch_id = request.headers.get("X-Branch-Id")

        application_logger.info(
            "grades_fetch_started",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            branch_id=branch_id,
        )

        if school is None:

            application_logger.warning(
                "grades_fetch_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        # Base queryset - all grades for the school
        grades = Grade.objects.select_related(
            "school",
            "academic_year",
            "branch",
            "standard_grade",

        ).filter(
            school=school,
        )

        branch = None

        # Branch is optional
        if branch_id:

            branch = Branch.objects.filter(
                id=branch_id,
                school=school,
            ).first()

            if branch is None:

                application_logger.warning(
                    "grades_fetch_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    branch_id=branch_id,
                    reason="branch_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Branch not found."
                )

            grades = grades.filter(
                branch=branch,
            )

        grades = grades.order_by(
            "display_order"
        )

        data = [
            {
                "id": str(grade.id),
                "school": grade.school.name,
                "branch": (
                    {
                        "id": str(grade.branch.id),
                        "name": grade.branch.name,
                    }
                    if grade.branch
                    else None
                ),
                "academic_year": grade.academic_year.name,
                "name": grade.name,
                "display_order": grade.display_order,
                "standard_grade": (
                    {
                        "id": str(grade.standard_grade.id),
                        "name": grade.standard_grade.name,
                    }
                    if grade.standard_grade
                    else None
                ),
                "status": grade.status,
            }
            for grade in grades
        ]

        application_logger.info(
            "grades_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            branch_id=str(branch.id) if branch else None,
            total_count=len(data),
        )

        return CustomResponse.successResponse(
            data=data
        )


class UpdateGradeAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "grade.update"

    def put(self, request, grade_id):

        school = request.school

        audit_logger.info(
            "grade_update_started",
            performed_by=str(request.user.id),
            grade_id=str(grade_id),
            school_id=str(school.id) if school else None,
        )

        if school is None:
            audit_logger.warning(
                "grade_update_failed",
                performed_by=str(request.user.id),
                grade_id=str(grade_id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        grade = Grade.objects.filter(
            id=grade_id,
            school=school,
        ).first()

        if grade is None:
            audit_logger.warning(
                "grade_update_failed",
                performed_by=str(request.user.id),
                grade_id=str(grade_id),
                school_id=str(school.id),
                reason="grade_not_found",
            )

            return CustomResponse.errorResponse(
                description="Grade not found."
            )

        old_name = grade.name
        old_branch_id = grade.branch_id
        old_academic_year_id = grade.academic_year_id
        old_display_order = grade.display_order
        old_status = grade.status
        old_standard_grade_id = grade.standard_grade_id

        # --------------------------------------------------
        # Academic Year
        # --------------------------------------------------

        academic_year = grade.academic_year

        if "academic_year_id" in request.data:

            academic_year_id = request.data.get(
                "academic_year_id"
            )

            academic_year = AcademicYear.objects.filter(
                id=academic_year_id,
                school=school,
            ).first()

            if academic_year is None:

                audit_logger.warning(
                    "grade_update_failed",
                    performed_by=str(request.user.id),
                    grade_id=str(grade_id),
                    school_id=str(school.id),
                    academic_year_id=academic_year_id,
                    reason="academic_year_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Academic Year not found."
                )

        # --------------------------------------------------
        # Branch
        # --------------------------------------------------

        branch = grade.branch

        if "branch_id" in request.data:

            branch_id = request.data.get(
                "branch_id"
            )

            if branch_id:

                branch = Branch.objects.filter(
                    id=branch_id,
                    school=school,
                ).first()

                if branch is None:

                    audit_logger.warning(
                        "grade_update_failed",
                        performed_by=str(request.user.id),
                        grade_id=str(grade_id),
                        school_id=str(school.id),
                        branch_id=branch_id,
                        reason="branch_not_found",
                    )

                    return CustomResponse.errorResponse(
                        description="Branch not found."
                    )

            else:
                branch = None
        # --------------------------------------------------
        # Standard Grade (Family Zone mapping)
        # --------------------------------------------------

        standard_grade = grade.standard_grade

        if "standard_grade_id" in request.data:

            standard_grade_id = request.data.get("standard_grade_id")

            if standard_grade_id:

                standard_grade = Grades.objects.filter(
                    id=standard_grade_id,
                    is_active=True,
                    is_deleted=False,
                ).first()

                if standard_grade is None:

                    audit_logger.warning(
                        "grade_update_failed",
                        performed_by=str(request.user.id),
                        grade_id=str(grade_id),
                        school_id=str(school.id),
                        standard_grade_id=str(standard_grade_id),
                        reason="standard_grade_not_found",
                    )

                    return CustomResponse.errorResponse(
                        description="Standard grade not found."
                    )

            else:
                standard_grade = None

        # --------------------------------------------------
        # Grade Name
        # --------------------------------------------------

        grade_name = request.data.get(
            "name",
            grade.name,
        )

        if grade_name:
            grade_name = grade_name.strip()

        if not grade_name:

            return CustomResponse.errorResponse(
                description="Grade name is required."
            )

        # --------------------------------------------------
        # Duplicate Grade Validation
        # --------------------------------------------------

        grade_exists = Grade.objects.filter(
            school=school,
            academic_year=academic_year,
            branch=branch,
            name=grade_name,
        ).exclude(
            id=grade.id
        ).exists()

        if grade_exists:

            audit_logger.warning(
                "grade_update_failed",
                performed_by=str(request.user.id),
                grade_id=str(grade_id),
                school_id=str(school.id),
                academic_year_id=str(academic_year.id),
                branch_id=str(branch.id) if branch else None,
                grade_name=grade_name,
                reason="grade_already_exists",
            )

            return CustomResponse.errorResponse(
                description="Grade already exists."
            )

        # --------------------------------------------------
        # Update
        # --------------------------------------------------

        grade.name = grade_name
        grade.branch = branch
        grade.academic_year = academic_year
        grade.standard_grade = standard_grade

        if "display_order" in request.data:
            grade.display_order = request.data.get(
                "display_order"
            )

        if "status" in request.data:
            grade.status = request.data.get(
                "status"
            )

        grade.save()

        # --------------------------------------------------
        # Audit Log
        # --------------------------------------------------

        audit_logger.info(
            "grade_updated",
            performed_by=str(request.user.id),
            grade_id=str(grade.id),
            school_id=str(school.id),

            old_name=old_name,
            new_name=grade.name,

            old_branch_id=(
                str(old_branch_id)
                if old_branch_id
                else None
            ),
            new_branch_id=(
                str(grade.branch_id)
                if grade.branch_id
                else None
            ),

            old_academic_year_id=(
                str(old_academic_year_id)
                if old_academic_year_id
                else None
            ),
            new_academic_year_id=(
                str(grade.academic_year_id)
                if grade.academic_year_id
                else None
            ),

            old_display_order=old_display_order,
            new_display_order=grade.display_order,

            old_status=old_status,
            new_status=grade.status,
            old_standard_grade_id=str(old_standard_grade_id) if old_standard_grade_id else None,
            new_standard_grade_id=str(grade.standard_grade_id) if grade.standard_grade_id else None,
        )

        return CustomResponse.successResponse(data={},

            description="Grade updated successfully.",


        )
class CreateSectionAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "section.create"

    def post(self, request):

        school = request.school

        audit_logger.info(
            "section_create_started",
            performed_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        grade = Grade.objects.filter(id=request.data.get("grade_id"), school=school).first()

        if grade is None:
            audit_logger.warning(
                "section_create_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                grade_id=request.data.get("grade_id"),
                reason="grade_not_found",
            )
            return CustomResponse.errorResponse(description="Grade not found.")

        branch = None
        branch_id = request.data.get("branch_id")

        if branch_id:
            branch = Branch.objects.filter(id=branch_id, school=school).first()

            if branch is None:
                audit_logger.warning(
                    "section_create_failed",
                    performed_by=str(request.user.id),
                    school_id=str(school.id),
                    grade_id=str(grade.id),
                    branch_id=branch_id,
                    reason="branch_not_found",
                )
                return CustomResponse.errorResponse(description="Branch not found.")

        section_name = request.data.get("name")

        if Section.objects.filter(grade=grade, branch=branch, name=section_name).exists():
            audit_logger.warning(
                "section_create_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                grade_id=str(grade.id),
                branch_id=str(branch.id) if branch else None,
                section_name=section_name,
                reason="section_already_exists",
            )
            return CustomResponse.errorResponse(description="Section already exists.")

        class_teacher = None
        class_teacher_id = request.data.get("class_teacher_id")

        if class_teacher_id:
            class_teacher = Staff.objects.filter(
                id=class_teacher_id,
                school=school,
                branch=branch,
                staff_type=Staff.StaffType.TEACHER,
            ).first()

            if class_teacher is None:
                audit_logger.warning(
                    "section_create_failed",
                    performed_by=str(request.user.id),
                    school_id=str(school.id),
                    grade_id=str(grade.id),
                    branch_id=str(branch.id) if branch else None,
                    class_teacher_id=class_teacher_id,
                    reason="invalid_class_teacher",
                )
                return CustomResponse.errorResponse(description="Invalid class teacher.")

        section = Section.objects.create(
            grade=grade,
            branch=branch,
            name=section_name,
            class_teacher=class_teacher,
            capacity=request.data.get("capacity", 40),
            status=request.data.get("status", Section.Status.ACTIVE),
        )

        audit_logger.info(
            "section_created",
            performed_by=str(request.user.id),
            section_id=str(section.id),
            school_id=str(school.id),
            grade_id=str(grade.id),
            branch_id=str(branch.id) if branch else None,
            class_teacher_id=str(class_teacher.id) if class_teacher else None,
            section_name=section.name,
            capacity=section.capacity,
            status=section.status,
        )

        return CustomResponse.successResponse(
            description="Section created successfully.",
            data={"id": str(section.id)},
        )


class SectionListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "section.view"

    def get(self, request):

        school = request.school
        branch_id = request.headers.get("X-Branch-Id")
        grade_id = request.query_params.get("grade_id")

        application_logger.info(
            "sections_fetch_started",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            branch_id=branch_id,
        )

        sections = Section.objects.select_related("grade", "grade__school", "branch", "class_teacher",).annotate(
        student_count=Count("students", distinct=True)
    ).filter(grade__school=school)

        if grade_id:
            sections = sections.filter(grade_id=grade_id)

        if branch_id:
            sections = sections.filter(branch_id=branch_id)

        data = [
            {
                "id": str(section.id),
                "school": section.grade.school.name,
                "branch": {
                    "id": str(section.branch.id),
                    "name": section.branch.name,
                } if section.branch else None,
                "grade":{
                    "id":str(section.grade.id),
                    "name":section.grade.name,
                },


                "name": section.name,
                "class_teacher": {
                    "id": str(section.class_teacher.id),
                    "employee_id": section.class_teacher.employee_id,
                    "name": section.class_teacher.name,
                    "mobile": section.class_teacher.mobile,
                    "staff_type": section.class_teacher.staff_type,
                } if section.class_teacher else None,
                "capacity": section.capacity,
                "student_count": section.student_count,
                "status": section.status,
            }
            for section in sections
        ]

        application_logger.info(
            "sections_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            branch_id=branch_id,
            total_count=len(data),
        )

        return CustomResponse.successResponse(data=data)


class UpdateSectionAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "section.update"

    def put(self, request, section_id):

        school = request.school

        audit_logger.info(
            "section_update_started",
            performed_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            section_id=str(section_id),
        )

        if school is None:
            audit_logger.warning(
                "section_update_failed",
                performed_by=str(request.user.id),
                section_id=str(section_id),
                reason="school_not_found",
            )
            return CustomResponse.errorResponse(description="School not found.")

        section = Section.objects.select_related("grade", "branch", "class_teacher").filter(
            id=section_id,
            grade__school=school,
        ).first()

        if section is None:
            audit_logger.warning(
                "section_update_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                section_id=str(section_id),
                reason="section_not_found",
            )
            return CustomResponse.errorResponse(description="Section not found.")

        old_name = section.name
        old_branch_id = str(section.branch_id) if section.branch_id else None
        old_capacity = section.capacity
        old_status = section.status
        old_class_teacher_id = str(section.class_teacher_id) if section.class_teacher_id else None

        branch = section.branch

        if "branch_id" in request.data:
            branch_id = request.data.get("branch_id")

            if branch_id in [None, ""]:
                branch = None
            else:
                branch = Branch.objects.filter(id=branch_id, school=school).first()

                if branch is None:
                    audit_logger.warning(
                        "section_update_failed",
                        performed_by=str(request.user.id),
                        school_id=str(school.id),
                        section_id=str(section.id),
                        branch_id=branch_id,
                        reason="branch_not_found",
                    )
                    return CustomResponse.errorResponse(description="Branch not found.")

        name = request.data.get("name", section.name)

        if Section.objects.filter(grade=section.grade, branch=branch, name=name).exclude(id=section.id).exists():
            audit_logger.warning(
                "section_update_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                section_id=str(section.id),
                grade_id=str(section.grade_id),
                branch_id=str(branch.id) if branch else None,
                section_name=name,
                reason="section_already_exists",
            )
            return CustomResponse.errorResponse(description="Section already exists.")

        capacity = request.data.get("capacity", section.capacity)

        try:
            capacity = int(capacity)
        except (TypeError, ValueError):
            audit_logger.warning(
                "section_update_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                section_id=str(section.id),
                reason="invalid_capacity",
            )
            return CustomResponse.errorResponse(description="Invalid capacity.")

        if capacity <= 0:
            audit_logger.warning(
                "section_update_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                section_id=str(section.id),
                capacity=capacity,
                reason="capacity_must_be_greater_than_zero",
            )
            return CustomResponse.errorResponse(description="Capacity must be greater than zero.")

        status = request.data.get("status", section.status)

        if status not in Section.Status.values:
            audit_logger.warning(
                "section_update_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                section_id=str(section.id),
                status=status,
                reason="invalid_status",
            )
            return CustomResponse.errorResponse(description="Invalid status.")

        if "class_teacher_id" in request.data:
            class_teacher_id = request.data.get("class_teacher_id")

            if class_teacher_id:
                class_teacher = Staff.objects.filter(
                    id=class_teacher_id,
                    school=school,
                    branch=branch,
                    staff_type=Staff.StaffType.TEACHER,
                ).first()

                if class_teacher is None:
                    audit_logger.warning(
                        "section_update_failed",
                        performed_by=str(request.user.id),
                        school_id=str(school.id),
                        section_id=str(section.id),
                        class_teacher_id=class_teacher_id,
                        branch_id=str(branch.id) if branch else None,
                        reason="invalid_class_teacher",
                    )
                    return CustomResponse.errorResponse(description="Invalid class teacher.")

                section.class_teacher = class_teacher
            else:
                section.class_teacher = None

        elif section.class_teacher:
            teacher_branch_id = section.class_teacher.branch_id
            new_branch_id = branch.id if branch else None

            if teacher_branch_id != new_branch_id:
                section.class_teacher = None

        section.branch = branch
        section.name = name
        section.capacity = capacity
        section.status = status
        section.save()

        audit_logger.info(
            "section_updated",
            performed_by=str(request.user.id),
            school_id=str(school.id),
            section_id=str(section.id),
            grade_id=str(section.grade_id),
            old_name=old_name,
            new_name=section.name,
            old_branch_id=old_branch_id,
            new_branch_id=str(section.branch_id) if section.branch_id else None,
            old_capacity=old_capacity,
            new_capacity=section.capacity,
            old_status=old_status,
            new_status=section.status,
            old_class_teacher_id=old_class_teacher_id,
            new_class_teacher_id=str(section.class_teacher_id) if section.class_teacher_id else None,
        )

        return CustomResponse.successResponse(description="Section updated successfully.")


class CreateStudentAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student.create"

    def post(self, request):

        school = request.school

        audit_logger.info(
            "student_create_started",
            performed_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        required_fields = [
            "academic_year_id",
            "grade_id",
            "section_id",
            "admission_number",
            "roll_number",
            "name",
            "gender",
            "date_of_birth",
            "admission_date",
        ]

        for field in required_fields:
            if request.data.get(field) in [None, ""]:
                return CustomResponse.errorResponse(
                    description=f"{field} is required."
                )

        # --------------------------------------------------
        # BRANCH VALIDATION
        # --------------------------------------------------

        branch = None
        branch_id = request.data.get("branch_id")

        if branch_id:
            branch = Branch.objects.filter(
                id=branch_id,
                school=school,
            ).first()

            if branch is None:
                return CustomResponse.errorResponse(
                    description="Branch not found."
                )

        # --------------------------------------------------
        # ACADEMIC YEAR VALIDATION
        # --------------------------------------------------

        academic_year = AcademicYear.objects.filter(
            id=request.data.get("academic_year_id"),
            school=school,
        ).first()

        if academic_year is None:
            return CustomResponse.errorResponse(
                description="Academic year not found."
            )

        # --------------------------------------------------
        # GRADE VALIDATION
        # --------------------------------------------------

        grade = Grade.objects.filter(
            id=request.data.get("grade_id"),
            school=school,
        ).first()

        if grade is None:
            return CustomResponse.errorResponse(
                description="Grade not found."
            )

        # --------------------------------------------------
        # SECTION VALIDATION
        # --------------------------------------------------

        section = Section.objects.filter(
            id=request.data.get("section_id"),
            grade=grade,
        ).first()

        if section is None:
            return CustomResponse.errorResponse(
                description="Section not found."
            )

        # --------------------------------------------------
        # GENDER VALIDATION
        # --------------------------------------------------

        gender = request.data.get("gender")

        if gender not in Student.Gender.values:
            return CustomResponse.errorResponse(
                description="Invalid gender."
            )

        # --------------------------------------------------
        # BOARD VALIDATION
        # --------------------------------------------------

        board = request.data.get("board",)

        if board not in Student.Board.values:
            return CustomResponse.errorResponse(
                description="Invalid board."
            )



        # --------------------------------------------------
        # ENROLLMENT TYPE VALIDATION
        # --------------------------------------------------

        enrollment_type = request.data.get(
            "enrollment_type",
            Student.EnrollmentType.NEW,
        )

        if enrollment_type not in Student.EnrollmentType.values:
            return CustomResponse.errorResponse(
                description="Invalid enrollment type."
            )

        # --------------------------------------------------
        # ADMISSION NUMBER VALIDATION
        # --------------------------------------------------

        admission_number = request.data.get(
            "admission_number"
        ).strip()

        if Student.objects.filter(
            school=school,
            admission_number=admission_number,
        ).exists():
            return CustomResponse.errorResponse(
                description="Admission number already exists."
            )

        # --------------------------------------------------
        # ROLL NUMBER VALIDATION
        # --------------------------------------------------

        roll_number = request.data.get("roll_number")

        if Student.objects.filter(
            section=section,
            roll_number=roll_number,
        ).exists():
            return CustomResponse.errorResponse(
                description="Roll number already exists in this section."
            )

        # --------------------------------------------------
        # BLOOD GROUP VALIDATION
        # --------------------------------------------------

        valid_blood_groups = [
            "A+", "A-", "B+", "B-",
            "AB+", "AB-", "O+", "O-",
        ]

        blood_group = request.data.get("blood_group")

        if blood_group and blood_group not in valid_blood_groups:
            return CustomResponse.errorResponse(
                description="Invalid blood group."
            )

        # --------------------------------------------------
        # CREATE STUDENT
        # --------------------------------------------------

        try:
            with transaction.atomic():

                student = Student.objects.create(
                    school=school,
                    branch=branch,
                    board=board,
                    academic_year=academic_year,
                    grade=grade,
                    section=section,

                    admission_number=admission_number,
                    roll_number=roll_number,
                    name=request.data.get("name").strip(),
                    gender=gender,

                    date_of_birth=request.data.get("date_of_birth"),
                    admission_date=request.data.get("admission_date"),
                    enrollment_type=enrollment_type,

                    status=request.data.get(
                        "status",
                        Student.Status.ACTIVE,
                    ),

                    place_of_birth=request.data.get("place_of_birth"),
                    blood_group=blood_group,
                    photo_url=request.data.get("photo_url"),
                    nationality=request.data.get("nationality", "Indian"),
                    mother_tongue=request.data.get("mother_tongue"),

                    aadhaar_number=request.data.get("aadhaar_number"),
                    religion=request.data.get("religion"),
                    caste=request.data.get("caste"),
                    sub_caste=request.data.get("sub_caste"),
                    student_category=request.data.get("student_category"),
                    identification_marks=request.data.get(
                        "identification_marks"
                    ),

                    email=request.data.get("email"),
                    address=request.data.get("address"),

                    emergency_contact_name=request.data.get(
                        "emergency_contact_name"
                    ),
                    emergency_contact_mobile=request.data.get(
                        "emergency_contact_mobile"
                    ),

                    father_name=request.data.get("father_name"),
                    father_mobile=request.data.get("father_mobile"),
                    father_occupation=request.data.get("father_occupation"),

                    mother_name=request.data.get("mother_name"),
                    mother_mobile=request.data.get("mother_mobile"),
                    mother_occupation=request.data.get("mother_occupation"),

                    guardian_name=request.data.get("guardian_name"),
                    guardian_mobile=request.data.get("guardian_mobile"),
                    guardian_occupation=request.data.get(
                        "guardian_occupation"
                    ),

                    previous_school_name=request.data.get(
                        "previous_school_name"
                    ),
                    previous_school_tc_number=request.data.get(
                        "previous_school_tc_number"
                    ),
                    previous_exam_percentage=request.data.get(
                        "previous_exam_percentage"
                    ),


                )

            # Student creation is committed here.
            # Fee generation is handled separately.

            audit_logger.info(
                "student_created",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                student_id=str(student.id),
                admission_number=admission_number,
                grade_id=str(grade.id),
                section_id=str(section.id),
            )

        except Exception as e:

            audit_logger.exception(
                "student_create_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                admission_number=admission_number,
                reason="student_creation_exception",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        # --------------------------------------------------
        # OPTIONAL FEE GENERATION
        # --------------------------------------------------

        fee_generated = False
        fee_status = "NOT_CONFIGURED"
        fee_message = "Fee template not configured for this grade."

        try:

            fee_template = FeeTemplate.objects.filter(
                school=school,
                academic_year=academic_year,
                grade=grade,
                is_active=True,
            ).first()

            if fee_template:

                # ------------------------------------------
                # OPTIONAL FEE CONCESSION
                # ------------------------------------------

                concession = None
                fee_concession_id = request.data.get(
                    "fee_concession_id"
                )

                if fee_concession_id:

                    concession = FeeConcession.objects.filter(
                        id=fee_concession_id,
                        school=school,
                    ).first()

                    if concession is None:
                        raise ValueError(
                            "Fee concession not found."
                        )

                # ------------------------------------------
                # GENERATE STUDENT FEES
                # ------------------------------------------

                with transaction.atomic():

                    generate_student_fees(
                        student=student,
                        fee_template=fee_template,
                        concession=concession,
                    )

                fee_generated = True
                fee_status = "GENERATED"
                fee_message = "Student fees generated successfully."

                audit_logger.info(
                    "student_fee_generation_completed",
                    student_id=str(student.id),
                    school_id=str(school.id),
                    fee_template_id=str(fee_template.id),
                    fee_concession_id=(
                        str(concession.id) if concession else None
                    ),
                )

            else:

                audit_logger.warning(
                    "student_fee_template_not_configured",
                    student_id=str(student.id),
                    school_id=str(school.id),
                    academic_year_id=str(academic_year.id),
                    grade_id=str(grade.id),
                    admission_number=admission_number,
                )

        except Exception as fee_error:

            fee_status = "FAILED"
            fee_message = str(fee_error)

            audit_logger.exception(
                "student_fee_generation_failed",
                student_id=str(student.id),
                school_id=str(school.id),
                error=str(fee_error),
            )

        # --------------------------------------------------
        # FINAL RESPONSE
        # --------------------------------------------------

        return CustomResponse.successResponse(
            description="Student created successfully.",
            data={
                "student_id": str(student.id),
                "admission_number": student.admission_number,
                "name": student.name,
                "fee_generated": fee_generated,
                "fee_status": fee_status,
                "fee_message": fee_message,
            },
        )







class BulkUploadStudentAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student.bulk_upload"
    parser_classes = [MultiPartParser]

    # --------------------------------------------------
    # HELPER FUNCTIONS
    # --------------------------------------------------

    def parse_date(self, value):

        if not value:
            return None

        if isinstance(value, datetime):
            return value.date()

        if isinstance(value, date):
            return value

        return datetime.strptime(
            str(value).strip(),
            "%Y-%m-%d"
        ).date()

    def parse_decimal(self, value):

        if value in (None, ""):
            return None

        try:
            return Decimal(str(value).strip())

        except (InvalidOperation, ValueError):
            raise ValueError("Invalid decimal value.")

    def parse_mobile(self, value):

        if value in (None, ""):
            return None

        if isinstance(value, float) and value.is_integer():
            value = int(value)

        return str(value).strip()

    # --------------------------------------------------
    # POST - BULK UPLOAD STUDENTS
    # --------------------------------------------------

    def post(self, request):

        school = request.school

        audit_logger.info(
            "student_bulk_upload_started",
            performed_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        # --------------------------------------------------
        # SCHOOL VALIDATION
        # --------------------------------------------------

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )



        # --------------------------------------------------
        # QUERY PARAMETERS
        # --------------------------------------------------

        branch_id = request.query_params.get("branch_id")
        academic_year_id = request.query_params.get("academic_year_id")

        def is_valid_uuid(value):
            try:
                uuid.UUID(str(value))
                return True
            except (ValueError, TypeError, AttributeError):
                return False

        branch = None

        if branch_id:
            if not is_valid_uuid(branch_id):
                return CustomResponse.errorResponse(
                    description="Valid branch_id is required."
                )

            branch = Branch.objects.filter(
                id=branch_id,
                school=school
            ).first()

            if not branch:
                return CustomResponse.errorResponse(
                    description="Branch not found."
                )

        # Academic year is mandatory
        if not academic_year_id or not is_valid_uuid(academic_year_id):
            return CustomResponse.errorResponse(
                description="Valid academic_year_id is required."
            )

        academic_year = AcademicYear.objects.filter(
            id=academic_year_id,
            school=school
        ).first()

        if not academic_year:
            return CustomResponse.errorResponse(
                description="Academic year not found."
            )

        # --------------------------------------------------
        # FILE VALIDATION
        # --------------------------------------------------

        file = request.FILES.get("file")

        if not file:
            return CustomResponse.errorResponse(
                description="Excel file is required."
            )

        if not file.name.lower().endswith(".xlsx"):
            return CustomResponse.errorResponse(
                description="Only .xlsx files are supported."
            )

        try:
            workbook = load_workbook(
                file,
                data_only=True
            )

            # Use the first active worksheet.
            sheet = workbook.active

        except Exception:
            return CustomResponse.errorResponse(
                description="Invalid Excel file."
            )

        # --------------------------------------------------
        # READ HEADERS
        # --------------------------------------------------

        headers = [
            str(cell.value).strip()
            if cell.value is not None else ""
            for cell in sheet[1]
        ]

        while headers and headers[-1] == "":
            headers.pop()

        if not headers:
            return CustomResponse.errorResponse(
                description="Excel file has no headers."
            )

        if len(headers) != len(set(headers)):
            return CustomResponse.errorResponse(
                description="Duplicate column headers found."
            )

        required_headers = [
            "Grade",
            "Section",
            "Admission Number",
            "Roll Number",
            "Name",
            "Gender",
            "Date Of Birth",
            "Admission Date",
            "Fee Concession",
        ]

        missing_headers = [
            header for header in required_headers
            if header not in headers
        ]

        if missing_headers:
            return CustomResponse.errorResponse(
                description="Required columns are missing.",
                data={
                    "missing_headers": missing_headers
                }
            )

        # These values must come from query parameters.
        # if "Branch" in headers or "Academic Year" in headers:
        #     return CustomResponse.errorResponse(
        #         description=(
        #             "Do not include Branch or Academic Year in Excel. "
        #             "Pass branch_id and academic_year_id through query parameters."
        #         )
        #     )

        # Removed fields from the current template.
        removed_headers = [
            "Pickup Point",
            "Transport Required",
            "Hostel Type",
            "Hostel Required",
        ]

        if any(header in headers for header in removed_headers):
            return CustomResponse.errorResponse(
                description=(
                    "Pickup Point, Transport Required, Hostel Type "
                    "and Hostel Required are not supported in this template."
                )
            )

        # --------------------------------------------------
        # COUNTERS
        # --------------------------------------------------

        success_count = 0
        failed_count = 0

        fee_generated_count = 0
        fee_not_configured_count = 0
        fee_failed_count = 0

        errors = []
        fee_errors = []

        valid_blood_groups = [
            "A+", "A-", "B+", "B-",
            "AB+", "AB-", "O+", "O-"
        ]

        # --------------------------------------------------
        # PROCESS EXCEL ROWS
        # --------------------------------------------------

        for row_number, row in enumerate(
            sheet.iter_rows(min_row=2, values_only=True),
            start=2
        ):

            if not any(value is not None for value in row):
                continue

            data = {}

            try:

                data = dict(zip(headers, row))

                # ------------------------------------------
                # BASIC DETAILS
                # ------------------------------------------

                grade_name = str(
                    data.get("Grade") or ""
                ).strip()

                section_name = str(
                    data.get("Section") or ""
                ).strip()

                admission_number = str(
                    data.get("Admission Number") or ""
                ).strip()

                name = str(
                    data.get("Name") or ""
                ).strip()

                gender = str(
                    data.get("Gender") or ""
                ).strip().upper()

                roll_number = data.get("Roll Number")

                # ------------------------------------------
                # REQUIRED FIELD VALIDATION
                # ------------------------------------------

                if not grade_name:
                    raise ValueError("Grade is required.")

                if not section_name:
                    raise ValueError("Section is required.")

                if not admission_number:
                    raise ValueError("Admission number is required.")

                if not name:
                    raise ValueError("Student name is required.")

                if not gender:
                    raise ValueError("Gender is required.")

                if roll_number in (None, ""):
                    raise ValueError("Roll number is required.")

                try:
                    roll_number = int(roll_number)

                    if roll_number <= 0:
                        raise ValueError

                except (ValueError, TypeError, OverflowError):
                    raise ValueError(
                        "Roll number must be a positive integer."
                    )

                if gender not in Student.Gender.values:
                    raise ValueError(
                        "Invalid gender. Allowed values: MALE, FEMALE, OTHER."
                    )

                # ------------------------------------------
                # GRADE VALIDATION
                # ------------------------------------------

                grade = Grade.objects.filter(
                    school=school,
                    name__iexact=grade_name
                ).first()

                if not grade:
                    raise ValueError(
                        f"Grade '{grade_name}' not found."
                    )

                # ------------------------------------------
                # SECTION VALIDATION
                # ------------------------------------------

                section = Section.objects.filter(
                    grade=grade,
                    name__iexact=section_name
                ).first()

                if not section:
                    raise ValueError(
                        f"Section '{section_name}' not found "
                        f"for grade '{grade_name}' "
                    )

                # ------------------------------------------
                # BOARD VALIDATION
                # ------------------------------------------

                board = str(
                    data.get("Board") or Student.Board.STATE
                ).strip().upper()

                if board not in Student.Board.values:
                    raise ValueError(
                        "Invalid board. Allowed values: "
                        + ", ".join(Student.Board.values)
                    )

                # ------------------------------------------
                # ENROLLMENT TYPE VALIDATION
                # ------------------------------------------

                enrollment_type = str(
                    data.get("Enrollment Type")
                    or Student.EnrollmentType.NEW
                ).strip().upper()

                if enrollment_type not in Student.EnrollmentType.values:
                    raise ValueError(
                        "Invalid enrollment type. Allowed values: "
                        + ", ".join(Student.EnrollmentType.values)
                    )

                # ------------------------------------------
                # DATE VALIDATION
                # ------------------------------------------

                date_of_birth = self.parse_date(
                    data.get("Date Of Birth")
                )

                admission_date = self.parse_date(
                    data.get("Admission Date")
                )

                if not date_of_birth:
                    raise ValueError("Date of birth is required.")

                if not admission_date:
                    raise ValueError("Admission date is required.")

                # ------------------------------------------
                # BLOOD GROUP VALIDATION
                # ------------------------------------------

                blood_group = str(
                    data.get("Blood Group") or ""
                ).strip().upper() or None

                if blood_group and blood_group not in valid_blood_groups:
                    raise ValueError("Invalid blood group.")

                # ------------------------------------------
                # EMAIL VALIDATION
                # ------------------------------------------

                email = str(
                    data.get("Email") or ""
                ).strip().lower() or None

                if email:
                    try:
                        validate_email(email)
                    except ValidationError:
                        raise ValueError("Invalid email address.")

                # ------------------------------------------
                # MOBILE NUMBERS
                # ------------------------------------------

                emergency_contact_mobile = self.parse_mobile(
                    data.get("Emergency Contact Mobile")
                )

                father_mobile = self.parse_mobile(
                    data.get("Father Mobile")
                )

                mother_mobile = self.parse_mobile(
                    data.get("Mother Mobile")
                )

                guardian_mobile = self.parse_mobile(
                    data.get("Guardian Mobile")
                )

                for field_name, mobile in [
                    ("Emergency contact mobile", emergency_contact_mobile),
                    ("Father mobile", father_mobile),
                    ("Mother mobile", mother_mobile),
                    ("Guardian mobile", guardian_mobile),
                ]:

                    if mobile and (
                        not mobile.isdigit() or len(mobile) != 10
                    ):
                        raise ValueError(
                            f"{field_name} must contain exactly 10 digits."
                        )

                # ------------------------------------------
                # AADHAAR VALIDATION
                # ------------------------------------------

                aadhaar_number = self.parse_mobile(
                    data.get("Aadhaar Number")
                )

                if aadhaar_number:
                    if (
                        not aadhaar_number.isdigit()
                        or len(aadhaar_number) != 12
                    ):
                        raise ValueError(
                            "Aadhaar number must contain exactly 12 digits."
                        )

                # ------------------------------------------
                # DECIMAL VALIDATION
                # ------------------------------------------

                previous_exam_percentage = self.parse_decimal(
                    data.get("Previous Exam Percentage")
                )

                if previous_exam_percentage is not None:
                    if (
                        previous_exam_percentage < 0
                        or previous_exam_percentage > 100
                    ):
                        raise ValueError(
                            "Previous exam percentage must be between 0 and 100."
                        )

                # ------------------------------------------
                # DUPLICATE ADMISSION NUMBER
                # ------------------------------------------

                if Student.objects.filter(
                    school=school,
                    admission_number=admission_number
                ).exists():

                    raise ValueError(
                        f"Admission number '{admission_number}' already exists."
                    )

                # ------------------------------------------
                # DUPLICATE ROLL NUMBER
                # ------------------------------------------

                if Student.objects.filter(
                    section=section,
                    roll_number=roll_number
                ).exists():

                    raise ValueError(
                        f"Roll number '{roll_number}' already exists "
                        f"in section '{section_name}'."
                    )

                # ------------------------------------------
                # CREATE STUDENT
                # ------------------------------------------

                with transaction.atomic():

                    student = Student.objects.create(
                        school=school,
                        branch=branch,
                        academic_year=academic_year,
                        grade=grade,
                        section=section,

                        board=board,

                        admission_number=admission_number,
                        roll_number=roll_number,
                        name=name,
                        gender=gender,

                        date_of_birth=date_of_birth,
                        admission_date=admission_date,
                        enrollment_type=enrollment_type,

                        place_of_birth=data.get("Place Of Birth"),
                        blood_group=blood_group,
                        nationality=data.get("Nationality") or "Indian",
                        mother_tongue=data.get("Mother Tongue"),

                        aadhaar_number=aadhaar_number,
                        religion=data.get("Religion"),
                        caste=data.get("Caste"),
                        sub_caste=data.get("Sub Caste"),
                        student_category=data.get("Student Category"),
                        identification_marks=data.get("Identification Marks"),

                        email=email,
                        address=data.get("Address"),

                        emergency_contact_name=data.get(
                            "Emergency Contact Name"
                        ),
                        emergency_contact_mobile=emergency_contact_mobile,

                        father_name=data.get("Father Name"),
                        father_mobile=father_mobile,
                        father_occupation=data.get("Father Occupation"),

                        mother_name=data.get("Mother Name"),
                        mother_mobile=mother_mobile,
                        mother_occupation=data.get("Mother Occupation"),

                        guardian_name=data.get("Guardian Name"),
                        guardian_mobile=guardian_mobile,
                        guardian_occupation=data.get("Guardian Occupation"),

                        previous_school_name=data.get("Previous School"),
                        previous_school_tc_number=data.get(
                            "Previous School TC Number"
                        ),
                        previous_exam_percentage=previous_exam_percentage,

                        status=Student.Status.ACTIVE,
                    )

                # Student transaction has committed here.
                # Fee errors must not roll back student creation.

                success_count += 1

                audit_logger.info(
                    "student_bulk_upload_student_created",
                    performed_by=str(request.user.id),
                    school_id=str(school.id),
                    student_id=str(student.id),
                    admission_number=admission_number,
                    grade_id=str(grade.id),
                    section_id=str(section.id),
                )

                # ------------------------------------------
                # OPTIONAL FEE GENERATION
                # ------------------------------------------

                fee_template = FeeTemplate.objects.filter(
                    school=school,
                    academic_year=academic_year,
                    grade=grade,
                    is_active=True,
                ).first()

                if not fee_template:

                    fee_not_configured_count += 1

                    audit_logger.warning(
                        "student_fee_template_not_configured",
                        student_id=str(student.id),
                        school_id=str(school.id),
                        academic_year_id=str(academic_year.id),
                        grade_id=str(grade.id),
                        admission_number=admission_number,
                    )

                else:

                    try:

                        fee_concession_name = str(
                            data.get("Fee Concession") or ""
                        ).strip()

                        concession = None

                        if fee_concession_name:

                            concession = FeeConcession.objects.filter(
                                school=school,
                                name__iexact=fee_concession_name,
                            ).first()

                            if not concession:
                                raise ValueError(
                                    f"Fee concession '{fee_concession_name}' "
                                    "not found."
                                )

                        # Separate transaction for fee generation.
                        with transaction.atomic():

                            generate_student_fees(
                                student=student,
                                fee_template=fee_template,
                                concession=concession,
                            )

                        fee_generated_count += 1

                        audit_logger.info(
                            "student_fee_generation_completed",
                            student_id=str(student.id),
                            school_id=str(school.id),
                            fee_template_id=str(fee_template.id),
                        )

                    except Exception as fee_error:

                        fee_failed_count += 1

                        fee_errors.append({
                            "row": row_number,
                            "admission_number": admission_number,
                            "student_id": str(student.id),
                            "message": str(fee_error),
                        })

                        audit_logger.exception(
                            "student_fee_generation_failed",
                            student_id=str(student.id),
                            school_id=str(school.id),
                            fee_template_id=str(fee_template.id),
                            error=str(fee_error),
                        )

            except Exception as e:

                failed_count += 1

                errors.append({
                    "row": row_number,
                    "admission_number": data.get("Admission Number"),
                    "student_name": data.get("Name"),
                    "message": str(e),
                })

                audit_logger.exception(
                    "student_bulk_upload_row_failed",
                    performed_by=str(request.user.id),
                    school_id=str(school.id),
                    file_name=file.name,
                    row_number=row_number,
                    admission_number=data.get("Admission Number"),
                    student_name=data.get("Name"),
                    grade_name=data.get("Grade"),
                    section_name=data.get("Section"),
                    error=str(e),
                )

        # --------------------------------------------------
        # FINAL LOG
        # --------------------------------------------------

        audit_logger.info(
            "student_bulk_upload_completed",
            performed_by=str(request.user.id),
            school_id=str(school.id),
            file_name=file.name,
            total_records=success_count + failed_count,
            success_count=success_count,
            failed_count=failed_count,
            fee_generated_count=fee_generated_count,
            fee_not_configured_count=fee_not_configured_count,
            fee_failed_count=fee_failed_count,
        )

        # --------------------------------------------------
        # FINAL RESPONSE
        # --------------------------------------------------

        return CustomResponse.successResponse(
            description="Student bulk upload completed.",
            data={
                "total_records": success_count + failed_count,
                "success_count": success_count,
                "failed_count": failed_count,

                "fee_generated_count": fee_generated_count,
                "fee_not_configured_count": fee_not_configured_count,
                "fee_failed_count": fee_failed_count,

                "errors": errors,
                "fee_errors": fee_errors,
            },
        )




class DownloadStudentTemplateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student.bulk_upload"

    def get(self, request):

        school = request.school

        application_logger.info(
            "student_template_download_started",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        try:



            # --------------------------------------------------
            # CREATE WORKBOOK
            # --------------------------------------------------
            workbook = Workbook()

            sheet = workbook.active
            sheet.title = "Students"

            headers = [
                "Grade",
                "Section",
                "Board",
                "Admission Number",
                "Roll Number",
                "Name",
                "Gender",
                "Date Of Birth",
                "Admission Date",
                "Enrollment Type",
                "Place Of Birth",
                "Blood Group",
                "Nationality",
                "Mother Tongue",
                "Aadhaar Number",
                "Religion",
                "Caste",
                "Sub Caste",
                "Student Category",
                "Identification Marks",
                "Email",
                "Address",
                "Emergency Contact Name",
                "Emergency Contact Mobile",
                "Father Name",
                "Father Mobile",
                "Father Occupation",
                "Mother Name",
                "Mother Mobile",
                "Mother Occupation",
                "Guardian Name",
                "Guardian Mobile",
                "Guardian Occupation",
                "Previous School",
                "Previous School TC Number",
                "Previous Exam Percentage",
                "Fee Concession",
            ]

            for column_number, header in enumerate(headers, start=1):
                sheet.cell(
                    row=1,
                    column=column_number,
                    value=header
                )

            # --------------------------------------------------
            # SAMPLE ROW
            # --------------------------------------------------
            sample_row = [
                "Grade 1",
                "A",
                "CBSE",
                "ADM001",
                1,
                "Rahul Kumar",
                "MALE",
                "2018-05-10",
                "2025-06-01",
                "NEW",
                "Hyderabad",
                "O+",
                "Indian",
                "Telugu",
                "123456789012",
                "Hindu",
                "OC",
                "Kamma",
                "General",
                "Mole on chin",
                "rahul@gmail.com",
                "Hyderabad",
                "Ramesh",
                "9876543210",
                "Ramesh",
                "9876543210",
                "Engineer",
                "Sita",
                "9876543211",
                "Teacher",
                "Ramesh",
                "9876543210",
                "Engineer",
                "ABC School",
                "TC123",
                92.5,
                "",
            ]

            for column_number, value in enumerate(sample_row, start=1):
                sheet.cell(
                    row=2,
                    column=column_number,
                    value=value
                )

            # Header styling
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill(
                    start_color="366092",
                    end_color="366092",
                    fill_type="solid"
                )
                cell.alignment = Alignment(horizontal="center")

            # Column widths
            for column in sheet.columns:
                max_length = max(
                    len(str(cell.value or ""))
                    for cell in column
                )

                sheet.column_dimensions[
                    column[0].column_letter
                ].width = max_length + 5

            # Mobile and Aadhaar fields as text
            for cell_reference in [
                "O2", "X2", "Z2", "AC2", "AF2"
            ]:
                sheet[cell_reference].number_format = "@"

            # --------------------------------------------------
            # INSTRUCTIONS SHEET
            # --------------------------------------------------
            instruction_sheet = workbook.create_sheet("Instructions")

            instructions = [
                [
                    "Field",
                    "Type",
                    "Required",
                    "Max Length",
                    "Allowed Values / Instructions"
                ],
                ["Grade", "String", "Yes", "-", "Enter an existing grade name"],
                ["Section", "String", "Yes", "-", "Enter an existing section name under the selected grade"],
                ["Board", "Choice", "Yes", "20", "STATE, CBSE, ICSE, IB, IGCSE, NIOS, OTHER"],
                ["Admission Number", "String", "Yes", "50", "Must be unique within the school"],
                ["Roll Number", "Integer", "Yes", "-", "Must be a positive integer and unique within the section"],
                ["Name", "String", "Yes", "100", "Student full name"],
                ["Gender", "Choice", "Yes", "20", "MALE, FEMALE, OTHER"],
                ["Date Of Birth", "Date", "Yes", "-", "Format: YYYY-MM-DD"],
                ["Admission Date", "Date", "Yes", "-", "Format: YYYY-MM-DD"],
                ["Enrollment Type", "Choice", "Yes", "20", "NEW, TRANSFER, RE_ADMISSION"],
                ["Place Of Birth", "String", "No", "100", "Place of birth"],
                ["Blood Group", "String", "No", "10", "Example: O+, A+, B-"],
                ["Nationality", "String", "No", "100", "Defaults to Indian if not provided"],
                ["Mother Tongue", "String", "No", "100", "Mother tongue"],
                ["Aadhaar Number", "String", "No", "12", "Enter 12 digits"],
                ["Religion", "String", "No", "100", "Religion"],
                ["Caste", "String", "No", "100", "Caste"],
                ["Sub Caste", "String", "No", "100", "Sub caste"],
                ["Student Category", "String", "No", "100", "Student category"],
                ["Identification Marks", "Text", "No", "-", "Student identification marks"],
                ["Email", "Email", "No", "-", "Enter a valid email address"],
                ["Address", "Text", "No", "-", "Student address"],
                ["Emergency Contact Name", "String", "No", "100", "Emergency contact name"],
                ["Emergency Contact Mobile", "String", "No", "20", "Emergency contact mobile"],
                ["Father Name", "String", "No", "100", "Father name"],
                ["Father Mobile", "String", "No", "20", "Father mobile"],
                ["Father Occupation", "String", "No", "100", "Father occupation"],
                ["Mother Name", "String", "No", "100", "Mother name"],
                ["Mother Mobile", "String", "No", "20", "Mother mobile"],
                ["Mother Occupation", "String", "No", "100", "Mother occupation"],
                ["Guardian Name", "String", "No", "100", "Guardian name"],
                ["Guardian Mobile", "String", "No", "20", "Guardian mobile"],
                ["Guardian Occupation", "String", "No", "100", "Guardian occupation"],
                ["Previous School", "String", "No", "255", "Previous school name"],
                ["Previous School TC Number", "String", "No", "100", "Transfer certificate number"],
                ["Previous Exam Percentage", "Decimal", "No", "-", "Example: 92.50"],
                ["Fee Concession", "Decimal", "No", "-", "Enter concession amount"],
            ]

            for row in instructions:
                instruction_sheet.append(row)

            for cell in instruction_sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill(
                    start_color="366092",
                    end_color="366092",
                    fill_type="solid"
                )

            for column in instruction_sheet.columns:
                max_length = max(
                    len(str(cell.value or ""))
                    for cell in column
                )

                instruction_sheet.column_dimensions[
                    column[0].column_letter
                ].width = min(max_length + 5, 65)

            # --------------------------------------------------
            # SAVE EXCEL FILE
            # --------------------------------------------------
            excel_file = BytesIO()
            workbook.save(excel_file)
            excel_file.seek(0)

            file_name = "templates/student_template.xlsx"

            if default_storage.exists(file_name):
                default_storage.delete(file_name)

            file_path = default_storage.save(
                file_name,
                ContentFile(excel_file.getvalue())
            )

            file_url = settings.MEDIA_URL + file_path

        except Exception as e:

            application_logger.exception(
                "student_template_download_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                reason="template_generation_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "student_template_generated",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            file_path=file_path,
            file_url=file_url,
            total_columns=len(headers),
        )

        return CustomResponse.successResponse(
            description="Student template generated successfully.",
            data={
                "file_url": file_url,
                "file_path": file_path,
            },
        )



class StudentListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student.view"
    pagination_class = CustomPageNumberPagination

    def get(self, request):

        school = request.school

        academic_year_id = request.query_params.get("academic_year_id")
        branch_id = request.headers.get("X-Branch-Id")
        grade_id = request.query_params.get("grade_id")
        section_id = request.query_params.get("section_id")
        board = request.query_params.get("board")
        hostel_type = request.query_params.get("hostel_type")
        student_status = request.query_params.get("status")
        search = request.query_params.get("search")

        application_logger.info(
            "student_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            academic_year_id=academic_year_id,
            branch_id=branch_id,
            grade_id=grade_id,
            section_id=section_id,
            board=board,
            hostel_type=hostel_type,
            status=student_status,
            search=search,
        )

        try:

            students = Student.objects.select_related(
                "school",
                "branch",
                "academic_year",
                "grade",
                "section",
            ).filter(
                school=school,
            )

            if academic_year_id:
                students = students.filter(academic_year_id=academic_year_id)

            if branch_id:
                students = students.filter(branch_id=branch_id)

            if grade_id:
                students = students.filter(grade_id=grade_id)

            if section_id:
                students = students.filter(section_id=section_id)

            if board:
                students = students.filter(board=board)

            if hostel_type:
                students = students.filter(hostel_type=hostel_type)

            if student_status:
                students = students.filter(status=student_status)

            if search:
                students = students.filter(
                    Q(name__icontains=search)
                    | Q(admission_number__icontains=search)
                    | Q(father_mobile__icontains=search)
                    | Q(mother_mobile__icontains=search)
                )

            students = students.order_by("roll_number")

            total = students.count()

            paginator = self.pagination_class()
            page = paginator.paginate_queryset(students, request)

            data = []

            for student in page:

                data.append({
                    "id": str(student.id),
                    "admission_number": student.admission_number,
                    "roll_number": student.roll_number,
                    "name": student.name,
                    "board": student.board,
                    "gender": student.gender,
                    "date_of_birth": student.date_of_birth,
                    "blood_group": student.blood_group,
                    "status": student.status,
                    "photo_url": student.photo_url,
                    "school": {
                        "id": str(student.school.id),
                        "name": student.school.name,
                    },
                    "academic_year": {
                        "id": str(student.academic_year.id),
                        "name": student.academic_year.name,
                    },
                    "branch": {
                        "id": str(student.branch.id),
                        "name": student.branch.name,
                    } if student.branch else None,
                    "grade": {
                        "id": str(student.grade.id),
                        "name": student.grade.name,
                    },
                    "section": {
                        "id": str(student.section.id),
                        "name": student.section.name,
                    },
                    "father_name": student.father_name,
                    "father_mobile": student.father_mobile,
                    "father_occupation": student.father_occupation,
                    "mother_name": student.mother_name,
                    "mother_mobile": student.mother_mobile,
                    "guardian_name": student.guardian_name,
                    "guardian_mobile": student.guardian_mobile,
                    "nationality": student.nationality,
                    "caste": student.caste,
                    "mother_tongue":student.mother_tongue,
                    "admission_date":student.admission_date,
                    "address":student.address,
                    "email":student.email,
                    "religion":student.religion,
                    "previous_school_name":student.previous_school_name,
                    "aadhaar_number":student.aadhaar_number,
                    "hostel_type": student.hostel_type,
                    "transport_required": student.transport_required,
                })

        except Exception as e:

            application_logger.exception(
                "student_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                academic_year_id=academic_year_id,
                branch_id=branch_id,
                grade_id=grade_id,
                section_id=section_id,
                reason="student_list_fetch_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "student_list_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            total=total,
            returned_count=len(data),
            academic_year_id=academic_year_id,
            branch_id=branch_id,
            grade_id=grade_id,
            section_id=section_id,
        )

        return CustomResponse.successResponse(
            data=data,
            total=total,
        )



class UpdateStudentAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student.update"

    def put(self, request, student_id):

        school = request.school

        audit_logger.info(
            "student_update_started",
            performed_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            student_id=str(student_id),
        )

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        student = Student.objects.filter(
            id=student_id,
            school=school,
        ).first()

        if student is None:
            audit_logger.warning(
                "student_update_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                student_id=str(student_id),
                reason="student_not_found",
            )

            return CustomResponse.errorResponse(
                description="Student not found."
            )

        try:
            with transaction.atomic():

                # -------------------------
                # Branch
                # -------------------------

                if "branch_id" in request.data:

                    branch_id = request.data.get("branch_id")

                    if branch_id:
                        branch = Branch.objects.filter(
                            id=branch_id,
                            school=school,
                        ).first()

                        if branch is None:
                            return CustomResponse.errorResponse(
                                description="Branch not found."
                            )
                    else:
                        branch = None

                    student.branch = branch

                # -------------------------
                # Academic Year
                # -------------------------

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
                            description="Academic year not found."
                        )

                    student.academic_year = academic_year

                # -------------------------
                # Grade
                # -------------------------

                if "grade_id" in request.data:

                    grade_id = request.data.get("grade_id")

                    grade = Grade.objects.filter(
                        id=grade_id,
                        school=school,
                    ).first()

                    if grade is None:
                        return CustomResponse.errorResponse(
                            description="Grade not found."
                        )

                    student.grade = grade

                # -------------------------
                # Section
                # -------------------------

                if "section_id" in request.data:

                    section_id = request.data.get("section_id")

                    section = Section.objects.filter(
                        id=section_id,
                        grade=student.grade,
                        branch=student.branch,
                    ).first()

                    if section is None:
                        return CustomResponse.errorResponse(
                            description="Section not found for the selected grade and branch."
                        )

                    student.section = section

                # -------------------------
                # Gender
                # -------------------------

                if "gender" in request.data:

                    gender = request.data.get("gender")

                    if gender not in Student.Gender.values:
                        return CustomResponse.errorResponse(
                            description="Invalid gender."
                        )

                    student.gender = gender

                # -------------------------
                # Board
                # -------------------------

                if "board" in request.data:

                    board = request.data.get("board")

                    if board not in Student.Board.values:
                        return CustomResponse.errorResponse(
                            description="Invalid board."
                        )

                    student.board = board

                # -------------------------
                # Hostel Type
                # -------------------------

                if "hostel_type" in request.data:

                    hostel_type = request.data.get(
                        "hostel_type"
                    )

                    if hostel_type not in Student.HostelType.values:
                        return CustomResponse.errorResponse(
                            description="Invalid hostel type."
                        )

                    student.hostel_type = hostel_type

                # -------------------------
                # Enrollment Type
                # -------------------------

                if "enrollment_type" in request.data:

                    enrollment_type = request.data.get(
                        "enrollment_type"
                    )

                    if enrollment_type not in Student.EnrollmentType.values:
                        return CustomResponse.errorResponse(
                            description="Invalid enrollment type."
                        )

                    student.enrollment_type = enrollment_type

                # -------------------------
                # Admission Number
                # -------------------------

                if "admission_number" in request.data:

                    admission_number = request.data.get(
                        "admission_number"
                    )

                    if admission_number:
                        admission_number = admission_number.strip()

                    if not admission_number:
                        return CustomResponse.errorResponse(
                            description="Admission number cannot be empty."
                        )

                    admission_exists = Student.objects.filter(
                        school=school,
                        admission_number=admission_number,
                    ).exclude(
                        id=student.id
                    ).exists()

                    if admission_exists:
                        return CustomResponse.errorResponse(
                            description="Admission number already exists."
                        )

                    student.admission_number = admission_number

                # -------------------------
                # Roll Number
                # -------------------------

                if "roll_number" in request.data:

                    roll_number = request.data.get("roll_number")

                    if roll_number is None:
                        return CustomResponse.errorResponse(
                            description="Roll number cannot be empty."
                        )

                    roll_exists = Student.objects.filter(
                        section=student.section,
                        roll_number=roll_number,
                    ).exclude(
                        id=student.id
                    ).exists()

                    if roll_exists:
                        return CustomResponse.errorResponse(
                            description="Roll number already exists in this section."
                        )

                    student.roll_number = roll_number

                # -------------------------
                # Blood Group
                # -------------------------

                if "blood_group" in request.data:

                    valid_blood_groups = [
                        "A+",
                        "A-",
                        "B+",
                        "B-",
                        "AB+",
                        "AB-",
                        "O+",
                        "O-",
                    ]

                    blood_group = request.data.get(
                        "blood_group"
                    )

                    if blood_group and blood_group not in valid_blood_groups:
                        return CustomResponse.errorResponse(
                            description="Invalid blood group."
                        )

                    student.blood_group = blood_group

                # -------------------------
                # Simple Fields
                # -------------------------

                simple_fields = [
                    "name",
                    "date_of_birth",
                    "admission_date",
                    "status",
                    "place_of_birth",
                    "photo_url",
                    "nationality",
                    "mother_tongue",
                    "aadhaar_number",
                    "religion",
                    "caste",
                    "sub_caste",
                    "student_category",
                    "identification_marks",
                    "email",
                    "address",
                    "emergency_contact_name",
                    "emergency_contact_mobile",
                    "father_name",
                    "father_mobile",
                    "father_occupation",
                    "mother_name",
                    "mother_mobile",
                    "mother_occupation",
                    "guardian_name",
                    "guardian_mobile",
                    "guardian_occupation",
                    "previous_school_name",
                    "previous_school_tc_number",
                    # "previous_exam_percentage",
                    "transport_required",
                    "pickup_point",
                ]

                for field in simple_fields:

                    if field in request.data:

                        value = request.data.get(field)

                        if field == "name" and value:
                            value = value.strip()

                        setattr(
                            student,
                            field,
                            value,
                        )

                # -------------------------
                # Fee Concession
                # -------------------------

                if "fee_concession_id" in request.data:

                    fee_concession_id = request.data.get(
                        "fee_concession_id"
                    )

                    if fee_concession_id:

                        concession = FeeConcession.objects.filter(
                            id=fee_concession_id,
                            school=school,
                        ).first()

                        if concession is None:
                            return CustomResponse.errorResponse(
                                description="Fee concession not found."
                            )

                    else:
                        concession = None

                    # Update existing assignment
                    # fee_assignment = StudentFeeAssignment.objects.filter(
                    #     student=student
                    # ).first()

                    # if fee_assignment:
                    #     fee_assignment.concession = concession
                    #     fee_assignment.save(
                    #         update_fields=["concession"]
                    #     )

                    fee_template = FeeTemplate.objects.filter(
                        school=school,
                        academic_year=academic_year,
                        grade=grade,
                    ).first()

                    if fee_template is None:
                        raise Exception(f"Fee template not configured for grade '{grade.name}'.")
                    generate_student_fees(
                        student=student,
                        fee_template=fee_template,
                    )

                student.save()

        except Exception as e:

            audit_logger.exception(
                "student_update_failed",
                performed_by=str(request.user.id),
                school_id=str(school.id),
                student_id=str(student.id),
                reason="exception",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        audit_logger.info(
            "student_updated",
            performed_by=str(request.user.id),
            school_id=str(school.id),
            student_id=str(student.id),
            admission_number=student.admission_number,
            student_name=student.name,
        )

        return CustomResponse.successResponse(
            description="Student updated successfully.",
            data={
                "id": str(student.id),
                "name": student.name,
                "admission_number": student.admission_number,
            },
        )



class CreateStudentDocumentAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_document.create"

    def post(self, request):

        school = request.school
        student_id = request.data.get("student_id")
        academic_year_id = request.data.get("academic_year_id")
        document_type = request.data.get("document_type")

        application_logger.info(
            "student_document_create_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            student_id=student_id,
            academic_year_id=academic_year_id,
            document_type=document_type,
        )

        student = Student.objects.filter(
            id=student_id,
            school=school,
        ).first()

        if student is None:

            application_logger.warning(
                "student_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                student_id=student_id,
                reason="student_not_found",
            )

            return CustomResponse.errorResponse(
                description="Student not found.",
            )

        academic_year = None

        if academic_year_id:

            academic_year = AcademicYear.objects.filter(
                id=academic_year_id,
                school=school,
            ).first()

            if academic_year is None:

                application_logger.warning(
                    "student_document_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id) if school else None,
                    student_id=student_id,
                    academic_year_id=academic_year_id,
                    reason="academic_year_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Academic year not found.",
                )

        if document_type not in StudentDocument.DocumentType.values:

            application_logger.warning(
                "student_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                student_id=student_id,
                document_type=document_type,
                reason="invalid_document_type",
            )

            return CustomResponse.errorResponse(
                description="Invalid document type.",
            )

        try:

            document = StudentDocument.objects.create(
                student=student,
                academic_year=academic_year,
                document_type=document_type,
                title=request.data.get("title"),
                file_url=request.data.get("file_url"),
                remarks=request.data.get("remarks"),
                status=request.data.get(
                    "status",
                    StudentDocument.Status.ACTIVE,
                ),
            )

        except Exception as e:

            application_logger.exception(
                "student_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                student_id=student_id,
                academic_year_id=academic_year_id,
                document_type=document_type,
                reason="student_document_creation_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "student_document_created",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            student_id=str(student.id),
            document_id=str(document.id),
            document_type=document.document_type,
        )

        return CustomResponse.successResponse(
            description="Student document created successfully.",
            data={
                "id": str(document.id),
            },
        )


class StudentDocumentListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_document.view"

    def get(self, request):

        school = request.school

        student_id = request.query_params.get("student_id")
        academic_year_id = request.query_params.get("academic_year_id")
        document_type = request.query_params.get("document_type")
        document_status = request.query_params.get("status")

        application_logger.info(
            "student_document_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            student_id=student_id,
            academic_year_id=academic_year_id,
            document_type=document_type,
            status=document_status,
        )

        try:

            documents = StudentDocument.objects.select_related(
                "student",
                "academic_year",
            ).filter(
                student__school=school,
            )

            if student_id:
                documents = documents.filter(student_id=student_id)

            if academic_year_id:
                documents = documents.filter(
                    academic_year_id=academic_year_id
                )

            if document_type:
                documents = documents.filter(
                    document_type=document_type
                )

            if document_status:
                documents = documents.filter(
                    status=document_status
                )

            data = []

            for document in documents:

                data.append({
                    "id": str(document.id),
                    "student": {
                        "id": str(document.student.id),
                        "name": document.student.name,
                    },
                    "academic_year": {
                        "id": str(document.academic_year.id),
                        "name": document.academic_year.name,
                    } if document.academic_year else None,
                    "document_type": document.document_type,
                    "title": document.title,
                    "file_url": document.file_url,
                    "remarks": document.remarks,
                    "status": document.status,
                    "created_at":document.created_at,
                })

        except Exception as e:

            application_logger.exception(
                "student_document_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                student_id=student_id,
                academic_year_id=academic_year_id,
                document_type=document_type,
                reason="student_document_list_fetch_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "student_document_list_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            student_id=student_id,
            academic_year_id=academic_year_id,
            returned_count=len(data),
        )

        return CustomResponse.successResponse(
            data=data,
        )


class UpdateStudentDocumentAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_document.update"

    def put(self, request, document_id):

        school = request.school

        application_logger.info(
            "student_document_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            document_id=str(document_id),
        )

        document = StudentDocument.objects.select_related(
            "student",
            "academic_year",
        ).filter(
            id=document_id,
            student__school=school,
        ).first()

        if document is None:

            application_logger.warning(
                "student_document_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                document_id=str(document_id),
                reason="student_document_not_found",
            )

            return CustomResponse.errorResponse(
                description="Student document not found.",
            )

        academic_year_id = request.data.get("academic_year_id")
        document_type = request.data.get("document_type")

        if academic_year_id:

            academic_year = AcademicYear.objects.filter(
                id=academic_year_id,
                school=school,
            ).first()

            if academic_year is None:

                application_logger.warning(
                    "student_document_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id) if school else None,
                    document_id=str(document.id),
                    academic_year_id=academic_year_id,
                    reason="academic_year_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Academic year not found.",
                )

            document.academic_year = academic_year

        if document_type:

            if document_type not in StudentDocument.DocumentType.values:

                application_logger.warning(
                    "student_document_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id) if school else None,
                    document_id=str(document.id),
                    document_type=document_type,
                    reason="invalid_document_type",
                )

                return CustomResponse.errorResponse(
                    description="Invalid document type.",
                )

            document.document_type = document_type

        try:

            document.title = request.data.get("title", document.title)
            document.file_url = request.data.get("file_url", document.file_url)
            document.remarks = request.data.get("remarks", document.remarks)
            document.status = request.data.get("status", document.status)

            document.save()

        except Exception as e:

            application_logger.exception(
                "student_document_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                document_id=str(document.id),
                reason="student_document_update_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "student_document_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            student_id=str(document.student_id),
            document_id=str(document.id),
            document_type=document.document_type,
            status=document.status,
        )

        return CustomResponse.successResponse(
            description="Student document updated successfully.",
        )



class CreateStaffAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff.create"

    def post(self, request):
        school = request.school

        employee_id = request.data.get("employee_id")
        staff_type = request.data.get("staff_type")
        name = request.data.get("name")
        gender = request.data.get("gender")
        mobile = str(request.data.get("mobile", "")).strip()
        branch_id = request.data.get("branch_id")
        email = request.data.get("email")
        department = request.data.get("department")

        application_logger.info(
            "staff_create_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            employee_id=employee_id,
            staff_type=staff_type,
            branch_id=branch_id,
        )

        # ---------------------------------------------------------
        # Validate school
        # ---------------------------------------------------------
        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        # ---------------------------------------------------------
        # Validate required fields
        # ---------------------------------------------------------
        required_fields = [
            "employee_id",
            "staff_type",
            "name",
            "gender",
            "mobile",
            "joining_date",
            "department",
        ]

        for field in required_fields:
            value = request.data.get(field)

            if value is None or str(value).strip() == "":
                return CustomResponse.errorResponse(
                    description=f"{field} is required."
                )

        employee_id = str(employee_id).strip()
        name = str(name).strip()

        if not employee_id:
            return CustomResponse.errorResponse(
                description="Employee ID is required."
            )

        if not name:
            return CustomResponse.errorResponse(
                description="Name is required."
            )

        # ---------------------------------------------------------
        # Validate staff type
        # ---------------------------------------------------------
        if staff_type not in Staff.StaffType.values:
            return CustomResponse.errorResponse(
                description="Invalid staff type."
            )
        if department not in Staff.Department.values:
            return CustomResponse.errorResponse(
                description="Invalid department."
            )

        # ---------------------------------------------------------
        # Validate gender
        # ---------------------------------------------------------
        if gender not in Staff.Gender.values:
            return CustomResponse.errorResponse(
                description="Invalid gender."
            )

        # ---------------------------------------------------------
        # Validate mobile
        # ---------------------------------------------------------
        if not mobile.isdigit() or len(mobile) != 10:
            return CustomResponse.errorResponse(
                description="Enter valid mobile number."
            )

        # ---------------------------------------------------------
        # Validate email
        # ---------------------------------------------------------
        if email:
            email = str(email).strip().lower()

        # ---------------------------------------------------------
        # Validate branch
        # ---------------------------------------------------------
        branch = None

        if branch_id:
            branch = Branch.objects.filter(
                id=branch_id,
                school=school,
            ).first()

            if branch is None:
                return CustomResponse.errorResponse(
                    description="Invalid branch."
                )

        # ---------------------------------------------------------
        # Employee ID must be unique within the school
        # ---------------------------------------------------------
        if Staff.objects.filter(
            school=school,
            employee_id=employee_id,
        ).exists():
            return CustomResponse.errorResponse(
                description="Employee ID already exists in this school."
            )

        # ---------------------------------------------------------
        # Mobile must be unique within the school
        # ---------------------------------------------------------
        if Staff.objects.filter(
            school=school,
            mobile=mobile,
        ).exists():
            return CustomResponse.errorResponse(
                description="Mobile number already exists in this school."
            )

        # ---------------------------------------------------------
        # Email must be unique within the school
        # ---------------------------------------------------------
        if email and Staff.objects.filter(
            school=school,
            email__iexact=email,
        ).exists():
            return CustomResponse.errorResponse(
                description="Email already exists in this school."
            )

        # ---------------------------------------------------------
        # Validate role configuration
        # ---------------------------------------------------------
        role = Roles.objects.filter(
            role_name=staff_type
        ).first()

        if role is None:
            return CustomResponse.errorResponse(
                description=f"{staff_type.title()} role not configured."
            )

        user = None
        staff = None

        try:
            with transaction.atomic():

                # -------------------------------------------------
                # Find existing global user using mobile
                # -------------------------------------------------
                user = UserMaster.objects.filter(
                    username=mobile
                ).first()

                if user:
                    # ---------------------------------------------
                    # User can exist in multiple schools.
                    # But cannot have duplicate staff in same school.
                    # ---------------------------------------------
                    existing_staff = Staff.objects.filter(
                        user=user,
                        school=school,
                    ).first()

                    if existing_staff:
                        application_logger.warning(
                            "staff_create_failed",
                            requested_by=str(request.user.id),
                            school_id=str(school.id),
                            user_id=str(user.id),
                            mobile=mobile,
                            reason="user_already_staff_in_school",
                        )

                        return CustomResponse.errorResponse(
                            description=(
                                "This user is already registered "
                                "as staff in this school."
                            )
                        )

                else:
                    # ---------------------------------------------
                    # Create global user only if user doesn't exist
                    # ---------------------------------------------
                    user = UserMaster.objects.create(
                        username=mobile,
                        first_name=name,
                        email=email,
                        mobile=mobile,
                        gender=gender,
                        date_of_birth=request.data.get(
                            "date_of_birth"
                        ),
                        profile_image=request.data.get(
                            "profile_image"
                        ),
                        is_active=True,
                    )

                # -------------------------------------------------
                # Create school-specific staff record
                # -------------------------------------------------
                staff = Staff.objects.create(
                    user=user,
                    school=school,
                    branch=branch,
                    employee_id=employee_id,
                    staff_type=staff_type,
                    department=department,
                    name=name,
                    gender=gender,
                    date_of_birth=request.data.get(
                        "date_of_birth"
                    ),
                    mobile=mobile,
                    email=email,
                    qualification=request.data.get(
                        "qualification"
                    ),
                    experience=request.data.get(
                        "experience",
                        0,
                    ),
                    joining_date=request.data.get(
                        "joining_date"
                    ),
                    status=request.data.get(
                        "status",
                        Staff.Status.ACTIVE,
                    ),
                    profile_image=request.data.get(
                        "profile_image"
                    ),
                    address=request.data.get(
                        "address"
                    ),
                    emergency_contact_name=request.data.get(
                        "emergency_contact_name"
                    ),
                    emergency_contact_mobile=request.data.get(
                        "emergency_contact_mobile"
                    ),
                )

                # -------------------------------------------------
                # School-specific role
                # -------------------------------------------------
                UserRoles.objects.get_or_create(
                    user=user,
                    school=school,
                    role=role,
                )

        except IntegrityError:
            application_logger.exception(
                "staff_create_integrity_error",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                employee_id=employee_id,
                mobile=mobile,
            )

            return CustomResponse.errorResponse(
                description=(
                    "Staff could not be created because a duplicate "
                    "record or database constraint was detected."
                )
            )

        except Exception as e:
            application_logger.exception(
                "staff_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                employee_id=employee_id,
                mobile=mobile,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Failed to create staff."
            )

        # ---------------------------------------------------------
        # Success log
        # ---------------------------------------------------------
        application_logger.info(
            "staff_created",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            staff_id=str(staff.id),
            user_id=str(user.id),
            employee_id=staff.employee_id,
            staff_type=staff.staff_type,
            branch_id=(
                str(staff.branch_id)
                if staff.branch_id
                else None
            ),
            role=role.role_name,
        )

        # ---------------------------------------------------------
        # Response
        # ---------------------------------------------------------
        return CustomResponse.successResponse(
            description="Staff created successfully.",
            data={
                "id": str(staff.id),
                "user_id": str(user.id),
                "school_id": str(school.id),
                "branch_id": (
                    str(staff.branch_id)
                    if staff.branch_id
                    else None
                ),
                "employee_id": staff.employee_id,
                "name": staff.name,
                "mobile": staff.mobile,
                "email": staff.email,
                "staff_type": staff.staff_type,
                "role": role.role_name,
            },
        )


class DownloadStaffTemplateAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            workbook = Workbook()

            # --------------------------------------------------
            # STAFF SHEET
            # --------------------------------------------------
            sheet = workbook.active
            sheet.title = "Staff"

            headers = [
                "employee_id",
                "staff_type",
                "name",
                "gender",
                "mobile",
                "joining_date",
                "department",
                "email",
                "date_of_birth",
                "qualification",
                "experience",
                "address",
                "emergency_contact_name",
                "emergency_contact_mobile",
            ]

            sheet.append(headers)

            # Sample row
            sample_data = [
                "EMP001",
                "TEACHER",
                "Rahul Kumar",
                "MALE",
                "9876543210",
                "2025-06-01",
                "ACADEMICS",
                "rahul@gmail.com",
                "1995-05-10",
                "M.Sc B.Ed",
                5.0,
                "Hyderabad",
                "Ramesh Kumar",
                "9876543211",
            ]

            sheet.append(sample_data)

            # Header styling
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill(
                    start_color="366092",
                    end_color="366092",
                    fill_type="solid"
                )
                cell.alignment = Alignment(horizontal="center")

            # Column widths
            for column in sheet.columns:
                max_length = max(
                    len(str(cell.value or "")) for cell in column
                )
                sheet.column_dimensions[
                    column[0].column_letter
                ].width = max_length + 5

            # Keep mobile numbers as text
            sheet["E2"].number_format = "@"
            sheet["N2"].number_format = "@"

            # --------------------------------------------------
            # INSTRUCTIONS SHEET
            # --------------------------------------------------
            instruction_sheet = workbook.create_sheet("Instructions")

            instructions = [
                ["Field", "Type", "Required", "Max Length", "Allowed Values / Instructions"],
                ["employee_id", "String", "Yes", "50", "Unique employee ID within the school"],
                ["staff_type", "Choice", "Yes", "30", "TEACHER, DRIVER, BUS_ATTENDANT, PRINCIPAL, ADMIN"],
                ["name", "String", "Yes", "255", "Staff full name"],
                ["gender", "Choice", "Yes", "10", "MALE, FEMALE, OTHER"],
                ["mobile", "String", "Yes", "15", "Enter a valid 10-digit mobile number"],
                ["joining_date", "Date", "-", "-", "Format: YYYY-MM-DD"],
                ["department", "Choice", "Yes", "30", "ACADEMICS, ADMINISTRATION, ACCOUNTS, TRANSPORT, HUMAN_RESOURCES, IT, LIBRARY, SECURITY, MAINTENANCE"],
                ["email", "Email", "No", "-", "Valid email address"],
                ["date_of_birth", "Date", "No", "-", "Format: YYYY-MM-DD"],
                ["qualification", "String", "No", "255", "Staff qualification"],
                ["experience", "Decimal", "No", "-", "Example: 5.0"],
                ["address", "String", "No", "-", "Staff address"],
                ["emergency_contact_name", "String", "No", "255", "Emergency contact name"],
                ["emergency_contact_mobile", "String", "No", "15", "Emergency contact mobile number"],
                ["status", "Fixed Value", "-", "-", "All uploaded staff will be created with ACTIVE status."],
            ]

            for row in instructions:
                instruction_sheet.append(row)

            for cell in instruction_sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill(
                    start_color="366092",
                    end_color="366092",
                    fill_type="solid"
                )

            for column in instruction_sheet.columns:
                max_length = max(
                    len(str(cell.value or "")) for cell in column
                )
                instruction_sheet.column_dimensions[
                    column[0].column_letter
                ].width = min(max_length + 5, 60)

            # --------------------------------------------------
            # SAVE FILE
            # --------------------------------------------------
            file_buffer = BytesIO()
            workbook.save(file_buffer)
            file_buffer.seek(0)

            file_path = "templates/staff_template.xlsx"

            if default_storage.exists(file_path):
                default_storage.delete(file_path)

            saved_path = default_storage.save(
                file_path,
                ContentFile(file_buffer.getvalue())
            )

            file_url = settings.MEDIA_URL + file_path

            return CustomResponse.successResponse(
                message="Staff template downloaded successfully",
                data={
                    "file_url": file_url,
                    "file_path": saved_path,
                }
            )

        except Exception as e:
            application_logger.exception(
                f"Staff template download failed: {str(e)}"
            )
            return CustomResponse.errorResponse(
                message="Unable to generate staff template",
                data={"error": str(e)}
            )


class BulkUploadStaffAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff.bulk_upload"

    parser_classes = [MultiPartParser, FormParser]

    # --------------------------------------------------
    # HELPER FUNCTIONS
    # --------------------------------------------------

    def parse_date(self, value):
        if not value:
            return None

        if isinstance(value, datetime):
            return value.date()

        if isinstance(value, date):
            return value

        return datetime.strptime(
            str(value).strip(),
            "%Y-%m-%d"
        ).date()




    def parse_mobile(self, value):
        if value is None:
            return ""

        if isinstance(value, float) and value.is_integer():
            value = int(value)

        return str(value).strip()

    def parse_experience(self, value):
        if value in (None, ""):
            return Decimal("0.0")

        try:
            experience = Decimal(str(value).strip())

            if experience < 0:
                raise ValueError("Experience cannot be negative")

            if experience.as_tuple().exponent < -1:
                raise ValueError(
                    "Experience can have maximum one decimal place"
                )

            if experience > Decimal("9999.9"):
                raise ValueError("Experience exceeds maximum allowed value")

            return experience

        except InvalidOperation:
            raise ValueError("Invalid experience value")

    # --------------------------------------------------
    # POST - BULK UPLOAD
    # --------------------------------------------------

    def post(self, request):
        try:
            school = request.school

            # --------------------------------------------------
            # QUERY PARAMETERS
            # --------------------------------------------------
            branch_id = request.query_params.get("branch_id")

            branch = None

            def is_valid_uuid(value):
                try:
                    uuid.UUID(str(value))
                    return True
                except (ValueError, TypeError, AttributeError):
                    return False

            if branch_id:
                if not is_valid_uuid(branch_id):
                    return CustomResponse.errorResponse(
                        message="Invalid branch_id"
                    )

                branch = Branch.objects.filter(
                    id=branch_id,
                    school=school
                ).first()

                if not branch:
                    return CustomResponse.errorResponse(
                        message="Branch not found"
                    )

            # Status is always ACTIVE
            status = Staff.Status.ACTIVE

            # --------------------------------------------------
            # FILE VALIDATION
            # --------------------------------------------------
            excel_file = request.FILES.get("file")

            if not excel_file:
                return CustomResponse.errorResponse(
                    message="Please upload an Excel file"
                )

            if not excel_file.name.lower().endswith(".xlsx"):
                return CustomResponse.errorResponse(
                    message="Only .xlsx files are supported"
                )

            workbook = load_workbook(
                excel_file,
                data_only=True
            )

            if "Staff" not in workbook.sheetnames:
                return CustomResponse.errorResponse(
                    message="Staff sheet not found in Excel file"
                )

            sheet = workbook["Staff"]

            # --------------------------------------------------
            # READ HEADERS
            # --------------------------------------------------
            headers = [
                str(cell.value).strip().lower()
                if cell.value is not None else ""
                for cell in sheet[1]
            ]

            while headers and headers[-1] == "":
                headers.pop()

            if not headers:
                return CustomResponse.errorResponse(
                    message="Excel file has no headers"
                )

            if len(headers) != len(set(headers)):
                return CustomResponse.errorResponse(
                    message="Duplicate column headers found"
                )

            required_headers = [
                "employee_id",
                "staff_type",
                "name",
                "gender",
                "mobile",
                "joining_date",
                "department",
            ]

            missing_headers = [
                field for field in required_headers
                if field not in headers
            ]

            if missing_headers:
                return CustomResponse.errorResponse(
                    message="Missing required columns",
                    data={"missing_headers": missing_headers}
                )

            # branch_id and status must not be in Excel
            # if "branch_id" in headers or "status" in headers:
            #     return CustomResponse.errorResponse(
            #         message="Do not include branch_id or status in Excel. "
            #                 "Pass branch_id through query parameters. "
            #                 "Status will always be ACTIVE."
            #     )

            # --------------------------------------------------
            # COUNTERS
            # --------------------------------------------------
            created_count = 0
            failed_count = 0
            errors = []

            uploaded_employee_ids = set()
            uploaded_mobiles = set()
            uploaded_emails = set()

            # --------------------------------------------------
            # CHOICE VALUES
            # --------------------------------------------------
            valid_staff_types = set(Staff.StaffType.values)
            valid_genders = set(Staff.Gender.values)
            valid_departments = set(Staff.Department.values)

            # --------------------------------------------------
            # PROCESS ROWS
            # --------------------------------------------------
            for row_number, row in enumerate(
                sheet.iter_rows(min_row=2, values_only=True),
                start=2
            ):
                if not any(value is not None for value in row):
                    continue

                try:
                    data = dict(
                        zip(headers, row)
                    )

                    # ------------------------------------------
                    # BASIC FIELD EXTRACTION
                    # ------------------------------------------
                    employee_id = str(
                        data.get("employee_id") or ""
                    ).strip()

                    staff_type = str(
                        data.get("staff_type") or ""
                    ).strip().upper()

                    name = str(
                        data.get("name") or ""
                    ).strip()

                    gender = str(
                        data.get("gender") or ""
                    ).strip().upper()

                    mobile = self.parse_mobile(
                        data.get("mobile")
                    )

                    joining_date = self.parse_date(
                        data.get("joining_date")
                    )

                    department = str(
                        data.get("department") or ""
                    ).strip().upper()

                    email = str(
                        data.get("email") or ""
                    ).strip().lower() or None

                    date_of_birth = self.parse_date(
                        data.get("date_of_birth")
                    )

                    qualification = str(
                        data.get("qualification") or ""
                    ).strip() or None

                    experience = self.parse_experience(
                        data.get("experience")
                    )

                    address = str(
                        data.get("address") or ""
                    ).strip() or None

                    emergency_contact_name = str(
                        data.get("emergency_contact_name") or ""
                    ).strip() or None

                    emergency_contact_mobile = self.parse_mobile(
                        data.get("emergency_contact_mobile")
                    ) or None

                    # ------------------------------------------
                    # REQUIRED FIELD VALIDATION
                    # ------------------------------------------
                    if not employee_id:
                        raise ValueError("Employee ID is required")

                    if not staff_type:
                        raise ValueError("Staff type is required")

                    if not name:
                        raise ValueError("Name is required")

                    if not gender:
                        raise ValueError("Gender is required")

                    if not mobile:
                        raise ValueError("Mobile number is required")

                    if not joining_date:
                        raise ValueError("Joining date is required")

                    if not department:
                        raise ValueError("Department is required")

                    # ------------------------------------------
                    # MAX LENGTH VALIDATION
                    # ------------------------------------------
                    if len(employee_id) > 50:
                        raise ValueError(
                            "Employee ID maximum length is 50"
                        )

                    if len(name) > 255:
                        raise ValueError(
                            "Name maximum length is 255"
                        )

                    if len(mobile) > 15:
                        raise ValueError(
                            "Mobile maximum length is 15"
                        )

                    if qualification and len(qualification) > 255:
                        raise ValueError(
                            "Qualification maximum length is 255"
                        )

                    if emergency_contact_name and len(
                        emergency_contact_name
                    ) > 255:
                        raise ValueError(
                            "Emergency contact name maximum length is 255"
                        )

                    if emergency_contact_mobile and len(
                        emergency_contact_mobile
                    ) > 15:
                        raise ValueError(
                            "Emergency contact mobile maximum length is 15"
                        )

                    # ------------------------------------------
                    # MOBILE VALIDATION
                    # ------------------------------------------
                    if not mobile.isdigit() or len(mobile) != 10:
                        raise ValueError(
                            "Mobile number must contain exactly 10 digits"
                        )

                    if emergency_contact_mobile:
                        if (
                            not emergency_contact_mobile.isdigit()
                            or len(emergency_contact_mobile) != 10
                        ):
                            raise ValueError(
                                "Emergency contact mobile must contain "
                                "exactly 10 digits"
                            )

                    # ------------------------------------------
                    # CHOICE VALIDATION
                    # ------------------------------------------
                    if staff_type not in valid_staff_types:
                        raise ValueError(
                            f"Invalid staff_type '{staff_type}'. "
                            f"Allowed values: {', '.join(valid_staff_types)}"
                        )

                    if gender not in valid_genders:
                        raise ValueError(
                            f"Invalid gender '{gender}'. "
                            f"Allowed values: {', '.join(valid_genders)}"
                        )

                    if department not in valid_departments:
                        raise ValueError(
                            f"Invalid department '{department}'. "
                            f"Allowed values: {', '.join(valid_departments)}"
                        )

                    # ------------------------------------------
                    # EMAIL VALIDATION
                    # ------------------------------------------
                    if email:
                        try:
                            validate_email(email)
                        except ValidationError:
                            raise ValueError("Invalid email address")

                    # ------------------------------------------
                    # DUPLICATE CHECKS WITHIN EXCEL
                    # ------------------------------------------
                    if employee_id in uploaded_employee_ids:
                        raise ValueError(
                            f"Duplicate employee_id '{employee_id}' "
                            "in Excel file"
                        )

                    if mobile in uploaded_mobiles:
                        raise ValueError(
                            f"Duplicate mobile '{mobile}' in Excel file"
                        )

                    if email and email in uploaded_emails:
                        raise ValueError(
                            f"Duplicate email '{email}' in Excel file"
                        )

                    # ------------------------------------------
                    # DUPLICATE CHECKS IN DATABASE
                    # ------------------------------------------
                    if Staff.objects.filter(
                        school=school,
                        employee_id=employee_id
                    ).exists():
                        raise ValueError(
                            f"Employee ID '{employee_id}' already exists"
                        )

                    if Staff.objects.filter(
                        school=school,
                        mobile=mobile
                    ).exists():
                        raise ValueError(
                            f"Mobile '{mobile}' already exists"
                        )

                    if email and Staff.objects.filter(
                        school=school,
                        email=email
                    ).exists():
                        raise ValueError(
                            f"Email '{email}' already exists"
                        )

                    # ------------------------------------------
                    # ROLE VALIDATION
                    # ------------------------------------------
                    role = Roles.objects.filter(
                        role_name=staff_type
                    ).first()

                    if not role:
                        raise ValueError(
                            f"Role not configured for staff type '{staff_type}'"
                        )

                    # ------------------------------------------
                    # CREATE USER AND STAFF
                    # ------------------------------------------
                    with transaction.atomic():

                        user = UserMaster.objects.filter(
                            username=mobile
                        ).first()

                        if user:
                            existing_staff = Staff.objects.filter(
                                school=school,
                                user=user
                            ).exists()

                            if existing_staff:
                                raise ValueError(
                                    f"Mobile '{mobile}' is already registered "
                                    "as staff in this school"
                                )

                        else:
                            user = UserMaster.objects.create(
                                username=mobile,
                                mobile=mobile,
                                first_name=name,
                                email=email or ""
                            )

                        staff = Staff.objects.create(
                            school=school,
                            branch=branch,
                            user=user,
                            employee_id=employee_id,
                            staff_type=staff_type,
                            department=department,
                            name=name,
                            gender=gender,
                            mobile=mobile,
                            email=email,
                            joining_date=joining_date,
                            date_of_birth=date_of_birth,
                            qualification=qualification,
                            experience=experience,
                            status=status,
                            address=address,
                            emergency_contact_name=emergency_contact_name,
                            emergency_contact_mobile=emergency_contact_mobile,
                            created_by=request.user
                        )

                        UserRoles.objects.get_or_create(
                            user=user,
                            school=school,
                            role=role
                        )

                    # ------------------------------------------
                    # UPDATE SUCCESS COUNTERS
                    # ------------------------------------------
                    created_count += 1

                    uploaded_employee_ids.add(employee_id)
                    uploaded_mobiles.add(mobile)

                    if email:
                        uploaded_emails.add(email)

                except Exception as e:
                    failed_count += 1

                    errors.append({
                        "row": row_number,
                        "employee_id": (
                            str(row[headers.index("employee_id")])
                            if "employee_id" in headers
                            and headers.index("employee_id") < len(row)
                            else None
                        ),
                        "error": str(e)
                    })

                    application_logger.exception(
                        f"Staff bulk upload failed at row {row_number}: {str(e)}"
                    )

            # --------------------------------------------------
            # FINAL RESPONSE
            # --------------------------------------------------
            application_logger.info(
                f"Staff bulk upload completed. "
                f"Created: {created_count}, Failed: {failed_count}"
            )

            return CustomResponse.successResponse(
                message="Staff bulk upload completed",
                data={
                    "total_processed": created_count + failed_count,
                    "created_count": created_count,
                    "failed_count": failed_count,
                    "errors": errors
                }
            )

        except Exception as e:
            application_logger.exception(
                f"Staff bulk upload failed: {str(e)}"
            )

            return CustomResponse.errorResponse(
                message="Staff bulk upload failed",
                data={"error": str(e)}
            )






class GetStaffAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff.view"

    def get(self, request):

        school = request.school
        branch_id = request.headers.get("X-Branch-Id")
        staff_type = request.GET.get("staff_type")
        department = request.GET.get("department")
        search = request.GET.get("search", "").strip()

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        if staff_type:
            valid_staff_types = [
                choice[0]
                for choice in Staff.StaffType.choices
            ]

            if staff_type not in valid_staff_types:
                return CustomResponse.errorResponse(
                    description=(
                        f"Invalid staff_type. "
                        f"Allowed values: "
                        f"{', '.join(valid_staff_types)}."
                    )
                )

        try:

            staffs = (
                Staff.objects
                .select_related(
                    "user",
                    "branch",
                )
                .prefetch_related(
                    Prefetch(
                        "user__user_roles",
                        queryset=UserRoles.objects.filter(
                            school=school,
                        ).select_related("role"),
                        to_attr="school_roles",
                    )
                )
                .filter(
                    school=school,
                )
            )

            if staff_type:
                staffs = staffs.filter(
                    staff_type=staff_type,
                )
            if department:
                staffs = staffs.filter(
                    department=department,
                )

            if branch_id:
                staffs = staffs.filter(
                    branch_id=branch_id,
                )

            if search:
                staffs = staffs.filter(
                    Q(name__icontains=search)
                    | Q(employee_id__icontains=search)
                    | Q(mobile__icontains=search)
                )

            staffs = staffs.order_by("name")

            # -------------------------------------------------
            # Pagination
            # -------------------------------------------------

            total = staffs.count()

            paginator = CustomPageNumberPagination()

            paginated_staffs = paginator.paginate_queryset(
                staffs,
                request,
            )

            data = []

            for staff in paginated_staffs:

                user_roles = staff.user.school_roles

                role = (
                    user_roles[0].role
                    if user_roles
                    else None
                )

                data.append({
                    "id": str(staff.id),
                    "employee_id": staff.employee_id,
                    "staff_type": staff.staff_type,
                    "department": staff.department if staff.department else None,
                    "role": role.role_name if role else None,
                    "name": staff.name,
                    "gender": staff.gender,
                    "date_of_birth": staff.date_of_birth,
                    "mobile": staff.mobile,
                    "email": staff.email,
                    "qualification": staff.qualification,
                    "experience": staff.experience,
                    "joining_date": staff.joining_date,
                    "status": staff.status,
                    "profile_image": staff.profile_image,
                    "address": staff.address,
                    "emergency_contact_name": (
                        staff.emergency_contact_name
                    ),
                    "emergency_contact_mobile": (
                        staff.emergency_contact_mobile
                    ),
                    "branch": (
                        {
                            "id": str(staff.branch.id),
                            "name": staff.branch.name,
                        }
                        if staff.branch
                        else None
                    ),
                    "created_at": staff.created_at,
                })

        except Exception as e:

            application_logger.exception(
                "staff_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                branch_id=branch_id,
                staff_type=staff_type,
                search=search,
                reason="staff_list_fetch_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        return CustomResponse.successResponse(
            description="Staff fetched successfully.",
            data=data,
            total=total,
        )


class UpdateStaffAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff.update"

    def put(self, request, staff_id):
        school = request.school

        application_logger.info(
            "staff_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            staff_id=str(staff_id),
        )

        # ---------------------------------------------------------
        # Validate school
        # ---------------------------------------------------------
        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        # ---------------------------------------------------------
        # Get staff belonging to current school
        # ---------------------------------------------------------
        staff = (
            Staff.objects
            .select_related("user", "branch")
            .filter(
                id=staff_id,
                school=school,
            )
            .first()
        )

        if staff is None:
            application_logger.warning(
                "staff_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                staff_id=str(staff_id),
                reason="staff_not_found",
            )

            return CustomResponse.errorResponse(
                description="Staff not found."
            )

        # ---------------------------------------------------------
        # Branch
        # ---------------------------------------------------------
        branch = staff.branch

        if "branch_id" in request.data:
            branch_id = request.data.get("branch_id")

            if branch_id in [None, ""]:
                branch = None
            else:
                branch = Branch.objects.filter(
                    id=branch_id,
                    school=school,
                ).first()

                if branch is None:
                    return CustomResponse.errorResponse(
                        description="Invalid branch."
                    )

        # ---------------------------------------------------------
        # Employee ID
        # ---------------------------------------------------------
        employee_id = str(
            request.data.get(
                "employee_id",
                staff.employee_id,
            )
        ).strip()

        if not employee_id:
            return CustomResponse.errorResponse(
                description="Employee ID is required."
            )

        if Staff.objects.filter(
            school=school,
            employee_id=employee_id,
        ).exclude(
            id=staff.id
        ).exists():
            return CustomResponse.errorResponse(
                description="Employee ID already exists."
            )

        # ---------------------------------------------------------
        # Mobile
        # ---------------------------------------------------------
        mobile = str(
            request.data.get(
                "mobile",
                staff.mobile,
            )
        ).strip()

        if not mobile.isdigit() or len(mobile) != 10:
            return CustomResponse.errorResponse(
                description="Enter valid mobile number."
            )

        if Staff.objects.filter(
            school=school,
            mobile=mobile,
        ).exclude(
            id=staff.id
        ).exists():
            return CustomResponse.errorResponse(
                description="Mobile number already exists."
            )

        # ---------------------------------------------------------
        # Email
        # ---------------------------------------------------------
        email = request.data.get(
            "email",
            staff.email,
        )

        if email:
            email = str(email).strip().lower()

        if email and Staff.objects.filter(
            school=school,
            email__iexact=email,
        ).exclude(
            id=staff.id
        ).exists():
            return CustomResponse.errorResponse(
                description="Email already exists."
            )

        # ---------------------------------------------------------
        # Staff type
        # ---------------------------------------------------------
        staff_type = request.data.get(
            "staff_type",
            staff.staff_type,
        )

        if staff_type not in Staff.StaffType.values:
            return CustomResponse.errorResponse(
                description="Invalid staff type."
            )
        department = request.data.get(
            "department",
            staff.department,

        )
        if department not in Staff.Department.values:
            return CustomResponse.errorResponse(
                description="Invalid department."
            )

        # ---------------------------------------------------------
        # Gender
        # ---------------------------------------------------------
        gender = request.data.get(
            "gender",
            staff.gender,
        )

        if gender not in Staff.Gender.values:
            return CustomResponse.errorResponse(
                description="Invalid gender."
            )

        # ---------------------------------------------------------
        # Roles
        #
        # IMPORTANT:
        # Roles are independent from staff_type.
        # Only update roles if `roles` is explicitly provided.
        # ---------------------------------------------------------
        roles = None

        if "roles" in request.data:
            roles = request.data.get("roles")

            if not isinstance(roles, list):
                return CustomResponse.errorResponse(
                    description="roles must be an array."
                )

            if not roles:
                return CustomResponse.errorResponse(
                    description="At least one role is required."
                )

            # Remove duplicates
            roles = list(set(roles))

            role_objects = list(
                Roles.objects.filter(
                    role_name__in=roles
                )
            )

            if len(role_objects) != len(roles):
                found_roles = {
                    role.role_name
                    for role in role_objects
                }

                invalid_roles = [
                    role_name
                    for role_name in roles
                    if role_name not in found_roles
                ]

                return CustomResponse.errorResponse(
                    description=(
                        f"Invalid role(s): "
                        f"{', '.join(invalid_roles)}."
                    )
                )

        try:
            with transaction.atomic():

                # -------------------------------------------------
                # Lock staff
                # -------------------------------------------------
                staff = (
                    Staff.objects
                    .select_for_update()
                    .select_related("user")
                    .get(
                        id=staff.id,
                        school=school,
                    )
                )

                user = staff.user

                # -------------------------------------------------
                # Update UserMaster
                # -------------------------------------------------
                #
                # IMPORTANT:
                # UserMaster is global.
                # If mobile/email are school-specific in your
                # architecture, don't update them here.
                #
                # For now keeping your existing behavior.
                # -------------------------------------------------
                user.first_name = request.data.get(
                    "name",
                    staff.name,
                )
                user.mobile = mobile
                user.email = email
                user.gender = gender
                user.date_of_birth = request.data.get(
                    "date_of_birth",
                    staff.date_of_birth,
                )
                user.profile_image = request.data.get(
                    "profile_image",
                    staff.profile_image,
                )

                user.save()

                # -------------------------------------------------
                # Update Staff
                # -------------------------------------------------
                staff.branch = branch
                staff.employee_id = employee_id
                staff.staff_type = staff_type
                staff.department = department
                staff.name = request.data.get(
                    "name",
                    staff.name,
                )
                staff.gender = gender
                staff.date_of_birth = request.data.get(
                    "date_of_birth",
                    staff.date_of_birth,
                )
                staff.mobile = mobile
                staff.email = email
                staff.qualification = request.data.get(
                    "qualification",
                    staff.qualification,
                )
                staff.experience = request.data.get(
                    "experience",
                    staff.experience,
                )
                staff.joining_date = request.data.get(
                    "joining_date",
                    staff.joining_date,
                )
                staff.status = request.data.get(
                    "status",
                    staff.status,
                )
                staff.profile_image = request.data.get(
                    "profile_image",
                    staff.profile_image,
                )
                staff.address = request.data.get(
                    "address",
                    staff.address,
                )
                staff.emergency_contact_name = request.data.get(
                    "emergency_contact_name",
                    staff.emergency_contact_name,
                )
                staff.emergency_contact_mobile = request.data.get(
                    "emergency_contact_mobile",
                    staff.emergency_contact_mobile,
                )

                staff.save()

                # -------------------------------------------------
                # Synchronize roles ONLY if roles were provided
                # -------------------------------------------------
                if roles is not None:

                    requested_role_ids = {
                        role.id
                        for role in role_objects
                    }

                    existing_role_ids = set(
                        UserRoles.objects.filter(
                            user=user,
                            school=school,
                        ).values_list(
                            "role_id",
                            flat=True,
                        )
                    )

                    # Add new roles
                    roles_to_create = requested_role_ids - existing_role_ids

                    UserRoles.objects.bulk_create(
                        [
                            UserRoles(
                                user=user,
                                school=school,
                                role_id=role_id,
                            )
                            for role_id in roles_to_create
                        ],
                        ignore_conflicts=True,
                    )

                    # Remove roles that are no longer selected
                    roles_to_remove = (
                        existing_role_ids - requested_role_ids
                    )

                    if roles_to_remove:
                        UserRoles.objects.filter(
                            user=user,
                            school=school,
                            role_id__in=roles_to_remove,
                        ).delete()

            application_logger.info(
                "staff_updated",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                staff_id=str(staff.id),
                employee_id=staff.employee_id,
                staff_type=staff.staff_type,
                branch_id=(
                    str(staff.branch_id)
                    if staff.branch_id
                    else None
                ),
                roles=roles,
            )

            # -----------------------------------------------------
            # Get current roles
            # -----------------------------------------------------
            current_roles = list(
                UserRoles.objects.filter(
                    user=staff.user,
                    school=school,
                )
                .select_related("role")
                .values_list(
                    "role__role_name",
                    flat=True,
                )
            )

            return CustomResponse.successResponse(
                description="Staff updated successfully.",
                data={
                    "id": str(staff.id),
                    "user_id": str(staff.user_id),
                    "employee_id": staff.employee_id,
                    "name": staff.name,
                    "mobile": staff.mobile,
                    "email": staff.email,
                    "staff_type": staff.staff_type,
                    "branch_id": (
                        str(staff.branch_id)
                        if staff.branch_id
                        else None
                    ),
                    "roles": current_roles,
                },
            )

        except IntegrityError:
            application_logger.exception(
                "staff_update_integrity_error",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                staff_id=str(staff.id),
            )

            return CustomResponse.errorResponse(
                description=(
                    "Staff could not be updated because "
                    "a duplicate record was detected."
                )
            )

        except Exception as e:
            application_logger.exception(
                "staff_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                staff_id=str(staff.id),
                reason="staff_update_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to update staff."
            )


class CreateStaffDocumentAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff.document.create"

    def post(self, request):

        school = request.school
        staff_id = request.data.get("staff_id")
        document_type = request.data.get("document_type")

        application_logger.info(
            "staff_document_create_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            staff_id=staff_id,
            document_type=document_type,
        )

        if school is None:
            application_logger.warning(
                "staff_document_create_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )
            return CustomResponse.errorResponse(description="School not found.")

        required_fields = ["staff_id", "document_type", "document_name", "document_url"]

        for field in required_fields:
            if request.data.get(field) in [None, ""]:
                application_logger.warning(
                    "staff_document_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    staff_id=staff_id,
                    field=field,
                    reason="required_field_missing",
                )
                return CustomResponse.errorResponse(description=f"{field} is required.")

        staff = Staff.objects.filter(id=staff_id, school=school).first()

        if staff is None:
            application_logger.warning(
                "staff_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                staff_id=staff_id,
                reason="staff_not_found",
            )
            return CustomResponse.errorResponse(description="Staff not found.")

        if document_type not in StaffDocument.DocumentType.values:
            application_logger.warning(
                "staff_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                staff_id=str(staff.id),
                document_type=document_type,
                reason="invalid_document_type",
            )
            return CustomResponse.errorResponse(description="Invalid document type.")

        if StaffDocument.objects.filter(staff=staff, document_type=document_type).exists():
            application_logger.warning(
                "staff_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                staff_id=str(staff.id),
                document_type=document_type,
                reason="document_already_exists",
            )
            return CustomResponse.errorResponse(
                description=f"{document_type.replace('_', ' ').title()} already exists."
            )

        try:

            with transaction.atomic():

                document = StaffDocument.objects.create(
                    staff=staff,
                    document_type=document_type,
                    document_name=request.data.get("document_name").strip(),
                    document_number=request.data.get("document_number"),
                    document_url=request.data.get("document_url"),
                    issue_date=request.data.get("issue_date"),
                    expiry_date=request.data.get("expiry_date"),
                    is_verified=request.data.get("is_verified", False),
                    remarks=request.data.get("remarks"),
                )

        except Exception as e:
            application_logger.exception(
                "staff_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                staff_id=str(staff.id),
                document_type=document_type,
                reason="staff_document_creation_failed",
                error=str(e),
            )
            return CustomResponse.errorResponse(description=str(e))

        application_logger.info(
            "staff_document_created",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            staff_id=str(staff.id),
            document_id=str(document.id),
            document_type=document.document_type,
            is_verified=document.is_verified,
        )

        return CustomResponse.successResponse(
            description="Document uploaded successfully.",
            data={
                "id": str(document.id),
                "staff_id": str(staff.id),
                "document_type": document.document_type,
                "document_name": document.document_name,
                "document_url": document.document_url,
                "is_verified": document.is_verified,
            },
        )

class StaffDocumentListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff.document.view"

    def get(self, request):

        school = request.school
        staff_id = request.GET.get("staff_id")

        application_logger.info(
            "staff_document_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            staff_id=staff_id,
        )

        if school is None:

            application_logger.warning(
                "staff_document_list_failed",
                requested_by=str(request.user.id),
                staff_id=staff_id,
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        if not staff_id:

            application_logger.warning(
                "staff_document_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                reason="staff_id_required",
            )

            return CustomResponse.errorResponse(
                description="staff_id is required."
            )

        try:

            staff = Staff.objects.filter(
                id=staff_id,
                school=school,
            ).first()

            if staff is None:

                application_logger.warning(
                    "staff_document_list_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    staff_id=staff_id,
                    reason="staff_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Staff not found."
                )

            documents = StaffDocument.objects.filter(
                staff=staff
            ).order_by("document_type")

            data = []

            for document in documents:

                data.append({
                    "id": str(document.id),
                    "document_type": document.document_type,
                    "document_type_display": document.get_document_type_display(),
                    "document_name": document.document_name,
                    "document_number": document.document_number,
                    "document_url": document.document_url,
                    "issue_date": document.issue_date,
                    "expiry_date": document.expiry_date,
                    "is_verified": document.is_verified,
                    "remarks": document.remarks,
                    "created_at": document.created_at,
                    "updated_at": document.updated_at,
                })

        except Exception as e:

            application_logger.exception(
                "staff_document_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                staff_id=staff_id,
                reason="staff_document_list_fetch_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        application_logger.info(
            "staff_document_list_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            staff_id=str(staff.id),
            returned_count=len(data),
        )

        return CustomResponse.successResponse(
            description="Staff documents fetched successfully.",
            data={
                "staff_id": str(staff.id),
                "staff_name": staff.name,
                "documents": data,
            },
        )


class UpdateStaffDocumentAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff.document.update"

    def put(self, request, document_id):

        school = request.school

        application_logger.info(
            "staff_document_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            document_id=str(document_id),
        )

        if school is None:

            application_logger.warning(
                "staff_document_update_failed",
                requested_by=str(request.user.id),
                document_id=str(document_id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        document = StaffDocument.objects.select_related(
            "staff"
        ).filter(
            id=document_id,
            staff__school=school,
        ).first()

        if document is None:

            application_logger.warning(
                "staff_document_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                document_id=str(document_id),
                reason="document_not_found",
            )

            return CustomResponse.errorResponse(
                description="Document not found."
            )

        document_type = request.data.get("document_type")

        if document_type:

            if document_type not in StaffDocument.DocumentType.values:

                application_logger.warning(
                    "staff_document_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    document_id=str(document.id),
                    staff_id=str(document.staff.id),
                    document_type=document_type,
                    reason="invalid_document_type",
                )

                return CustomResponse.errorResponse(
                    description="Invalid document type."
                )

            if StaffDocument.objects.filter(
                staff=document.staff,
                document_type=document_type,
            ).exclude(
                id=document.id
            ).exists():

                application_logger.warning(
                    "staff_document_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    document_id=str(document.id),
                    staff_id=str(document.staff.id),
                    document_type=document_type,
                    reason="document_type_already_exists",
                )

                return CustomResponse.errorResponse(
                    description=f"{document_type.replace('_', ' ').title()} already exists."
                )

            document.document_type = document_type

        if request.data.get("document_name") not in [None, ""]:
            document.document_name = request.data.get("document_name").strip()

        if "document_number" in request.data:
            document.document_number = request.data.get("document_number")

        if request.data.get("document_url") not in [None, ""]:
            document.document_url = request.data.get("document_url")

        if "issue_date" in request.data:
            document.issue_date = request.data.get("issue_date") or None

        if "expiry_date" in request.data:
            document.expiry_date = request.data.get("expiry_date") or None

        if "is_verified" in request.data:
            document.is_verified = request.data.get("is_verified")

        if "remarks" in request.data:
            document.remarks = request.data.get("remarks")

        try:

            with transaction.atomic():
                document.save()

        except Exception as e:

            application_logger.exception(
                "staff_document_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                document_id=str(document.id),
                staff_id=str(document.staff.id),
                reason="document_update_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        application_logger.info(
            "staff_document_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            document_id=str(document.id),
            staff_id=str(document.staff.id),
            document_type=document.document_type,
        )

        return CustomResponse.successResponse(
            description="Document updated successfully.",
            data={
                "id": str(document.id),
                "staff_id": str(document.staff.id),
                "document_type": document.document_type,
                "document_name": document.document_name,
                "document_number": document.document_number,
                "document_url": document.document_url,
                "issue_date": document.issue_date,
                "expiry_date": document.expiry_date,
                "is_verified": document.is_verified,
                "remarks": document.remarks,
            },
        )

class CreateSubjectAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]

    required_permission = "subject.create"

    def post(self, request):

        school = request.school

        application_logger.info(
            "subject_create_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        try:

            if school is None:

                application_logger.warning(
                    "subject_create_failed",
                    reason="school_not_found",
                    user_id=str(request.user.id),
                )

                return CustomResponse.errorResponse(
                    description="School not found."
                )

            academic_year_id = request.data.get("academic_year_id")
            name = request.data.get("name")

            if not academic_year_id:

                return CustomResponse.errorResponse(
                    description="academic_year_id is required."
                )

            if not name:

                return CustomResponse.errorResponse(
                    description="name is required."
                )

            academic_year = AcademicYear.objects.filter(
                id=academic_year_id,
                school=school,
            ).first()

            if academic_year is None:

                application_logger.warning(
                    "subject_create_failed",
                    school_id=str(school.id),
                    academic_year_id=str(academic_year_id),
                    reason="academic_year_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Academic year not found."
                )

            if Subject.objects.filter(
                school=school,
                academic_year=academic_year,
                name__iexact=name.strip(),
            ).exists():

                application_logger.warning(
                    "subject_create_failed",
                    school_id=str(school.id),
                    academic_year_id=str(academic_year.id),
                    subject_name=name,
                    reason="subject_already_exists",
                )

                return CustomResponse.errorResponse(
                    description="Subject already exists."
                )

            with transaction.atomic():

                subject = Subject.objects.create(
                    school=school,
                    academic_year=academic_year,
                    name=name.strip(),
                    description=request.data.get("description"),
                    status=request.data.get(
                        "status",
                        Subject.Status.ACTIVE,
                    ),
                )

            application_logger.info(
                "subject_created",
                user_id=str(request.user.id),
                school_id=str(school.id),
                academic_year_id=str(academic_year.id),
                subject_id=str(subject.id),
            )

            return CustomResponse.successResponse(
                description="Subject created successfully.",
                data={
                    "id": str(subject.id),
                    "name": subject.name,
                    "description": subject.description,
                    "status": subject.status,
                    "academic_year": {
                        "id": str(academic_year.id),
                        "name": academic_year.name,
                    },
                },
            )

        except Exception:

            application_logger.exception(
                "subject_create_failed",
                user_id=str(request.user.id),
                school_id=str(school.id) if school else None,
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while creating subject."
            )




class SubjectListAPIView(APIView):

    permission_classes = [IsAuthenticated]


    def get(self, request):

        school = request.school

        application_logger.info(
            "subject_list_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        try:

            if school is None:

                application_logger.warning(
                    "subject_list_failed",
                    reason="school_not_found",
                    user_id=str(request.user.id),
                )

                return CustomResponse.errorResponse(
                    description="School not found."
                )

            subjects = Subject.objects.select_related(
                "academic_year",
            ).filter(
                school=school,
            )

            academic_year_id = request.query_params.get(
                "academic_year_id"
            )

            status = request.query_params.get(
                "status"
            )

            search = request.query_params.get(
                "search"
            )

            if academic_year_id:

                subjects = subjects.filter(
                    academic_year_id=academic_year_id,
                )

            if status:

                subjects = subjects.filter(
                    status=status,
                )

            if search:

                subjects = subjects.filter(
                    name__icontains=search.strip(),
                )

            subjects = subjects.order_by(
                "name",
            )

            data = []

            for subject in subjects:

                data.append({
                    "id": str(subject.id),
                    "name": subject.name,
                    "description": subject.description,
                    "status": subject.status,
                    "academic_year": {
                        "id": str(subject.academic_year.id),
                        "name": subject.academic_year.name,
                    },
                })

            application_logger.info(
                "subject_list_fetched",
                user_id=str(request.user.id),
                school_id=str(school.id),
                total_count=len(data),
            )

            return CustomResponse.successResponse(
                description="Subjects fetched successfully.",
                total=len(data),
                data=data,
            )

        except Exception:

            application_logger.exception(
                "subject_list_failed",
                user_id=str(request.user.id),
                school_id=str(school.id) if school else None,
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while fetching subjects."
            )

class SubjectUpdateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]

    required_permission = "subject.update"

    def put(self, request, subject_id):

        school = request.school

        application_logger.info(
            "subject_update_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            subject_id=str(subject_id),
        )

        try:

            if school is None:

                application_logger.warning(
                    "subject_update_failed",
                    reason="school_not_found",
                    user_id=str(request.user.id),
                )

                return CustomResponse.errorResponse(
                    description="School not found."
                )

            subject = Subject.objects.select_related(
                "academic_year",
            ).filter(
                id=subject_id,
                school=school,
            ).first()

            if subject is None:

                application_logger.warning(
                    "subject_update_failed",
                    reason="subject_not_found",
                    school_id=str(school.id),
                    subject_id=str(subject_id),
                )

                return CustomResponse.errorResponse(
                    description="Subject not found."
                )

            academic_year_id = request.data.get("academic_year_id")
            name = request.data.get("name")

            if not academic_year_id:

                return CustomResponse.errorResponse(
                    description="academic_year_id is required."
                )

            if not name:

                return CustomResponse.errorResponse(
                    description="name is required."
                )

            academic_year = AcademicYear.objects.filter(
                id=academic_year_id,
                school=school,
            ).first()

            if academic_year is None:

                application_logger.warning(
                    "subject_update_failed",
                    reason="academic_year_not_found",
                    academic_year_id=str(academic_year_id),
                )

                return CustomResponse.errorResponse(
                    description="Academic year not found."
                )

            if Subject.objects.filter(
                school=school,
                academic_year=academic_year,
                name__iexact=name.strip(),
            ).exclude(
                id=subject.id,
            ).exists():

                application_logger.warning(
                    "subject_update_failed",
                    reason="subject_already_exists",
                    subject_name=name,
                )

                return CustomResponse.errorResponse(
                    description="Subject already exists."
                )

            status = request.data.get(
                "status",
                subject.status,
            )

            if status not in Subject.Status.values:

                return CustomResponse.errorResponse(
                    description="Invalid status."
                )

            with transaction.atomic():

                subject.academic_year = academic_year
                subject.name = name.strip()
                subject.description = request.data.get("description")
                subject.status = status

                subject.save()

            application_logger.info(
                "subject_updated",
                user_id=str(request.user.id),
                school_id=str(school.id),
                subject_id=str(subject.id),
            )

            return CustomResponse.successResponse(
                description="Subject updated successfully.",
                data={
                    "id": str(subject.id),
                    "name": subject.name,
                    "description": subject.description,
                    "status": subject.status,
                    "academic_year": {
                        "id": str(subject.academic_year.id),
                        "name": subject.academic_year.name,
                    },
                },
            )

        except Exception:

            application_logger.exception(
                "subject_update_failed",
                user_id=str(request.user.id),
                school_id=str(school.id) if school else None,
                subject_id=str(subject_id),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while updating subject."
            )

class GradeSubjectAssignAPIView(APIView):
    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "subject.assign"

    def post(self, request):
        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required."
            )

        grade_id = request.data.get("grade_id")
        subject_ids = request.data.get("subject_ids", [])

        if not grade_id:
            return CustomResponse.errorResponse(
                description="Grade is required."
            )

        if not subject_ids:
            return CustomResponse.errorResponse(
                description="At least one subject is required."
            )

        try:
            grade = (
                Grade.objects
                .filter(
                    id=grade_id,
                    school=school,
                    status=Grade.Status.ACTIVE,
                )
                .first()
            )

            if not grade:
                return CustomResponse.errorResponse(
                    description="Grade not found."
                )

            subjects = Subject.objects.filter(
                id__in=subject_ids,
                school=school,
                academic_year=grade.academic_year,
                status=Subject.Status.ACTIVE,
            )

            if subjects.count() != len(set(subject_ids)):
                return CustomResponse.errorResponse(
                    description="One or more subjects are invalid."
                )

            existing_subject_ids = set(
                SubjectGrade.objects.filter(
                    grade=grade,
                    subject_id__in=subject_ids,
                ).values_list("subject_id", flat=True)
            )

            subject_grade_objects = [
                SubjectGrade(
                    grade=grade,
                    subject=subject,
                )
                for subject in subjects
                if subject.id not in existing_subject_ids
            ]

            if subject_grade_objects:
                SubjectGrade.objects.bulk_create(
                    subject_grade_objects
                )

            return CustomResponse.successResponse(
                data={
                    "grade_id": grade.id,
                    "grade_name": grade.name,
                },
                description="Subjects assigned to grade successfully.",
            )

        except Exception as e:
            application_logger.exception(
                "grade_subject_assignment_failed",
                error=str(e),
                school_id=str(school.id),
                grade_id=str(grade_id),
            )

            return CustomResponse.errorResponse(
                description="Failed to assign subjects to grade."
            )

class CreateSchoolDocumentTypeAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "school_document_type.create"

    def post(self, request):

        school = request.school

        application_logger.info(
            "school_document_type_create_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            name=request.data.get("name"),
        )

        try:

            if school is None:

                application_logger.warning(
                    "school_document_type_create_failed",
                    user_id=str(request.user.id),
                    reason="school_not_found",
                )

                return CustomResponse.errorResponse(
                    description="School not found.",
                )

            name = request.data.get("name")

            if not name:

                application_logger.warning(
                    "school_document_type_create_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    reason="name_required",
                )

                return CustomResponse.errorResponse(
                    description="Name is required.",
                )

            name = name.strip()

            if not name:

                return CustomResponse.errorResponse(
                    description="Name cannot be empty.",
                )

            if SchoolDocumentType.objects.filter(
                school=school,
                name__iexact=name,
            ).exists():

                application_logger.warning(
                    "school_document_type_create_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    name=name,
                    reason="document_type_already_exists",
                )

                return CustomResponse.errorResponse(
                    description="Document type already exists.",
                )

            color = request.data.get(
                "color",
                "#FFFFFF",
            )

            if not color:

                application_logger.warning(
                    "school_document_type_create_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    name=name,
                    reason="color_required",
                )

                return CustomResponse.errorResponse(
                    description="Color is required.",
                )

            color = color.strip().upper()

            if SchoolDocumentType.objects.filter(
                school=school,
                color__iexact=color,
            ).exists():

                application_logger.warning(
                    "school_document_type_create_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    name=name,
                    color=color,
                    reason="color_already_exists",
                )

                return CustomResponse.errorResponse(
                    description="This color is already used by another document type.",
                )

            status_value = request.data.get(
                "status",
                SchoolDocumentType.Status.ACTIVE,
            )

            if status_value not in SchoolDocumentType.Status.values:

                application_logger.warning(
                    "school_document_type_create_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    name=name,
                    status=status_value,
                    reason="invalid_status",
                )

                return CustomResponse.errorResponse(
                    description="Invalid status.",
                )

            document_type = SchoolDocumentType.objects.create(
                school=school,
                name=name,
                description=request.data.get("description"),
                color=color,
                status=status_value,
            )

            application_logger.info(
                "school_document_type_created",
                user_id=str(request.user.id),
                school_id=str(school.id),
                document_type_id=str(document_type.id),
                name=document_type.name,
                color=document_type.color,
                status=document_type.status,
            )

            return CustomResponse.successResponse(
                description="School document type created successfully.",
                data={
                    "id": str(document_type.id),
                },
            )

        except Exception as e:

            application_logger.exception(
                "school_document_type_create_failed",
                user_id=str(request.user.id),
                school_id=str(school.id) if school else None,
                name=request.data.get("name"),
                color=request.data.get("color"),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while creating document type.",
            )




class SchoolDocumentTypeListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "school_document_type.view"

    def get(self, request):

        school = request.school

        application_logger.info(
            "school_document_type_list_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        try:

            if school is None:

                application_logger.warning(
                    "school_document_type_list_failed",
                    user_id=str(request.user.id),
                    reason="school_not_found",
                )

                return CustomResponse.errorResponse(
                    description="School not found.",
                )

            queryset = SchoolDocumentType.objects.filter(
                school=school,
            ).order_by(
                "name",
            )

            data = [
                {
                    "id": str(document_type.id),
                    "name": document_type.name,
                    "description": document_type.description,
                    "color": document_type.color,
                    "status": document_type.status,
                }
                for document_type in queryset
            ]

            application_logger.info(
                "school_document_type_list_fetched",
                user_id=str(request.user.id),
                school_id=str(school.id),
                total_count=len(data),
            )

            return CustomResponse.successResponse(
                total = len(data),
                data=data,
                description="School document types fetched successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "school_document_type_list_failed",
                user_id=str(request.user.id),
                school_id=str(school.id) if school else None,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while fetching document types.",
            )

class UpdateSchoolDocumentTypeAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "school_document_type.update"

    def put(self, request, document_type_id):

        school = request.school

        application_logger.info(
            "school_document_type_update_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            document_type_id=str(document_type_id),
        )

        try:

            if school is None:

                application_logger.warning(
                    "school_document_type_update_failed",
                    user_id=str(request.user.id),
                    document_type_id=str(document_type_id),
                    reason="school_not_found",
                )

                return CustomResponse.errorResponse(
                    description="School not found.",
                )

            document_type = SchoolDocumentType.objects.filter(
                id=document_type_id,
                school=school,
            ).first()

            if document_type is None:

                application_logger.warning(
                    "school_document_type_update_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    document_type_id=str(document_type_id),
                    reason="document_type_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Document type not found.",
                )

            name = request.data.get(
                "name",
                document_type.name,
            )

            description = request.data.get(
                "description",
                document_type.description,
            )

            color = request.data.get(
                "color",
                document_type.color,
            )

            status_value = request.data.get(
                "status",
                document_type.status,
            )

            # Name validation
            if not name:

                application_logger.warning(
                    "school_document_type_update_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    document_type_id=str(document_type.id),
                    reason="name_required",
                )

                return CustomResponse.errorResponse(
                    description="Name is required.",
                )

            name = name.strip()

            if not name:

                return CustomResponse.errorResponse(
                    description="Name cannot be empty.",
                )

            # Name uniqueness
            if SchoolDocumentType.objects.filter(
                school=school,
                name__iexact=name,
            ).exclude(
                id=document_type.id,
            ).exists():

                application_logger.warning(
                    "school_document_type_update_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    document_type_id=str(document_type.id),
                    name=name,
                    reason="document_type_already_exists",
                )

                return CustomResponse.errorResponse(
                    description="Document type already exists.",
                )

            # Color validation
            if not color:

                application_logger.warning(
                    "school_document_type_update_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    document_type_id=str(document_type.id),
                    reason="color_required",
                )

                return CustomResponse.errorResponse(
                    description="Color is required.",
                )

            color = color.strip().upper()

            # Color uniqueness within the same school
            if SchoolDocumentType.objects.filter(
                school=school,
                color__iexact=color,
            ).exclude(
                id=document_type.id,
            ).exists():

                application_logger.warning(
                    "school_document_type_update_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    document_type_id=str(document_type.id),
                    color=color,
                    reason="color_already_exists",
                )

                return CustomResponse.errorResponse(
                    description="This color is already used by another document type.",
                )

            # Status validation
            if status_value not in SchoolDocumentType.Status.values:

                application_logger.warning(
                    "school_document_type_update_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    document_type_id=str(document_type.id),
                    status=status_value,
                    reason="invalid_status",
                )

                return CustomResponse.errorResponse(
                    description="Invalid status.",
                )

            document_type.name = name
            document_type.description = description
            document_type.color = color
            document_type.status = status_value

            document_type.save()

            application_logger.info(
                "school_document_type_updated",
                user_id=str(request.user.id),
                school_id=str(school.id),
                document_type_id=str(document_type.id),
                name=document_type.name,
                color=document_type.color,
                status=document_type.status,
            )

            return CustomResponse.successResponse(
                description="School document type updated successfully.",
                data={
                    "id": str(document_type.id),
                },
            )

        except Exception as e:

            application_logger.exception(
                "school_document_type_update_failed",
                user_id=str(request.user.id),
                school_id=str(school.id) if school else None,
                document_type_id=str(document_type_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while updating document type.",
            )



class CreateSchoolDocumentAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "school_document.create"

    def post(self, request):

        school = request.school

        application_logger.info(
            "school_document_create_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            document_type_id=request.data.get("document_type_id"),
            branch_id=request.data.get("branch_id"),
            academic_year_id=request.data.get("academic_year_id"),
            title=request.data.get("title"),
        )

        try:

            if school is None:

                application_logger.warning(
                    "school_document_create_failed",
                    user_id=str(request.user.id),
                    reason="school_not_found",
                )

                return CustomResponse.errorResponse(
                    description="School not found.",
                )

            document_type_id = request.data.get(
                "document_type_id"
            )

            title = request.data.get("title")

            if not document_type_id:

                application_logger.warning(
                    "school_document_create_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    reason="document_type_required",
                )

                return CustomResponse.errorResponse(
                    description="Document type is required.",
                )

            if not title:

                application_logger.warning(
                    "school_document_create_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    reason="title_required",
                )

                return CustomResponse.errorResponse(
                    description="Title is required.",
                )

            document_type = SchoolDocumentType.objects.filter(
                id=document_type_id,
                school=school,
                status=SchoolDocumentType.Status.ACTIVE,
            ).first()

            if document_type is None:

                application_logger.warning(
                    "school_document_create_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    document_type_id=document_type_id,
                    reason="document_type_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Document type not found.",
                )

            branch = None

            branch_id = request.data.get("branch_id")

            if branch_id:

                branch = Branch.objects.filter(
                    id=branch_id,
                    school=school,
                ).first()

                if branch is None:

                    application_logger.warning(
                        "school_document_create_failed",
                        user_id=str(request.user.id),
                        school_id=str(school.id),
                        branch_id=branch_id,
                        reason="branch_not_found",
                    )

                    return CustomResponse.errorResponse(
                        description="Branch not found.",
                    )

            academic_year = None

            academic_year_id = request.data.get(
                "academic_year_id"
            )

            if academic_year_id:

                academic_year = AcademicYear.objects.filter(
                    id=academic_year_id,
                    school=school,
                ).first()

                if academic_year is None:

                    application_logger.warning(
                        "school_document_create_failed",
                        user_id=str(request.user.id),
                        school_id=str(school.id),
                        academic_year_id=academic_year_id,
                        reason="academic_year_not_found",
                    )

                    return CustomResponse.errorResponse(
                        description="Academic year not found.",
                    )

            status_value = request.data.get(
                "status",
                SchoolDocument.Status.DRAFT,
            )

            if status_value not in SchoolDocument.Status.values:

                application_logger.warning(
                    "school_document_create_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    status=status_value,
                    reason="invalid_status",
                )

                return CustomResponse.errorResponse(
                    description="Invalid status.",
                )

            document = SchoolDocument.objects.create(
                school=school,
                branch=branch,
                academic_year=academic_year,
                document_type=document_type,
                title=title.strip(),
                description=request.data.get("description"),
                remarks=request.data.get("remarks"),
                status=status_value,
                file_url = request.data.get("file_url"),
            )

            application_logger.info(
                "school_document_created",
                user_id=str(request.user.id),
                school_id=str(school.id),
                document_id=str(document.id),
                document_type_id=str(document_type.id),
                branch_id=str(branch.id) if branch else None,
                academic_year_id=(
                    str(academic_year.id)
                    if academic_year
                    else None
                ),
                status=document.status,
            )

            return CustomResponse.successResponse(
                description="School document created successfully.",
                data={
                    "id": str(document.id),

                },
            )

        except Exception as e:

            application_logger.exception(
                "school_document_create_failed",
                user_id=str(request.user.id),
                school_id=str(school.id) if school else None,
                document_type_id=request.data.get("document_type_id"),
                branch_id=request.data.get("branch_id"),
                academic_year_id=request.data.get("academic_year_id"),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while creating school document.",
            )


class SchoolDocumentListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "school_document.view"

    def get(self, request):

        school = request.school

        application_logger.info(
            "school_document_list_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            branch_id=request.query_params.get("branch_id"),
            document_type_id=request.query_params.get(
                "document_type_id"
            ),
            academic_year_id=request.query_params.get(
                "academic_year_id"
            ),
            status=request.query_params.get("status"),
        )

        try:

            if school is None:

                application_logger.warning(
                    "school_document_list_failed",
                    user_id=str(request.user.id),
                    reason="school_not_found",
                )

                return CustomResponse.errorResponse(
                    description="School not found.",
                )

            queryset = SchoolDocument.objects.select_related(
                "document_type",
                "branch",
                "academic_year",
            ).filter(
                school=school,
            )

            branch_id = request.headers.get("X-Branch-Id")

            document_type_id = request.query_params.get(
                "document_type_id"
            )

            academic_year_id = request.query_params.get(
                "academic_year_id"
            )

            status_value = request.query_params.get(
                "status"
            )

            if branch_id:
                queryset = queryset.filter(
                    branch_id=branch_id,
                )

            if document_type_id:
                queryset = queryset.filter(
                    document_type_id=document_type_id,
                )

            if academic_year_id:
                queryset = queryset.filter(
                    academic_year_id=academic_year_id,
                )

            if status_value:
                queryset = queryset.filter(
                    status=status_value,
                )

            queryset = queryset.order_by(
                "-created_at"
            )

            data = []

            for document in queryset:

                data.append({
                    "id": str(document.id),
                    "title": document.title,
                    "description": document.description,
                    "remarks": document.remarks,
                    "file_url": document.file_url,
                    "status": document.status,
                    "document_type": {
                        "id": str(document.document_type.id),
                        "name": document.document_type.name,
                    },
                    "branch": {
                        "id": str(document.branch.id),
                        "name": document.branch.name,
                    } if document.branch else None,
                    "academic_year": {
                        "id": str(document.academic_year.id),
                        "name": document.academic_year.name,
                    } if document.academic_year else None,
                    "created_at": document.created_at,
                })

            application_logger.info(
                "school_document_list_fetched",
                user_id=str(request.user.id),
                school_id=str(school.id),
                returned_count=len(data),
            )

            return CustomResponse.successResponse(
                total=len(data),
                data=data,
                description="Successfully fetched school documents.",
            )

        except Exception as e:

            application_logger.exception(
                "school_document_list_failed",
                user_id=str(request.user.id),
                school_id=str(school.id) if school else None,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while fetching school documents.",
            )

class UpdateSchoolDocumentAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "school_document.update"

    def put(self, request, document_id):

        school = request.school

        application_logger.info(
            "school_document_update_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            document_id=str(document_id),
        )

        try:

            if school is None:

                application_logger.warning(
                    "school_document_update_failed",
                    user_id=str(request.user.id),
                    document_id=str(document_id),
                    reason="school_not_found",
                )

                return CustomResponse.errorResponse(
                    description="School not found.",
                )

            document = SchoolDocument.objects.filter(
                id=document_id,
                school=school,
            ).first()

            if document is None:

                application_logger.warning(
                    "school_document_update_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    document_id=str(document_id),
                    reason="document_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Document not found.",
                )

            title = request.data.get(
                "title",
                document.title,
            )

            description = request.data.get(
                "description",
                document.description,
            )

            remarks = request.data.get(
                "remarks",
                document.remarks,
            )

            status_value = request.data.get(
                "status",
                document.status,
            )

            if not title:

                application_logger.warning(
                    "school_document_update_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    document_id=str(document.id),
                    reason="title_required",
                )

                return CustomResponse.errorResponse(
                    description="Title is required.",
                )

            if status_value not in SchoolDocument.Status.values:

                application_logger.warning(
                    "school_document_update_failed",
                    user_id=str(request.user.id),
                    school_id=str(school.id),
                    document_id=str(document.id),
                    status=status_value,
                    reason="invalid_status",
                )

                return CustomResponse.errorResponse(
                    description="Invalid status.",
                )

            if "document_type_id" in request.data:

                document_type_id = request.data.get(
                    "document_type_id"
                )

                document_type = SchoolDocumentType.objects.filter(
                    id=document_type_id,
                    school=school,
                    status=SchoolDocumentType.Status.ACTIVE,
                ).first()

                if document_type is None:

                    application_logger.warning(
                        "school_document_update_failed",
                        user_id=str(request.user.id),
                        school_id=str(school.id),
                        document_id=str(document.id),
                        document_type_id=document_type_id,
                        reason="document_type_not_found",
                    )

                    return CustomResponse.errorResponse(
                        description="Document type not found.",
                    )

                document.document_type = document_type

            if "branch_id" in request.data:

                branch_id = request.data.get("branch_id")

                if branch_id in [None, ""]:

                    document.branch = None

                else:

                    branch = Branch.objects.filter(
                        id=branch_id,
                        school=school,
                    ).first()

                    if branch is None:

                        application_logger.warning(
                            "school_document_update_failed",
                            user_id=str(request.user.id),
                            school_id=str(school.id),
                            document_id=str(document.id),
                            branch_id=branch_id,
                            reason="branch_not_found",
                        )

                        return CustomResponse.errorResponse(
                            description="Branch not found.",
                        )

                    document.branch = branch

            if "academic_year_id" in request.data:

                academic_year_id = request.data.get(
                    "academic_year_id"
                )

                if academic_year_id in [None, ""]:

                    document.academic_year = None

                else:

                    academic_year = AcademicYear.objects.filter(
                        id=academic_year_id,
                        school=school,
                    ).first()

                    if academic_year is None:

                        application_logger.warning(
                            "school_document_update_failed",
                            user_id=str(request.user.id),
                            school_id=str(school.id),
                            document_id=str(document.id),
                            academic_year_id=academic_year_id,
                            reason="academic_year_not_found",
                        )

                        return CustomResponse.errorResponse(
                            description="Academic year not found.",
                        )

                    document.academic_year = academic_year

            document.title = title.strip()
            document.description = description
            document.remarks = remarks
            document.status = status_value

            document.save()

            application_logger.info(
                "school_document_updated",
                user_id=str(request.user.id),
                school_id=str(school.id),
                document_id=str(document.id),
                document_type_id=str(
                    document.document_type_id
                ),
                branch_id=str(
                    document.branch_id
                ) if document.branch_id else None,
                academic_year_id=str(
                    document.academic_year_id
                ) if document.academic_year_id else None,
                status=document.status,
            )

            return CustomResponse.successResponse(
                description="School document updated successfully.",
                data={
                    "id": str(document.id),

                },
            )

        except Exception as e:

            application_logger.exception(
                "school_document_update_failed",
                user_id=str(request.user.id),
                school_id=str(school.id) if school else None,
                document_id=str(document_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while updating school document.",
            )


SCHOOL_TIME_ZONE = ZoneInfo("Asia/Kolkata")

# "3 students absent for more than 2 days"
ABSENT_ALERT_MIN_DAYS = 3
ABSENT_LOOKBACK_DAYS = 30

PRESENT_STATUSES = [
    StudentAttendance.AttendanceStatus.PRESENT,
    StudentAttendance.AttendanceStatus.LATE,
    StudentAttendance.AttendanceStatus.HALF_DAY,
]

DAY_OF_WEEK = [
    TimetableEntry.DayOfWeek.MONDAY,
    TimetableEntry.DayOfWeek.TUESDAY,
    TimetableEntry.DayOfWeek.WEDNESDAY,
    TimetableEntry.DayOfWeek.THURSDAY,
    TimetableEntry.DayOfWeek.FRIDAY,
    TimetableEntry.DayOfWeek.SATURDAY,
    TimetableEntry.DayOfWeek.SUNDAY,
]


# =====================================================================
#  HELPERS
# =====================================================================
def get_school_now():
    return timezone.now().astimezone(SCHOOL_TIME_ZONE)


def get_greeting(now):
    if now.hour < 12:
        return "Good morning"

    if now.hour < 17:
        return "Good afternoon"

    return "Good evening"


def active_timetable_entries(school, on_date):
    """
    Entries of ACTIVE timetables whose term covers the date.
    """
    return TimetableEntry.objects.filter(
        status=TimetableEntry.Status.ACTIVE,
        timetable__school=school,
        timetable__status=Timetable.Status.ACTIVE,
        timetable__is_deleted=False,
        timetable__term__start_date__lte=on_date,
        timetable__term__end_date__gte=on_date,
    )


def get_today_entries(school, teacher, on_date):
    """
    Teacher's classes for the date, with substitutions applied:
    - classes handed to a substitute are removed
    - classes the teacher is substituting are added
    Returns list of (entry, is_substitution).
    """
    day_of_week = DAY_OF_WEEK[on_date.weekday()]

    substitutions = TimetableSubstitution.objects.filter(
        date=on_date,
    ).exclude(
        status=TimetableSubstitution.Status.CANCELLED,
    )

    handed_over_ids = set(
        substitutions.filter(
            original_teacher=teacher,
        ).values_list("timetable_entry_id", flat=True)
    )

    substituting_ids = set(
        substitutions.filter(
            substitute_teacher=teacher,
        ).values_list("timetable_entry_id", flat=True)
    )

    entries = active_timetable_entries(
        school,
        on_date,
    ).filter(
        Q(teacher=teacher) | Q(id__in=substituting_ids),
        day_of_week=day_of_week,
        period__is_break=False,
    ).exclude(
        id__in=handed_over_ids,
    ).select_related(
        "grade",
        "section",
        "subject",
        "period",
    ).order_by(
        "period__start_time",
        "period__period_number",
    )

    return [
        (entry, entry.id in substituting_ids)
        for entry in entries
    ]


def get_class_status(entry, on_date, now):
    """
    DONE / NOW / UPCOMING, compared in school-local time.
    """
    today = now.date()

    if on_date < today:
        return "DONE"

    if on_date > today:
        return "UPCOMING"

    current_time = now.time().replace(tzinfo=None)

    if entry.period.end_time <= current_time:
        return "DONE"

    if entry.period.start_time <= current_time:
        return "NOW"

    return "UPCOMING"


def build_class_data(entry, is_substitution, class_status, attendance_taken):
    return {
        "timetable_entry_id": str(entry.id),
        "status": class_status,
        "is_substitution": is_substitution,
        "period": {
            "id": str(entry.period_id),
            "name": entry.period.name,
            "period_number": entry.period.period_number,
            "start_time": entry.period.start_time.strftime("%H:%M"),
            "end_time": entry.period.end_time.strftime("%H:%M"),
        },
        "grade": {
            "id": str(entry.grade_id),
            "name": entry.grade.name,
        },
        "section": {
            "id": str(entry.section_id),
            "name": entry.section.name,
        },
        "subject": {
            "id": str(entry.subject_id),
            "name": entry.subject.name,
        } if entry.subject_id else None,
        # TimetableEntry.room is commented out in the model
        "room": None,
        "notes": entry.notes,
        "attendance_taken": attendance_taken,
    }


def get_absent_streaks(section_ids, on_date):
    """
    Students whose most recent attendance days are all ABSENT.
    Returns list of (student, streak_days), longest streak first.
    """
    records = StudentAttendance.objects.filter(
        section_id__in=section_ids,
        attendance_date__lte=on_date,
        attendance_date__gte=on_date - timedelta(days=ABSENT_LOOKBACK_DAYS),
        student__status=Student.Status.ACTIVE,
    ).select_related(
        "student",
        "section",
        "grade",
    ).order_by(
        "student_id",
        "-attendance_date",
    )

    streaks = {}
    finished = set()

    for record in records:
        student_id = record.student_id

        if student_id in finished:
            continue

        if record.status != StudentAttendance.AttendanceStatus.ABSENT:
            finished.add(student_id)
            continue

        if student_id in streaks:
            streaks[student_id][1] += 1
        else:
            streaks[student_id] = [record, 1]

    result = [
        (record, days)
        for record, days in streaks.values()
        if days >= ABSENT_ALERT_MIN_DAYS
    ]

    result.sort(key=lambda item: (-item[1], item[0].student.name))

    return result


# =====================================================================
#  TEACHER DASHBOARD
# =====================================================================
class TeacherDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "teacher_dashboard.view"

    def get(self, request):

        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        # --------------------------------------------------
        # DATE (optional ?date=YYYY-MM-DD, defaults to today)
        # --------------------------------------------------

        now = get_school_now()
        on_date = now.date()

        date_value = request.query_params.get("date")

        if date_value:
            on_date = parse_date(date_value)

            if on_date is None:
                return CustomResponse.errorResponse(
                    description="Invalid date. Use YYYY-MM-DD format."
                )

        # --------------------------------------------------
        # TEACHER
        # --------------------------------------------------

        teacher = Staff.objects.filter(
            user=request.user,
            school=school,
            status=Staff.Status.ACTIVE,
        ).first()

        if teacher is None:
            return CustomResponse.errorResponse(
                description="Active teacher record not found.",
                status=status.HTTP_403_FORBIDDEN,
            )

        try:

            # --------------------------------------------------
            # SUBJECTS + CLASSES THE TEACHER TEACHES
            # --------------------------------------------------

            teaching_entries = list(
                active_timetable_entries(
                    school,
                    on_date,
                ).filter(
                    teacher=teacher,
                ).values(
                    "section_id",
                    "subject__name",
                )
            )

            subject_counter = Counter(
                row["subject__name"]
                for row in teaching_entries
                if row["subject__name"]
            )

            subjects = [name for name, _ in subject_counter.most_common()]

            classes_you_teach = len({row["section_id"] for row in teaching_entries})

            # --------------------------------------------------
            # TODAY'S CLASSES
            # --------------------------------------------------

            today_entries = get_today_entries(school, teacher, on_date)

            today_section_ids = {entry.section_id for entry, _ in today_entries}

            attendance_taken_section_ids = set(
                StudentAttendance.objects.filter(
                    school=school,
                    section_id__in=today_section_ids,
                    attendance_date=on_date,
                ).values_list("section_id", flat=True).distinct()
            )

            today_classes = []

            for entry, is_substitution in today_entries:
                today_classes.append(
                    build_class_data(
                        entry=entry,
                        is_substitution=is_substitution,
                        class_status=get_class_status(entry, on_date, now),
                        attendance_taken=entry.section_id in attendance_taken_section_ids,
                    )
                )

            done_count = sum(1 for item in today_classes if item["status"] == "DONE")

            now_class = next(
                (item for item in today_classes if item["status"] == "NOW"),
                None,
            )

            upcoming = [item for item in today_classes if item["status"] == "UPCOMING"]

            # --------------------------------------------------
            # ATTENDANCE CARD
            # Class-teacher sections; if the teacher is not a class
            # teacher, the sections they teach on this date.
            # --------------------------------------------------

            class_teacher_section_ids = set(
                Section.objects.filter(
                    class_teacher=teacher,
                    status=Section.Status.ACTIVE,
                ).values_list("id", flat=True)
            )

            if class_teacher_section_ids:
                attendance_section_ids = class_teacher_section_ids
                attendance_source = "CLASS_TEACHER_SECTIONS"
            else:
                attendance_section_ids = today_section_ids
                attendance_source = "TODAY_CLASSES"

            total_students = Student.objects.filter(
                school=school,
                section_id__in=attendance_section_ids,
                status=Student.Status.ACTIVE,
            ).count()

            attendance_counts = StudentAttendance.objects.filter(
                school=school,
                section_id__in=attendance_section_ids,
                attendance_date=on_date,
            ).aggregate(
                marked=Count("id"),
                present=Count("id", filter=Q(status__in=PRESENT_STATUSES)),
                absent=Count("id", filter=Q(status=StudentAttendance.AttendanceStatus.ABSENT)),
            )

            present_count = attendance_counts["present"] or 0
            marked_count = attendance_counts["marked"] or 0

            attendance_percentage = (
                round(present_count * 100 / total_students)
                if total_students and marked_count
                else None
            )

            # --------------------------------------------------
            # PENDING REVIEWS
            # --------------------------------------------------

            pending_homework = HomeworkSubmission.objects.filter(
                homework__teacher=teacher,
                homework__school=school,
                homework__is_deleted=False,
                homework__status=Homework.Status.PUBLISHED,
                status=HomeworkSubmission.Status.SUBMITTED,
            )

            pending_assignments = AssignmentSubmission.objects.filter(
                assignment__teacher=teacher,
                assignment__school=school,
                assignment__is_deleted=False,
                assignment__status__in=[
                    Assignment.Status.PUBLISHED,
                    Assignment.Status.CLOSED,
                ],
                status__in=[
                    AssignmentSubmission.Status.SUBMITTED,
                    AssignmentSubmission.Status.LATE,
                ],
            )

            pending_homework_count = pending_homework.count()
            pending_assignment_count = pending_assignments.count()

            # --------------------------------------------------
            # TEACHER DESK (my attendance + leaves)
            # --------------------------------------------------

            my_attendance = StaffAttendance.objects.filter(
                school=school,
                staff=teacher,
                attendance_date=on_date,
            ).first()

            pending_leaves = Leave.objects.filter(
                school=school,
                staff=teacher,
                status=Leave.LeaveStatus.PENDING,
            ).count()

            # --------------------------------------------------
            # PRIORITY ALERTS
            # --------------------------------------------------

            alerts = []

            alert_section_ids = class_teacher_section_ids or today_section_ids

            absent_streaks = get_absent_streaks(alert_section_ids, on_date) if alert_section_ids else []

            if absent_streaks:
                alerts.append({
                    "type": "STUDENTS_ABSENT",
                    "severity": "HIGH",
                    "title": (
                        f"{len(absent_streaks)} students absent for more than "
                        f"{ABSENT_ALERT_MIN_DAYS - 1} days"
                    ),
                    "count": len(absent_streaks),
                    "students": [
                        {
                            "id": str(record.student_id),
                            "name": record.student.name,
                            "admission_number": record.student.admission_number,
                            "grade": record.grade.name,
                            "section": record.section.name,
                            "absent_days": days,
                        }
                        for record, days in absent_streaks
                    ],
                })

            top_assignment = (
                pending_assignments.values(
                    "assignment_id",
                    "assignment__title",
                ).annotate(
                    pending=Count("id"),
                ).order_by(
                    "-pending",
                ).first()
            )

            if top_assignment:
                alerts.append({
                    "type": "ASSIGNMENT_REVIEW_PENDING",
                    "severity": "MEDIUM",
                    "title": (
                        f"{top_assignment['pending']} pending submissions for "
                        f"{top_assignment['assignment__title']}"
                    ),
                    "count": top_assignment["pending"],
                    "assignment_id": str(top_assignment["assignment_id"]),
                })

            top_homework = (
                pending_homework.values(
                    "homework_id",
                    "homework__title",
                ).annotate(
                    pending=Count("id"),
                ).order_by(
                    "-pending",
                ).first()
            )

            if top_homework:
                alerts.append({
                    "type": "HOMEWORK_REVIEW_PENDING",
                    "severity": "MEDIUM",
                    "title": (
                        f"{top_homework['pending']} pending submissions for "
                        f"{top_homework['homework__title']}"
                    ),
                    "count": top_homework["pending"],
                    "homework_id": str(top_homework["homework_id"]),
                })

            # --------------------------------------------------
            # RESPONSE
            # --------------------------------------------------

            data = {
                "greeting": get_greeting(now),
                "date": on_date,
                "day_of_week": DAY_OF_WEEK[on_date.weekday()],
                "school": {
                    "id": str(school.id),
                    "name": school.name,
                },
                "teacher": {
                    "id": str(teacher.id),
                    "name": teacher.name,
                    "employee_id": teacher.employee_id,
                    "profile_image": teacher.profile_image,
                    "department": teacher.department,
                    "subjects": subjects,
                    "primary_subject": subjects[0] if subjects else None,
                    "classes_you_teach": classes_you_teach,
                    "is_class_teacher": bool(class_teacher_section_ids),
                },
                "stats": {
                    "classes_today": {
                        "total": len(today_classes),
                        "done": done_count,
                    },
                    "attendance": {
                        "percentage": attendance_percentage,
                        "present": present_count,
                        "absent": attendance_counts["absent"] or 0,
                        "marked": marked_count,
                        "total_students": total_students,
                        "source": attendance_source,
                    },
                    "pending_homework": {
                        "total": pending_homework_count + pending_assignment_count,
                        "homework": pending_homework_count,
                        "assignments": pending_assignment_count,
                    },
                },
                "coming_up": {
                    "now": now_class,
                    "next": upcoming[0] if upcoming else None,
                },
                "today_classes": today_classes,
                "manage": {
                    "student_attendance": {
                        "taken": len(attendance_taken_section_ids),
                        "total": len(today_section_ids),
                    },
                    "teacher_desk": {
                        "my_attendance": {
                            "status": my_attendance.status,
                            "check_in": my_attendance.check_in,
                            "check_out": my_attendance.check_out,
                        } if my_attendance else None,
                        "pending_leaves": pending_leaves,
                    },
                    "homework": {
                        "pending_review": pending_homework_count,
                    },
                    "assignments": {
                        "pending_review": pending_assignment_count,
                    },
                },
                "alerts": alerts,
            }

            application_logger.info(
                "teacher_dashboard_fetched",
                school_id=str(school.id),
                teacher_id=str(teacher.id),
                date=str(on_date),
                classes_today=len(today_classes),
                alerts=len(alerts),
                requested_by=str(request.user.id),
            )

            return CustomResponse.successResponse(
                data=data,
                description="Teacher dashboard fetched successfully.",
            )

        except Exception:
            application_logger.exception(
                "teacher_dashboard_failed",
                school_id=str(school.id),
                teacher_id=str(teacher.id),
                requested_by=str(request.user.id),
            )

            return CustomResponse.errorResponse(
                description="Unable to fetch teacher dashboard.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )




def banner_data(banner):
    return {
        "id": str(banner.id),
        "image": banner.image,
        "branch": (
            {"id": str(banner.branch.id), "name": banner.branch.name}
            if banner.branch
            else None
        ),
        "placement":banner.placement,
        "is_active": banner.is_active,
        "created_at": banner.created_at,
    }


def parse_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes")


def validate_image(value):
    """Returns (clean_value, error_message_or_None)."""
    value = str(value).strip() if value is not None else ""
    if not value:
        return None, "Image is required."
    if len(value) > 500:
        return None, "Image must be at most 500 characters."
    return value, None


def resolve_branch(school, branch_id):
    """Returns (branch_or_None, error_message_or_None). Empty = whole school."""
    if branch_id in (None, ""):
        return None, None
    branch_uuid = parse_uuid(branch_id)
    if branch_uuid is None:
        return None, "Invalid branch_id."
    branch = Branch.objects.filter(id=branch_uuid, school=school).first()
    if branch is None:
        return None, "Branch not found."
    return branch, None


# ==========================================================
# CREATE
# POST banners/create
# {
#   "image": "https://.../banner.jpg",   required, <= 500
#   "branch_id": "<uuid>",               optional (empty = whole school)
#   "is_active": true                    optional, default true
# }
# ==========================================================

class BannerCreateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "banner.create"

    def post(self, request):

        school = request.school
        data = request.data

        try:

            image, error = validate_image(data.get("image"))
            if error:
                return CustomResponse.errorResponse(description=error)

            branch, error = resolve_branch(school, data.get("branch_id"))
            if error:
                return CustomResponse.errorResponse(description=error)

            placement = data.get("placement") or SchoolBanner.Placement.PARENT_APP

            if placement not in SchoolBanner.Placement.values:
                return CustomResponse.errorResponse(
                    description=(
                        "placement must be one of: "
                        + ", ".join(SchoolBanner.Placement.values)
                    )
                )


            banner = SchoolBanner.objects.create(
                school=school,
                branch=branch,
                image=image,
                placement=placement,
                is_active=parse_bool(data.get("is_active", True)),


            )

            application_logger.info(
                "banner_created",
                user_id=str(request.user.id),
                school_id=str(school.id),
                banner_id=str(banner.id),
            )

            return CustomResponse.successResponse(
                data=banner_data(banner),
                description="Banner created successfully.",
                status=status.HTTP_201_CREATED,
            )

        except Exception as e:

            application_logger.exception(
                "banner_create_failed",
                user_id=str(request.user.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to create banner.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ==========================================================
# LIST (admin: all banners of the school)
# GET banners?is_active=true|false&branch_id=<uuid>&page=&page_size=
# ==========================================================

class BannerListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "banner.view"
    pagination_class = CustomPageNumberPagination

    def get(self, request):

        school = request.school
        params = request.query_params

        try:

            banners = SchoolBanner.objects.filter(
                school=school,
            ).select_related(
                "branch",
            )

            is_active = params.get("is_active")
            if is_active not in (None, ""):
                banners = banners.filter(is_active=parse_bool(is_active))

            branch_id = params.get("branch_id")
            if branch_id:
                branch_uuid = parse_uuid(branch_id)
                if branch_uuid is None:
                    return CustomResponse.errorResponse(description="Invalid branch_id.")
                banners = banners.filter(branch_id=branch_uuid)

            banners = banners.order_by("-created_at")

            placement = params.get("placement")
            if placement not in (None, ""):
                banners = banners.filter(placement=placement)


            total = banners.count()

            paginator = self.pagination_class()
            page = paginator.paginate_queryset(banners, request, view=self)
            if page is None:
                page = banners

            return CustomResponse.successResponse(
                data=[banner_data(banner) for banner in page],
                total=total,
                description="Banners fetched successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "banner_list_failed",
                user_id=str(request.user.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to fetch banners.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ==========================================================
# UPDATE (partial: send only fields to change)
# PUT banners/<banner_id>/update
# { "image": "...", "branch_id": "<uuid>" | "" | null, "is_active": false }
#   image cannot be emptied; branch_id "" or null = whole school
# ==========================================================

class BannerUpdateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "banner.update"

    def put(self, request, banner_id):

        school = request.school
        data = request.data

        try:

            banner = SchoolBanner.objects.filter(
                id=banner_id,
                school=school,
            ).select_related(
                "branch",
            ).first()

            if banner is None:
                return CustomResponse.errorResponse(
                    description="Banner not found.",
                    status=status.HTTP_404_NOT_FOUND,
                )

            updated_fields = []

            if "image" in data:
                image, error = validate_image(data.get("image"))
                if error:
                    return CustomResponse.errorResponse(description=error)
                banner.image = image
                updated_fields.append("image")

            if "branch_id" in data:
                branch, error = resolve_branch(school, data.get("branch_id"))
                if error:
                    return CustomResponse.errorResponse(description=error)
                banner.branch = branch
                updated_fields.append("branch")

            if "is_active" in data:
                banner.is_active = parse_bool(data.get("is_active"))
                updated_fields.append("is_active")
            if "placement" in data:
                placement = data.get("placement")

                if placement not in SchoolBanner.Placement.values:
                    return CustomResponse.errorResponse(
                        description=(
                                "placement must be one of: "
                                + ", ".join(SchoolBanner.Placement.values)
                        )
                    )

                banner.placement = placement
                updated_fields.append("placement")

            if not updated_fields:
                return CustomResponse.errorResponse(
                    description="No fields to update."
                )

            banner.save(update_fields=updated_fields + ["updated_at", "updated_by"])

            application_logger.info(
                "banner_updated",
                user_id=str(request.user.id),
                school_id=str(school.id),
                banner_id=str(banner.id),
                updated_fields=updated_fields,
            )

            return CustomResponse.successResponse(
                data=banner_data(banner),
                description="Banner updated successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "banner_update_failed",
                user_id=str(request.user.id),
                banner_id=str(banner_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to update banner.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ==========================================================
# DELETE (soft delete)
# DELETE banners/<banner_id>/delete
# ==========================================================

class BannerDeleteAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "banner.delete"

    def delete(self, request, banner_id):

        school = request.school

        try:

            banner = SchoolBanner.objects.filter(
                id=banner_id,
                school=school,
            ).first()

            if banner is None:
                return CustomResponse.errorResponse(
                    description="Banner not found.",
                    status=status.HTTP_404_NOT_FOUND,
                )

            banner.soft_delete(request.user)

            application_logger.info(
                "banner_deleted",
                user_id=str(request.user.id),
                school_id=str(school.id),
                banner_id=str(banner.id),
            )

            return CustomResponse.successResponse(
                data={"id": str(banner.id)},
                description="Banner deleted successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "banner_delete_failed",
                user_id=str(request.user.id),
                banner_id=str(banner_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to delete banner.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )