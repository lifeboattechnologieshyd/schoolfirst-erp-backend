"""
Which topics a device belongs to, and keeping FCM subscriptions in sync.

PARENT app device -> for each child: school_all, school_parents, grade, section
STAFF  app device -> for each school: school_all, school_staff, staff_type

The app (= Firebase project) of a device is stored in DeviceTopicSubscription.app.
Devices that never called notifications/device are parent sessions from the
parent verify-otp (the staff login does not save tokens) -> PARENT.
"""
from django.db.models import Q

from apps.core.models import UserDeviceSession
from apps.notifications import push
from apps.notifications.models import DeviceTopicSubscription
from apps.school.models.school import Staff, Student

App = DeviceTopicSubscription.App


def parent_students(user):
    """Same matching as parent login: father / mother / guardian mobile."""
    mobile = getattr(user, "mobile", None)
    if not mobile:
        return Student.objects.none()
    return Student.objects.filter(
        Q(father_mobile=mobile) | Q(mother_mobile=mobile) | Q(guardian_mobile=mobile),
        status=Student.Status.ACTIVE,
    )


def parent_topics(user):
    topics = set()
    for school_id, grade_id, section_id in parent_students(user).values_list(
        "school_id", "grade_id", "section_id",
    ):
        topics.add(push.topic_school_all(school_id))
        topics.add(push.topic_school_parents(school_id))
        if grade_id:
            topics.add(push.topic_grade(grade_id))
        if section_id:
            topics.add(push.topic_section(section_id))
    return topics


def staff_topics(user):
    topics = set()
    for school_id, staff_type in Staff.objects.filter(
        user=user, status=Staff.Status.ACTIVE,
    ).values_list("school_id", "staff_type"):
        topics.add(push.topic_school_all(school_id))
        topics.add(push.topic_school_staff(school_id))
        topics.add(push.topic_staff_type(school_id, staff_type))
    return topics


def topics_for(user, app):
    return sorted(staff_topics(user) if app == App.STAFF else parent_topics(user))


def device_app(device_session):
    sub = DeviceTopicSubscription.objects.filter(device_session=device_session).only("app").first()
    return sub.app if sub else App.PARENT


def sync_device_topics(device_session, app=None):
    """
    Subscribe this device's token to its user's topics IN ITS OWN PROJECT,
    and drop topics it should no longer have.
    app: PARENT / STAFF. None = keep what is stored (default PARENT).
    """
    sub = DeviceTopicSubscription.objects.filter(device_session=device_session).first()
    app = app or (sub.app if sub else App.PARENT)
    token = device_session.fcm_token

    # token removed / session inactive -> leave everything
    if not token or not device_session.is_active:
        if sub:
            for topic in sub.topics:
                push.unsubscribe(sub.app, [sub.fcm_token], topic)
            sub.delete()
        return []

    wanted = set(topics_for(device_session.user, app))

    if sub and (sub.fcm_token != token or sub.app != app):
        # new token or other app -> old token leaves all its topics
        for topic in sub.topics:
            push.unsubscribe(sub.app, [sub.fcm_token], topic)
        current = set()
    else:
        current = set(sub.topics) if sub else set()

    for topic in wanted - current:
        push.subscribe(app, [token], topic)
    for topic in current - wanted:
        push.unsubscribe(app, [token], topic)

    DeviceTopicSubscription.objects.update_or_create(
        device_session=device_session,
        defaults={"app": app, "fcm_token": token, "topics": sorted(wanted)},
    )
    return sorted(wanted)


def tokens_by_app(user_ids):
    """{"PARENT": [tokens], "STAFF": [tokens]} for these users' active devices."""
    result = {App.PARENT: [], App.STAFF: []}
    sessions = (
        UserDeviceSession.objects
        .filter(user_id__in=user_ids, is_active=True)
        .exclude(fcm_token__isnull=True)
        .exclude(fcm_token="")
        .select_related("topic_subscription")
    )
    for session in sessions:
        sub = getattr(session, "topic_subscription", None)
        app = sub.app if sub else App.PARENT
        result[app].append(session.fcm_token)
    return result
