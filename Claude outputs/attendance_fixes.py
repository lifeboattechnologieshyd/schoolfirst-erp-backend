# =====================================================================
#  apps/backoffice/views/attendance.py - exact fixes for what is in the
#  file now (line numbers as of your current file).
# =====================================================================


# ---------------------------------------------------------------------
# A. BulkMarkStudentAttendanceAPIView  (NOT added yet)
# ---------------------------------------------------------------------

# A1. line 32 - right after
#         students_data = request.data.get("students")
#     add:

        session = request.data.get("session") or None

        if session and session not in SESSION_FIELD:
            return CustomResponse.errorResponse(
                description="Invalid session. Use MORNING or AFTERNOON."
            )

# A2. line 142 - replace
#         if status not in StudentAttendance.AttendanceStatus.values:
#     with:

            if status not in StudentAttendance.AttendanceStatus.values or (
                session and status not in SESSION_STATUSES
            ):

# A3. lines 251-264 - replace the whole
#         attendance, created = ( StudentAttendance.objects.update_or_create( ... ) )
#     with (same indentation as the line it replaces):

                    attendance = (
                        StudentAttendance.objects
                        .select_for_update()
                        .filter(
                            school=school,
                            student_id=student_id,
                            attendance_date=attendance_date,
                        )
                        .first()
                    )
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

                    if remarks is not None or created or not session:
                        attendance.remarks = remarks

                    apply_attendance(attendance, attendance_status, session)
                    attendance.save()

#     (keep the lines after it: final_statuses.append(...) / if created: ...)


# ---------------------------------------------------------------------
# B. UpdateStudentAttendanceAPIView  (NOT added yet)
# ---------------------------------------------------------------------

# B1. line 624:
        allowed_fields = {"status", "remarks", "morning_status", "afternoon_status"}

# B2. line 685 - after  `attendance.status = status`  and BEFORE
#     `# Update remarks`, add (indent: same level as `if "status" in request.data:`):

                if "status" in request.data:
                    apply_attendance(attendance, attendance.status)

                for session, field in SESSION_FIELD.items():
                    if field in request.data:
                        value = request.data.get(field)
                        if value not in SESSION_STATUSES:
                            return CustomResponse.errorResponse(
                                description=f"Invalid {field}."
                            )
                        apply_attendance(attendance, value, session)

                # approved full-day leave always wins
                if attendance.status != "LEAVE" and LeaveDay.objects.filter(
                    leave__school=school,
                    leave__student_id=attendance.student_id,
                    leave__applicant_type=Leave.ApplicantType.STUDENT,
                    leave__status=Leave.LeaveStatus.APPROVED,
                    leave_date=attendance.attendance_date,
                    duration=LeaveDay.Duration.FULL_DAY,
                ).exists():
                    return CustomResponse.errorResponse(
                        description=(
                            "Attendance cannot be changed because "
                            "the student has approved full-day leave."
                        )
                    )

# B3. line 694 - save(update_fields=[...]) list becomes:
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


# ---------------------------------------------------------------------
# C. BulkMarkStaffAttendanceAPIView  (added - 2 fixes)
# ---------------------------------------------------------------------

# C1. line ~819 - status check not changed yet:
            if status not in StaffAttendance.AttendanceStatus.values or (
                session and status not in SESSION_STATUSES
            ):

# C2. lines ~922-990 - the new block is indented INSIDE `if leave_day:`.
#     Staff WITHOUT leave never get saved, and `attendance` / `created`
#     are undefined -> the whole request fails.
#     Replace from `leave_day = leave_by_staff.get(member.id)` down to
#     `attendance.save()` with:

                    leave_day = leave_by_staff.get(member.id)

                    if leave_day and leave_day.duration == LeaveDay.Duration.FULL_DAY:
                        # Approved full-day leave takes precedence.
                        status = StaffAttendance.AttendanceStatus.LEAVE
                        check_in = None
                        check_out = None

                    attendance = (
                        StaffAttendance.objects
                        .select_for_update()
                        .filter(school=school, staff=member, attendance_date=attendance_date)
                        .first()
                    )
                    created = attendance is None

                    if created:
                        attendance = StaffAttendance(
                            school=school, staff=member, attendance_date=attendance_date,
                        )

                    attendance.branch = member.branch
                    attendance.marked_by = marked_by

                    if remarks is not None or created or not session:
                        attendance.remarks = remarks

                    # a second session call must not wipe the first one's times
                    if check_in or not session:
                        attendance.check_in = check_in
                    if check_out or not session:
                        attendance.check_out = check_out

                    if leave_day and leave_day.duration == LeaveDay.Duration.FULL_DAY:
                        apply_attendance(attendance, "LEAVE")
                        attendance.check_in = None
                        attendance.check_out = None
                    else:
                        apply_attendance(attendance, status, session)

                        if leave_day and leave_day.duration == LeaveDay.Duration.HALF_DAY:
                            # same rule as before: half-day leave -> HALF_DAY
                            attendance.status = StaffAttendance.AttendanceStatus.HALF_DAY

                    attendance.save()

#     (`if created: created_count += 1 ...` and attendance_summary lines
#      after it stay as they are, at this same indentation.)


# ---------------------------------------------------------------------
# D. UpdateStaffAttendanceAPIView  (added inside the wrong branch)
# ---------------------------------------------------------------------
# The session code went INSIDE `if FULL_DAY:` and replaced the original
# full-day check, and the half-day part lost its `elif`.
# Replace everything from `if approved_leave_day:` (line ~1491) down to
#     elif "status" in request.data:
#         attendance.status = requested_status
# (line ~1537) with:

                # ---------------- full-day status ----------------
                if approved_leave_day:
                    if approved_leave_day.duration == LeaveDay.Duration.FULL_DAY:
                        if (
                            "status" in request.data
                            and requested_status != StaffAttendance.AttendanceStatus.LEAVE
                        ):
                            return CustomResponse.errorResponse(
                                description=(
                                    "Attendance cannot be changed because "
                                    "the staff member has approved full-day leave."
                                )
                            )
                    elif (
                        "status" in request.data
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

                # ---------------- halves ----------------
                for session, field in SESSION_FIELD.items():
                    if field in request.data:
                        value = request.data.get(field)
                        if value not in SESSION_STATUSES:
                            return CustomResponse.errorResponse(
                                description=f"Invalid {field}."
                            )
                        apply_attendance(attendance, value, session)

                # ---------------- leave rules win (same as before) ----------------
                if approved_leave_day:
                    if approved_leave_day.duration == LeaveDay.Duration.FULL_DAY:
                        apply_attendance(attendance, "LEAVE")
                        attendance.check_in = None
                        attendance.check_out = None
                    else:
                        attendance.status = StaffAttendance.AttendanceStatus.HALF_DAY

# The check-in / check-out block after it stays unchanged.


# ---------------------------------------------------------------------
# E. Migration (not created yet - latest is 0004)
# ---------------------------------------------------------------------
#   python manage.py makemigrations attendance
#   python manage.py migrate attendance
