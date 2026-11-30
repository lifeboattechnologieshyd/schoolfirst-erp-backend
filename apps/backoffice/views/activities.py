from datetime import date

from django.db import IntegrityError
from django.db.models import Q
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.activities.models import Activities, ActivitySteps
from shared.mixins import CustomResponse, CustomPageNumberPagination
from shared.permissions import HasPermission
from shared.utils.logger import application_logger


class ActivitiesListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    pagination_class = CustomPageNumberPagination
    required_permission = "activity.view"

    def get(self, request):

        try:
            queryset = Activities.objects.all().order_by("date")

            search = request.query_params.get("search")
            if search:
                queryset = queryset.filter(
                    Q(title__icontains=search) |
                    Q(theme__icontains=search) |
                    Q(description__icontains=search)
                )

            activity_date = request.query_params.get("date")
            if activity_date:
                queryset = queryset.filter(date=activity_date)

            theme = request.query_params.get("theme")
            if theme:
                queryset = queryset.filter(theme__icontains=theme)

            total = queryset.count()

            paginator = self.pagination_class()

            paginated_queryset = paginator.paginate_queryset(
                queryset,
                request,
                view=self
            )

            if paginated_queryset is None:
                paginated_queryset = queryset

            data = [
                {
                    "id": str(activity.id),
                    "date": activity.date,
                    "title": activity.title,
                    "theme": activity.theme,
                    "prompt": activity.prompt,
                    "benefit": activity.benefit,
                    "youtube_video_url": activity.youtube_video_url,
                    "description": activity.description,
                    "image": activity.image,
                }
                for activity in paginated_queryset
            ]

            return CustomResponse.successResponse(
                data=data,
                total=total,
                description="Activities fetched successfully."
            )

        except Exception as e:

            application_logger.exception(
                f"Activities list error: {str(e)}"
            )

            return CustomResponse.errorResponse(
                description="Unable to fetch activities."
            )

class ActivitiesCreateAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "activity.view"


    def post(self, request):

        try:
            data = request.data

            activity_date = data.get("date")
            title = data.get("title")

            if not activity_date:
                return CustomResponse.errorResponse(
                    description="Date is required."
                )

            if not title:
                return CustomResponse.errorResponse(
                    description="Title is required."
                )

            try:
                activity_date = date.fromisoformat(activity_date)
            except (ValueError, TypeError):
                return CustomResponse.errorResponse(
                    description="Invalid date format. Use YYYY-MM-DD."
                )

            if Activities.objects.filter(date=activity_date).exists():
                return CustomResponse.errorResponse(
                    description="An activity already exists for this date."
                )

            activity = Activities.objects.create(
                date=activity_date,
                title=title,
                theme=data.get("theme"),
                prompt=data.get("prompt"),
                benefit=data.get("benefit"),
                youtube_video_url=data.get("youtube_video_url"),
                description=data.get("description"),
                image=data.get("image"),
            )

            application_logger.info(
                f"Activity created successfully: {activity.id}"
            )

            return CustomResponse.successResponse(
                data={
                    "id": str(activity.id),
                    "date": activity.date,
                    "title": activity.title,
                },
                total=1,
                description="Activity created successfully."
            )

        except Exception as e:
            application_logger.exception(
                f"Activity creation error: {str(e)}"
            )
            return CustomResponse.errorResponse(
                description="Unable to create activity."
            )


ACTIVITY_OPTIONAL_FIELDS = {
    # field name: max length (None = TextField, no limit)
    "theme": 255,
    "prompt": 500,
    "benefit": None,
    "youtube_video_url": 500,
    "description": None,
    "image": 500,
}


class ActivitiesUpdateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "activity.update"

    def put(self, request, activity_id):

        application_logger.info(
            "activity_update_started",
            user_id=str(request.user.id),
            activity_id=str(activity_id),
        )

        try:

            # --------------------------------------------------
            # Activity
            # --------------------------------------------------

            # Activities has no SoftDeleteManager, so filter is_deleted by hand
            activity = Activities.objects.filter(
                id=activity_id,
                is_deleted=False,
            ).first()

            if activity is None:

                application_logger.warning(
                    "activity_update_failed",
                    user_id=str(request.user.id),
                    activity_id=str(activity_id),
                    reason="activity_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Activity not found.",
                )

            data = request.data
            updated_fields = []

            # --------------------------------------------------
            # Date (optional, cannot be empty, one activity per date)
            # --------------------------------------------------

            if "date" in data:

                if not data.get("date"):
                    return CustomResponse.errorResponse(
                        description="Date cannot be empty.",
                    )

                try:
                    new_date = date.fromisoformat(str(data.get("date")))
                except (ValueError, TypeError):
                    return CustomResponse.errorResponse(
                        description="Invalid date format. Use YYYY-MM-DD.",
                    )

                if new_date != activity.date:

                    # date is unique=True in the database, including
                    # soft-deleted rows, so check all rows (not only active)
                    if Activities.objects.filter(
                        date=new_date,
                    ).exclude(
                        id=activity.id,
                    ).exists():

                        application_logger.warning(
                            "activity_update_failed",
                            user_id=str(request.user.id),
                            activity_id=str(activity.id),
                            date=str(new_date),
                            reason="date_already_used",
                        )

                        return CustomResponse.errorResponse(
                            description="An activity already exists for this date.",
                        )

                    activity.date = new_date
                    updated_fields.append("date")

            # --------------------------------------------------
            # Title (optional, cannot be empty)
            # --------------------------------------------------

            if "title" in data:

                title = str(data.get("title") or "").strip()

                if not title:
                    return CustomResponse.errorResponse(
                        description="Title cannot be empty.",
                    )

                if len(title) > 255:
                    return CustomResponse.errorResponse(
                        description="Title must be at most 255 characters.",
                    )

                activity.title = title
                updated_fields.append("title")

            # --------------------------------------------------
            # Optional fields ("" or null clears them)
            # --------------------------------------------------

            for field_name, max_length in ACTIVITY_OPTIONAL_FIELDS.items():

                if field_name not in data:
                    continue

                value = data.get(field_name)
                value = str(value).strip() if value is not None else None
                value = value or None

                if value and max_length and len(value) > max_length:
                    return CustomResponse.errorResponse(
                        description=f"{field_name} must be at most {max_length} characters.",
                    )

                setattr(activity, field_name, value)
                updated_fields.append(field_name)

            if not updated_fields:
                return CustomResponse.errorResponse(
                    description="No fields to update.",
                )

            # --------------------------------------------------
            # Save
            # --------------------------------------------------

            try:
                activity.save(
                    update_fields=updated_fields + ["updated_at"],
                )
            except IntegrityError:
                # Two requests saving the same date at the same moment
                return CustomResponse.errorResponse(
                    description="An activity already exists for this date.",
                )

            application_logger.info(
                "activity_updated",
                user_id=str(request.user.id),
                activity_id=str(activity.id),
                updated_fields=updated_fields,
            )

            return CustomResponse.successResponse(
                data={
                    "id": str(activity.id),
                    "date": activity.date,
                    "title": activity.title,
                    "theme": activity.theme,
                    "prompt": activity.prompt,
                    "benefit": activity.benefit,
                    "youtube_video_url": activity.youtube_video_url,
                    "description": activity.description,
                    "image": activity.image,
                },
                description="Activity updated successfully.",
            )

        except Exception as e:

            application_logger.exception(
                "activity_update_failed",
                user_id=str(request.user.id),
                activity_id=str(activity_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to update activity.",
            )


class ActivityStepsAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]






    def get(self, request, activity_id):

        try:
            activity = self.get_activity(activity_id)

            steps = activity.activity_steps.all()

            data = [
                {
                    "id": str(step.id),
                    "step_number": step.step_number,
                    "title": step.title,
                    "description": step.description,
                    "image": step.image,
                }
                for step in steps
            ]

            return CustomResponse.successResponse(
                data=data,
                total=len(data),
                description="Activity steps fetched successfully."
            )

        except Activities.DoesNotExist:
            return CustomResponse.errorResponse(
                description="Activity not found."
            )

        except Exception as e:
            application_logger.exception(
                f"Activity steps fetch error: {str(e)}"
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch activity steps."
            )

    def post(self, request, activity_id):

        try:
            activity = self.get_activity(activity_id)
            data = request.data

            step_number = data.get("step_number")
            description = data.get("description")

            if step_number is None:
                return CustomResponse.errorResponse(
                    description="Step number is required."
                )

            if not description:
                return CustomResponse.errorResponse(
                    description="Step description is required."
                )

            try:
                step_number = int(step_number)
                if step_number <= 0:
                    raise ValueError
            except (ValueError, TypeError):
                return CustomResponse.errorResponse(
                    description="Step number must be a positive integer."
                )

            if ActivitySteps.objects.filter(
                activities=activity,
                step_number=step_number
            ).exists():
                return CustomResponse.errorResponse(
                    description="This step number already exists."
                )

            step = ActivitySteps.objects.create(
                activities=activity,
                step_number=step_number,
                title=data.get("title"),
                description=description,
                image=data.get("image"),
            )

            return CustomResponse.successResponse(
                data={
                    "id": str(step.id),
                    "step_number": step.step_number,
                    "title": step.title,
                    "description": step.description,
                    "image": step.image,
                },
                total=1,
                description="Activity step created successfully."
            )

        except Activities.DoesNotExist:
            return CustomResponse.errorResponse(
                description="Activity not found."
            )

        except Exception as e:
            application_logger.exception(
                f"Activity step creation error: {str(e)}"
            )
            return CustomResponse.errorResponse(
                description="Unable to create activity step."
            )