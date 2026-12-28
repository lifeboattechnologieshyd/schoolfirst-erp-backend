import uuid
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db.models import Q
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.school.models.school import Student
from apps.timetable.models import TimetableEntry, TimetableSubstitution, TimetableTerm, Timetable
from shared.helpers.family_zone import get_kid, parse_uuid
from shared.mixins import CustomResponse, CustomPageNumberPagination
from shared.utils.logger import application_logger

class TimetableTermLISTAPIView(APIView):
    permission_classes = [IsAuthenticated]


    def get(self, request):
        try:
            school = request.school

            academic_year_id = request.query_params.get(
                "academic_year_id"
            )
            branch_id = request.query_params.get("branch_id")
            status = request.query_params.get("status")
            search = request.query_params.get("search")

            queryset = (
                TimetableTerm.objects
                .filter(
                    school=school
                )
                .select_related(
                    "academic_year",
                    "branch",
                )
                .order_by(
                    "-academic_year__start_date",
                    "start_date",
                )
            )

            # ---------------------------------
            # Academic year
            # ---------------------------------

            if academic_year_id:
                try:
                    academic_year_uuid = uuid.UUID(
                        str(academic_year_id)
                    )
                except (ValueError, AttributeError):
                    return CustomResponse.errorResponse(
                        description="Invalid academic_year_id."
                    )

                queryset = queryset.filter(
                    academic_year_id=academic_year_uuid
                )

            # ---------------------------------
            # Branch
            # ---------------------------------

            if branch_id:
                try:
                    branch_uuid = uuid.UUID(
                        str(branch_id)
                    )
                except (ValueError, AttributeError):
                    return CustomResponse.errorResponse(
                        description="Invalid branch_id."
                    )

                queryset = queryset.filter(
                    branch_id=branch_uuid
                )

            # ---------------------------------
            # Status
            # ---------------------------------

            if status:
                valid_statuses = [
                    choice[0]
                    for choice in TimetableTerm.status.choices
                ]

                if status not in valid_statuses:
                    return CustomResponse.errorResponse(
                        description="Invalid status."
                    )

                queryset = queryset.filter(
                    status=status
                )

            # ---------------------------------
            # Search
            # ---------------------------------

            if search:
                queryset = queryset.filter(
                    name__icontains=search.strip()
                )

            total = queryset.count()

            # ---------------------------------
            # Pagination
            # ---------------------------------

            paginator = CustomPageNumberPagination()

            page = paginator.paginate_queryset(
                queryset,
                request,
            )

            data = []

            for term in page:
                data.append({
                    "id": term.id,
                    "name": term.name,

                    "academic_year": {
                        "id": term.academic_year.id,
                        "name": term.academic_year.name,
                    },

                    "branch": (
                        {
                            "id": term.branch.id,
                            "name": term.branch.name,
                        }
                        if term.branch
                        else None
                    ),

                    "start_date": term.start_date,
                    "end_date": term.end_date,
                    "status": term.status,
                })

            application_logger.info(
                "timetable_term_list_fetched",
                school_id=str(school.id),
                academic_year_id=academic_year_id,
                branch_id=branch_id,
                status=status,
                total=total,
            )

            return CustomResponse.successResponse(
                data=data,
                total=total,
                description="Timetable terms fetched successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "timetable_term_list_failed",
                error=str(e),
                school_id=(
                    str(school.id)
                    if school
                    else None
                ),
            )

            return CustomResponse.errorResponse(
                description="Failed to fetch timetable terms."
            )



SCHOOL_TIME_ZONE = ZoneInfo("Asia/Kolkata")

WEEK_DAYS = [
    TimetableEntry.DayOfWeek.MONDAY,
    TimetableEntry.DayOfWeek.TUESDAY,
    TimetableEntry.DayOfWeek.WEDNESDAY,
    TimetableEntry.DayOfWeek.THURSDAY,
    TimetableEntry.DayOfWeek.FRIDAY,
    TimetableEntry.DayOfWeek.SATURDAY,
    TimetableEntry.DayOfWeek.SUNDAY,
]


