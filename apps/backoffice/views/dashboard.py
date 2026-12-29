from datetime import date
from decimal import Decimal

from django.db.models import Count, DecimalField, F, Q, Sum, Value, Avg, Max, Min, ExpressionWrapper
from django.db.models.functions import Coalesce, TruncMonth
from django.utils.dateparse import parse_date

from apps.activities.models import Activities
from apps.attendance.models import Leave, StudentAttendance, LeaveDay, StaffAttendance
from apps.bulletin.models import Bulletin
from apps.calendar.models import CalendarEvent, AcademicCalendarHoliday, AcademicCalendar
from apps.core.models import UserRoles, Permissions
from apps.edutainment.models import Feed
from apps.examination.models import Examination, ExaminationResult, ExaminationSchedule
from apps.fee.models import StudentFee, StudentFeePayment, FeeInstallment
from apps.ptm.models import ParentTeacherMeeting
from apps.school.models.school import AcademicYear, Staff, Student, SchoolBanner, StaffDocument, Grade, SchoolDocument, \
    Section

import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.homework.models import Homework, HomeworkSubmission
from apps.timetable.models import TimetableEntry, Timetable
from apps.transport.models import Trip, RouteStop, TripStopStatus, Vehicle, Route, StudentTransport, VehicleAssignment
from shared.helpers import get_user_permissions
from shared.helpers.family_zone import parse_uuid
from shared.mixins import CustomResponse
from shared.permissions import HasPermission
from shared.utils.calendar import filter_events_in_range, get_term_working_days
from shared.utils.logger import application_logger

# =====================================================================
#  CONSTANTS
# =====================================================================

# settings.TIME_ZONE is UTC; "today", "this week" and "this month" are school-local.
SCHOOL_TIME_ZONE = ZoneInfo("Asia/Kolkata")

TREND_MONTHS = 6
UPCOMING_EVENTS_LIMIT = 5
SCHOOL_UPDATES_LIMIT = 5
BIRTHDAY_WINDOW_DAYS = 7
FEATURED_ARTICLES_LIMIT = 3


PRESENT_STATUSES = [
    StudentAttendance.AttendanceStatus.PRESENT,
    StudentAttendance.AttendanceStatus.LATE,
    StudentAttendance.AttendanceStatus.HALF_DAY,
]

UNPAID_FEE_STATUSES = [
    StudentFee.Status.PENDING,
    StudentFee.Status.PARTIAL,
    StudentFee.Status.OVERDUE,
]

ZERO = Decimal("0")
MONEY = DecimalField(max_digits=14, decimal_places=2)


# =====================================================================
#  DATE HELPERS
# =====================================================================
def get_school_now():
    return timezone.now().astimezone(SCHOOL_TIME_ZONE)


def get_greeting(now):
    if now.hour < 12:
        return "Good Morning"

    if now.hour < 17:
        return "Good Afternoon"

    return "Good Evening"


def month_start(day, months_back=0):
    year = day.year
    month = day.month - months_back

    while month <= 0:
        month += 12
        year -= 1

    return date(year, month, 1)


def next_month_start(first_day):
    if first_day.month == 12:
        return date(first_day.year + 1, 1, 1)

    return date(first_day.year, first_day.month + 1, 1)


def local_start(day):
    """
    Aware datetime for 00:00 school time, for DateTimeField filters.
    """
    return datetime.combine(day, time.min, tzinfo=SCHOOL_TIME_ZONE)


def percent_change(current, previous):
    if not previous:
        return None

    return round(float((Decimal(current) - Decimal(previous)) * 100 / Decimal(previous)), 1)


def to_float(value):
    return float(value or 0)


def get_current_academic_year(school, today):
    academic_years = AcademicYear.objects.filter(
        school=school,
        status=AcademicYear.Status.ACTIVE,
    )

    return (
        academic_years.filter(
            start_date__lte=today,
            end_date__gte=today,
        ).order_by("-start_date").first()
        or academic_years.order_by("-start_date").first()
    )


def next_birthday(date_of_birth, today):
    """
    Next birthday on or after today (29 Feb -> 28 Feb in non-leap years).
    """
    for year in (today.year, today.year + 1):
        try:
            birthday = date_of_birth.replace(year=year)
        except ValueError:
            birthday = date(year, 2, 28)

        if birthday >= today:
            return birthday

    return None


# =====================================================================
#  SECTION BUILDERS
# =====================================================================
def build_count_card(queryset, today, months):
    """
    Cumulative count card (students / teaching staff) using created_at.
    """
    current = queryset.count()

    month_starts = [month_start(today, back) for back in range(months - 1, -1, -1)]

    trend = []

    for first_day in month_starts:
        end = local_start(next_month_start(first_day))
        trend.append(queryset.filter(created_at__lt=end).count())

    last_month_total = queryset.filter(
        created_at__lt=local_start(month_start(today)),
    ).count()

    return {
        "value": current,
        "change_percentage": percent_change(current, last_month_total),
        "trend": trend,
    }


def build_attendance_card(school, today, months):
    first_month = month_start(today, months - 1)

    rows = {
        row["month"]: row
        for row in StudentAttendance.objects.filter(
            school=school,
            attendance_date__gte=first_month,
            attendance_date__lte=today,
        ).annotate(
            month=TruncMonth("attendance_date"),
        ).values(
            "month",
        ).annotate(
            marked=Count("id"),
            present=Count("id", filter=Q(status__in=PRESENT_STATUSES)),
        )
    }

    trend = []

    for back in range(months - 1, -1, -1):
        first_day = month_start(today, back)
        row = rows.get(first_day)

        trend.append(
            round(row["present"] * 100 / row["marked"], 1)
            if row and row["marked"]
            else None
        )

    current = trend[-1]
    previous = trend[-2] if len(trend) > 1 else None

    return {
        "value": current,
        "change_points": (
            round(current - previous, 1)
            if current is not None and previous is not None
            else None
        ),
        "trend": trend,
    }


def build_fee_card(school, academic_year, today, months):
    payments = StudentFeePayment.objects.filter(
        school=school,
        is_cancelled=False,
    )

    if academic_year:
        payments = payments.filter(student_fee__student__academic_year=academic_year)

    collected = payments.aggregate(
        total=Coalesce(Sum("amount"), Value(ZERO), output_field=MONEY),
    )["total"]

    first_month = month_start(today, months - 1)

    monthly = {
        row["month"].date() if isinstance(row["month"], datetime) else row["month"]: row["total"]
        for row in payments.filter(
            payment_date__gte=local_start(first_month),
        ).annotate(
            month=TruncMonth("payment_date", tzinfo=SCHOOL_TIME_ZONE),
        ).values(
            "month",
        ).annotate(
            total=Sum("amount"),
        )
    }

    trend = [
        to_float(monthly.get(month_start(today, back)))
        for back in range(months - 1, -1, -1)
    ]

    return {
        "value": to_float(collected),
        "this_month": trend[-1],
        "change_percentage": percent_change(trend[-1], trend[-2]) if len(trend) > 1 else None,
        "trend": trend,
    }


def build_weekly_attendance(school, today):
    """
    Mon..today of the current week, compared with the same days last week.
    """
    week_start = today - timedelta(days=today.weekday())
    last_week_start = week_start - timedelta(days=7)

    rows = {
        row["attendance_date"]: row
        for row in StudentAttendance.objects.filter(
            school=school,
            attendance_date__gte=last_week_start,
            attendance_date__lte=today,
        ).values(
            "attendance_date",
        ).annotate(
            marked=Count("id"),
            present=Count("id", filter=Q(status__in=PRESENT_STATUSES)),
        )
    }

    def summarize(start, end):
        marked = present = 0
        days = []

        current = start

        while current <= end:
            row = rows.get(current)

            if row and row["marked"]:
                marked += row["marked"]
                present += row["present"]
                days.append({
                    "date": current,
                    "day": current.strftime("%a"),
                    "percentage": round(row["present"] * 100 / row["marked"], 1),
                    "present": row["present"],
                    "marked": row["marked"],
                })

            current += timedelta(days=1)

        average = round(present * 100 / marked, 1) if marked else None

        return days, average

    days, average = summarize(week_start, today)
    _, last_week_average = summarize(last_week_start, last_week_start + (today - week_start))

    best_day = max(days, key=lambda item: item["percentage"]) if days else None

    return {
        "week_start": week_start,
        "days": days,
        "average": average,
        "change_points": (
            round(average - last_week_average, 1)
            if average is not None and last_week_average is not None
            else None
        ),
        "best_day": best_day,
    }


def build_fee_overview(school, academic_year, today):
    fees = StudentFee.objects.filter(
        school=school,
    ).exclude(
        status=StudentFee.Status.WAIVED,
    )

    if academic_year:
        fees = fees.filter(student__academic_year=academic_year)

    totals = fees.aggregate(
        total=Coalesce(
            Sum(F("total_amount") - F("concession_amount") + F("late_fee")),
            Value(ZERO),
            output_field=MONEY,
        ),
        collected=Coalesce(Sum("paid_amount"), Value(ZERO), output_field=MONEY),
    )

    total = totals["total"]
    collected = totals["collected"]
    pending = max(total - collected, ZERO)

    overdue = fees.filter(
        status__in=UNPAID_FEE_STATUSES,
        due_date__lt=today,
    )

    return {
        "academic_year": {
            "id": str(academic_year.id),
            "name": academic_year.name,
        } if academic_year else None,
        "total": to_float(total),
        "collected": to_float(collected),
        "pending": to_float(pending),
        "collected_percentage": round(float(collected * 100 / total), 1) if total else 0,
        "pending_percentage": round(float(pending * 100 / total), 1) if total else 0,
        "overdue_fees_count": overdue.count(),
        "overdue_students_count": overdue.values("student_id").distinct().count(),
    }


def _is_leap(year):
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _birthday_filter(target_days):
    """
    DB filter: date_of_birth month/day falls on any of target_days.
    29 Feb birthdays are celebrated on 28 Feb in non-leap years.
    """
    condition = Q()

    for day in target_days:
        condition |= Q(date_of_birth__month=day.month, date_of_birth__day=day.day)

        if day.month == 2 and day.day == 28 and not _is_leap(day.year):
            condition |= Q(date_of_birth__month=2, date_of_birth__day=29)

    return condition


def _celebration_day(date_of_birth, target_days):
    """Which of target_days this date of birth is celebrated on (or None)."""
    for day in target_days:
        if (date_of_birth.month, date_of_birth.day) == (day.month, day.day):
            return day
        if (
            (date_of_birth.month, date_of_birth.day) == (2, 29)
            and (day.month, day.day) == (2, 28)
            and not _is_leap(day.year)
        ):
            return day
    return None


def build_birthdays(school, today):

    yesterday = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)
    target_days = [yesterday, today, tomorrow]

    labels = {
        yesterday: "YESTERDAY",
        today: "TODAY",
        tomorrow: "TOMORROW",
    }

    birthday_filter = _birthday_filter(target_days)

    people = []

    # --------------------------------------------------
    # Students (only the matching rows are loaded)
    # --------------------------------------------------

    students = Student.objects.filter(
        birthday_filter,
        school=school,
        status=Student.Status.ACTIVE,
        date_of_birth__isnull=False,
    ).select_related(
        "grade",
        "section",
    ).only(
        "id",
        "name",
        "date_of_birth",
        "photo_url",
        "grade__name",
        "section__name",
    )

    for student in students:

        birthday = _celebration_day(student.date_of_birth, target_days)

        if birthday is None:
            continue

        people.append({
            "type": "STUDENT",
            "id": str(student.id),
            "name": student.name,
            "image": student.photo_url,
            "subtitle": " ".join(
                part for part in [
                    student.grade.name if student.grade_id else None,
                    student.section.name if student.section_id else None,
                ] if part
            ),
            "birthday": birthday,
            "turns": birthday.year - student.date_of_birth.year,
            "day": labels[birthday],
        })

    # --------------------------------------------------
    # Staff
    # --------------------------------------------------

    staff_members = Staff.objects.filter(
        birthday_filter,
        school=school,
        status=Staff.Status.ACTIVE,
        date_of_birth__isnull=False,
    ).only(
        "id",
        "name",
        "date_of_birth",
        "profile_image",
        "staff_type",
        "department",
    )

    for staff in staff_members:

        birthday = _celebration_day(staff.date_of_birth, target_days)

        if birthday is None:
            continue

        people.append({
            "type": "STAFF",
            "id": str(staff.id),
            "name": staff.name,
            "image": staff.profile_image,
            "subtitle": staff.department or staff.get_staff_type_display(),
            "birthday": birthday,
            "turns": None,
            "day": labels[birthday],
        })

    people.sort(key=lambda item: (item["type"] != "STUDENT", item["name"]))

    grouped = {
        "yesterday": [p for p in people if p["day"] == "YESTERDAY"],
        "today": [p for p in people if p["day"] == "TODAY"],
        "tomorrow": [p for p in people if p["day"] == "TOMORROW"],
    }

    return {
        "total": len(people),
        "yesterday_count": len(grouped["yesterday"]),
        "today_count": len(grouped["today"]),
        "tomorrow_count": len(grouped["tomorrow"]),
        **grouped,
    }


def build_upcoming_events(school, today):
    # upcoming OR currently running (a multi-day holiday that started earlier)
    events = CalendarEvent.objects.filter(
        Q(event_date__gte=today) | Q(end_date__gte=today),
        school=school,
        status=CalendarEvent.Status.ACTIVE,
    ).order_by(
        "event_date",
        "start_time",
    )[:UPCOMING_EVENTS_LIMIT]

    return [
        {
            "id": str(event.id),
            "title": event.title,
            "event_type": event.event_type,
            "event_date": event.event_date,
            "end_date": event.end_date,
            "start_time": event.start_time.strftime("%H:%M") if event.start_time else None,
            "end_time": event.end_time.strftime("%H:%M") if event.end_time else None,
            "is_all_day": event.is_all_day,
            # 0 while the event is running
            "days_until": max((event.event_date - today).days, 0),
            "color": event.color,
            "icon": event.icon,
        }
        for event in events
    ]


def build_school_updates(school):
    bulletins = Bulletin.objects.filter(
        school=school,
        status=Bulletin.Status.PUBLISHED,
        is_active=True,
    ).order_by(
        "-is_pinned",
        "-created_at",
    )[:SCHOOL_UPDATES_LIMIT]

    return [
        {
            "id": str(bulletin.id),
            "title": bulletin.title,
            "summary": bulletin.summary,
            "priority": bulletin.priority,
            "is_pinned": bulletin.is_pinned,
            "created_at": bulletin.created_at,
        }
        for bulletin in bulletins
    ]


def build_action_items(school, today, fee_overview):
    """
    "A little focus goes a long way" - pending work derived from live data.
    """
    items = []

    pending_leaves = Leave.objects.filter(
        school=school,
        status=Leave.LeaveStatus.PENDING,
    )

    pending_leave_count = pending_leaves.count()

    if pending_leave_count:
        overdue_leaves = pending_leaves.filter(start_date__lte=today).count()

        items.append({
            "type": "LEAVE_APPROVALS",
            "title": "Approve leave requests",
            "count": pending_leave_count,
            "priority": "HIGH",
            "due": "OVERDUE" if overdue_leaves else "TODAY",
        })

    if fee_overview["overdue_students_count"]:
        items.append({
            "type": "FEE_DEFAULTERS",
            "title": "Review fee defaulters",
            "count": fee_overview["overdue_students_count"],
            "priority": "HIGH",
            "due": "TODAY",
        })

    draft_ptms = ParentTeacherMeeting.objects.filter(
        school=school,
        status=ParentTeacherMeeting.Status.DRAFT,
        meeting_date__gte=today,
    ).order_by("meeting_date")

    next_draft_ptm = draft_ptms.first()

    if next_draft_ptm:
        items.append({
            "type": "PTM_CONFIRMATION",
            "title": "Confirm PTM schedule",
            "count": draft_ptms.count(),
            "priority": "MEDIUM",
            "due": next_draft_ptm.meeting_date,
            "days_until": (next_draft_ptm.meeting_date - today).days,
        })

    return items


