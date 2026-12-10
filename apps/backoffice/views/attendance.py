import uuid
from datetime import date, timedelta, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction, IntegrityError
from django.db.models import Count, Q, Prefetch, Max
from django.db.models.functions import TruncMonth
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_time
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.attendance.models import StudentAttendance, StaffAttendance, Leave, LeaveDay
from apps.school.models.school import Grade, Section, Student, Staff, Branch, AcademicYear
from shared.helpers.attendance_sessions import SESSION_FIELD, apply_attendance, SESSION_STATUSES
from shared.mixins import CustomResponse, CustomPageNumberPagination
from shared.permissions import HasPermission
from shared.utils.logger import application_logger



class BulkMarkStudentAttendanceAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_attendance.create"

    def post(self, request):
        school = request.school

        grade_id = request.data.get("grade_id")
        section_id = request.data.get("section_id")
        attendance_date_input = request.data.get("attendance_date")
        students_data = request.data.get("students")
        session = request.data.get("session") or None

        application_logger.info(
            "bulk_student_attendance_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            grade_id=grade_id,
            section_id=section_id,
            attendance_date=attendance_date_input,
            session=session,
        )

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        if session and session not in SESSION_FIELD:
            return CustomResponse.errorResponse(
                description="Invalid session. Use MORNING or AFTERNOON."
            )

        staff = Staff.objects.filter(
            user=request.user,
            school=school,
            status=Staff.Status.ACTIVE,
        ).first()

        if staff is None:
            return CustomResponse.errorResponse(
                description="Active staff record not found for this user."
            )

        required_fields = {
            "grade_id": grade_id,
            "section_id": section_id,
            "attendance_date": attendance_date_input,
            "students": students_data,
        }

        for field, value in required_fields.items():
            if value is None or value == "":
                return CustomResponse.errorResponse(description=f"{field} is required.")

        if not isinstance(students_data, list) or not students_data:
            return CustomResponse.errorResponse(description="Students must be a non-empty list.")

        try:
            grade_uuid = uuid.UUID(str(grade_id))
            section_uuid = uuid.UUID(str(section_id))
        except (ValueError, TypeError, AttributeError):
            return CustomResponse.errorResponse(description="Invalid grade or section ID.")

        attendance_date = parse_date(str(attendance_date_input))

        if attendance_date is None:
            return CustomResponse.errorResponse(
                description="Invalid attendance date. Use YYYY-MM-DD."
            )

        if attendance_date > timezone.now().astimezone(SCHOOL_TIME_ZONE).date():
            return CustomResponse.errorResponse(
                description="Attendance date cannot be in the future."
            )

        grade = Grade.objects.filter(id=grade_uuid, school=school).first()

        if grade is None:
            return CustomResponse.errorResponse(description="Grade not found.")

        section = Section.objects.filter(id=section_uuid).first()

        if section is None:
            return CustomResponse.errorResponse(description="Section not found.")

        if hasattr(section, "grade_id") and section.grade_id != grade.id:
            return CustomResponse.errorResponse(
                description="Section does not belong to the selected grade."
            )

        # A half can be PRESENT / ABSENT / LATE / LEAVE; full day also HALF_DAY
        allowed_statuses = (
            SESSION_STATUSES if session else set(StudentAttendance.AttendanceStatus.values)
        )

        validated_students = []
        seen_student_ids = set()

        for index, item in enumerate(students_data):
            if not isinstance(item, dict):
                return CustomResponse.errorResponse(
                    description=f"Invalid student data at index {index}."
                )

            student_id = item.get("student_id")
            status = item.get("status")

            if not student_id:
                return CustomResponse.errorResponse(
                    description=f"Student ID is required at index {index}."
                )

            if status not in allowed_statuses:
                return CustomResponse.errorResponse(
                    description=(
                        f"Invalid attendance status at index {index}. "
                        f"Use {', '.join(sorted(allowed_statuses))}."
                    )
                )

            try:
                student_uuid = uuid.UUID(str(student_id))
            except (ValueError, TypeError, AttributeError):
                return CustomResponse.errorResponse(
                    description=f"Invalid student ID at index {index}."
                )

            if student_uuid in seen_student_ids:
                return CustomResponse.errorResponse(
                    description=f"Duplicate student ID: {student_id}."
                )

            seen_student_ids.add(student_uuid)

            validated_students.append({
                "student_id": student_uuid,
                "status": status,
                "remarks": item.get("remarks"),
            })

        student_ids = [item["student_id"] for item in validated_students]

        students_by_id = {
            student.id: student
            for student in Student.objects.filter(id__in=student_ids, school=school)
        }

        if len(students_by_id) != len(student_ids):
            return CustomResponse.errorResponse(
                description="One or more students were not found in this school."
            )

        for item in validated_students:
            student = students_by_id[item["student_id"]]

            if student.section_id != section.id:
                return CustomResponse.errorResponse(
                    description=f"Student {student.id} does not belong to the selected section."
                )

            if hasattr(student, "grade_id") and student.grade_id != grade.id:
                return CustomResponse.errorResponse(
                    description=f"Student {student.id} does not belong to the selected grade."
                )

        created_count = 0
        updated_count = 0
        final_statuses = []

        try:
            with transaction.atomic():

                # Approved leave for the exact date (leave dates may be
                # non-consecutive, so use LeaveDay, not start/end dates).
                leave_by_student = {
                    leave_day.leave.student_id: leave_day
                    for leave_day in LeaveDay.objects.filter(
                        leave__school=school,
                        leave__applicant_type=Leave.ApplicantType.STUDENT,
                        leave__student_id__in=student_ids,
                        leave__status=Leave.LeaveStatus.APPROVED,
                        leave_date=attendance_date,
                    ).select_related("leave")
                }

                # Lock today's rows of these students so a morning and an
                # afternoon save cannot overwrite each other.
                existing_by_student = {
                    row.student_id: row
                    for row in StudentAttendance.objects.select_for_update().filter(
                        school=school,
                        student_id__in=student_ids,
                        attendance_date=attendance_date,
                    )
                }

                for item in validated_students:
                    student_id = item["student_id"]
                    attendance_status = item["status"]
                    remarks = item["remarks"]

                    leave_day = leave_by_student.get(student_id)

                    # Approved full-day leave takes precedence
                    if leave_day and leave_day.duration == LeaveDay.Duration.FULL_DAY:
                        attendance_status = StudentAttendance.AttendanceStatus.LEAVE

                    attendance = existing_by_student.get(student_id)
                    created = attendance is None

                    if created:
                        attendance = StudentAttendance(
                            school=school,
                            student_id=student_id,
                            attendance_date=attendance_date,
                        )

                    attendance.branch = staff.branch
                    attendance.grade = grade
                    attendance.section = section
                    attendance.marked_by = staff

                    # The second session sends no remarks -> keep the first one's
                    if remarks is not None or created or not session:
                        attendance.remarks = remarks

                    apply_attendance(attendance, attendance_status, session)
                    attendance.save()

                    final_statuses.append(attendance.status)

                    if created:
                        created_count += 1
                    else:
                        updated_count += 1

        except Exception:
            application_logger.exception(
                "bulk_student_attendance_failed",
                school_id=str(school.id),
                grade_id=str(grade.id),
                section_id=str(section.id),
                attendance_date=str(attendance_date),
                session=session,
            )
            return CustomResponse.errorResponse(description="Failed to save student attendance.")

        attendance_summary = {
            status: final_statuses.count(status)
            for status in StudentAttendance.AttendanceStatus.values
        }

        application_logger.info(
            "bulk_student_attendance_marked",
            school_id=str(school.id),
            staff_id=str(staff.id),
            grade_id=str(grade.id),
            section_id=str(section.id),
            attendance_date=str(attendance_date),
            session=session,
            total_students=len(validated_students),
            created_attendance_count=created_count,
            updated_attendance_count=updated_count,
        )

        return CustomResponse.successResponse(
            description="Student attendance saved successfully.",
            data={
                "grade_id": str(grade.id),
                "section_id": str(section.id),
                "attendance_date": str(attendance_date),
                "session": session,
                "marked_by": {"id": str(staff.id), "name": staff.name},
                "total_students": len(validated_students),
                "created_attendance_count": created_count,
                "updated_attendance_count": updated_count,
                "attendance_summary": attendance_summary,   # day status after this save
            },
        )


class StudentAttendanceListAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_attendance.view"

    def get(self, request):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        attendance = StudentAttendance.objects.filter(
            school=school,
        ).select_related(
            "student",
            "grade",
            "section",
            "branch",
            "marked_by",
        ).order_by(
            "-attendance_date",
            "student__name",
        )

        # Query parameters
        attendance_date = request.query_params.get("attendance_date")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")
        student_id = request.query_params.get("student_id")
        admission_number = request.query_params.get("admission_number")
        grade_id = request.query_params.get("grade_id")
        section_id = request.query_params.get("section_id")
        branch_id = request.query_params.get("branch_id")
        status = request.query_params.get("status")
        search = request.query_params.get("search")

        # Filter exact attendance date
        if attendance_date:
            parsed_date = parse_date(attendance_date)

            if parsed_date is None:
                return CustomResponse.errorResponse(
                    description="Invalid attendance_date. Use YYYY-MM-DD."
                )

            attendance = attendance.filter(
                attendance_date=parsed_date
            )

        # Filter start date
        parsed_start_date = None
        parsed_end_date = None

        if start_date:
            parsed_start_date = parse_date(start_date)

            if parsed_start_date is None:
                return CustomResponse.errorResponse(
                    description="Invalid start_date. Use YYYY-MM-DD."
                )

            attendance = attendance.filter(
                attendance_date__gte=parsed_start_date
            )

        # Filter end date
        if end_date:
            parsed_end_date = parse_date(end_date)

            if parsed_end_date is None:
                return CustomResponse.errorResponse(
                    description="Invalid end_date. Use YYYY-MM-DD."
                )

            attendance = attendance.filter(
                attendance_date__lte=parsed_end_date
            )

        if (
            parsed_start_date
            and parsed_end_date
            and parsed_start_date > parsed_end_date
        ):
            return CustomResponse.errorResponse(
                description="start_date cannot be after end_date."
            )

        # Filter by student ID
        if student_id:
            try:
                student_uuid = uuid.UUID(str(student_id))
            except (ValueError, TypeError, AttributeError):
                return CustomResponse.errorResponse(
                    description="Invalid student ID."
                )

            attendance = attendance.filter(
                student_id=student_uuid
            )

        # Filter by admission number
        if admission_number:
            attendance = attendance.filter(
                student__admission_number__iexact=admission_number.strip()
            )

        # Filter by grade
        if grade_id:
            try:
                grade_uuid = uuid.UUID(str(grade_id))
            except (ValueError, TypeError, AttributeError):
                return CustomResponse.errorResponse(
                    description="Invalid grade ID."
                )

            attendance = attendance.filter(
                grade_id=grade_uuid
            )

        # Filter by section
        if section_id:
            try:
                section_uuid = uuid.UUID(str(section_id))
            except (ValueError, TypeError, AttributeError):
                return CustomResponse.errorResponse(
                    description="Invalid section ID."
                )

            attendance = attendance.filter(
                section_id=section_uuid
            )

        # Filter by branch
        if branch_id:
            try:
                branch_uuid = uuid.UUID(str(branch_id))
            except (ValueError, TypeError, AttributeError):
                return CustomResponse.errorResponse(
                    description="Invalid branch ID."
                )

            attendance = attendance.filter(
                branch_id=branch_uuid
            )

        # Filter by attendance status
        if status:
            if status not in StudentAttendance.AttendanceStatus.values:
                return CustomResponse.errorResponse(
                    description="Invalid attendance status."
                )

            attendance = attendance.filter(
                status=status
            )

        # Search by student name or admission number
        if search:
            attendance = attendance.filter(
                Q(student__name__icontains=search)
                | Q(student__admission_number__icontains=search)
            )

        # Get total before pagination
        total = attendance.count()

        # Pagination
        paginator = CustomPageNumberPagination()
        page = paginator.paginate_queryset(
            attendance,
            request,
        )

        page_records = list(page)

        # Fetch approved leave days for students and dates
        approved_leave_days = []

        if page_records:
            page_student_ids = {
                item.student_id for item in page_records
            }

            page_dates = {
                item.attendance_date for item in page_records
            }

            approved_leave_days = LeaveDay.objects.filter(
                leave__school=school,
                leave__applicant_type=Leave.ApplicantType.STUDENT,
                leave__status=Leave.LeaveStatus.APPROVED,
                leave__student_id__in=page_student_ids,
                leave_date__in=page_dates,
            ).select_related(
                "leave"
            )

        # Map approved leave by student and date
        leave_days_by_student_date = {
            (
                leave_day.leave.student_id,
                leave_day.leave_date,
            ): leave_day
            for leave_day in approved_leave_days
        }

        # Build response
        data = []

        for item in page_records:
            leave_day = leave_days_by_student_date.get(
                (
                    item.student_id,
                    item.attendance_date,
                )
            )

            data.append({
                "id": str(item.id),

                "student": {
                    "id": str(item.student_id),
                    "admission_number": item.student.admission_number,
                    "name": item.student.name,
                },

                "grade": {
                    "id": str(item.grade_id),
                    "name": str(item.grade),
                },

                "section": {
                    "id": str(item.section_id),
                    "name": str(item.section),
                },

                "branch": {
                    "id": str(item.branch_id),
                    "name": str(item.branch),
                } if item.branch_id else None,

                "attendance_date": str(item.attendance_date),
                "status": item.status,
                "remarks": item.remarks,

                "approved_leave": leave_day is not None,

                "leave_duration": (
                    leave_day.duration
                    if leave_day
                    else None
                ),

                "marked_by": {
                    "id": str(item.marked_by_id),
                    "name": item.marked_by.name,
                } if item.marked_by_id else None,
            })

        application_logger.info(
            "student_attendance_list_fetched",
            school_id=str(school.id),
            requested_by=str(request.user.id),
            total=total,
        )

        return CustomResponse.successResponse(
            data=data,
            total=total,
            description="Student attendance fetched successfully.",
        )

