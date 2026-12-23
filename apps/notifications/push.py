"""
Firebase Cloud Messaging (FCM) helpers - TWO Firebase projects:

    PARENT app  -> Firebase project "School First"     (school-first-53dca)
    STAFF  app  -> Firebase project "TeacherApp-Prod"  (teacherapp-prod-cd59b)

A token / topic of one project does not work in the other, so every call
says which app it is for.

Settings (env), base64 of each service-account JSON:
    FIREBASE_CREDENTIALS_PARENT
    FIREBASE_CREDENTIALS_STAFF
NAMESPACE (already in settings) prefixes topics, so dev never hits prod phones.
"""
import base64
import json

import firebase_admin
from django.conf import settings
from firebase_admin import credentials, messaging

from shared.utils.logger import application_logger

APP_PARENT = "PARENT"
APP_STAFF = "STAFF"
APPS = (APP_PARENT, APP_STAFF)

SETTING_FOR_APP = {
    APP_PARENT: "FIREBASE_CREDENTIALS_PARENT",
    APP_STAFF: "FIREBASE_CREDENTIALS_STAFF",
}

TOPIC_BATCH = 1000        # FCM: max tokens per subscribe call
MULTICAST_BATCH = 500     # FCM: max tokens per multicast
CONDITION_TOPICS = 5      # FCM: max topics in one condition

INVALID_TOKEN_CODES = ("registration-token-not-registered", "UNREGISTERED")


# =====================================================================
# INIT  (one firebase_admin App per project)
# =====================================================================
def get_firebase_app(app_key):
    """Returns the firebase App for PARENT / STAFF, or None if not configured."""
    name = f"schoolfirst_{app_key.lower()}"
    try:
        return firebase_admin.get_app(name)
    except ValueError:
        pass

    raw = getattr(settings, SETTING_FOR_APP[app_key], None)
    if not raw:
        application_logger.warning("firebase_not_configured", app=app_key)
        return None

    config = json.loads(base64.b64decode(raw).decode("utf-8"))
    return firebase_admin.initialize_app(credentials.Certificate(config), name=name)


# =====================================================================
# TOPIC NAMES   (allowed chars: a-z A-Z 0-9 - _ . ~ %)
# same names in both projects; each project only has its own app's devices
# =====================================================================
def _prefix():
    return str(getattr(settings, "NAMESPACE", "local")).lower()


def _hex(value):
    return str(value).replace("-", "")


def topic_school_all(school_id):
    return f"{_prefix()}_s_{_hex(school_id)}_all"


def topic_school_parents(school_id):
    return f"{_prefix()}_s_{_hex(school_id)}_parents"


def topic_school_staff(school_id):
    return f"{_prefix()}_s_{_hex(school_id)}_staff"


def topic_staff_type(school_id, staff_type):
    return f"{_prefix()}_s_{_hex(school_id)}_st_{str(staff_type).lower()}"


def topic_grade(grade_id):
    return f"{_prefix()}_g_{_hex(grade_id)}"


def topic_section(section_id):
    return f"{_prefix()}_sec_{_hex(section_id)}"


# =====================================================================
# SUBSCRIBE
# =====================================================================
def subscribe(app_key, tokens, topic):
    firebase_app = get_firebase_app(app_key)
    if not tokens or not firebase_app:
        return
    for i in range(0, len(tokens), TOPIC_BATCH):
        try:
            messaging.subscribe_to_topic(tokens[i:i + TOPIC_BATCH], topic, app=firebase_app)
        except Exception as e:
            application_logger.warning("fcm_subscribe_failed", app=app_key, topic=topic, error=str(e))


def unsubscribe(app_key, tokens, topic):
    firebase_app = get_firebase_app(app_key)
    if not tokens or not firebase_app:
        return
    for i in range(0, len(tokens), TOPIC_BATCH):
        try:
            messaging.unsubscribe_from_topic(tokens[i:i + TOPIC_BATCH], topic, app=firebase_app)
        except Exception as e:
            application_logger.warning("fcm_unsubscribe_failed", app=app_key, topic=topic, error=str(e))


# =====================================================================
# MESSAGE PARTS
# =====================================================================
def _data(payload):
    # FCM data values must be strings
    return {
        str(k): json.dumps(v) if isinstance(v, (dict, list)) else str(v)
        for k, v in (payload or {}).items()
        if v is not None
    }


def _android():
    return messaging.AndroidConfig(
        priority="high",
        notification=messaging.AndroidNotification(channel_id="default", sound="default"),
    )


def _apns():
    return messaging.APNSConfig(
        headers={"apns-priority": "10"},
        payload=messaging.APNSPayload(aps=messaging.Aps(sound="default")),
    )


# =====================================================================
# SEND
# =====================================================================
def send_to_topics(app_key, topics, title, body, data=None, image=None):
    """Everyone subscribed to ANY of the topics, in ONE project. Returns (success, failure)."""
    firebase_app = get_firebase_app(app_key)
    if not topics or not firebase_app:
        return 0, 0

    success = failure = 0
    topics = list(dict.fromkeys(topics))

    for i in range(0, len(topics), CONDITION_TOPICS):
        group = topics[i:i + CONDITION_TOPICS]
        kwargs = {"topic": group[0]} if len(group) == 1 else {
            "condition": " || ".join(f"'{t}' in topics" for t in group)
        }
        try:
            messaging.send(
                messaging.Message(
                    notification=messaging.Notification(title=title, body=body, image=image),
                    data=_data(data),
                    android=_android(),
                    apns=_apns(),
                    **kwargs,
                ),
                app=firebase_app,
            )
            success += 1
        except Exception as e:
            failure += 1
            application_logger.warning("fcm_topic_send_failed", app=app_key, topics=group, error=str(e))

    return success, failure


def send_to_tokens(app_key, tokens, title, body, data=None, image=None):
    """Direct to device tokens of ONE project. Returns (success, failure, invalid_tokens)."""
    firebase_app = get_firebase_app(app_key)
    tokens = [t for t in dict.fromkeys(tokens) if t]
    if not tokens or not firebase_app:
        return 0, 0, []

    success = failure = 0
    invalid = []

    for i in range(0, len(tokens), MULTICAST_BATCH):
        batch = tokens[i:i + MULTICAST_BATCH]
        try:
            response = messaging.send_each_for_multicast(
                messaging.MulticastMessage(
                    tokens=batch,
                    notification=messaging.Notification(title=title, body=body, image=image),
                    data=_data(data),
                    android=_android(),
                    apns=_apns(),
                ),
                app=firebase_app,
            )
            success += response.success_count
            failure += response.failure_count
            for token, result in zip(batch, response.responses):
                if not result.success and result.exception is not None:
                    text = f"{getattr(result.exception, 'code', '')} {result.exception}".lower()
                    if any(c.lower() in text for c in INVALID_TOKEN_CODES) or "not found" in text:
                        invalid.append(token)
        except Exception as e:
            failure += len(batch)
            application_logger.warning("fcm_multicast_failed", app=app_key, error=str(e))

    return success, failure, invalid