def build_insights(school, today, weekly_attendance, fee_overview):
    insights = []

    # Biggest day-over-day attendance drop this week
    days = weekly_attendance["days"]
    biggest_drop = None

    for previous, current in zip(days, days[1:]):
        drop = round(previous["percentage"] - current["percentage"], 1)

        if drop > 0 and (biggest_drop is None or drop > biggest_drop[0]):
            biggest_drop = (drop, current)

    if biggest_drop:
        insights.append({
            "type": "ATTENDANCE_DIP",
            "title": f"Attendance dipped {biggest_drop[0]} pp on {biggest_drop[1]['date'].strftime('%A')}",
            "action": "Review attendance",
        })

    if fee_overview["overdue_fees_count"]:
        insights.append({
            "type": "FEE_REMINDERS",
            "title": f"{fee_overview['overdue_fees_count']} fee reminders are due",
            "action": "Send reminders",
        })

    next_ptm = ParentTeacherMeeting.objects.filter(
        school=school,
        status=ParentTeacherMeeting.Status.SCHEDULED,
        meeting_date__gte=today,
    ).order_by("meeting_date", "start_time").first()

    if next_ptm:
        days_until = (next_ptm.meeting_date - today).days

        insights.append({
            "type": "UPCOMING_PTM",
            "title": (
                "Parent-Teacher Meeting is today"
                if days_until == 0
                else f"Parent-Teacher Meeting is in {days_until} days"
            ),
            "action": "View event details",
            "ptm_id": str(next_ptm.id),
        })

    return insights


def build_calendar_video(today):
    """
    "School Announcements & Media" card = Family Life Skills Calendar.
    Today's activity; if none today, the next upcoming one; else None.
    Activities has no SoftDeleteManager -> filter is_deleted by hand.
    """

    activities = Activities.objects.filter(
        is_deleted=False,
    )

    activity = (
        activities.filter(date=today).first()
        or activities.filter(date__gt=today).order_by("date").first()
    )

    if activity is None:
        return None

    return {
        "id": str(activity.id),
        "date": activity.date,
        "is_today": activity.date == today,
        "title": activity.title,
        "theme": activity.theme,
        "prompt": activity.prompt,
        "benefit": activity.benefit,
        "description": activity.description,
        "image": activity.image,
        "youtube_video_url": activity.youtube_video_url,
        "source": "Family Life Skills Calendar",
    }


def build_featured_articles(school, today):
    """
    "NEW ARTICLE" card (with the slide dots) = latest published edutainment feeds
    for this school: global feeds (school_id NULL) + this school's own,
    minus feeds this school rejected, posted on or before today.
    """

    feeds = Feed.objects.filter(
        Q(school_id__isnull=True) | Q(school_id=school.id),
        status=Feed.FeedStatus.PUBLISHED,
        posting_date__lte=today,
        is_deleted=False,
    ).exclude(
        rejected_school_ids__contains=[str(school.id)],
    ).order_by(
        "-posting_date",
        "-created_at",
    )[:FEATURED_ARTICLES_LIMIT]

    return [
        {
            "id": str(feed.id),
            "heading": feed.heading,
            "description": feed.description,
            "image": feed.image,
            "feed_type": feed.feed_type,
            "category": feed.f_category,
            "posting_date": feed.posting_date,
            "is_new": (today - feed.posting_date).days <= 7,
        }
        for feed in feeds
    ]

def build_banners(school, branch_id=None):
    """
    Active ADMIN_DASHBOARD banners for the dashboard header, newest first.
    branch_id given -> whole-school banners + that branch's banners.
    No branch_id    -> all active dashboard banners of the school.
    """

    banners = SchoolBanner.objects.filter(
        school=school,
        placement=SchoolBanner.Placement.ADMIN_DASHBOARD,
        is_active=True,
    ).select_related(
        "branch",
    )

    if branch_id:
        banners = banners.filter(
            Q(branch__isnull=True) | Q(branch_id=branch_id)
        )

    banners = banners.order_by("-created_at")

    return [
        {
            "id": str(banner.id),
            "image": banner.image,
            "placement": banner.placement,
            "branch": (
                {"id": str(banner.branch.id), "name": banner.branch.name}
                if banner.branch
                else None
            ),
        }
        for banner in banners
    ]

# =====================================================================
#  MAIN DASHBOARD
# =====================================================================
class SchoolDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "dashboard.view"

    def get(self, request):

        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        now = get_school_now()
        today = now.date()

        try:
            academic_year = get_current_academic_year(school, today)

            # --------------------------------------------------
            # KPI CARDS
            # --------------------------------------------------

            students = Student.objects.filter(
                school=school,
                status=Student.Status.ACTIVE,
            )

            if academic_year:
                students = students.filter(academic_year=academic_year)

            teaching_staff = Staff.objects.filter(
                school=school,
                status=Staff.Status.ACTIVE,
                staff_type=Staff.StaffType.TEACHER,
            )

            fee_overview = build_fee_overview(school, academic_year, today)
            weekly_attendance = build_weekly_attendance(school, today)


            # --------------------------------------------------
            # HEADER
            # --------------------------------------------------

            user = request.user

            role_names = list(
                UserRoles.objects.filter(
                    user=user,
                ).values_list("role__role_name", flat=True)
            )

            full_name = " ".join(
                part for part in [user.first_name, user.last_name] if part
            )

            data = {
                "greeting": get_greeting(now),
                "date": today,
                "time": now.strftime("%H:%M"),
                "user": {
                    "id": str(user.id),
                    "name": full_name if full_name else None,
                    "roles": role_names,
                },
                "school": {
                    "id": str(school.id),
                    "name": school.name,
                    "code": school.code,
                    "logo": school.logo,
                },
                "academic_year": {
                    "id": str(academic_year.id),
                    "name": academic_year.name,
                    "start_date": academic_year.start_date,
                    "end_date": academic_year.end_date,
                } if academic_year else None,
                "school_updates": build_school_updates(school),
                "banners": build_banners(
                    school,
                    parse_uuid(request.headers.get("X-Branch-Id")),
                ),
                "stats": {
                    "total_students": build_count_card(students, today, TREND_MONTHS),
                    "teaching_staff": build_count_card(teaching_staff, today, TREND_MONTHS),
                    "attendance": build_attendance_card(school, today, TREND_MONTHS),
                    "fees_collected": build_fee_card(school, academic_year, today, TREND_MONTHS),
                },
                "birthdays": build_birthdays(school, today),
                "weekly_attendance": weekly_attendance,
                "fee_overview": fee_overview,
                "upcoming_events": build_upcoming_events(school, today),
                "calendar_video": build_calendar_video(today),
                "action_items": build_action_items(school, today, fee_overview),
                "insights": build_insights(school, today, weekly_attendance, fee_overview),
            }

            application_logger.info(
                "dashboard_fetched",
                school_id=str(school.id),
                requested_by=str(user.id),
            )

            return CustomResponse.successResponse(
                data=data,
                description="Dashboard fetched successfully.",
            )

        except Exception:
            application_logger.exception(
                "dashboard_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )

            return CustomResponse.errorResponse(
                description="Unable to fetch dashboard.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )







# Mini bar charts on the cards: last N weeks, oldest first
TREND_WEEKS = 8

RESPONDED_STATUSES = [
    HomeworkSubmission.Status.SUBMITTED,
    HomeworkSubmission.Status.CHECKED,
]


# =====================================================================
#  HELPERS
# =====================================================================
def get_school_today():
    return timezone.now().astimezone(SCHOOL_TIME_ZONE).date()





def week_buckets(today, weeks):
    """
    [(week_start, week_end), ...] for the last N weeks (Mon-Sun), oldest first.
    """
    this_week_start = today - timedelta(days=today.weekday())

    return [
        (
            this_week_start - timedelta(weeks=back),
            this_week_start - timedelta(weeks=back) + timedelta(days=6),
        )
        for back in range(weeks - 1, -1, -1)
    ]


def bucket_dates(values, buckets):
    """
    Counts dates into week buckets.
    """
    counts = [0] * len(buckets)

    for value in values:
        if isinstance(value, datetime):
            value = value.astimezone(SCHOOL_TIME_ZONE).date()

        for index, (start, end) in enumerate(buckets):
            if start <= value <= end:
                counts[index] += 1
                break

    return counts





# =====================================================================
#  HOMEWORK DASHBOARD
# =====================================================================
class HomeworkDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "homework.view"

    def get(self, request):

        school = request.school
        branch_id = request.headers.get("X-Branch-Id")

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        if branch_id:
            try:
                branch_id = uuid.UUID(str(branch_id))
            except (ValueError, TypeError, AttributeError):
                return CustomResponse.errorResponse(
                    description="Invalid branch ID."
                )

        today = get_school_today()
        week_start = today - timedelta(days=today.weekday())
        week_end = week_start + timedelta(days=6)

        try:
            academic_year = get_current_academic_year(school, today)

            if academic_year is None:
                return CustomResponse.errorResponse(
                    description="No active academic year found."
                )

            # --------------------------------------------------
            # BASE QUERYSETS (published homework, this academic year)
            # --------------------------------------------------

            homeworks = Homework.objects.filter(
                school=school,
                academic_year=academic_year,
                status=Homework.Status.PUBLISHED,
            )

            if branch_id:
                homeworks = homeworks.filter(branch_id=branch_id)

            submissions = HomeworkSubmission.objects.filter(
                homework__in=homeworks,
            )

            # --------------------------------------------------
            # CARDS
            # --------------------------------------------------

            total_assigned = homeworks.count()

            # Due this week and not yet past due
            active = homeworks.filter(
                due_date__gte=today,
                due_date__lte=week_end,
            )

            responded = submissions.filter(
                status__in=RESPONDED_STATUSES,
            )

            # Not submitted, due date not passed yet
            pending = submissions.filter(
                status=HomeworkSubmission.Status.PENDING,
                homework__due_date__gte=today,
            )

            # Not submitted, due date passed
            overdue = submissions.filter(
                status=HomeworkSubmission.Status.PENDING,
                homework__due_date__lt=today,
            )

            response_counts = submissions.aggregate(
                checked=Count("id", filter=Q(status=HomeworkSubmission.Status.CHECKED)),
                awaiting_review=Count("id", filter=Q(status=HomeworkSubmission.Status.SUBMITTED)),
            )

            # --------------------------------------------------
            # WEEKLY TRENDS (mini bar charts)
            # --------------------------------------------------

            buckets = week_buckets(today, TREND_WEEKS)
            trend_start = buckets[0][0]

            trends = {
                "total_assigned": bucket_dates(
                    homeworks.filter(
                        assigned_date__gte=trend_start,
                    ).values_list("assigned_date", flat=True),
                    buckets,
                ),
                "active": bucket_dates(
                    homeworks.filter(
                        due_date__gte=trend_start,
                        due_date__lte=week_end,
                    ).values_list("due_date", flat=True),
                    buckets,
                ),
                "submitted": bucket_dates(
                    responded.filter(
                        submitted_at__gte=local_start(trend_start),
                    ).values_list("submitted_at", flat=True),
                    buckets,
                ),
                "pending": bucket_dates(
                    submissions.filter(
                        status=HomeworkSubmission.Status.PENDING,
                        homework__due_date__gte=trend_start,
                        homework__due_date__lte=week_end,
                    ).values_list("homework__due_date", flat=True),
                    buckets,
                ),
                "overdue": bucket_dates(
                    overdue.filter(
                        homework__due_date__gte=trend_start,
                    ).values_list("homework__due_date", flat=True),
                    buckets,
                ),
            }

            # --------------------------------------------------
            # ASSIGNMENTS BY SUBJECT
            # --------------------------------------------------

            subject_rows = list(
                homeworks.values(
                    "subject_id",
                    "subject__name",
                ).annotate(
                    total=Count("id"),
                ).order_by(
                    "-total",
                    "subject__name",
                )
            )

            max_total = subject_rows[0]["total"] if subject_rows else 0

            by_subject = [
                {
                    "subject": {
                        "id": str(row["subject_id"]),
                        "name": row["subject__name"],
                    },
                    "count": row["total"],
                    "percentage": round(row["total"] * 100 / total_assigned, 1) if total_assigned else 0,
                    # bar width relative to the top subject
                    "bar_percentage": round(row["total"] * 100 / max_total, 1) if max_total else 0,
                }
                for row in subject_rows
            ]

            # --------------------------------------------------
            # RESPONSE
            # --------------------------------------------------

            data = {
                "date": today,
                "week_start": week_start,
                "week_end": week_end,
                "academic_year": {
                    "id": str(academic_year.id),
                    "name": academic_year.name,
                },
                "branch_id": str(branch_id) if branch_id else None,
                "stats": {
                    "total_assigned": {
                        "value": total_assigned,
                        "label": "This academic year",
                        "trend": trends["total_assigned"],
                    },
                    "active": {
                        "value": active.count(),
                        "label": "Due this week",
                        "trend": trends["active"],
                    },
                    "submitted": {
                        "value": responded.count(),
                        "label": "Student responses",
                        "checked": response_counts["checked"],
                        "awaiting_review": response_counts["awaiting_review"],
                        "trend": trends["submitted"],
                    },
                    "pending": {
                        "value": pending.count(),
                        "label": "Awaiting submission",
                        "trend": trends["pending"],
                    },
                    "overdue": {
                        "value": overdue.count(),
                        "label": "Past due date",
                        "homeworks": overdue.values("homework_id").distinct().count(),
                        "trend": trends["overdue"],
                    },
                },
                "assignments_by_subject": by_subject,
            }

            application_logger.info(
                "homework_dashboard_fetched",
                school_id=str(school.id),
                branch_id=str(branch_id) if branch_id else None,
                academic_year_id=str(academic_year.id),
                total_assigned=total_assigned,
                requested_by=str(request.user.id),
            )

            return CustomResponse.successResponse(
                data=data,
                description="Homework dashboard fetched successfully.",
            )

        except Exception:
            application_logger.exception(
                "homework_dashboard_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )

            return CustomResponse.errorResponse(
                description="Unable to fetch homework dashboard.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )



LEAVE_PREVIEW_LIMIT = 2

STAFF_PRESENT_STATUSES = [
    StaffAttendance.AttendanceStatus.PRESENT,
    StaffAttendance.AttendanceStatus.LATE,
    StaffAttendance.AttendanceStatus.HALF_DAY,
]


def get_daypart_greeting(now):
    if now.hour < 12:
        return "Good morning"
    if now.hour < 17:
        return "Good afternoon"
    return "Good evening"


def initials(name):
    parts = [part for part in (name or "").split() if part]
    return "".join(part[0] for part in parts[:2]).upper() or None


def percent(part, whole):
    return round(part * 100 / whole) if whole else 0


# ---------------------------------------------------------------------
# School today: students + staff present
# ---------------------------------------------------------------------
def build_school_today(school, academic_year, today):
    students = Student.objects.filter(
        school=school,
        status=Student.Status.ACTIVE,
    )

    if academic_year:
        students = students.filter(academic_year=academic_year)

    total_students = students.count()

    student_attendance = StudentAttendance.objects.filter(
        school=school,
        attendance_date=today,
        student__in=students,
    ).aggregate(
        marked=Count("id"),
        present=Count("id", filter=Q(status__in=PRESENT_STATUSES)),
    )

    staff = Staff.objects.filter(
        school=school,
        status=Staff.Status.ACTIVE,
    )

    total_staff = staff.count()

    staff_attendance = StaffAttendance.objects.filter(
        school=school,
        attendance_date=today,
        staff__in=staff,
    ).aggregate(
        marked=Count("id"),
        present=Count("id", filter=Q(status__in=STAFF_PRESENT_STATUSES)),
    )

    students_present = student_attendance["present"]
    staff_present = staff_attendance["present"]

    return {
        "date": today,
        # Headline chip: "96% present" = students present today
        "present_percentage": percent(students_present, total_students),
        "students": {
            "present": students_present,
            "total": total_students,
            "percentage": percent(students_present, total_students),
            "marked": student_attendance["marked"],
            # False before any class has marked attendance today
            "attendance_marked": student_attendance["marked"] > 0,
        },
        "staff": {
            "present": staff_present,
            "total": total_staff,
            "percentage": percent(staff_present, total_staff),
            "marked": staff_attendance["marked"],
            "attendance_marked": staff_attendance["marked"] > 0,
        },
    }


# ---------------------------------------------------------------------
# Leave requests: pending STAFF leaves wait for the principal
# ---------------------------------------------------------------------
def build_leave_requests(school, today):
    pending = (
        Leave.objects
        .filter(
            school=school,
            applicant_type=Leave.ApplicantType.STAFF,
            status=Leave.LeaveStatus.PENDING,
            staff__isnull=False,
        )
        .select_related("staff")
        .order_by("start_date", "created_at")
    )

    pending_count = pending.count()

    # Approved leave covering today (leave dates can be non-consecutive,
    # so check LeaveDay, not start/end dates).
    staff_on_leave_today = (
        LeaveDay.objects
        .filter(
            leave__school=school,
            leave__applicant_type=Leave.ApplicantType.STAFF,
            leave__status=Leave.LeaveStatus.APPROVED,
            leave_date=today,
        )
        .values("leave__staff_id")
        .distinct()
        .count()
    )

    student_pending_count = Leave.objects.filter(
        school=school,
        applicant_type=Leave.ApplicantType.STUDENT,
        status=Leave.LeaveStatus.PENDING,
    ).count()

    items = []

    for leave in pending[:LEAVE_PREVIEW_LIMIT]:
        staff = leave.staff

        items.append({
            "id": str(leave.id),
            "staff": {
                "id": str(staff.id),
                "name": staff.name,
                "initials": initials(staff.name),
                "profile_image": staff.profile_image,
                "staff_type": staff.staff_type,
                "staff_type_label": staff.get_staff_type_display(),
                "department": staff.department,
                "department_label": (
                    staff.get_department_display() if staff.department else None
                ),
            },
            "leave_type": leave.leave_type,
            "leave_type_label": leave.get_leave_type_display(),
            "total_days": float(leave.total_days),
            "start_date": leave.start_date,
            "end_date": leave.end_date,
            "reason": leave.reason,
            "has_attachment": bool(leave.pdf),
            "applied_at": leave.created_at,
        })

    return {
        "pending_count": pending_count,
        "staff_on_leave_today": staff_on_leave_today,
        # "student_pending_count": student_pending_count,
        "items": items,
        # Approve / Decline -> PUT staff/leave/review/<id>
        #   { "status": "APPROVED" | "REJECTED", "review_remarks": "" }
    }


# ---------------------------------------------------------------------
# Modules grid + quick actions, from the user's permissions
# ---------------------------------------------------------------------
def build_access(user, school):
    is_superadmin = UserRoles.objects.filter(
        user=user,
        role__role_name="SUPERADMIN",
    ).exists()

    permission_names = (
        None if is_superadmin
        else set(get_user_permissions(user, school_id=school.id))
    )

    permissions = Permissions.objects.select_related("module", "module__parent")

    if permission_names is not None:
        permissions = permissions.filter(permission_name__in=permission_names)

    modules = {}

    for permission in permissions:
        module = permission.module

        if module is None:
            continue

        top = module.parent or module   # show top-level modules only
        modules.setdefault(top.id, {
            "id": str(top.id),
            "name": top.module_name,
        })

    def can(name):
        return is_superadmin or name in permission_names

    return {
        "modules": sorted(modules.values(), key=lambda item: item["name"]),
        "quick_actions": {
            # Both open bulletin create; emergency = priority URGENT
            "can_announce": can("bulletin.create"),
            "can_emergency_broadcast": can("bulletin.create"),
            "can_review_staff_leave": can("staff_leave.review"),
        },
    }


class PrincipalDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "dashboard.principal"

    def get(self, request):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        user = request.user
        now = get_school_now()
        today = now.date()

        try:
            academic_year = get_current_academic_year(school, today)

            staff_profile = (
                Staff.objects
                .filter(user=user, school=school, status=Staff.Status.ACTIVE)
                .first()
            )

            full_name = " ".join(
                part for part in [user.first_name, user.last_name] if part
            )

            role_names = list(
                UserRoles.objects
                .filter(Q(school=school) | Q(school__isnull=True), user=user)
                .values_list("role__role_name", flat=True)
            )

            access = build_access(user, school)

            data = {
                "header": {
                    "greeting": get_daypart_greeting(now),
                    "date": today,
                    "time": now.strftime("%H:%M"),
                    "user": {
                        "id": str(user.id),
                        "name": (
                            staff_profile.name if staff_profile
                            else (full_name or None)
                        ),
                        "initials": initials(
                            staff_profile.name if staff_profile else full_name
                        ),
                        "profile_image": (
                            staff_profile.profile_image if staff_profile else None
                        ),
                        "designation": (
                            staff_profile.get_staff_type_display()
                            if staff_profile else None
                        ),
                        "roles": role_names,
                    },
                    "school": {
                        "id": str(school.id),
                        "name": school.name,
                        "code": school.code,
                        "logo": school.logo,
                    },
                    "academic_year": (
                        {"id": str(academic_year.id), "name": academic_year.name}
                        if academic_year else None
                    ),
                },
                "school_today": build_school_today(school, academic_year, today),
                "leave_requests": build_leave_requests(school, today),
                # No maintenance / ticket model in the project yet.
                # "maintenance": None,
                # "quick_actions": access["quick_actions"],
                # "modules": access["modules"],
            }

        except Exception:
            application_logger.exception(
                "principal_dashboard_failed",
                school_id=str(school.id),
                requested_by=str(user.id),
            )

            return CustomResponse.errorResponse(
                description="Unable to fetch dashboard.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        application_logger.info(
            "principal_dashboard_fetched",
            school_id=str(school.id),
            requested_by=str(user.id),
            pending_leaves=data["leave_requests"]["pending_count"],
        )

        return CustomResponse.successResponse(
            data=data,
            description="Dashboard fetched successfully.",
        )



ANALYTICS_TIME_ZONE = ZoneInfo("Asia/Kolkata")

# Status chips (class / subject average %)
STATUS_BANDS = [
    (Decimal("75"), "EXCELLENT", "Excellent"),
    (Decimal("65"), "GOOD", "Good"),
    (Decimal("50"), "AVERAGE", "Average"),
    (Decimal("0"), "NEEDS_ATTENTION", "Needs attention"),
]

PERCENT_FIELD = DecimalField(max_digits=7, decimal_places=2)


def _round(value, places=1):
    if value is None:
        return None
    return float(round(Decimal(value), places))


def performance_status(average):
    if average is None:
        return None
    for minimum, code, label in STATUS_BANDS:
        if Decimal(average) >= minimum:
            return {"code": code, "label": label}
    return None


def current_academic_year(school):
    today = timezone.now().astimezone(ANALYTICS_TIME_ZONE).date()
    years = AcademicYear.objects.filter(school=school)

    return (
        years.filter(start_date__lte=today, end_date__gte=today)
        .order_by("-start_date").first()
        or years.order_by("-start_date").first()
    )


def results_queryset(school, include_draft, grade_ids):
    """Results with a percentage and a pass flag per subject paper."""
    queryset = ExaminationResult.objects.filter(
        examination__school=school,
        examination_schedule__maximum_marks__gt=0,
    )

    if not include_draft:
        queryset = queryset.filter(status=ExaminationResult.Status.PUBLISHED)

    if grade_ids:
        queryset = queryset.filter(examination_schedule__grade_id__in=grade_ids)

    return queryset.annotate(
        percentage=ExpressionWrapper(
            F("marks_obtained") * Decimal("100")
            / F("examination_schedule__maximum_marks"),
            output_field=PERCENT_FIELD,
        )
    )


def exam_student_rows(results):
    """
    One row per student: subjects written, subjects failed, average %.
    A student passes the exam when no subject is below passing marks.
    """
    return list(
        results
        .values(
            "student_id",
            "examination_schedule__grade_id",
            "examination_schedule__grade__name",
            "examination_schedule__grade__display_order",
            "student__section_id",
            "student__section__name",
        )
        .annotate(
            subjects=Count("id"),
            failed=Count(
                "id",
                filter=Q(marks_obtained__lt=F("examination_schedule__passing_marks")),
            ),
            average=Avg("percentage"),
        )
    )


def class_stats(student_rows):
    """Group student rows into Class (grade) - Section."""
    classes = {}

    for row in student_rows:
        key = (row["examination_schedule__grade_id"], row["student__section_id"])

        entry = classes.setdefault(key, {
            "grade_id": str(row["examination_schedule__grade_id"]),
            "grade_name": row["examination_schedule__grade__name"],
            "display_order": row["examination_schedule__grade__display_order"],
            "section_id": (
                str(row["student__section_id"]) if row["student__section_id"] else None
            ),
            "section_name": row["student__section__name"],
            "students": 0,
            "passed": 0,
            "average_sum": Decimal("0"),
        })

        entry["students"] += 1
        entry["passed"] += 1 if row["failed"] == 0 else 0
        entry["average_sum"] += Decimal(row["average"] or 0)

    result = {}

    for key, entry in classes.items():
        students = entry.pop("students")
        passed = entry.pop("passed")
        average = entry.pop("average_sum") / students if students else None

        label = entry["grade_name"]
        if entry["section_name"]:
            label = f"{label} - {entry['section_name']}"

        result[key] = {
            **entry,
            "label": label,
            "students": students,
            "average_percentage": _round(average),
            "pass_rate": _round(Decimal(passed) * 100 / students) if students else None,
            "status": performance_status(average),
        }

    return result


def exam_summary(results):
    """Pass rate + school average for one exam's results."""
    rows = exam_student_rows(results)
    students = len(rows)
    passed = sum(1 for row in rows if row["failed"] == 0)
    school_average = results.aggregate(value=Avg("percentage"))["value"]

    return {
        "rows": rows,
        "students": students,
        "passed": passed,
        "pass_rate": _round(Decimal(passed) * 100 / students) if students else None,
        "school_average": _round(school_average),
    }


class ExamResultsAnalyticsAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "examination_result.analytics"

    def get(self, request):
        school = request.school
        params = request.query_params

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        include_draft = str(params.get("include_draft", "")).lower() in ("1", "true", "yes")

        # ------------------------------------------------------------
        # Filters
        # ------------------------------------------------------------
        academic_year_id = params.get("academic_year_id")

        if academic_year_id:
            academic_year_uuid = parse_uuid(academic_year_id)
            if academic_year_uuid is None:
                return CustomResponse.errorResponse(description="Invalid academic_year_id.")
            academic_year = AcademicYear.objects.filter(
                id=academic_year_uuid, school=school,
            ).first()
            if academic_year is None:
                return CustomResponse.errorResponse(description="Academic year not found.")
        else:
            academic_year = current_academic_year(school)
            if academic_year is None:
                return CustomResponse.errorResponse(description="No academic year found.")

        grade_ids = []
        if params.get("grade_ids"):
            for raw in str(params.get("grade_ids")).split(","):
                grade_uuid = parse_uuid(raw.strip())
                if grade_uuid is None:
                    return CustomResponse.errorResponse(description=f"Invalid grade id: {raw}.")
                grade_ids.append(grade_uuid)

        application_logger.info(
            "exam_results_analytics_requested",
            school_id=str(school.id),
            academic_year_id=str(academic_year.id),
            examination_id=params.get("examination_id"),
            grade_ids=[str(g) for g in grade_ids],
            include_draft=include_draft,
            requested_by=str(request.user.id),
        )

        try:
            all_results = results_queryset(school, include_draft, grade_ids)
            year_results = all_results.filter(examination__academic_year=academic_year)

            # Exams of the year that have results, in date order (trend + dropdown)
            exam_ids_with_results = set(
                year_results.values_list("examination_id", flat=True).distinct()
            )

            exams = list(
                Examination.objects
                .filter(
                    school=school,
                    academic_year=academic_year,
                    id__in=exam_ids_with_results,
                )
                .exclude(status=Examination.Status.CANCELLED)
                .select_related("examination_type")
                .order_by("start_date", "created_at")
            )
            # Completed exams of the year with NO marks yet (dropdown only)
            pending_exams = list(
                Examination.objects
                .filter(
                    school=school,
                    academic_year=academic_year,
                    status=Examination.Status.COMPLETED,
                )
                .exclude(id__in=exam_ids_with_results)
                .select_related("examination_type")
                .order_by("start_date", "created_at")
            )

            filter_options = {
                "academic_year": {"id": str(academic_year.id), "name": academic_year.name},
                "examinations": [
                    {
                        "id": str(exam.id),
                        "name": exam.name,
                        "examination_type": exam.examination_type.name if exam.examination_type else None,
                        "start_date": exam.start_date,
                        "status": exam.status,
                        "has_results": exam.id in exam_ids_with_results,

                    }
                    for exam in sorted(
                        exams + pending_exams,
                        key=lambda e: (e.start_date, e.created_at),
                    )
                ],
                "grades": [
                    {"id": str(grade.id), "name": grade.name}
                    for grade in Grade.objects.filter(
                        school=school, academic_year=academic_year,
                    ).order_by("display_order", "name")
                ],
            }

            empty_data = {
                "filters": filter_options,
                "selected_examination": None,
                "summary": None,
                "class_performance": [],
                "term_trend": [],
                "subject_performance": [],
            }

            # Selected exam (Term dropdown) - default: latest with results
            examination_id = params.get("examination_id")
            examination_uuid = parse_uuid(examination_id) if examination_id else None

            # A completed exam with no marks yet -> empty state, not an error
            pending = next((e for e in pending_exams if e.id == examination_uuid), None)
            if pending:
                empty_data["selected_examination"] = {
                    "id": str(pending.id),
                    "name": pending.name,
                    "status": pending.status,
                    "start_date": pending.start_date,
                    "end_date": pending.end_date,
                    "has_results": False,
                }
                return CustomResponse.successResponse(
                    data=empty_data,
                    description="Marks not entered yet for this examination.",
                )

            if not exams:
                return CustomResponse.successResponse(
                    data=empty_data,
                    description="No results found for the selected filters.",
                )

            if examination_id:
                selected = next((e for e in exams if e.id == examination_uuid), None)
                if selected is None:
                    return CustomResponse.errorResponse(
                        description="Examination not found or has no results for these filters."
                    )
            else:
                selected = exams[-1]

            selected_index = exams.index(selected)
            previous = exams[selected_index - 1] if selected_index > 0 else None

            # ------------------------------------------------------------
            # Summary cards
            # ------------------------------------------------------------
            exam_results = year_results.filter(examination=selected)
            current = exam_summary(exam_results)
            current_classes = class_stats(current["rows"])

            previous_summary = None
            previous_classes = {}
            if previous:
                previous_summary = exam_summary(year_results.filter(examination=previous))
                previous_classes = class_stats(previous_summary["rows"])

            def change(now, before):
                if now is None or before is None:
                    return None
                return _round(Decimal(str(now)) - Decimal(str(before)))

            ranked_classes = sorted(
                current_classes.values(),
                key=lambda c: (c["average_percentage"] is None, -(c["average_percentage"] or 0)),
            )

            top_class = ranked_classes[0] if ranked_classes else None

            # Most improved: biggest gain in class average vs previous exam
            most_improved = None
            for key, entry in current_classes.items():
                before = previous_classes.get(key)
                if not before or entry["average_percentage"] is None or before["average_percentage"] is None:
                    continue
                gain = Decimal(str(entry["average_percentage"])) - Decimal(str(before["average_percentage"]))
                if most_improved is None or gain > most_improved[1]:
                    most_improved = (entry, gain)

            summary = {
                "overall_pass_rate": {
                    "value": current["pass_rate"],
                    "students": current["students"],
                    "passed": current["passed"],
                    "change_vs_previous": change(
                        current["pass_rate"],
                        previous_summary["pass_rate"] if previous_summary else None,
                    ),
                    "previous_examination": previous.name if previous else None,
                },
                "school_average": {
                    "value": current["school_average"],
                    "out_of": 100,
                    "change_vs_previous": change(
                        current["school_average"],
                        previous_summary["school_average"] if previous_summary else None,
                    ),
                },
                "top_performing_class": (
                    {
                        "label": top_class["label"],
                        "grade_id": top_class["grade_id"],
                        "section_id": top_class["section_id"],
                        "average_percentage": top_class["average_percentage"],
                    }
                    if top_class else None
                ),
                "most_improved_class": (
                    {
                        "label": most_improved[0]["label"],
                        "grade_id": most_improved[0]["grade_id"],
                        "section_id": most_improved[0]["section_id"],
                        "gain": _round(most_improved[1]),
                        "average_percentage": most_improved[0]["average_percentage"],
                    }
                    if most_improved and most_improved[1] > 0 else None
                ),
            }

            # ------------------------------------------------------------
            # Class-wise table (best first)
            # ------------------------------------------------------------
            class_performance = [
                {
                    "label": entry["label"],
                    "grade_id": entry["grade_id"],
                    "grade_name": entry["grade_name"],
                    "section_id": entry["section_id"],
                    "section_name": entry["section_name"],
                    "students": entry["students"],
                    "average_percentage": entry["average_percentage"],
                    "pass_rate": entry["pass_rate"],
                    "status": entry["status"],
                }
                for entry in ranked_classes
            ]

            # ------------------------------------------------------------
            # Term-wise trend: average % of every exam in the year
            # ------------------------------------------------------------
            exam_averages = {
                row["examination_id"]: row["average"]
                for row in (
                    year_results
                    .values("examination_id")
                    .annotate(average=Avg("percentage"))
                )
            }

            term_trend = [
                {
                    "examination_id": str(exam.id),
                    "name": exam.name,
                    "start_date": exam.start_date,
                    "average_percentage": _round(exam_averages.get(exam.id)),
                    "is_selected": exam.id == selected.id,
                }
                for exam in exams
            ]

            first_avg = term_trend[0]["average_percentage"]
            selected_avg = term_trend[selected_index]["average_percentage"]
            trend_change = (
                change(selected_avg, first_avg)
                if selected_index > 0 else None
            )

            # ------------------------------------------------------------
            # Subject-wise table
            # ------------------------------------------------------------
            subject_rows = (
                exam_results
                .values(
                    "examination_schedule__subject_id",
                    "examination_schedule__subject__name",
                )
                .annotate(
                    average=Avg("percentage"),
                    highest_marks=Max("marks_obtained"),
                    lowest_marks=Min("marks_obtained"),
                    highest_percentage=Max("percentage"),
                    lowest_percentage=Min("percentage"),
                    total=Count("id"),
                    passed=Count(
                        "id",
                        filter=Q(marks_obtained__gte=F("examination_schedule__passing_marks")),
                    ),
                )
                .order_by("examination_schedule__subject__name")
            )

            subject_performance = [
                {
                    "subject_id": str(row["examination_schedule__subject_id"]),
                    "subject_name": row["examination_schedule__subject__name"],
                    "average_percentage": _round(row["average"]),
                    "highest_score": _round(row["highest_marks"], 2),
                    "lowest_score": _round(row["lowest_marks"], 2),
                    "highest_percentage": _round(row["highest_percentage"]),
                    "lowest_percentage": _round(row["lowest_percentage"]),
                    "students": row["total"],
                    "pass_rate": (
                        _round(Decimal(row["passed"]) * 100 / row["total"])
                        if row["total"] else None
                    ),
                    "status": performance_status(row["average"]),
                }
                for row in subject_rows
            ]

            data = {
                "filters": filter_options,
                "selected_examination": {
                    "id": str(selected.id),
                    "name": selected.name,
                    "status": selected.status,
                    "start_date": selected.start_date,
                    "end_date": selected.end_date,
                },
                "include_draft": include_draft,
                "summary": summary,
                "class_performance": class_performance,
                "term_trend": term_trend,
                "term_trend_change": trend_change,   # selected exam avg - first exam avg
                "subject_performance": subject_performance,
                "status_bands": [
                    {"code": code, "label": label, "min_percentage": float(minimum)}
                    for minimum, code, label in STATUS_BANDS
                ],
            }

        except Exception:
            application_logger.exception(
                "exam_results_analytics_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch results analytics."
            )

        application_logger.info(
            "exam_results_analytics_fetched",
            school_id=str(school.id),
            examination_id=str(selected.id),
            students=current["students"],
            classes=len(class_performance),
            subjects=len(subject_performance),
        )

        return CustomResponse.successResponse(
            data=data,
            description="Results analytics fetched successfully.",
        )




SPARKLINE_POINTS = 7


def staff_queryset(school, branch_id=None):
    queryset = Staff.objects.filter(school=school, status=Staff.Status.ACTIVE)
    if branch_id:
        queryset = queryset.filter(branch_id=branch_id)
    return queryset


def headcount_trend(staff, today):
    """Active staff who had joined by the end of each of the last N weeks."""
    points = []
    for weeks_back in range(SPARKLINE_POINTS - 1, -1, -1):
        week_end = today - timedelta(days=7 * weeks_back)
        points.append(staff.filter(joining_date__lte=week_end).count())
    return points


def build_staff_cards(school, staff, today):
    teaching = staff.filter(staff_type=Staff.StaffType.TEACHER)
    non_teaching = staff.exclude(staff_type=Staff.StaffType.TEACHER)

    total = staff.count()

    # ---------------- Present today + last 7 days -----------------
    window_start = today - timedelta(days=SPARKLINE_POINTS - 1)

    daily_present = {
        row["attendance_date"]: row["present"]
        for row in (
            StaffAttendance.objects
            .filter(
                school=school,
                staff__in=staff,
                attendance_date__range=(window_start, today),
            )
            .values("attendance_date")
            .annotate(present=Count("id", filter=Q(status__in=STAFF_PRESENT_STATUSES)))
            .order_by()
        )
    }

    present_today = daily_present.get(today, 0)
    marked_today = StaffAttendance.objects.filter(
        school=school, staff__in=staff, attendance_date=today,
    ).count()

    # ---------------- On leave today + last 7 days ----------------
    leave_days = (
        LeaveDay.objects
        .filter(
            leave__school=school,
            leave__applicant_type=Leave.ApplicantType.STAFF,
            leave__status=Leave.LeaveStatus.APPROVED,
            leave__staff__in=staff,
            leave_date__range=(window_start, today),
        )
        .select_related("leave")
    )

    on_leave_by_day = {}
    today_by_type = {}
    today_staff = set()

    for leave_day in leave_days:
        on_leave_by_day.setdefault(leave_day.leave_date, set()).add(leave_day.leave.staff_id)

        if leave_day.leave_date == today and leave_day.leave.staff_id not in today_staff:
            today_staff.add(leave_day.leave.staff_id)
            leave_type = leave_day.leave.leave_type
            today_by_type[leave_type] = today_by_type.get(leave_type, 0) + 1

    leave_type_labels = dict(Leave.LeaveType.choices)

    pending_requests = Leave.objects.filter(
        school=school,
        applicant_type=Leave.ApplicantType.STAFF,
        status=Leave.LeaveStatus.PENDING,
        staff__in=staff,
    ).count()

    days = [window_start + timedelta(days=i) for i in range(SPARKLINE_POINTS)]

    return {
        "total_staff": {
            "count": total,
            "trend": headcount_trend(staff, today),
        },
        "teaching_staff": {
            "count": teaching.count(),
            "trend": headcount_trend(teaching, today),
        },
        "non_teaching_staff": {
            "count": non_teaching.count(),
            "trend": headcount_trend(non_teaching, today),
            "by_type": [
                {"staff_type": row["staff_type"],
                 "label": dict(Staff.StaffType.choices).get(row["staff_type"], row["staff_type"]),
                 "count": row["count"]}
                for row in non_teaching.values("staff_type").annotate(count=Count("id")).order_by("-count")
            ],
        },
        "present_today": {
            "count": present_today,
            "percentage": percent(present_today, total),
            "attendance_marked": marked_today > 0,
            "trend": [daily_present.get(day, 0) for day in days],
        },
        "on_leave": {
            "count": len(today_staff),
            "by_type": [
                {"leave_type": leave_type,
                 "label": leave_type_labels.get(leave_type, leave_type),
                 "count": count}
                for leave_type, count in sorted(today_by_type.items(), key=lambda item: -item[1])
            ],
            "pending_requests": pending_requests,
            "trend": [len(on_leave_by_day.get(day, set())) for day in days],
        },
        "trend_dates": days,
    }


def build_staff_by_department(school, staff, academic_year):
    """
    Teachers  -> their main subject (the subject they teach most periods
                 of in the active timetable of the academic year).
    Others    -> their department (Administration, Accounts, ...), or
                 staff type when no department is set.
    """
    teachers = staff.filter(staff_type=Staff.StaffType.TEACHER)
    non_teaching = staff.exclude(staff_type=Staff.StaffType.TEACHER)

    entries = TimetableEntry.objects.filter(
        teacher__in=teachers,
        status=TimetableEntry.Status.ACTIVE,
        timetable__school=school,
        timetable__status=Timetable.Status.ACTIVE,
    )

    if academic_year:
        entries = entries.filter(timetable__academic_year=academic_year)

    # teacher -> {subject: periods}
    periods = {}
    for row in (
        entries
        .values("teacher_id", "subject_id", "subject__name")
        .annotate(periods=Count("id"))
        .order_by()
    ):
        periods.setdefault(row["teacher_id"], []).append(row)

    groups = {}

    def add(key, label, kind):
        entry = groups.setdefault(key, {"key": key, "label": label, "type": kind, "count": 0})
        entry["count"] += 1

    for teacher_id in teachers.values_list("id", flat=True):
        subjects = periods.get(teacher_id)
        if subjects:
            main = max(subjects, key=lambda row: (row["periods"], row["subject__name"]))
            add(f"subject:{main['subject_id']}", main["subject__name"], "SUBJECT")
        else:
            add("subject:unassigned", "Teachers (no timetable)", "UNASSIGNED")

    department_labels = dict(Staff.Department.choices)
    type_labels = dict(Staff.StaffType.choices)

    for department, staff_type in non_teaching.values_list("department", "staff_type"):
        if department:
            add(f"department:{department}", department_labels.get(department, department), "DEPARTMENT")
        else:
            add(f"type:{staff_type}", type_labels.get(staff_type, staff_type), "STAFF_TYPE")

    items = sorted(groups.values(), key=lambda item: (-item["count"], item["label"]))
    largest = items[0]["count"] if items else 0

    for item in items:
        # bar width relative to the biggest group
        item["bar_percentage"] = percent(item["count"], largest)

    return items


class StaffDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "staff.dashboard"

    def get(self, request):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        branch_header = request.headers.get("X-Branch-Id")
        branch_id = parse_uuid(branch_header) if branch_header else None

        if branch_header and branch_id is None:
            return CustomResponse.errorResponse(description="Invalid X-Branch-Id.")

        today = get_school_now().date()

        try:
            academic_year = get_current_academic_year(school, today)
            staff = staff_queryset(school, branch_id)

            data = {
                "date": today,
                "branch_id": str(branch_id) if branch_id else None,
                "academic_year": (
                    {"id": str(academic_year.id), "name": academic_year.name}
                    if academic_year else None
                ),
                "cards": build_staff_cards(school, staff, today),
                "staff_by_department": build_staff_by_department(school, staff, academic_year),
            }

        except Exception:
            application_logger.exception(
                "staff_dashboard_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch staff dashboard.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        application_logger.info(
            "staff_dashboard_fetched",
            school_id=str(school.id),
            branch_id=str(branch_id) if branch_id else None,
            total_staff=data["cards"]["total_staff"]["count"],
            requested_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            data=data,
            description="Staff dashboard fetched successfully.",
        )

HIGH_DENSITY_UTILIZATION = 90          # % of seats filled
DELAY_TOLERANCE_MINUTES = 5            # up to 5 min late = on schedule
LICENSE_EXPIRY_WARNING_DAYS = 30
LIVE_TRIPS_DEFAULT_LIMIT = 10


def active_assignments(school, today, branch_id=None):
    queryset = VehicleAssignment.objects.filter(
        school=school,
        status=VehicleAssignment.Status.ACTIVE,
        effective_from__lte=today,
    ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=today))

    if branch_id:
        queryset = queryset.filter(branch_id=branch_id)

    return queryset


def build_transport_cards(school, today, academic_year, branch_id):
    assignments = active_assignments(school, today, branch_id).select_related("vehicle", "route")

    # ---------------- Students per assignment ----------------
    students = StudentTransport.objects.filter(
        school=school,
        status=StudentTransport.Status.ACTIVE,
        vehicle_assignment__in=assignments,
    )
    if academic_year:
        students = students.filter(academic_year=academic_year)

    students_by_assignment = {
        row["vehicle_assignment_id"]: row["count"]
        for row in students.values("vehicle_assignment_id").annotate(count=Count("id")).order_by()
    }

    # ---------------- Routes ----------------
    routes = Route.objects.filter(school=school, status=Route.Status.ACTIVE)
    if branch_id:
        routes = routes.filter(branch_id=branch_id)

    route_load = {}       # route_id -> {"students", "seats"}
    seats_total = 0
    vehicle_ids_in_service = set()

    for assignment in assignments:
        capacity = assignment.vehicle.capacity or 0
        load = route_load.setdefault(assignment.route_id, {"students": 0, "seats": 0})
        load["students"] += students_by_assignment.get(assignment.id, 0)

        # count each vehicle's seats once even if it runs two shifts
        if assignment.vehicle_id not in vehicle_ids_in_service:
            seats_total += capacity
            vehicle_ids_in_service.add(assignment.vehicle_id)
        load["seats"] += capacity

    high_density_routes = sum(
        1 for load in route_load.values()
        if load["seats"] and percent(load["students"], load["seats"]) >= HIGH_DENSITY_UTILIZATION
    )

    # ---------------- Vehicles ----------------
    vehicles = Vehicle.objects.filter(school=school)
    if branch_id:
        vehicles = vehicles.filter(branch_id=branch_id)

    vehicle_counts = {
        row["status"]: row["count"]
        for row in vehicles.values("status").annotate(count=Count("id")).order_by()
    }
    total_vehicles = sum(vehicle_counts.values())

    on_trip_now = (
        Trip.objects
        .filter(school=school, trip_date=today, status=Trip.Status.STARTED)
        .filter(**({"branch_id": branch_id} if branch_id else {}))
        .values("vehicle_assignment__vehicle_id")
        .distinct()
        .count()
    )

    # ---------------- Drivers + licenses ----------------
    drivers = Staff.objects.filter(
        school=school,
        status=Staff.Status.ACTIVE,
        staff_type=Staff.StaffType.DRIVER,
    )
    if branch_id:
        drivers = drivers.filter(branch_id=branch_id)

    driver_ids = list(drivers.values_list("id", flat=True))

    licenses = StaffDocument.objects.filter(
        staff_id__in=driver_ids,
        document_type=StaffDocument.DocumentType.DRIVING_LICENSE,
    )

    valid_license = set(
        licenses.filter(is_verified=True)
        .filter(Q(expiry_date__isnull=True) | Q(expiry_date__gte=today))
        .values_list("staff_id", flat=True)
    )
    expiring_soon = set(
        licenses.filter(
            is_verified=True,
            expiry_date__gte=today,
            expiry_date__lte=today + timedelta(days=LICENSE_EXPIRY_WARNING_DAYS),
        ).values_list("staff_id", flat=True)
    )
    expired = set(
        licenses.filter(expiry_date__lt=today).values_list("staff_id", flat=True)
    ) - valid_license
    with_license = set(licenses.values_list("staff_id", flat=True))

    assigned_drivers = set(
        active_assignments(school, today, branch_id).values_list("driver_id", flat=True)
    )

    transported = sum(students_by_assignment.values())

    return {
        "routes": {
            "active": routes.count(),
            "high_density": high_density_routes,
            "high_density_threshold": HIGH_DENSITY_UTILIZATION,
        },
        "vehicles": {
            "active": vehicle_counts.get(Vehicle.Status.ACTIVE, 0),
            "total": total_vehicles,
            "in_maintenance": vehicle_counts.get(Vehicle.Status.MAINTENANCE, 0),
            "out_of_service": vehicle_counts.get(Vehicle.Status.OUT_OF_SERVICE, 0),
            "on_trip_now": on_trip_now,
        },
        "drivers": {
            "total": len(driver_ids),
            "assigned": len(assigned_drivers & set(driver_ids)),
            "licenses_verified": len(valid_license),
            "licenses_missing": len(set(driver_ids) - with_license),
            "licenses_expired": len(expired),
            "licenses_expiring_soon": len(expiring_soon),
            "all_licenses_verified": bool(driver_ids) and len(valid_license) == len(driver_ids),
        },
        "students": {
            "transported": transported,
            "seats": seats_total,
            "utilization": percent(transported, seats_total),
        },
    }


def _local_time(value):
    return value.astimezone(SCHOOL_TIME_ZONE) if value else None


def build_live_trips(school, today, branch_id, limit):
    trips = (
        Trip.objects
        .filter(school=school, trip_date=today)
        .exclude(status=Trip.Status.CANCELLED)
        .select_related(
            "vehicle_assignment__route",
            "vehicle_assignment__vehicle",
            "vehicle_assignment__driver",
            "vehicle_assignment__attendant",
        )
        .order_by("scheduled_start_time")
    )
    if branch_id:
        trips = trips.filter(branch_id=branch_id)

    # Live first, then upcoming, then completed
    order = {Trip.Status.STARTED: 0, Trip.Status.SCHEDULED: 1, Trip.Status.COMPLETED: 2}
    trips = sorted(trips, key=lambda t: (order.get(t.status, 3), t.scheduled_start_time))[:limit]

    if not trips:
        return []

    trip_ids = [trip.id for trip in trips]
    route_ids = {trip.vehicle_assignment.route_id for trip in trips}

    # Last reached stop per trip
    last_reached = {}
    for status_row in (
        TripStopStatus.objects
        .filter(trip_id__in=trip_ids, status=TripStopStatus.Status.REACHED)
        .select_related("stop")
        .order_by("trip_id", "reached_time")
    ):
        last_reached[status_row.trip_id] = status_row

    # Scheduled time per (route, stop), and last stop per route
    route_stops = {}
    last_stop = {}
    for rs in RouteStop.objects.filter(route_id__in=route_ids).select_related("stop").order_by("route_id", "stop_order"):
        route_stops[(rs.route_id, rs.stop_id)] = rs
        last_stop[rs.route_id] = rs

    rows = []

    for trip in trips:
        assignment = trip.vehicle_assignment
        route = assignment.route
        is_morning = trip.shift == Trip.Shift.MORNING
        reached = last_reached.get(trip.id)

        # ---- delay at the last reached stop ----
        delay_minutes = None
        if reached and reached.reached_time:
            rs = route_stops.get((route.id, reached.stop_id))
            planned = (rs.pickup_time if is_morning else rs.drop_time) if rs else None
            if planned:
                actual = _local_time(reached.reached_time)
                planned_dt = datetime.combine(today, planned, tzinfo=SCHOOL_TIME_ZONE)
                delay_minutes = max(int((actual - planned_dt).total_seconds() // 60), 0)

        # ---- ETA at destination ----
        final = last_stop.get(route.id)
        planned_end = (
            (final.pickup_time if is_morning else final.drop_time) if final else None
        ) or trip.scheduled_end_time

        eta = None
        if trip.status == Trip.Status.COMPLETED and trip.actual_end_time:
            eta = _local_time(trip.actual_end_time).time()
        elif planned_end:
            eta_dt = datetime.combine(today, planned_end) + timedelta(minutes=delay_minutes or 0)
            eta = eta_dt.time()

        # ---- status chip ----
        if trip.status == Trip.Status.COMPLETED:
            live_status = {"code": "COMPLETED", "label": "Completed"}
        elif trip.status == Trip.Status.SCHEDULED:
            live_status = {"code": "SCHEDULED", "label": "Scheduled"}
        elif delay_minutes and delay_minutes > DELAY_TOLERANCE_MINUTES:
            live_status = {"code": "DELAYED", "label": f"Delayed ({delay_minutes}m)"}
        else:
            live_status = {"code": "ON_SCHEDULE", "label": "On Schedule"}

        driver = assignment.driver
        attendant = assignment.attendant

        rows.append({
            "trip_id": str(trip.id),
            "shift": trip.shift,
            "route": {"id": str(route.id), "name": route.route_name, "code": route.route_code},
            "vehicle": {
                "id": str(assignment.vehicle_id),
                "vehicle_number": assignment.vehicle.vehicle_number,
                "registration_number": assignment.vehicle.registration_number,
            },
            "driver": {"id": str(driver.id), "name": driver.name, "mobile": driver.mobile} if driver else None,
            "attendant": {"id": str(attendant.id), "name": attendant.name, "mobile": attendant.mobile} if attendant else None,
            "current_stop": (
                {
                    "id": str(reached.stop_id),
                    "name": reached.stop.stop_name,
                    "reached_at": _local_time(reached.reached_time),
                }
                if reached else None
            ),
            "scheduled_start_time": trip.scheduled_start_time,
            "eta_destination": eta.strftime("%H:%M") if eta else None,
            "delay_minutes": delay_minutes,
            "trip_status": trip.status,
            "status": live_status,
        })

    return rows


class TransportDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "transport.dashboard"

    def get(self, request):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        branch_header = request.headers.get("X-Branch-Id")
        branch_id = parse_uuid(branch_header) if branch_header else None

        if branch_header and branch_id is None:
            return CustomResponse.errorResponse(description="Invalid X-Branch-Id.")

        try:
            limit = int(request.query_params.get("trips_limit", LIVE_TRIPS_DEFAULT_LIMIT))
        except (TypeError, ValueError):
            return CustomResponse.errorResponse(description="trips_limit must be a number.")
        limit = max(1, min(limit, 50))

        now = get_school_now()
        today = now.date()

        try:
            academic_year = get_current_academic_year(school, today)

            data = {
                "date": today,
                "time": now.strftime("%H:%M"),
                "branch_id": str(branch_id) if branch_id else None,
                "cards": build_transport_cards(school, today, academic_year, branch_id),
                "live_trips": build_live_trips(school, today, branch_id, limit),
            }

        except Exception:
            application_logger.exception(
                "transport_dashboard_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch transport dashboard.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        application_logger.info(
            "transport_dashboard_fetched",
            school_id=str(school.id),
            branch_id=str(branch_id) if branch_id else None,
            live_trips=len(data["live_trips"]),
            requested_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            data=data,
            description="Transport dashboard fetched successfully.",
        )


STUDENT_TREND_WEEKS = 8


def week_ends(today, weeks):
    """End date of each of the last N weeks, oldest first (last = today)."""
    return [today - timedelta(days=7 * back) for back in range(weeks - 1, -1, -1)]


class StudentDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student.dashboard"

    def get(self, request):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        branch_header = request.headers.get("X-Branch-Id")
        branch_id = parse_uuid(branch_header) if branch_header else None

        if branch_header and branch_id is None:
            return CustomResponse.errorResponse(description="Invalid X-Branch-Id.")

        today = get_school_now().date()
        this_month = month_start(today)
        last_month = month_start(today, 1)

        try:
            academic_year = get_current_academic_year(school, today)

            students = Student.objects.filter(school=school, status=Student.Status.ACTIVE)
            if academic_year:
                students = students.filter(academic_year=academic_year)
            if branch_id:
                students = students.filter(branch_id=branch_id)

            total = students.count()

            # New admissions = admission_date in the period
            admitted_this_month = students.filter(admission_date__gte=this_month).count()
            admitted_last_month = students.filter(
                admission_date__gte=last_month,
                admission_date__lt=this_month,
            ).count()

            ends = week_ends(today, STUDENT_TREND_WEEKS)

            # Sparkline 1: students on roll at the end of each week
            total_trend = [
                students.filter(admission_date__lte=end).count() for end in ends
            ]

            # Sparkline 2: admissions per week
            admission_trend = [
                students.filter(
                    admission_date__gt=end - timedelta(days=7),
                    admission_date__lte=end,
                ).count()
                for end in ends
            ]

            by_enrollment_type = {
                row["enrollment_type"]: row["count"]
                for row in students.values("enrollment_type").annotate(count=Count("id")).order_by()
            }

            by_gender = {
                row["gender"]: row["count"]
                for row in students.values("gender").annotate(count=Count("id")).order_by()
            }

            grades = Grade.objects.filter(school=school, status=Grade.Status.ACTIVE)
            if academic_year:
                grades = grades.filter(academic_year=academic_year)
            if branch_id:
                grades = grades.filter(Q(branch_id=branch_id) | Q(branch__isnull=True))

            sections = Section.objects.filter(grade__in=grades, status=Section.Status.ACTIVE)

            sections_without_teacher = sections.filter(class_teacher__isnull=True).count()

            data = {
                "date": today,
                "branch_id": str(branch_id) if branch_id else None,
                "academic_year": (
                    {"id": str(academic_year.id), "name": academic_year.name}
                    if academic_year else None
                ),
                "total_students": {                       # card 1
                    "count": total,
                    "added_this_month": admitted_this_month,   # "+12 this month"
                    "trend": total_trend,
                },
                "admissions": {                           # card 2
                    # No admission-application model yet, so there is no
                    # "pending" state: this is NEW admissions this month.
                    "pending": None,
                    "this_month": admitted_this_month,
                    "last_month": admitted_last_month,
                    "by_enrollment_type": {
                        "NEW": by_enrollment_type.get(Student.EnrollmentType.NEW, 0),
                        "TRANSFER": by_enrollment_type.get(Student.EnrollmentType.TRANSFER, 0),
                        "RE_ADMISSION": by_enrollment_type.get(Student.EnrollmentType.RE_ADMISSION, 0),
                    },
                    "trend": admission_trend,
                },
                "gender": {
                    "MALE": by_gender.get(Student.Gender.MALE, 0),
                    "FEMALE": by_gender.get(Student.Gender.FEMALE, 0),
                    "OTHER": by_gender.get(Student.Gender.OTHER, 0),
                },
                "classes": {
                    "grades": grades.count(),
                    "sections": sections.count(),
                    "sections_without_class_teacher": sections_without_teacher,
                },
                "trend_week_ends": ends,
            }

        except Exception:
            application_logger.exception(
                "student_dashboard_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch student dashboard.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        application_logger.info(
            "student_dashboard_fetched",
            school_id=str(school.id),
            branch_id=str(branch_id) if branch_id else None,
            total_students=total,
            requested_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            data=data,
            description="Student dashboard fetched successfully.",
        )



SCHOOL_ADMIN_ROLES = ["SCHOOL_ADMIN", "PRINCIPAL", "ADMIN"]

UPCOMING_HOLIDAY_DAYS = 30

# Fields checked for "profile completeness" on the School Profile card
SCHOOL_PROFILE_FIELDS = [
    "logo", "email", "phone_number", "address", "city", "state",
    "pincode", "website", "principal_name", "established_year",
    "primary_color",
]


def school_profile_status(school):
    missing = [
        field for field in SCHOOL_PROFILE_FIELDS
        if getattr(school, field) in (None, "")
    ]
    done = len(SCHOOL_PROFILE_FIELDS) - len(missing)

    return {
        "completeness": round(done * 100 / len(SCHOOL_PROFILE_FIELDS)),
        "missing_fields": missing,
        "email_verified": school.is_email_verified,
        "phone_verified": school.is_phone_verified,
    }


class SchoolManagementDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "school.dashboard"

    def get(self, request):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        branch_header = request.headers.get("X-Branch-Id")
        branch_id = parse_uuid(branch_header) if branch_header else None

        if branch_header and branch_id is None:
            return CustomResponse.errorResponse(description="Invalid X-Branch-Id.")

        now = get_school_now()
        today = now.date()
        this_month_start = local_start(month_start(today))
        ends = week_ends(today, STUDENT_TREND_WEEKS)

        try:
            academic_year = get_current_academic_year(school, today)

            # ---------------- Policies (school documents) ----------------
            policies = SchoolDocument.objects.filter(school=school).exclude(
                status=SchoolDocument.Status.INACTIVE,
            )
            if branch_id:
                policies = policies.filter(Q(branch_id=branch_id) | Q(branch__isnull=True))

            policy_counts = {
                row["status"]: row["count"]
                for row in policies.values("status").annotate(count=Count("id")).order_by()
            }

            policies_trend = [
                policies.filter(created_at__lt=local_start(end + timedelta(days=1))).count()
                for end in ends
            ]

            # ---------------- Admins ----------------
            admin_roles = (
                UserRoles.objects
                .filter(
                    school=school,
                    role__role_name__in=SCHOOL_ADMIN_ROLES,
                    user__is_active=True,
                )
            )

            admins_by_role = {
                row["role__role_name"]: row["count"]
                for row in (
                    admin_roles.values("role__role_name")
                    .annotate(count=Count("user_id", distinct=True))
                    .order_by()
                )
            }

            admins_trend = [
                admin_roles.filter(created_at__lt=local_start(end + timedelta(days=1)))
                .values("user_id").distinct().count()
                for end in ends
            ]

            # ---------------- Calendar ----------------
            holidays = AcademicCalendarHoliday.objects.filter(
                calendar__school=school,
                date__gte=today,
                date__lte=today + timedelta(days=UPCOMING_HOLIDAY_DAYS),
            )
            if academic_year:
                holidays = holidays.filter(calendar__academic_year=academic_year)

            next_holiday = holidays.order_by("date").first()

            # ---------------- Banners ----------------
            banners = SchoolBanner.objects.filter(school=school, is_active=True)
            if branch_id:
                banners = banners.filter(Q(branch_id=branch_id) | Q(branch__isnull=True))

            data = {
                "date": today,
                "branch_id": str(branch_id) if branch_id else None,

                "total_policies": {                      # card 1
                    "count": policies.count(),
                    "active": policy_counts.get(SchoolDocument.Status.ACTIVE, 0),
                    "draft": policy_counts.get(SchoolDocument.Status.DRAFT, 0),
                    "added_this_month": policies.filter(created_at__gte=this_month_start).count(),
                    "trend": policies_trend,
                },

                "active_admins": {                       # card 2
                    "count": admin_roles.values("user_id").distinct().count(),
                    "added_this_month": (
                        admin_roles.filter(created_at__gte=this_month_start)
                        .values("user_id").distinct().count()
                    ),
                    "by_role": [
                        {"role": role, "count": admins_by_role.get(role, 0)}
                        for role in SCHOOL_ADMIN_ROLES
                    ],
                    "trend": admins_trend,
                },

                # Small status lines for the module cards (optional in UI)
                "school_profile": school_profile_status(school),
                "calendar": {
                    "upcoming_holidays": holidays.count(),
                    "window_days": UPCOMING_HOLIDAY_DAYS,
                    "next_holiday": (
                        {"date": next_holiday.date, "title": next_holiday.title}
                        if next_holiday else None
                    ),
                },
                "banners": {
                    "active": banners.count(),
                },

                "trend_week_ends": ends,
            }

        except Exception:
            application_logger.exception(
                "school_management_dashboard_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch school management dashboard.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        application_logger.info(
            "school_management_dashboard_fetched",
            school_id=str(school.id),
            branch_id=str(branch_id) if branch_id else None,
            requested_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            data=data,
            description="School management dashboard fetched successfully.",
        )



CALENDAR_TZ = ZoneInfo("Asia/Kolkata")
MAX_CALENDAR_RANGE_DAYS = 62          # a month view with leading/trailing days
UPCOMING_ACTIVITIES_LIMIT = 5

# Which module an item comes from (legend colours in the design)
SOURCE_SCHOOL = "SCHOOL_MANAGEMENT"
SOURCE_HOMEWORK = "HOMEWORK"
SOURCE_EXAMINATION = "EXAMINATION"
SOURCE_FEE = "FEE"

EVENT_TYPE_SOURCE = {
    "HOMEWORK": SOURCE_HOMEWORK,
    "ASSIGNMENT": SOURCE_HOMEWORK,
    "EXAM": SOURCE_EXAMINATION,
    "FEE": SOURCE_FEE,
}


def calendar_today():
    return timezone.now().astimezone(CALENDAR_TZ).date()


def resolve_academic_year(school, academic_year_id, today):
    if academic_year_id:
        return AcademicYear.objects.filter(id=parse_uuid(academic_year_id), school=school).first()

    years = AcademicYear.objects.filter(school=school)
    return (
        years.filter(start_date__lte=today, end_date__gte=today).order_by("-start_date").first()
        or years.order_by("-start_date").first()
    )


def year_calendars(school, academic_year, branch_id=None):
    """
    One ACTIVE calendar per term: the branch calendar when it exists,
    otherwise the school-wide one.
    """
    calendars = (
        AcademicCalendar.objects
        .filter(school=school, academic_year=academic_year, status=AcademicCalendar.Status.ACTIVE)
        .filter(Q(branch_id=branch_id) | Q(branch__isnull=True))
        .select_related("term")
        .order_by("term__start_date", F("branch_id").asc(nulls_last=True))
    )

    per_term = {}
    for calendar in calendars:
        per_term.setdefault(calendar.term_id, calendar)   # first = branch-specific if any
    return list(per_term.values())


def year_working_days(calendars):
    """Sum of get_term_working_days() over the year's terms."""
    totals = {"working_days": 0, "holiday_days": 0, "weekend_days": 0, "total_days": 0}
    terms = []

    for calendar in calendars:
        result = get_term_working_days(calendar)
        for key in totals:
            totals[key] += result[key]
        terms.append({
            "term_id": str(calendar.term_id),
            "term_name": calendar.term.name,
            "calendar_id": str(calendar.id),
            "start_date": calendar.term.start_date,
            "end_date": calendar.term.end_date,
            "working_days": result["working_days"],
            "holiday_days": result["holiday_days"],
        })

    return totals, terms


def current_term_day(calendars, today):
    """'Term 2 · Day 58 of 182' -> working day number of today in its term."""
    for calendar in calendars:
        term = calendar.term
        if term.start_date <= today <= term.end_date:
            total = get_term_working_days(calendar)["working_days"]
            so_far = get_term_working_days(calendar, to_date=today)["working_days"]
            return {
                "term_id": str(term.id),
                "term_name": term.name,
                "day_number": so_far,          # includes today if it is a working day
                "total_working_days": total,
            }
    return None


# ---------------------------------------------------------------------
# Synchronised items from all modules, for a date range
# ---------------------------------------------------------------------
def _time_label(value):
    return value.strftime("%H:%M") if value else None


def collect_calendar_items(school, start, end, branch_id=None):
    items = []

    # ---------- 1. Calendar events (holidays, events, PTM, homework sync ...) ----------
    events = filter_events_in_range(
        CalendarEvent.objects.filter(school=school, status=CalendarEvent.Status.ACTIVE),
        start,
        end,
    ).select_related("calendar")

    if branch_id:
        events = events.filter(Q(calendar__branch_id=branch_id) | Q(calendar__branch__isnull=True) | Q(calendar__isnull=True))

    events = list(events)

    # homework details (class / section) for HOMEWORK events, one query
    homework_ids = [e.reference_id for e in events if e.event_type == "HOMEWORK" and e.reference_id]
    homework_info = {}
    if homework_ids:
        for homework in (
            Homework.objects.filter(id__in=homework_ids)
            .select_related("grade", "subject")
            .prefetch_related("homework_sections__section")
        ):
            sections = ", ".join(hs.section.name for hs in homework.homework_sections.all())
            homework_info[homework.id] = (
                f"{homework.grade.name}-{sections}" if sections else homework.grade.name
            )

    exam_event_refs = set()

    for event in events:
        if event.event_type == "EXAM" and event.reference_id:
            exam_event_refs.add(event.reference_id)

        subtitle = homework_info.get(event.reference_id) if event.event_type == "HOMEWORK" else None

        items.append({
            "id": f"event:{event.id}",
            "source": EVENT_TYPE_SOURCE.get(event.event_type, SOURCE_SCHOOL),
            "type": event.event_type,
            "title": event.title,
            "subtitle": subtitle,
            "date": event.event_date,
            "end_date": event.end_date,
            "start_time": _time_label(event.start_time),
            "end_time": _time_label(event.end_time),
            "is_all_day": event.is_all_day or not event.start_time,
            "is_holiday": event.event_type == "HOLIDAY",
            "reference_id": str(event.reference_id) if event.reference_id else None,
        })

    # ---------- 2. Exam papers (exams are not synced to calendar events yet) ----------
    schedules = (
        ExaminationSchedule.objects
        .filter(examination__school=school, exam_date__range=(start, end))
        .exclude(examination__status=Examination.Status.CANCELLED)
        .select_related("examination", "grade")
    )
    if branch_id:
        schedules = schedules.filter(Q(examination__branch_id=branch_id) | Q(examination__branch__isnull=True))

    exam_days = {}
    for schedule in schedules:
        if schedule.examination_id in exam_event_refs:
            continue      # already on the calendar as an EXAM event
        key = (schedule.examination_id, schedule.exam_date)
        entry = exam_days.setdefault(key, {"exam": schedule.examination, "grades": [], "start": schedule.start_time})
        if schedule.grade.name not in entry["grades"]:
            entry["grades"].append(schedule.grade.name)
        entry["start"] = min(entry["start"], schedule.start_time)

    for (exam_id, exam_date), entry in exam_days.items():
        items.append({
            "id": f"exam:{exam_id}:{exam_date}",
            "source": SOURCE_EXAMINATION,
            "type": "EXAM",
            "title": entry["exam"].name,
            "subtitle": ", ".join(entry["grades"]),
            "date": exam_date,
            "end_date": None,
            "start_time": _time_label(entry["start"]),
            "end_time": None,
            "is_all_day": False,
            "is_holiday": False,
            "reference_id": str(exam_id),
        })

    # ---------- 3. Fee due dates ----------
    installments = (
        FeeInstallment.objects
        .filter(collection_plan__school=school, collection_plan__is_active=True, due_date__range=(start, end))
        .select_related("collection_plan")
    )
    fee_days = {}
    for installment in installments:
        fee_days.setdefault(installment.due_date, []).append(installment.name)

    for due_date, names in fee_days.items():
        items.append({
            "id": f"fee:{due_date}",
            "source": SOURCE_FEE,
            "type": "FEE",
            "title": "Fees due",
            "subtitle": ", ".join(sorted(set(names))),
            "date": due_date,
            "end_date": None,
            "start_time": None,
            "end_time": None,
            "is_all_day": True,
            "is_holiday": False,
            "reference_id": None,
        })

    items.sort(key=lambda item: (item["date"], item["start_time"] or "", item["title"]))
    return items


def items_on(items, day):
    return [
        item for item in items
        if item["date"] <= day <= (item["end_date"] or item["date"])
    ]


def year_counts(school, academic_year, today, branch_id=None):
    upcoming_events = filter_events_in_range(
        CalendarEvent.objects.filter(school=school, status=CalendarEvent.Status.ACTIVE)
        .exclude(event_type__in=["HOLIDAY", "HOMEWORK", "ASSIGNMENT"]),
        today,
        academic_year.end_date,
    )
    examinations = Examination.objects.filter(
        school=school, academic_year=academic_year,
    ).exclude(status=Examination.Status.CANCELLED)

    if branch_id:
        examinations = examinations.filter(Q(branch_id=branch_id) | Q(branch__isnull=True))

    return {
        "upcoming_events": upcoming_events.count(),
        "examinations": examinations.count(),
    }


def parse_range(params, today):
    """start / end query params (YYYY-MM-DD); default = current month."""
    start = parse_date(params.get("start") or "") if params.get("start") else today.replace(day=1)
    if params.get("end"):
        end = parse_date(params.get("end"))
    else:
        next_month = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
        end = next_month - timedelta(days=1)
    return start, end


# =====================================================================
# 1. Backoffice: Academic Calendar
# =====================================================================
class AcademicCalendarDashboardAPIView(APIView):
    """
    GET calendar/dashboard
        ?academic_year_id=   default current year
        &term_id=            optional (adds that term's numbers)
        &start=2026-08-30&end=2026-10-03   visible range (month/week/day/agenda)
        &selected_date=2026-09-15          right panel, default today
    Header X-Branch-Id optional.
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "academic_calendar.view"

    def get(self, request):
        school = request.school
        params = request.query_params

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        today = calendar_today()
        branch_id = parse_uuid(request.headers.get("X-Branch-Id"))

        academic_year = resolve_academic_year(school, params.get("academic_year_id"), today)
        if academic_year is None:
            return CustomResponse.errorResponse(description="Academic year not found.")

        start, end = parse_range(params, today)
        if start is None or end is None:
            return CustomResponse.errorResponse(description="Invalid start / end. Use YYYY-MM-DD.")
        if start > end:
            return CustomResponse.errorResponse(description="start cannot be after end.")
        if (end - start).days > MAX_CALENDAR_RANGE_DAYS:
            return CustomResponse.errorResponse(
                description=f"Date range can be at most {MAX_CALENDAR_RANGE_DAYS} days."
            )

        selected_date = parse_date(params.get("selected_date") or "") or today

        try:
            calendars = year_calendars(school, academic_year, branch_id)
            totals, terms = year_working_days(calendars)
            counts = year_counts(school, academic_year, today, branch_id)

            selected_term = None
            if params.get("term_id"):
                term_uuid = parse_uuid(params.get("term_id"))
                selected_term = next((t for t in terms if t["term_id"] == str(term_uuid)), None)
                if selected_term is None:
                    return CustomResponse.errorResponse(
                        description="Term not found or has no active calendar."
                    )

            # visible range + the selected day + upcoming list in one fetch
            fetch_start = min(start, selected_date, today)
            fetch_end = max(end, selected_date, today + timedelta(days=30))
            all_items = collect_calendar_items(school, fetch_start, fetch_end, branch_id)

            visible = [i for i in all_items if i["date"] <= end and (i["end_date"] or i["date"]) >= start]
            upcoming = [
                i for i in all_items
                if i["date"] >= today and not i["is_holiday"] and i["source"] != SOURCE_FEE
            ][:UPCOMING_ACTIVITIES_LIMIT]

            data = {
                "today": today,
                "academic_year": {
                    "id": str(academic_year.id),
                    "name": academic_year.name,
                    "start_date": academic_year.start_date,
                    "end_date": academic_year.end_date,
                },
                "cards": {
                    "working_days": totals["working_days"],
                    "holidays": totals["holiday_days"],
                    "upcoming_events": counts["upcoming_events"],
                    "examinations": counts["examinations"],
                },
                "terms": terms,                       # Term dropdown + per-term numbers
                "selected_term": selected_term,
                "range": {"start": start, "end": end},
                "items": visible,                     # calendar grid / agenda
                "selected_date": {
                    "date": selected_date,
                    "items": items_on(all_items, selected_date),
                },
                "upcoming_activities": upcoming,
                "sources": [SOURCE_SCHOOL, SOURCE_HOMEWORK, SOURCE_EXAMINATION, SOURCE_FEE],
            }

        except Exception:
            application_logger.exception(
                "calendar_dashboard_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )
            return CustomResponse.errorResponse(description="Unable to fetch calendar dashboard.")

        application_logger.info(
            "calendar_dashboard_fetched",
            school_id=str(school.id),
            academic_year_id=str(academic_year.id),
            range_start=str(start),
            range_end=str(end),
            items=len(visible),
            requested_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            data=data,
            description="Calendar dashboard fetched successfully.",
        )


# =====================================================================
# 2. Principal app: Calendar
# =====================================================================
class PrincipalCalendarDashboardAPIView(APIView):
    """
    GET dashboard/principal/calendar
    Header X-Branch-Id optional.
    """

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "academic_calendar.view"

    def get(self, request):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        today = calendar_today()
        branch_id = parse_uuid(request.headers.get("X-Branch-Id"))

        academic_year = resolve_academic_year(school, None, today)
        if academic_year is None:
            return CustomResponse.errorResponse(description="Academic year not found.")

        week_start = today - timedelta(days=today.weekday())        # Monday
        week_end = week_start + timedelta(days=6)

        try:
            calendars = year_calendars(school, academic_year, branch_id)
            totals, _ = year_working_days(calendars)
            counts = year_counts(school, academic_year, today, branch_id)

            week_items = collect_calendar_items(school, week_start, week_end, branch_id)
            today_items = items_on(week_items, today)

            # Draft items waiting to be published in the source modules
            draft_homework = Homework.objects.filter(
                school=school,
                academic_year=academic_year,
                status=Homework.Status.DRAFT,
            ).count()
            draft_exams = Examination.objects.filter(
                school=school,
                academic_year=academic_year,
                status=Examination.Status.DRAFT,
            ).count()

            data = {
                "header": {
                    "date": today,
                    "term": current_term_day(calendars, today),   # "Term 2 · Day 58 of 182"
                    "events_today": len(today_items),
                    "events_this_week": len(week_items),
                    "draft_updates": draft_homework + draft_exams,
                },
                "academic_year": {"id": str(academic_year.id), "name": academic_year.name},
                "cards": {
                    "working_days": totals["working_days"],
                    "holidays": totals["holiday_days"],
                    "upcoming_events": counts["upcoming_events"],
                    "examinations": counts["examinations"],
                },
                "today_items": today_items,
                "publishing_status": {
                    "draft_homework": draft_homework,
                    "draft_examinations": draft_exams,
                    "total_drafts": draft_homework + draft_exams,
                },
                "view_only": True,
            }

        except Exception:
            application_logger.exception(
                "principal_calendar_dashboard_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )
            return CustomResponse.errorResponse(description="Unable to fetch calendar.")

        application_logger.info(
            "principal_calendar_dashboard_fetched",
            school_id=str(school.id),
            events_today=data["header"]["events_today"],
            requested_by=str(request.user.id),
        )

        return CustomResponse.successResponse(
            data=data,
            description="Calendar fetched successfully.",
        )


from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.activities.models import Activities
from apps.attendance.models import Leave, StaffAttendance, StudentAttendance
from apps.calendar.models import AcademicCalendarHoliday, CalendarEvent
from apps.examination.models import Examination, ExaminationResult, ExaminationSchedule
from apps.homework.models import Homework, HomeworkSubmission
from apps.messaging.models import Conversation
from apps.remarks.models import Remark
from apps.school.models.school import Section, Staff, Student
from apps.timetable.models import Timetable, TimetableEntry, TimetableSubstitution
from shared.mixins import CustomResponse
from shared.utils.logger import application_logger

SCHOOL_TIME_ZONE = ZoneInfo("Asia/Kolkata")
ANNUAL_LEAVE_DAYS = 24              # TODO: move to a leave-policy table
LONG_ABSENCE_DAYS = 3               # "absent for more than 2 days"
HOMEWORK_WINDOW_DAYS = 30
EVENT_LIMIT = 3
MESSAGE_LIMIT = 3

TEACHER_TIPS = [
    {
        "title": "Classroom management",
        "tips": [
            {"title": "Start with a routine", "text": "Post a two-minute warm-up."},
            {"title": "Signal transitions", "text": "Give a 30-second heads-up."},
            {"title": "Praise specific behavior", "text": "Name exactly what went well."},
        ],
    },
    {
        "title": "Engaging every student",
        "tips": [
            {"title": "Cold-call kindly", "text": "Give think time before you ask."},
            {"title": "Mix the groups", "text": "Rotate partners every week."},
            {"title": "Exit ticket", "text": "One question before they leave."},
        ],
    },
    {
        "title": "Parent communication",
        "tips": [
            {"title": "Share one win", "text": "Send a positive note this week."},
            {"title": "Be specific", "text": "Mention the skill, not just the score."},
            {"title": "Close the loop", "text": "Reply within one school day."},
        ],
    },
]

PRESENT_STATUSES = [
    StudentAttendance.AttendanceStatus.PRESENT,
    StudentAttendance.AttendanceStatus.LATE,
    StudentAttendance.AttendanceStatus.HALF_DAY,
]


# =====================================================================
# SMALL HELPERS
# =====================================================================
def class_label(grade, section=None):
    if grade and section:
        return f"{grade.name}-{section.name}"
    return grade.name if grade else (section.name if section else "")


def hhmm(value):
    return value.strftime("%H:%M") if value else None


def greeting(now):
    if now.hour < 12:
        return "Good morning"
    if now.hour < 17:
        return "Good afternoon"
    return "Good evening"


def percent(part, whole):
    return round(part * 100 / whole) if whole else 0


# =====================================================================
# TODAY'S SCHEDULE (timetable + substitutions)
# =====================================================================
def get_today_entries(school, staff, today):
    """Own periods for today, minus periods given to a substitute,
    plus periods this teacher is substituting."""
    if AcademicCalendarHoliday.objects.filter(calendar__school=school, date=today).exists():
        return [], True

    day_name = today.strftime("%A").upper()          # "MONDAY"

    timetables = Timetable.objects.filter(
        school=school,
        status=Timetable.Status.ACTIVE,
        term__start_date__lte=today,
        term__end_date__gte=today,
    )

    base = (
        TimetableEntry.objects
        .select_related("grade", "section", "subject", "period", "teacher")
        .filter(
            timetable__in=timetables,
            day_of_week=day_name,
            status=TimetableEntry.Status.ACTIVE,
            period__is_break=False,
        )
    )

    subs_today = TimetableSubstitution.objects.filter(
        date=today,
    ).exclude(status=TimetableSubstitution.Status.CANCELLED)

    given_away = set(
        subs_today.filter(original_teacher=staff).values_list("timetable_entry_id", flat=True)
    )
    covering = set(
        subs_today.filter(substitute_teacher=staff).values_list("timetable_entry_id", flat=True)
    )

    own = [e for e in base.filter(teacher=staff) if e.id not in given_away]
    subs = list(base.filter(id__in=covering))
    for entry in subs:
        entry.is_substitution = True

    entries = own + subs
    entries.sort(key=lambda e: e.period.start_time)
    return entries, False


def build_schedule(school, entries, today, now):
    section_ids = {e.section_id for e in entries}

    # attendance per section today (one query)
    marked = {
        row["section_id"]: row
        for row in (
            StudentAttendance.objects
            .filter(school=school, attendance_date=today, section_id__in=section_ids)
            .values("section_id")
            .annotate(
                marked=Count("id"),
                present=Count("id", filter=Q(status__in=PRESENT_STATUSES)),
            )
        )
    }
    strength = {
        row["section_id"]: row["total"]
        for row in (
            Student.objects
            .filter(school=school, section_id__in=section_ids, status=Student.Status.ACTIVE)
            .values("section_id")
            .annotate(total=Count("id"))
        )
    }

    now_time = now.time()
    schedule = []
    for e in entries:
        start, end = e.period.start_time, e.period.end_time
        if end and now_time > end:
            state = "COMPLETED"
        elif start <= now_time and (end is None or now_time <= end):
            state = "ONGOING"
        else:
            state = "UPCOMING"

        att = marked.get(e.section_id)
        total = strength.get(e.section_id, 0)
        taken = bool(att)

        schedule.append({
            "timetable_entry_id": str(e.id),
            "start_time": hhmm(start),
            "end_time": hhmm(end),
            "period_name": e.period.name,
            "grade_id": str(e.grade_id),
            "section_id": str(e.section_id),
            "class_name": class_label(e.grade, e.section),
            "subject_id": str(e.subject_id),
            "subject_name": e.subject.name,
            "room": None,                              # not in TimetableEntry yet
            "student_count": total,
            "is_substitution": getattr(e, "is_substitution", False),
            "status": state,                           # COMPLETED / ONGOING / UPCOMING
            "attendance": {
                "taken": taken,
                "present_percent": percent(att["present"], att["marked"]) if att else None,
                "needs_action": not taken,
            },
        })
    return schedule


# =====================================================================
# CARDS
# =====================================================================
def attendance_card(schedule):
    pending = {}
    for p in schedule:
        if p["attendance"]["needs_action"] and p["section_id"] not in pending:
            pending[p["section_id"]] = p
    nxt = next((p for p in schedule if p["attendance"]["needs_action"] and p["status"] != "COMPLETED"), None)
    return {
        "count": len(pending),
        "next": {"class_name": nxt["class_name"], "time": nxt["start_time"]} if nxt else None,
    }


def homework_card(school, staff):
    pending = (
        HomeworkSubmission.objects
        .filter(
            homework__school=school,
            homework__teacher=staff,
            homework__status=Homework.Status.PUBLISHED,
            status=HomeworkSubmission.Status.SUBMITTED,
        )
    )
    top = (
        pending.values("homework_id", "homework__title")
        .annotate(n=Count("id"))
        .order_by("-n")
        .first()
    )
    return {
        "count": pending.count(),
        "top_homework": (
            {"id": str(top["homework_id"]), "title": top["homework__title"], "pending": top["n"]}
            if top else None
        ),
    }


def marks_due(school, staff, entries_all, today):
    """
    Exam papers of subjects this teacher teaches (grade + subject), already
    written (exam_date <= today), where some of the teacher's students have
    no result yet.
    """
    pairs = {(e.grade_id, e.subject_id) for e in entries_all}
    if not pairs:
        return []

    sections_by_pair = {}
    for e in entries_all:
        sections_by_pair.setdefault((e.grade_id, e.subject_id), set()).add(e.section_id)

    pair_q = Q()
    for g, s in pairs:
        pair_q |= Q(grade_id=g, subject_id=s)

    schedules = (
        ExaminationSchedule.objects
        .select_related("examination", "grade", "subject")
        .filter(
            pair_q,
            examination__school=school,
            examination__status__in=[Examination.Status.SCHEDULED, Examination.Status.COMPLETED],
            exam_date__lte=today,
        )
    )

    due = []
    for sch in schedules:
        section_ids = sections_by_pair.get((sch.grade_id, sch.subject_id), set())
        students = Student.objects.filter(
            school=school, section_id__in=section_ids, status=Student.Status.ACTIVE,
        )
        total = students.count()
        if not total:
            continue
        entered = ExaminationResult.objects.filter(
            examination_schedule=sch, student__in=students,
        ).count()
        if entered < total:
            due.append({
                "examination_id": str(sch.examination_id),
                "examination_name": sch.examination.name,
                "schedule_id": str(sch.id),
                "class_name": sch.grade.name,
                "subject_name": sch.subject.name,
                "exam_date": str(sch.exam_date),
                "deadline": str(sch.examination.result_date) if sch.examination.result_date else None,
                "entered": entered,
                "total": total,
            })
    due.sort(key=lambda d: d["deadline"] or "9999-12-31")
    return due


def marks_card(due, today):
    exams = {}
    for d in due:
        exams.setdefault(d["examination_id"], d)
    first = due[0] if due else None
    return {
        "count": len(exams),
        "papers_pending": len(due),
        "exam_names": [d["examination_name"] for d in exams.values()],
        "next_deadline": first["deadline"] if first else None,
        "deadline_is_today": bool(first and first["deadline"] == str(today)),
    }


def messages(school, staff):
    convs = Conversation.objects.filter(
        school=school, staff=staff, status=Conversation.Status.ACTIVE,
    )
    unread = convs.filter(staff_unread_count__gt=0).select_related("student__grade", "student__section")
    classes = sorted({
        class_label(c.student.grade, c.student.section)
        for c in unread if c.student_id and c.student.grade_id
    })

    recent = (
        convs.select_related("parent_user", "student")
        .exclude(last_message_at__isnull=True)
        .order_by("-last_message_at")[:MESSAGE_LIMIT]
    )
    items = []
    for c in recent:
        parent = c.parent_user
        name = " ".join(p for p in [getattr(parent, "first_name", ""), getattr(parent, "last_name", "")] if p).strip()
        items.append({
            "conversation_id": str(c.id),
            "parent_name": name or "Parent",
            "student_name": c.student.name if c.student_id else None,
            "last_message": c.last_message_text,
            "last_message_at": c.last_message_at,
            "unread_count": c.staff_unread_count,
            "is_high_priority": c.is_high_priority,
        })

    card = {
        "count": unread.aggregate(n=Sum("staff_unread_count"))["n"] or 0,
        "conversations": unread.count(),
        "classes": classes,
    }
    return card, {"unread": card["conversations"], "items": items}


# =====================================================================
# SCHOOL UPDATES
# =====================================================================
def upcoming_events(school, grade_ids, section_ids, today):
    events = (
        CalendarEvent.objects
        .filter(
            school=school,
            status=CalendarEvent.Status.ACTIVE,
            event_date__gte=today,
        )
        .filter(
            Q(targets__target_type="SCHOOL")
            | Q(targets__target_type="BRANCH")
            | Q(targets__grade_id__in=grade_ids)
            | Q(targets__section_id__in=section_ids)
        )
        .exclude(event_type__in=["HOMEWORK", "ASSIGNMENT", "FEE"])
        .distinct()
        .order_by("event_date", "start_time")[:EVENT_LIMIT]
    )
    return [
        {
            "id": str(e.id),
            "title": e.title,
            "event_type": e.event_type,
            "date": str(e.event_date),
            "day": e.event_date.day,
            "month": e.event_date.strftime("%b").upper(),
            "start_time": hhmm(e.start_time),
            "is_all_day": e.is_all_day,
            "location": e.description,        # no location field; description used
            "color": e.color,
        }
        for e in events
    ]


def calendar_video(today):
    item = (
        Activities.objects
        .filter(date__lte=today)
        .exclude(youtube_video_url__isnull=True)
        .exclude(youtube_video_url="")
        .order_by("-date")
        .first()
    )
    if not item:
        return None
    return {
        "id": str(item.id),
        "title": item.title,
        "date": str(item.date),
        "theme": item.theme,
        "image": item.image,
        "video_url": item.youtube_video_url,
        "source": "Family Life Skills Calendar",
    }


def teacher_tips(today):
    return TEACHER_TIPS[today.toordinal() % len(TEACHER_TIPS)]


# =====================================================================
# PRIORITY ALERTS
# =====================================================================
def long_absentees(school, section_ids, today):
    """Students absent on each of the last LONG_ABSENCE_DAYS attendance days."""
    result = []
    for section_id in section_ids:
        dates = list(
            StudentAttendance.objects
            .filter(school=school, section_id=section_id, attendance_date__lte=today)
            .values_list("attendance_date", flat=True)
            .distinct()
            .order_by("-attendance_date")[:LONG_ABSENCE_DAYS]
        )
        if len(dates) < LONG_ABSENCE_DAYS:
            continue
        rows = (
            StudentAttendance.objects
            .filter(
                school=school,
                section_id=section_id,
                attendance_date__in=dates,
                status=StudentAttendance.AttendanceStatus.ABSENT,
            )
            .values("student_id")
            .annotate(n=Count("id"))
            .filter(n=LONG_ABSENCE_DAYS)
        )
        result.extend(str(r["student_id"]) for r in rows)
    return result


def priority_alerts(school, staff, class_teacher_section_ids, due, hw_card, today):
    alerts = []

    absentees = long_absentees(school, class_teacher_section_ids, today)
    if absentees:
        alerts.append({
            "type": "ATTENDANCE",
            "label": "Attendance",
            "text": f"{len(absentees)} student(s) absent for more than {LONG_ABSENCE_DAYS - 1} days",
            "student_ids": absentees,
        })

    if due:
        d = due[0]
        alerts.append({
            "type": "EXAMS",
            "label": "Exams",
            "text": f"Marks deadline: {d['examination_name']}",
            "deadline": d["deadline"],
            "examination_id": d["examination_id"],
        })

    if hw_card["count"]:
        top = hw_card["top_homework"]
        alerts.append({
            "type": "HOMEWORK",
            "label": "Homework",
            "text": (
                f"{top['pending']} pending submissions: {top['title']}"
                if top else f"{hw_card['count']} pending submissions"
            ),
            "homework_id": top["id"] if top else None,
        })

    leaves = (
        Leave.objects
        .filter(
            school=school,
            applicant_type=Leave.ApplicantType.STUDENT,
            status=Leave.LeaveStatus.PENDING,
            student__section_id__in=class_teacher_section_ids,
        )
        .order_by("start_date")
    )
    first_leave = leaves.first()
    if first_leave:
        count = leaves.count()
        alerts.append({
            "type": "LEAVE",
            "label": "Leave",
            "text": (
                f"Leave request of {first_leave.student.name} awaiting review"
                if count == 1 else f"{count} leave requests awaiting review"
            ),
            "leave_id": str(first_leave.id),
        })

    return alerts


# =====================================================================
# HOMEWORK COMPLETION + MY MONTH + CHECK-IN
# =====================================================================
def homework_completion(school, staff, today):
    since = today - timedelta(days=HOMEWORK_WINDOW_DAYS)
    rows = (
        HomeworkSubmission.objects
        .filter(
            homework__school=school,
            homework__teacher=staff,
            homework__status=Homework.Status.PUBLISHED,
            homework__assigned_date__gte=since,
            student__section__isnull=False,
        )
        .values("student__grade__name", "student__section__name")
        .annotate(
            total=Count("id"),
            done=Count("id", filter=Q(status__in=[
                HomeworkSubmission.Status.SUBMITTED,
                HomeworkSubmission.Status.CHECKED,
            ])),
        )
        .order_by("student__grade__name", "student__section__name")
    )
    return [
        {
            "class_name": f"{r['student__grade__name']}-{r['student__section__name']}",
            "submitted": r["done"],
            "total": r["total"],
            "percent": percent(r["done"], r["total"]),
        }
        for r in rows
    ]


def my_month(school, staff, today):
    month_start = today.replace(day=1)
    counts = dict(
        StaffAttendance.objects
        .filter(school=school, staff=staff, attendance_date__gte=month_start, attendance_date__lte=today)
        .values_list("status")
        .annotate(n=Count("id"))
    )
    S = StaffAttendance.AttendanceStatus

    year_start = today.replace(month=1, day=1)
    leave_taken = (
        Leave.objects
        .filter(
            school=school,
            applicant_type=Leave.ApplicantType.STAFF,
            staff=staff,
            status=Leave.LeaveStatus.APPROVED,
            start_date__gte=year_start,
        )
        .aggregate(n=Sum("total_days"))["n"] or 0
    )

    remarks = Remark.objects.filter(
        school=school, teacher=staff, date__gte=month_start, date__lte=today,
    ).count()

    return {
        "present": counts.get(S.PRESENT, 0),
        "late": counts.get(S.LATE, 0),
        "absent": counts.get(S.ABSENT, 0),
        "half_day": counts.get(S.HALF_DAY, 0),
        "on_leave": counts.get(S.LEAVE, 0),
        "leave_taken_this_year": float(leave_taken),
        "leave_remaining": max(ANNUAL_LEAVE_DAYS - float(leave_taken), 0),
        "remarks_this_month": remarks,
    }


def check_in_status(school, staff, today):
    row = StaffAttendance.objects.filter(school=school, staff=staff, attendance_date=today).first()
    return {
        "checked_in": bool(row and row.check_in),
        "check_in_time": hhmm(row.check_in) if row else None,
        "checked_out": bool(row and row.check_out),
        "check_out_time": hhmm(row.check_out) if row else None,
        "status": row.status if row else None,
    }



class TeacherDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        school = request.school
        user_id = str(request.user.id)

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        staff = Staff.objects.filter(
            user=request.user, school=school, status=Staff.Status.ACTIVE,
        ).first()
        if staff is None:
            return CustomResponse.errorResponse(
                description="Active staff record not found for this user.", status=403,
            )

        now = timezone.now().astimezone(SCHOOL_TIME_ZONE)
        today = now.date()
        if request.query_params.get("date"):
            today = parse_date(request.query_params["date"]) or today

        application_logger.info(
            "teacher_dashboard_started",
            user_id=user_id, school_id=str(school.id), staff_id=str(staff.id), date=str(today),
        )

        try:
            entries, is_holiday = get_today_entries(school, staff, today)
            schedule = build_schedule(school, entries, today, now)

            # all periods this teacher has in any day (for marks / events scope)
            entries_all = list(
                TimetableEntry.objects
                .filter(
                    timetable__school=school,
                    timetable__status=Timetable.Status.ACTIVE,
                    teacher=staff,
                    status=TimetableEntry.Status.ACTIVE,
                )
                .only("grade_id", "section_id", "subject_id")
            )
            grade_ids = {e.grade_id for e in entries_all}
            section_ids = {e.section_id for e in entries_all}
            class_teacher_section_ids = set(
                Section.objects.filter(class_teacher=staff).values_list("id", flat=True)
            )

            main_subject = (
                TimetableEntry.objects
                .filter(id__in=[e.id for e in entries_all])
                .values("subject__name")
                .annotate(n=Count("id"))
                .order_by("-n")
                .first()
            )

            hw_card = homework_card(school, staff)
            due = marks_due(school, staff, entries_all, today)
            msg_card, recent = messages(school, staff)

            completed = sum(1 for p in schedule if p["status"] == "COMPLETED")
            ongoing = sum(1 for p in schedule if p["status"] == "ONGOING")

            data = {
                "date": str(today),
                "teacher": {
                    "id": str(staff.id),
                    "name": staff.name,
                    "photo_url": staff.profile_image,
                    "designation": (
                        f"{main_subject['subject__name']} teacher"
                        if main_subject else staff.get_staff_type_display()
                    ),
                    "is_class_teacher": bool(class_teacher_section_ids),
                },
                "header": {
                    "greeting": f"{greeting(now)}, {staff.name.split(' ')[0]}",
                    "is_holiday": is_holiday,
                    "classes_today": len(schedule),
                    "completed": completed,
                    "ongoing": ongoing,
                    "check_in": check_in_status(school, staff, today),
                },
                "cards": {
                    "attendance_to_take": attendance_card(schedule),
                    "homework_to_review": hw_card,
                    "marks_due": marks_card(due, today),
                    "unread_messages": msg_card,
                },
                "school_updates": {
                    "upcoming_events": upcoming_events(school, grade_ids, section_ids, today),
                    "calendar_video": calendar_video(today),
                    "teacher_tips": teacher_tips(today),
                },
                "today_schedule": schedule,
                "priority_alerts": priority_alerts(
                    school, staff, class_teacher_section_ids, due, hw_card, today,
                ),
                "marks_due": due,
                "recent_messages": recent,
                "homework_completion": homework_completion(school, staff, today),
                "my_month": my_month(school, staff, today),
            }

        except Exception as e:
            application_logger.exception(
                "teacher_dashboard_failed",
                user_id=user_id, school_id=str(school.id), staff_id=str(staff.id), error=str(e),
            )
            return CustomResponse.errorResponse(
                description="Failed to load teacher dashboard.", status=500,
            )

        application_logger.info(
            "teacher_dashboard_fetched",
            user_id=user_id,
            school_id=str(school.id),
            staff_id=str(staff.id),
            classes_today=len(schedule),
        )
        return CustomResponse.successResponse(
            data=data,
            description="Teacher dashboard fetched successfully.",
        )


from apps.timetable.models import TimetableTerm          # add to the imports at the top

PW_EVENTS_LIMIT = 3


# ---------------------------------------------------------------------
# helpers (prefixed pw_ so they never clash with other dashboards)
# ---------------------------------------------------------------------
def pw_current_term(school, today):
    return (
        TimetableTerm.objects
        .filter(
            school=school,
            status=TimetableTerm.Status.ACTIVE,
            start_date__lte=today,
            end_date__gte=today,
        )
        .order_by("-start_date")
        .first()
    )


def pw_is_working_day(school, today):
    if today.weekday() == 6:                                   # Sunday
        return False
    return not AcademicCalendarHoliday.objects.filter(
        calendar__school=school, date=today,
    ).exists()


def pw_students(school, academic_year):
    students = Student.objects.filter(school=school, status=Student.Status.ACTIVE)
    if academic_year:
        students = students.filter(academic_year=academic_year)
    return students


def pw_student_attendance(school, students, today):
    """Present / Absent / Late / On leave counts for today."""
    S = StudentAttendance.AttendanceStatus
    counts = (
        StudentAttendance.objects
        .filter(school=school, attendance_date=today, student__in=students)
        .aggregate(
            present=Count("id", filter=Q(status__in=[S.PRESENT, S.HALF_DAY])),
            late=Count("id", filter=Q(status=S.LATE)),
            absent=Count("id", filter=Q(status=S.ABSENT)),
            on_leave=Count("id", filter=Q(status=S.LEAVE)),
            marked=Count("id"),
        )
    )
    total = students.count()
    counts["enrolled"] = total
    counts["not_marked"] = max(total - counts["marked"], 0)
    counts["present_percentage"] = percent(counts["present"] + counts["late"], total)
    return counts


def pw_sections_not_marked(school, students, today, working_day):
    """Sections that have active students but no attendance today."""
    if not working_day:
        return []

    section_ids = set(
        students.exclude(section__isnull=True).values_list("section_id", flat=True)
    )
    marked = set(
        StudentAttendance.objects
        .filter(school=school, attendance_date=today, section_id__in=section_ids)
        .values_list("section_id", flat=True)
        .distinct()
    )
    missing = (
        Section.objects
        .select_related("grade", "class_teacher")
        .filter(id__in=section_ids - marked)
        .order_by("grade__display_order", "grade__name", "name")
    )
    return [
        {
            "section_id": str(s.id),
            "class_name": f"{s.grade.name}-{s.name}",
            "class_teacher": s.class_teacher.name if s.class_teacher_id else None,
        }
        for s in missing
    ]


def pw_marks_overdue(school, academic_year, today):
    """
    Exam papers whose result date has passed but marks are not fully entered.
    Returns {"count", "examinations": [{id, name, result_date, papers}]}
    """
    schedules = (
        ExaminationSchedule.objects
        .select_related("examination", "grade", "subject")
        .filter(
            examination__school=school,
            examination__status__in=[
                Examination.Status.SCHEDULED,
                Examination.Status.COMPLETED,
            ],
            examination__result_date__lt=today,
            exam_date__lte=today,
        )
        .annotate(entered=Count("results", distinct=True))
    )
    if academic_year:
        schedules = schedules.filter(examination__academic_year=academic_year)

    strength = dict(
        Student.objects
        .filter(school=school, status=Student.Status.ACTIVE)
        .values_list("grade_id")
        .annotate(n=Count("id"))
    )

    exams = {}
    count = 0
    for sch in schedules:
        total = strength.get(sch.grade_id, 0)
        if total and sch.entered < total:
            count += 1
            exam = exams.setdefault(sch.examination_id, {
                "examination_id": str(sch.examination_id),
                "name": sch.examination.name,
                "result_date": sch.examination.result_date,
                "papers": 0,
            })
            exam["papers"] += 1

    return {
        "count": count,
        "examinations": sorted(exams.values(), key=lambda e: e["result_date"]),
    }


def pw_section_count(students):
    return students.exclude(section__isnull=True).values("section_id").distinct().count()


# ---------------------------------------------------------------------
# API
# ---------------------------------------------------------------------
class PrincipalWebDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "dashboard.principal"

    def get(self, request):
        school = request.school
        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        now = get_school_now()
        today = now.date()
        if request.query_params.get("date"):
            today = parse_date(request.query_params["date"]) or today

        try:
            academic_year = get_current_academic_year(school, today)
            term = pw_current_term(school, today)
            working_day = pw_is_working_day(school, today)

            students = pw_students(school, academic_year)
            school_today = build_school_today(school, academic_year, today)
            attendance = pw_student_attendance(school, students, today)
            leaves = build_leave_requests(school, today)
            fees = build_fee_overview(school, academic_year, today)
            not_marked = pw_sections_not_marked(school, students, today, working_day)
            marks = pw_marks_overdue(school, academic_year, today)

            staff = school_today["staff"]
            events = build_upcoming_events(school, today)[:PW_EVENTS_LIMIT]
            for event in events:
                event["is_today"] = event["days_until"] == 0

            # ---------------- needs attention ----------------
            needs_attention = []
            if not_marked:
                needs_attention.append({
                    "type": "ATTENDANCE",
                    "title": f"{len(not_marked)} classes not marked",
                    "subtitle": "Attendance entries missing today",
                    "badge": "Pending",
                    "items": not_marked,
                })
            if marks["count"]:
                first = marks["examinations"][0]
                needs_attention.append({
                    "type": "MARKS",
                    "title": f"{marks['count']} marks entries overdue",
                    "subtitle": first["name"],
                    "badge": "Overdue",
                    "examination_id": first["examination_id"],
                })
            if leaves["pending_count"]:
                needs_attention.append({
                    "type": "LEAVE",
                    "title": f"{leaves['pending_count']} staff leave requests",
                    "subtitle": "Awaiting your review",
                    "badge": "Review",
                })
            # applications: no admissions model yet -> nothing added

            data = {
                "date": today,
                "is_working_day": working_day,
                "academic_year": (
                    {"id": str(academic_year.id), "name": academic_year.name}
                    if academic_year else None
                ),
                "term": (
                    {"id": str(term.id), "name": term.name,
                     "start_date": term.start_date, "end_date": term.end_date}
                    if term else None
                ),

                # ---------------- top cards ----------------
                "cards": {
                    "present_today": {
                        "percentage": school_today["students"]["percentage"],
                        "present": school_today["students"]["present"],
                        "total": school_today["students"]["total"],
                        "attendance_marked": school_today["students"]["attendance_marked"],
                    },
                    "total_students": {
                        "count": attendance["enrolled"],
                        "sections": pw_section_count(students),
                    },
                    "applications": None,          # no admissions model yet
                    "fees_collected": {
                        "collected": fees["collected"],
                        "total": fees["total"],
                        "collected_percentage": fees["collected_percentage"],
                    },
                },

                # ---------------- leadership overview ----------------
                "leadership_overview": {
                    "staffing": {
                        "percentage": staff["percentage"],
                        "present": staff["present"],
                        "total": staff["total"],
                        "not_marked": max(staff["total"] - staff["marked"], 0),
                        "on_leave_today": leaves["staff_on_leave_today"],
                        "leave_requests_pending": leaves["pending_count"],
                        "leave_requests": leaves["items"],
                    },
                    "campus_maintenance": None,    # no maintenance model yet
                    "fee_collection": {
                        "collected": fees["collected"],
                        "total": fees["total"],
                        "pending": fees["pending"],
                        "collected_percentage": fees["collected_percentage"],
                        "pending_percentage": fees["pending_percentage"],
                        "overdue_students": fees["overdue_students_count"],
                    },
                },

                # ---------------- school updates ----------------
                "school_updates": {
                    "upcoming_events": events,
                    "calendar_video": build_calendar_video(today),
                },

                # ---------------- attendance & follow-up ----------------
                "student_attendance": {
                    "date": today,
                    "enrolled": attendance["enrolled"],
                    "present": attendance["present"],
                    "absent": attendance["absent"],
                    "late": attendance["late"],
                    "on_leave": attendance["on_leave"],
                    "not_marked": attendance["not_marked"],
                    "present_percentage": attendance["present_percentage"],
                },
                "needs_attention": {
                    "count": len(needs_attention),
                    "items": needs_attention,
                },
            }

        except Exception:
            application_logger.exception(
                "principal_web_dashboard_failed",
                school_id=str(school.id),
                requested_by=str(request.user.id),
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch dashboard.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        application_logger.info(
            "principal_web_dashboard_fetched",
            school_id=str(school.id),
            requested_by=str(request.user.id),
            date=str(today),
        )
        return CustomResponse.successResponse(
            data=data,
            description="Dashboard fetched successfully.",
        )