class UpdateStudentAttendanceAPIView(APIView):
    """
    PUT student-attendance/<attendance_id>
      { "status": "...", "remarks": "..." }                     full day (as before)
      { "morning_status": "...", "afternoon_status": "..." }     one or both halves
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_attendance.update"

    ALLOWED_FIELDS = {"status", "remarks", "morning_status", "afternoon_status"}

    def put(self, request, attendance_id):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        try:
            attendance_uuid = uuid.UUID(str(attendance_id))
        except (ValueError, TypeError, AttributeError):
            return CustomResponse.errorResponse(description="Invalid attendance ID.")

        staff = Staff.objects.filter(
            user=request.user,
            school=school,
            status=Staff.Status.ACTIVE,
        ).first()

        if staff is None:
            return CustomResponse.errorResponse(
                description="Active staff record not found for this user."
            )

        if not request.data:
            return CustomResponse.errorResponse(
                description="At least one field is required to update."
            )

        invalid_fields = set(request.data.keys()) - self.ALLOWED_FIELDS

        if invalid_fields:
            return CustomResponse.errorResponse(
                description=f"Fields cannot be updated: {', '.join(sorted(invalid_fields))}."
            )

        sent_halves = [
            (session, field) for session, field in SESSION_FIELD.items()
            if field in request.data
        ]

        if "status" in request.data and sent_halves:
            return CustomResponse.errorResponse(
                description="Send either status or morning_status / afternoon_status, not both."
            )

        if (
            "status" in request.data
            and request.data.get("status") not in StudentAttendance.AttendanceStatus.values
        ):
            return CustomResponse.errorResponse(description="Invalid attendance status.")

        for _, field in sent_halves:
            if request.data.get(field) not in SESSION_STATUSES:
                return CustomResponse.errorResponse(
                    description=f"Invalid {field}. Use {', '.join(sorted(SESSION_STATUSES))}."
                )

        try:
            with transaction.atomic():

                attendance = (
                    StudentAttendance.objects
                    .select_for_update()
                    .filter(id=attendance_uuid, school=school)
                    .first()
                )

                if attendance is None:
                    return CustomResponse.errorResponse(description="Student attendance not found.")

                if "status" in request.data:
                    apply_attendance(attendance, request.data.get("status"))

                for session, field in sent_halves:
                    apply_attendance(attendance, request.data.get(field), session)

                # Approved full-day leave can't be changed away from LEAVE
                full_day_leave = LeaveDay.objects.filter(
                    leave__school=school,
                    leave__student_id=attendance.student_id,
                    leave__applicant_type=Leave.ApplicantType.STUDENT,
                    leave__status=Leave.LeaveStatus.APPROVED,
                    leave_date=attendance.attendance_date,
                    duration=LeaveDay.Duration.FULL_DAY,
                ).exists()

                if full_day_leave and attendance.status != StudentAttendance.AttendanceStatus.LEAVE:
                    return CustomResponse.errorResponse(
                        description=(
                            "Attendance cannot be changed because "
                            "the student has approved full-day leave."
                        )
                    )

                if "remarks" in request.data:
                    attendance.remarks = request.data.get("remarks")

                attendance.marked_by = staff

                attendance.save(
                    update_fields=[
                        "status",
                        "morning_status",
                        "afternoon_status",
                        "remarks",
                        "marked_by",
                        "updated_at",
                        "updated_by",
                    ]
                )

        except Exception:
            application_logger.exception(
                "student_attendance_update_failed",
                school_id=str(school.id),
                attendance_id=str(attendance_uuid),
                updated_by=str(request.user.id),
            )
            return CustomResponse.errorResponse(description="Failed to update student attendance.")

        application_logger.info(
            "student_attendance_updated",
            school_id=str(school.id),
            attendance_id=str(attendance.id),
            student_id=str(attendance.student_id),
            status=attendance.status,
            morning_status=attendance.morning_status,
            afternoon_status=attendance.afternoon_status,
            updated_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            description="Student attendance updated successfully.",
            data={
                "id": str(attendance.id),
                "student_id": str(attendance.student_id),
                "student_name": attendance.student.name,
                "grade_id": str(attendance.grade_id),
                "section_id": str(attendance.section_id),
                "attendance_date": str(attendance.attendance_date),
                "status": attendance.status,
                "morning_status": attendance.morning_status,
                "afternoon_status": attendance.afternoon_status,
                "remarks": attendance.remarks,
                "marked_by": {"id": str(staff.id), "name": staff.name},
            },
        )



class BulkMarkStaffAttendanceAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff_attendance.create"

    def post(self, request):
        school = request.school

        attendance_date = request.data.get("attendance_date")
        staff_attendance = request.data.get("staff_attendance")
        session = request.data.get("session") or None

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        if session and session not in SESSION_FIELD:
            return CustomResponse.errorResponse(
                description="Invalid session. Use MORNING or AFTERNOON."
            )

        marked_by = Staff.objects.filter(
            user=request.user,
            school=school,
            status=Staff.Status.ACTIVE,
        ).first()

        if marked_by is None:
            return CustomResponse.errorResponse(
                description="Active staff record not found for this user."
            )

        if not attendance_date:
            return CustomResponse.errorResponse(description="Attendance date is required.")

        attendance_date = parse_date(str(attendance_date))

        if attendance_date is None:
            return CustomResponse.errorResponse(
                description="Invalid attendance date. Use YYYY-MM-DD."
            )

        if attendance_date > timezone.now().astimezone(SCHOOL_TIME_ZONE).date():
            return CustomResponse.errorResponse(
                description="Attendance date cannot be in the future."
            )

        if not isinstance(staff_attendance, list) or not staff_attendance:
            return CustomResponse.errorResponse(
                description="Staff attendance must be a non-empty list."
            )

        allowed_statuses = (
            SESSION_STATUSES if session else set(StaffAttendance.AttendanceStatus.values)
        )

        validated_records = []
        seen_staff_ids = set()

        for index, item in enumerate(staff_attendance):
            if not isinstance(item, dict):
                return CustomResponse.errorResponse(
                    description=f"Invalid staff data at index {index}."
                )

            staff_id = item.get("staff_id")
            status = item.get("status")

            if not staff_id:
                return CustomResponse.errorResponse(
                    description=f"Staff ID is required at index {index}."
                )

            if status not in allowed_statuses:
                return CustomResponse.errorResponse(
                    description=(
                        f"Invalid attendance status at index {index}. "
                        f"Use {', '.join(sorted(allowed_statuses))}."
                    )
                )

            try:
                staff_uuid = uuid.UUID(str(staff_id))
            except (ValueError, TypeError, AttributeError):
                return CustomResponse.errorResponse(
                    description=f"Invalid staff ID at index {index}."
                )

            if staff_uuid in seen_staff_ids:
                return CustomResponse.errorResponse(
                    description=f"Duplicate staff ID: {staff_id}."
                )

            seen_staff_ids.add(staff_uuid)

            check_in = item.get("check_in")
            check_out = item.get("check_out")

            if check_in:
                check_in = parse_time(str(check_in))
                if check_in is None:
                    return CustomResponse.errorResponse(
                        description=f"Invalid check-in time at index {index}."
                    )

            if check_out:
                check_out = parse_time(str(check_out))
                if check_out is None:
                    return CustomResponse.errorResponse(
                        description=f"Invalid check-out time at index {index}."
                    )

            validated_records.append({
                "staff_id": staff_uuid,
                "status": status,
                "check_in": check_in or None,
                "check_out": check_out or None,
                "remarks": item.get("remarks"),
            })

        staff_ids = [item["staff_id"] for item in validated_records]

        staff_by_id = {
            member.id: member
            for member in Staff.objects.filter(id__in=staff_ids, school=school)
        }

        if len(staff_by_id) != len(staff_ids):
            return CustomResponse.errorResponse(
                description="One or more staff members were not found in this school."
            )

        attendance_summary = {status: 0 for status in StaffAttendance.AttendanceStatus.values}
        created_count = 0
        updated_count = 0

        try:
            with transaction.atomic():

                leave_by_staff = {
                    leave_day.leave.staff_id: leave_day
                    for leave_day in LeaveDay.objects.filter(
                        leave__school=school,
                        leave__applicant_type=Leave.ApplicantType.STAFF,
                        leave__staff_id__in=staff_ids,
                        leave__status=Leave.LeaveStatus.APPROVED,
                        leave_date=attendance_date,
                    ).select_related("leave")
                }

                existing_by_staff = {
                    row.staff_id: row
                    for row in StaffAttendance.objects.select_for_update().filter(
                        school=school,
                        staff_id__in=staff_ids,
                        attendance_date=attendance_date,
                    )
                }

                for item in validated_records:
                    member = staff_by_id[item["staff_id"]]
                    leave_day = leave_by_staff.get(member.id)

                    full_day_leave = (
                        leave_day is not None
                        and leave_day.duration == LeaveDay.Duration.FULL_DAY
                    )
                    half_day_leave = (
                        leave_day is not None
                        and leave_day.duration == LeaveDay.Duration.HALF_DAY
                    )

                    attendance = existing_by_staff.get(member.id)
                    created = attendance is None

                    if created:
                        attendance = StaffAttendance(
                            school=school,
                            staff=member,
                            attendance_date=attendance_date,
                        )

                    attendance.branch = member.branch
                    attendance.marked_by = marked_by

                    if item["remarks"] is not None or created or not session:
                        attendance.remarks = item["remarks"]

                    # A second session call must not wipe the first one's times
                    if item["check_in"] or not session:
                        attendance.check_in = item["check_in"]
                    if item["check_out"] or not session:
                        attendance.check_out = item["check_out"]

                    if full_day_leave:
                        # Approved full-day leave takes precedence
                        apply_attendance(attendance, StaffAttendance.AttendanceStatus.LEAVE)
                        attendance.check_in = None
                        attendance.check_out = None
                    else:
                        apply_attendance(attendance, item["status"], session)

                        if half_day_leave:
                            # Same rule as before: approved half-day leave -> HALF_DAY
                            attendance.status = StaffAttendance.AttendanceStatus.HALF_DAY

                    if (
                        attendance.check_in
                        and attendance.check_out
                        and attendance.check_out <= attendance.check_in
                    ):
                        raise ValueError(
                            f"Check-out must be after check-in for {member.name}."
                        )

                    attendance.save()

                    if created:
                        created_count += 1
                    else:
                        updated_count += 1

                    attendance_summary[attendance.status] += 1

        except ValueError as exc:
            return CustomResponse.errorResponse(description=str(exc))

        except Exception:
            application_logger.exception(
                "bulk_staff_attendance_failed",
                school_id=str(school.id),
                attendance_date=str(attendance_date),
                session=session,
            )
            return CustomResponse.errorResponse(description="Failed to save staff attendance.")

        application_logger.info(
            "bulk_staff_attendance_marked",
            school_id=str(school.id),
            marked_by=str(marked_by.id),
            attendance_date=str(attendance_date),
            session=session,
            total_staff=len(validated_records),
            created_count=created_count,
            updated_count=updated_count,
        )

        return CustomResponse.successResponse(
            description="Staff attendance saved successfully.",
            data={
                "attendance_date": str(attendance_date),
                "session": session,
                "total_staff": len(validated_records),
                "created_count": created_count,
                "updated_count": updated_count,
                "marked_by": {"id": str(marked_by.id), "name": marked_by.name},
                "attendance_summary": attendance_summary,
            },
        )


SCHOOL_TIME_ZONE = ZoneInfo("Asia/Kolkata")


# =====================================================================
#  STAFF - MARK MY ATTENDANCE
#  The logged-in staff member is marked PRESENT for today.
#  First call = check-in, second call = check-out.
# =====================================================================
class MarkMyStaffAttendanceAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):

        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        staff = Staff.objects.filter(
            user=request.user,
            school=school,
            status=Staff.Status.ACTIVE,
        ).first()

        if staff is None:
            return CustomResponse.errorResponse(
                description="Active staff record not found.",
            )

        now = timezone.now().astimezone(SCHOOL_TIME_ZONE)
        today = now.date()
        current_time = now.time().replace(microsecond=0, tzinfo=None)

        try:
            with transaction.atomic():

                attendance = StaffAttendance.objects.select_for_update().filter(
                    school=school,
                    staff=staff,
                    attendance_date=today,
                ).first()

                # -----------------------------------------
                # Check-in
                # -----------------------------------------
                if attendance is None:
                    attendance = StaffAttendance.objects.create(
                        school=school,
                        branch_id=staff.branch_id,
                        staff=staff,
                        attendance_date=today,
                        status=StaffAttendance.AttendanceStatus.PRESENT,
                        check_in=current_time,
                        marked_by=staff,
                    )

                    action = "CHECK_IN"

                elif attendance.status == StaffAttendance.AttendanceStatus.LEAVE:
                    return CustomResponse.errorResponse(
                        description="You are on leave today."
                    )

                # Admin created the row without a check-in time
                elif attendance.check_in is None:
                    attendance.status = StaffAttendance.AttendanceStatus.PRESENT
                    attendance.check_in = current_time
                    attendance.marked_by = staff
                    attendance.save()

                    action = "CHECK_IN"

                # -----------------------------------------
                # Check-out
                # -----------------------------------------
                elif attendance.check_out is None:
                    attendance.check_out = current_time
                    attendance.save()

                    action = "CHECK_OUT"

                else:
                    return CustomResponse.errorResponse(
                        description="Attendance already marked for today."
                    )

        except IntegrityError:
            return CustomResponse.errorResponse(
                description="Attendance already marked for today."
            )

        except Exception:
            application_logger.exception(
                "staff_self_attendance_failed",
                school_id=str(school.id),
                staff_id=str(staff.id),
                requested_by=str(request.user.id),
            )

            return CustomResponse.errorResponse(
                description="Unable to mark attendance.",
            )

        application_logger.info(
            "staff_self_attendance_marked",
            school_id=str(school.id),
            staff_id=str(staff.id),
            action=action,
            requested_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            data={
                "id": str(attendance.id),
                "action": action,
                "attendance_date": attendance.attendance_date,
                "status": attendance.status,
                "check_in": attendance.check_in.strftime("%H:%M:%S") if attendance.check_in else None,
                "check_out": attendance.check_out.strftime("%H:%M:%S") if attendance.check_out else None,
            },
            description=(
                "Checked in successfully."
                if action == "CHECK_IN"
                else "Checked out successfully."
            ),
        )


class StaffAttendanceListAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff_attendance.view"

    def get(self, request):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        attendance = StaffAttendance.objects.filter(
            school=school,
        ).select_related(
            "staff",
            "branch",
            "marked_by",
        ).order_by(
            "-attendance_date",
            "staff__name",
        )

        attendance_date = request.query_params.get("attendance_date")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")
        staff_id = request.query_params.get("staff_id")
        branch_id = request.query_params.get("branch_id")
        status = request.query_params.get("status")
        search = request.query_params.get("search")
        staff_type = request.query_params.get("staff_type")

        # Exact attendance date
        if attendance_date:
            parsed_date = parse_date(attendance_date)

            if parsed_date is None:
                return CustomResponse.errorResponse(
                    description="Invalid attendance_date. Use YYYY-MM-DD."
                )

            attendance = attendance.filter(
                attendance_date=parsed_date
            )

        # Date range
        parsed_start_date = None
        parsed_end_date = None

        if start_date:
            parsed_start_date = parse_date(start_date)

            if parsed_start_date is None:
                return CustomResponse.errorResponse(
                    description="Invalid start_date. Use YYYY-MM-DD."
                )

            attendance = attendance.filter(
                attendance_date__gte=parsed_start_date
            )

        if end_date:
            parsed_end_date = parse_date(end_date)

            if parsed_end_date is None:
                return CustomResponse.errorResponse(
                    description="Invalid end_date. Use YYYY-MM-DD."
                )

            attendance = attendance.filter(
                attendance_date__lte=parsed_end_date
            )

        if (
            parsed_start_date
            and parsed_end_date
            and parsed_start_date > parsed_end_date
        ):
            return CustomResponse.errorResponse(
                description="start_date cannot be after end_date."
            )

        # Filter by staff
        if staff_id:
            try:
                staff_uuid = uuid.UUID(str(staff_id))
            except (ValueError, TypeError, AttributeError):
                return CustomResponse.errorResponse(
                    description="Invalid staff ID."
                )

            attendance = attendance.filter(
                staff_id=staff_uuid
            )

        # Filter by branch
        if branch_id:
            try:
                branch_uuid = uuid.UUID(str(branch_id))
            except (ValueError, TypeError, AttributeError):
                return CustomResponse.errorResponse(
                    description="Invalid branch ID."
                )

            attendance = attendance.filter(
                branch_id=branch_uuid
            )

        if staff_type:
            if staff_type not in Staff.StaffType.values:
                return CustomResponse.errorResponse(
                    description="Invalid staff type."
                )

            attendance = attendance.filter(
                staff__staff_type=staff_type
            )

        # Filter by attendance status
        if status:
            if status not in StaffAttendance.AttendanceStatus.values:
                return CustomResponse.errorResponse(
                    description="Invalid attendance status."
                )

            attendance = attendance.filter(
                status=status
            )

        # Search by staff name
        if search:
            attendance = attendance.filter(
                staff__name__icontains=search.strip()
            )

        # Total before pagination
        total = attendance.count()

        # Pagination
        paginator = CustomPageNumberPagination()
        page = paginator.paginate_queryset(
            attendance,
            request,
        )

        page_records = list(page)

        # Fetch approved leave days for the staff and dates
        # represented on the current page.
        leave_days_by_staff_date = {}

        if page_records:
            page_staff_ids = {
                item.staff_id for item in page_records
            }

            page_dates = {
                item.attendance_date for item in page_records
            }

            approved_leave_days = LeaveDay.objects.filter(
                leave__school=school,
                leave__applicant_type=Leave.ApplicantType.STAFF,
                leave__status=Leave.LeaveStatus.APPROVED,
                leave__staff_id__in=page_staff_ids,
                leave_date__in=page_dates,
            ).select_related(
                "leave"
            )

            leave_days_by_staff_date = {
                (
                    leave_day.leave.staff_id,
                    leave_day.leave_date,
                ): leave_day
                for leave_day in approved_leave_days
            }

        # Response data
        data = []

        for item in page_records:
            leave_day = leave_days_by_staff_date.get(
                (
                    item.staff_id,
                    item.attendance_date,
                )
            )

            data.append({
                "id": str(item.id),

                "staff": {
                    "id": str(item.staff_id),
                    "name": item.staff.name,
                    "employee_id": item.staff.employee_id,
                    "staff_type": item.staff.staff_type,
                },

                "branch": {
                    "id": str(item.branch_id),
                    "name": str(item.branch),
                } if item.branch_id else None,

                "attendance_date": str(item.attendance_date),
                "status": item.status,

                "check_in": (
                    item.check_in.isoformat()
                    if item.check_in else None
                ),

                "check_out": (
                    item.check_out.isoformat()
                    if item.check_out else None
                ),

                "remarks": item.remarks,

                "approved_leave": leave_day is not None,

                "leave_duration": (
                    leave_day.duration
                    if leave_day else None
                ),

                "marked_by": {
                    "id": str(item.marked_by_id),
                    "name": item.marked_by.name,
                } if item.marked_by_id else None,
            })

        application_logger.info(
            "staff_attendance_list_fetched",
            school_id=str(school.id),
            requested_by=str(request.user.id),
            total=total,
        )

        return CustomResponse.successResponse(
            data=data,
            total=total,
            description="Staff attendance fetched successfully.",
        )



class UpdateStaffAttendanceAPIView(APIView):
    """
    PUT staff-attendance/<attendance_id>
      status | morning_status / afternoon_status, check_in, check_out, remarks
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff_attendance.update"

    ALLOWED_FIELDS = {
        "status",
        "morning_status",
        "afternoon_status",
        "check_in",
        "check_out",
        "remarks",
    }

    def put(self, request, attendance_id):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        try:
            attendance_uuid = uuid.UUID(str(attendance_id))
        except (ValueError, TypeError, AttributeError):
            return CustomResponse.errorResponse(description="Invalid attendance ID.")

        marked_by = Staff.objects.filter(
            user=request.user,
            school=school,
            status=Staff.Status.ACTIVE,
        ).first()

        if marked_by is None:
            return CustomResponse.errorResponse(
                description="Active staff record not found for this user."
            )

        if not request.data:
            return CustomResponse.errorResponse(description="Provide at least one field to update.")

        invalid_fields = set(request.data.keys()) - self.ALLOWED_FIELDS

        if invalid_fields:
            return CustomResponse.errorResponse(
                description=f"Invalid fields: {', '.join(sorted(invalid_fields))}."
            )

        sent_halves = [
            (session, field) for session, field in SESSION_FIELD.items()
            if field in request.data
        ]

        if "status" in request.data and sent_halves:
            return CustomResponse.errorResponse(
                description="Send either status or morning_status / afternoon_status, not both."
            )

        if (
            "status" in request.data
            and request.data.get("status") not in StaffAttendance.AttendanceStatus.values
        ):
            return CustomResponse.errorResponse(description="Invalid attendance status.")

        for _, field in sent_halves:
            if request.data.get(field) not in SESSION_STATUSES:
                return CustomResponse.errorResponse(
                    description=f"Invalid {field}. Use {', '.join(sorted(SESSION_STATUSES))}."
                )

        # Parse times before opening the transaction
        parsed_times = {}
        for field in ("check_in", "check_out"):
            if field not in request.data:
                continue
            value = request.data.get(field)
            if value in (None, ""):
                parsed_times[field] = None
                continue
            parsed = parse_time(str(value))
            if parsed is None:
                return CustomResponse.errorResponse(description=f"Invalid {field} time. Use HH:MM.")
            parsed_times[field] = parsed

        try:
            with transaction.atomic():

                attendance = (
                    StaffAttendance.objects
                    .select_for_update()
                    .filter(id=attendance_uuid, school=school)
                    .first()
                )

                if attendance is None:
                    return CustomResponse.errorResponse(description="Staff attendance not found.")

                approved_leave_day = LeaveDay.objects.filter(
                    leave__school=school,
                    leave__staff_id=attendance.staff_id,
                    leave__applicant_type=Leave.ApplicantType.STAFF,
                    leave__status=Leave.LeaveStatus.APPROVED,
                    leave_date=attendance.attendance_date,
                ).first()

                full_day_leave = (
                    approved_leave_day is not None
                    and approved_leave_day.duration == LeaveDay.Duration.FULL_DAY
                )
                half_day_leave = (
                    approved_leave_day is not None
                    and approved_leave_day.duration == LeaveDay.Duration.HALF_DAY
                )

                requested_status = request.data.get("status")

                # Same leave guards as before
                if (
                    full_day_leave
                    and "status" in request.data
                    and requested_status != StaffAttendance.AttendanceStatus.LEAVE
                ):
                    return CustomResponse.errorResponse(
                        description=(
                            "Attendance cannot be changed because "
                            "the staff member has approved full-day leave."
                        )
                    )

                if (
                    half_day_leave
                    and "status" in request.data
                    and requested_status != StaffAttendance.AttendanceStatus.HALF_DAY
                ):
                    return CustomResponse.errorResponse(
                        description=(
                            "Attendance cannot be changed because "
                            "the staff member has approved half-day leave."
                        )
                    )

                if "status" in request.data:
                    apply_attendance(attendance, requested_status)

                for session, field in sent_halves:
                    apply_attendance(attendance, request.data.get(field), session)

                # Leave rules always win on the day status
                if full_day_leave:
                    apply_attendance(attendance, StaffAttendance.AttendanceStatus.LEAVE)
                    attendance.check_in = None
                    attendance.check_out = None
                elif half_day_leave:
                    attendance.status = StaffAttendance.AttendanceStatus.HALF_DAY

                if not full_day_leave:
                    for field, value in parsed_times.items():
                        setattr(attendance, field, value)

                if (
                    attendance.check_in
                    and attendance.check_out
                    and attendance.check_out <= attendance.check_in
                ):
                    return CustomResponse.errorResponse(
                        description="Check-out time must be after check-in time."
                    )

                if "remarks" in request.data:
                    attendance.remarks = request.data.get("remarks")

                attendance.marked_by = marked_by
                attendance.save()

        except Exception:
            application_logger.exception(
                "staff_attendance_update_failed",
                school_id=str(school.id),
                attendance_id=str(attendance_uuid),
                updated_by=str(marked_by.id),
            )
            return CustomResponse.errorResponse(description="Failed to update staff attendance.")

        application_logger.info(
            "staff_attendance_updated",
            school_id=str(school.id),
            attendance_id=str(attendance.id),
            staff_id=str(attendance.staff_id),
            status=attendance.status,
            morning_status=attendance.morning_status,
            afternoon_status=attendance.afternoon_status,
            updated_by=str(marked_by.id),
        )

        return CustomResponse.successResponse(
            description="Staff attendance updated successfully.",
            data={
                "id": str(attendance.id),
                "staff_id": str(attendance.staff_id),
                "staff_name": attendance.staff.name,
                "attendance_date": str(attendance.attendance_date),
                "status": attendance.status,
                "morning_status": attendance.morning_status,
                "afternoon_status": attendance.afternoon_status,
                "check_in": attendance.check_in.isoformat() if attendance.check_in else None,
                "check_out": attendance.check_out.isoformat() if attendance.check_out else None,
                "remarks": attendance.remarks,
                "marked_by": {"id": str(marked_by.id), "name": marked_by.name},
            },
        )


class StaffAttendanceSummaryAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff_attendance.view"

    def get(self, request):
        try:
            school = request.school

            attendance_date = request.GET.get("attendance_date")
            start_date = request.GET.get("start_date")
            end_date = request.GET.get("end_date")

            branch_id = request.GET.get("branch_id")
            staff_id = request.GET.get("staff_id")

            recent_limit = request.GET.get(
                "recent_limit",
                10,
            )

            # =========================================================
            # VALIDATE RECENT LIMIT
            # =========================================================

            try:
                recent_limit = int(recent_limit)

            except (TypeError, ValueError):
                return CustomResponse.errorResponse(
                    "recent_limit must be a valid number."
                )

            if recent_limit < 1 or recent_limit > 50:
                return CustomResponse.errorResponse(
                    "recent_limit must be between 1 and 50."
                )

            # =========================================================
            # VALIDATE DATES
            # =========================================================

            parsed_attendance_date = None
            parsed_start_date = None
            parsed_end_date = None

            if attendance_date:
                parsed_attendance_date = parse_date(
                    attendance_date
                )

                if not parsed_attendance_date:
                    return CustomResponse.errorResponse(
                        "Invalid attendance_date. Use YYYY-MM-DD."
                    )

            if start_date:
                parsed_start_date = parse_date(
                    start_date
                )

                if not parsed_start_date:
                    return CustomResponse.errorResponse(
                        "Invalid start_date. Use YYYY-MM-DD."
                    )

            if end_date:
                parsed_end_date = parse_date(
                    end_date
                )

                if not parsed_end_date:
                    return CustomResponse.errorResponse(
                        "Invalid end_date. Use YYYY-MM-DD."
                    )

            if (
                parsed_start_date
                and parsed_end_date
                and parsed_start_date > parsed_end_date
            ):
                return CustomResponse.errorResponse(
                    "start_date cannot be greater than end_date."
                )

            # =========================================================
            # TODAY
            # =========================================================

            today = timezone.localdate()

            # =========================================================
            # REPORT RANGE
            #
            # This range is ONLY used for:
            # - exceptions
            # - approved leaves
            #
            # It does NOT affect dashboard cards/monthly trend.
            # =========================================================

            if parsed_attendance_date:

                report_start_date = parsed_attendance_date
                report_end_date = parsed_attendance_date

            elif parsed_start_date or parsed_end_date:

                report_start_date = (
                    parsed_start_date
                    or parsed_end_date
                )

                report_end_date = (
                    parsed_end_date
                    or parsed_start_date
                )

            else:

                report_start_date = today
                report_end_date = today

            # =========================================================
            # STAFF QUERYSET
            # =========================================================

            staff_queryset = Staff.objects.filter(
                school=school,
                status=Staff.Status.ACTIVE,
            )

            if branch_id:
                staff_queryset = staff_queryset.filter(
                    branch_id=branch_id
                )

            if staff_id:
                staff_queryset = staff_queryset.filter(
                    id=staff_id
                )

            staff_queryset = staff_queryset.select_related(
                "branch"
            )

            # =========================================================
            # VALIDATE STAFF / BRANCH
            # =========================================================

            if branch_id and not staff_queryset.exists():
                return CustomResponse.errorResponse(
                    "No active staff found for the selected branch."
                )

            if staff_id and not staff_queryset.exists():
                return CustomResponse.errorResponse(
                    "Staff member not found."
                )

            total_active_staff = staff_queryset.count()

            # =========================================================
            # HELPER
            # =========================================================

            def attendance_units(status):

                if status in [
                    StaffAttendance.AttendanceStatus.PRESENT,
                    StaffAttendance.AttendanceStatus.LATE,
                ]:
                    return Decimal("1.0")

                if (
                    status
                    == StaffAttendance.AttendanceStatus.HALF_DAY
                ):
                    return Decimal("0.5")

                return Decimal("0.0")

            # =========================================================
            # =========================================================
            # REPORT DATA
            # =========================================================
            # =========================================================
            #
            # This data follows start_date/end_date filters.
            #
            # Used for:
            # - exceptions
            # - approved leaves
            # =========================================================

            attendance_queryset = StaffAttendance.objects.filter(
                school=school,
                attendance_date__range=[
                    report_start_date,
                    report_end_date,
                ],
                staff__status=Staff.Status.ACTIVE,
            )

            if branch_id:
                attendance_queryset = attendance_queryset.filter(
                    branch_id=branch_id
                )

            if staff_id:
                attendance_queryset = attendance_queryset.filter(
                    staff_id=staff_id
                )

            attendance_queryset = attendance_queryset.select_related(
                "staff",
                "staff__branch",
                "marked_by",
                "branch",
            )

            attendance_records = list(
                attendance_queryset
            )

            # =========================================================
            # REPORT APPROVED LEAVE DAYS
            # =========================================================

            approved_leave_days = LeaveDay.objects.filter(
                leave__school=school,
                leave__applicant_type=Leave.ApplicantType.STAFF,
                leave__status=Leave.LeaveStatus.APPROVED,
                leave_date__range=[
                    report_start_date,
                    report_end_date,
                ],
            ).select_related(
                "leave",
                "leave__staff",
                "leave__branch",
            )

            if branch_id:
                approved_leave_days = (
                    approved_leave_days.filter(
                        leave__branch_id=branch_id
                    )
                )

            if staff_id:
                approved_leave_days = (
                    approved_leave_days.filter(
                        leave__staff_id=staff_id
                    )
                )

            approved_leave_days = list(
                approved_leave_days
            )

            # =========================================================
            # REPORT LEAVE MAP
            # =========================================================

            leave_map = {}

            for leave_day in approved_leave_days:

                if not leave_day.leave.staff_id:
                    continue

                key = (
                    leave_day.leave.staff_id,
                    leave_day.leave_date,
                )

                if (
                    leave_day.duration
                    == LeaveDay.Duration.HALF_DAY
                ):
                    duration = Decimal("0.5")

                else:
                    duration = Decimal("1.0")

                leave_map[key] = duration

            # =========================================================
            # =========================================================
            # DASHBOARD / ACADEMIC YEAR
            # =========================================================
            # =========================================================
            #
            # IMPORTANT:
            #
            # This does NOT use:
            # - attendance_date
            # - start_date
            # - end_date
            #
            # Only:
            # - academic year
            # - branch_id
            # - staff_id
            #
            # affect the dashboard.
            # =========================================================

            academic_year = (
                AcademicYear.objects.filter(
                    school=school,
                    status=AcademicYear.Status.ACTIVE,
                    start_date__lte=today,
                    end_date__gte=today,
                )
                .order_by("-start_date")
                .first()
            )

            if not academic_year:
                return CustomResponse.errorResponse(
                    "No active academic year found for the school."
                )

            dashboard_start_date = (
                academic_year.start_date
            )

            dashboard_end_date = min(
                academic_year.end_date,
                today,
            )

            # =========================================================
            # DASHBOARD ATTENDANCE
            #
            # Independent of report date filters.
            # =========================================================

            dashboard_attendance_queryset = (
                StaffAttendance.objects.filter(
                    school=school,
                    attendance_date__range=[
                        dashboard_start_date,
                        dashboard_end_date,
                    ],
                    staff__status=Staff.Status.ACTIVE,
                )
            )

            if branch_id:
                dashboard_attendance_queryset = (
                    dashboard_attendance_queryset.filter(
                        branch_id=branch_id
                    )
                )

            if staff_id:
                dashboard_attendance_queryset = (
                    dashboard_attendance_queryset.filter(
                        staff_id=staff_id
                    )
                )

            dashboard_attendance_queryset = (
                dashboard_attendance_queryset.select_related(
                    "staff",
                    "staff__branch",
                    "marked_by",
                    "branch",
                )
            )

            dashboard_attendance_records = list(
                dashboard_attendance_queryset
            )

            # =========================================================
            # DASHBOARD APPROVED LEAVES
            #
            # Independent of report date filters.
            # =========================================================

            dashboard_leave_queryset = LeaveDay.objects.filter(
                leave__school=school,
                leave__applicant_type=Leave.ApplicantType.STAFF,
                leave__status=Leave.LeaveStatus.APPROVED,
                leave_date__range=[
                    dashboard_start_date,
                    dashboard_end_date,
                ],
            ).select_related(
                "leave",
                "leave__staff",
                "leave__branch",
            )

            if branch_id:
                dashboard_leave_queryset = (
                    dashboard_leave_queryset.filter(
                        leave__branch_id=branch_id
                    )
                )

            if staff_id:
                dashboard_leave_queryset = (
                    dashboard_leave_queryset.filter(
                        leave__staff_id=staff_id
                    )
                )

            dashboard_leave_days = list(
                dashboard_leave_queryset
            )

            # =========================================================
            # DASHBOARD LEAVE MAP
            # =========================================================

            dashboard_leave_map = {}

            for leave_day in dashboard_leave_days:

                if not leave_day.leave.staff_id:
                    continue

                key = (
                    leave_day.leave.staff_id,
                    leave_day.leave_date,
                )

                if (
                    leave_day.duration
                    == LeaveDay.Duration.HALF_DAY
                ):
                    duration = Decimal("0.5")

                else:
                    duration = Decimal("1.0")

                dashboard_leave_map[key] = duration

            # =========================================================
            # DASHBOARD OVERALL
            # =========================================================

            dashboard_present = 0
            dashboard_absent = 0
            dashboard_late = 0
            dashboard_half_day = 0
            dashboard_leave = 0

            dashboard_attended_units = Decimal("0.0")

            # ---------------------------------------------------------
            # Attendance records
            # ---------------------------------------------------------

            for attendance in dashboard_attendance_records:

                status = attendance.status

                if (
                    status
                    == StaffAttendance.AttendanceStatus.PRESENT
                ):
                    dashboard_present += 1
                    dashboard_attended_units += (
                        Decimal("1.0")
                    )

                elif (
                    status
                    == StaffAttendance.AttendanceStatus.ABSENT
                ):
                    dashboard_absent += 1

                elif (
                    status
                    == StaffAttendance.AttendanceStatus.LATE
                ):
                    dashboard_late += 1
                    dashboard_attended_units += (
                        Decimal("1.0")
                    )

                elif (
                    status
                    == StaffAttendance.AttendanceStatus.HALF_DAY
                ):
                    dashboard_half_day += 1
                    dashboard_attended_units += (
                        Decimal("0.5")
                    )

                elif (
                    status
                    == StaffAttendance.AttendanceStatus.LEAVE
                ):
                    dashboard_leave += 1

            # =========================================================
            # DASHBOARD LEAVE UNITS
            # =========================================================

            dashboard_leave_units = sum(
                dashboard_leave_map.values(),
                Decimal("0.0"),
            )

            # =========================================================
            # WORKING DAYS
            #
            # A working day is a date on which attendance exists
            # OR an approved leave exists.
            #
            # This matches the staff profile screen where:
            #
            # working_days =
            # present + absent + leave
            #
            # for a single staff member.
            # =========================================================

            dashboard_working_dates = set()

            for attendance in dashboard_attendance_records:

                dashboard_working_dates.add(
                    attendance.attendance_date
                )

            for key in dashboard_leave_map.keys():

                staff_pk, leave_date = key

                dashboard_working_dates.add(
                    leave_date
                )

            dashboard_working_days = len(
                dashboard_working_dates
            )

            # =========================================================
            # EXPECTED STAFF DAYS
            # =========================================================

            expected_staff_days = (
                total_active_staff
                * dashboard_working_days
            )

            # =========================================================
            # ELIGIBLE STAFF DAYS
            # =========================================================

            eligible_staff_days = (
                Decimal(str(expected_staff_days))
                - dashboard_leave_units
            )

            if eligible_staff_days < 0:
                eligible_staff_days = Decimal("0.0")

            # =========================================================
            # ATTENDANCE PERCENTAGE
            # =========================================================

            if eligible_staff_days:

                dashboard_percentage = (
                    dashboard_attended_units
                    / eligible_staff_days
                    * Decimal("100")
                )

            else:
                dashboard_percentage = Decimal("0.0")

            # =========================================================
            # DASHBOARD OVERALL RESPONSE
            # =========================================================

            overall = {
                "academic_year": {
                    "id": str(academic_year.id),
                    "name": academic_year.name,
                    "start_date": str(
                        academic_year.start_date
                    ),
                    "end_date": str(
                        academic_year.end_date
                    ),
                },

                "total_staff": total_active_staff,

                "working_days": (
                    dashboard_working_days
                ),

                "expected_staff_days": (
                    expected_staff_days
                ),

                "attendance_records": (
                    len(dashboard_attendance_records)
                ),

                "present": dashboard_present,

                "absent": dashboard_absent,

                "late": dashboard_late,

                "half_day": dashboard_half_day,

                "leave": dashboard_leave,

                "attended_units": float(
                    dashboard_attended_units
                ),

                "approved_leave_units": float(
                    dashboard_leave_units
                ),

                "eligible_staff_days": float(
                    eligible_staff_days
                ),

                "attendance_percentage": round(
                    float(dashboard_percentage),
                    2,
                ),
            }

            # =========================================================
            # =========================================================
            # STAFF TYPE SUMMARY
            # =========================================================
            # =========================================================
            #
            # Also uses academic-year dashboard data.
            # NOT affected by date filters.
            # =========================================================

            staff_type_summary = {}

            for staff in staff_queryset:

                staff_type = staff.staff_type

                if staff_type not in staff_type_summary:

                    staff_type_summary[staff_type] = {
                        "staff_type": staff_type,
                        "total_staff": 0,
                        "present": 0,
                        "absent": 0,
                        "late": 0,
                        "half_day": 0,
                        "leave": 0,
                        "attended_units": Decimal(
                            "0.0"
                        ),
                        "approved_leave_units": Decimal(
                            "0.0"
                        ),
                    }

                staff_type_summary[
                    staff_type
                ]["total_staff"] += 1

            # =========================================================
            # STAFF TYPE ATTENDANCE
            # =========================================================

            for attendance in dashboard_attendance_records:

                staff_type = (
                    attendance.staff.staff_type
                )

                if staff_type not in staff_type_summary:
                    continue

                summary = (
                    staff_type_summary[staff_type]
                )

                status = attendance.status

                if (
                    status
                    == StaffAttendance.AttendanceStatus.PRESENT
                ):
                    summary["present"] += 1
                    summary["attended_units"] += (
                        Decimal("1.0")
                    )

                elif (
                    status
                    == StaffAttendance.AttendanceStatus.ABSENT
                ):
                    summary["absent"] += 1

                elif (
                    status
                    == StaffAttendance.AttendanceStatus.LATE
                ):
                    summary["late"] += 1
                    summary["attended_units"] += (
                        Decimal("1.0")
                    )

                elif (
                    status
                    == StaffAttendance.AttendanceStatus.HALF_DAY
                ):
                    summary["half_day"] += 1
                    summary["attended_units"] += (
                        Decimal("0.5")
                    )

                elif (
                    status
                    == StaffAttendance.AttendanceStatus.LEAVE
                ):
                    summary["leave"] += 1

            # =========================================================
            # STAFF TYPE LEAVE
            # =========================================================

            for leave_day in dashboard_leave_days:

                staff = leave_day.leave.staff

                if not staff:
                    continue

                staff_type = staff.staff_type

                if staff_type not in staff_type_summary:
                    continue

                if (
                    leave_day.duration
                    == LeaveDay.Duration.HALF_DAY
                ):
                    duration = Decimal("0.5")

                else:
                    duration = Decimal("1.0")

                staff_type_summary[
                    staff_type
                ]["approved_leave_units"] += duration

            # =========================================================
            # BUILD STAFF TYPE RESPONSE
            # =========================================================

            staff_types = []

            for item in staff_type_summary.values():

                expected_days = (
                    item["total_staff"]
                    * dashboard_working_days
                )

                eligible_days = (
                    Decimal(str(expected_days))
                    - item["approved_leave_units"]
                )

                if eligible_days < 0:
                    eligible_days = Decimal("0.0")

                if eligible_days:

                    percentage = (
                        item["attended_units"]
                        / eligible_days
                        * Decimal("100")
                    )

                else:
                    percentage = Decimal("0.0")

                staff_types.append(
                    {
                        "staff_type": item[
                            "staff_type"
                        ],

                        "total_staff": item[
                            "total_staff"
                        ],

                        "working_days": (
                            dashboard_working_days
                        ),

                        "expected_staff_days": (
                            expected_days
                        ),

                        "present": item[
                            "present"
                        ],

                        "absent": item[
                            "absent"
                        ],

                        "late": item[
                            "late"
                        ],

                        "half_day": item[
                            "half_day"
                        ],

                        "leave": item[
                            "leave"
                        ],

                        "attended_units": float(
                            item[
                                "attended_units"
                            ]
                        ),

                        "approved_leave_units": float(
                            item[
                                "approved_leave_units"
                            ]
                        ),

                        "eligible_staff_days": float(
                            eligible_days
                        ),

                        "attendance_percentage": round(
                            float(percentage),
                            2,
                        ),
                    }
                )

            # =========================================================
            # =========================================================
            # MONTHLY TREND
            # =========================================================
            # =========================================================
            #
            # IMPORTANT:
            #
            # Always academic year.
            #
            # NEVER use:
            # - parsed_attendance_date
            # - parsed_start_date
            # - parsed_end_date
            #
            # here.
            # =========================================================

            trend_start_date = (
                dashboard_start_date
            )

            trend_end_date = (
                dashboard_end_date
            )

            # =========================================================
            # MONTHLY ATTENDANCE
            # =========================================================

            trend_attendance = (
                dashboard_attendance_records
            )

            trend_leave_map = (
                dashboard_leave_map
            )

            # =========================================================
            # BUILD MONTHS
            # =========================================================

            monthly_trend = []

            current_month = date(
                trend_start_date.year,
                trend_start_date.month,
                1,
            )

            end_month = date(
                trend_end_date.year,
                trend_end_date.month,
                1,
            )

            while current_month <= end_month:

                # -----------------------------------------------------
                # Next month
                # -----------------------------------------------------

                if current_month.month == 12:

                    next_month = date(
                        current_month.year + 1,
                        1,
                        1,
                    )

                else:

                    next_month = date(
                        current_month.year,
                        current_month.month + 1,
                        1,
                    )

                # -----------------------------------------------------
                # Month range
                # -----------------------------------------------------

                month_start = max(
                    current_month,
                    trend_start_date.replace(day=1),
                )

                month_end = min(
                    next_month - timedelta(days=1),
                    trend_end_date,
                )

                # -----------------------------------------------------
                # Attendance records for month
                # -----------------------------------------------------

                month_records = [
                    item
                    for item in trend_attendance
                    if (
                        month_start
                        <= item.attendance_date
                        <= month_end
                    )
                ]

                # -----------------------------------------------------
                # Attendance counters
                # -----------------------------------------------------

                month_present = 0
                month_absent = 0
                month_late = 0
                month_half_day = 0
                month_attendance_leave = 0

                month_attended_units = Decimal(
                    "0.0"
                )

                for item in month_records:

                    if (
                        item.status
                        == StaffAttendance.AttendanceStatus.PRESENT
                    ):
                        month_present += 1

                        month_attended_units += (
                            Decimal("1.0")
                        )

                    elif (
                        item.status
                        == StaffAttendance.AttendanceStatus.ABSENT
                    ):
                        month_absent += 1

                    elif (
                        item.status
                        == StaffAttendance.AttendanceStatus.LATE
                    ):
                        month_late += 1

                        month_attended_units += (
                            Decimal("1.0")
                        )

                    elif (
                        item.status
                        == StaffAttendance.AttendanceStatus.HALF_DAY
                    ):
                        month_half_day += 1

                        month_attended_units += (
                            Decimal("0.5")
                        )

                    elif (
                        item.status
                        == StaffAttendance.AttendanceStatus.LEAVE
                    ):
                        month_attendance_leave += 1

                # -----------------------------------------------------
                # Approved leave for month
                # -----------------------------------------------------

                month_leave_units = Decimal(
                    "0.0"
                )

                month_leave_dates = set()

                for key, duration in (
                    trend_leave_map.items()
                ):

                    staff_pk, leave_date = key

                    if (
                        month_start
                        <= leave_date
                        <= month_end
                    ):

                        month_leave_units += (
                            duration
                        )

                        month_leave_dates.add(
                            leave_date
                        )

                # -----------------------------------------------------
                # Working days
                #
                # A date is considered a working day if:
                #
                # 1. Attendance exists
                # OR
                # 2. Approved leave exists
                #
                # This produces:
                #
                # August -> 26
                # July   -> 26
                # June   -> 24
                # May    -> 22
                #
                # when attendance/leave records cover those dates.
                # -----------------------------------------------------

                month_working_dates = set()

                for item in month_records:

                    month_working_dates.add(
                        item.attendance_date
                    )

                month_working_dates.update(
                    month_leave_dates
                )

                month_working_days = len(
                    month_working_dates
                )

                # -----------------------------------------------------
                # Expected staff days
                # -----------------------------------------------------

                month_expected_staff_days = (
                    total_active_staff
                    * month_working_days
                )

                # -----------------------------------------------------
                # Eligible staff days
                # -----------------------------------------------------

                month_eligible_staff_days = (
                    Decimal(
                        str(
                            month_expected_staff_days
                        )
                    )
                    - month_leave_units
                )

                if month_eligible_staff_days < 0:
                    month_eligible_staff_days = (
                        Decimal("0.0")
                    )

                # -----------------------------------------------------
                # Attendance percentage
                # -----------------------------------------------------

                if month_eligible_staff_days:

                    month_percentage = (
                        month_attended_units
                        / month_eligible_staff_days
                        * Decimal("100")
                    )

                else:

                    month_percentage = Decimal(
                        "0.0"
                    )

                # -----------------------------------------------------
                # Monthly response
                #
                # Only fields required by screenshot.
                # -----------------------------------------------------

                monthly_trend.append(
                    {
                        "month": (
                            current_month.strftime(
                                "%Y-%m"
                            )
                        ),

                        "month_name": (
                            current_month.strftime(
                                "%B %Y"
                            )
                        ),

                        "working_days": (
                            month_working_days
                        ),

                        "present": month_present,

                        "absent": month_absent,

                        "leave": (
                            month_attendance_leave
                            if month_attendance_leave
                            else int(
                                month_leave_units
                            )
                        ),

                        "attendance_percentage": round(
                            float(
                                month_percentage
                            ),
                            2,
                        ),
                    }
                )

                current_month = next_month

            # =========================================================
            # DISPLAY MONTHS
            #
            # Latest month first, as shown in UI.
            # =========================================================

            monthly_trend.reverse()

            # =========================================================
            # =========================================================
            # RECENT EXCEPTIONS
            # =========================================================
            # =========================================================
            #
            # These DO follow date filters.
            # =========================================================

            exceptions = []

            exception_records = (
                attendance_queryset
                .filter(
                    status__in=[
                        StaffAttendance.AttendanceStatus.ABSENT,
                        StaffAttendance.AttendanceStatus.LATE,
                    ]
                )
                .order_by(
                    "-attendance_date",
                    "-created_at",
                )[:recent_limit]
            )

            for item in exception_records:

                exceptions.append(
                    {
                        "staff": {
                            "id": str(
                                item.staff_id
                            ),

                            "name": item.staff.name,

                            "employee_id": getattr(
                                item.staff,
                                "employee_id",
                                None,
                            ),

                            "staff_type": (
                                item.staff.staff_type
                            ),
                        },

                        "attendance_date": (
                            item.attendance_date
                        ),

                        "status": item.status,

                        "remarks": item.remarks,
                    }
                )

            # =========================================================
            # =========================================================
            # APPROVED LEAVES
            # =========================================================
            # =========================================================
            #
            # These DO follow date filters.
            # =========================================================

            approved_leaves = []

            for leave_day in approved_leave_days:

                staff = leave_day.leave.staff

                if not staff:
                    continue

                approved_leaves.append(
                    {
                        "leave_id": str(
                            leave_day.leave_id
                        ),

                        "staff": {
                            "id": str(
                                staff.id
                            ),

                            "name": staff.name,

                            "employee_id": getattr(
                                staff,
                                "employee_id",
                                None,
                            ),

                            "staff_type": (
                                staff.staff_type
                            ),
                        },

                        "leave_date": (
                            leave_day.leave_date
                        ),

                        "duration": (
                            leave_day.duration
                        ),

                        "leave_type": (
                            leave_day.leave.leave_type
                        ),

                        "reason": (
                            leave_day.leave.reason
                        ),

                        "status": (
                            leave_day.leave.status
                        ),
                    }
                )

            # =========================================================
            # =========================================================
            # PENDING LEAVE REQUESTS
            # =========================================================
            # =========================================================

            pending_leave_queryset = Leave.objects.filter(
                school=school,
                applicant_type=(
                    Leave.ApplicantType.STAFF
                ),
                status=(
                    Leave.LeaveStatus.PENDING
                ),
                staff__status=Staff.Status.ACTIVE,
            )

            if branch_id:
                pending_leave_queryset = (
                    pending_leave_queryset.filter(
                        branch_id=branch_id
                    )
                )

            if staff_id:
                pending_leave_queryset = (
                    pending_leave_queryset.filter(
                        staff_id=staff_id
                    )
                )

            pending_leave_requests = (
                pending_leave_queryset.count()
            )

            # =========================================================
            # RESPONSE
            # =========================================================

            response_data = {

                # -----------------------------------------------------
                # Selected report filters
                # -----------------------------------------------------

                "filters": {

                    "attendance_date": (
                        str(
                            parsed_attendance_date
                        )
                        if parsed_attendance_date
                        else None
                    ),

                    "start_date": (
                        str(
                            report_start_date
                        )
                        if report_start_date
                        else None
                    ),

                    "end_date": (
                        str(
                            report_end_date
                        )
                        if report_end_date
                        else None
                    ),

                    "branch_id": branch_id,

                    "staff_id": staff_id,
                },

                # -----------------------------------------------------
                # Dashboard
                #
                # Independent of date filters.
                # -----------------------------------------------------

                "overall": overall,

                # -----------------------------------------------------
                # Staff type
                #
                # Independent of date filters.
                # -----------------------------------------------------

                "staff_types": staff_types,

                # -----------------------------------------------------
                # Monthly trend
                #
                # Always academic year.
                # Independent of date filters.
                # -----------------------------------------------------

                "monthly_trend": {

                    "academic_year": {
                        "id": str(
                            academic_year.id
                        ),

                        "name": (
                            academic_year.name
                        ),

                        "start_date": str(
                            academic_year.start_date
                        ),

                        "end_date": str(
                            academic_year.end_date
                        ),
                    },

                    "start_date": str(
                        trend_start_date
                    ),

                    "end_date": str(
                        trend_end_date
                    ),

                    "data": monthly_trend,
                },

                # -----------------------------------------------------
                # Date-filtered sections
                # -----------------------------------------------------

                "exceptions": exceptions,

                "approved_leaves": (
                    approved_leaves
                ),

                "pending_leave_requests": (
                    pending_leave_requests
                ),
            }

            # =========================================================
            # LOG
            # =========================================================

            application_logger.info(
                "Staff attendance summary generated. "
                "school=%s "
                "report_start=%s "
                "report_end=%s "
                "dashboard_start=%s "
                "dashboard_end=%s "
                "branch_id=%s "
                "staff_id=%s",
                school.id,
                report_start_date,
                report_end_date,
                dashboard_start_date,
                dashboard_end_date,
                branch_id,
                staff_id,
            )

            # =========================================================
            # SUCCESS RESPONSE
            # =========================================================

            return CustomResponse.successResponse(
                response_data,
                "Staff attendance summary fetched successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "Error while generating staff attendance summary: %s",
                str(e),
            )

            return CustomResponse.errorResponse(
                "Unable to fetch staff attendance summary."
            )



class StaffLeaveRequestAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        school = request.school

        leave_type = request.data.get("leave_type", "CASUAL")
        leave_days_data = request.data.get("leave_days", [])
        reason = request.data.get("reason")
        pdf = request.data.get("pdf")

        if not leave_days_data or not reason:
            return CustomResponse.errorResponse(
                description="Leave dates and reason are required."
            )

        if not isinstance(leave_days_data, list):
            return CustomResponse.errorResponse(
                description="leave_days must be a list."
            )

        if leave_type not in Leave.LeaveType.values:
            return CustomResponse.errorResponse(
                description="Invalid leave type."
            )

        if not isinstance(reason, str) or not reason.strip():
            return CustomResponse.errorResponse(
                description="Leave reason cannot be empty."
            )

        # Validate leave dates and calculate total days.
        seen_dates = set()
        validated_days = []
        total_days = Decimal("0.0")
        today = timezone.localdate()

        for item in leave_days_data:
            if not isinstance(item, dict):
                return CustomResponse.errorResponse(
                    description="Each leave day must be an object."
                )

            leave_date = parse_date(item.get("date", ""))
            duration = item.get("duration")

            if not leave_date:
                return CustomResponse.errorResponse(
                    description="Invalid leave date. Use YYYY-MM-DD."
                )

            if leave_date < today:
                return CustomResponse.errorResponse(
                    description="Leave cannot start in the past."
                )

            if leave_date in seen_dates:
                return CustomResponse.errorResponse(
                    description=f"Duplicate leave date: {leave_date}."
                )

            if duration not in LeaveDay.Duration.values:
                return CustomResponse.errorResponse(
                    description=(
                        f"Invalid duration for {leave_date}. "
                        "Use FULL_DAY or HALF_DAY."
                    )
                )

            seen_dates.add(leave_date)

            days = (
                Decimal("1.0")
                if duration == LeaveDay.Duration.FULL_DAY
                else Decimal("0.5")
            )

            total_days += days

            validated_days.append({
                "leave_date": leave_date,
                "duration": duration,
            })

        # Sort dates chronologically.
        validated_days.sort(key=lambda item: item["leave_date"])

        start_date = validated_days[0]["leave_date"]
        end_date = validated_days[-1]["leave_date"]

        # Identify the authenticated staff member.
        staff = Staff.objects.filter(
            user=request.user,
            school=school,
            status=Staff.Status.ACTIVE,
        ).first()

        if not staff:
            return CustomResponse.errorResponse(
                description="Active staff record not found."
            )
        requested_dates = [
            item["leave_date"]
            for item in validated_days
        ]

        existing_leave_days = LeaveDay.objects.filter(
            leave__school=school,
            leave__staff=staff,
            leave__applicant_type=Leave.ApplicantType.STAFF,
            leave__status__in=[
                Leave.LeaveStatus.PENDING,
                Leave.LeaveStatus.APPROVED,
            ],
            leave_date__in=requested_dates,
        ).values_list(
            "leave_date",
            flat=True,
        ).distinct()

        if existing_leave_days.exists():
            duplicate_dates = sorted(
                str(leave_date)
                for leave_date in existing_leave_days
            )

            return CustomResponse.errorResponse(
                description=(
                    "Leave already exists for the following dates: "
                    f"{', '.join(duplicate_dates)}."
                )
            )

        try:
            with transaction.atomic():

                # Create the main leave request.
                leave = Leave.objects.create(
                    school=school,
                    branch=staff.branch,
                    applicant_type=Leave.ApplicantType.STAFF,
                    student=None,
                    staff=staff,
                    leave_type=leave_type,
                    start_date=start_date,
                    end_date=end_date,
                    total_days=total_days,
                    reason=reason.strip(),
                    pdf=pdf,
                    status=Leave.LeaveStatus.PENDING,
                    created_by=request.user,
                )

                # Create individual leave dates.
                LeaveDay.objects.bulk_create([
                    LeaveDay(
                        leave=leave,
                        leave_date=item["leave_date"],
                        duration=item["duration"],
                        created_by=request.user,
                    )
                    for item in validated_days
                ])

            application_logger.info(
                "staff_leave_request_created",
                leave_id=str(leave.id),
                staff_id=str(staff.id),
                school_id=str(school.id),
                total_days=str(total_days),
            )

            return CustomResponse.successResponse(
                data={
                    "leave_id": str(leave.id),
                    "staff_id": str(staff.id),
                    "staff_name": staff.name,
                    "leave_type": leave.leave_type,
                    "start_date": str(leave.start_date),
                    "end_date": str(leave.end_date),
                    "total_days": str(leave.total_days),
                    "leave_days": [
                        {
                            "date": str(item["leave_date"]),
                            "duration": item["duration"],
                            "days": str(
                                Decimal("1.0")
                                if item["duration"] == LeaveDay.Duration.FULL_DAY
                                else Decimal("0.5")
                            ),
                        }
                        for item in validated_days
                    ],
                    "reason": leave.reason,
                    "pdf": leave.pdf,
                    "status": leave.status,
                },
                description="Staff leave request submitted successfully.",
            )

        except Exception:
            application_logger.exception(
                "staff_leave_request_creation_failed",
                staff_id=str(staff.id),
            )

            return CustomResponse.errorResponse(
                description="Unable to submit leave request."
            )


class StudentLeaveListAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_leave.view"

    def get(self, request):
        school = request.school

        leaves = Leave.objects.filter(
            school=school,
            applicant_type=Leave.ApplicantType.STUDENT,
        ).select_related(
            "student",
            "student__grade",
            "student__section",
            "branch",
            "reviewed_by",
        ).prefetch_related(
            Prefetch(
                "leave_days",
                queryset=LeaveDay.objects.order_by("leave_date"),
            )
        ).order_by("-created_at")

        status = request.query_params.get("status")
        student_id = request.query_params.get("student_id")
        leave_type = request.query_params.get("leave_type")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")
        search = request.query_params.get("search")

        # Filter by status.
        if status:
            if status not in Leave.LeaveStatus.values:
                return CustomResponse.errorResponse(
                    description="Invalid leave status."
                )

            leaves = leaves.filter(status=status)

        # Filter by student.
        if student_id:
            leaves = leaves.filter(student_id=student_id)

        # Filter by leave type.
        if leave_type:
            if leave_type not in Leave.LeaveType.values:
                return CustomResponse.errorResponse(
                    description="Invalid leave type."
                )

            leaves = leaves.filter(leave_type=leave_type)

        # Filter by start date.
        if start_date:
            parsed_start_date = parse_date(start_date)

            if not parsed_start_date:
                return CustomResponse.errorResponse(
                    description="Invalid start_date. Use YYYY-MM-DD."
                )

            leaves = leaves.filter(
                start_date__gte=parsed_start_date
            )

        # Filter by end date.
        if end_date:
            parsed_end_date = parse_date(end_date)

            if not parsed_end_date:
                return CustomResponse.errorResponse(
                    description="Invalid end_date. Use YYYY-MM-DD."
                )

            leaves = leaves.filter(
                end_date__lte=parsed_end_date
            )

        # Validate date range.
        if start_date and end_date:
            if parse_date(start_date) > parse_date(end_date):
                return CustomResponse.errorResponse(
                    description="Start date cannot be after end date."
                )

        # Search student name or leave reason.
        if search:
            leaves = leaves.filter(
                Q(student__name__icontains=search)
                | Q(reason__icontains=search)
            )

        paginator = CustomPageNumberPagination()

        paginated_leaves = paginator.paginate_queryset(
            leaves,
            request,
        )

        data = []

        for leave in paginated_leaves:
            leave_days_data = [
                {
                    "date": str(leave_day.leave_date),
                    "duration": leave_day.duration,
                    "days": (
                        "1.0"
                        if leave_day.duration == LeaveDay.Duration.FULL_DAY
                        else "0.5"
                    ),
                }
                for leave_day in leave.leave_days.all()
            ]

            data.append({
                "leave_id": str(leave.id),
                "student_id": str(leave.student_id),
                "student_name": leave.student.name,
                "admission_number": leave.student.admission_number,
                "grade": ({
                    "id": str(leave.student.grade_id),
                    "name": leave.student.grade.name,}
                    if leave.student.grade_id else None),
                "section": ({
                     "id": str(leave.student.section_id),
                     "name": leave.student.section.name,
                             }
                    if leave.student.section_id else None
                 ),
                "branch_id": (
                    str(leave.branch_id)
                    if leave.branch_id else None
                ),
                "leave_type": leave.leave_type,
                "start_date": str(leave.start_date),
                "end_date": str(leave.end_date),
                "leave_days": leave_days_data,
                "total_days": str(leave.total_days),
                "reason": leave.reason,
                "pdf": leave.pdf,
                "status": leave.status,
                "review_remarks": leave.review_remarks,
                "reviewed_by": ({
                    "id": str(leave.reviewed_by_id),
                    "name": leave.reviewed_by.name,}
                if leave.reviewed_by
                else None),
                "reviewed_at": (
                    leave.reviewed_at.isoformat()
                    if leave.reviewed_at else None
                ),
                "created_at": leave.created_at.isoformat(),
            })

        return CustomResponse.successResponse(
            data=data,
            total=paginator.page.paginator.count,
            description="Student leave requests fetched successfully.",
        )



class StaffLeaveListAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff_leave.view"

    def get(self, request):
        school = request.school

        leaves = Leave.objects.filter(
            school=school,
            applicant_type=Leave.ApplicantType.STAFF,
        ).select_related(
            "staff",
            "branch",
            "reviewed_by",
        ).prefetch_related(
            Prefetch(
                "leave_days",
                queryset=LeaveDay.objects.order_by("leave_date"),
            )
        ).order_by("-created_at")

        status = request.query_params.get("status")
        staff_id = request.query_params.get("staff_id")
        leave_type = request.query_params.get("leave_type")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")
        search = request.query_params.get("search")

        # Filter by status.
        if status:
            if status not in Leave.LeaveStatus.values:
                return CustomResponse.errorResponse(
                    description="Invalid leave status."
                )

            leaves = leaves.filter(status=status)

        # Filter by staff.
        if staff_id:
            leaves = leaves.filter(staff_id=staff_id)

        # Filter by leave type.
        if leave_type:
            if leave_type not in Leave.LeaveType.values:
                return CustomResponse.errorResponse(
                    description="Invalid leave type."
                )

            leaves = leaves.filter(leave_type=leave_type)

        # Filter by start date.
        if start_date:
            parsed_start_date = parse_date(start_date)

            if not parsed_start_date:
                return CustomResponse.errorResponse(
                    description="Invalid start_date. Use YYYY-MM-DD."
                )

            leaves = leaves.filter(
                start_date__gte=parsed_start_date
            )

        # Filter by end date.
        if end_date:
            parsed_end_date = parse_date(end_date)

            if not parsed_end_date:
                return CustomResponse.errorResponse(
                    description="Invalid end_date. Use YYYY-MM-DD."
                )

            leaves = leaves.filter(
                end_date__lte=parsed_end_date
            )

        # Validate date range.
        if start_date and end_date:
            if parse_date(start_date) > parse_date(end_date):
                return CustomResponse.errorResponse(
                    description="Start date cannot be after end date."
                )

        # Search staff name or leave reason.
        if search:
            leaves = leaves.filter(
                Q(staff__name__icontains=search)
                | Q(reason__icontains=search)
            )

        paginator = CustomPageNumberPagination()

        paginated_leaves = paginator.paginate_queryset(
            leaves,
            request,
        )

        data = []

        for leave in paginated_leaves:

            leave_days_data = [
                {
                    "date": str(leave_day.leave_date),
                    "duration": leave_day.duration,
                    "days": (
                        "1.0"
                        if leave_day.duration == LeaveDay.Duration.FULL_DAY
                        else "0.5"
                    ),
                }
                for leave_day in leave.leave_days.all()
            ]

            data.append({
                "leave_id": str(leave.id),
                "staff_id": str(leave.staff_id),
                "staff_name": leave.staff.name,
                "employee_id": leave.staff.employee_id,
                "staff_type": leave.staff.staff_type,
                "branch_id": (
                    str(leave.branch_id)
                    if leave.branch_id else None
                ),
                "leave_type": leave.leave_type,
                "start_date": str(leave.start_date),
                "end_date": str(leave.end_date),
                "leave_days": leave_days_data,
                "total_days": str(leave.total_days),
                "reason": leave.reason,
                "pdf": leave.pdf,
                "status": leave.status,
                "review_remarks": leave.review_remarks,
                "reviewed_by": (
                    leave.reviewed_by.get_full_name()
                    if leave.reviewed_by else None
                ),
                "reviewed_at": (
                    leave.reviewed_at.isoformat()
                    if leave.reviewed_at else None
                ),
                "created_at": leave.created_at.isoformat(),
            })

        return CustomResponse.successResponse(
            data=data,
            total=paginator.page.paginator.count,
            description="Staff leave requests fetched successfully.",
        )


class StudentLeaveReviewAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_leave.review"

    def put(self, request, leave_id):
        school = request.school

        review_status = request.data.get("status")
        review_remarks = request.data.get("review_remarks", "")

        if review_status not in [
            Leave.LeaveStatus.APPROVED,
            Leave.LeaveStatus.REJECTED,
        ]:
            return CustomResponse.errorResponse(
                description="Status must be APPROVED or REJECTED."
            )
        reviewer = Staff.objects.filter(
            user=request.user,
            school=school,
            status=Staff.Status.ACTIVE,
        ).first()

        if not reviewer:
            return CustomResponse.errorResponse(
                description="Active staff record not found."
            )

        # Only Principal or Admin can review staff leave.
        if reviewer.staff_type not in [
            Staff.StaffType.PRINCIPAL,
            Staff.StaffType.ADMIN,
        ]:
            return CustomResponse.errorResponse(
                description="Only Admin or Principal can review staff leave."
            )

        try:
            with transaction.atomic():
                leave = Leave.objects.select_for_update().filter(
                    id=leave_id,
                    school=school,
                    applicant_type=Leave.ApplicantType.STUDENT,
                ).first()

                if not leave:
                    return CustomResponse.errorResponse(
                        description="Student leave request not found."
                    )

                if leave.status != Leave.LeaveStatus.PENDING:
                    return CustomResponse.errorResponse(
                        description="This leave request has already been reviewed."
                    )

                leave_days = list(
                    leave.leave_days.order_by("leave_date")
                )

                if not leave_days:
                    return CustomResponse.errorResponse(
                        description="No leave dates found for this request."
                    )

                leave.status = review_status
                leave.reviewed_by = reviewer
                leave.reviewed_at = timezone.now()
                leave.review_remarks = review_remarks
                leave.save()

                updated_attendance_count = 0

                if review_status == Leave.LeaveStatus.APPROVED:
                    for leave_day in leave_days:

                        # Update attendance only for approved full-day leave.
                        if leave_day.duration == LeaveDay.Duration.FULL_DAY:
                            updated_count = StudentAttendance.objects.filter(
                                school=school,
                                student=leave.student,
                                attendance_date=leave_day.leave_date,
                                status=StudentAttendance.AttendanceStatus.ABSENT,
                            ).update(
                                status=StudentAttendance.AttendanceStatus.LEAVE
                            )

                            updated_attendance_count += updated_count

                        # Half-day leave is represented by the approved
                        # LeaveDay record. Attendance remains unchanged
                        # because StudentAttendance has one status per day.

            application_logger.info(
                "student_leave_reviewed",
                leave_id=str(leave.id),
                status=review_status,
                reviewer_id=str(request.user.id),
                updated_attendance_count=updated_attendance_count,
            )

            return CustomResponse.successResponse(
                data={
                    "leave_id": str(leave.id),
                    "student_id": str(leave.student_id),
                    "status": leave.status,
                    "review_remarks": leave.review_remarks,
                    "total_days": str(leave.total_days),
                    "leave_days": [
                        {
                            "date": str(leave_day.leave_date),
                            "duration": leave_day.duration,
                        }
                        for leave_day in leave_days
                    ],
                    "updated_attendance_count": updated_attendance_count,
                },
                description=(
                    "Student leave approved successfully."
                    if review_status == Leave.LeaveStatus.APPROVED
                    else "Student leave rejected successfully."
                ),
            )

        except Exception:
            application_logger.exception(
                "student_leave_review_failed",
                leave_id=str(leave_id),
            )

            return CustomResponse.errorResponse(
                description="Unable to review student leave request."
            )



class StaffLeaveReviewAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff_leave.review"

    def put(self, request, leave_id):
        school = request.school

        status = request.data.get("status")
        review_remarks = request.data.get("review_remarks", "")

        if status not in [
            Leave.LeaveStatus.APPROVED,
            Leave.LeaveStatus.REJECTED,
        ]:
            return CustomResponse.errorResponse(
                description="Status must be APPROVED or REJECTED."
            )

        reviewer = Staff.objects.filter(
            user=request.user,
            school=school,
            status=Staff.Status.ACTIVE,
        ).first()

        if not reviewer:
            return CustomResponse.errorResponse(
                description="Active staff record not found."
            )

        # Only Principal or Admin can review staff leave.
        if reviewer.staff_type not in [
            Staff.StaffType.PRINCIPAL,
            Staff.StaffType.ADMIN,
        ]:
            return CustomResponse.errorResponse(
                description="Only Admin or Principal can review staff leave."
            )

        try:
            with transaction.atomic():

                leave = Leave.objects.select_for_update().filter(
                    id=leave_id,
                    school=school,
                    applicant_type=Leave.ApplicantType.STAFF,
                ).first()

                if not leave:
                    return CustomResponse.errorResponse(
                        description="Staff leave request not found."
                    )

                if leave.status != Leave.LeaveStatus.PENDING:
                    return CustomResponse.errorResponse(
                        description="This leave request has already been reviewed."
                    )

                # Prevent reviewing your own leave request.
                if leave.staff.user_id == request.user.id:
                    return CustomResponse.errorResponse(
                        description="You cannot review your own leave request."
                    )

                leave_days = list(
                    LeaveDay.objects.filter(
                        leave=leave
                    ).order_by("leave_date")
                )

                if not leave_days:
                    return CustomResponse.errorResponse(
                        description="No leave dates found for this request."
                    )

                leave.status = status
                leave.reviewed_by = reviewer
                leave.reviewed_at = timezone.now()
                leave.review_remarks = review_remarks.strip() if review_remarks else None
                leave.save()

                updated_attendance_count = 0

                if status == Leave.LeaveStatus.APPROVED:

                    for leave_day in leave_days:

                        # Update only existing ABSENT attendance records.
                        if (
                            leave_day.duration
                            == LeaveDay.Duration.FULL_DAY
                        ):
                            updated_attendance_count += (
                                StaffAttendance.objects.filter(
                                    school=school,
                                    staff=leave.staff,
                                    attendance_date=leave_day.leave_date,
                                    status=(
                                        StaffAttendance
                                        .AttendanceStatus.ABSENT
                                    ),
                                ).update(
                                    status=(
                                        StaffAttendance
                                        .AttendanceStatus.LEAVE
                                    )
                                )
                            )

                        else:
                            # A single daily attendance status cannot
                            # accurately represent half-day leave.
                            # Keep the attendance status unchanged and
                            # use the approved LeaveDay record when
                            # calculating leave totals.

                            application_logger.info(
                                "staff_half_day_leave_approved",
                                leave_id=str(leave.id),
                                staff_id=str(leave.staff_id),
                                leave_date=str(leave_day.leave_date),
                            )

            application_logger.info(
                "staff_leave_reviewed",
                leave_id=str(leave.id),
                status=status,
                reviewer_id=str(request.user.id),
                updated_attendance_count=updated_attendance_count,
            )

            return CustomResponse.successResponse(
                data={
                    "leave_id": str(leave.id),
                    "staff_id": str(leave.staff_id),
                    "start_date": str(leave.start_date),
                    "end_date": str(leave.end_date),
                    "total_days": str(leave.total_days),
                    "status": leave.status,
                    "review_remarks": leave.review_remarks,
                    "updated_attendance_count": updated_attendance_count,
                },
                description=(
                    "Staff leave approved successfully."
                    if status == Leave.LeaveStatus.APPROVED
                    else "Staff leave rejected successfully."
                ),
            )

        except Exception:
            application_logger.exception(
                "staff_leave_review_failed",
                leave_id=str(leave_id),
            )

            return CustomResponse.errorResponse(
                description="Unable to review staff leave request."
            )




SCHOOL_TIME_ZONE = ZoneInfo("Asia/Kolkata")



STATUS = StudentAttendance.AttendanceStatus


def attendance_counts():
    """Conditional counts used by every aggregation in this view."""
    return {
        "present": Count("id", filter=Q(status=STATUS.PRESENT)),
        "absent": Count("id", filter=Q(status=STATUS.ABSENT)),
        "late": Count("id", filter=Q(status=STATUS.LATE)),
        "leave": Count("id", filter=Q(status=STATUS.LEAVE)),
        "half_day": Count("id", filter=Q(status=STATUS.HALF_DAY)),
        "records": Count("id"),
        "working_days": Count("attendance_date", distinct=True),
        "marked_students": Count("student_id", distinct=True),
    }


def attendance_metrics(counts, total_students):
    """
    counts: dict with present/absent/late/leave/half_day/records/working_days
    Returns the numbers + percentages for one group (overall / class / month).
    """

    present = counts.get("present") or 0
    absent = counts.get("absent") or 0
    late = counts.get("late") or 0
    leave = counts.get("leave") or 0
    half_day = counts.get("half_day") or 0
    records = counts.get("records") or 0
    working_days = counts.get("working_days") or 0

    attended_units = present + late + (half_day * 0.5)
    eligible_student_days = present + absent + late + half_day   # leave excluded
    expected_student_days = working_days * total_students

    attendance_percentage = (
        round((attended_units / eligible_student_days) * 100, 2)
        if eligible_student_days
        else 0
    )

    marking_coverage = (
        round((records / expected_student_days) * 100, 2)
        if expected_student_days
        else 0
    )

    return {
        "working_days": working_days,
        "expected_student_days": expected_student_days,
        "attendance_records": records,
        "present": present,
        "absent": absent,
        "late": late,
        "leave": leave,
        "half_day": half_day,
        "attended_units": attended_units,
        "eligible_student_days": eligible_student_days,
        "attendance_percentage": attendance_percentage,
        "marking_coverage": marking_coverage,
    }


def parse_uuid_param(value, field_name):
    """Returns (uuid_or_None, error_response_or_None)."""
    if not value:
        return None, None
    try:
        return uuid.UUID(str(value)), None
    except (ValueError, TypeError, AttributeError):
        return None, CustomResponse.errorResponse(
            description=f"Invalid {field_name}."
        )


def parse_date_param(value, field_name):
    """Returns (date_or_None, error_response_or_None)."""
    if not value:
        return None, None
    parsed = parse_date(str(value))
    if not parsed:
        return None, CustomResponse.errorResponse(
            description=f"Invalid {field_name}. Use YYYY-MM-DD."
        )
    return parsed, None


class StudentAttendanceSummaryAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_attendance.view"

    def get(self, request):

        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        params = request.query_params

        try:

            # =====================================================
            # Recent limit
            # =====================================================

            try:
                recent_limit = int(params.get("recent_limit", 10))
            except (TypeError, ValueError):
                return CustomResponse.errorResponse(
                    description="recent_limit must be a valid number."
                )

            if recent_limit < 1 or recent_limit > 50:
                return CustomResponse.errorResponse(
                    description="recent_limit must be between 1 and 50."
                )

            # =====================================================
            # Dates
            # =====================================================

            parsed_attendance_date, error = parse_date_param(params.get("attendance_date"), "attendance_date")
            if error:
                return error

            parsed_start_date, error = parse_date_param(params.get("start_date"), "start_date")
            if error:
                return error

            parsed_end_date, error = parse_date_param(params.get("end_date"), "end_date")
            if error:
                return error

            if parsed_start_date and parsed_end_date and parsed_start_date > parsed_end_date:
                return CustomResponse.errorResponse(
                    description="start_date cannot be after end_date."
                )

            today = datetime.now(SCHOOL_TIME_ZONE).date()

            if parsed_attendance_date:
                report_start_date = report_end_date = parsed_attendance_date
            elif parsed_start_date or parsed_end_date:
                report_start_date = parsed_start_date or parsed_end_date
                report_end_date = parsed_end_date or parsed_start_date
            else:
                report_start_date = report_end_date = today

            trend_start, error = parse_date_param(params.get("trend_start_date"), "trend_start_date")
            if error:
                return error

            trend_end, error = parse_date_param(params.get("trend_end_date"), "trend_end_date")
            if error:
                return error

            trend_start = trend_start or report_start_date
            trend_end = trend_end or report_end_date

            if trend_start > trend_end:
                return CustomResponse.errorResponse(
                    description="trend_start_date cannot be after trend_end_date."
                )

            # =====================================================
            # IDs
            # =====================================================

            student_uuid, error = parse_uuid_param(params.get("student_id"), "student ID")
            if error:
                return error

            grade_uuid, error = parse_uuid_param(params.get("grade_id"), "grade ID")
            if error:
                return error

            section_uuid, error = parse_uuid_param(params.get("section_id"), "section ID")
            if error:
                return error

            branch_uuid, error = parse_uuid_param(params.get("branch_id"), "branch ID")
            if error:
                return error

            if student_uuid and not Student.objects.filter(id=student_uuid, school=school).exists():
                return CustomResponse.errorResponse(description="Student not found.")

            if grade_uuid and not Grade.objects.filter(id=grade_uuid, school=school).exists():
                return CustomResponse.errorResponse(description="Grade not found.")

            if section_uuid and not Section.objects.filter(id=section_uuid, grade__school=school).exists():
                return CustomResponse.errorResponse(description="Section not found.")

            if branch_uuid and not Branch.objects.filter(id=branch_uuid, school=school).exists():
                return CustomResponse.errorResponse(description="Branch not found.")

            # =====================================================
            # Student population (ACTIVE, filtered)
            # =====================================================

            students = Student.objects.filter(
                school=school,
                status=Student.Status.ACTIVE,
            )

            if student_uuid:
                students = students.filter(id=student_uuid)
            if grade_uuid:
                students = students.filter(grade_id=grade_uuid)
            if section_uuid:
                students = students.filter(section_id=section_uuid)
            if branch_uuid:
                students = students.filter(branch_id=branch_uuid)

            total_students = students.count()

            student_ids = students.values("id")

            attendance = StudentAttendance.objects.filter(
                school=school,
                student_id__in=student_ids,
                attendance_date__range=[report_start_date, report_end_date],
            )

            # =====================================================
            # Overall (1 query)
            # =====================================================

            overall_counts = attendance.aggregate(**attendance_counts())

            overall = {
                "total_students": total_students,
                "marked_students": overall_counts["marked_students"] or 0,
                **attendance_metrics(overall_counts, total_students),
            }

            # =====================================================
            # Grade + section (2 queries)
            # Grouped by the student's CURRENT grade/section
            # =====================================================

            class_totals = (
                students
                .values("grade_id", "grade__name", "section_id", "section__name")
                .annotate(total_students=Count("id", distinct=True))
                .order_by("grade__name", "section__name")
            )

            class_counts = {
                (row["student__grade_id"], row["student__section_id"]): row
                for row in (
                    attendance
                    .values("student__grade_id", "student__section_id")
                    .annotate(**attendance_counts())
                )
            }

            grades = []

            for class_row in class_totals:

                key = (class_row["grade_id"], class_row["section_id"])
                class_total = class_row["total_students"]
                metrics = attendance_metrics(class_counts.get(key, {}), class_total)

                grades.append(
                    {
                        "grade": {
                            "id": str(class_row["grade_id"]) if class_row["grade_id"] else None,
                            "name": class_row["grade__name"],
                        },
                        "section": {
                            "id": str(class_row["section_id"]) if class_row["section_id"] else None,
                            "name": class_row["section__name"],
                        },
                        "total_students": class_total,
                        "working_days": metrics["working_days"],
                        "present": metrics["present"],
                        "absent": metrics["absent"],
                        "late": metrics["late"],
                        "leave": metrics["leave"],
                        "half_day": metrics["half_day"],
                        "attendance_percentage": metrics["attendance_percentage"],
                        "marking_coverage": metrics["marking_coverage"],
                    }
                )

            # =====================================================
            # Monthly trend (1 query)
            # =====================================================

            monthly_rows = (
                StudentAttendance.objects
                .filter(
                    school=school,
                    student_id__in=student_ids,
                    attendance_date__range=[trend_start, trend_end],
                )
                .annotate(month=TruncMonth("attendance_date"))
                .values("month")
                .annotate(**attendance_counts())
                .order_by("month")
            )

            monthly_trend = []

            for row in monthly_rows:

                metrics = attendance_metrics(row, total_students)

                monthly_trend.append(
                    {
                        "month": row["month"].strftime("%b"),
                        "year": row["month"].year,
                        "working_days": metrics["working_days"],
                        "expected_student_days": metrics["expected_student_days"],
                        "total_attendance_records": metrics["attendance_records"],
                        "present": metrics["present"],
                        "absent": metrics["absent"],
                        "late": metrics["late"],
                        "leave": metrics["leave"],
                        "half_day": metrics["half_day"],
                        "attendance_percentage": metrics["attendance_percentage"],
                        "marking_coverage": metrics["marking_coverage"],
                    }
                )

            # =====================================================
            # Recent absentees (1 query, report range)
            # =====================================================

            recent_absentees = (
                attendance
                .filter(status=STATUS.ABSENT)
                .values(
                    "student_id",
                    "student__name",
                    "student__admission_number",
                    "grade_id",
                    "grade__name",
                    "section_id",
                    "section__name",
                )
                .annotate(
                    absent_days=Count("id"),
                    latest_absent_date=Max("attendance_date"),
                )
                .order_by("-latest_absent_date", "student__name")[:recent_limit]
            )

            recent_absentees_data = [
                {
                    "student": {
                        "id": str(item["student_id"]),
                        "name": item["student__name"],
                        "admission_number": item["student__admission_number"],
                    },
                    "grade": {
                        "id": str(item["grade_id"]) if item["grade_id"] else None,
                        "name": item["grade__name"],
                    },
                    "section": {
                        "id": str(item["section_id"]) if item["section_id"] else None,
                        "name": item["section__name"],
                    },
                    "absent_days": item["absent_days"],
                    "latest_absent_date": str(item["latest_absent_date"]),
                }
                for item in recent_absentees
            ]

            # =====================================================
            # Response
            # =====================================================

            data = {
                "filters": {
                    "attendance_date": str(parsed_attendance_date) if parsed_attendance_date else None,
                    "start_date": str(report_start_date),
                    "end_date": str(report_end_date),
                    "student_id": str(student_uuid) if student_uuid else None,
                    "grade_id": str(grade_uuid) if grade_uuid else None,
                    "section_id": str(section_uuid) if section_uuid else None,
                    "branch_id": str(branch_uuid) if branch_uuid else None,
                },
                "overall": overall,
                "grades": grades,
                "monthly_trend": monthly_trend,
                "recent_absentees": recent_absentees_data,
            }

            application_logger.info(
                "student_attendance_summary_fetched",
                school_id=str(school.id),
                requested_by=str(request.user.id),
                start_date=str(report_start_date),
                end_date=str(report_end_date),
                working_days=overall["working_days"],
                total_students=total_students,
                marked_students=overall["marked_students"],
                attendance_percentage=overall["attendance_percentage"],
                grade_count=len(grades),
                monthly_count=len(monthly_trend),
                recent_absentees_count=len(recent_absentees_data),
            )

            return CustomResponse.successResponse(
                data=data,
                description="Student attendance summary fetched successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "student_attendance_summary_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to fetch student attendance summary."
            )

class StudentAttendanceProfileAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student_attendance.view"

    def get(self, request):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        student_id = request.query_params.get("student_id")

        if not student_id:
            return CustomResponse.errorResponse(
                description="Student ID is required."
            )

        # --------------------------------------------------
        # Validate student
        # --------------------------------------------------
        try:
            student_uuid = uuid.UUID(str(student_id))
        except (ValueError, TypeError, AttributeError):
            return CustomResponse.errorResponse(
                description="Invalid student ID."
            )

        student = Student.objects.filter(
            id=student_uuid,
            school=school,
        ).select_related(
            "grade",
            "section",
            "branch",
        ).first()

        if not student:
            return CustomResponse.errorResponse(
                description="Student not found."
            )

        # --------------------------------------------------
        # Attendance
        # --------------------------------------------------
        attendance = StudentAttendance.objects.filter(
            school=school,
            student=student,
        ).select_related(
            "grade",
            "section",
            "branch",
        ).order_by(
            "attendance_date"
        )

        # --------------------------------------------------
        # Approved leave days
        # --------------------------------------------------
        approved_leave_days = LeaveDay.objects.filter(
            leave__school=school,
            leave__applicant_type=Leave.ApplicantType.STUDENT,
            leave__student=student,
            leave__status=Leave.LeaveStatus.APPROVED,
        ).select_related(
            "leave",
        ).order_by(
            "leave_date"
        )

        leave_by_date = {
            leave_day.leave_date: leave_day
            for leave_day in approved_leave_days
        }

        # --------------------------------------------------
        # Summary
        # --------------------------------------------------
        total_present = 0
        total_absent = 0
        total_late = 0
        total_half_day = 0
        total_leave = 0

        # Avoid duplicate attendance records for same date
        attendance_by_date = {}

        for record in attendance:
            attendance_by_date[record.attendance_date] = record

        for attendance_date, record in attendance_by_date.items():

            leave_day = leave_by_date.get(attendance_date)

            # Approved leave takes priority
            if leave_day:
                if leave_day.duration == LeaveDay.Duration.FULL_DAY:
                    total_leave += 1
                    continue

            if record.status == StudentAttendance.AttendanceStatus.PRESENT:
                total_present += 1

            elif record.status == StudentAttendance.AttendanceStatus.ABSENT:
                total_absent += 1

            elif record.status == StudentAttendance.AttendanceStatus.LATE:
                total_late += 1

            elif record.status == StudentAttendance.AttendanceStatus.HALF_DAY:
                total_half_day += 1

            elif record.status == StudentAttendance.AttendanceStatus.LEAVE:
                total_leave += 1

        # --------------------------------------------------
        # Attendance rate
        # --------------------------------------------------
        attended_units = (
            total_present
            + total_late
            + (total_half_day * 0.5)
        )

        eligible_days = (
            total_present
            + total_absent
            + total_late
            + total_half_day
        )

        attendance_rate = (
            (attended_units / eligible_days) * 100
            if eligible_days > 0
            else 0
        )

        # --------------------------------------------------
        # Monthly breakdown
        # --------------------------------------------------
        monthly_data = {}

        for attendance_date, record in attendance_by_date.items():

            month_key = attendance_date.strftime("%Y-%m")

            if month_key not in monthly_data:
                monthly_data[month_key] = {
                    "month": attendance_date.strftime("%B %Y"),
                    "working_days": 0,
                    "present": 0,
                    "absent": 0,
                    "late": 0,
                    "half_day": 0,
                    "leave": 0,
                }

            month = monthly_data[month_key]

            leave_day = leave_by_date.get(attendance_date)

            # ----------------------------------------------
            # Approved full-day leave
            # ----------------------------------------------
            if (
                leave_day
                and leave_day.duration == LeaveDay.Duration.FULL_DAY
            ):
                month["leave"] += 1
                continue

            # Every non-full-leave attendance date is eligible
            month["working_days"] += 1

            if record.status == StudentAttendance.AttendanceStatus.PRESENT:
                month["present"] += 1

            elif record.status == StudentAttendance.AttendanceStatus.ABSENT:
                month["absent"] += 1

            elif record.status == StudentAttendance.AttendanceStatus.LATE:
                month["late"] += 1

            elif record.status == StudentAttendance.AttendanceStatus.HALF_DAY:
                month["half_day"] += 1

            elif record.status == StudentAttendance.AttendanceStatus.LEAVE:
                month["leave"] += 1

        monthly_breakdown = []

        for month_key, month in monthly_data.items():

            attended = (
                month["present"]
                + month["late"]
                + (month["half_day"] * 0.5)
            )

            percentage = (
                (attended / month["working_days"]) * 100
                if month["working_days"] > 0
                else 0
            )

            monthly_breakdown.append({
                "month": month["month"],
                "working_days": month["working_days"],
                "present": month["present"],
                "absent": month["absent"],
                "late": month["late"],
                "leave": month["leave"],
                "percentage": round(percentage, 2),
            })

        # Latest month first
        monthly_breakdown.reverse()

        # --------------------------------------------------
        # Recent absences
        # --------------------------------------------------
        recent_absences = []

        for attendance_date, record in sorted(
            attendance_by_date.items(),
            key=lambda x: x[0],
            reverse=True,
        ):

            if len(recent_absences) >= 5:
                break

            leave_day = leave_by_date.get(attendance_date)

            # Don't show approved leave as absence
            if leave_day:
                continue

            if record.status != StudentAttendance.AttendanceStatus.ABSENT:
                continue

            recent_absences.append({
                "date": str(record.attendance_date),
                "status": record.status,
                "remarks": record.remarks,
            })

        # --------------------------------------------------
        # Response
        # --------------------------------------------------
        data = {
            "student": {
                "id": str(student.id),
                "name": student.name,
                "admission_number": student.admission_number,
                "grade": {
                    "id": str(student.grade_id),
                    "name": str(student.grade),
                } if student.grade_id else None,
                "section": {
                    "id": str(student.section_id),
                    "name": str(student.section),
                } if student.section_id else None,
                "branch": {
                    "id": str(student.branch_id),
                    "name": str(student.branch),
                } if student.branch_id else None,
            },

            "summary": {
                "total_present": total_present,
                "total_absent": total_absent,
                "total_late": total_late,
                "total_leave": total_leave,
                "half_day": total_half_day,
                "attendance_rate": round(
                    attendance_rate,
                    2,
                ),
            },

            "monthly_breakdown": monthly_breakdown,

            "recent_absences": recent_absences,
        }

        application_logger.info(
            "student_attendance_profile_fetched",
            school_id=str(school.id),
            student_id=str(student.id),
            requested_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            data=data,
            description="Student attendance profile fetched successfully.",
        )