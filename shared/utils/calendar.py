from datetime import date, timedelta

from django.db.models import Q

from apps.calendar.models import CalendarEvent, CalendarEventTarget, AcademicCalendarWeekendRule
from apps.school.models.school import Staff, Student, Section, Grade, Branch


def create_calendar_event(
    *,
    school,
    title,
    event_type,
    event_date,
    target_type,
    reference_id=None,
    description="",
    start_time=None,
    end_time=None,
    is_all_day=False,
    academic_year=None,
    branch=None,
    grade=None,
    sections=None,
    students=None,
    staffs=None,
):
    """
    Creates a calendar event and its targets.
    """
    if reference_id is not None:
        existing_event = CalendarEvent.objects.filter(
            event_type=event_type,
            reference_id=reference_id,
        ).first()

        if existing_event:
            return existing_event

    event = CalendarEvent.objects.create(
        school=school,
        title=title,
        description=description,
        event_type=event_type,
        event_date=event_date,
        start_time=start_time,
        end_time=end_time,
        is_all_day=is_all_day,
        reference_id=reference_id,
    )

    targets = []

    if target_type == CalendarEventTarget.TargetType.SCHOOL:

        targets.append(
            CalendarEventTarget(
                event=event,
                target_type=target_type,
                academic_year=academic_year,
            )
        )

    elif target_type == CalendarEventTarget.TargetType.BRANCH:

        targets.append(
            CalendarEventTarget(
                event=event,
                target_type=target_type,
                academic_year=academic_year,
                branch=branch,
            )
        )

    elif target_type == CalendarEventTarget.TargetType.GRADE:

        targets.append(
            CalendarEventTarget(
                event=event,
                target_type=target_type,
                academic_year=academic_year,
                branch=branch,
                grade=grade,
            )
        )

    elif target_type == CalendarEventTarget.TargetType.SECTION:

        for section in sections or []:

            targets.append(
                CalendarEventTarget(
                    event=event,
                    target_type=target_type,
                    academic_year=academic_year,
                    branch=branch,
                    grade=grade,
                    section=section,
                )
            )

    elif target_type == CalendarEventTarget.TargetType.STUDENT:

        for student in students or []:

            targets.append(
                CalendarEventTarget(
                    event=event,
                    target_type=target_type,
                    academic_year=student.academic_year,
                    branch=student.branch,
                    grade=student.grade,
                    section=student.section,
                    student=student,
                )
            )

    elif target_type == CalendarEventTarget.TargetType.STAFF:

        for staff in staffs or []:

            targets.append(
                CalendarEventTarget(
                    event=event,
                    target_type=target_type,
                    branch=staff.branch,
                    staff=staff,
                )
            )

    if targets:
        CalendarEventTarget.objects.bulk_create(targets)

    return event




