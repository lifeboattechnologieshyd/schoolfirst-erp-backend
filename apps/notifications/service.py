"""
Create + send notifications.

    notify(school, title, body, targets=[...], category=..., data={...})

targets: list of dicts
    {"type": "ALL"}                       whole school (parents + staff)
    {"type": "PARENTS"} / {"type": "STAFF"}
    {"type": "STAFF_TYPE", "staff_type": "TEACHER"}
    {"type": "GRADE", "grade_id": "..."}  parents of that grade
    {"type": "SECTION", "section_id": "..."}
    {"type": "STUDENT", "student_id": "..."}  that child's parents (direct tokens)
    {"type": "USER", "user_id": "..."}        one user (direct tokens)

Push is sent in a background thread AFTER the DB transaction commits,
so a slow FCM call never slows or breaks the API that triggered it.
"""
import threading

from django.db import close_old_connections, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import UserDeviceSession, UserMaster
from apps.notifications import push
from apps.notifications.models import DeviceTopicSubscription, Notification, NotificationTarget
from apps.notifications.topics import tokens_by_app
from apps.school.models.school import Student
from shared.utils.logger import application_logger

T = NotificationTarget.TargetType

TOPIC_TARGETS = {T.ALL, T.PARENTS, T.STAFF, T.STAFF_TYPE, T.GRADE, T.SECTION}


# =====================================================================
# CREATE
# =====================================================================
def notify(school, title, body, targets, category=Notification.Category.ANNOUNCEMENT,
           data=None, image_url=None, sent_by=None, is_automatic=False):
    notification = Notification.objects.create(
        school=school,
        category=category,
        title=title[:150],
        body=body,
        image_url=image_url,
        data=data or {},
        sent_by=sent_by,
        is_automatic=is_automatic,
    )

    NotificationTarget.objects.bulk_create([
        NotificationTarget(
            notification=notification,
            target_type=t["type"],
            staff_type=t.get("staff_type"),
            grade_id=t.get("grade_id"),
            section_id=t.get("section_id"),
            student_id=t.get("student_id"),
            user_id=t.get("user_id"),
        )
        for t in targets
    ])

    notification_id = notification.id
    transaction.on_commit(
        lambda: threading.Thread(target=_send_in_background, args=(notification_id,), daemon=True).start()
    )
    return notification


# =====================================================================
# SEND
# =====================================================================
def _parent_user_ids(student_ids):
    mobiles = set()
    for f, m, g in Student.objects.filter(id__in=student_ids).values_list(
        "father_mobile", "mother_mobile", "guardian_mobile",
    ):
        mobiles.update(x for x in (f, m, g) if x)
    if not mobiles:
        return []
    return list(UserMaster.objects.filter(mobile__in=mobiles).values_list("id", flat=True))


def _topics_for(notification, targets):
    """
    Topics per Firebase project:
        {"PARENT": [...], "STAFF": [...]}
    ALL goes to both projects (school_all topic exists in each).
    """
    school_id = notification.school_id
    parent, staff = [], []

    for t in targets:
        if t.target_type == T.ALL:
            parent.append(push.topic_school_all(school_id))
            staff.append(push.topic_school_all(school_id))
        elif t.target_type == T.PARENTS:
            parent.append(push.topic_school_parents(school_id))
        elif t.target_type == T.GRADE and t.grade_id:
            parent.append(push.topic_grade(t.grade_id))
        elif t.target_type == T.SECTION and t.section_id:
            parent.append(push.topic_section(t.section_id))
        elif t.target_type == T.STAFF:
            staff.append(push.topic_school_staff(school_id))
        elif t.target_type == T.STAFF_TYPE and t.staff_type:
            staff.append(push.topic_staff_type(school_id, t.staff_type))

    all_topic = push.topic_school_all(school_id)
    # whole school already covers everyone in that project -> one message
    if all_topic in parent:
        parent = [all_topic]
    if all_topic in staff:
        staff = [all_topic]

    return {
        push.APP_PARENT: list(dict.fromkeys(parent)),
        push.APP_STAFF: list(dict.fromkeys(staff)),
    }


def _send_in_background(notification_id):
    close_old_connections()
    try:
        send_notification(notification_id)
    finally:
        close_old_connections()


