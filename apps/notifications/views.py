import json

from django.db.models import Exists, OuterRef, Q
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.core.models import UserDeviceSession
from apps.notifications.models import DeviceTopicSubscription, Notification, NotificationRead, NotificationTarget
from apps.notifications.service import notify
from apps.notifications.topics import parent_students, sync_device_topics
from apps.school.models.school import Grade, Section, Staff, Student
from shared.helpers.family_zone import parse_uuid
from shared.mixins import CustomResponse
from shared.permissions import HasPermission
from shared.utils.logger import application_logger

T = NotificationTarget.TargetType


class NotificationPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


def notification_to_dict(n, is_read=None):
    item = {
        "id": str(n.id),
        "category": n.category,
        "title": n.title,
        "body": n.body,
        "image_url": n.image_url,
        "data": n.data,
        "created_at": n.created_at,
    }
    if is_read is not None:
        item["is_read"] = is_read
    return item


# =====================================================================
# DEVICE TOKEN  (both apps call this after login and on token refresh)
#   POST notifications/device   {app, device_id, device_type, fcm_token}
#        app = PARENT (School First project) | STAFF (TeacherApp-Prod project)
#   DELETE notifications/device {device_id}        (on logout)
# =====================================================================
class DeviceTokenAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        device_id = request.data.get("device_id")
        device_type = str(request.data.get("device_type") or "").upper()
        fcm_token = (request.data.get("fcm_token") or "").strip()
        app = str(request.data.get("app") or "").upper()

        if not device_id or not fcm_token:
            return CustomResponse.errorResponse(description="device_id and fcm_token are required.")
        if app not in DeviceTopicSubscription.App.values:
            return CustomResponse.errorResponse(
                description="app is required: PARENT (parent app) or STAFF (teacher app)."
            )
        if device_type not in UserDeviceSession.DeviceType.values:
            return CustomResponse.errorResponse(
                description=f"device_type must be one of {UserDeviceSession.DeviceType.values}."
            )

        # the same token must belong to only one session
        UserDeviceSession.objects.filter(fcm_token=fcm_token).exclude(
            user=request.user, device_id=device_id,
        ).update(fcm_token=None)

        session, _ = UserDeviceSession.objects.update_or_create(
            user=request.user,
            device_id=device_id,
            defaults={
                "device_type": device_type,
                "fcm_token": fcm_token,
                "app_version": request.data.get("app_version"),
                "is_active": True,
            },
        )

        try:
            topics = sync_device_topics(session, app=app)
        except Exception:
            application_logger.exception("device_topic_sync_failed", user_id=str(request.user.id))
            topics = []

        return CustomResponse.successResponse(
            data={"device_session_id": str(session.id), "app": app, "topics_count": len(topics)},
            description="Device registered for notifications.",
        )

    def delete(self, request):
        device_id = request.data.get("device_id") or request.query_params.get("device_id")
        if not device_id:
            return CustomResponse.errorResponse(description="device_id is required.")

        session = UserDeviceSession.objects.filter(user=request.user, device_id=device_id).first()
        if session:
            session.fcm_token = None
            session.save(update_fields=["fcm_token", "updated_at"])
            try:
                sync_device_topics(session)          # unsubscribes everything
            except Exception:
                application_logger.exception("device_topic_unsync_failed", user_id=str(request.user.id))

        return CustomResponse.successResponse(data={}, description="Device unregistered.")


# =====================================================================
# INBOX  (parent app + staff app) for the current X-School-Id
#   GET  notifications/inbox?category=&unread=true
#   POST notifications/read  {"notification_ids": [...]} or {"all": true}
# =====================================================================
def inbox_queryset(request):
    user = request.user
    school = request.school

    q = Q(targets__target_type=T.USER, targets__user=user)

    kids = parent_students(user).filter(school=school)
    if kids.exists():
        kid_ids = list(kids.values_list("id", flat=True))
        grade_ids = list(kids.exclude(grade__isnull=True).values_list("grade_id", flat=True))
        section_ids = list(kids.exclude(section__isnull=True).values_list("section_id", flat=True))
        q |= Q(targets__target_type__in=[T.ALL, T.PARENTS])
        q |= Q(targets__target_type=T.GRADE, targets__grade_id__in=grade_ids)
        q |= Q(targets__target_type=T.SECTION, targets__section_id__in=section_ids)
        q |= Q(targets__target_type=T.STUDENT, targets__student_id__in=kid_ids)

    staff_types = list(
        Staff.objects.filter(user=user, school=school, status=Staff.Status.ACTIVE)
        .values_list("staff_type", flat=True)
    )
    if staff_types:
        q |= Q(targets__target_type__in=[T.ALL, T.STAFF])
        q |= Q(targets__target_type=T.STAFF_TYPE, targets__staff_type__in=staff_types)

    return (
        Notification.objects
        .filter(q, school=school)
        .annotate(is_read=Exists(NotificationRead.objects.filter(notification=OuterRef("pk"), user=user)))
        .distinct()
        .order_by("-created_at")
    )


class NotificationInboxAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.school is None:
            return CustomResponse.errorResponse(description="School not found.")

        queryset = inbox_queryset(request)
        unread_count = queryset.filter(is_read=False).count()

        category = (request.query_params.get("category") or "").upper()
        if category:
            queryset = queryset.filter(category=category)
        if str(request.query_params.get("unread")).lower() == "true":
            queryset = queryset.filter(is_read=False)

        paginator = NotificationPagination()
        page = paginator.paginate_queryset(queryset, request) or []

        return CustomResponse.successResponse(
            data={
                "unread_count": unread_count,
                "notifications": [notification_to_dict(n, n.is_read) for n in page],
                "has_next": paginator.page.has_next() if paginator.page else False,
            },
            total=paginator.page.paginator.count if paginator.page else 0,
            description="Notifications fetched successfully.",
        )


class NotificationReadAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if request.school is None:
            return CustomResponse.errorResponse(description="School not found.")

        queryset = inbox_queryset(request).filter(is_read=False)

        if not request.data.get("all"):
            ids = [parse_uuid(i) for i in (request.data.get("notification_ids") or [])]
            ids = [i for i in ids if i]
            if not ids:
                return CustomResponse.errorResponse(description="notification_ids or all=true is required.")
            queryset = queryset.filter(id__in=ids)

        to_mark = list(queryset.values_list("id", flat=True))
        NotificationRead.objects.bulk_create(
            [NotificationRead(notification_id=i, user=request.user) for i in to_mark],
            ignore_conflicts=True,
        )
        return CustomResponse.successResponse(
            data={"marked": len(to_mark), "unread_count": inbox_queryset(request).filter(is_read=False).count()},
            description="Marked as read.",
        )


