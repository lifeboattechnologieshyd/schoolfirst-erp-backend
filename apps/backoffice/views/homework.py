from datetime import date

from django.db import transaction
from django.db.models import Q
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.calendar.models import CalendarEvent, CalendarEventTarget
from apps.homework.models import Homework, HomeworkSubmission, HomeworkSection, HomeworkAttachment
from apps.school.models.school import Staff, Section, Branch, Subject, Grade, AcademicYear, Student
from shared.helpers.family_zone import parse_uuid
from shared.mixins import CustomResponse
from shared.permissions import HasPermission
from shared.utils.calendar import create_calendar_event
from shared.utils.logger import application_logger




def _invalid_section_message(invalid_sections, grade, branch):
    """Human message for sections that can't be used with this grade/branch."""

    reasons = []

    for section in invalid_sections:

        if section.grade_id != grade.id:
            reasons.append(
                f"{section.name} belongs to {section.grade.name}, not {grade.name}"
            )
        elif branch is None and section.branch_id:
            reasons.append(
                f"{section.name} belongs to branch '{section.branch.name}' - select that branch"
            )
        elif branch is not None and section.branch_id != branch.id:
            reasons.append(
                f"{section.name} is not in branch '{branch.name}'"
            )
        else:
            reasons.append(f"{section.name} cannot be used")

    return "Invalid section(s): " + "; ".join(reasons) + "."


