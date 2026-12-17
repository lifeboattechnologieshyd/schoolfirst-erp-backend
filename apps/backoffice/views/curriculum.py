import uuid
from io import BytesIO

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.curriculum.models import Curriculum, CurriculumCategory, CurriculumSubject, CurriculumLesson, \
    CurriculumLessonPage, CurriculumPageContent
from apps.vocabbee.models import Grades
from shared.mixins import CustomResponse
from shared.permissions import HasPermission
from shared.utils.logger import application_logger



import logging

from django.db import transaction
from django.db.models import Q, Max, Count, Prefetch
from django.shortcuts import get_object_or_404

from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated




def get_active_record(model, record_id):
    return model.objects.filter(
        id=record_id,
        is_deleted=False
    ).first()


def validate_required_fields(data, fields):
    for field in fields:
        if data.get(field) in (None, ""):
            return f"{field.replace('_', ' ').title()} is required."

    return None


def validate_parent(model, parent_id):
    if not parent_id:
        return None

    return model.objects.filter(
        id=parent_id,
        is_deleted=False
    ).first()


def create_record(model, data):
    with transaction.atomic():
        return model.objects.create(**data)


def update_record(obj, data):
    with transaction.atomic():
        for field, value in data.items():
            setattr(obj, field, value)

        obj.save()

    return obj


def soft_delete_record(obj):
    obj.is_deleted = True
    obj.save(update_fields=["is_deleted"])

def refresh_total_lessons(subject):
    if subject is None:
        return
    subject.total_lessons = CurriculumLesson.objects.filter(
        subject=subject, is_deleted=False
    ).count()
    subject.save(update_fields=["total_lessons"])


class CurriculumListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.view"

    def get(self, request):
        try:
            grade_id = request.query_params.get("grade_id")
            search = request.query_params.get("search")

            # grades already sorted, fetched in ONE query for all curriculums
            active_grades = Grades.objects.filter(
                is_active=True,
            ).order_by("sort_order", "name")

            queryset = Curriculum.objects.filter(
                is_active=True,
                is_deleted=False
            ).prefetch_related(
                Prefetch("grades", queryset=active_grades, to_attr="active_grades")
            ).order_by("serial_number")

            if grade_id:
                queryset = queryset.filter(
                    grades__id=grade_id,
                    grades__is_active=True
                ).distinct()

            if search:
                queryset = queryset.filter(
                    Q(title__icontains=search) |
                    Q(description__icontains=search)
                )

            curriculum_ids = [obj.id for obj in queryset]

            # ---------- subject count per (curriculum, grade) : 1 query ----------
            subjects = CurriculumSubject.objects.filter(
                curriculum_id__in=curriculum_ids,
                is_deleted=False,
                is_active=True,
            )
            if grade_id:
                subjects = subjects.filter(grade_id=grade_id)

            subject_counts = {}
            for row in subjects.values("curriculum_id", "grade_id").annotate(n=Count("id")):
                subject_counts[(row["curriculum_id"], row["grade_id"])] = row["n"]

            # ---------- lesson count per (curriculum, grade) : 1 query ----------
            lessons = CurriculumLesson.objects.filter(
                subject__curriculum_id__in=curriculum_ids,
                subject__is_deleted=False,
                subject__is_active=True,
                is_deleted=False,
                is_active=True,
            )
            if grade_id:
                lessons = lessons.filter(subject__grade_id=grade_id)

            lesson_counts = {}
            for row in lessons.values("subject__curriculum_id", "subject__grade_id").annotate(n=Count("id")):
                lesson_counts[(row["subject__curriculum_id"], row["subject__grade_id"])] = row["n"]

            data = []

            for obj in queryset:
                grade_data = []
                total_subjects = 0
                total_lessons = 0

                for grade in obj.active_grades:          # already sorted by sort_order
                    if grade_id and str(grade.id) != str(grade_id):
                        continue

                    g_subjects = subject_counts.get((obj.id, grade.id), 0)
                    g_lessons = lesson_counts.get((obj.id, grade.id), 0)
                    total_subjects += g_subjects
                    total_lessons += g_lessons

                    grade_data.append({
                        "id": str(grade.id),
                        "name": grade.name,
                        "sort_order": grade.sort_order,
                        "subject_count": g_subjects,
                        "lesson_count": g_lessons,
                    })

                data.append({
                    "id": str(obj.id),
                    "title": obj.title,
                    "description": obj.description,
                    "grades": grade_data,
                    "subject_count": total_subjects,
                    "lesson_count": total_lessons,
                    "thumbnail_image": obj.thumbnail_image,
                    "serial_number": obj.serial_number,
                    "is_active": obj.is_active,
                    "created_at": obj.created_at,
                })

            return CustomResponse.successResponse(
                data=data,
                total=len(data),
                description="Curriculums fetched successfully."
            )

        except Exception:
            application_logger.exception(
                "Error fetching curriculums"
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch curriculums."
            )

class CurriculumCreateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.create"

    def post(self, request):
        try:
            data = request.data

            error = validate_required_fields(
                data, ["title", "grade_ids"]
            )
            if error:
                return CustomResponse.errorResponse(
                    description=error
                )

            grade_ids = data.get("grade_ids")

            if not isinstance(grade_ids, list) or not grade_ids:
                return CustomResponse.errorResponse(
                    description="Please provide at least one grade."
                )

            grade_ids = list(set(grade_ids))

            grades = Grades.objects.filter(
                id__in=grade_ids,
                is_active=True
            )

            if grades.count() != len(grade_ids):
                return CustomResponse.errorResponse(
                    description="One or more invalid grade IDs."
                )

            curriculum = Curriculum.objects.create(
                title=data.get("title"),
                description=data.get("description"),
                thumbnail_image=data.get("thumbnail_image"),
                serial_number=data.get("serial_number", 1),
                is_active=data.get("is_active", True)
            )

            curriculum.grades.set(grades)

            grade_data = [
                {
                    "id": str(grade.id),
                    "name": grade.name
                }
                for grade in grades
            ]

            return CustomResponse.successResponse(
                data={
                    "id": str(curriculum.id),
                    "title": curriculum.title,
                    "grades": grade_data
                },
                description="Curriculum created successfully."
            )

        except Exception:
            application_logger.exception(
                "Error creating curriculum"
            )
            return CustomResponse.errorResponse(
                description="Unable to create curriculum."
            )

class CurriculumUpdateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.update"

    def put(self, request, curriculum_id):
        try:
            curriculum = get_active_record(
                Curriculum, curriculum_id
            )

            if not curriculum:
                return CustomResponse.errorResponse(
                    description="Curriculum not found."
                )

            data = request.data

            allowed_fields = [
                "title",
                "description",
                "thumbnail_image",
                "serial_number",
                "is_active"
            ]

            for field in allowed_fields:
                if field in data:
                    setattr(
                        curriculum,
                        field,
                        data.get(field)
                    )

            if "grade_ids" in data:

                grade_ids = data.get("grade_ids")

                if not isinstance(grade_ids, list):
                    return CustomResponse.errorResponse(
                        description="Grade IDs must be a list."
                    )

                grade_ids = list(set(grade_ids))

                grades = Grades.objects.filter(
                    id__in=grade_ids,
                    is_active=True
                )

                if grades.count() != len(grade_ids):
                    return CustomResponse.errorResponse(
                        description="One or more invalid grade IDs."
                    )

                curriculum.grades.set(grades)

            curriculum.save()

            grade_data = [
                {
                    "id": str(grade.id),
                    "name": grade.name
                }
                for grade in curriculum.grades.filter(
                    is_active=True
                )
            ]

            return CustomResponse.successResponse(
                data={
                    "id": str(curriculum.id),
                    "title": curriculum.title,
                    "grades": grade_data
                },
                description="Curriculum updated successfully."
            )

        except Exception:
            application_logger.exception(
                "Error updating curriculum"
            )
            return CustomResponse.errorResponse(
                description="Unable to update curriculum."
            )

class CurriculumDeleteAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.delete"

    def delete(self, request, curriculum_id):
        try:
            curriculum = get_active_record(
                Curriculum, curriculum_id
            )

            if not curriculum:
                return CustomResponse.errorResponse(
                    description="Curriculum not found."
                )

            soft_delete_record(curriculum)

            return CustomResponse.successResponse(
                data={},
                description="Curriculum deleted successfully."
            )

        except Exception:
            application_logger.exception(
                "Error deleting curriculum"
            )
            return CustomResponse.errorResponse(
                description="Unable to delete curriculum."
            )



class CurriculumCategoryListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.category.view"

    def get(self, request):
        try:
            queryset = CurriculumCategory.objects.filter(
                is_deleted=False
            ).select_related("curriculum")

            curriculum_id = request.query_params.get(
                "curriculum_id"
            )
            search = request.query_params.get("search")

            if curriculum_id:
                queryset = queryset.filter(
                    curriculum_id=curriculum_id
                )

            if search:
                queryset = queryset.filter(
                    name__icontains=search
                )

            queryset = queryset.order_by("serial_number")

            data = [
                {
                    "id": str(obj.id),
                    "curriculum_id": str(obj.curriculum_id),
                    "curriculum": obj.curriculum.title,
                    "name": obj.name,
                    "description": obj.description,
                    "thumbnail_image": obj.thumbnail_image,
                    "serial_number": obj.serial_number,
                    "is_active": obj.is_active,
                }
                for obj in queryset
            ]

            return CustomResponse.successResponse(
                data=data,
                total=queryset.count(),
                description="Categories fetched successfully."
            )

        except Exception:
            application_logger.exception(
                "Error fetching curriculum categories"
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch categories."
            )


class CurriculumCategoryCreateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.category.create"

    def post(self, request):
        try:
            data = request.data

            error = validate_required_fields(
                data, ["curriculum_id", "name"]
            )
            if error:
                return CustomResponse.errorResponse(
                    description=error
                )

            curriculum = validate_parent(
                Curriculum, data.get("curriculum_id")
            )

            if not curriculum:
                return CustomResponse.errorResponse(
                    description="Curriculum not found."
                )

            category = CurriculumCategory.objects.create(
                curriculum=curriculum,
                name=data.get("name"),
                description=data.get("description"),
                thumbnail_image=data.get("thumbnail_image"),
                serial_number=data.get("serial_number", 1),
                is_active=data.get("is_active", True)
            )

            return CustomResponse.successResponse(
                data={
                    "id": str(category.id),
                    "curriculum_id": str(curriculum.id),
                    "name": category.name,
                },
                description="Category created successfully."
            )

        except Exception:
            application_logger.exception(
                "Error creating curriculum category"
            )
            return CustomResponse.errorResponse(
                description="Unable to create category."
            )



class CurriculumCategoryUpdateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.category.update"

    def put(self, request, category_id):
        try:
            category = get_active_record(
                CurriculumCategory, category_id
            )

            if not category:
                return CustomResponse.errorResponse(
                    description="Category not found."
                )

            data = request.data

            if "curriculum_id" in data:
                curriculum = validate_parent(
                    Curriculum, data.get("curriculum_id")
                )
                if not curriculum:
                    return CustomResponse.errorResponse(
                        description="Curriculum not found."
                    )
                category.curriculum = curriculum

            for field in [
                "name",
                "description",
                "thumbnail_image",
                "serial_number",
                "is_active",
            ]:
                if field in data:
                    setattr(category, field, data.get(field))

            category.save()

            return CustomResponse.successResponse(
                data={
                    "id": str(category.id),
                    "name": category.name,
                },
                description="Category updated successfully."
            )

        except Exception:
            application_logger.exception(
                "Error updating curriculum category"
            )
            return CustomResponse.errorResponse(
                description="Unable to update category."
            )



class CurriculumCategoryDeleteAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.category.delete"

    def delete(self, request, category_id):
        try:
            category = get_active_record(
                CurriculumCategory, category_id
            )

            if not category:
                return CustomResponse.errorResponse(
                    description="Category not found."
                )

            soft_delete_record(category)

            return CustomResponse.successResponse(
                data={},
                description="Category deleted successfully."
            )

        except Exception:
            application_logger.exception(
                "Error deleting curriculum category"
            )
            return CustomResponse.errorResponse(
                description="Unable to delete category."
            )



class CurriculumSubjectListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.subject.view"

    def get(self, request):
        try:
            queryset = CurriculumSubject.objects.filter(
                is_deleted=False
            ).select_related(
                "curriculum",
                "grade"
            )

            curriculum_id = request.query_params.get("curriculum_id")
            grade_id = request.query_params.get("grade_id")
            search = request.query_params.get("search")

            if curriculum_id:
                queryset = queryset.filter(
                    curriculum_id=curriculum_id
                )

            if grade_id:
                queryset = queryset.filter(
                    grade_id=grade_id
                )

            if search:
                queryset = queryset.filter(
                    name__icontains=search
                )

            queryset = queryset.order_by("serial_number")

            data = [
                {
                    "id": str(obj.id),
                    "curriculum_id": str(obj.curriculum_id),
                    "curriculum": obj.curriculum.title,
                    "grade_id": str(obj.grade_id),
                    "grade": obj.grade.name,
                    "name": obj.name,
                    "description": obj.description,
                    "thumbnail_image": obj.thumbnail_image,
                    "total_lessons": obj.total_lessons,
                    "serial_number": obj.serial_number,
                    "is_active": obj.is_active,
                    "created_at": obj.created_at,
                }
                for obj in queryset
            ]

            return CustomResponse.successResponse(
                data=data,
                total=len(data),
                description="Subjects fetched successfully."
            )

        except Exception:
            application_logger.exception(
                "Error fetching curriculum subjects"
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch subjects."
            )


class CurriculumSubjectCreateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.subject.create"

    def post(self, request):

        data = request.data

        try:

            # --------------------------------------------------
            # Required fields
            # --------------------------------------------------

            name = str(data.get("name") or "").strip()

            if not data.get("curriculum_id"):
                return CustomResponse.errorResponse(
                    description="curriculum_id is required."
                )

            if not name:
                return CustomResponse.errorResponse(
                    description="name is required."
                )

            if len(name) > 150:
                return CustomResponse.errorResponse(
                    description="name must be at most 150 characters."
                )

            # grade_ids (new) or grade_id (old clients)
            grade_ids = data.get("grade_ids")

            if grade_ids in (None, "", []) and data.get("grade_id"):
                grade_ids = [data.get("grade_id")]

            if not isinstance(grade_ids, list) or not grade_ids:
                return CustomResponse.errorResponse(
                    description="grade_ids is required and must be a non-empty list."
                )

            # remove duplicates, keep order
            grade_ids = list(dict.fromkeys(str(grade_id) for grade_id in grade_ids))

            # --------------------------------------------------
            # Curriculum
            # --------------------------------------------------

            curriculum = validate_parent(
                Curriculum,
                data.get("curriculum_id")
            )

            if not curriculum:
                return CustomResponse.errorResponse(
                    description="Curriculum not found."
                )

            # --------------------------------------------------
            # Grades: must exist, be active, and be assigned to
            # this curriculum. Any invalid grade -> nothing is created.
            # --------------------------------------------------

            valid_uuids = []
            invalid_ids = []

            for grade_id in grade_ids:
                try:
                    valid_uuids.append(uuid.UUID(grade_id))
                except (ValueError, TypeError, AttributeError):
                    invalid_ids.append(grade_id)

            if invalid_ids:
                return CustomResponse.errorResponse(
                    description="Invalid grade id(s).",
                    data={"invalid_grade_ids": invalid_ids},
                )

            assigned_grades = {
                grade.id: grade
                for grade in curriculum.grades.filter(
                    id__in=valid_uuids,
                    is_active=True,
                    is_deleted=False,
                )
            }

            not_assigned = [
                str(grade_uuid)
                for grade_uuid in valid_uuids
                if grade_uuid not in assigned_grades
            ]

            if not_assigned:
                return CustomResponse.errorResponse(
                    description=(
                        "Some grades were not found or are not assigned "
                        "to this curriculum."
                    ),
                    data={"invalid_grade_ids": not_assigned},
                )

            # --------------------------------------------------
            # Skip grades that already have this subject
            # (CurriculumSubject has no SoftDeleteManager ->
            #  filter is_deleted by hand; name match ignores case)
            # --------------------------------------------------

            existing_grade_ids = set(
                CurriculumSubject.objects.filter(
                    curriculum=curriculum,
                    grade_id__in=assigned_grades.keys(),
                    name__iexact=name,
                    is_deleted=False,
                ).values_list(
                    "grade_id",
                    flat=True,
                )
            )

            # --------------------------------------------------
            # Create one subject per remaining grade
            # --------------------------------------------------

            created = []
            skipped = []

            with transaction.atomic():

                for grade_uuid in valid_uuids:

                    grade = assigned_grades[grade_uuid]

                    if grade.id in existing_grade_ids:
                        skipped.append(
                            {
                                "grade_id": str(grade.id),
                                "grade": grade.name,
                                "reason": "Subject already exists",
                            }
                        )
                        continue

                    subject = CurriculumSubject.objects.create(
                        curriculum=curriculum,
                        grade=grade,
                        name=name,
                        description=data.get("description"),
                        thumbnail_image=data.get("thumbnail_image"),
                        serial_number=data.get("serial_number") or 1,
                        is_active=data.get("is_active", True),
                    )

                    created.append(
                        {
                            "id": str(subject.id),
                            "grade_id": str(grade.id),
                            "grade": grade.name,
                            "name": subject.name,
                        }
                    )

            application_logger.info(
                "curriculum_subjects_created",
                user_id=str(request.user.id),
                curriculum_id=str(curriculum.id),
                name=name,
                created_count=len(created),
                skipped_count=len(skipped),
            )

            if not created:
                description = "Subject already exists for all selected grades."
            elif skipped:
                description = f"Subject created for {len(created)} grade(s); {len(skipped)} skipped."
            else:
                description = f"Subject created for {len(created)} grade(s)."

            return CustomResponse.successResponse(
                data={
                    "curriculum_id": str(curriculum.id),
                    "created": created,
                    "skipped": skipped,
                    "created_count": len(created),
                    "skipped_count": len(skipped),
                },
                description=description,
            )

        except Exception as e:

            application_logger.exception(
                "curriculum_subject_create_failed",
                user_id=str(request.user.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to create subject."
            )


class CurriculumSubjectUpdateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.subject.update"

    def put(self, request, subject_id):
        try:
            subject = get_active_record(
                CurriculumSubject,
                subject_id
            )

            if not subject:
                return CustomResponse.errorResponse(
                    description="Subject not found."
                )

            data = request.data

            curriculum = subject.curriculum
            grade = subject.grade

            if "curriculum_id" in data:
                curriculum = validate_parent(
                    Curriculum,
                    data.get("curriculum_id")
                )

                if not curriculum:
                    return CustomResponse.errorResponse(
                        description="Curriculum not found."
                    )

            if "grade_id" in data:
                grade = Grades.objects.filter(
                    id=data.get("grade_id"),
                    is_active=True
                ).first()

                if not grade:
                    return CustomResponse.errorResponse(
                        description="Grade not found."
                    )

            if not curriculum.grades.filter(
                id=grade.id,
                is_active=True
            ).exists():
                return CustomResponse.errorResponse(
                    description="Selected grade is not assigned to this curriculum."
                )

            subject.curriculum = curriculum
            subject.grade = grade

            for field in [
                "name",
                "description",
                "thumbnail_image",
                "serial_number",
                "is_active",
            ]:
                if field in data:
                    setattr(
                        subject,
                        field,
                        data.get(field)
                    )

            subject.save()

            return CustomResponse.successResponse(
                data={
                    "id": str(subject.id),
                    "curriculum_id": str(subject.curriculum_id),
                    "grade_id": str(subject.grade_id),
                    "grade": subject.grade.name,
                    "name": subject.name,
                },
                description="Subject updated successfully."
            )

        except Exception:
            application_logger.exception(
                "Error updating curriculum subject"
            )
            return CustomResponse.errorResponse(
                description="Unable to update subject."
            )


class CurriculumSubjectDeleteAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.subject.delete"

    def delete(self, request, subject_id):
        try:
            subject = get_active_record(
                CurriculumSubject, subject_id
            )

            if not subject:
                return CustomResponse.errorResponse(
                    description="Subject not found."
                )

            soft_delete_record(subject)

            return CustomResponse.successResponse(
                data={},
                description="Subject deleted successfully."
            )

        except Exception:
            application_logger.exception(
                "Error deleting curriculum subject"
            )
            return CustomResponse.errorResponse(
                description="Unable to delete subject."
            )

def validate_lesson_content(content_format, pdf_url, page_count=0, total_pages=None):
    """
    Returns (cleaned_dict, error). cleaned_dict holds content_format,
    pdf_url and total_pages to save.

    PDF lesson  : pdf_url required; can't switch while it still has pages.
    PAGES lesson: pdf_url cleared; total_pages = real page count.
    """
    if content_format not in CurriculumLesson.ContentFormat.values:
        return None, "Invalid content_format. Use PAGES or PDF."

    if content_format == CurriculumLesson.ContentFormat.PDF:
        pdf_url = (pdf_url or "").strip()

        if not pdf_url:
            return None, "pdf_url is required for a PDF lesson."

        if len(pdf_url) > 500:
            return None, "pdf_url can be at most 500 characters."

        if not pdf_url.lower().split("?")[0].endswith(".pdf"):
            return None, "pdf_url must point to a .pdf file."

        if page_count:
            return None, (
                "This lesson has pages. Delete its pages before changing it to a PDF lesson."
            )

        try:
            pdf_pages = int(total_pages or 0)
        except (TypeError, ValueError):
            return None, "total_pages must be a number."

        if pdf_pages < 0:
            return None, "total_pages cannot be negative."

        return {"content_format": content_format, "pdf_url": pdf_url, "total_pages": pdf_pages}, None

    # PAGES
    return {"content_format": content_format, "pdf_url": None, "total_pages": page_count}, None


def lesson_content_data(lesson):
    """Extra keys for every lesson response."""
    return {
        "content_format": lesson.content_format,
        "pdf_url": lesson.pdf_url,
    }

class CurriculumLessonListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.lesson.view"

    def get(self, request):
        try:
            queryset = CurriculumLesson.objects.filter(
                is_deleted=False
            ).select_related(
                "subject",
                "subject__curriculum",
                "grade"
            )

            subject_id = request.query_params.get("subject_id")
            grade_id = request.query_params.get("grade_id")
            status = request.query_params.get("status")
            search = request.query_params.get("search")
            content_format = request.query_params.get("content_format")
            if content_format:
                queryset = queryset.filter(content_format=content_format)

            if subject_id:
                queryset = queryset.filter(
                    subject_id=subject_id
                )

            if grade_id:
                queryset = queryset.filter(
                    grade_id=grade_id
                )

            if status:
                queryset = queryset.filter(
                    status=status
                )

            if search:
                queryset = queryset.filter(
                    title__icontains=search
                )

            total = queryset.count()

            queryset = queryset.order_by("serial_number")

            data = [
                {
                    "id": str(lesson.id),
                    "subject_id": str(lesson.subject_id),
                    "subject": lesson.subject.name,
                    "grade_id": str(lesson.grade_id),
                    "grade": lesson.grade.name,
                    "curriculum_name":lesson.subject.curriculum.title,
                    "title": lesson.title,
                    "description": lesson.description,
                    "thumbnail_image": lesson.thumbnail_image,
                    "estimated_duration": lesson.estimated_duration,
                    "total_pages": lesson.total_pages,
                    "content_format":lesson.content_format,
                    "pdf_url":lesson.pdf_url,
                    "serial_number": lesson.serial_number,
                    "status": lesson.status,
                    "is_active": lesson.is_active,
                    "created_at":lesson.created_at,
                }
                for lesson in queryset
            ]

            return CustomResponse.successResponse(
                data=data,
                total=total,
                description="Lessons fetched successfully."
            )

        except Exception:
            application_logger.exception(
                "Error fetching curriculum lessons"
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch lessons."
            )


class CurriculumLessonCreateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.lesson.create"

    def post(self, request):
        try:
            data = request.data

            error = validate_required_fields(data, ["subject_id", "title"])
            if error:
                return CustomResponse.errorResponse(description=error)

            subject = CurriculumSubject.objects.select_related("grade").filter(
                id=data.get("subject_id"), is_deleted=False
            ).first()
            if not subject:
                return CustomResponse.errorResponse(description="Subject not found.")

            # grade always comes from the subject
            grade = subject.grade
            if data.get("grade_id") and str(data.get("grade_id")) != str(subject.grade_id):
                return CustomResponse.errorResponse(
                    description="Selected subject does not belong to the selected grade."
                )

            title = str(data.get("title")).strip()
            if CurriculumLesson.objects.filter(
                    subject=subject, title__iexact=title, is_deleted=False
            ).exists():
                return CustomResponse.errorResponse(
                    description="A lesson with this title already exists in this subject."
                )

            lesson_status = (data.get("status") or CurriculumLesson.Status.DRAFT).upper()
            if lesson_status not in CurriculumLesson.Status.values:
                return CustomResponse.errorResponse(
                    description="status must be DRAFT, PUBLISHED or ARCHIVED."
                )

            serial_number = data.get("serial_number")
            if serial_number in (None, ""):
                serial_number = (
                                        CurriculumLesson.objects.filter(subject=subject, is_deleted=False)
                                        .aggregate(m=Max("serial_number"))["m"] or 0
                                ) + 1
            content, error = validate_lesson_content(
                data.get("content_format") or CurriculumLesson.ContentFormat.PAGES,
                data.get("pdf_url"),
                page_count=0,
                total_pages=data.get("total_pages"),
            )

            if error:
                return CustomResponse.errorResponse(description=error)

            lesson = CurriculumLesson.objects.create(
                subject=subject,
                grade=grade,
                title=data.get("title"),
                description=data.get("description"),
                thumbnail_image=data.get("thumbnail_image"),
                estimated_duration=data.get("estimated_duration", 0),
                content_format=content["content_format"],
                pdf_url=content["pdf_url"],
                total_pages=content["total_pages"],
                serial_number=serial_number,
                status=lesson_status,
                is_active=data.get("is_active", True),
            )

            # Update total lessons count
            subject.total_lessons = subject.lessons.filter(
                is_deleted=False
            ).count()

            subject.save(update_fields=["total_lessons"])

            return CustomResponse.successResponse(
                data={
                    "id": str(lesson.id),
                    "subject_id": str(subject.id),
                    "subject": subject.name,
                    "grade_id": str(grade.id),
                    "grade": grade.name,
                    "title": lesson.title,
                    "description": lesson.description,
                    "thumbnail_image": lesson.thumbnail_image,
                    "estimated_duration": lesson.estimated_duration,
                    "total_pages": lesson.total_pages,
                    "serial_number": lesson.serial_number,
                    "status": lesson.status,
                    "is_active": lesson.is_active,
                    "total_lessons": subject.total_lessons,
                },
                description="Lesson created successfully."
            )

        except Exception:
            application_logger.exception(
                "Error creating curriculum lesson"
            )
            return CustomResponse.errorResponse(
                description="Unable to create lesson."
            )




class CurriculumLessonUpdateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.lesson.update"

    def put(self, request, lesson_id):
        try:
            lesson = CurriculumLesson.objects.select_related(
                "subject", "grade"
            ).filter(id=lesson_id, is_deleted=False).first()

            if not lesson:
                return CustomResponse.errorResponse(description="Lesson not found.")

            data = request.data
            old_subject = lesson.subject

            # --------------------------------------------------
            # Subject (grade always follows the subject)
            # --------------------------------------------------
            if "subject_id" in data:
                subject = CurriculumSubject.objects.select_related("grade").filter(
                    id=data.get("subject_id"), is_deleted=False
                ).first()

                if not subject:
                    return CustomResponse.errorResponse(description="Subject not found.")

                lesson.subject = subject
                lesson.grade = subject.grade

            if data.get("grade_id") and str(data.get("grade_id")) != str(lesson.subject.grade_id):
                return CustomResponse.errorResponse(
                    description="Selected subject does not belong to the selected grade."
                )

            subject_changed = lesson.subject_id != old_subject.id

            # --------------------------------------------------
            # Title (unique within the subject, ignoring itself)
            # --------------------------------------------------
            if "title" in data:
                title = str(data.get("title") or "").strip()

                if not title:
                    return CustomResponse.errorResponse(description="Title is required.")

                if len(title) > 200:
                    return CustomResponse.errorResponse(
                        description="title must be at most 200 characters."
                    )

                lesson.title = title

            if ("title" in data or subject_changed) and CurriculumLesson.objects.filter(
                subject_id=lesson.subject_id,
                title__iexact=lesson.title,
                is_deleted=False,
            ).exclude(id=lesson.id).exists():
                return CustomResponse.errorResponse(
                    description="A lesson with this title already exists in this subject."
                )

            # --------------------------------------------------
            # Status
            # --------------------------------------------------
            if "status" in data:
                lesson_status = str(data.get("status") or "").upper()

                if lesson_status not in CurriculumLesson.Status.values:
                    return CustomResponse.errorResponse(
                        description="status must be DRAFT, PUBLISHED or ARCHIVED."
                    )

                lesson.status = lesson_status

            # --------------------------------------------------
            # Serial number (moved to a new subject without one
            # -> placed after the last lesson there)
            # --------------------------------------------------
            if data.get("serial_number") not in (None, ""):
                try:
                    serial_number = int(data.get("serial_number"))
                except (TypeError, ValueError):
                    return CustomResponse.errorResponse(
                        description="serial_number must be a whole number."
                    )

                if serial_number < 1:
                    return CustomResponse.errorResponse(
                        description="serial_number must be 1 or more."
                    )

                lesson.serial_number = serial_number

            elif subject_changed:
                lesson.serial_number = (
                    CurriculumLesson.objects.filter(
                        subject_id=lesson.subject_id, is_deleted=False
                    ).exclude(id=lesson.id)
                    .aggregate(m=Max("serial_number"))["m"] or 0
                ) + 1

            # --------------------------------------------------
            # Simple fields
            # --------------------------------------------------
            for field in ["description", "thumbnail_image", "estimated_duration", "is_active"]:
                if field in data:
                    setattr(lesson, field, data.get(field))

            # --------------------------------------------------
            # Content format / PDF
            # --------------------------------------------------
            if any(field in data for field in ("content_format", "pdf_url", "total_pages")):
                page_count = CurriculumLessonPage.objects.filter(
                    lesson=lesson, is_deleted=False
                ).count()

                content, error = validate_lesson_content(
                    data.get("content_format", lesson.content_format),
                    data.get("pdf_url", lesson.pdf_url),
                    page_count=page_count,
                    total_pages=data.get("total_pages", lesson.total_pages),
                )

                if error:
                    return CustomResponse.errorResponse(description=error)

                lesson.content_format = content["content_format"]
                lesson.pdf_url = content["pdf_url"]
                lesson.total_pages = content["total_pages"]

            # --------------------------------------------------
            # Save + recount both subjects if moved
            # --------------------------------------------------
            with transaction.atomic():
                lesson.save()

                if subject_changed:
                    refresh_total_lessons(old_subject)
                    refresh_total_lessons(lesson.subject)

            return CustomResponse.successResponse(
                data={
                    "id": str(lesson.id),
                    "subject_id": str(lesson.subject_id),
                    "subject": lesson.subject.name,
                    "grade_id": str(lesson.grade_id),
                    "grade": lesson.grade.name,
                    "title": lesson.title,
                    "description": lesson.description,
                    "thumbnail_image": lesson.thumbnail_image,
                    "estimated_duration": lesson.estimated_duration,
                    "total_pages": lesson.total_pages,
                    "content_format": lesson.content_format,
                    "pdf_url": lesson.pdf_url,
                    "serial_number": lesson.serial_number,
                    "status": lesson.status,
                    "is_active": lesson.is_active,
                },
                description="Lesson updated successfully."
            )

        except Exception:
            application_logger.exception("Error updating curriculum lesson")
            return CustomResponse.errorResponse(description="Unable to update lesson.")

class CurriculumLessonDeleteAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.lesson.delete"

    def delete(self, request, lesson_id):
        try:
            lesson = get_active_record(
                CurriculumLesson, lesson_id
            )

            if not lesson:
                return CustomResponse.errorResponse(
                    description="Lesson not found."
                )

            soft_delete_record(lesson)

            return CustomResponse.successResponse(
                data={},
                description="Lesson deleted successfully."
            )

        except Exception:
            application_logger.exception(
                "Error deleting curriculum lesson"
            )
            return CustomResponse.errorResponse(
                description="Unable to delete lesson."
            )



class CurriculumLessonPageListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.page.view"

    def get(self, request, lesson_id):
        try:
            lesson = get_active_record(
                CurriculumLesson, lesson_id
            )

            if not lesson:
                return CustomResponse.errorResponse(
                    description="Lesson not found."
                )

            queryset = CurriculumLessonPage.objects.filter(
                lesson=lesson,
                is_deleted=False
            ).order_by("serial_number")

            data = [
                {
                    "id": str(obj.id),
                    "lesson_id": str(obj.lesson_id),
                    "title": obj.title,
                    "serial_number": obj.serial_number,
                    "is_active": obj.is_active,
                }
                for obj in queryset
            ]

            return CustomResponse.successResponse(
                data=data,
                total=queryset.count(),
                description="Lesson pages fetched successfully."
            )

        except Exception:
            application_logger.exception(
                "Error fetching curriculum lesson pages"
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch lesson pages."
            )



class CurriculumLessonPageCreateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.page.create"

    def post(self, request, lesson_id):
        try:
            lesson = get_active_record(
                CurriculumLesson, lesson_id
            )

            if not lesson:
                return CustomResponse.errorResponse(
                    description="Lesson not found."
                )
            if lesson.content_format == CurriculumLesson.ContentFormat.PDF:
                return CustomResponse.errorResponse(
                    description=(
                        "This is a PDF lesson. Pages can only be added to a PAGES lesson."
                    )
                )

            error = validate_required_fields(
                request.data, ["serial_number"]
            )
            if error:
                return CustomResponse.errorResponse(
                    description=error
                )

            page = CurriculumLessonPage.objects.create(
                lesson=lesson,
                title=request.data.get("title"),
                serial_number=request.data.get("serial_number"),
                is_active=request.data.get("is_active", True)
            )

            # Update total pages in lesson
            lesson.total_pages = CurriculumLessonPage.objects.filter(
                lesson=lesson,
                is_deleted=False
            ).count()
            lesson.save(update_fields=["total_pages"])

            return CustomResponse.successResponse(
                data={
                    "id": str(page.id),
                    "lesson_id": str(lesson.id),
                    "title": page.title,
                    "serial_number": page.serial_number,
                },
                description="Lesson page created successfully."
            )

        except Exception:
            application_logger.exception(
                "Error creating curriculum lesson page"
            )
            return CustomResponse.errorResponse(
                description="Unable to create lesson page."
            )



class CurriculumLessonPageUpdateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.page.update"

    def put(self, request, page_id):
        try:
            page = get_active_record(
                CurriculumLessonPage, page_id
            )

            if not page:
                return CustomResponse.errorResponse(
                    description="Lesson page not found."
                )

            data = request.data

            if "lesson_id" in data:
                lesson = validate_parent(
                    CurriculumLesson, data.get("lesson_id")
                )
                if not lesson:
                    return CustomResponse.errorResponse(
                        description="Lesson not found."
                    )
                page.lesson = lesson

            for field in ["title", "serial_number", "is_active"]:
                if field in data:
                    setattr(page, field, data.get(field))

            page.save()

            return CustomResponse.successResponse(
                data={
                    "id": str(page.id),
                    "title": page.title,
                    "serial_number": page.serial_number,
                },
                description="Lesson page updated successfully."
            )

        except Exception:
            application_logger.exception(
                "Error updating curriculum lesson page"
            )
            return CustomResponse.errorResponse(
                description="Unable to update lesson page."
            )



class CurriculumLessonPageDeleteAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.page.delete"

    def delete(self, request, page_id):
        try:
            page = get_active_record(
                CurriculumLessonPage, page_id
            )

            if not page:
                return CustomResponse.errorResponse(
                    description="Lesson page not found."
                )

            lesson = page.lesson

            soft_delete_record(page)

            lesson.total_pages = CurriculumLessonPage.objects.filter(
                lesson=lesson,
                is_deleted=False
            ).count()
            lesson.save(update_fields=["total_pages"])

            return CustomResponse.successResponse(
                data={},
                description="Lesson page deleted successfully."
            )

        except Exception:
            application_logger.exception(
                "Error deleting curriculum lesson page"
            )
            return CustomResponse.errorResponse(
                description="Unable to delete lesson page."
            )



class CurriculumPageContentListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.content.view"

    def get(self, request, page_id):
        try:
            page = get_active_record(
                CurriculumLessonPage, page_id
            )

            if not page:
                return CustomResponse.errorResponse(
                    description="Lesson page not found."
                )

            queryset = CurriculumPageContent.objects.filter(
                page=page,
                is_deleted=False
            ).order_by("serial_number")

            data = [
                {
                    "id": str(obj.id),
                    "page_id": str(obj.page_id),
                    "content_type": obj.content_type,
                    "title": obj.title,
                    "content": obj.content,
                    "media_url": obj.media_url,
                    "metadata": obj.metadata,
                    "serial_number": obj.serial_number,
                    "is_active": obj.is_active,
                }
                for obj in queryset
            ]

            return CustomResponse.successResponse(
                data=data,
                total=queryset.count(),
                description="Page contents fetched successfully."
            )

        except Exception:
            application_logger.exception(
                "Error fetching curriculum page contents"
            )
            return CustomResponse.errorResponse(
                description="Unable to fetch page contents."
            )



class CurriculumPageContentCreateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.content.create"

    def post(self, request, page_id):
        try:
            page = get_active_record(
                CurriculumLessonPage, page_id
            )

            if not page:
                return CustomResponse.errorResponse(
                    description="Lesson page not found."
                )

            data = request.data

            error = validate_required_fields(
                data, ["content_type", "serial_number"]
            )
            if error:
                return CustomResponse.errorResponse(
                    description=error
                )

            valid_types = [
                choice[0]
                for choice in CurriculumPageContent.ContentType.choices
            ]

            content_type = data.get("content_type")

            if content_type not in valid_types:
                return CustomResponse.errorResponse(
                    description="Invalid content type."
                )

            content = CurriculumPageContent.objects.create(
                page=page,
                content_type=content_type,
                title=data.get("title"),
                content=data.get("content"),
                media_url=data.get("media_url"),
                metadata=data.get("metadata", {}),
                serial_number=data.get("serial_number"),
                is_active=data.get("is_active", True)
            )

            return CustomResponse.successResponse(
                data={
                    "id": str(content.id),
                    "page_id": str(page.id),
                    "content_type": content.content_type,
                    "serial_number": content.serial_number,
                },
                description="Page content created successfully."
            )

        except Exception:
            application_logger.exception(
                "Error creating curriculum page content"
            )
            return CustomResponse.errorResponse(
                description="Unable to create page content."
            )



class CurriculumPageContentUpdateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.content.update"

    def put(self, request, content_id):
        try:
            content = get_active_record(
                CurriculumPageContent, content_id
            )

            if not content:
                return CustomResponse.errorResponse(
                    description="Page content not found."
                )

            data = request.data

            if "page_id" in data:
                page = validate_parent(
                    CurriculumLessonPage, data.get("page_id")
                )

                if not page:
                    return CustomResponse.errorResponse(
                        description="Lesson page not found."
                    )

                content.page = page

            if "content_type" in data:
                valid_types = [
                    choice[0]
                    for choice in CurriculumPageContent.ContentType.choices
                ]

                if data.get("content_type") not in valid_types:
                    return CustomResponse.errorResponse(
                        description="Invalid content type."
                    )

            allowed_fields = [
                "content_type",
                "title",
                "content",
                "media_url",
                "metadata",
                "serial_number",
                "is_active",
            ]

            for field in allowed_fields:
                if field in data:
                    setattr(content, field, data.get(field))

            content.save()

            return CustomResponse.successResponse(
                data={
                    "id": str(content.id),
                    "content_type": content.content_type,
                    "serial_number": content.serial_number,
                },
                description="Page content updated successfully."
            )

        except Exception:
            application_logger.exception(
                "Error updating curriculum page content"
            )
            return CustomResponse.errorResponse(
                description="Unable to update page content."
            )



class CurriculumPageContentDeleteAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.content.delete"

    def delete(self, request, content_id):
        try:
            content = get_active_record(
                CurriculumPageContent, content_id
            )

            if not content:
                return CustomResponse.errorResponse(
                    description="Page content not found."
                )

            soft_delete_record(content)

            return CustomResponse.successResponse(
                data={},
                description="Page content deleted successfully."
            )

        except Exception:
            application_logger.exception(
                "Error deleting curriculum page content"
            )
            return CustomResponse.errorResponse(
                description="Unable to delete page content."
            )



LESSON_TEMPLATE_PATH = "templates/curriculum_lesson_template.xlsx"
LESSON_TEMPLATE_FILE_NAME = "curriculum_lesson_template.xlsx"

LESSON_TEMPLATE_HEADERS = [
    "title*",
    "description",
    "thumbnail_image",
    "estimated_duration_minutes",
    "serial_number",
    "status",
]

LESSON_UPLOAD_MAX_ROWS = 500
LESSON_UPLOAD_MAX_FILE_SIZE = 5 * 1024 * 1024   # 5 MB


def _cell_text(value):
    """Excel cell -> clean string ('' for empty)."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _optional_positive_int(value, field_name):
    """Returns (int_or_None, error_or_None)."""
    text = _cell_text(value)
    if not text:
        return None, None
    try:
        number = int(float(text))
    except (TypeError, ValueError):
        return None, f"{field_name} must be a whole number."
    if number < 0:
        return None, f"{field_name} cannot be negative."
    return number, None


# ==========================================================
# TEMPLATE DOWNLOAD
# GET curriculum/lessons/template
# ==========================================================

class DownloadCurriculumLessonTemplateAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.lesson.create"

    def get(self, request):

        application_logger.info(
            "curriculum_lesson_template_download_started",
            requested_by=str(request.user.id),
        )

        try:

            workbook = Workbook()

            # ---------------- Lessons sheet ----------------

            sheet = workbook.active
            sheet.title = "Lessons"

            header_fill = PatternFill("solid", fgColor="1F4E78")

            for column_number, header in enumerate(LESSON_TEMPLATE_HEADERS, start=1):
                cell = sheet.cell(row=1, column=column_number, value=header)
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = header_fill
                cell.alignment = Alignment(horizontal="center", vertical="center")

            sample_rows = [
                ["Counting 1 to 10", "Learn to count objects from 1 to 10", "", 20, 1, "DRAFT"],
                ["Shapes around us", "Identify circles, squares and triangles", "", 25, 2, "PUBLISHED"],
            ]

            for row_number, row in enumerate(sample_rows, start=2):
                for column_number, value in enumerate(row, start=1):
                    sheet.cell(row=row_number, column=column_number, value=value)

            widths = [32, 50, 40, 28, 16, 14]
            for column_number, width in enumerate(widths, start=1):
                sheet.column_dimensions[
                    sheet.cell(row=1, column=column_number).column_letter
                ].width = width

            sheet.freeze_panes = "A2"

            # ---------------- Instructions sheet ----------------

            guide = workbook.create_sheet("Instructions")

            instructions = [
                ("Column", "Rules"),
                ("title*", "Required. Max 200 characters. Must be unique within the subject."),
                ("description", "Optional."),
                ("thumbnail_image", "Optional. Image URL/path, max 500 characters."),
                ("estimated_duration_minutes", "Optional whole number (minutes). Default 0."),
                ("serial_number", "Optional whole number. Empty = added after the last lesson."),
                ("status", "Optional: DRAFT, PUBLISHED or ARCHIVED. Default DRAFT."),
                ("", ""),
                ("Notes", "Delete the 2 sample rows before uploading."),
                ("", f"Max {LESSON_UPLOAD_MAX_ROWS} lessons per file. The subject is chosen in the upload screen."),
            ]

            for row_number, (column_name, rule) in enumerate(instructions, start=1):
                guide.cell(row=row_number, column=1, value=column_name)
                guide.cell(row=row_number, column=2, value=rule)

            guide["A1"].font = Font(bold=True)
            guide["B1"].font = Font(bold=True)
            guide.column_dimensions["A"].width = 30
            guide.column_dimensions["B"].width = 80

            # ---------------- Save to storage (S3) ----------------

            excel_file = BytesIO()
            workbook.save(excel_file)

            if default_storage.exists(LESSON_TEMPLATE_PATH):
                default_storage.delete(LESSON_TEMPLATE_PATH)

            file_path = default_storage.save(
                LESSON_TEMPLATE_PATH,
                ContentFile(excel_file.getvalue()),
            )

            file_url = settings.MEDIA_URL + file_path

        except Exception as e:

            application_logger.exception(
                "curriculum_lesson_template_download_failed",
                requested_by=str(request.user.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to generate lesson template.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return CustomResponse.successResponse(
            description="Lesson template generated successfully.",
            data={
                "file_url": file_url,
                "file_path": file_path,
                "file_name": LESSON_TEMPLATE_FILE_NAME,
            },
        )


# ==========================================================
# BULK UPLOAD
# POST curriculum/lessons/bulk-upload?subject_id=<uuid>
# multipart/form-data: file=<.xlsx>
# ==========================================================

class BulkUploadCurriculumLessonAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "curriculum.lesson.create"

    def post(self, request):

        subject_id = request.query_params.get("subject_id") or request.data.get("subject_id")
        upload = request.FILES.get("file")

        application_logger.info(
            "curriculum_lesson_bulk_upload_started",
            requested_by=str(request.user.id),
            subject_id=subject_id,
            file_name=upload.name if upload else None,
        )

        try:

            # --------------------------------------------------
            # Subject (grade comes from the subject)
            # --------------------------------------------------

            if not subject_id:
                return CustomResponse.errorResponse(
                    description="subject_id is required."
                )

            try:
                subject_uuid = uuid.UUID(str(subject_id))
            except (ValueError, TypeError, AttributeError):
                return CustomResponse.errorResponse(
                    description="Invalid subject_id."
                )

            subject = CurriculumSubject.objects.select_related(
                "grade",
            ).filter(
                id=subject_uuid,
                is_deleted=False,
            ).first()

            if subject is None:
                return CustomResponse.errorResponse(
                    description="Subject not found."
                )

            # --------------------------------------------------
            # File checks
            # --------------------------------------------------

            if upload is None:
                return CustomResponse.errorResponse(
                    description="Please upload an Excel file (file)."
                )

            if not upload.name.lower().endswith(".xlsx"):
                return CustomResponse.errorResponse(
                    description="Only .xlsx files are supported. Use the downloaded template."
                )

            if upload.size > LESSON_UPLOAD_MAX_FILE_SIZE:
                return CustomResponse.errorResponse(
                    description="File is too large. Maximum size is 5 MB."
                )

            try:
                workbook = load_workbook(upload, read_only=True, data_only=True)
            except Exception:
                return CustomResponse.errorResponse(
                    description="Could not read the file. Please upload a valid .xlsx file."
                )

            sheet = workbook["Lessons"] if "Lessons" in workbook.sheetnames else workbook.worksheets[0]

            rows = list(sheet.iter_rows(values_only=True))

            if not rows:
                return CustomResponse.errorResponse(
                    description="The file is empty."
                )

            # --------------------------------------------------
            # Header check
            # --------------------------------------------------

            header = [_cell_text(value).lower() for value in rows[0]]
            expected = [name.lower() for name in LESSON_TEMPLATE_HEADERS]

            if header[: len(expected)] != expected:
                return CustomResponse.errorResponse(
                    description="Columns do not match the template. Please download the latest template.",
                    data={"expected_columns": LESSON_TEMPLATE_HEADERS},
                )

            data_rows = [
                (row_number, row)
                for row_number, row in enumerate(rows[1:], start=2)
                if any(_cell_text(value) for value in row)
            ]

            if not data_rows:
                return CustomResponse.errorResponse(
                    description="No lessons found in the file."
                )

            if len(data_rows) > LESSON_UPLOAD_MAX_ROWS:
                return CustomResponse.errorResponse(
                    description=f"Too many rows. Maximum {LESSON_UPLOAD_MAX_ROWS} lessons per file."
                )

            # --------------------------------------------------
            # Existing titles in this subject (case-insensitive)
            # --------------------------------------------------

            existing_titles = {
                title.lower()
                for title in CurriculumLesson.objects.filter(
                    subject=subject,
                    is_deleted=False,
                ).values_list("title", flat=True)
            }

            next_serial = (
                CurriculumLesson.objects.filter(
                    subject=subject,
                    is_deleted=False,
                ).aggregate(
                    max_serial=Max("serial_number"),
                )["max_serial"]
                or 0
            ) + 1

            # --------------------------------------------------
            # Validate every row
            # --------------------------------------------------

            valid_lessons = []
            failed_rows = []
            seen_titles = set()

            for row_number, row in data_rows:

                row = list(row) + [None] * (len(LESSON_TEMPLATE_HEADERS) - len(row))

                title = _cell_text(row[0])
                description = _cell_text(row[1]) or None
                thumbnail_image = _cell_text(row[2]) or None
                lesson_status = (_cell_text(row[5]) or CurriculumLesson.Status.DRAFT).upper()

                errors = []

                if not title:
                    errors.append("title is required.")
                elif len(title) > 200:
                    errors.append("title must be at most 200 characters.")
                elif title.lower() in existing_titles:
                    errors.append("A lesson with this title already exists in this subject.")
                elif title.lower() in seen_titles:
                    errors.append("Duplicate title in this file.")

                if thumbnail_image and len(thumbnail_image) > 500:
                    errors.append("thumbnail_image must be at most 500 characters.")

                estimated_duration, error = _optional_positive_int(row[3], "estimated_duration_minutes")
                if error:
                    errors.append(error)

                serial_number, error = _optional_positive_int(row[4], "serial_number")
                if error:
                    errors.append(error)

                if lesson_status not in CurriculumLesson.Status.values:
                    errors.append("status must be DRAFT, PUBLISHED or ARCHIVED.")

                if errors:
                    failed_rows.append(
                        {
                            "row": row_number,
                            "title": title or None,
                            "errors": errors,
                        }
                    )
                    continue

                seen_titles.add(title.lower())

                if serial_number is None:
                    serial_number = next_serial
                    next_serial += 1

                valid_lessons.append(
                    CurriculumLesson(
                        subject=subject,
                        grade=subject.grade,
                        title=title,
                        description=description,
                        thumbnail_image=thumbnail_image,
                        estimated_duration=estimated_duration or 0,
                        total_pages=0,
                        serial_number=serial_number,
                        status=lesson_status,
                        is_active=True,
                    )
                )

            # --------------------------------------------------
            # Save valid rows + refresh subject.total_lessons
            # --------------------------------------------------

            with transaction.atomic():

                if valid_lessons:
                    CurriculumLesson.objects.bulk_create(valid_lessons)

                subject.total_lessons = CurriculumLesson.objects.filter(
                    subject=subject,
                    is_deleted=False,
                ).count()

                subject.save(update_fields=["total_lessons"])

            application_logger.info(
                "curriculum_lesson_bulk_upload_completed",
                requested_by=str(request.user.id),
                subject_id=str(subject.id),
                total_rows=len(data_rows),
                created=len(valid_lessons),
                failed=len(failed_rows),
            )

            if not valid_lessons:
                description = "No lessons were created. Please fix the errors and upload again."
            elif failed_rows:
                description = f"{len(valid_lessons)} lessons created; {len(failed_rows)} rows have errors."
            else:
                description = f"{len(valid_lessons)} lessons created successfully."

            return CustomResponse.successResponse(
                description=description,
                data={
                    "subject": {
                        "id": str(subject.id),
                        "name": subject.name,
                        "grade": subject.grade.name if subject.grade else None,
                        "total_lessons": subject.total_lessons,
                    },
                    "total_rows": len(data_rows),
                    "created_count": len(valid_lessons),
                    "failed_count": len(failed_rows),
                    "failed_rows": failed_rows,
                },
            )

        except Exception as e:

            application_logger.exception(
                "curriculum_lesson_bulk_upload_failed",
                requested_by=str(request.user.id),
                subject_id=subject_id,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to upload lessons.",
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
