
SESSION_FIELD = {"MORNING": "morning_status", "AFTERNOON": "afternoon_status"}

# a half can be PRESENT / ABSENT / LATE / LEAVE (not HALF_DAY)
SESSION_STATUSES = {"PRESENT", "ABSENT", "LATE", "LEAVE"}


def apply_attendance(attendance, status, session=None):
    """
    Set attendance for one half (session) or the full day (no session),
    keeping status, morning_status and afternoon_status consistent.

    session given:
        set that half, then status from both halves:
          both attended (PRESENT/LATE) -> LATE if any LATE else PRESENT
          one attended                 -> HALF_DAY
          none attended                -> LEAVE if both LEAVE else ABSENT
          other half not marked yet    -> follows the marked half
    no session (full day, as today):
        status as sent; both halves filled to match
        (LATE -> LATE/PRESENT, HALF_DAY -> halves cleared)
    """
    if session:
        setattr(attendance, SESSION_FIELD[session], status)

        halves = [s for s in (attendance.morning_status, attendance.afternoon_status) if s]
        attended = [s for s in halves if s in ("PRESENT", "LATE")]

        if len(halves) == 1:
            attendance.status = halves[0]
        elif len(attended) == 2:
            attendance.status = "LATE" if "LATE" in attended else "PRESENT"
        elif len(attended) == 1:
            attendance.status = "HALF_DAY"
        elif halves == ["LEAVE", "LEAVE"]:
            attendance.status = "LEAVE"
        else:
            attendance.status = "ABSENT"
        return

    attendance.status = status

    if status == "LATE":
        attendance.morning_status, attendance.afternoon_status = "LATE", "PRESENT"
    elif status in SESSION_STATUSES:
        attendance.morning_status = attendance.afternoon_status = status
    else:   # HALF_DAY - which half is unknown
        attendance.morning_status = attendance.afternoon_status = None