# =====================================================================
# BACKOFFICE
#   POST backoffice/notifications/send
#   GET  backoffice/notifications
# =====================================================================
class SendNotificationAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "notification.create"

    def post(self, request):
        try:
            school = request.school
            if school is None:
                return CustomResponse.errorResponse(description="School not found.")

            title = (request.data.get("title") or "").strip()
            body = (request.data.get("body") or "").strip()
            category = str(request.data.get("category") or Notification.Category.ANNOUNCEMENT).upper()
            raw_targets = request.data.get("targets") or []
            # form-data sends targets as a JSON string
            if isinstance(raw_targets, str):
                try:
                    raw_targets = json.loads(raw_targets)
                except ValueError:
                    raw_targets = [raw_targets]  # e.g. "PARENTS"

            # accept ["PARENTS", "STAFF"] as shorthand for [{"type": "PARENTS"}, ...]
            if isinstance(raw_targets, (dict, str)):
                raw_targets = [raw_targets]
            raw_targets = [
                {"type": t} if isinstance(t, str) else t
                for t in raw_targets
            ]
            if not all(isinstance(t, dict) for t in raw_targets):
                return CustomResponse.errorResponse(
                    description='targets must be a list like [{"type": "PARENTS"}] '
                                'or [{"type": "GRADE", "id": "<grade id>"}].'
                )

            if not title or not body:
                return CustomResponse.errorResponse(description="title and body are required.")
            if len(title) > 150:
                return CustomResponse.errorResponse(description="title must be 150 characters or less.")
            if category not in Notification.Category.values:
                return CustomResponse.errorResponse(description=f"category must be one of {Notification.Category.values}.")
            if not isinstance(raw_targets, list) or not raw_targets:
                return CustomResponse.errorResponse(description="targets must be a non-empty list.")

            targets = []
            for t in raw_targets:
                target_type = str(t.get("type") or "")

                if target_type in (T.ALL, T.PARENTS, T.STAFF):
                    targets.append({"type": target_type})

                elif target_type == T.STAFF_TYPE:
                    staff_type = str(t.get("staff_type") or "").upper()
                    if staff_type not in Staff.StaffType.values:
                        return CustomResponse.errorResponse(description=f"Invalid staff_type '{staff_type}'.")
                    targets.append({"type": target_type, "staff_type": staff_type})

                elif target_type == T.GRADE:
                    grade = Grade.objects.filter(id=parse_uuid(t.get("id")), school=school).first()
                    if not grade:
                        return CustomResponse.errorResponse(description="Grade not found.")
                    targets.append({"type": target_type, "grade_id": grade.id})

                elif target_type == T.SECTION:
                    section = Section.objects.filter(id=parse_uuid(t.get("id")), grade__school=school).first()
                    if not section:
                        return CustomResponse.errorResponse(description="Section not found.")
                    targets.append({"type": target_type, "section_id": section.id})

                elif target_type == T.STUDENT:
                    student = Student.objects.filter(id=parse_uuid(t.get("id")), school=school).first()
                    if not student:
                        return CustomResponse.errorResponse(description="Student not found.")
                    targets.append({"type": target_type, "student_id": student.id})

                else:
                    return CustomResponse.errorResponse(
                        description=f"Invalid target type '{target_type}'. Use ALL, PARENTS, STAFF, STAFF_TYPE, GRADE, SECTION or STUDENT."
                    )

            notification = notify(
                school=school,
                title=title,
                body=body,
                targets=targets,
                category=category,
                data=request.data.get("data") or {},
                image_url=request.data.get("image_url"),
                sent_by=request.user,
            )

            application_logger.info(
                "notification_created",
                school_id=str(school.id),
                requested_by=str(request.user.id),
                notification_id=str(notification.id),
                targets=len(targets),
            )

            return CustomResponse.successResponse(
                data={"id": str(notification.id), "status": notification.status},
                description="Notification is being sent.",
                status=201,
            )
        except Exception as e:
            application_logger.exception(
                "notification_creation_failed",
                school_id=str(getattr(getattr(request, "school", None), "id", None)),
                requested_by=str(getattr(request.user, "id", None)),
                error=str(e),
            )
            return CustomResponse.errorResponse(
                description="Something went wrong while sending the notification."
            )



class NotificationListAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "notification.view"

    def get(self, request):
        school = request.school
        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        queryset = (
            Notification.objects
            .filter(school=school)
            .select_related("sent_by")
            .prefetch_related("targets__grade", "targets__section", "targets__student")
            .order_by("-created_at")
        )

        category = (request.query_params.get("category") or "").upper()
        if category:
            queryset = queryset.filter(category=category)
        automatic = request.query_params.get("is_automatic")
        if automatic in ("true", "false"):
            queryset = queryset.filter(is_automatic=automatic == "true")
        search = (request.query_params.get("search") or "").strip()
        if search:
            queryset = queryset.filter(Q(title__icontains=search) | Q(body__icontains=search))

        paginator = NotificationPagination()
        page = paginator.paginate_queryset(queryset, request) or []

        data = []
        for n in page:
            item = notification_to_dict(n)
            item.update({
                "status": n.status,
                "is_automatic": n.is_automatic,
                "sent_at": n.sent_at,
                "push_success_count": n.push_success_count,
                "push_failure_count": n.push_failure_count,
                "sent_by": (
                    " ".join(p for p in [n.sent_by.first_name, n.sent_by.last_name] if p) or None
                ) if n.sent_by else None,
                "targets": [
                    {
                        "type": t.target_type,
                        "staff_type": t.staff_type,
                        "grade": t.grade.name if t.grade_id else None,
                        "section": t.section.name if t.section_id else None,
                        "student": t.student.name if t.student_id else None,
                    }
                    for t in n.targets.all()
                ],
            })
            data.append(item)

        return CustomResponse.successResponse(
            data=data,
            total=paginator.page.paginator.count if paginator.page else 0,
            description="Notifications fetched successfully.",
        )
