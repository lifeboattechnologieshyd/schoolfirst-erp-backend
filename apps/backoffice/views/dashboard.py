from datetime import date
from decimal import Decimal

from django.db.models import Count, DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth

from apps.activities.models import Activities
from apps.attendance.models import Leave, StudentAttendance, LeaveDay, StaffAttendance
from apps.bulletin.models import Bulletin
from apps.calendar.models import CalendarEvent
from apps.core.models import UserRoles, Permissions
from apps.edutainment.models import Feed
from apps.fee.models import StudentFee, StudentFeePayment
from apps.ptm.models import ParentTeacherMeeting
from apps.school.models.school import AcademicYear, Staff, Student, SchoolBanner

import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.homework.models import Homework, HomeworkSubmission
from shared.helpers import get_user_permissions
from shared.helpers.family_zone import parse_uuid
from shared.mixins import CustomResponse
from shared.permissions import HasPermission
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
        "student_pending_count": student_pending_count,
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
                "maintenance": None,
                "quick_actions": access["quick_actions"],
                "modules": access["modules"],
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