def send_notification(notification_id):
    notification = Notification.objects.filter(id=notification_id).first()
    if not notification:
        return

    targets = list(notification.targets.all())
    data = {
        **(notification.data or {}),
        "notification_id": str(notification.id),
        "category": notification.category,
        "school_id": str(notification.school_id),
    }

    success = failure = 0
    error = None

    topics = _topics_for(notification, targets)

    try:
        # ---- topic audiences, each in its own Firebase project ----
        for app_key, app_topics in topics.items():
            if app_topics:
                s, f = push.send_to_topics(
                    app_key, app_topics, notification.title, notification.body, data, notification.image_url,
                )
                success += s
                failure += f

        # ---- direct tokens ----
        #   STUDENT -> that child's parents, PARENT app only
        #   USER    -> that user, any app
        student_ids = [t.student_id for t in targets if t.target_type == T.STUDENT and t.student_id]
        user_ids = [t.user_id for t in targets if t.target_type == T.USER and t.user_id]

        token_groups = {push.APP_PARENT: [], push.APP_STAFF: []}
        if student_ids:
            token_groups[push.APP_PARENT] += tokens_by_app(_parent_user_ids(student_ids))[push.APP_PARENT]
        if user_ids:
            for app_key, tokens in tokens_by_app(user_ids).items():
                token_groups[app_key] += tokens

        for app_key, tokens in token_groups.items():
            if not tokens:
                continue
            s, f, invalid = push.send_to_tokens(
                app_key, tokens, notification.title, notification.body, data, notification.image_url,
            )
            success += s
            failure += f
            if invalid:
                UserDeviceSession.objects.filter(fcm_token__in=invalid).update(fcm_token=None)
                DeviceTopicSubscription.objects.filter(fcm_token__in=invalid).delete()

    except Exception as e:
        error = str(e)
        application_logger.exception("notification_send_failed", notification_id=str(notification.id))

    if error or (failure and not success):
        status = Notification.Status.FAILED
    elif failure:
        status = Notification.Status.PARTIAL
    else:
        status = Notification.Status.SENT

    Notification.objects.filter(id=notification.id).update(
        status=status,
        topics=topics,
        push_success_count=success,
        push_failure_count=failure,
        sent_at=timezone.now(),
        error=error,
    )

    application_logger.info(
        "notification_sent",
        notification_id=str(notification.id),
        category=notification.category,
        status=status,
        success=success,
        failure=failure,
    )


# =====================================================================
# AUTOMATIC EVENTS  (call these from the existing APIs)
# =====================================================================
def notify_homework_published(homework, section_ids):
    """Parents of the homework's sections."""
    if not section_ids:
        return None
    return notify(
        school=homework.school,
        title=f"New homework: {homework.subject.name}",
        body=f"{homework.title} · Due {homework.due_date:%d %b}",
        targets=[{"type": T.SECTION, "section_id": sid} for sid in section_ids],
        category=Notification.Category.HOMEWORK,
        data={"type": "HOMEWORK", "homework_id": str(homework.id)},
        is_automatic=True,
    )


def notify_students_absent(school, students, attendance_date):
    """One notification per absent child (their parents only)."""
    for student in students:
        notify(
            school=school,
            title="Attendance alert",
            body=f"{student.name} was marked absent on {attendance_date:%d %b %Y}.",
            targets=[{"type": T.STUDENT, "student_id": student.id}],
            category=Notification.Category.ATTENDANCE,
            data={"type": "ATTENDANCE", "student_id": str(student.id),
                  "date": str(attendance_date)},
            is_automatic=True,
        )


def notify_hall_tickets_published(school, examination, student_ids):
    if not student_ids:
        return None
    return notify(
        school=school,
        title="Hall ticket available",
        body=f"Hall ticket for {examination.name} is now available. Download it from the app.",
        targets=[{"type": T.STUDENT, "student_id": sid} for sid in student_ids],
        category=Notification.Category.EXAM,
        data={"type": "HALL_TICKET", "examination_id": str(examination.id)},
        is_automatic=True,
    )


def notify_results_published(school, examination, student_ids):
    if not student_ids:
        return None
    return notify(
        school=school,
        title="Results published",
        body=f"Results for {examination.name} are out. Check the report card in the app.",
        targets=[{"type": T.STUDENT, "student_id": sid} for sid in student_ids],
        category=Notification.Category.EXAM,
        data={"type": "REPORT_CARD", "examination_id": str(examination.id)},
        is_automatic=True,
    )


def notify_trip_started(trip, student_ids):
    if not student_ids:
        return None
    vehicle = trip.vehicle_assignment.vehicle.vehicle_number
    is_drop = getattr(trip, "direction", None) == "DROP"
    return notify(
        school=trip.school,
        title="Bus has started" if not is_drop else "Bus is on the way home",
        body=f"Bus {vehicle} has started the {'drop' if is_drop else 'pickup'} trip. Track it live in the app.",
        targets=[{"type": T.STUDENT, "student_id": sid} for sid in student_ids],
        category=Notification.Category.TRANSPORT,
        data={"type": "TRIP_STARTED", "trip_id": str(trip.id)},
        is_automatic=True,
    )
