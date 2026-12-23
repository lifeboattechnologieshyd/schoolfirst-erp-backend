"""
Re-sync every active device's FCM topics with the user's current
children / staff roles (section changes, new staff, left school...).

    python manage.py sync_push_topics            # all users
    python manage.py sync_push_topics --user <id>

Run nightly (django-crontab is already in requirements).
"""
from django.core.management.base import BaseCommand

from apps.core.models import UserDeviceSession
from apps.notifications.topics import sync_device_topics


class Command(BaseCommand):
    help = "Sync FCM topic subscriptions for all active devices."

    def add_arguments(self, parser):
        parser.add_argument("--user", help="Only this user id")

    def handle(self, *args, **options):
        sessions = (
            UserDeviceSession.objects
            .filter(is_active=True)
            .exclude(fcm_token__isnull=True)
            .exclude(fcm_token="")
            .select_related("user")
        )
        if options.get("user"):
            sessions = sessions.filter(user_id=options["user"])

        done = failed = 0
        for session in sessions.iterator():
            try:
                sync_device_topics(session)
                done += 1
            except Exception as e:
                failed += 1
                self.stderr.write(f"{session.id}: {e}")

        self.stdout.write(self.style.SUCCESS(f"Synced {done} devices, {failed} failed."))