def get_week_number(date_value):
    """
    1-7   -> week 1
    8-14  -> week 2
    15-21 -> week 3
    22-28 -> week 4
    29-31 -> week 5
    """
    return ((date_value.day - 1) // 7) + 1


def weekend_rule_applies(rule, date_value):
    day_name = date_value.strftime("%A").upper()

    if rule.day_of_week != day_name:
        return False

    if rule.rule_type == AcademicCalendarWeekendRule.RuleType.EVERY_WEEK:
        return True

    if rule.rule_type == AcademicCalendarWeekendRule.RuleType.SELECTED_WEEKS:
        return get_week_number(date_value) in (rule.week_numbers or [])

    return False


def is_working_day(calendar, date_value):
    """
    A date is a working day when:
    - It is inside the term date range
    - No active HOLIDAY covers it (single-day or multi-day)
    - No weekend rule applies
    An event on a holiday does NOT make it a working day.
    """

    if not (
        calendar.term.start_date
        <= date_value
        <= calendar.term.end_date
    ):
        return False

    holiday_exists = filter_events_on_date(
        CalendarEvent.objects.filter(
            calendar=calendar,
            event_type=CalendarEvent.EventType.HOLIDAY,
            status=CalendarEvent.Status.ACTIVE,
        ),
        date_value,
    ).exists()

    if holiday_exists:
        return False

    rules = AcademicCalendarWeekendRule.objects.filter(
        calendar=calendar,
        day_of_week=date_value.strftime("%A").upper(),
    )

    for rule in rules:
        if weekend_rule_applies(rule, date_value):
            return False

    return True









def validate_event_date(
    calendar,
    event_date,
    event_type,
    end_date=None,
    exclude_event_id=None,
):
    """
    Validate whether an event can be created/updated on the given dates.

    Rules:
    1. Start and end date must be inside the academic term.
    2. Only HOLIDAY can have an end_date (span more than one day).
    3. HOLIDAY can be created on any date inside the term.
    4. Other events CAN be on a holiday, but not on an applicable weekend rule.

    exclude_event_id is kept for backward compatibility (no longer needed).
    """

    last_date = end_date or event_date

    # --------------------------------------------------------
    # Range order
    # --------------------------------------------------------

    if last_date < event_date:
        return "End date cannot be before the start date."

    # --------------------------------------------------------
    # Only holidays span multiple days
    # --------------------------------------------------------

    if end_date and event_type != CalendarEvent.EventType.HOLIDAY:
        return "Only holidays can span more than one day."

    # --------------------------------------------------------
    # Term range
    # --------------------------------------------------------

    if not (
        calendar.term.start_date <= event_date
        and last_date <= calendar.term.end_date
    ):
        return "Event dates must be within the academic term."

    # --------------------------------------------------------
    # Holidays: allowed on any date in the term
    # --------------------------------------------------------

    if event_type == CalendarEvent.EventType.HOLIDAY:
        return None

    # --------------------------------------------------------
    # Other events: allowed on holidays, blocked on weekends
    # --------------------------------------------------------

    rules = AcademicCalendarWeekendRule.objects.filter(
        calendar=calendar,
        day_of_week=event_date.strftime("%A").upper(),
    )

    for rule in rules:
        if weekend_rule_applies(rule, event_date):
            return "Cannot create an event on a weekend."

    return None



def parse_event_date(event_date):
    """
    Convert YYYY-MM-DD string into date object.
    """

    if isinstance(event_date, date):
        return event_date

    try:
        return date.fromisoformat(event_date)
    except (TypeError, ValueError):
        return None


def build_event_targets(
    event,
    target_type,
    school,
    academic_year=None,
    data=None,
):
    """
    Build CalendarEventTarget objects.

    This keeps Create and Update target logic consistent.
    """

    data = data or {}

    targets = []

    # --------------------------------------------------------
    # SCHOOL
    # --------------------------------------------------------

    if target_type == CalendarEventTarget.TargetType.SCHOOL:

        targets.append(
            CalendarEventTarget(
                event=event,
                target_type=target_type,
                academic_year=academic_year,
            )
        )

    # --------------------------------------------------------
    # BRANCH
    # --------------------------------------------------------

    elif target_type == CalendarEventTarget.TargetType.BRANCH:

        branch_ids = data.get("branch_ids", [])

        branches = Branch.objects.filter(
            school=school,
            id__in=branch_ids,
        )

        for branch in branches:
            targets.append(
                CalendarEventTarget(
                    event=event,
                    target_type=target_type,
                    academic_year=academic_year,
                    branch=branch,
                )
            )

    # --------------------------------------------------------
    # GRADE
    # --------------------------------------------------------

    elif target_type == CalendarEventTarget.TargetType.GRADE:

        grade_ids = data.get("grade_ids", [])

        grades = Grade.objects.filter(
            school=school,
            id__in=grade_ids,
        )

        for grade in grades:
            targets.append(
                CalendarEventTarget(
                    event=event,
                    target_type=target_type,
                    academic_year=academic_year,
                    grade=grade,
                )
            )

    # --------------------------------------------------------
    # SECTION
    # --------------------------------------------------------

    elif target_type == CalendarEventTarget.TargetType.SECTION:

        section_ids = data.get("section_ids", [])

        sections = Section.objects.select_related(
            "grade",
            "branch",
        ).filter(
            grade__school=school,
            id__in=section_ids,
        )

        for section in sections:
            targets.append(
                CalendarEventTarget(
                    event=event,
                    target_type=target_type,
                    academic_year=academic_year,
                    branch=section.branch,
                    grade=section.grade,
                    section=section,
                )
            )

    # --------------------------------------------------------
    # STUDENT
    # --------------------------------------------------------

    elif target_type == CalendarEventTarget.TargetType.STUDENT:

        student_ids = data.get("student_ids", [])

        students = Student.objects.select_related(
            "academic_year",
            "branch",
            "grade",
            "section",
        ).filter(
            school=school,
            id__in=student_ids,
        )

        for student in students:
            targets.append(
                CalendarEventTarget(
                    event=event,
                    target_type=target_type,
                    academic_year=student.academic_year,
                    branch=student.branch,
                    grade=student.grade,
                    section=student.section,
                    student=student,
                )
            )

    # --------------------------------------------------------
    # STAFF
    # --------------------------------------------------------

    elif target_type == CalendarEventTarget.TargetType.STAFF:

        staff_ids = data.get("staff_ids", [])

        staffs = Staff.objects.select_related(
            "branch",
        ).filter(
            school=school,
            id__in=staff_ids,
        )

        for staff in staffs:
            targets.append(
                CalendarEventTarget(
                    event=event,
                    target_type=target_type,
                    branch=staff.branch,
                    staff=staff,
                )
            )

    return targets


def filter_events_on_date(events, date_value):
    """
    Events active on date_value:
    a single-day event on that date, or a multi-day event covering it.
    """
    return events.filter(
        Q(event_date=date_value, end_date__isnull=True)
        | Q(event_date__lte=date_value, end_date__gte=date_value)
    )


def filter_events_in_range(events, from_date=None, to_date=None):
    """
    Events that overlap from_date..to_date (either side optional).
    Overlap = starts on/before the range end AND ends on/after the range start.
    A single-day event "ends" on its event_date.
    """
    if to_date:
        events = events.filter(event_date__lte=to_date)

    if from_date:
        events = events.filter(
            Q(end_date__gte=from_date)
            | Q(end_date__isnull=True, event_date__gte=from_date)
        )

    return events


def get_term_working_days(calendar, from_date=None, to_date=None, include_dates=False):
    """
    calendar   : AcademicCalendar (its term gives the date range)
    from_date  : optional, count from this date (clipped to the term)
    to_date    : optional, count up to this date (clipped to the term),
                 e.g. today -> "working days so far"
    """
    term = calendar.term

    start = max(term.start_date, from_date) if from_date else term.start_date
    end = min(term.end_date, to_date) if to_date else term.end_date

    empty = {
        "start_date": start,
        "end_date": end,
        "total_days": 0,
        "working_days": 0,
        "weekend_days": 0,
        "holiday_days": 0,
    }

    if start > end:
        return {**empty, **({"dates": [], "holidays": []} if include_dates else {})}

    # ---------- holidays overlapping the range (one query) ----------
    holiday_events = list(
        filter_events_in_range(
            CalendarEvent.objects.filter(
                calendar=calendar,
                event_type=CalendarEvent.EventType.HOLIDAY,
                status=CalendarEvent.Status.ACTIVE,
            ),
            start,
            end,
        ).values("title", "event_date", "end_date")
    )

    holiday_titles = {}            # date -> title
    for event in holiday_events:
        last = event["end_date"] or event["event_date"]
        day = max(event["event_date"], start)
        while day <= min(last, end):
            holiday_titles.setdefault(day, event["title"])
            day += timedelta(days=1)

    # ---------- weekend rules (one query) ----------
    rules = list(AcademicCalendarWeekendRule.objects.filter(calendar=calendar))

    working_dates = []
    weekend_days = 0
    holiday_days = 0
    total_days = 0

    day = start
    while day <= end:
        total_days += 1

        if day in holiday_titles:
            # a holiday wins even if it falls on a weekend
            holiday_days += 1
        elif any(weekend_rule_applies(rule, day) for rule in rules):
            weekend_days += 1
        else:
            working_dates.append(day)

        day += timedelta(days=1)

    result = {
        "start_date": start,
        "end_date": end,
        "total_days": total_days,
        "working_days": len(working_dates),
        "weekend_days": weekend_days,
        "holiday_days": holiday_days,
    }

    if include_dates:
        result["dates"] = working_dates
        result["holidays"] = [
            {"date": holiday_date, "title": title}
            for holiday_date, title in sorted(holiday_titles.items())
        ]

    return result