def create_homework(request, school, teacher, created_via):
    """
    Shared validation + creation for both homework APIs.
    `teacher` is already decided by the calling view.
    `created_via` = "TEACHER" or "ADMIN" (for logs).
    Returns a CustomResponse.
    """

    data = request.data

    # ------------------------------------------------------
    # Required fields
    # ------------------------------------------------------

    required_fields = [
        "academic_year_id",
        "grade_id",
        "subject_id",
        "section_ids",
        "title",
        "description",
        "assigned_date",
        "due_date",
    ]

    for field in required_fields:
        if data.get(field) in [None, "", []]:

            application_logger.warning(
                "homework_create_failed",
                reason="required_field_missing",
                field=field,
                school_id=str(school.id),
                created_via=created_via,
            )

            return CustomResponse.errorResponse(
                description=f"{field} is required."
            )

    # ------------------------------------------------------
    # UUID checks (bad value -> 400, not 500)
    # ------------------------------------------------------

    academic_year_uuid = parse_uuid(data.get("academic_year_id"))
    grade_uuid = parse_uuid(data.get("grade_id"))
    subject_uuid = parse_uuid(data.get("subject_id"))

    if not academic_year_uuid or not grade_uuid or not subject_uuid:
        return CustomResponse.errorResponse(
            description="Invalid academic_year_id, grade_id or subject_id."
        )

    # ------------------------------------------------------
    # Academic year / grade / subject
    # ------------------------------------------------------

    academic_year = AcademicYear.objects.filter(
        id=academic_year_uuid,
        school=school,
    ).first()

    if academic_year is None:
        return CustomResponse.errorResponse(
            description="Academic year not found."
        )

    grade = Grade.objects.filter(
        id=grade_uuid,
        school=school,
        academic_year=academic_year,
    ).first()

    if grade is None:
        return CustomResponse.errorResponse(
            description="Grade not found."
        )

    subject = Subject.objects.filter(
        id=subject_uuid,
        school=school,
        academic_year=academic_year,
        status=Subject.Status.ACTIVE,
    ).first()

    if subject is None:
        return CustomResponse.errorResponse(
            description="Subject not found."
        )

    # ------------------------------------------------------
    # Branch (optional)
    # ------------------------------------------------------

    branch = None
    branch_id = data.get("branch_id")

    if branch_id:

        branch_uuid = parse_uuid(branch_id)

        if branch_uuid is None:
            return CustomResponse.errorResponse(
                description="Invalid branch_id."
            )

        branch = Branch.objects.filter(
            id=branch_uuid,
            school=school,
        ).first()

        if branch is None:
            return CustomResponse.errorResponse(
                description="Branch not found."
            )

    # ------------------------------------------------------
    # Sections (one homework for many sections)
    # ------------------------------------------------------

    section_ids = data.get("section_ids")

    if not isinstance(section_ids, list):
        return CustomResponse.errorResponse(
            description="section_ids must be a list."
        )

    section_uuids = []

    for section_id in dict.fromkeys(str(value) for value in section_ids):
        section_uuid = parse_uuid(section_id)
        if section_uuid is None:
            return CustomResponse.errorResponse(
                description=f"Invalid section id: {section_id}."
            )
        section_uuids.append(section_uuid)

    sections = Section.objects.filter(
        id__in=section_uuids,
        grade=grade,
    )

    if branch:
        sections = sections.filter(branch=branch)
    else:
        sections = sections.filter(branch__isnull=True)

    sections = list(sections)
    valid_section_ids = {section.id for section in sections}

    invalid_section_ids = [
        section_uuid
        for section_uuid in section_uuids
        if section_uuid not in valid_section_ids
    ]

    if invalid_section_ids:

        invalid_sections = list(
            Section.objects.filter(
                id__in=invalid_section_ids,
            ).select_related(
                "grade",
                "branch",
            )
        )

        if len(invalid_sections) < len(invalid_section_ids):
            return CustomResponse.errorResponse(
                description="One or more sections were not found."
            )

        invalid_section_details = [
            {
                "id": str(section.id),
                "name": section.name,
                "grade": section.grade.name,
                "branch": section.branch.name if section.branch else None,
            }
            for section in invalid_sections
        ]

        application_logger.warning(
            "homework_create_failed",
            reason="invalid_sections",
            invalid_section_details=invalid_section_details,
            grade_id=str(grade.id),
            branch_id=str(branch.id) if branch else None,
            created_via=created_via,
        )

        return CustomResponse.errorResponse(
            description=_invalid_section_message(invalid_sections, grade, branch),
            data={
                "invalid_sections": invalid_section_details,
            },
        )

    # ------------------------------------------------------
    # Attachments
    # ------------------------------------------------------

    attachments = data.get("attachments") or []

    if not isinstance(attachments, list):
        return CustomResponse.errorResponse(
            description="attachments must be a list."
        )

    for attachment in attachments:

        if not isinstance(attachment, dict):
            return CustomResponse.errorResponse(
                description="Each attachment must be an object."
            )

        if not attachment.get("file_name"):
            return CustomResponse.errorResponse(
                description="Attachment file_name is required."
            )

        if not attachment.get("file_url"):
            return CustomResponse.errorResponse(
                description="Attachment file_url is required."
            )

    # ------------------------------------------------------
    # Status + dates
    # ------------------------------------------------------

    homework_status = data.get("status", Homework.Status.DRAFT)

    if homework_status not in Homework.Status.values:
        return CustomResponse.errorResponse(
            description="Invalid status."
        )

    try:
        assigned_date = date.fromisoformat(str(data.get("assigned_date")))
        due_date = date.fromisoformat(str(data.get("due_date")))
    except (TypeError, ValueError):
        return CustomResponse.errorResponse(
            description="Invalid assigned_date or due_date. Use YYYY-MM-DD."
        )

    if due_date < assigned_date:
        return CustomResponse.errorResponse(
            description="Due date must be greater than or equal to assigned date."
        )

    # ------------------------------------------------------
    # Create
    # ------------------------------------------------------

    try:

        with transaction.atomic():

            homework = Homework.objects.create(
                school=school,
                branch=branch,
                academic_year=academic_year,
                grade=grade,
                subject=subject,
                teacher=teacher,
                title=str(data.get("title")).strip(),
                description=str(data.get("description")).strip(),
                assigned_date=assigned_date,
                due_date=due_date,
                status=homework_status,
            )

            HomeworkSection.objects.bulk_create(
                [
                    HomeworkSection(
                        homework=homework,
                        section=section,
                    )
                    for section in sections
                ]
            )

            HomeworkAttachment.objects.bulk_create(
                [
                    HomeworkAttachment(
                        homework=homework,
                        file_name=str(attachment["file_name"]).strip(),
                        file_url=str(attachment["file_url"]).strip(),
                    )
                    for attachment in attachments
                ]
            )

            create_calendar_event(
                school=school,
                title=homework.title,
                description=homework.description,
                event_type=CalendarEvent.EventType.HOMEWORK,
                event_date=homework.due_date,
                reference_id=homework.id,
                target_type=CalendarEventTarget.TargetType.SECTION,
                academic_year=academic_year,
                branch=branch,
                grade=grade,
                sections=sections,
            )

    except Exception as e:

        application_logger.exception(
            "homework_create_failed",
            school_id=str(school.id),
            user_id=str(request.user.id),
            created_via=created_via,
            error=str(e),
        )

        return CustomResponse.errorResponse(
            description="Something went wrong while creating homework.",
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    application_logger.info(
        "homework_created",
        homework_id=str(homework.id),
        school_id=str(school.id),
        branch_id=str(branch.id) if branch else None,
        academic_year_id=str(academic_year.id),
        grade_id=str(grade.id),
        subject_id=str(subject.id),
        teacher_id=str(teacher.id),
        created_via=created_via,
        section_count=len(sections),
        attachment_count=len(attachments),
        user_id=str(request.user.id),
    )

    return CustomResponse.successResponse(
        description="Homework created successfully.",
        data={
            "id": str(homework.id),
            "title": homework.title,
            "teacher": {
                "id": str(teacher.id),
                "name": teacher.name,
            },
            "sections": [
                {"id": str(section.id), "name": section.name}
                for section in sections
            ],
        },
    )


# ==========================================================
# TEACHER API - teacher from the token only
# POST homework/create   (teacher_id is ignored)
# ==========================================================

class CreateHomeworkAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]

    required_permission = "homework.create"

    def post(self, request):

        school = request.school

        application_logger.info(
            "homework_create_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            created_via="TEACHER",
        )

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        teacher = Staff.objects.filter(
            user=request.user,
            school=school,
            status=Staff.Status.ACTIVE,
        ).first()

        if teacher is None:

            application_logger.warning(
                "homework_create_failed",
                reason="staff_profile_not_found",
                user_id=str(request.user.id),
                school_id=str(school.id),
            )

            return CustomResponse.errorResponse(
                description=(
                    "Only staff of this school can create homework. "
                    "Your login is not linked to an active staff profile."
                ),
                status=status.HTTP_403_FORBIDDEN,
            )

        return create_homework(
            request,
            school,
            teacher,
            created_via="TEACHER",
        )