def id_name(obj):
    if obj is None:
        return None

    return {
        "id": str(obj.id),
        "name": obj.name,
    }


def teacher_data(staff):
    if staff is None:
        return None

    return {
        "id": str(staff.id),
        "employee_id": getattr(staff, "employee_id", None),
        "name": staff.name,
    }


def period_data(period):
    if period is None:
        return None

    grades = list(period.grades.all())

    return {
        "id": str(period.id),
        "name": period.name,
        "period_number": period.period_number,
        "start_time": period.start_time.strftime("%H:%M") if period.start_time else None,
        "end_time": period.end_time.strftime("%H:%M") if period.end_time else None,
        "is_break": period.is_break,
        "grades": [{"id": str(g.id), "name": g.name} for g in grades],
        "applies_to_all_grades": not grades,
    }

def term_data(term):
    if term is None:
        return None

    return {
        "id": str(term.id),
        "name": term.name,
        "start_date": term.start_date,
        "end_date": term.end_date,
    }


def resolve_term(student, term_id, reference_date):
    """
    Returns (term, error_message).
      term_id given      -> that ACTIVE term of the student's school
      otherwise          -> ACTIVE term of the student's academic year covering
                            reference_date, else the latest ACTIVE term of that year
    """

    terms = TimetableTerm.objects.filter(
        school_id=student.school_id,
        status=TimetableTerm.Status.ACTIVE,
    )

    if term_id:

        term_uuid = parse_uuid(term_id)

        if term_uuid is None:
            return None, "Invalid term_id."

        term = terms.filter(id=term_uuid).first()

        if term is None:
            return None, "Timetable term not found."

        return term, None

    year_terms = terms.filter(
        academic_year_id=student.academic_year_id,
    )

    term = year_terms.filter(
        start_date__lte=reference_date,
        end_date__gte=reference_date,
    ).first()

    if term is None:
        term = year_terms.order_by("-start_date").first()

    return term, None


class TimetableAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):

        student_id = request.query_params.get("student_id")
        term_id = request.query_params.get("term_id")
        date_value = request.query_params.get("date")

        application_logger.info(
            "student_timetable_started",
            requested_by=str(request.user.id),
            student_id=student_id,
            term_id=term_id,
            date=date_value,
        )

        try:

            # --------------------------------------------------
            # Student (must be this parent's child)
            # --------------------------------------------------

            if not student_id:
                return CustomResponse.errorResponse(
                    description="student_id is required.",
                    status=status.HTTP_400_BAD_REQUEST,
                )

            student = get_kid(student_id, request.user)

            if student is None:

                application_logger.warning(
                    "student_timetable_failed",
                    requested_by=str(request.user.id),
                    student_id=student_id,
                    reason="student_not_found_or_not_linked",
                )

                return CustomResponse.errorResponse(
                    description="Student not found.",
                    status=status.HTTP_404_NOT_FOUND,
                )

            if not student.grade_id or not student.section_id:

                application_logger.warning(
                    "student_timetable_failed",
                    requested_by=str(request.user.id),
                    student_id=str(student.id),
                    reason="student_class_not_assigned",
                )

                return CustomResponse.errorResponse(
                    description="Student is not assigned to a class yet.",
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # --------------------------------------------------
            # Date (optional)
            # --------------------------------------------------

            selected_date = None

            if date_value:
                try:
                    selected_date = date.fromisoformat(str(date_value))
                except (ValueError, TypeError):
                    return CustomResponse.errorResponse(
                        description="Invalid date. Use YYYY-MM-DD format.",
                    )

            reference_date = selected_date or datetime.now(SCHOOL_TIME_ZONE).date()

            # --------------------------------------------------
            # Term
            # --------------------------------------------------

            term, term_error = resolve_term(student, term_id, reference_date)

            if term_error:

                application_logger.warning(
                    "student_timetable_failed",
                    requested_by=str(request.user.id),
                    student_id=str(student.id),
                    term_id=term_id,
                    reason=term_error,
                )

                return CustomResponse.errorResponse(
                    description=term_error,
                    status=status.HTTP_400_BAD_REQUEST,
                )

            schedule = {str(day): [] for day in WEEK_DAYS}
            total_periods = 0
            substitution_count = 0

            # --------------------------------------------------
            # Entries: one term, ACTIVE timetable, student's class
            # --------------------------------------------------

            entries = TimetableEntry.objects.none()

            if term is not None:

                entries = TimetableEntry.objects.filter(
                    timetable__school_id=student.school_id,
                    timetable__term=term,
                    timetable__status=Timetable.Status.ACTIVE,
                    timetable__is_deleted=False,
                    grade_id=student.grade_id,
                    section_id=student.section_id,
                    status=TimetableEntry.Status.ACTIVE,
                ).filter(
                    Q(timetable__branch_id=student.branch_id)
                    | Q(timetable__branch__isnull=True)
                ).select_related(
                    "subject",
                    "teacher",
                    "period",
                ).prefetch_related(
                    "period__grades",
                ).order_by(
                    "day_of_week",
                    "period__start_time",
                    "period__period_number",
                )

                if selected_date:
                    entries = entries.filter(
                        day_of_week=selected_date.strftime("%A").upper(),
                    )

            entries = list(entries)

            # --------------------------------------------------
            # Substitutions (only for a specific date)
            # --------------------------------------------------

            substitutions = {}

            if selected_date and entries:

                substitutions = {
                    substitution.timetable_entry_id: substitution
                    for substitution in TimetableSubstitution.objects.filter(
                        timetable_entry_id__in=[entry.id for entry in entries],
                        date=selected_date,
                        status__in=[
                            TimetableSubstitution.Status.SCHEDULED,
                            TimetableSubstitution.Status.COMPLETED,
                        ],
                    ).select_related(
                        "original_teacher",
                        "substitute_teacher",
                    )
                }

            # --------------------------------------------------
            # Build schedule
            # --------------------------------------------------

            for entry in entries:

                substitution = substitutions.get(entry.id)
                regular_teacher = entry.teacher

                current_teacher = (
                    substitution.substitute_teacher
                    if substitution and substitution.substitute_teacher
                    else regular_teacher
                )

                if substitution:
                    substitution_count += 1

                total_periods += 1

                schedule.setdefault(entry.day_of_week, []).append(
                    {
                        "entry_id": str(entry.id),
                        "period": period_data(entry.period),
                        "subject": id_name(entry.subject),
                        "regular_teacher": teacher_data(regular_teacher),
                        "teacher": teacher_data(current_teacher),
                        "substitution": (
                            {
                                "id": str(substitution.id),
                                "date": substitution.date,
                                "status": substitution.status,
                                "reason": substitution.reason,
                                "original_teacher": id_name(substitution.original_teacher),
                                "substitute_teacher": id_name(substitution.substitute_teacher),
                            }
                            if substitution
                            else None
                        ),
                        "has_substitution": substitution is not None,
                        "notes": entry.notes,
                        "is_break": bool(entry.period and entry.period.is_break),
                        "title": (
                            entry.subject.name if entry.subject
                            else entry.notes or (entry.period.name if entry.period else None)
                        ),

                    }
                )

            application_logger.info(
                "student_timetable_completed",
                requested_by=str(request.user.id),
                student_id=str(student.id),
                term_id=str(term.id) if term else None,
                date=str(selected_date) if selected_date else None,
                total_periods=total_periods,
                substitution_count=substitution_count,
            )

            return CustomResponse.successResponse(
                description=(
                    "Student timetable fetched successfully."
                    if term
                    else "No active timetable term found for this student."
                ),
                data={
                    "student": {
                        "id": str(student.id),
                        "name": student.name,
                        "admission_number": student.admission_number,
                        "grade": id_name(student.grade),
                        "section": id_name(student.section),
                    },
                    "term": term_data(term),
                    "date": selected_date,
                    "total_periods": total_periods,
                    "substitution_count": substitution_count,
                    "schedule": schedule,
                },
            )

        except Exception as exc:

            application_logger.exception(
                "student_timetable_exception",
                requested_by=str(request.user.id),
                student_id=student_id,
                error=str(exc),
            )

            return CustomResponse.errorResponse(
                description="Something went wrong while fetching the timetable.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )