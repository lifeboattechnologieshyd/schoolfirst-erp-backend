from django.urls import path

from apps.notifications.views import DeviceTokenAPIView, NotificationInboxAPIView, NotificationReadAPIView

# mounted at  notifications/  (settings/urls.py)
urlpatterns = [
    path("device", DeviceTokenAPIView.as_view()),
    path("inbox", NotificationInboxAPIView.as_view()),
    path("read", NotificationReadAPIView.as_view()),
]