# ==========================================================
# ADMIN API - admin/coordinator uploads FOR a teacher
# POST homework/create-for-teacher
# { "teacher_id": "<staff uuid>", ...same fields as the teacher API }
# ==========================================================

class AdminCreateHomeworkAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]

    required_permission = "homework.create_on_behalf"

    def post(self, request):

        school = request.school
        teacher_id = request.data.get("teacher_id")

        application_logger.info(
            "homework_create_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            teacher_id=teacher_id,
            created_via="ADMIN",
        )

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        if not teacher_id:
            return CustomResponse.errorResponse(
                description="teacher_id is required."
            )

        teacher_uuid = parse_uuid(teacher_id)

        if teacher_uuid is None:
            return CustomResponse.errorResponse(
                description="Invalid teacher_id."
            )

        teacher = Staff.objects.filter(
            id=teacher_uuid,
            school=school,
            staff_type=Staff.StaffType.TEACHER,
            status=Staff.Status.ACTIVE,
        ).first()

        if teacher is None:

            application_logger.warning(
                "homework_create_failed",
                reason="teacher_not_found",
                teacher_id=teacher_id,
                school_id=str(school.id),
                created_via="ADMIN",
            )

            return CustomResponse.errorResponse(
                description="Teacher not found or not an active teacher of this school."
            )

        return create_homework(
            request,
            school,
            teacher,
            created_via="ADMIN",
        )


class HomeworkListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]

    required_permission = "homework.view"

    def get(self, request):

        school = request.school

        application_logger.info(
            "homework_list_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        try:

            if school is None:

                application_logger.warning(
                    "homework_list_failed",
                    reason="school_not_found",
                    user_id=str(request.user.id),
                )

                return CustomResponse.errorResponse(
                    description="School not found."
                )

            homeworks = Homework.objects.select_related(
                "academic_year",
                "branch",
                "grade",
                "subject",
                "teacher",
            ).prefetch_related(
                "homework_sections__section",
                "attachments",
            ).filter(
                school=school,
            )

            academic_year_id = request.query_params.get("academic_year_id")
            branch_id = request.headers.get("X-Branch-Id")
            grade_id = request.query_params.get("grade_id")
            subject_id = request.query_params.get("subject_id")
            teacher_id = request.query_params.get("teacher_id")
            section_id = request.query_params.get("section_id")
            status = request.query_params.get("status")
            assigned_date = request.query_params.get("assigned_date")
            due_date = request.query_params.get("due_date")
            search = request.query_params.get("search")

            if academic_year_id:
                homeworks = homeworks.filter(
                    academic_year_id=academic_year_id,
                )

            if branch_id:
                homeworks = homeworks.filter(
                    branch_id=branch_id,
                )

            if grade_id:
                homeworks = homeworks.filter(
                    grade_id=grade_id,
                )

            if subject_id:
                homeworks = homeworks.filter(
                    subject_id=subject_id,
                )

            if teacher_id:
                homeworks = homeworks.filter(
                    teacher_id=teacher_id,
                )

            if section_id:
                homeworks = homeworks.filter(
                    homework_sections__section_id=section_id,
                )

            if status:
                homeworks = homeworks.filter(
                    status=status,
                )

            if assigned_date:
                homeworks = homeworks.filter(
                    assigned_date=assigned_date,
                )

            if due_date:
                homeworks = homeworks.filter(
                    due_date=due_date,
                )

            if search:
                homeworks = homeworks.filter(
                    Q(title__icontains=search)
                    | Q(description__icontains=search)
                )

            homeworks = homeworks.distinct().order_by(
                "-assigned_date",
                "-created_at",
            )

            data = []

            for homework in homeworks:

                data.append({
                    "id": str(homework.id),
                    "title": homework.title,
                    "description": homework.description,
                    "assigned_date": homework.assigned_date,
                    "due_date": homework.due_date,
                    "status": homework.status,
                    "academic_year": {
                        "id": str(homework.academic_year.id),
                        "name": homework.academic_year.name,
                    },
                    "branch": {
                        "id": str(homework.branch.id),
                        "name": homework.branch.name,
                    } if homework.branch else None,
                    "grade": {
                        "id": str(homework.grade.id),
                        "name": homework.grade.name,
                    },
                    "subject": {
                        "id": str(homework.subject.id),
                        "name": homework.subject.name,
                    },
                    "teacher": {
                        "id": str(homework.teacher.id),
                        "name": homework.teacher.name,
                    },
                    "sections": [
                        {
                            "id": str(item.section.id),
                            "name": item.section.name,
                        }
                        for item in homework.homework_sections.all()
                    ],
                    "attachments": [
                        {
                            "id": str(
                                attachment.id
                            ),
                            "file_name": attachment.file_name,
                            "file_url": attachment.file_url,
                        }
                        for attachment
                        in homework.attachments.all()
                    ],

                })

            application_logger.info(
                "homework_list_fetched",
                school_id=str(school.id),
                user_id=str(request.user.id),
                total_count=len(data),
            )

            return CustomResponse.successResponse(
                description="Homeworks fetched successfully.",
                data=data,
                total_count=len(data),
            )

        except Exception:

            application_logger.exception(
                "homework_list_failed",
                school_id=str(school.id) if school else None,
                user_id=str(request.user.id),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while fetching homeworks."
            )



class HomeworkUpdateAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "homework.update"

    def put(self, request, homework_id):

        school = request.school
        user = request.user

        application_logger.info(
            "homework_update_started",
            user_id=str(user.id),
            school_id=str(school.id) if school else None,
            homework_id=str(homework_id),
        )

        try:

            if school is None:

                application_logger.warning(
                    "homework_update_failed",
                    reason="school_not_found",
                    user_id=str(user.id),
                )

                return CustomResponse.errorResponse(
                    description="School not found."
                )

            homework = Homework.objects.filter(
                id=homework_id,
                school=school,
            ).first()

            if homework is None:

                application_logger.warning(
                    "homework_update_failed",
                    reason="homework_not_found",
                    homework_id=str(homework_id),
                    school_id=str(school.id),
                )

                return CustomResponse.errorResponse(
                    description="Homework not found."
                )

            academic_year = homework.academic_year

            if "academic_year_id" in request.data:

                academic_year = AcademicYear.objects.filter(
                    id=request.data.get("academic_year_id"),
                    school=school,
                ).first()

                if academic_year is None:

                    return CustomResponse.errorResponse(
                        description="Academic year not found."
                    )

            grade = homework.grade

            if "grade_id" in request.data:

                grade = Grade.objects.filter(
                    id=request.data.get("grade_id"),
                    school=school,
                    academic_year=academic_year,
                ).first()

                if grade is None:

                    return CustomResponse.errorResponse(
                        description="Grade not found."
                    )

            subject = homework.subject

            if "subject_id" in request.data:

                subject = Subject.objects.filter(
                    id=request.data.get("subject_id"),
                    school=school,
                    academic_year=academic_year,
                    status=Subject.Status.ACTIVE,
                ).first()

                if subject is None:

                    return CustomResponse.errorResponse(
                        description="Subject not found."
                    )

            teacher = homework.teacher

            if "teacher_id" in request.data:

                teacher = Staff.objects.filter(
                    id=request.data.get("teacher_id"),
                    school=school,
                    status=Staff.Status.ACTIVE,
                ).first()

                if teacher is None:

                    return CustomResponse.errorResponse(
                        description="Teacher not found."
                    )

            branch = homework.branch

            if "branch_id" in request.data:

                branch_id = request.data.get("branch_id")

                if branch_id:

                    branch = Branch.objects.filter(
                        id=branch_id,
                        school=school,
                    ).first()

                    if branch is None:

                        application_logger.warning(
                            "homework_update_failed",
                            reason="branch_not_found",
                            branch_id=branch_id,
                            homework_id=str(homework.id),
                        )

                        return CustomResponse.errorResponse(
                            description="Branch not found."
                        )

                else:

                    branch = None

            sections = None

            if "section_ids" in request.data:

                section_ids = request.data.get("section_ids")

                if not isinstance(section_ids, list):

                    application_logger.warning(
                        "homework_update_failed",
                        reason="invalid_section_ids",
                        homework_id=str(homework.id),
                    )

                    return CustomResponse.errorResponse(
                        description="section_ids must be a list."
                    )

                section_ids = list(set(section_ids))

                sections = Section.objects.filter(
                    id__in=section_ids,
                    grade=grade,
                    branch=branch,
                )

                if sections.count() != len(section_ids):

                    application_logger.warning(
                        "homework_update_failed",
                        reason="invalid_sections",
                        homework_id=str(homework.id),
                    )

                    return CustomResponse.errorResponse(
                        description="One or more sections are invalid."
                    )
            attachments = None

            if "attachments" in request.data:

                attachments = request.data.get("attachments")

                if attachments is None:
                    attachments = []

                if not isinstance(attachments, list):
                    application_logger.warning(
                        "homework_update_failed",
                        reason="invalid_attachments",
                        homework_id=str(homework.id),
                    )

                    return CustomResponse.errorResponse(
                        description="attachments must be a list."
                    )

                for attachment in attachments:

                    if not isinstance(attachment, dict):
                        return CustomResponse.errorResponse(
                            description="Each attachment must be an object."
                        )

                    file_name = attachment.get("file_name")
                    file_url = attachment.get("file_url")

                    if not file_name:
                        return CustomResponse.errorResponse(
                            description="Attachment file_name is required."
                        )

                    if not file_url:
                        return CustomResponse.errorResponse(
                            description="Attachment file_url is required."
                        )

            status = request.data.get(
                "status",
                homework.status,
            )

            if status not in Homework.Status.values:

                return CustomResponse.errorResponse(
                    description="Invalid status."
                )

            assigned_date = request.data.get(
                "assigned_date",
                homework.assigned_date,
            )

            due_date = request.data.get(
                "due_date",
                homework.due_date,
            )

            if due_date < assigned_date:

                return CustomResponse.errorResponse(
                    description="Due date must be greater than or equal to assigned date."
                )
            with transaction.atomic():

                if "branch_id" in request.data:
                    homework.branch = branch

                if "academic_year_id" in request.data:
                    homework.academic_year = academic_year

                if "grade_id" in request.data:
                    homework.grade = grade

                if "subject_id" in request.data:
                    homework.subject = subject

                if "teacher_id" in request.data:
                    homework.teacher = teacher

                if "title" in request.data:
                    homework.title = request.data.get(
                        "title",
                    ).strip()

                if "description" in request.data:
                    homework.description = request.data.get(
                        "description",
                    ).strip()

                if "assigned_date" in request.data:
                    homework.assigned_date = assigned_date

                if "due_date" in request.data:
                    homework.due_date = due_date

                if "status" in request.data:
                    homework.status = status

                homework.save()

                if sections is not None:

                    HomeworkSection.objects.filter(
                        homework=homework,
                    ).delete()

                    HomeworkSection.objects.bulk_create(
                        [
                            HomeworkSection(
                                homework=homework,
                                section=section,
                            )
                            for section in sections
                        ]
                    )

                if attachments is not None:
                    HomeworkAttachment.objects.filter(
                        homework=homework,
                    ).delete()

                    HomeworkAttachment.objects.bulk_create(
                        [
                            HomeworkAttachment(
                                homework=homework,
                                file_name=attachment["file_name"].strip(),
                                file_url=attachment["file_url"].strip(),
                            )
                            for attachment in attachments
                        ]
                    )

            application_logger.info(
                "homework_updated",
                homework_id=str(homework.id),
                school_id=str(school.id),
                branch_id=str(homework.branch.id)
                if homework.branch
                else None,
                academic_year_id=str(homework.academic_year.id),
                grade_id=str(homework.grade.id),
                subject_id=str(homework.subject.id),
                teacher_id=str(homework.teacher.id),
                section_count=(
                    HomeworkSection.objects.filter(
                        homework=homework,
                    ).count()
                ),
                attachment_count=len(attachments),
                user_id=str(user.id),
            )

            return CustomResponse.successResponse(
                description="Homework updated successfully.",
                data={
                    "id": str(homework.id),
                    "title": homework.title,
                },
            )

        except Exception as e:

            application_logger.exception(
                "homework_update_failed",
                homework_id=str(homework_id),
                school_id=str(school.id) if school else None,
                user_id=str(user.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while updating homework."
            )





class TeacherHomeworkSubmissionListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]

    required_permission = "homework.submission.view"

    def get(self, request, homework_id):

        school = request.school

        application_logger.info(
            "teacher_homework_submission_list_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            homework_id=str(homework_id),
        )

        try:

            if school is None:

                return CustomResponse.errorResponse(
                    description="School not found."
                )

            homework = Homework.objects.select_related(
                "grade",
                "subject",
                "teacher",
                "academic_year",
            ).prefetch_related(
                "homework_sections__section",
            ).filter(
                id=homework_id,
                school=school,
            ).first()

            if homework is None:

                application_logger.warning(
                    "teacher_homework_submission_list_failed",
                    reason="homework_not_found",
                    homework_id=str(homework_id),
                )

                return CustomResponse.errorResponse(
                    description="Homework not found."
                )
            section_id = request.query_params.get("section_id")
            status_filter = (request.query_params.get("status") or "").upper()

            homework_section_ids = {
                hs.section_id for hs in homework.homework_sections.all()
            }

            if section_id:
                section_uuid = parse_uuid(section_id)
                if section_uuid is None or section_uuid not in homework_section_ids:
                    return CustomResponse.errorResponse(
                        description="This homework is not assigned to the selected section."
                    )

            if status_filter and status_filter not in HomeworkSubmission.Status.values:
                return CustomResponse.errorResponse(
                    description=f"status must be one of {HomeworkSubmission.Status.values}."
                )

            students = Student.objects.select_related(
                "section",
            ).filter(
                grade=homework.grade,
                section__homework_sections__homework=homework,
                status=Student.Status.ACTIVE,
            )

            if section_id:
                students = students.filter(section_id=section_uuid)

            students = students.distinct().order_by(
                "section__name",
                "roll_number",
            )

            submissions = HomeworkSubmission.objects.prefetch_related(
                "attachments",
            ).filter(
                homework=homework,
            )

            submission_map = {
                submission.student_id: submission
                for submission in submissions
            }
            sections = [
                {
                    "id": str(homework_section.section.id),
                    "name": homework_section.section.name,
                }
                for homework_section in homework.homework_sections.all()
            ]

            data = []
            summary = {
                HomeworkSubmission.Status.PENDING: 0,
                HomeworkSubmission.Status.SUBMITTED: 0,
                HomeworkSubmission.Status.CHECKED: 0,
            }

            for student in students:

                submission = submission_map.get(
                    student.id,
                )
                status_value = (
                    submission.status if submission else HomeworkSubmission.Status.PENDING
                )

                summary[status_value] = summary.get(status_value, 0) + 1

                if status_filter and status_value != status_filter:
                    continue

                data.append({

                    "student": {

                        "id": str(student.id),
                        "admission_number": student.admission_number,
                        "roll_number": student.roll_number,
                        "name": student.name,
                        "photo_url": student.photo_url,
                        "section": (
                            {"id": str(student.section.id), "name": student.section.name}
                            if student.section_id else None
                        ),
                    },

                    "submission": {
                        "submission_id": (
                            str(submission.id)
                            if submission
                            else None
                        ),

                        "status": (
                            submission.status
                            if submission
                            else HomeworkSubmission.Status.PENDING
                        ),

                        "submitted_at": (
                            submission.submitted_at
                            if submission
                            else None
                        ),

                        "remarks": (
                            submission.remarks
                            if submission
                            else None
                        ),

                        "teacher_remarks": (
                            submission.teacher_remarks
                            if submission
                            else None
                        ),

                        "attachments": [

                            {
                                "id": str(file.id),
                                "file_name": file.file_name,
                                "file_url": file.file_url,
                            }

                            for file in (
                                submission.attachments.all()
                                if submission
                                else []
                            )

                        ],

                    },

                })

            application_logger.info(
                "teacher_homework_submission_list_fetched",
                user_id=str(request.user.id),
                homework_id=str(homework.id),
                total_count=len(data),
            )

            return CustomResponse.successResponse(
                description="Homework submissions fetched successfully.",
                data={
                    "homework": {
                        "id": str(homework.id),
                        "title": homework.title,
                        "subject": homework.subject.name,
                        "grade": homework.grade.name,
                        "academic_year": homework.academic_year.name,

                    },
                    "sections": sections,
                    "selected_section_id": section_id,
                    "summary": {
                        "total": sum(summary.values()),
                        "pending": summary[HomeworkSubmission.Status.PENDING],
                        "submitted": summary[HomeworkSubmission.Status.SUBMITTED],
                        "checked": summary[HomeworkSubmission.Status.CHECKED],
                    },
                    "students": data,
                },
                total_count=len(data),
            )

        except Exception:

            application_logger.exception(
                "teacher_homework_submission_list_failed",
                user_id=str(request.user.id),
                homework_id=str(homework_id),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while fetching homework submissions."
            )


class TeacherCheckHomeworkAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]

    required_permission = "homework.check"

    def put(self, request, submission_id):

        school = request.school

        application_logger.info(
            "teacher_homework_check_started",
            user_id=str(request.user.id),
            school_id=str(school.id) if school else None,
            submission_id=str(submission_id),
        )

        try:

            if school is None:

                return CustomResponse.errorResponse(
                    description="School not found."
                )

            teacher_remarks = request.data.get("teacher_remarks")

            status = request.data.get(
                "status",
                HomeworkSubmission.Status.CHECKED,
            )

            if status not in HomeworkSubmission.Status.values:

                return CustomResponse.errorResponse(
                    description="Invalid status."
                )

            submission = HomeworkSubmission.objects.select_related(
                "homework",
                "student",
                "homework__school",
            ).filter(
                id=submission_id,
                homework__school=school,
            ).first()

            if submission is None:

                application_logger.warning(
                    "teacher_homework_check_failed",
                    reason="submission_not_found",
                    submission_id=str(submission_id),
                )

                return CustomResponse.errorResponse(
                    description="Homework submission not found."
                )

            with transaction.atomic():

                submission.teacher_remarks = teacher_remarks
                submission.status = status

                submission.save(
                    update_fields=[
                        "teacher_remarks",
                        "status",
                        "updated_at",
                    ]
                )

            application_logger.info(
                "teacher_homework_checked",
                user_id=str(request.user.id),
                submission_id=str(submission.id),
                homework_id=str(submission.homework.id),
                student_id=str(submission.student.id),
            )

            return CustomResponse.successResponse(
                description="Homework checked successfully.",
                data={
                    "submission_id": str(submission.id),
                    "status": submission.status,
                    "teacher_remarks": submission.teacher_remarks,
                },
            )

        except Exception:

            application_logger.exception(
                "teacher_homework_check_failed",
                user_id=str(request.user.id),
                submission_id=str(submission_id),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while checking homework."
            )