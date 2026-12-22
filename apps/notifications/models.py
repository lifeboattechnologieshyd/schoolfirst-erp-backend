import uuid

from django.db import models

from apps.core.models import UserMaster, UserDeviceSession
from apps.school.models import School
from apps.school.models.school import Grade, Section, Staff, Student
from shared.managers import SoftDeleteManager
from shared.mixins import AuditModel


class Notification(AuditModel):
    """One message. Pushed once, kept for the in-app inbox."""

    objects = SoftDeleteManager()
    all_objects = models.Manager()

    class Category(models.TextChoices):
        ANNOUNCEMENT = "ANNOUNCEMENT", "Announcement"
        HOMEWORK = "HOMEWORK", "Homework"
        ATTENDANCE = "ATTENDANCE", "Attendance"
        EXAM = "EXAM", "Exam"
        TRANSPORT = "TRANSPORT", "Transport"
        FEE = "FEE", "Fee"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SENT = "SENT", "Sent"
        PARTIAL = "PARTIAL", "Partially sent"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="notifications")

    category = models.CharField(max_length=20, choices=Category.choices, default=Category.ANNOUNCEMENT)

    title = models.CharField(max_length=150)

    body = models.TextField()

    image_url = models.URLField(max_length=500, null=True, blank=True)

    # extra data for the app to open the right screen, e.g. {"homework_id": "..."}
    data = models.JSONField(default=dict, blank=True)

    sent_by = models.ForeignKey(
        UserMaster, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="sent_notifications",
    )

    is_automatic = models.BooleanField(default=False)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)

    topics = models.JSONField(default=list, blank=True)          # FCM topics used

    push_success_count = models.PositiveIntegerField(default=0)

    push_failure_count = models.PositiveIntegerField(default=0)

    sent_at = models.DateTimeField(null=True, blank=True)

    error = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "notifications"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["school", "-created_at"]),
            models.Index(fields=["category"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return self.title


class NotificationTarget(AuditModel):
    """Who a notification is for. One notification can have many targets."""

    objects = SoftDeleteManager()
    all_objects = models.Manager()

    class TargetType(models.TextChoices):
        ALL = "ALL", "Whole school"
        PARENTS = "PARENTS", "All parents"
        STAFF = "STAFF", "All staff"
        STAFF_TYPE = "STAFF_TYPE", "Staff type"
        GRADE = "GRADE", "Grade (parents)"
        SECTION = "SECTION", "Section (parents)"
        STUDENT = "STUDENT", "One student's parents"
        USER = "USER", "One user"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    notification = models.ForeignKey(Notification, on_delete=models.CASCADE, related_name="targets")

    target_type = models.CharField(max_length=20, choices=TargetType.choices)

    staff_type = models.CharField(max_length=30, choices=Staff.StaffType.choices, null=True, blank=True)

    grade = models.ForeignKey(Grade, on_delete=models.CASCADE, null=True, blank=True, related_name="+")

    section = models.ForeignKey(Section, on_delete=models.CASCADE, null=True, blank=True, related_name="+")

    student = models.ForeignKey(Student, on_delete=models.CASCADE, null=True, blank=True, related_name="+")

    user = models.ForeignKey(UserMaster, on_delete=models.CASCADE, null=True, blank=True, related_name="+")

    class Meta:
        db_table = "notification_targets"
        indexes = [
            models.Index(fields=["target_type"]),
            models.Index(fields=["grade"]),
            models.Index(fields=["section"]),
            models.Index(fields=["student"]),
            models.Index(fields=["user"]),
        ]


class NotificationRead(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    notification = models.ForeignKey(Notification, on_delete=models.CASCADE, related_name="reads")

    user = models.ForeignKey(UserMaster, on_delete=models.CASCADE, related_name="notification_reads")

    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "notification_reads"
        constraints = [
            models.UniqueConstraint(fields=["notification", "user"], name="unique_notification_read"),
        ]


class DeviceTopicSubscription(models.Model):
    """
    Which app (= Firebase project) a device token belongs to, and which FCM
    topics it is subscribed to (so old ones can be unsubscribed).
    """

    class App(models.TextChoices):
        PARENT = "PARENT", "Parent app (School First)"
        STAFF = "STAFF", "Teacher / staff app (TeacherApp-Prod)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    device_session = models.OneToOneField(
        UserDeviceSession, on_delete=models.CASCADE, related_name="topic_subscription",
    )

    app = models.CharField(max_length=10, choices=App.choices, default=App.PARENT)

    fcm_token = models.TextField()

    topics = models.JSONField(default=list, blank=True)

    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "device_topic_subscriptions"
