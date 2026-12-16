from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_time
from rest_framework import generics

from apps.fee.models import FeeType, StudentFee
from apps.school.models.school import Branch, Staff, Student, AcademicYear, StaffDocument
from apps.transport.models import Vehicle, VehicleDocument, Route, RouteStop, VehicleAssignment, StudentTransport, Stop, \
    Trip, TripAttendance, LiveLocation, TripEvent, LocationHistory, TripStopStatus, TransportFeeRule
from shared.helpers.family_zone import parse_uuid
from shared.mixins import CustomResponse, CustomPageNumberPagination
from shared.permissions import HasPermission
from shared.utils.logger import application_logger, audit_logger
from shared.utils.transport import update_live_location

from django.db.models import Count, Q, Prefetch, F
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

class CreateVehicleAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "transport.vehicle.create"

    def post(self, request):

        school = request.school

        vehicle_number = request.data.get("vehicle_number")

        application_logger.info(
            "vehicle_create_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            vehicle_number=vehicle_number,
        )

        if school is None:

            application_logger.warning(
                "vehicle_create_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        required_fields = [
            "vehicle_number",
            "registration_number",
            "vehicle_type",
            "capacity",
            "manufacturer",
            "model",
            "status",
        ]

        for field in required_fields:

            if request.data.get(field) in [None, ""]:

                application_logger.warning(
                    "vehicle_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    field=field,
                    reason="required_field_missing",
                )

                return CustomResponse.errorResponse(
                    description=f"{field} is required."
                )

        vehicle_type = request.data.get("vehicle_type")

        if vehicle_type not in Vehicle.VehicleType.values:

            application_logger.warning(
                "vehicle_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_type=vehicle_type,
                reason="invalid_vehicle_type",
            )

            return CustomResponse.errorResponse(
                description="Invalid vehicle type."
            )

        status = request.data.get("status")

        if status not in Vehicle.Status.values:

            application_logger.warning(
                "vehicle_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                status=status,
                reason="invalid_status",
            )

            return CustomResponse.errorResponse(
                description="Invalid status."
            )

        if Vehicle.objects.filter(
            school=school,
            vehicle_number__iexact=vehicle_number.strip(),
        ).exists():

            application_logger.warning(
                "vehicle_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_number=vehicle_number,
                reason="vehicle_already_exists",
            )

            return CustomResponse.errorResponse(
                description="Vehicle already exists."
            )

        branch = None

        branch_id = request.data.get("branch_id")

        if branch_id:

            branch = Branch.objects.filter(
                id=branch_id,
                school=school,
            ).first()

            if branch is None:

                application_logger.warning(
                    "vehicle_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    branch_id=branch_id,
                    reason="branch_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Branch not found."
                )

        try:

            with transaction.atomic():

                vehicle = Vehicle.objects.create(
                    school=school,
                    branch=branch,
                    vehicle_number=vehicle_number.strip(),
                    registration_number=request.data.get("registration_number").strip(),
                    vehicle_type=vehicle_type,
                    capacity=request.data.get("capacity"),
                    manufacturer=request.data.get("manufacturer").strip(),
                    model=request.data.get("model").strip(),
                    chassis_number=request.data.get("chassis_number"),
                    engine_number=request.data.get("engine_number"),
                    speed_limit=request.data.get("speed_limit"),
                    camera_installed=request.data.get("camera_installed", False),
                    panic_button=request.data.get("panic_button", False),
                    rfid_reader=request.data.get("rfid_reader", False),
                    status=status,
                )

        except Exception as e:

            application_logger.exception(
                "vehicle_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_number=vehicle_number,
                reason="vehicle_creation_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        audit_logger.info(
            "vehicle_created",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            vehicle_id=str(vehicle.id),
            vehicle_number=vehicle.vehicle_number,
        )

        return CustomResponse.successResponse(
            description="Vehicle created successfully.",
            data={
                "id": str(vehicle.id),


            },
        )


class VehicleListAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "transport.vehicle.view"

    def get(self, request):

        school = request.school
        search = request.GET.get("search", "").strip()
        vehicle_type = request.GET.get("vehicle_type")
        status = request.GET.get("status")
        branch_id = request.headers.get("X-Branch-Id")

        application_logger.info(
            "vehicle_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            search=search,
            vehicle_type=vehicle_type,
            status=status,
            branch_id=branch_id,
        )

        if school is None:
            application_logger.warning(
                "vehicle_list_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        try:

            queryset = (
                Vehicle.objects
                .select_related("branch")
                .prefetch_related(
                    Prefetch(
                        "documents",
                        queryset=VehicleDocument.objects.filter(
                            document_type=VehicleDocument.DocumentType.PHOTO,
                            status=VehicleDocument.Status.ACTIVE,
                        ),
                        to_attr="photo_documents",
                    )
                )
                .filter(
                    school=school,
                )
            )

            if search:
                queryset = queryset.filter(
                    Q(vehicle_number__icontains=search)
                    | Q(registration_number__icontains=search)
                    | Q(manufacturer__icontains=search)
                    | Q(model__icontains=search)
                )

            if vehicle_type:

                if vehicle_type not in Vehicle.VehicleType.values:
                    application_logger.warning(
                        "vehicle_list_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        vehicle_type=vehicle_type,
                        reason="invalid_vehicle_type",
                    )

                    return CustomResponse.errorResponse(
                        description="Invalid vehicle type."
                    )

                queryset = queryset.filter(
                    vehicle_type=vehicle_type
                )

            if status:

                if status not in Vehicle.Status.values:
                    application_logger.warning(
                        "vehicle_list_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        status=status,
                        reason="invalid_status",
                    )

                    return CustomResponse.errorResponse(
                        description="Invalid status."
                    )

                queryset = queryset.filter(
                    status=status
                )

            if branch_id:
                queryset = queryset.filter(
                    branch_id=branch_id
                )

            queryset = queryset.order_by("vehicle_number")

            data = []

            for vehicle in queryset:
                vehicle_photo = (
                    vehicle.photo_documents[0].document_file
                    if vehicle.photo_documents
                    else None
                )
                data.append(
                    {
                        "id": str(vehicle.id),
                        "vehicle_number": vehicle.vehicle_number,
                        "registration_number": vehicle.registration_number,
                        "vehicle_type": vehicle.vehicle_type,
                        # "vehicle_type_display": vehicle.get_vehicle_type_display(),
                        "capacity": vehicle.capacity,
                        "manufacturer": vehicle.manufacturer,
                        "model": vehicle.model,
                        "speed_limit": vehicle.speed_limit,
                        "camera_installed": vehicle.camera_installed,
                        "panic_button": vehicle.panic_button,
                        "rfid_reader": vehicle.rfid_reader,
                        "status": vehicle.status,
                        "status_display": vehicle.get_status_display(),
                        "photo": vehicle_photo,
                        "branch": (
                            {
                                "id": str(vehicle.branch.id),
                                "name": vehicle.branch.name,
                            }
                            if vehicle.branch
                            else None
                        ),
                        "created_at": vehicle.created_at,
                        "updated_at": vehicle.updated_at,
                    }
                )

        except Exception as e:

            application_logger.exception(
                "vehicle_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                reason="vehicle_list_fetch_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        audit_logger.info(
            "vehicle_list_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            returned_count=len(data),
        )

        return CustomResponse.successResponse(
            description="Vehicles fetched successfully.",
            data={
                "total": len(data),
                "vehicles": data,
            },
        )


class UpdateVehicleAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "transport.vehicle.update"

    def put(self, request, vehicle_id):

        school = request.school

        application_logger.info(
            "vehicle_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            vehicle_id=str(vehicle_id),
        )

        if school is None:
            application_logger.warning(
                "vehicle_update_failed",
                requested_by=str(request.user.id),
                vehicle_id=str(vehicle_id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        vehicle = Vehicle.objects.select_related(
            "branch",
        ).filter(
            id=vehicle_id,
            school=school,
        ).first()

        if vehicle is None:
            application_logger.warning(
                "vehicle_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_id=str(vehicle_id),
                reason="vehicle_not_found",
            )

            return CustomResponse.errorResponse(
                description="Vehicle not found."
            )

        vehicle_number = request.data.get("vehicle_number")

        if vehicle_number not in [None, ""]:

            vehicle_number = vehicle_number.strip()

            if Vehicle.objects.filter(
                    school=school,
                    vehicle_number__iexact=vehicle_number,
            ).exclude(
                id=vehicle.id
            ).exists():
                application_logger.warning(
                    "vehicle_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    vehicle_id=str(vehicle.id),
                    vehicle_number=vehicle_number,
                    reason="vehicle_number_already_exists",
                )

                return CustomResponse.errorResponse(
                    description="Vehicle number already exists."
                )

            vehicle.vehicle_number = vehicle_number

        registration_number = request.data.get("registration_number")

        if registration_number not in [None, ""]:

            registration_number = registration_number.strip()

            if Vehicle.objects.filter(
                    school=school,
                    registration_number__iexact=registration_number,
            ).exclude(
                id=vehicle.id
            ).exists():
                application_logger.warning(
                    "vehicle_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    vehicle_id=str(vehicle.id),
                    registration_number=registration_number,
                    reason="registration_number_already_exists",
                )

                return CustomResponse.errorResponse(
                    description="Registration number already exists."
                )

            vehicle.registration_number = registration_number

        vehicle_type = request.data.get("vehicle_type")

        if vehicle_type:

            if vehicle_type not in Vehicle.VehicleType.values:
                application_logger.warning(
                    "vehicle_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    vehicle_id=str(vehicle.id),
                    vehicle_type=vehicle_type,
                    reason="invalid_vehicle_type",
                )

                return CustomResponse.errorResponse(
                    description="Invalid vehicle type."
                )

            vehicle.vehicle_type = vehicle_type

        if request.data.get("capacity") not in [None, ""]:
            vehicle.capacity = request.data.get("capacity")

        if request.data.get("manufacturer") not in [None, ""]:
            vehicle.manufacturer = request.data.get("manufacturer").strip()

        if request.data.get("model") not in [None, ""]:
            vehicle.model = request.data.get("model").strip()

        if "chassis_number" in request.data:
            vehicle.chassis_number = request.data.get("chassis_number")

        if "engine_number" in request.data:
            vehicle.engine_number = request.data.get("engine_number")

        if "speed_limit" in request.data:
            vehicle.speed_limit = request.data.get("speed_limit")

        if "camera_installed" in request.data:
            vehicle.camera_installed = request.data.get("camera_installed")

        if "panic_button" in request.data:
            vehicle.panic_button = request.data.get("panic_button")

        if "rfid_reader" in request.data:
            vehicle.rfid_reader = request.data.get("rfid_reader")

        status = request.data.get("status")

        if status:

            if status not in Vehicle.Status.values:
                application_logger.warning(
                    "vehicle_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    vehicle_id=str(vehicle.id),
                    status=status,
                    reason="invalid_status",
                )

                return CustomResponse.errorResponse(
                    description="Invalid status."
                )

            vehicle.status = status

        if "remarks" in request.data:
            vehicle.remarks = request.data.get("remarks")

        if "branch_id" in request.data:

            branch_id = request.data.get("branch_id")

            if branch_id:

                branch = Branch.objects.filter(
                    id=branch_id,
                    school=school,
                ).first()

                if branch is None:
                    application_logger.warning(
                        "vehicle_update_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        vehicle_id=str(vehicle.id),
                        branch_id=branch_id,
                        reason="branch_not_found",
                    )

                    return CustomResponse.errorResponse(
                        description="Branch not found."
                    )

                vehicle.branch = branch

            else:

                vehicle.branch = None

        try:

            with transaction.atomic():

                vehicle.save()

        except Exception as e:

            application_logger.exception(
                "vehicle_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_id=str(vehicle.id),
                reason="vehicle_update_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        audit_logger.info(
            "vehicle_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            vehicle_id=str(vehicle.id),
            vehicle_number=vehicle.vehicle_number,
        )

        return CustomResponse.successResponse(
            description="Vehicle updated successfully.",
            data={
                "id": str(vehicle.id),
                "vehicle_number": vehicle.vehicle_number,
                "registration_number": vehicle.registration_number,
                "vehicle_type": vehicle.vehicle_type,
                "vehicle_type_display": vehicle.get_vehicle_type_display(),
                "capacity": vehicle.capacity,
                "manufacturer": vehicle.manufacturer,
                "model": vehicle.model,
                "status": vehicle.status,
                "status_display": vehicle.get_status_display(),
            },
        )


class CreateVehicleDocumentAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "vehicle.document.create"

    def post(self, request):

        school = request.school
        vehicle_id = request.data.get("vehicle_id")
        document_type = request.data.get("document_type")

        application_logger.info(
            "vehicle_document_create_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            vehicle_id=vehicle_id,
            document_type=document_type,
        )

        if school is None:

            application_logger.warning(
                "vehicle_document_create_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        required_fields = [
            "vehicle_id",
            "document_type",
        ]

        for field in required_fields:

            if request.data.get(field) in [None, ""]:

                application_logger.warning(
                    "vehicle_document_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    vehicle_id=vehicle_id,
                    field=field,
                    reason="required_field_missing",
                )

                return CustomResponse.errorResponse(
                    description=f"{field} is required."
                )

        vehicle = Vehicle.objects.filter(
            id=vehicle_id,
            school=school,
        ).first()

        if vehicle is None:

            application_logger.warning(
                "vehicle_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_id=vehicle_id,
                reason="vehicle_not_found",
            )

            return CustomResponse.errorResponse(
                description="Vehicle not found."
            )

        if document_type not in VehicleDocument.DocumentType.values:

            application_logger.warning(
                "vehicle_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_id=str(vehicle.id),
                document_type=document_type,
                reason="invalid_document_type",
            )

            return CustomResponse.errorResponse(
                description="Invalid document type."
            )

        if VehicleDocument.objects.filter(
            vehicle=vehicle,
            document_type=document_type,
        ).exists():

            application_logger.warning(
                "vehicle_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_id=str(vehicle.id),
                document_type=document_type,
                reason="document_already_exists",
            )

            return CustomResponse.errorResponse(
                description=f"{document_type.replace('_', ' ').title()} already exists."
            )

        issue_date = request.data.get("issue_date")
        expiry_date = request.data.get("expiry_date")

        if issue_date and expiry_date and issue_date > expiry_date:

            application_logger.warning(
                "vehicle_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_id=str(vehicle.id),
                reason="invalid_date_range",
            )

            return CustomResponse.errorResponse(
                description="Expiry date must be greater than or equal to issue date."
            )

        try:

            with transaction.atomic():

                document = VehicleDocument.objects.create(
                    vehicle=vehicle,
                    document_type=document_type,
                    document_number=request.data.get("document_number"),
                    issue_date=issue_date,
                    expiry_date=expiry_date,
                    issued_by=request.data.get("issued_by"),
                    document_file=request.data.get("document_file"),
                    remarks=request.data.get("remarks"),
                    status=request.data.get(
                        "status",
                        VehicleDocument.Status.ACTIVE,
                    ),
                )

        except Exception as e:

            application_logger.exception(
                "vehicle_document_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_id=str(vehicle.id),
                document_type=document_type,
                reason="vehicle_document_creation_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        application_logger.info(
            "vehicle_document_created",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            vehicle_id=str(vehicle.id),
            document_id=str(document.id),
            document_type=document.document_type,
        )

        return CustomResponse.successResponse(
            description="Vehicle document uploaded successfully.",
            data={
                "id": str(document.id),
                "vehicle_id": str(vehicle.id),
                "document_type": document.document_type,
                "document_number": document.document_number,
                "status": document.status,
            },
        )


class VehicleDocumentListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "vehicle.document.view"

    def get(self, request):

        school = request.school
        vehicle_id = request.GET.get("vehicle_id")

        application_logger.info(
            "vehicle_document_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            vehicle_id=vehicle_id,
        )

        if school is None:

            application_logger.warning(
                "vehicle_document_list_failed",
                requested_by=str(request.user.id),
                vehicle_id=vehicle_id,
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        if not vehicle_id:

            application_logger.warning(
                "vehicle_document_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                reason="vehicle_id_required",
            )

            return CustomResponse.errorResponse(
                description="vehicle_id is required."
            )

        try:

            vehicle = Vehicle.objects.filter(
                id=vehicle_id,
                school=school,
            ).first()

            if vehicle is None:

                application_logger.warning(
                    "vehicle_document_list_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    vehicle_id=vehicle_id,
                    reason="vehicle_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Vehicle not found."
                )

            documents = VehicleDocument.objects.filter(
                vehicle=vehicle,
            ).order_by(
                "document_type"
            )

            data = []

            for document in documents:

                data.append({
                    "id": str(document.id),
                    "document_type": document.document_type,
                    "document_type_display": document.get_document_type_display(),
                    "document_number": document.document_number,
                    "issue_date": document.issue_date,
                    "expiry_date": document.expiry_date,
                    "issued_by": document.issued_by,
                    "document_file":
                        document.document_file

                    ,
                    "remarks": document.remarks,
                    "status": document.status,
                    "status_display": document.get_status_display(),
                    "created_at": document.created_at,
                    "updated_at": document.updated_at,
                })

        except Exception as e:

            application_logger.exception(
                "vehicle_document_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_id=vehicle_id,
                reason="vehicle_document_list_fetch_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        application_logger.info(
            "vehicle_document_list_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            vehicle_id=str(vehicle.id),
            returned_count=len(data),
        )

        return CustomResponse.successResponse(
            description="Vehicle documents fetched successfully.",
            data={
                "vehicle_id": str(vehicle.id),
                "vehicle_number": vehicle.vehicle_number,
                "documents": data,
            },
        )


class UpdateVehicleDocumentAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "vehicle.document.update"

    def put(self, request, document_id):

        school = request.school

        application_logger.info(
            "vehicle_document_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            document_id=str(document_id),
        )

        if school is None:

            application_logger.warning(
                "vehicle_document_update_failed",
                requested_by=str(request.user.id),
                document_id=str(document_id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        document = VehicleDocument.objects.select_related(
            "vehicle"
        ).filter(
            id=document_id,
            vehicle__school=school,
        ).first()

        if document is None:

            application_logger.warning(
                "vehicle_document_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                document_id=str(document_id),
                reason="document_not_found",
            )

            return CustomResponse.errorResponse(
                description="Vehicle document not found."
            )

        document_type = request.data.get("document_type")

        if document_type:

            if document_type not in VehicleDocument.DocumentType.values:

                application_logger.warning(
                    "vehicle_document_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    document_id=str(document.id),
                    vehicle_id=str(document.vehicle.id),
                    document_type=document_type,
                    reason="invalid_document_type",
                )

                return CustomResponse.errorResponse(
                    description="Invalid document type."
                )

            if VehicleDocument.objects.filter(
                vehicle=document.vehicle,
                document_type=document_type,
            ).exclude(
                id=document.id
            ).exists():

                application_logger.warning(
                    "vehicle_document_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    document_id=str(document.id),
                    vehicle_id=str(document.vehicle.id),
                    document_type=document_type,
                    reason="document_type_already_exists",
                )

                return CustomResponse.errorResponse(
                    description=f"{document_type.replace('_', ' ').title()} already exists."
                )

            document.document_type = document_type

        issue_date = request.data.get(
            "issue_date",
            document.issue_date,
        )

        expiry_date = request.data.get(
            "expiry_date",
            document.expiry_date,
        )

        if issue_date and expiry_date and issue_date > expiry_date:

            application_logger.warning(
                "vehicle_document_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                document_id=str(document.id),
                vehicle_id=str(document.vehicle.id),
                reason="invalid_date_range",
            )

            return CustomResponse.errorResponse(
                description="Expiry date must be greater than or equal to issue date."
            )

        if request.data.get("document_number") not in [None, ""]:
            document.document_number = request.data.get(
                "document_number"
            ).strip()

        if "issue_date" in request.data:
            document.issue_date = request.data.get("issue_date") or None

        if "expiry_date" in request.data:
            document.expiry_date = request.data.get("expiry_date") or None

        if "issued_by" in request.data:
            document.issued_by = request.data.get("issued_by")

        if "document_file" in request.data:
            document.document_file = request.data.get("document_file")

        if "remarks" in request.data:
            document.remarks = request.data.get("remarks")

        if "status" in request.data:
            document.status = request.data.get("status")

        try:

            with transaction.atomic():

                document.save()

        except Exception as e:

            application_logger.exception(
                "vehicle_document_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                document_id=str(document.id),
                vehicle_id=str(document.vehicle.id),
                reason="vehicle_document_update_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        application_logger.info(
            "vehicle_document_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            document_id=str(document.id),
            vehicle_id=str(document.vehicle.id),
            document_type=document.document_type,
        )

        return CustomResponse.successResponse(
            description="Vehicle document updated successfully.",
            data={
                "id": str(document.id),
                "vehicle_id": str(document.vehicle.id),

            },
        )

# class CreateRouteAPIView(APIView):
#
#     permission_classes = [IsAuthenticated, HasPermission]
#     required_permission = "route.create"
#
#     def post(self, request):
#
#         school = request.school
#         branch_id = request.data.get("branch_id")
#         route_code = request.data.get("route_code")
#
#         application_logger.info(
#             "route_create_requested",
#             requested_by=str(request.user.id),
#             school_id=str(school.id) if school else None,
#             branch_id=branch_id,
#             route_code=route_code,
#         )
#
#         if school is None:
#
#             application_logger.warning(
#                 "route_create_failed",
#                 requested_by=str(request.user.id),
#                 reason="school_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="School not found."
#             )
#
#         required_fields = [
#             "route_name",
#             "route_code",
#             "source",
#             "destination",
#             "shift",
#         ]
#
#         for field in required_fields:
#
#             if request.data.get(field) in [None, ""]:
#
#                 application_logger.warning(
#                     "route_create_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     field=field,
#                     reason="required_field_missing",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description=f"{field} is required."
#                 )
#
#         branch = None
#
#         if branch_id:
#
#             branch = Branch.objects.filter(
#                 id=branch_id,
#                 school=school,
#             ).first()
#
#             if branch is None:
#
#                 application_logger.warning(
#                     "route_create_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     branch_id=branch_id,
#                     reason="branch_not_found",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Branch not found."
#                 )
#
#         shift = request.data.get("shift")
#
#         if shift not in Route.Shift.values:
#
#             application_logger.warning(
#                 "route_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 shift=shift,
#                 reason="invalid_shift",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="Invalid shift."
#             )
#
#         if Route.objects.filter(
#             school=school,
#             route_code=route_code,
#         ).exists():
#
#             application_logger.warning(
#                 "route_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 route_code=route_code,
#                 reason="route_code_already_exists",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="Route code already exists."
#             )
#
#         try:
#
#             with transaction.atomic():
#
#                 route = Route.objects.create(
#                     school=school,
#                     branch=branch,
#                     route_name=request.data.get("route_name").strip(),
#                     route_code=route_code.strip(),
#                     source=request.data.get("source").strip(),
#                     destination=request.data.get("destination").strip(),
#                     total_distance=request.data.get("total_distance"),
#                     estimated_duration=request.data.get("estimated_duration"),
#                     shift=shift,
#                     status=request.data.get(
#                         "status",
#                         Route.Status.ACTIVE,
#                     ),
#                 )
#
#         except Exception as e:
#
#             application_logger.exception(
#                 "route_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 route_code=route_code,
#                 reason="route_creation_failed",
#                 error=str(e),
#             )
#
#             return CustomResponse.errorResponse(
#                 description=str(e)
#             )
#
#         application_logger.info(
#             "route_created",
#             requested_by=str(request.user.id),
#             school_id=str(school.id),
#             route_id=str(route.id),
#             route_code=route.route_code,
#         )
#
#         return CustomResponse.successResponse(
#             description="Route created successfully.",
#             data={
#                 "id": str(route.id),
#                 "route_name": route.route_name,
#                 "route_code": route.route_code,
#                 "branch": (
#                     {
#                         "id": str(branch.id),
#                         "name": branch.name,
#                     }
#                     if branch
#                     else None
#                 ),
#                 "source": route.source,
#                 "destination": route.destination,
#                 "shift": route.shift,
#                 "status": route.status,
#             },
#         )

class CreateRouteAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "route.create"

    def post(self, request):

        school = request.school

        branch_id = request.data.get("branch_id")
        route_code = request.data.get("route_code")

        application_logger.info(
            "route_create_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            branch_id=branch_id,
            route_code=route_code,
        )

        # =========================================================
        # SCHOOL VALIDATION
        # =========================================================

        if school is None:

            application_logger.warning(
                "route_create_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        # =========================================================
        # REQUIRED ROUTE FIELDS
        # =========================================================

        required_fields = [
            "route_name",
            "route_code",
            "source",
            "destination",
            "shift",
        ]

        for field in required_fields:

            value = request.data.get(field)

            if value in [None, ""]:

                application_logger.warning(
                    "route_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    field=field,
                    reason="required_field_missing",
                )

                return CustomResponse.errorResponse(
                    description=f"{field} is required."
                )

        # =========================================================
        # STOPS
        # =========================================================

        stops = request.data.get("stops")

        if not isinstance(stops, list) or not stops:

            return CustomResponse.errorResponse(
                description="At least one stop is required."
            )

        # =========================================================
        # BRANCH VALIDATION
        # =========================================================

        branch = None

        if branch_id:

            branch = (
                Branch.objects
                .filter(
                    id=branch_id,
                    school=school,
                )
                .first()
            )

            if branch is None:

                application_logger.warning(
                    "route_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    branch_id=branch_id,
                    reason="branch_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Branch not found."
                )

        # =========================================================
        # SHIFT VALIDATION
        # =========================================================

        shift = request.data.get("shift")

        if shift not in Route.Shift.values:

            application_logger.warning(
                "route_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                shift=shift,
                reason="invalid_shift",
            )

            return CustomResponse.errorResponse(
                description="Invalid shift."
            )

        # =========================================================
        # ROUTE CODE DUPLICATE
        # =========================================================

        route_code = route_code.strip()

        if Route.objects.filter(
            school=school,
            route_code=route_code,
        ).exists():

            application_logger.warning(
                "route_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                route_code=route_code,
                reason="route_code_already_exists",
            )

            return CustomResponse.errorResponse(
                description="Route code already exists."
            )

        # =========================================================
        # STOP ORDER VALIDATION
        # =========================================================

        stop_orders = []

        for stop_data in stops:

            if not isinstance(stop_data, dict):

                return CustomResponse.errorResponse(
                    description="Each stop must be an object."
                )

            stop_id = stop_data.get("stop_id")
            stop_order = stop_data.get("stop_order")

            if not stop_id:
                return CustomResponse.errorResponse(
                    description="stop_id is required for every stop."
                )

            if stop_order in [None, ""]:
                return CustomResponse.errorResponse(
                    description=(
                        "stop_order is required for every stop."
                    )
                )

            try:

                stop_order = int(stop_order)

                if stop_order < 1:

                    return CustomResponse.errorResponse(
                        description=(
                            "stop_order must be greater than 0."
                        )
                    )

            except (ValueError, TypeError):

                return CustomResponse.errorResponse(
                    description="Invalid stop_order."
                )

            stop_orders.append(stop_order)

        # =========================================================
        # DUPLICATE STOP ORDER
        # =========================================================

        if len(stop_orders) != len(set(stop_orders)):

            return CustomResponse.errorResponse(
                description="Duplicate stop orders are not allowed."
            )

        # =========================================================
        # SEQUENTIAL STOP ORDER
        # =========================================================

        expected_orders = list(
            range(1, len(stops) + 1)
        )

        if sorted(stop_orders) != expected_orders:

            return CustomResponse.errorResponse(
                description=(
                    "Stop orders must start from 1 and "
                    "be sequential."
                )
            )

        # =========================================================
        # DUPLICATE STOP IDS
        # =========================================================

        stop_ids = [
            stop_data.get("stop_id")
            for stop_data in stops
        ]

        if len(stop_ids) != len(set(stop_ids)):

            return CustomResponse.errorResponse(
                description="Duplicate stops are not allowed."
            )

        # =========================================================
        # GET ALL STOPS
        # =========================================================

        stop_queryset = (
            Stop.objects
            .filter(
                id__in=stop_ids,
                school=school,
            )
        )

        stops_by_id = {
            str(stop.id): stop
            for stop in stop_queryset
        }

        # =========================================================
        # VALIDATE ALL STOPS EXIST
        # =========================================================

        for stop_id in stop_ids:

            stop = stops_by_id.get(str(stop_id))

            if stop is None:

                application_logger.warning(
                    "route_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    stop_id=stop_id,
                    reason="stop_not_found",
                )

                return CustomResponse.errorResponse(
                    description=f"Stop not found: {stop_id}.",
                    status_code=404,
                )

        # =========================================================
        # VALIDATE BRANCH
        # =========================================================

        if branch:

            for stop in stops_by_id.values():

                if stop.branch_id:

                    if stop.branch_id != branch.id:

                        return CustomResponse.errorResponse(
                            description=(
                                f"Stop '{stop.stop_name}' "
                                "does not belong to the route branch."
                            )
                        )

        # =========================================================
        # SCHOOL STOP VALIDATION
        # =========================================================

        school_stop_indexes = []

        for index, stop_data in enumerate(stops):

            stop = stops_by_id.get(
                str(stop_data.get("stop_id"))
            )

            if stop.stop_type == Stop.StopType.SCHOOL:

                school_stop_indexes.append(index)

        # Only one school stop
        if len(school_stop_indexes) > 1:

            return CustomResponse.errorResponse(
                description=(
                    "A route can have only one school stop."
                )
            )

        if school_stop_indexes:

            school_stop_index = school_stop_indexes[0]

            # -----------------------------------------------------
            # MORNING
            # School must be the last stop
            # -----------------------------------------------------

            if shift == Route.Shift.MORNING:

                if school_stop_index != len(stops) - 1:

                    return CustomResponse.errorResponse(
                        description=(
                            "For morning routes, the school "
                            "stop must be the last stop."
                        )
                    )

            # -----------------------------------------------------
            # EVENING
            # School must be the first stop
            # -----------------------------------------------------

            elif shift == Route.Shift.EVENING:

                if school_stop_index != 0:

                    return CustomResponse.errorResponse(
                        description=(
                            "For evening routes, the school "
                            "stop must be the first stop."
                        )
                    )

            # -----------------------------------------------------
            # AFTERNOON
            # No special rule currently
            # -----------------------------------------------------

            elif shift == Route.Shift.AFTERNOON:

                pass

        # =========================================================
        # CREATE ROUTE + ROUTE STOPS
        # =========================================================

        try:

            with transaction.atomic():

                # -------------------------------------------------
                # Create Route
                # -------------------------------------------------

                route = Route.objects.create(
                    school=school,
                    branch=branch,
                    route_name=request.data.get(
                        "route_name"
                    ).strip(),
                    route_code=route_code,
                    source=request.data.get(
                        "source"
                    ).strip(),
                    destination=request.data.get(
                        "destination"
                    ).strip(),
                    total_distance=request.data.get(
                        "total_distance"
                    ),
                    estimated_duration=request.data.get(
                        "estimated_duration"
                    ),
                    shift=shift,
                    status=request.data.get(
                        "status",
                        Route.Status.ACTIVE,
                    ),
                )

                # -------------------------------------------------
                # Create Route Stops
                # -------------------------------------------------

                created_route_stops = []

                for stop_data in stops:

                    stop = stops_by_id.get(
                        str(stop_data.get("stop_id"))
                    )

                    route_stop = RouteStop.objects.create(

                        route=route,

                        stop=stop,

                        stop_order=int(
                            stop_data.get("stop_order")
                        ),

                        pickup_time=stop_data.get(
                            "pickup_time"
                        ),

                        drop_time=stop_data.get(
                            "drop_time"
                        ),

                        distance_from_previous_stop=(
                            stop_data.get(
                                "distance_from_previous_stop",
                                0,
                            )
                            or 0
                        ),

                        estimated_travel_time=(
                            stop_data.get(
                                "estimated_travel_time"
                            )
                        ),
                    )

                    created_route_stops.append(
                        route_stop
                    )

        except Exception as e:

            application_logger.exception(
                "route_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                route_code=route_code,
                reason="route_creation_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        # =========================================================
        # SUCCESS LOG
        # =========================================================

        application_logger.info(
            "route_created",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            route_id=str(route.id),
            route_code=route.route_code,
            route_stop_count=len(created_route_stops),
        )

        # =========================================================
        # RESPONSE
        # =========================================================

        return CustomResponse.successResponse(
            description="Route and stops created successfully.",
            data={
                "id": str(route.id),
            },
        )




class RouteListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "route.view"

    def get(self, request):

        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required."
            )

        branch_id = request.headers.get("X-Branch-Id")
        shift = request.GET.get("shift")
        status = request.GET.get("status")
        search = request.GET.get("search", "").strip()

        try:

            today = timezone.localdate()

            # ---------------------------------------------------------
            # Vehicle assignments
            # ---------------------------------------------------------

            assignments = (
                VehicleAssignment.objects
                .filter(
                    school=school,
                )
                .filter(
                    Q(effective_from__isnull=True)
                    | Q(effective_from__lte=today)
                )
                .filter(
                    Q(effective_to__isnull=True)
                    | Q(effective_to__gte=today)
                )
                .select_related(
                    "vehicle",
                    "driver",
                    "attendant",
                )
                .order_by(
                    "-effective_from",
                    "-created_at",
                )
            )

            # ---------------------------------------------------------
            # Routes
            # ---------------------------------------------------------

            routes = (
                Route.objects
                .select_related(
                    "branch",
                )
                .annotate(
                    stops_count=Count(
                        "route_stops",
                        distinct=True,
                    )
                )
                .prefetch_related(
                    Prefetch(
                        "vehicle_assignments",
                        queryset=assignments,
                        to_attr="current_assignments",
                    )
                )
                .filter(
                    school=school,
                )
            )

            # ---------------------------------------------------------
            # Filters
            # ---------------------------------------------------------

            if branch_id:

                routes = routes.filter(
                    branch_id=branch_id,
                )

            if shift:

                routes = routes.filter(
                    shift=shift,
                )

            if status:

                routes = routes.filter(
                    status=status,
                )

            if search:

                routes = routes.filter(
                    Q(route_name__icontains=search)
                    | Q(route_code__icontains=search)
                    | Q(source__icontains=search)
                    | Q(destination__icontains=search)
                )

            routes = routes.order_by(
                "route_name",
            )

            data = []

            # ---------------------------------------------------------
            # Response
            # ---------------------------------------------------------

            for route in routes:

                vehicle_assignment = (
                    route.current_assignments[0]
                    if route.current_assignments
                    else None
                )

                vehicle = (
                    vehicle_assignment.vehicle
                    if vehicle_assignment
                    else None
                )

                driver = (
                    vehicle_assignment.driver
                    if vehicle_assignment
                    else None
                )
                attendant = (
                    vehicle_assignment.attendant
                    if vehicle_assignment
                    else None
                )


                # -----------------------------------------------------
                # Student count
                # -----------------------------------------------------

                student_count = 0

                if vehicle_assignment:

                    student_count = (
                        vehicle_assignment
                        .student_assignments
                        .filter(
                            status=StudentTransport.Status.ACTIVE,
                        )
                        .count()
                    )

                # -----------------------------------------------------
                # Data
                # -----------------------------------------------------

                data.append({

                    "id": str(route.id),

                    "route_name": route.route_name,

                    "route_code": route.route_code,

                    "branch": (
                        {
                            "id": str(route.branch.id),
                            "name": route.branch.name,
                        }
                        if route.branch
                        else None
                    ),

                    "source": route.source,

                    "destination": route.destination,

                    "total_distance": route.total_distance,

                    "estimated_duration": (
                        route.estimated_duration
                    ),

                    "shift": route.shift,

                    "shift_display": (
                        route.get_shift_display()
                    ),

                    "status": route.status,

                    "status_display": (
                        route.get_status_display()
                    ),

                    # -------------------------------------------------
                    # Vehicle
                    # -------------------------------------------------

                    "assigned_vehicle": (
                        {
                            "id": str(vehicle.id),
                            "vehicle_number": (
                                vehicle.vehicle_number
                            ),
                            "vehicle_type": (
                                vehicle.vehicle_type
                            ),
                            "capacity": vehicle.capacity,
                        }
                        if vehicle
                        else None
                    ),

                    # -------------------------------------------------
                    # Driver
                    # -------------------------------------------------

                    "driver": (
                        {
                            "id": str(driver.id),
                            "employee_id": (
                                driver.employee_id
                            ),
                            "name": driver.name,
                            "mobile": driver.mobile,
                        }
                        if driver
                        else None
                    ),

                    "attendant": (
                        {"id":str(attendant.id),
                         "employee_id":(
                             attendant.employee_id
                         ),
                         "name": attendant.name,
                         "mobile": attendant.mobile,

                        }
                        if attendant
                        else None
                    ),

                    # -------------------------------------------------
                    # Counts
                    # -------------------------------------------------

                    "stops_count": route.stops_count,

                    "student_count": student_count,

                    "created_at": route.created_at,

                    "updated_at": route.updated_at,
                })

            application_logger.info(
                "route_list_fetched",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                total=len(data),
            )

            return CustomResponse.successResponse(
                description="Routes fetched successfully.",
                total=len(data),
                data=data,
            )

        except Exception as e:

            application_logger.exception(
                "route_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Failed to fetch routes."
            )

class RouteDetailsAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "route.view"

    def get(self, request, route_id):

        school = request.school

        application_logger.info(
            "route_details_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            route_id=str(route_id),
        )

        if not school:

            application_logger.warning(
                "route_details_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        try:

            # =========================================================
            # ROUTE
            # =========================================================

            route = (
                Route.objects
                .select_related(
                    "branch",
                )
                .filter(
                    id=route_id,
                    school=school,
                )
                .first()
            )

            if not route:

                application_logger.warning(
                    "route_details_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    route_id=str(route_id),
                    reason="route_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Route not found.",
                    status_code=404,
                )

            # =========================================================
            # VEHICLE ASSIGNMENT
            # =========================================================

            vehicle_assignment = (
                VehicleAssignment.objects
                .select_related(
                    "vehicle",
                    "driver",
                    "attendant",
                )
                .annotate(
                    active_student_count=Count(
                        "student_assignments",
                        filter=Q(
                            student_assignments__status=(
                                StudentTransport.Status.ACTIVE
                            )
                        ),
                        distinct=True,
                    )
                )
                .filter(
                    school=school,
                    route=route,
                    status=VehicleAssignment.Status.ACTIVE,
                )
                .first()
            )

            vehicle = (
                vehicle_assignment.vehicle
                if vehicle_assignment
                else None
            )

            driver = (
                vehicle_assignment.driver
                if vehicle_assignment
                else None
            )

            attendant = (
                vehicle_assignment.attendant
                if vehicle_assignment
                else None
            )

            students_count = (
                vehicle_assignment.active_student_count
                if vehicle_assignment
                else 0
            )

            # =========================================================
            # ROUTE STOPS
            # =========================================================

            route_stops = (
                RouteStop.objects
                .select_related(
                    "stop",
                )
                .filter(
                    route=route,
                )
                .order_by(
                    "stop_order",
                )
            )

            stops_data = []

            for route_stop in route_stops:

                stop = route_stop.stop

                stops_data.append({

                    "id": str(route_stop.id),

                    "stop": {
                        "id": str(stop.id),
                        "stop_name": stop.stop_name,
                        "stop_code": stop.stop_code,
                        "stop_type": stop.stop_type,
                        "landmark": stop.landmark,
                        "address": stop.address,
                        "latitude": stop.latitude,
                        "longitude": stop.longitude,
                    },

                    "stop_order": route_stop.stop_order,

                    "pickup_time": route_stop.pickup_time,

                    "drop_time": route_stop.drop_time,

                    "distance_from_previous_stop": (
                        route_stop.distance_from_previous_stop
                    ),

                    "estimated_travel_time": (
                        route_stop.estimated_travel_time
                    ),
                })

            # =========================================================
            # COUNTS
            # =========================================================

            stops_count = len(stops_data)

            vehicle_capacity = (
                vehicle.capacity
                if vehicle
                else 0
            )

            capacity_utilization = None

            if vehicle_capacity:

                capacity_utilization = round(
                    (
                        students_count
                        / vehicle_capacity
                    ) * 100,
                    2,
                )

            # =========================================================
            # RESPONSE
            # =========================================================

            data = {

                # -----------------------------------------------------
                # Route
                # -----------------------------------------------------

                "route": {

                    "id": str(route.id),

                    "route_code": route.route_code,

                    "route_name": route.route_name,

                    "source": route.source,

                    "destination": route.destination,

                    "shift": route.shift,

                    "shift_display": (
                        route.get_shift_display()
                    ),

                    "status": route.status,

                    "status_display": (
                        route.get_status_display()
                    ),

                    "total_distance": route.total_distance,

                    "estimated_duration": (
                        route.estimated_duration
                    ),

                    "branch": (
                        {
                            "id": str(route.branch.id),
                            "name": route.branch.name,
                        }
                        if route.branch
                        else None
                    ),
                },

                # -----------------------------------------------------
                # Vehicle Assignment
                # -----------------------------------------------------

                "vehicle_assignment_id": (
                    str(vehicle_assignment.id)
                    if vehicle_assignment
                    else None
                ),

                # -----------------------------------------------------
                # Vehicle
                # -----------------------------------------------------

                "vehicle": {

                    "id": (
                        str(vehicle.id)
                        if vehicle
                        else None
                    ),

                    "vehicle_number": (
                        vehicle.vehicle_number
                        if vehicle
                        else None
                    ),

                    "vehicle_type": (
                        vehicle.vehicle_type
                        if vehicle
                        else None
                    ),

                    "capacity": (
                        vehicle.capacity
                        if vehicle
                        else None
                    ),

                    "status": (
                        vehicle.status
                        if vehicle
                        else None
                    ),
                },

                # -----------------------------------------------------
                # Driver
                # -----------------------------------------------------

                "driver": (
                    {
                        "id": str(driver.id),
                        "name": driver.name,
                        "mobile": driver.mobile,
                        "experience": driver.experience,
                        "profile_image": driver.profile_image,
                    }
                    if driver
                    else None
                ),

                # -----------------------------------------------------
                # Attendant
                # -----------------------------------------------------

                "attendant": (
                    {
                        "id": str(attendant.id),
                        "name": attendant.name,
                        "mobile": attendant.mobile,
                        "experience": attendant.experience,
                        "profile_image": attendant.profile_image,
                    }
                    if attendant
                    else None
                ),

                # -----------------------------------------------------
                # Summary
                # -----------------------------------------------------

                "summary": {

                    "stops_count": stops_count,

                    "students_assigned": students_count,

                    "vehicle_capacity": vehicle_capacity,

                    "capacity_utilization": (
                        capacity_utilization
                    ),

                    "is_over_capacity": (
                        students_count > vehicle_capacity
                        if vehicle_capacity
                        else False
                    ),
                },

                # -----------------------------------------------------
                # Stops
                # -----------------------------------------------------

                "stops": stops_data,
            }

            application_logger.info(
                "route_details_fetched",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                route_id=str(route.id),
                vehicle_assignment_id=(
                    str(vehicle_assignment.id)
                    if vehicle_assignment
                    else None
                ),
                vehicle_id=(
                    str(vehicle.id)
                    if vehicle
                    else None
                ),
                stops_count=stops_count,
                students_count=students_count,
            )

            return CustomResponse.successResponse(
                description="Route details fetched successfully.",
                data=data,
            )

        except Exception as e:

            application_logger.exception(
                "route_details_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                route_id=str(route_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Failed to fetch route details."
            )




# class UpdateRouteAPIView(APIView):
#
#     permission_classes = [IsAuthenticated, HasPermission]
#     required_permission = "route.update"
#
#     def put(self, request, route_id):
#
#         school = request.school
#
#         application_logger.info(
#             "route_update_requested",
#             requested_by=str(request.user.id),
#             school_id=str(school.id) if school else None,
#             route_id=str(route_id),
#         )
#
#         if school is None:
#
#             application_logger.warning(
#                 "route_update_failed",
#                 requested_by=str(request.user.id),
#                 route_id=str(route_id),
#                 reason="school_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="School not found."
#             )
#
#         route = Route.objects.filter(
#             id=route_id,
#             school=school,
#         ).first()
#
#         if route is None:
#
#             application_logger.warning(
#                 "route_update_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 route_id=str(route_id),
#                 reason="route_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="Route not found."
#             )
#
#         branch = route.branch
#
#         if "branch_id" in request.data:
#
#             branch_id = request.data.get("branch_id")
#
#             if branch_id:
#
#                 branch = Branch.objects.filter(
#                     id=branch_id,
#                     school=school,
#                 ).first()
#
#                 if branch is None:
#
#                     application_logger.warning(
#                         "route_update_failed",
#                         requested_by=str(request.user.id),
#                         school_id=str(school.id),
#                         route_id=str(route.id),
#                         branch_id=branch_id,
#                         reason="branch_not_found",
#                     )
#
#                     return CustomResponse.errorResponse(
#                         description="Branch not found."
#                     )
#
#             else:
#
#                 branch = None
#
#         route_code = request.data.get("route_code")
#
#         if route_code:
#
#             if Route.objects.filter(
#                 school=school,
#                 route_code=route_code,
#             ).exclude(
#                 id=route.id,
#             ).exists():
#
#                 application_logger.warning(
#                     "route_update_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     route_id=str(route.id),
#                     route_code=route_code,
#                     reason="route_code_already_exists",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Route code already exists."
#                 )
#
#             route.route_code = route_code.strip()
#
#         shift = request.data.get("shift")
#
#         if shift:
#
#             if shift not in Route.Shift.values:
#
#                 application_logger.warning(
#                     "route_update_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     route_id=str(route.id),
#                     shift=shift,
#                     reason="invalid_shift",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Invalid shift."
#                 )
#
#             route.shift = shift
#
#         status = request.data.get("status")
#
#         if status:
#
#             if status not in Route.Status.values:
#
#                 application_logger.warning(
#                     "route_update_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     route_id=str(route.id),
#                     status=status,
#                     reason="invalid_status",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Invalid status."
#                 )
#
#             route.status = status
#
#         if request.data.get("route_name") not in [None, ""]:
#             route.route_name = request.data.get("route_name").strip()
#
#         if request.data.get("source") not in [None, ""]:
#             route.source = request.data.get("source").strip()
#
#         if request.data.get("destination") not in [None, ""]:
#             route.destination = request.data.get("destination").strip()
#
#         if "total_distance" in request.data:
#             route.total_distance = request.data.get("total_distance")
#
#         if "estimated_duration" in request.data:
#             route.estimated_duration = request.data.get("estimated_duration")
#
#         route.branch = branch
#
#         try:
#
#             with transaction.atomic():
#
#                 route.save()
#
#         except Exception as e:
#
#             application_logger.exception(
#                 "route_update_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 route_id=str(route.id),
#                 reason="route_update_failed",
#                 error=str(e),
#             )
#
#             return CustomResponse.errorResponse(
#                 description=str(e)
#             )
#
#         application_logger.info(
#             "route_updated",
#             requested_by=str(request.user.id),
#             school_id=str(school.id),
#             route_id=str(route.id),
#             route_code=route.route_code,
#         )
#
#         return CustomResponse.successResponse(
#             description="Route updated successfully.",
#             data={
#                 "id": str(route.id),
#                 "route_name": route.route_name,
#                 "route_code": route.route_code,
#                 "branch": (
#                     {
#                         "id": str(route.branch.id),
#                         "name": route.branch.name,
#                     }
#                     if route.branch
#                     else None
#                 ),
#                 "source": route.source,
#                 "destination": route.destination,
#                 "total_distance": route.total_distance,
#                 "estimated_duration": route.estimated_duration,
#                 "shift": route.shift,
#                 "status": route.status,
#             },
#         )


class RouteUpdateError(Exception):
    """Validation error -> 400 with this message."""


def _clean_decimal(value, label, allow_null=True):
    if value in (None, ""):
        if allow_null:
            return None
        raise RouteUpdateError(f"{label} is required.")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise RouteUpdateError(f"{label} must be a number.")
    if not number.is_finite() or number < 0:
        raise RouteUpdateError(f"{label} must be 0 or more.")
    if number >= Decimal("10000"):          # max_digits=6, decimal_places=2
        raise RouteUpdateError(f"{label} is too large.")
    return round(number, 2)


def _clean_positive_int(value, label):
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (ValueError, TypeError):
        raise RouteUpdateError(f"{label} must be a whole number.")
    if number < 0:
        raise RouteUpdateError(f"{label} must be 0 or more.")
    return number


def _clean_time(value, label):
    if value in (None, ""):
        return None
    parsed = parse_time(str(value))
    if parsed is None:
        raise RouteUpdateError(f"{label}: invalid time. Use HH:MM.")
    return parsed


def clean_route_stops(stops, school, branch):
    """
    Validate the stops list. Returns (rows, stops_by_id) where rows is
    a list of dicts with the RouteStop field values, in stop_order.
    """
    if not isinstance(stops, list):
        raise RouteUpdateError("stops must be a list.")

    rows = []
    seen_stops = set()

    for index, stop_data in enumerate(stops, start=1):
        if not isinstance(stop_data, dict):
            raise RouteUpdateError(f"Stop {index}: each stop must be an object.")

        stop_uuid = parse_uuid(stop_data.get("stop_id"))
        if stop_uuid is None:
            raise RouteUpdateError(f"Stop {index}: valid stop_id is required.")
        if stop_uuid in seen_stops:
            raise RouteUpdateError("Duplicate stops are not allowed.")
        seen_stops.add(stop_uuid)

        if stop_data.get("stop_order") in (None, ""):
            raise RouteUpdateError(f"Stop {index}: stop_order is required.")
        try:
            stop_order = int(stop_data.get("stop_order"))
        except (ValueError, TypeError):
            raise RouteUpdateError(f"Stop {index}: invalid stop_order.")

        rows.append({
            "stop_id": stop_uuid,
            "stop_order": stop_order,
            "pickup_time": _clean_time(stop_data.get("pickup_time"), f"Stop {index} pickup_time"),
            "drop_time": _clean_time(stop_data.get("drop_time"), f"Stop {index} drop_time"),
            "distance_from_previous_stop": (
                _clean_decimal(
                    stop_data.get("distance_from_previous_stop"),
                    f"Stop {index} distance_from_previous_stop",
                ) or Decimal("0")
            ),
            "estimated_travel_time": _clean_positive_int(
                stop_data.get("estimated_travel_time"),
                f"Stop {index} estimated_travel_time",
            ),
        })

    # Orders must be exactly 1..n
    orders = sorted(row["stop_order"] for row in rows)
    if orders != list(range(1, len(rows) + 1)):
        raise RouteUpdateError("Stop orders must start from 1 and be sequential (no gaps or duplicates).")

    stops_by_id = {
        stop.id: stop
        for stop in Stop.objects.filter(id__in=seen_stops, school=school)
    }

    for row in rows:
        stop = stops_by_id.get(row["stop_id"])
        if stop is None:
            raise RouteUpdateError(f"Stop not found: {row['stop_id']}.")
        if branch and stop.branch_id and stop.branch_id != branch.id:
            raise RouteUpdateError(
                f"Stop '{stop.stop_name}' does not belong to the route branch."
            )

    rows.sort(key=lambda row: row["stop_order"])
    return rows, stops_by_id


def sync_route_stops(route, rows, stops_by_id):
    """
    Make the route's stops match rows WITHOUT deleting kept rows, so
    route_stop_id stays the same. Returns a change summary.

    all_objects is used so soft-deleted rows (still in the table) are
    included: they would otherwise break unique (route, stop) and
    unique (route, stop_order).
    """
    wanted = {row["stop_id"] for row in rows}

    # 1. Remove stops taken off the route (and old soft-deleted leftovers)
    removed, _ = (
        RouteStop.all_objects
        .filter(route=route)
        .exclude(stop_id__in=wanted)
        .delete()
    )

    # 2. Park the kept rows on temporary orders (1001+), so a reorder
    #    like 1 <-> 2 never collides with unique (route, stop_order)
    RouteStop.all_objects.filter(route=route).update(stop_order=F("stop_order") + 1000)

    existing = {
        route_stop.stop_id: route_stop
        for route_stop in RouteStop.all_objects.filter(route=route)
    }

    created = updated = 0
    fields = ["stop_order", "pickup_time", "drop_time",
              "distance_from_previous_stop", "estimated_travel_time"]

    # 3. Update kept rows (same id) / create new ones
    for row in rows:
        route_stop = existing.get(row["stop_id"])

        if route_stop:
            for field in fields:
                setattr(route_stop, field, row[field])
            # bring back a soft-deleted row instead of inserting a duplicate
            route_stop.is_deleted = False
            route_stop.deleted_at = None
            route_stop.deleted_by = None
            route_stop.save()
            updated += 1
        else:
            RouteStop.objects.create(
                route=route,
                stop=stops_by_id[row["stop_id"]],
                **{field: row[field] for field in fields},
            )
            created += 1

    return {"stops_created": created, "stops_updated": updated, "stops_removed": removed}


class UpdateRouteAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "route.update"

    def put(self, request, route_id):
        school = request.school
        data = request.data

        application_logger.info(
            "route_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            route_id=str(route_id),
            stops_sent="stops" in data,
        )

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        route = Route.objects.filter(id=route_id, school=school).select_related("branch").first()

        if route is None:
            return CustomResponse.errorResponse(
                description="Route not found.",
                status_code=404,
            )

        summary = None

        try:
            # =====================================================
            # ROUTE FIELDS (partial)
            # =====================================================
            branch = route.branch

            if "branch_id" in data:
                if data.get("branch_id"):
                    branch = Branch.objects.filter(
                        id=parse_uuid(data.get("branch_id")), school=school,
                    ).first()
                    if branch is None:
                        raise RouteUpdateError("Branch not found.")
                else:
                    branch = None

            for field in ("route_name", "route_code", "source", "destination"):
                if field in data:
                    value = str(data.get(field) or "").strip()
                    if not value:
                        raise RouteUpdateError(f"{field} cannot be empty.")
                    setattr(route, field, value)

            if "route_code" in data and (
                Route.objects
                .filter(school=school, route_code__iexact=route.route_code)
                .exclude(id=route.id)
                .exists()
            ):
                raise RouteUpdateError("Route code already exists.")

            if "shift" in data:
                if data.get("shift") not in Route.Shift.values:
                    raise RouteUpdateError(
                        f"Invalid shift. Use {', '.join(Route.Shift.values)}."
                    )
                route.shift = data.get("shift")

            if "status" in data:
                if data.get("status") not in Route.Status.values:
                    raise RouteUpdateError(
                        f"Invalid status. Use {', '.join(Route.Status.values)}."
                    )
                route.status = data.get("status")

            if "total_distance" in data:
                route.total_distance = _clean_decimal(data.get("total_distance"), "total_distance")

            if "estimated_duration" in data:
                route.estimated_duration = _clean_positive_int(
                    data.get("estimated_duration"), "estimated_duration",
                )

            route.branch = branch

            # =====================================================
            # STOPS (validated before anything is saved)
            # =====================================================
            stops_provided = "stops" in data
            rows, stops_by_id = [], {}

            if stops_provided:
                rows, stops_by_id = clean_route_stops(data.get("stops") or [], school, branch)

            # Branch changed but stops not sent: existing stops must fit it
            if not stops_provided and "branch_id" in data and branch:
                wrong = (
                    RouteStop.objects
                    .filter(route=route, stop__branch__isnull=False)
                    .exclude(stop__branch_id=branch.id)
                    .select_related("stop")
                    .first()
                )
                if wrong:
                    raise RouteUpdateError(
                        f"Stop '{wrong.stop.stop_name}' does not belong to the new branch. "
                        "Send stops to change them."
                    )

            # =====================================================
            # SAVE
            # =====================================================
            with transaction.atomic():
                route.save()

                if stops_provided:
                    summary = sync_route_stops(route, rows, stops_by_id)

        except RouteUpdateError as exc:
            application_logger.warning(
                "route_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                route_id=str(route.id),
                reason=str(exc),
            )
            return CustomResponse.errorResponse(description=str(exc))

        except Exception as exc:
            application_logger.exception(
                "route_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                route_id=str(route.id),
                error=str(exc),
            )
            return CustomResponse.errorResponse(description="Failed to update route.")

        application_logger.info(
            "route_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            route_id=str(route.id),
            route_code=route.route_code,
            stops_changes=summary,
        )

        # Return the route with its stops, so the frontend always has the
        # current route_stop_id values.
        route_stops = (
            RouteStop.objects
            .filter(route=route)
            .select_related("stop")
            .order_by("stop_order")
        )

        return CustomResponse.successResponse(
            description="Route updated successfully.",
            data={
                "id": str(route.id),
                "route_name": route.route_name,
                "route_code": route.route_code,
                "source": route.source,
                "destination": route.destination,
                "shift": route.shift,
                "status": route.status,
                "branch_id": str(route.branch_id) if route.branch_id else None,
                "total_distance": route.total_distance,
                "estimated_duration": route.estimated_duration,
                "stops": [
                    {
                        "route_stop_id": str(route_stop.id),
                        "stop_id": str(route_stop.stop_id),
                        "stop_name": route_stop.stop.stop_name,
                        "stop_code": route_stop.stop.stop_code,
                        "stop_type": route_stop.stop.stop_type,
                        "stop_order": route_stop.stop_order,
                        "pickup_time": route_stop.pickup_time,
                        "drop_time": route_stop.drop_time,
                        "distance_from_previous_stop": route_stop.distance_from_previous_stop,
                        "estimated_travel_time": route_stop.estimated_travel_time,
                    }
                    for route_stop in route_stops
                ],
                "changes": summary,     # null when stops were not sent
            },
        )

class CreateRouteStopAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "route.stop.create"

    def post(self, request):
        school = request.school

        route_id = request.data.get("route_id")
        stop_id = request.data.get("stop_id")
        stop_order = request.data.get("stop_order")

        pickup_time = request.data.get("pickup_time")
        drop_time = request.data.get("drop_time")
        distance_from_previous_stop = request.data.get(
            "distance_from_previous_stop",
            0,
        )
        estimated_travel_time = request.data.get(
            "estimated_travel_time"
        )

        application_logger.info(
            "route_stop_create_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            route_id=route_id,
            stop_id=stop_id,
            stop_order=stop_order,
        )

        # ---------------------------------------------------------
        # School validation
        # ---------------------------------------------------------

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        # ---------------------------------------------------------
        # Required fields
        # ---------------------------------------------------------

        required_fields = {
            "route_id": route_id,
            "stop_id": stop_id,
            "stop_order": stop_order,
        }

        for field, value in required_fields.items():
            if value in [None, ""]:
                return CustomResponse.errorResponse(
                    description=f"{field} is required."
                )

        # ---------------------------------------------------------
        # Stop order validation
        # ---------------------------------------------------------

        try:
            stop_order = int(stop_order)

            if stop_order < 1:
                return CustomResponse.errorResponse(
                    description="stop_order must be greater than 0."
                )

        except (ValueError, TypeError):
            return CustomResponse.errorResponse(
                description="Invalid stop_order."
            )

        # ---------------------------------------------------------
        # Route
        # ---------------------------------------------------------

        route = Route.objects.filter(
            id=route_id,
            school=school,
        ).first()

        if route is None:
            return CustomResponse.errorResponse(
                description="Route not found."
            )

        # ---------------------------------------------------------
        # Stop
        # ---------------------------------------------------------

        stop = Stop.objects.filter(
            id=stop_id,
            school=school,
        ).first()

        if stop is None:
            return CustomResponse.errorResponse(
                description="Stop not found."
            )

        # ---------------------------------------------------------
        # Branch validation
        # ---------------------------------------------------------

        if route.branch_id and stop.branch_id:
            if route.branch_id != stop.branch_id:
                return CustomResponse.errorResponse(
                    description="Stop does not belong to the route branch."
                )

        # ---------------------------------------------------------
        # Duplicate stop
        # ---------------------------------------------------------

        if RouteStop.objects.filter(
            route=route,
            stop=stop,
        ).exists():
            return CustomResponse.errorResponse(
                description="Stop is already mapped to this route."
            )

        # ---------------------------------------------------------
        # Duplicate stop order
        # ---------------------------------------------------------

        if RouteStop.objects.filter(
            route=route,
            stop_order=stop_order,
        ).exists():
            return CustomResponse.errorResponse(
                description="Stop order already exists for this route."
            )

        # ---------------------------------------------------------
        # School stop validation
        # ---------------------------------------------------------

        if stop.stop_type == Stop.StopType.SCHOOL:

            existing_stop_count = RouteStop.objects.filter(
                route=route
            ).count()

            # Morning:
            # School must be the last stop.
            #
            # If this is the first stop being added,
            # stop_order should be 1.
            #
            # When adding subsequent stops, school should
            # always be after all regular stops.

            if route.shift == Route.Shift.MORNING:

                if stop_order != existing_stop_count + 1:
                    return CustomResponse.errorResponse(
                        description=(
                            "For morning routes, the school stop "
                            "must be the last stop."
                        )
                    )

            # Evening:
            # School must be the first stop.

            elif route.shift == Route.Shift.EVENING:

                if stop_order != 1:
                    return CustomResponse.errorResponse(
                        description=(
                            "For evening routes, the school stop "
                            "must be the first stop."
                        )
                    )

            # Afternoon - business rule can be defined later.
            elif route.shift == Route.Shift.AFTERNOON:

                pass

        # ---------------------------------------------------------
        # Regular stop validation
        # ---------------------------------------------------------

        if stop.stop_type == Stop.StopType.REGULAR:

            # If school stop already exists for an evening route,
            # regular stops can only come after school.
            if route.shift == Route.Shift.EVENING:

                school_stop_exists = RouteStop.objects.filter(
                    route=route,
                    stop__stop_type=Stop.StopType.SCHOOL,
                ).exists()

                if school_stop_exists and stop_order == 1:
                    return CustomResponse.errorResponse(
                        description=(
                            "For evening routes, the school stop "
                            "must remain the first stop."
                        )
                    )

        # ---------------------------------------------------------
        # Create Route Stop
        # ---------------------------------------------------------

        try:
            with transaction.atomic():

                route_stop = RouteStop.objects.create(
                    route=route,
                    stop=stop,
                    stop_order=stop_order,
                    pickup_time=pickup_time,
                    drop_time=drop_time,
                    distance_from_previous_stop=(
                        distance_from_previous_stop or 0
                    ),
                    estimated_travel_time=estimated_travel_time,
                )

        except Exception as e:

            application_logger.exception(
                "route_stop_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                route_id=str(route.id),
                stop_id=str(stop.id),
                stop_order=stop_order,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        # ---------------------------------------------------------
        # Success log
        # ---------------------------------------------------------

        application_logger.info(
            "route_stop_created",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            route_stop_id=str(route_stop.id),
            route_id=str(route.id),
            stop_id=str(stop.id),
            stop_order=route_stop.stop_order,
        )

        # ---------------------------------------------------------
        # Response
        # ---------------------------------------------------------

        return CustomResponse.successResponse(
            description="Route stop created successfully.",
            data={
                "id": str(route_stop.id),

            },
        )

class RouteStopListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "route.stop.view"

    def get(self, request):

        school = request.school
        route_id = request.GET.get("route_id")
        search = request.GET.get("search", "").strip()

        application_logger.info(
            "route_stop_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            route_id=route_id,
            search=search,
        )

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        if not route_id:
            return CustomResponse.errorResponse(
                description="route_id is required."
            )

        try:

            # ---------------------------------------------------------
            # Route
            # ---------------------------------------------------------

            route = (
                Route.objects
                .filter(
                    id=route_id,
                    school=school,
                )
                .first()
            )

            if route is None:
                return CustomResponse.errorResponse(
                    description="Route not found."
                )

            # ---------------------------------------------------------
            # Assigned stops
            # ---------------------------------------------------------

            route_stops = (
                RouteStop.objects
                .select_related("stop")
                .filter(
                    route=route,
                )
                .order_by("stop_order")
            )

            if search:
                route_stops = route_stops.filter(
                    Q(stop__stop_name__icontains=search)
                    | Q(stop__stop_code__icontains=search)
                    | Q(stop__address__icontains=search)
                )

            # ---------------------------------------------------------
            # Stop response
            # ---------------------------------------------------------

            stops = []

            for route_stop in route_stops:

                stop = route_stop.stop

                stops.append({
                    "route_stop_id": str(route_stop.id),
                    "id": str(stop.id),
                    "stop_order": route_stop.stop_order,
                    "stop_name": stop.stop_name,
                    "stop_code": stop.stop_code,
                    "latitude": stop.latitude,
                    "longitude": stop.longitude,
                    "address": stop.address,
                    "stop_type": stop.stop_type,
                    "pickup_time": route_stop.pickup_time,
                    "drop_time": route_stop.drop_time,
                })

            data = {
                "route": {
                    "id": str(route.id),
                    "route_name": route.route_name,
                    "route_code": route.route_code,
                },
                "stops": stops,
            }

            application_logger.info(
                "route_stop_list_fetched",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                route_id=str(route.id),
                returned_count=len(stops),
            )

            return CustomResponse.successResponse(
                description="Route and assigned stops fetched successfully.",
                total=len(stops),
                data=data,
            )

        except Exception as e:

            application_logger.exception(
                "route_stop_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                route_id=route_id,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Failed to fetch route and assigned stops."
            )


class UpdateRouteStopAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "route.stop.update"

    def put(self, request, route_stop_id):
        try:

            school = request.school

            application_logger.info(
                "route_stop_update_requested",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                route_stop_id=str(route_stop_id),
            )

            if school is None:

                application_logger.warning(
                    "route_stop_update_failed",
                    requested_by=str(request.user.id),
                    route_stop_id=str(route_stop_id),
                    reason="school_not_found",
                )

                return CustomResponse.errorResponse(
                    description="School not found."
                )

            route_stop = RouteStop.objects.select_related(
                "route",
                "stop",
            ).filter(
                id=route_stop_id,
                route__school=school,
            ).first()

            if route_stop is None:

                application_logger.warning(
                    "route_stop_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    route_stop_id=str(route_stop_id),
                    reason="route_stop_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Route stop not found."
                )

            if "stop_id" in request.data:

                stop = Stop.objects.filter(
                    id=request.data.get("stop_id"),
                    school=school,
                ).first()

                if stop is None:

                    application_logger.warning(
                        "route_stop_update_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        route_stop_id=str(route_stop.id),
                        stop_id=request.data.get("stop_id"),
                        reason="stop_not_found",
                    )

                    return CustomResponse.errorResponse(
                        description="Stop not found."
                    )

                if RouteStop.objects.filter(
                    route=route_stop.route,
                    stop=stop,
                ).exclude(
                    id=route_stop.id,
                ).exists():

                    application_logger.warning(
                        "route_stop_update_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        route_stop_id=str(route_stop.id),
                        stop_id=str(stop.id),
                        reason="route_stop_already_exists",
                    )

                    return CustomResponse.errorResponse(
                        description="Stop is already mapped to this route."
                    )

                route_stop.stop = stop

            if "stop_order" in request.data:

                stop_order = request.data.get("stop_order")

                if RouteStop.objects.filter(
                    route=route_stop.route,
                    stop_order=stop_order,
                ).exclude(
                    id=route_stop.id,
                ).exists():

                    application_logger.warning(
                        "route_stop_update_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        route_stop_id=str(route_stop.id),
                        stop_order=stop_order,
                        reason="stop_order_already_exists",
                    )

                    return CustomResponse.errorResponse(
                        description="Stop order already exists for this route."
                    )

                route_stop.stop_order = stop_order

            if "pickup_time" in request.data:
                route_stop.pickup_time = request.data.get("pickup_time") or None

            if "drop_time" in request.data:
                route_stop.drop_time = request.data.get("drop_time") or None

            if "distance_from_previous_stop" in request.data:
                route_stop.distance_from_previous_stop = request.data.get(
                    "distance_from_previous_stop"
                )

            if "estimated_travel_time" in request.data:
                route_stop.estimated_travel_time = request.data.get(
                    "estimated_travel_time"
                )

            try:

                with transaction.atomic():

                    route_stop.save()

            except Exception as e:

                application_logger.exception(
                    "route_stop_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    route_stop_id=str(route_stop.id),
                    reason="route_stop_update_failed",
                    error=str(e),
                )

                return CustomResponse.errorResponse(
                    description=str(e),
                )

            application_logger.info(
                "route_stop_updated",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                route_stop_id=str(route_stop.id),
                route_id=str(route_stop.route.id),
                stop_id=str(route_stop.stop.id),
                stop_order=route_stop.stop_order,
            )

            return CustomResponse.successResponse(
                description="Route stop updated successfully.",
                data={
                    "id": str(route_stop.id),
                    "route_id": str(route_stop.route.id),
                    "route_name": route_stop.route.route_name,
                    "stop_id": str(route_stop.stop.id),
                    "stop_name": route_stop.stop.stop_name,
                    "stop_order": route_stop.stop_order,
                    "pickup_time": route_stop.pickup_time,
                    "drop_time": route_stop.drop_time,
                    "distance_from_previous_stop": route_stop.distance_from_previous_stop,
                    "estimated_travel_time": route_stop.estimated_travel_time,
                },
            )
        except   Exception as e:
            application_logger.exception(
                "route_stop_update_failed",
                requested_by=str(request.user.id),
                error=str(e),

            )


class CreateVehicleAssignmentAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "vehicle.assignment.create"

    def post(self, request):
        school = request.school

        branch_id = request.headers.get("X-Branch-Id")

        vehicle_id = request.data.get("vehicle_id")
        route_id = request.data.get("route_id")
        driver_id = request.data.get("driver_id")
        attendant_id = request.data.get("attendant_id")
        effective_from = request.data.get("effective_from")
        effective_to = request.data.get("effective_to")
        remarks = request.data.get("remarks")

        try:
            application_logger.info(
                "vehicle_assignment_create_requested",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                branch_id=branch_id,
                vehicle_id=vehicle_id,
                route_id=route_id,
                driver_id=driver_id,
                attendant_id=attendant_id,
                effective_from=effective_from,
                effective_to=effective_to,
            )



            if not school:
                return CustomResponse.errorResponse(
                    data={},
                    description="School is required",
                )



            required_fields = {
                "vehicle_id": vehicle_id,
                "route_id": route_id,
                "driver_id": driver_id,
                "effective_from": effective_from,
            }

            missing_fields = [
                field
                for field, value in required_fields.items()
                if not value
            ]

            if missing_fields:
                return CustomResponse.errorResponse(
                    data={},
                    description=f"Required fields missing: {', '.join(missing_fields)}",
                )



            branch = None

            if branch_id:
                branch = Branch.objects.filter(
                    id=branch_id,
                    school=school,
                ).first()

                if not branch:
                    return CustomResponse.errorResponse(
                        data={},
                        description="Invalid branch",
                    )



            vehicle = Vehicle.objects.filter(
                id=vehicle_id,
                school=school,
            ).first()

            if not vehicle:
                return CustomResponse.errorResponse(
                    data={},
                    description="Vehicle not found",
                )



            route = Route.objects.filter(
                id=route_id,
                school=school,
            ).first()

            if not route:
                return CustomResponse.errorResponse(
                    data={},
                    description="Route not found",
                )



            driver = Staff.objects.filter(
                id=driver_id,
                school=school,
                staff_type=Staff.StaffType.DRIVER,
            ).first()

            if not driver:
                return CustomResponse.errorResponse(
                    data={},
                    description="Invalid driver",
                )



            attendant = None

            if attendant_id:
                attendant = Staff.objects.filter(
                    id=attendant_id,
                    school=school,
                    staff_type=Staff.StaffType.BUS_ATTENDANT,
                ).first()

                if not attendant:
                    return CustomResponse.errorResponse(
                        data={},
                        description="Invalid bus attendant",
                    )



            from datetime import datetime

            try:
                effective_from_date = datetime.strptime(
                    effective_from,
                    "%Y-%m-%d",
                ).date()
            except (ValueError, TypeError):
                return CustomResponse.errorResponse(
                    data={},
                    description="Invalid effective_from. Use YYYY-MM-DD",
                )

            effective_to_date = None

            if effective_to:
                try:
                    effective_to_date = datetime.strptime(
                        effective_to,
                        "%Y-%m-%d",
                    ).date()
                except (ValueError, TypeError):
                    return CustomResponse.errorResponse(
                        data={},
                        description="Invalid effective_to. Use YYYY-MM-DD",
                    )

                if effective_to_date < effective_from_date:
                    return CustomResponse.errorResponse(
                        data={},
                        description="effective_to cannot be before effective_from",
                    )



            if VehicleAssignment.objects.filter(
                vehicle=vehicle,
                effective_from=effective_from_date,
            ).exists():
                return CustomResponse.errorResponse(
                    data={},
                    description="Vehicle assignment already exists for this effective date",
                )



            assignment = VehicleAssignment.objects.create(
                school=school,
                branch=branch,
                vehicle=vehicle,
                route=route,
                driver=driver,
                attendant=attendant,
                effective_from=effective_from_date,
                effective_to=effective_to_date,
                status=VehicleAssignment.Status.ACTIVE,
                remarks=remarks,
            )

            application_logger.info(
                "vehicle_assignment_created",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                assignment_id=str(assignment.id),
                branch_id=str(branch.id) if branch else None,
                vehicle_id=str(vehicle.id),
                route_id=str(route.id),
                driver_id=str(driver.id),
                attendant_id=str(attendant.id) if attendant else None,
            )

            return CustomResponse.successResponse(
                data={
                    "id": str(assignment.id),
                    "vehicle": {
                        "id": str(vehicle.id),
                        "vehicle_number": vehicle.vehicle_number,
                    },
                    "route": {
                        "id": str(route.id),
                        "route_name": route.route_name,
                    },
                    "driver": {
                        "id": str(driver.id),
                        "employee_id": driver.employee_id,
                        "name": driver.name,
                    },
                    "attendant": (
                        {
                            "id": str(attendant.id),
                            "employee_id": attendant.employee_id,
                            "name": attendant.name,
                        }
                        if attendant
                        else None
                    ),
                    "branch": (
                        {
                            "id": str(branch.id),
                            "name": branch.name,
                        }
                        if branch
                        else None
                    ),
                    "effective_from": str(
                        assignment.effective_from
                    ),
                    "effective_to": (
                        str(assignment.effective_to)
                        if assignment.effective_to
                        else None
                    ),
                    "status": assignment.status,
                    "remarks": assignment.remarks,
                },
                description="Vehicle assignment created successfully",
            )

        except Exception as exc:
            application_logger.exception(
                "vehicle_assignment_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                branch_id=branch_id,
                vehicle_id=vehicle_id,
                route_id=route_id,
                driver_id=driver_id,
                attendant_id=attendant_id,
                effective_from=effective_from,
                effective_to=effective_to,
                error=str(exc),
            )

            return CustomResponse.errorResponse(
                data={},
                description="Internal server error.",
            )

class VehicleAssignmentListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "vehicle.assignment.view"

    def get(self, request):

        school = request.school

        branch_id = request.headers.get("X-Branch-Id")
        vehicle_id = request.GET.get("vehicle_id")
        route_id = request.GET.get("route_id")
        driver_id = request.GET.get("driver_id")
        status = request.GET.get("status")
        search = request.GET.get("search", "").strip()

        application_logger.info(
            "vehicle_assignment_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            branch_id=branch_id,
            vehicle_id=vehicle_id,
            route_id=route_id,
            driver_id=driver_id,
            status=status,
            search=search,
        )

        if school is None:

            application_logger.warning(
                "vehicle_assignment_list_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        try:

            assignments = VehicleAssignment.objects.select_related(
                "branch",
                "vehicle",
                "route",
                "driver",
                "attendant",
            ).filter(
                school=school,
            )

            if branch_id:

                assignments = assignments.filter(
                    branch_id=branch_id,
                )

            if vehicle_id:

                assignments = assignments.filter(
                    vehicle_id=vehicle_id,
                )

            if route_id:

                assignments = assignments.filter(
                    route_id=route_id,
                )

            if driver_id:

                assignments = assignments.filter(
                    driver_id=driver_id,
                )

            if status:

                assignments = assignments.filter(
                    status=status,
                )

            if search:

                assignments = assignments.filter(
                    Q(vehicle__vehicle_number__icontains=search)
                    | Q(route__route_name__icontains=search)
                    | Q(route__route_code__icontains=search)
                    | Q(driver__name__icontains=search)
                    | Q(attendant__name__icontains=search)
                )

            assignments = assignments.order_by(
                "-effective_from",
            )

            data = []

            for assignment in assignments:

                data.append({
                    "id": str(assignment.id),

                    "branch": (
                        {
                            "id": str(assignment.branch.id),
                            "name": assignment.branch.name,
                        }
                        if assignment.branch
                        else None
                    ),

                    "vehicle": {
                        "id": str(assignment.vehicle.id),
                        "vehicle_number": assignment.vehicle.vehicle_number,
                        "registration_number": assignment.vehicle.registration_number,
                    },

                    "route": {
                        "id": str(assignment.route.id),
                        "route_name": assignment.route.route_name,
                        "route_code": assignment.route.route_code,
                    },

                    "driver": {
                        "id": str(assignment.driver.id),
                        "employee_id": assignment.driver.employee_id,
                        "name": assignment.driver.name,
                        "mobile": assignment.driver.mobile,
                    },

                    "attendant": (
                        {
                            "id": str(assignment.attendant.id),
                            "employee_id": assignment.attendant.employee_id,
                            "name": assignment.attendant.name,
                            "mobile": assignment.attendant.mobile,
                        }
                        if assignment.attendant
                        else None
                    ),

                    "effective_from": assignment.effective_from,
                    "effective_to": assignment.effective_to,
                    "status": assignment.status,
                    "status_display": assignment.get_status_display(),
                    "remarks": assignment.remarks,
                    "created_at": assignment.created_at,
                    "updated_at": assignment.updated_at,
                })

        except Exception as e:

            application_logger.exception(
                "vehicle_assignment_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                reason="vehicle_assignment_fetch_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "vehicle_assignment_list_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            returned_count=len(data),
        )

        return CustomResponse.successResponse(
            description="Vehicle assignments fetched successfully.",
            total=len(data),
            data=data,
        )


class UpdateVehicleAssignmentAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "vehicle.assignment.update"

    def put(self, request, assignment_id):

        school = request.school

        application_logger.info(
            "vehicle_assignment_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            assignment_id=str(assignment_id),
        )

        if school is None:

            application_logger.warning(
                "vehicle_assignment_update_failed",
                requested_by=str(request.user.id),
                assignment_id=str(assignment_id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        assignment = VehicleAssignment.objects.select_related(
            "vehicle",
            "route",
            "driver",
            "attendant",
            "branch",
        ).filter(
            id=assignment_id,
            school=school,
        ).first()

        if assignment is None:

            application_logger.warning(
                "vehicle_assignment_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                assignment_id=str(assignment_id),
                reason="assignment_not_found",
            )

            return CustomResponse.errorResponse(
                description="Vehicle assignment not found."
            )

        branch = assignment.branch

        if "branch_id" in request.data:

            branch_id = request.data.get("branch_id")

            if branch_id:

                branch = Branch.objects.filter(
                    id=branch_id,
                    school=school,
                ).first()

                if branch is None:

                    application_logger.warning(
                        "vehicle_assignment_update_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        assignment_id=str(assignment.id),
                        branch_id=branch_id,
                        reason="branch_not_found",
                    )

                    return CustomResponse.errorResponse(
                        description="Branch not found."
                    )

            else:

                branch = None

        vehicle = assignment.vehicle

        if "vehicle_id" in request.data:

            vehicle = Vehicle.objects.filter(
                id=request.data.get("vehicle_id"),
                school=school,
            ).first()

            if vehicle is None:

                application_logger.warning(
                    "vehicle_assignment_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    assignment_id=str(assignment.id),
                    reason="vehicle_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Vehicle not found."
                )

        route = assignment.route

        if "route_id" in request.data:

            route = Route.objects.filter(
                id=request.data.get("route_id"),
                school=school,
            ).first()

            if route is None:

                application_logger.warning(
                    "vehicle_assignment_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    assignment_id=str(assignment.id),
                    reason="route_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Route not found."
                )

        driver = assignment.driver

        if "driver_id" in request.data:

            driver = Staff.objects.filter(
                id=request.data.get("driver_id"),
                school=school,
                staff_type=Staff.StaffType.DRIVER,
            ).first()

            if driver is None:

                application_logger.warning(
                    "vehicle_assignment_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    assignment_id=str(assignment.id),
                    reason="driver_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Driver not found."
                )

        attendant = assignment.attendant

        if "attendant_id" in request.data:

            attendant_id = request.data.get("attendant_id")

            if attendant_id:

                attendant = Staff.objects.filter(
                    id=attendant_id,
                    school=school,
                    staff_type=Staff.StaffType.BUS_ATTENDANT,
                ).first()

                if attendant is None:

                    application_logger.warning(
                        "vehicle_assignment_update_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        assignment_id=str(assignment.id),
                        reason="attendant_not_found",
                    )

                    return CustomResponse.errorResponse(
                        description="Bus attendant not found."
                    )

            else:

                attendant = None

        effective_from = request.data.get(
            "effective_from",
            assignment.effective_from,
        )

        if VehicleAssignment.objects.filter(
            vehicle=vehicle,
            effective_from=effective_from,
        ).exclude(
            id=assignment.id,
        ).exists():

            application_logger.warning(
                "vehicle_assignment_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                assignment_id=str(assignment.id),
                reason="assignment_already_exists",
            )

            return CustomResponse.errorResponse(
                description="Vehicle assignment already exists for the selected effective date."
            )

        effective_to = request.data.get(
            "effective_to",
            assignment.effective_to,
        )

        if effective_to and effective_to < effective_from:

            application_logger.warning(
                "vehicle_assignment_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                assignment_id=str(assignment.id),
                reason="invalid_date_range",
            )

            return CustomResponse.errorResponse(
                description="Effective To should be greater than or equal to Effective From."
            )

        assignment.branch = branch
        assignment.vehicle = vehicle
        assignment.route = route
        assignment.driver = driver
        assignment.attendant = attendant

        if "effective_from" in request.data:
            assignment.effective_from = effective_from

        if "effective_to" in request.data:
            assignment.effective_to = request.data.get("effective_to") or None

        if "status" in request.data:
            assignment.status = request.data.get("status")

        if "remarks" in request.data:
            assignment.remarks = request.data.get("remarks")

        try:

            with transaction.atomic():

                assignment.save()

        except Exception as e:

            application_logger.exception(
                "vehicle_assignment_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                assignment_id=str(assignment.id),
                reason="vehicle_assignment_update_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "vehicle_assignment_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            assignment_id=str(assignment.id),
        )

        return CustomResponse.successResponse(
            description="Vehicle assignment updated successfully.",
            data={
                "id": str(assignment.id),
                "vehicle": assignment.vehicle.vehicle_number,
                "route": assignment.route.route_name,
                "driver": assignment.driver.name,
                "attendant": (
                    assignment.attendant.name
                    if assignment.attendant
                    else None
                ),
                "effective_from": assignment.effective_from,
                "effective_to": assignment.effective_to,
                "status": assignment.status,
                "remarks": assignment.remarks,
            },
        )

class CreateStopAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "stop.create"

    def post(self, request):

        school = request.school
        branch = None

        application_logger.info(
            "stop_create_started",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        branch_id = request.data.get("branch_id")

        if branch_id:

            branch = Branch.objects.filter(
                id=branch_id,
                school=school,
            ).first()

            if branch is None:

                application_logger.warning(
                    "stop_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    branch_id=branch_id,
                    reason="branch_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Branch not found."
                )
        stop_type = request.data.get(
            "stop_type",
            Stop.StopType.REGULAR,
        )

        if stop_type not in Stop.StopType.values:
            return CustomResponse.errorResponse(
                description="Invalid stop type."
            )

        try:

            stop = Stop.objects.create(
                school=school,
                branch=branch,
                stop_name=request.data.get("stop_name"),
                stop_code=request.data.get("stop_code"),
                address=request.data.get("address"),
                landmark=request.data.get("landmark"),
                latitude=request.data.get("latitude"),
                longitude=request.data.get("longitude"),
                pickup_time=request.data.get("pickup_time"),
                drop_time=request.data.get("drop_time"),
                stop_type = stop_type,
                # radius=request.data.get(
                #     "radius",
                #     100,
                # ),
                status=request.data.get(
                    "status",
                    Stop.Status.ACTIVE,
                ),
            )

        except Exception as e:

            application_logger.exception(
                "stop_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "stop_created",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            stop_id=str(stop.id),
        )

        return CustomResponse.successResponse(
            description="Stop created successfully.",
            data={
                "id": str(stop.id),
            },
        )

class StopListAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "stop.view"

    def get(self, request):

        school = request.school

        branch_id = request.headers.get("X-Branch-Id")
        search = request.query_params.get("search")

        application_logger.info(
            "stop_list_started",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            branch_id=branch_id,
            search=search,
        )

        queryset = Stop.objects.select_related(
            "branch",
        ).filter(
            school=school,
        )

        if branch_id:

            queryset = queryset.filter(
                branch_id=branch_id,
            )

        if search:

            queryset = queryset.filter(
                Q(stop_name__icontains=search)
                | Q(stop_code__icontains=search)
                | Q(address__icontains=search)
                | Q(landmark__icontains=search)
            )

        queryset = queryset.order_by(
            "stop_name",
        )

        data = []

        for stop in queryset:

            data.append({
                "id": str(stop.id),
                "branch": {
                    "id": str(stop.branch.id),
                    "name": stop.branch.name,
                } if stop.branch else None,
                "stop_name": stop.stop_name,
                "stop_code": stop.stop_code,
                "address": stop.address,
                "landmark": stop.landmark,
                "latitude": stop.latitude,
                "longitude": stop.longitude,
                "pickup_time": stop.pickup_time,
                "drop_time": stop.drop_time,
                # "radius": stop.radius,
                "status": stop.status,
                "stop_type": stop.stop_type,
            })

        application_logger.info(
            "stop_list_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            total_count=len(data),
        )

        return CustomResponse.successResponse(
            description="Stops fetched successfully.",
            total=len(data),
            data=data,
        )

class UpdateStopAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "stop.update"

    def put(self, request, stop_id):

        school = request.school

        application_logger.info(
            "stop_update_started",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            stop_id=str(stop_id),
        )

        stop = Stop.objects.filter(
            id=stop_id,
            school=school,
        ).first()

        if stop is None:

            application_logger.warning(
                "stop_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                stop_id=str(stop_id),
                reason="stop_not_found",
            )

            return CustomResponse.errorResponse(
                description="Stop not found."
            )

        branch = stop.branch

        branch_id = request.data.get("branch_id")

        if branch_id:

            branch = Branch.objects.filter(
                id=branch_id,
                school=school,
            ).first()

            if branch is None:

                application_logger.warning(
                    "stop_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    branch_id=branch_id,
                    stop_id=str(stop.id),
                    reason="branch_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Branch not found."
                )

        elif "branch_id" in request.data:

            # Allow removing branch
            branch = None



        try:

            stop.branch = branch
            stop.stop_name = request.data.get(
                "stop_name",
                stop.stop_name,
            )
            stop.stop_code = request.data.get(
                "stop_code",
                stop.stop_code,
            )
            stop.address = request.data.get(
                "address",
                stop.address,
            )
            stop.landmark = request.data.get(
                "landmark",
                stop.landmark,
            )
            stop.latitude = request.data.get(
                "latitude",
                stop.latitude,
            )
            stop.longitude = request.data.get(
                "longitude",
                stop.longitude,
            )
            stop.pickup_time = request.data.get(
                "pickup_time",
                stop.pickup_time,
            )
            stop.drop_time = request.data.get(
                "drop_time",
                stop.drop_time,
            )
            # stop.radius = request.data.get(
            #     "radius",
            #     stop.radius,
            # )
            stop.status = request.data.get(
                "status",
                stop.status,
            )

            stop_type = request.data.get("stop_type")

            if stop_type is not None:
                if stop_type not in Stop.StopType.values:
                    return CustomResponse.errorResponse(
                        description="Invalid stop type."
                    )

                stop.stop_type = stop_type

            stop.save()

        except Exception as e:

            application_logger.exception(
                "stop_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                stop_id=str(stop.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "stop_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            stop_id=str(stop.id),
        )

        return CustomResponse.successResponse(
            description="Stop updated successfully.",
        )



# class CreateStudentTransportAPIView(APIView):
#
#     permission_classes = [IsAuthenticated, HasPermission]
#     required_permission = "student.transport.create"
#
#     def post(self, request):
#
#         school = request.school
#
#         academic_year_id = request.data.get("academic_year_id")
#         branch_id = request.data.get("branch_id")
#         student_id = request.data.get("student_id")
#         vehicle_assignment_id = request.data.get("vehicle_assignment_id")
#         pickup_stop_id = request.data.get("pickup_stop_id")
#         drop_stop_id = request.data.get("drop_stop_id")
#         trip_type = request.data.get("trip_type")
#
#         application_logger.info(
#             "student_transport_create_requested",
#             requested_by=str(request.user.id),
#             school_id=str(school.id) if school else None,
#             student_id=student_id,
#             vehicle_assignment_id=vehicle_assignment_id,
#         )
#
#         if school is None:
#
#             application_logger.warning(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 reason="school_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="School not found."
#             )
#
#         required_fields = [
#             "academic_year_id",
#             "student_id",
#             "vehicle_assignment_id",
#         ]
#
#         for field in required_fields:
#
#             if request.data.get(field) in [None, ""]:
#
#                 application_logger.warning(
#                     "student_transport_create_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     field=field,
#                     reason="required_field_missing",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description=f"{field} is required."
#                 )
#
#         academic_year = AcademicYear.objects.filter(
#             id=academic_year_id,
#             school=school,
#         ).first()
#
#         if academic_year is None:
#
#             application_logger.warning(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 academic_year_id=academic_year_id,
#                 reason="academic_year_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="Academic year not found."
#             )
#
#         branch = None
#
#         if branch_id:
#
#             branch = Branch.objects.filter(
#                 id=branch_id,
#                 school=school,
#             ).first()
#
#             if branch is None:
#
#                 application_logger.warning(
#                     "student_transport_create_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     branch_id=branch_id,
#                     reason="branch_not_found",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Branch not found."
#                 )
#
#         student = Student.objects.filter(
#             id=student_id,
#             school=school,
#         ).first()
#
#         if student is None:
#
#             application_logger.warning(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 student_id=student_id,
#                 reason="student_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="Student not found."
#             )
#
#         vehicle_assignment = VehicleAssignment.objects.select_related(
#             "route",
#         ).filter(
#             id=vehicle_assignment_id,
#             school=school,
#         ).first()
#
#         if vehicle_assignment is None:
#
#             application_logger.warning(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 vehicle_assignment_id=vehicle_assignment_id,
#                 reason="vehicle_assignment_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="Vehicle assignment not found."
#             )
#
#         pickup_stop = None
#
#         if pickup_stop_id:
#
#             pickup_stop = Stop.objects.filter(
#                 id=pickup_stop_id,
#                 school=school,
#             ).first()
#
#             if pickup_stop is None:
#
#                 application_logger.warning(
#                     "student_transport_create_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     pickup_stop_id=pickup_stop_id,
#                     reason="pickup_stop_not_found",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Pickup stop not found."
#                 )
#
#             if not RouteStop.objects.filter(
#                 route=vehicle_assignment.route,
#                 stop=pickup_stop,
#             ).exists():
#
#                 application_logger.warning(
#                     "student_transport_create_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     pickup_stop_id=pickup_stop_id,
#                     reason="pickup_stop_not_in_route",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Pickup stop is not mapped to the selected route."
#                 )
#
#         drop_stop = None
#
#         if drop_stop_id:
#
#             drop_stop = Stop.objects.filter(
#                 id=drop_stop_id,
#                 school=school,
#             ).first()
#
#             if drop_stop is None:
#
#                 application_logger.warning(
#                     "student_transport_create_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     drop_stop_id=drop_stop_id,
#                     reason="drop_stop_not_found",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Drop stop not found."
#                 )
#
#             if not RouteStop.objects.filter(
#                 route=vehicle_assignment.route,
#                 stop=drop_stop,
#             ).exists():
#
#                 application_logger.warning(
#                     "student_transport_create_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     drop_stop_id=drop_stop_id,
#                     reason="drop_stop_not_in_route",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Drop stop is not mapped to the selected route."
#                 )
#
#         if trip_type:
#
#             if trip_type not in StudentTransport.TripType.values:
#
#                 application_logger.warning(
#                     "student_transport_create_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     trip_type=trip_type,
#                     reason="invalid_trip_type",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Invalid trip type."
#                 )
#
#         if StudentTransport.objects.filter(
#             academic_year=academic_year,
#             student=student,
#         ).exists():
#
#             application_logger.warning(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 student_id=str(student.id),
#                 academic_year_id=str(academic_year.id),
#                 reason="student_transport_already_exists",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="Transport is already assigned to this student."
#             )
#         try:
#
#             with transaction.atomic():
#
#                 student_transport = StudentTransport.objects.create(
#                     school=school,
#                     branch=branch,
#                     academic_year=academic_year,
#                     student=student,
#                     vehicle_assignment=vehicle_assignment,
#                     pickup_stop=pickup_stop,
#                     drop_stop=drop_stop,
#                     trip_type=request.data.get(
#                         "trip_type",
#                         StudentTransport.TripType.BOTH,
#                     ),
#                     status=request.data.get(
#                         "status",
#                         StudentTransport.Status.ACTIVE,
#                     ),
#                     remarks=request.data.get("remarks"),
#                 )
#
#         except Exception as e:
#
#             application_logger.exception(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 student_id=str(student.id),
#                 vehicle_assignment_id=str(vehicle_assignment.id),
#                 reason="student_transport_creation_failed",
#                 error=str(e),
#             )
#
#             return CustomResponse.errorResponse(
#                 description=str(e),
#             )
#
#         application_logger.info(
#             "student_transport_created",
#             requested_by=str(request.user.id),
#             school_id=str(school.id),
#             student_transport_id=str(student_transport.id),
#             student_id=str(student.id),
#             vehicle_assignment_id=str(vehicle_assignment.id),
#         )
#
#         return CustomResponse.successResponse(
#             description="Student transport assigned successfully.",
#             data={
#                 "id": str(student_transport.id),
#                 "student": {
#                     "id": str(student.id),
#                     "name": student.name,
#                 },
#                 "vehicle": {
#                     "id": str(vehicle_assignment.vehicle.id),
#                     "vehicle_number": vehicle_assignment.vehicle.vehicle_number,
#                 },
#                 "route": {
#                     "id": str(vehicle_assignment.route.id),
#                     "route_name": vehicle_assignment.route.route_name,
#                 },
#                 "driver": {
#                     "id": str(vehicle_assignment.driver.id),
#                     "name": vehicle_assignment.driver.name,
#                 },
#                 "pickup_stop": (
#                     {
#                         "id": str(pickup_stop.id),
#                         "stop_name": pickup_stop.stop_name,
#                     }
#                     if pickup_stop
#                     else None
#                 ),
#                 "drop_stop": (
#                     {
#                         "id": str(drop_stop.id),
#                         "stop_name": drop_stop.stop_name,
#                     }
#                     if drop_stop
#                     else None
#                 ),
#                 "trip_type": student_transport.trip_type,
#                 "status": student_transport.status,
#                 "remarks": student_transport.remarks,
#             },
#         )



# class CreateStudentTransportAPIView(APIView):
#
#     permission_classes = [IsAuthenticated, HasPermission]
#     required_permission = "student.transport.create"
#
#     def post(self, request):
#
#         school = request.school
#
#         academic_year_id = request.data.get("academic_year_id")
#         branch_id = request.data.get("branch_id")
#         student_id = request.data.get("student_id")
#         route_id = request.data.get("route_id")
#         pickup_stop_id = request.data.get("pickup_stop_id")
#         drop_stop_id = request.data.get("drop_stop_id")
#         trip_type = request.data.get("trip_type")
#         transport_fee_rule_id = request.data.get("transport_fee_rule_id")
#
#         application_logger.info(
#             "student_transport_create_requested",
#             requested_by=str(request.user.id),
#             school_id=str(school.id) if school else None,
#             student_id=student_id,
#             route_id=route_id,
#             transport_fee_rule_id=transport_fee_rule_id,
#         )
#
#         # =========================================================
#         # SCHOOL VALIDATION
#         # =========================================================
#
#         if school is None:
#
#             application_logger.warning(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 reason="school_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="School not found."
#             )
#
#         # =========================================================
#         # REQUIRED FIELDS
#         # =========================================================
#
#         required_fields = [
#             "academic_year_id",
#             "student_id",
#             "route_id",
#             "transport_fee_rule_id"
#         ]
#
#         for field in required_fields:
#
#             if request.data.get(field) in [None, ""]:
#
#                 application_logger.warning(
#                     "student_transport_create_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     field=field,
#                     reason="required_field_missing",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description=f"{field} is required."
#                 )
#
#         # =========================================================
#         # ACADEMIC YEAR
#         # =========================================================
#
#         academic_year = AcademicYear.objects.filter(
#             id=academic_year_id,
#             school=school,
#         ).first()
#
#         if academic_year is None:
#
#             return CustomResponse.errorResponse(
#                 description="Academic year not found."
#             )
#
#         # =========================================================
#         # BRANCH
#         # =========================================================
#
#         branch = None
#
#         if branch_id:
#
#             branch = Branch.objects.filter(
#                 id=branch_id,
#                 school=school,
#             ).first()
#
#             if branch is None:
#
#                 return CustomResponse.errorResponse(
#                     description="Branch not found."
#                 )
#
#         # =========================================================
#         # STUDENT
#         # =========================================================
#
#         student = Student.objects.filter(
#             id=student_id,
#             school=school,
#         ).first()
#
#         if student is None:
#
#             return CustomResponse.errorResponse(
#                 description="Student not found."
#             )
#
#         # =========================================================
#         # ROUTE
#         # =========================================================
#
#         route = (
#             Route.objects
#             .filter(
#                 id=route_id,
#                 school=school,
#             )
#             .first()
#         )
#
#         if route is None:
#
#             application_logger.warning(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 route_id=route_id,
#                 reason="route_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="Route not found."
#             )
#
#         # =========================================================
#         # TRANSPORT FEE RULE
#         # =========================================================
#
#         transport_fee_rule = (
#             TransportFeeRule.objects
#             .select_related(
#                 "fee_type",
#                 "route",
#                 "stop",
#                 "academic_year",
#             )
#             .filter(
#                 id=transport_fee_rule_id,
#                 school=school,
#                 academic_year=academic_year,
#                 route=route,
#                 is_active=True,
#             )
#             .first()
#         )
#
#         if transport_fee_rule is None:
#
#             application_logger.warning(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 student_id=str(student.id),
#                 route_id=str(route.id),
#                 transport_fee_rule_id=transport_fee_rule_id,
#                 reason="transport_fee_rule_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description=(
#                     "Transport fee rule not found for the selected "
#                     "academic year and route."
#                 )
#             )
#
#         # =========================================================
#         # FEE TYPE VALIDATION
#         # =========================================================
#
#         if not transport_fee_rule.fee_type.is_transport:
#
#             return CustomResponse.errorResponse(
#                 description=(
#                     "The selected transport fee rule is not linked "
#                     "to a transport fee type."
#                 )
#             )
#
#
#         # =========================================================
#         # FIND VEHICLE ASSIGNMENT FOR ROUTE
#         # =========================================================
#
#         vehicle_assignment = (
#             VehicleAssignment.objects
#             .select_related(
#                 "vehicle",
#                 "driver",
#                 "route",
#             )
#             .filter(
#                 route=route,
#                 school=school,
#                 status=VehicleAssignment.Status.ACTIVE,
#             )
#             .first()
#         )
#
#         if vehicle_assignment is None:
#
#             application_logger.warning(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 route_id=route_id,
#                 reason="active_vehicle_assignment_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description=(
#                     "No active vehicle assignment found for the selected route."
#                 )
#             )
#
#         # =========================================================
#         # PICKUP STOP
#         # =========================================================
#
#         pickup_stop = None
#
#         if pickup_stop_id:
#
#             pickup_stop = Stop.objects.filter(
#                 id=pickup_stop_id,
#                 school=school,
#             ).first()
#
#             if pickup_stop is None:
#
#                 return CustomResponse.errorResponse(
#                     description="Pickup stop not found."
#                 )
#
#             if not RouteStop.objects.filter(
#                 route=route,
#                 stop=pickup_stop,
#             ).exists():
#
#                 return CustomResponse.errorResponse(
#                     description=(
#                         "Pickup stop is not mapped to the selected route."
#                     )
#                 )
#
#         # =========================================================
#         # DROP STOP
#         # =========================================================
#
#         drop_stop = None
#
#         if drop_stop_id:
#
#             drop_stop = Stop.objects.filter(
#                 id=drop_stop_id,
#                 school=school,
#             ).first()
#
#             if drop_stop is None:
#
#                 return CustomResponse.errorResponse(
#                     description="Drop stop not found."
#                 )
#
#             if not RouteStop.objects.filter(
#                 route=route,
#                 stop=drop_stop,
#             ).exists():
#
#                 return CustomResponse.errorResponse(
#                     description=(
#                         "Drop stop is not mapped to the selected route."
#                     )
#                 )
#
#         # =========================================================
#         # TRIP TYPE
#         # =========================================================
#
#         if trip_type:
#
#             if trip_type not in StudentTransport.TripType.values:
#
#                 return CustomResponse.errorResponse(
#                     description="Invalid trip type."
#                 )
#
#         # =========================================================
#         # EXISTING STUDENT TRANSPORT
#         # =========================================================
#
#         # if StudentTransport.objects.filter(
#         #     academic_year=academic_year,
#         #     student=student,
#         # ).exists():
#         #
#         #     application_logger.warning(
#         #         "student_transport_create_failed",
#         #         requested_by=str(request.user.id),
#         #         school_id=str(school.id),
#         #         student_id=str(student.id),
#         #         academic_year_id=str(academic_year.id),
#         #         reason="student_transport_already_exists",
#         #     )
#         #
#         #     return CustomResponse.errorResponse(
#         #         description=(
#         #             "Transport is already assigned to this student."
#         #         )
#         #     )
#
#         # =========================================================
#         # CREATE
#         # =========================================================
#
#         try:
#
#             with transaction.atomic():
#
#                 student_transport = StudentTransport.objects.create(
#                     school=school,
#                     branch=branch,
#                     academic_year=academic_year,
#                     student=student,
#                     vehicle_assignment=vehicle_assignment,
#                     pickup_stop=pickup_stop,
#                     drop_stop=drop_stop,
#                     trip_type=request.data.get(
#                         "trip_type",
#                         StudentTransport.TripType.BOTH,
#                     ),
#                     transport_fee_rule=transport_fee_rule,
#
#                     status=request.data.get(
#                         "status",
#                         StudentTransport.Status.ACTIVE,
#                     ),
#                     remarks=request.data.get("remarks"),
#                 )
#
#         except Exception as e:
#
#             application_logger.exception(
#                 "student_transport_create_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 student_id=str(student.id),
#                 route_id=str(route.id),
#                 transport_fee_rule_id=str(transport_fee_rule.id),
#
#                 reason="student_transport_creation_failed",
#                 error=str(e),
#             )
#
#             return CustomResponse.errorResponse(
#                 description=str(e),
#             )
#
#         # =========================================================
#         # SUCCESS LOG
#         # =========================================================
#
#         application_logger.info(
#             "student_transport_created",
#             requested_by=str(request.user.id),
#             school_id=str(school.id),
#             student_transport_id=str(student_transport.id),
#             student_id=str(student.id),
#             route_id=str(route.id),
#             transport_fee_rule_id=str(transport_fee_rule.id),
#             vehicle_assignment_id=str(vehicle_assignment.id),
#         )
#
#         # =========================================================
#         # RESPONSE
#         # =========================================================
#
#         return CustomResponse.successResponse(
#             description="Student transport assigned successfully.",
#             data={
#                 "id": str(student_transport.id),
#
#                 "student": {
#                     "id": str(student.id),
#                     "name": student.name,
#                 },
#
#                 "vehicle": {
#                     "id": str(vehicle_assignment.vehicle.id),
#                     "vehicle_number": (
#                         vehicle_assignment.vehicle.vehicle_number
#                     ),
#                 },
#
#                 "route": {
#                     "id": str(route.id),
#                     "route_name": route.route_name,
#                 },
#
#                 "driver": {
#                     "id": str(vehicle_assignment.driver.id),
#                     "name": vehicle_assignment.driver.name,
#                 },
#
#                 "pickup_stop": (
#                     {
#                         "id": str(pickup_stop.id),
#                         "stop_name": pickup_stop.stop_name,
#                     }
#                     if pickup_stop
#                     else None
#                 ),
#
#                 "drop_stop": (
#                     {
#                         "id": str(drop_stop.id),
#                         "stop_name": drop_stop.stop_name,
#                     }
#                     if drop_stop
#                     else None
#                 ),
#
#                 "trip_type": student_transport.trip_type,
#                 "status": student_transport.status,
#                 "transport_fee_rule": {
#                     "id": str(transport_fee_rule.id),
#                     "name": transport_fee_rule.name,
#
#                     "fee_type": {
#                         "id": str(transport_fee_rule.fee_type.id),
#                         "name": transport_fee_rule.fee_type.name,
#                     },
#
#                     "billing_model": (
#                         transport_fee_rule.billing_model
#                     ),
#
#                     "billing_model_label": (
#                         transport_fee_rule.get_billing_model_display()
#                     ),
#
#                     "amount": str(transport_fee_rule.amount),
#                 },
#                 "remarks": student_transport.remarks,
#             },
#         )
#


class CreateStudentTransportAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student.transport.create"

    def post(self, request):
        school = request.school

        academic_year_id = request.data.get("academic_year_id")
        branch_id = request.data.get("branch_id")
        student_id = request.data.get("student_id")
        route_id = request.data.get("route_id")
        pickup_stop_id = request.data.get("pickup_stop_id")
        drop_stop_id = request.data.get("drop_stop_id")
        trip_type = request.data.get("trip_type")
        transport_fee_rule_id = request.data.get("transport_fee_rule_id")

        application_logger.info(
            "student_transport_create_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            student_id=student_id,
            route_id=route_id,
            transport_fee_rule_id=transport_fee_rule_id,
        )

        # =========================================================
        # SCHOOL VALIDATION
        # =========================================================

        if school is None:
            application_logger.warning(
                "student_transport_create_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        # =========================================================
        # REQUIRED FIELDS
        # =========================================================

        required_fields = [
            "academic_year_id",
            "student_id",
            "route_id",
            "transport_fee_rule_id",
        ]

        for field in required_fields:
            if request.data.get(field) in [None, ""]:
                application_logger.warning(
                    "student_transport_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    field=field,
                    reason="required_field_missing",
                )

                return CustomResponse.errorResponse(
                    description=f"{field} is required."
                )

        try:
            # =====================================================
            # ACADEMIC YEAR
            # =====================================================

            academic_year = AcademicYear.objects.filter(
                id=academic_year_id,
                school=school,
            ).first()

            if academic_year is None:
                return CustomResponse.errorResponse(
                    description="Academic year not found."
                )

            # =====================================================
            # BRANCH
            # =====================================================

            branch = None

            if branch_id:
                branch = Branch.objects.filter(
                    id=branch_id,
                    school=school,
                ).first()

                if branch is None:
                    return CustomResponse.errorResponse(
                        description="Branch not found."
                    )

            # =====================================================
            # STUDENT
            # =====================================================

            student = Student.objects.filter(
                id=student_id,
                school=school,
            ).first()

            if student is None:
                return CustomResponse.errorResponse(
                    description="Student not found."
                )

            # =====================================================
            # ROUTE
            # =====================================================

            route = (
                Route.objects
                .filter(
                    id=route_id,
                    school=school,
                )
                .first()
            )

            if route is None:
                application_logger.warning(
                    "student_transport_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    route_id=route_id,
                    reason="route_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Route not found."
                )

            # =====================================================
            # TRANSPORT FEE RULE
            # =====================================================

            transport_fee_rule = (
                TransportFeeRule.objects
                .select_related(
                    "fee_type",
                    "route",
                    "stop",
                    "academic_year",
                )
                .filter(
                    id=transport_fee_rule_id,
                    school=school,
                    academic_year=academic_year,
                    route=route,
                    is_active=True,
                )
                .first()
            )

            if transport_fee_rule is None:
                application_logger.warning(
                    "student_transport_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    student_id=str(student.id),
                    route_id=str(route.id),
                    transport_fee_rule_id=transport_fee_rule_id,
                    reason="transport_fee_rule_not_found",
                )

                return CustomResponse.errorResponse(
                    description=(
                        "Transport fee rule not found for the selected "
                        "academic year and route."
                    )
                )

            # =====================================================
            # FEE TYPE VALIDATION
            # =====================================================

            if not transport_fee_rule.fee_type.is_transport:
                return CustomResponse.errorResponse(
                    description=(
                        "The selected transport fee rule is not linked "
                        "to a transport fee type."
                    )
                )

            # =====================================================
            # FIND ACTIVE VEHICLE ASSIGNMENT
            # =====================================================

            vehicle_assignment = (
                VehicleAssignment.objects
                .select_related(
                    "vehicle",
                    "driver",
                    "route",
                )
                .filter(
                    route=route,
                    school=school,
                    status=VehicleAssignment.Status.ACTIVE,
                )
                .first()
            )

            if vehicle_assignment is None:
                application_logger.warning(
                    "student_transport_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    route_id=str(route.id),
                    reason="active_vehicle_assignment_not_found",
                )

                return CustomResponse.errorResponse(
                    description=(
                        "No active vehicle assignment found "
                        "for the selected route."
                    )
                )

            # =====================================================
            # PICKUP STOP
            # =====================================================

            pickup_stop = None

            if pickup_stop_id:
                pickup_stop = Stop.objects.filter(
                    id=pickup_stop_id,
                    school=school,
                ).first()

                if pickup_stop is None:
                    return CustomResponse.errorResponse(
                        description="Pickup stop not found."
                    )

                if not RouteStop.objects.filter(
                    route=route,
                    stop=pickup_stop,
                ).exists():
                    return CustomResponse.errorResponse(
                        description=(
                            "Pickup stop is not mapped to the selected route."
                        )
                    )

            # =====================================================
            # DROP STOP
            # =====================================================

            drop_stop = None

            if drop_stop_id:
                drop_stop = Stop.objects.filter(
                    id=drop_stop_id,
                    school=school,
                ).first()

                if drop_stop is None:
                    return CustomResponse.errorResponse(
                        description="Drop stop not found."
                    )

                if not RouteStop.objects.filter(
                    route=route,
                    stop=drop_stop,
                ).exists():
                    return CustomResponse.errorResponse(
                        description=(
                            "Drop stop is not mapped to the selected route."
                        )
                    )

            # =====================================================
            # TRANSPORT FEE RULE STOP VALIDATION
            # =====================================================

            if transport_fee_rule.stop_id:
                selected_stop_ids = {
                    stop.id
                    for stop in [pickup_stop, drop_stop]
                    if stop
                }

                if transport_fee_rule.stop_id not in selected_stop_ids:
                    return CustomResponse.errorResponse(
                        description=(
                            "The selected transport fee rule is configured "
                            "for a different stop."
                        )
                    )

            # =====================================================
            # TRIP TYPE
            # =====================================================

            if trip_type:
                if trip_type not in StudentTransport.TripType.values:
                    return CustomResponse.errorResponse(
                        description="Invalid trip type."
                    )

            trip_type = (
                trip_type
                or StudentTransport.TripType.BOTH
            )

            # =====================================================
            # STATUS
            # =====================================================

            status = request.data.get(
                "status",
                StudentTransport.Status.ACTIVE,
            )

            if status not in StudentTransport.Status.values:
                return CustomResponse.errorResponse(
                    description="Invalid transport status."
                )

            # =====================================================
            # CREATE
            # =====================================================

            with transaction.atomic():

                # -------------------------------------------------
                # DUPLICATE STUDENT TRANSPORT CHECK
                # -------------------------------------------------

                existing_transport = (
                    StudentTransport.objects
                    .select_for_update()
                    .filter(
                        school=school,
                        academic_year=academic_year,
                        student=student,
                        status=StudentTransport.Status.ACTIVE,
                    )
                    .first()
                )

                if existing_transport:
                    application_logger.warning(
                        "student_transport_create_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        student_id=str(student.id),
                        academic_year_id=str(academic_year.id),
                        existing_transport_id=str(
                            existing_transport.id
                        ),
                        reason="student_transport_already_exists",
                    )

                    return CustomResponse.errorResponse(
                        description=(
                            "Transport is already assigned to this "
                            "student for the selected academic year."
                        )
                    )

                # -------------------------------------------------
                # DUPLICATE TRANSPORT FEE CHECK
                # -------------------------------------------------

                existing_transport_fee = (
                    StudentFee.objects
                    .select_for_update()
                    .filter(
                        school=school,
                        student=student,
                        fee_type=transport_fee_rule.fee_type,
                        transport_fee_rule=transport_fee_rule,
                    )
                    .exclude(
                        status=StudentFee.Status.WAIVED,
                    )
                    .first()
                )

                if existing_transport_fee:
                    application_logger.warning(
                        "student_transport_create_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        student_id=str(student.id),
                        transport_fee_rule_id=str(
                            transport_fee_rule.id
                        ),
                        existing_student_fee_id=str(
                            existing_transport_fee.id
                        ),
                        reason="transport_fee_already_exists",
                    )

                    return CustomResponse.errorResponse(
                        description=(
                            "Transport fee has already been created "
                            "for this student."
                        )
                    )

                # -------------------------------------------------
                # CREATE STUDENT TRANSPORT
                # -------------------------------------------------

                student_transport = (
                    StudentTransport.objects.create(
                        school=school,
                        branch=branch,
                        academic_year=academic_year,
                        student=student,
                        vehicle_assignment=vehicle_assignment,
                        pickup_stop=pickup_stop,
                        drop_stop=drop_stop,
                        trip_type=trip_type,
                        transport_fee_rule=transport_fee_rule,
                        status=status,
                        remarks=request.data.get("remarks"),
                    )
                )

                # -------------------------------------------------
                # CREATE STUDENT FEE
                # -------------------------------------------------

                student_fee = StudentFee.objects.create(
                    school=school,
                    student=student,
                    fee_type=transport_fee_rule.fee_type,
                    transport_fee_rule=transport_fee_rule,
                    total_amount=transport_fee_rule.amount,
                    concession_amount=Decimal("0.00"),
                    late_fee=Decimal("0.00"),
                    paid_amount=Decimal("0.00"),
                    status=StudentFee.Status.PENDING,
                )

                application_logger.info(
                    "student_transport_and_fee_created",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    student_transport_id=str(
                        student_transport.id
                    ),
                    student_fee_id=str(student_fee.id),
                    student_id=str(student.id),
                    route_id=str(route.id),
                    transport_fee_rule_id=str(
                        transport_fee_rule.id
                    ),
                    amount=str(transport_fee_rule.amount),
                )

            # =====================================================
            # SUCCESS RESPONSE
            # =====================================================

            return CustomResponse.successResponse(
                description="Student transport assigned successfully.",
                data={
                    "id": str(student_transport.id),

                    "student": {
                        "id": str(student.id),
                        "name": student.name,
                    },

                    "vehicle": {
                        "id": str(vehicle_assignment.vehicle.id),
                        "vehicle_number": (
                            vehicle_assignment.vehicle.vehicle_number
                        ),
                    },

                    "route": {
                        "id": str(route.id),
                        "route_name": route.route_name,
                    },

                    "driver": {
                        "id": str(vehicle_assignment.driver.id),
                        "name": vehicle_assignment.driver.name,
                    },

                    "pickup_stop": (
                        {
                            "id": str(pickup_stop.id),
                            "stop_name": pickup_stop.stop_name,
                        }
                        if pickup_stop
                        else None
                    ),

                    "drop_stop": (
                        {
                            "id": str(drop_stop.id),
                            "stop_name": drop_stop.stop_name,
                        }
                        if drop_stop
                        else None
                    ),

                    "trip_type": student_transport.trip_type,
                    "status": student_transport.status,

                    "transport_fee": {
                        "student_fee_id": str(student_fee.id),
                        "fee_type": {
                            "id": str(
                                transport_fee_rule.fee_type.id
                            ),
                            "name": (
                                transport_fee_rule.fee_type.name
                            ),
                        },
                        "total_amount": str(
                            student_fee.total_amount
                        ),
                        "paid_amount": str(
                            student_fee.paid_amount
                        ),
                        "outstanding_amount": str(
                            student_fee.total_amount
                            - student_fee.paid_amount
                        ),
                    },

                    "transport_fee_rule": {
                        "id": str(transport_fee_rule.id),
                        "name": transport_fee_rule.name,

                        "fee_type": {
                            "id": str(
                                transport_fee_rule.fee_type.id
                            ),
                            "name": (
                                transport_fee_rule.fee_type.name
                            ),
                        },

                        "billing_model": (
                            transport_fee_rule.billing_model
                        ),

                        "billing_model_label": (
                            transport_fee_rule
                            .get_billing_model_display()
                        ),

                        "amount": str(
                            transport_fee_rule.amount
                        ),
                    },

                    "remarks": student_transport.remarks,
                },
            )

        except Exception as e:
            application_logger.exception(
                "student_transport_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                student_id=str(student_id),
                route_id=str(route_id),
                transport_fee_rule_id=str(
                    transport_fee_rule_id
                ),
                reason="student_transport_creation_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )


class StudentTransportListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student.transport.view"

    def get(self, request):

        school = request.school

        academic_year_id = request.GET.get("academic_year_id")
        branch_id = request.GET.get("branch_id")
        route_id = request.GET.get("route_id")
        student_id = request.GET.get("student_id")
        status = request.GET.get("status")
        search = request.GET.get("search", "").strip()

        application_logger.info(
            "student_transport_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            academic_year_id=academic_year_id,
            branch_id=branch_id,
            route_id=route_id,
            student_id=student_id,
            status=status,
            search=search,
        )

        # =========================================================
        # SCHOOL VALIDATION
        # =========================================================

        if school is None:

            application_logger.warning(
                "student_transport_list_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        try:

            # =====================================================
            # QUERYSET
            # =====================================================

            transports = (
                StudentTransport.objects
                .select_related(
                    "academic_year",
                    "branch",
                    "student",
                    "vehicle_assignment",
                    "vehicle_assignment__vehicle",
                    "vehicle_assignment__route",
                    "vehicle_assignment__driver",
                    "pickup_stop",
                    "drop_stop",
                    "transport_fee_rule",
                    "transport_fee_rule__fee_type",

                )
                .prefetch_related(
                    Prefetch(
                        "vehicle_assignment__route__route_stops",
                        queryset=RouteStop.objects.all(),
                        to_attr="prefetched_route_stops",
                    )
                )
                .filter(
                    school=school,
                )
            )

            # =====================================================
            # FILTERS
            # =====================================================

            if academic_year_id:

                transports = transports.filter(
                    academic_year_id=academic_year_id,
                )

            if branch_id:

                transports = transports.filter(
                    branch_id=branch_id,
                )

            if route_id:

                transports = transports.filter(
                    vehicle_assignment__route_id=route_id,
                )

            if student_id:

                transports = transports.filter(
                    student_id=student_id,
                )

            if status:

                transports = transports.filter(
                    status=status,
                )

            # =====================================================
            # SEARCH
            # =====================================================

            if search:

                transports = transports.filter(
                    Q(
                        student__name__icontains=search
                    )
                    | Q(
                        student__admission_number__icontains=search
                    )
                    | Q(
                        vehicle_assignment__vehicle__vehicle_number__icontains=search
                    )
                    | Q(
                        vehicle_assignment__route__route_name__icontains=search
                    )
                    | Q(
                        vehicle_assignment__route__route_code__icontains=search
                    )
                )

            # =====================================================
            # ORDER
            # =====================================================

            transports = transports.order_by(
                "student__name"
            )

            # =====================================================
            # RESPONSE
            # =====================================================

            data = []

            for transport in transports:

                vehicle_assignment = (
                    transport.vehicle_assignment
                )

                route = (
                    vehicle_assignment.route
                    if vehicle_assignment
                    else None
                )

                vehicle = (
                    vehicle_assignment.vehicle
                    if vehicle_assignment
                    else None
                )

                driver = (
                    vehicle_assignment.driver
                    if vehicle_assignment
                    else None
                )

                # -------------------------------------------------
                # ROUTE STOPS
                # -------------------------------------------------

                route_stops = (
                    getattr(
                        route,
                        "prefetched_route_stops",
                        []
                    )
                    if route
                    else []
                )

                # -------------------------------------------------
                # PICKUP ROUTE STOP
                # -------------------------------------------------

                pickup_route_stop = next(
                    (
                        route_stop
                        for route_stop in route_stops
                        if (
                            transport.pickup_stop
                            and route_stop.stop_id
                            == transport.pickup_stop_id
                        )
                    ),
                    None,
                )

                # -------------------------------------------------
                # DROP ROUTE STOP
                # -------------------------------------------------

                drop_route_stop = next(
                    (
                        route_stop
                        for route_stop in route_stops
                        if (
                            transport.drop_stop
                            and route_stop.stop_id
                            == transport.drop_stop_id
                        )
                    ),
                    None,
                )

                # =================================================
                # RESPONSE DATA
                # =================================================

                data.append(
                    {
                        "id": str(transport.id),

                        # =========================================
                        # ACADEMIC YEAR
                        # =========================================

                        "academic_year": {
                            "id": str(
                                transport.academic_year.id
                            ),
                            "name": (
                                transport.academic_year.name
                            ),
                        },

                        # =========================================
                        # BRANCH
                        # =========================================

                        "branch": (
                            {
                                "id": str(
                                    transport.branch.id
                                ),
                                "name": (
                                    transport.branch.name
                                ),
                            }
                            if transport.branch
                            else None
                        ),

                        # =========================================
                        # STUDENT
                        # =========================================

                        "student": {
                            "id": str(
                                transport.student.id
                            ),
                            "name": (
                                transport.student.name
                            ),
                            "admission_number": (
                                transport.student.admission_number
                            ),
                            "father_mobile":(
                                transport.student.father_mobile
                            ),
                            "mother_mobile":(transport.student.mother_mobile
                                             ),
                            "emergency_contact_mobile":(transport.student.emergency_contact_mobile

                            ),
                            "address":(
                                transport.student.address
                            )

                        },

                        # =========================================
                        # ROUTE
                        # =========================================

                        "route": (
                            {
                                "id": str(route.id),
                                "route_name": (
                                    route.route_name
                                ),
                                "route_code": (
                                    route.route_code
                                ),
                                "shift": route.shift,
                                "shift_display": (
                                    route.get_shift_display()
                                ),
                            }
                            if route
                            else None
                        ),

                        # =========================================
                        # VEHICLE
                        # =========================================

                        "vehicle": (
                            {
                                "id": str(vehicle.id),
                                "vehicle_number": (
                                    vehicle.vehicle_number
                                ),
                            }
                            if vehicle
                            else None
                        ),

                        # =========================================
                        # DRIVER
                        # =========================================

                        "driver": (
                            {
                                "id": str(driver.id),
                                "employee_id": (
                                    driver.employee_id
                                ),
                                "name": driver.name,
                                "mobile": driver.mobile,
                            }
                            if driver
                            else None
                        ),

                        # =========================================
                        # PICKUP STOP
                        # =========================================

                        "pickup_stop": (
                            {
                                "id": str(
                                    transport.pickup_stop.id
                                ),
                                "stop_name": (
                                    transport.pickup_stop.stop_name
                                ),
                                "pickup_time": (
                                    pickup_route_stop.pickup_time
                                    if pickup_route_stop
                                    else None
                                ),
                            }
                            if transport.pickup_stop
                            else None
                        ),

                        # =========================================
                        # DROP STOP
                        # =========================================

                        "drop_stop": (
                            {
                                "id": str(
                                    transport.drop_stop.id
                                ),
                                "stop_name": (
                                    transport.drop_stop.stop_name
                                ),
                                "drop_time": (
                                    drop_route_stop.drop_time
                                    if drop_route_stop
                                    else None
                                ),
                            }
                            if transport.drop_stop
                            else None
                        ),

                        # =========================================
                        # TRIP TYPE
                        # =========================================

                        "trip_type": transport.trip_type,

                        "trip_type_display": (
                            transport.get_trip_type_display()
                        ),
                        # =========================================
                        # TRANSPORT FEE RULE
                        # =========================================

                        "transport_fee_rule": (
                            {
                                "id": str(
                                    transport.transport_fee_rule.id
                                ),
                                "name": (
                                    transport.transport_fee_rule.name
                                ),
                                "fee_type": {
                                    "id": str(
                                        transport.transport_fee_rule.fee_type.id
                                    ),
                                    "name": (
                                        transport.transport_fee_rule.fee_type.name
                                    ),
                                },
                                "billing_model": (
                                    transport.transport_fee_rule.billing_model
                                ),
                                "billing_model_display": (
                                    transport.transport_fee_rule.get_billing_model_display()
                                ),
                                "amount": str(
                                    transport.transport_fee_rule.amount
                                ),
                                "is_active": (
                                    transport.transport_fee_rule.is_active
                                ),
                            }
                            if transport.transport_fee_rule
                            else None
                        ),

                        # =========================================
                        # STATUS
                        # =========================================

                        "status": transport.status,

                        "status_display": (
                            transport.get_status_display()
                        ),

                        # =========================================
                        # OTHER
                        # =========================================

                        "remarks": transport.remarks,

                        "created_at": (
                            transport.created_at
                        ),

                        "updated_at": (
                            transport.updated_at
                        ),
                    }
                )

        except Exception as e:

            application_logger.exception(
                "student_transport_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                academic_year_id=academic_year_id,
                branch_id=branch_id,
                route_id=route_id,
                student_id=student_id,
                status=status,
                search=search,
                reason="student_transport_fetch_failed",
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        # =========================================================
        # SUCCESS LOG
        # =========================================================

        application_logger.info(
            "student_transport_list_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            returned_count=len(data),
        )

        return CustomResponse.successResponse(
            description=(
                "Student transport assignments fetched successfully."
            ),
            total=len(data),
            data=data,
        )

# class UpdateStudentTransportAPIView(APIView):
#
#     permission_classes = [IsAuthenticated, HasPermission]
#     required_permission = "student.transport.update"
#
#     def put(self, request, student_transport_id):
#
#         school = request.school
#
#         application_logger.info(
#             "student_transport_update_requested",
#             requested_by=str(request.user.id),
#             school_id=str(school.id) if school else None,
#             student_transport_id=str(student_transport_id),
#         )
#
#         if school is None:
#
#             application_logger.warning(
#                 "student_transport_update_failed",
#                 requested_by=str(request.user.id),
#                 reason="school_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="School not found."
#             )
#
#         student_transport = StudentTransport.objects.select_related(
#             "academic_year",
#             "student",
#             "vehicle_assignment",
#             "pickup_stop",
#             "drop_stop",
#             "branch",
#         ).filter(
#             id=student_transport_id,
#             school=school,
#         ).first()
#
#         if student_transport is None:
#
#             application_logger.warning(
#                 "student_transport_update_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 student_transport_id=str(student_transport_id),
#                 reason="student_transport_not_found",
#             )
#
#             return CustomResponse.errorResponse(
#                 description="Student transport not found."
#             )
#
#         branch = student_transport.branch
#
#         if "branch_id" in request.data:
#
#             branch_id = request.data.get("branch_id")
#
#             if branch_id:
#
#                 branch = Branch.objects.filter(
#                     id=branch_id,
#                     school=school,
#                 ).first()
#
#                 if branch is None:
#
#                     application_logger.warning(
#                         "student_transport_update_failed",
#                         requested_by=str(request.user.id),
#                         school_id=str(school.id),
#                         branch_id=branch_id,
#                         reason="branch_not_found",
#                     )
#
#                     return CustomResponse.errorResponse(
#                         description="Branch not found."
#                     )
#
#             else:
#
#                 branch = None
#
#         vehicle_assignment = student_transport.vehicle_assignment
#
#         if "vehicle_assignment_id" in request.data:
#
#             vehicle_assignment = VehicleAssignment.objects.select_related(
#                 "route",
#             ).filter(
#                 id=request.data.get("vehicle_assignment_id"),
#                 school=school,
#             ).first()
#
#             if vehicle_assignment is None:
#
#                 application_logger.warning(
#                     "student_transport_update_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     reason="vehicle_assignment_not_found",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Vehicle assignment not found."
#                 )
#
#         pickup_stop = student_transport.pickup_stop
#
#         if "pickup_stop_id" in request.data:
#
#             pickup_stop_id = request.data.get("pickup_stop_id")
#
#             if pickup_stop_id:
#
#                 pickup_stop = Stop.objects.filter(
#                     id=pickup_stop_id,
#                     school=school,
#                 ).first()
#
#                 if pickup_stop is None:
#
#                     application_logger.warning(
#                         "student_transport_update_failed",
#                         requested_by=str(request.user.id),
#                         school_id=str(school.id),
#                         reason="pickup_stop_not_found",
#                     )
#
#                     return CustomResponse.errorResponse(
#                         description="Pickup stop not found."
#                     )
#
#                 if not RouteStop.objects.filter(
#                     route=vehicle_assignment.route,
#                     stop=pickup_stop,
#                 ).exists():
#
#                     return CustomResponse.errorResponse(
#                         description="Pickup stop is not mapped to the selected route."
#                     )
#
#             else:
#
#                 pickup_stop = None
#
#         drop_stop = student_transport.drop_stop
#
#         if "drop_stop_id" in request.data:
#
#             drop_stop_id = request.data.get("drop_stop_id")
#
#             if drop_stop_id:
#
#                 drop_stop = Stop.objects.filter(
#                     id=drop_stop_id,
#                     school=school,
#                 ).first()
#
#                 if drop_stop is None:
#
#                     application_logger.warning(
#                         "student_transport_update_failed",
#                         requested_by=str(request.user.id),
#                         school_id=str(school.id),
#                         reason="drop_stop_not_found",
#                     )
#
#                     return CustomResponse.errorResponse(
#                         description="Drop stop not found."
#                     )
#
#                 if not RouteStop.objects.filter(
#                     route=vehicle_assignment.route,
#                     stop=drop_stop,
#                 ).exists():
#
#                     return CustomResponse.errorResponse(
#                         description="Drop stop is not mapped to the selected route."
#                     )
#
#             else:
#
#                 drop_stop = None
#
#         if "trip_type" in request.data:
#
#             trip_type = request.data.get("trip_type")
#
#             if trip_type not in StudentTransport.TripType.values:
#
#                 application_logger.warning(
#                     "student_transport_update_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     trip_type=trip_type,
#                     reason="invalid_trip_type",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Invalid trip type."
#                 )
#
#             student_transport.trip_type = trip_type
#
#         if "status" in request.data:
#
#             status = request.data.get("status")
#
#             if status not in StudentTransport.Status.values:
#
#                 application_logger.warning(
#                     "student_transport_update_failed",
#                     requested_by=str(request.user.id),
#                     school_id=str(school.id),
#                     status=status,
#                     reason="invalid_status",
#                 )
#
#                 return CustomResponse.errorResponse(
#                     description="Invalid status."
#                 )
#
#             student_transport.status = status
#
#         student_transport.branch = branch
#         student_transport.vehicle_assignment = vehicle_assignment
#         student_transport.pickup_stop = pickup_stop
#         student_transport.drop_stop = drop_stop
#
#         if "remarks" in request.data:
#             student_transport.remarks = request.data.get("remarks")
#
#         try:
#
#             with transaction.atomic():
#
#                 student_transport.save()
#
#         except Exception as e:
#
#             application_logger.exception(
#                 "student_transport_update_failed",
#                 requested_by=str(request.user.id),
#                 school_id=str(school.id),
#                 student_transport_id=str(student_transport.id),
#                 error=str(e),
#             )
#
#             return CustomResponse.errorResponse(
#                 description=str(e),
#             )
#
#         application_logger.info(
#             "student_transport_updated",
#             requested_by=str(request.user.id),
#             school_id=str(school.id),
#             student_transport_id=str(student_transport.id),
#         )
#
#         return CustomResponse.successResponse(
#             description="Student transport updated successfully.",
#             data={
#                 "id": str(student_transport.id),
#                 "student": student_transport.student.name,
#                 "vehicle": student_transport.vehicle_assignment.vehicle.vehicle_number,
#                 "route": student_transport.vehicle_assignment.route.route_name,
#                 "trip_type": student_transport.trip_type,
#                 "status": student_transport.status,
#             },
#         )



class UpdateStudentTransportAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "student.transport.update"

    def put(self, request, student_transport_id):

        school = request.school

        application_logger.info(
            "student_transport_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            student_transport_id=str(student_transport_id),
        )

        try:

            # =========================================================
            # SCHOOL VALIDATION
            # =========================================================

            if school is None:
                return CustomResponse.errorResponse(
                    description="School not found."
                )

            # =========================================================
            # GET STUDENT TRANSPORT
            # =========================================================

            student_transport = (
                StudentTransport.objects
                .select_related(
                    "academic_year",
                    "student",
                    "branch",
                    "vehicle_assignment",
                    "vehicle_assignment__route",
                    "vehicle_assignment__vehicle",
                    "vehicle_assignment__driver",
                    "vehicle_assignment__attendant",
                    "pickup_stop",
                    "drop_stop",
                )
                .filter(
                    id=student_transport_id,
                    school=school,
                )
                .first()
            )

            if student_transport is None:
                return CustomResponse.errorResponse(
                    description="Student transport not found."
                )

            # =========================================================
            # CURRENT VEHICLE ASSIGNMENT / ROUTE
            # =========================================================

            vehicle_assignment = student_transport.vehicle_assignment

            if vehicle_assignment is None:
                return CustomResponse.errorResponse(
                    description="Vehicle assignment not found."
                )

            route = vehicle_assignment.route

            # =========================================================
            # BRANCH
            # =========================================================

            branch = student_transport.branch

            if "branch_id" in request.data:

                branch_id = request.data.get("branch_id")

                if branch_id:

                    branch = (
                        Branch.objects
                        .filter(
                            id=branch_id,
                            school=school,
                        )
                        .first()
                    )

                    if branch is None:
                        return CustomResponse.errorResponse(
                            description="Branch not found."
                        )

                else:
                    branch = None

            # =========================================================
            # ROUTE
            # =========================================================

            if "route_id" in request.data:

                route_id = request.data.get("route_id")

                if not route_id:
                    return CustomResponse.errorResponse(
                        description="route_id cannot be empty."
                    )

                route = (
                    Route.objects
                    .filter(
                        id=route_id,
                        school=school,
                    )
                    .first()
                )

                if route is None:
                    return CustomResponse.errorResponse(
                        description="Route not found."
                    )

                # -----------------------------------------------------
                # Find active vehicle assignment for selected route
                # -----------------------------------------------------

                vehicle_assignment = (
                    VehicleAssignment.objects
                    .select_related(
                        "route",
                        "vehicle",
                        "driver",
                        "attendant",
                    )
                    .filter(
                        school=school,
                        route=route,
                        status=VehicleAssignment.Status.ACTIVE,
                    )
                    .filter(
                        Q(effective_from__isnull=True)
                        | Q(effective_from__lte=timezone.localdate())
                    )
                    .filter(
                        Q(effective_to__isnull=True)
                        | Q(effective_to__gte=timezone.localdate())
                    )
                    .order_by(
                        "-effective_from",
                        "-created_at",
                    )
                    .first()
                )

                if vehicle_assignment is None:
                    return CustomResponse.errorResponse(
                        description=(
                            "No active vehicle assignment found "
                            "for the selected route."
                        )
                    )

            # =========================================================
            # PICKUP STOP
            # =========================================================

            pickup_stop = student_transport.pickup_stop

            if "pickup_stop_id" in request.data:

                pickup_stop_id = request.data.get("pickup_stop_id")

                if pickup_stop_id:

                    pickup_stop = (
                        Stop.objects
                        .filter(
                            id=pickup_stop_id,
                            school=school,
                        )
                        .first()
                    )

                    if pickup_stop is None:
                        return CustomResponse.errorResponse(
                            description="Pickup stop not found."
                        )

                    pickup_stop_exists = (
                        RouteStop.objects
                        .filter(
                            route=route,
                            stop=pickup_stop,
                        )
                        .exists()
                    )

                    if not pickup_stop_exists:
                        return CustomResponse.errorResponse(
                            description=(
                                "Pickup stop is not mapped "
                                "to the selected route."
                            )
                        )

                else:
                    pickup_stop = None

            # =========================================================
            # DROP STOP
            # =========================================================

            drop_stop = student_transport.drop_stop

            if "drop_stop_id" in request.data:

                drop_stop_id = request.data.get("drop_stop_id")

                if drop_stop_id:

                    drop_stop = (
                        Stop.objects
                        .filter(
                            id=drop_stop_id,
                            school=school,
                        )
                        .first()
                    )

                    if drop_stop is None:
                        return CustomResponse.errorResponse(
                            description="Drop stop not found."
                        )

                    drop_stop_exists = (
                        RouteStop.objects
                        .filter(
                            route=route,
                            stop=drop_stop,
                        )
                        .exists()
                    )

                    if not drop_stop_exists:
                        return CustomResponse.errorResponse(
                            description=(
                                "Drop stop is not mapped "
                                "to the selected route."
                            )
                        )

                else:
                    drop_stop = None

            # =========================================================
            # TRIP TYPE
            # =========================================================

            trip_type = student_transport.trip_type

            if "trip_type" in request.data:

                trip_type = request.data.get("trip_type")

                if trip_type not in StudentTransport.TripType.values:
                    return CustomResponse.errorResponse(
                        description="Invalid trip type."
                    )

            # =========================================================
            # STATUS
            # =========================================================

            status = student_transport.status

            if "status" in request.data:

                status = request.data.get("status")

                if status not in StudentTransport.Status.values:
                    return CustomResponse.errorResponse(
                        description="Invalid status."
                    )

            # =========================================================
            # REMARKS
            # =========================================================

            remarks = student_transport.remarks

            if "remarks" in request.data:
                remarks = request.data.get("remarks")

            # =========================================================
            # UPDATE
            # =========================================================

            with transaction.atomic():

                student_transport.branch = branch
                student_transport.vehicle_assignment = vehicle_assignment
                student_transport.pickup_stop = pickup_stop
                student_transport.drop_stop = drop_stop
                student_transport.trip_type = trip_type
                student_transport.status = status
                student_transport.remarks = remarks

                student_transport.save()

            # =========================================================
            # RESPONSE
            # =========================================================

            vehicle = vehicle_assignment.vehicle
            driver = vehicle_assignment.driver
            attendant = vehicle_assignment.attendant

            data = {
                "id": str(student_transport.id),

                "student": {
                    "id": str(student_transport.student.id),
                    "name": student_transport.student.name,
                },

                "branch": (
                    {
                        "id": str(branch.id),
                        "name": branch.name,
                    }
                    if branch
                    else None
                ),

                "vehicle_assignment": {
                    "id": str(vehicle_assignment.id),
                },

                "route": {
                    "id": str(route.id),
                    "route_name": route.route_name,
                    "route_code": route.route_code,
                },

                "vehicle": (
                    {
                        "id": str(vehicle.id),
                        "vehicle_number": vehicle.vehicle_number,
                        "vehicle_type": vehicle.vehicle_type,
                    }
                    if vehicle
                    else None
                ),

                "driver": (
                    {
                        "id": str(driver.id),
                        "employee_id": driver.employee_id,
                        "name": driver.name,
                        "mobile": driver.mobile,
                    }
                    if driver
                    else None
                ),

                "attendant": (
                    {
                        "id": str(attendant.id),
                        "employee_id": attendant.employee_id,
                        "name": attendant.name,
                        "mobile": attendant.mobile,
                    }
                    if attendant
                    else None
                ),

                "pickup_stop": (
                    {
                        "id": str(pickup_stop.id),
                        "stop_name": pickup_stop.stop_name,
                    }
                    if pickup_stop
                    else None
                ),

                "drop_stop": (
                    {
                        "id": str(drop_stop.id),
                        "stop_name": drop_stop.stop_name,
                    }
                    if drop_stop
                    else None
                ),

                "trip_type": student_transport.trip_type,
                "trip_type_display": (
                    student_transport.get_trip_type_display()
                ),

                "status": student_transport.status,
                "status_display": (
                    student_transport.get_status_display()
                ),

                "remarks": student_transport.remarks,
            }

            application_logger.info(
                "student_transport_updated",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                student_transport_id=str(student_transport.id),
                route_id=str(route.id),
                vehicle_assignment_id=str(vehicle_assignment.id),
            )

            return CustomResponse.successResponse(
                description="Student transport updated successfully.",
                data=data,
            )

        except Exception as e:

            application_logger.exception(
                "student_transport_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id) if school else None,
                student_transport_id=str(student_transport_id),
                error=str(e),
                error_type=type(e).__name__,
            )

            # testing
            return CustomResponse.errorResponse(
                description=f"{type(e).__name__}: {str(e)}",
            )


SCHOOL_TIME_ZONE = ZoneInfo("Asia/Kolkata")
LICENSE_EXPIRING_DAYS = 30


def _license_status(expiry_date, today):
    if expiry_date is None:
        return None, None
    days_left = (expiry_date - today).days
    if days_left < 0:
        return "EXPIRED", days_left
    if days_left <= LICENSE_EXPIRING_DAYS:
        return "EXPIRING_SOON", days_left
    return "VALID", days_left


class MyAssignedVehicleAPIView(APIView):
    permission_classes = [
        IsAuthenticated,
    ]

    def get(self, request):
        user_id = str(request.user.id)
        school = request.school

        application_logger.info(
            "driver_assigned_vehicle_request_started",
            user_id=user_id,
            school_id=str(school.id) if school else None,
        )

        try:
            # ---------------------------------------------------------
            # DRIVER PROFILE (only in THIS school)
            # ---------------------------------------------------------
            staff = (
                Staff.objects
                .filter(
                    user=request.user,
                    school=school,
                    staff_type=Staff.StaffType.DRIVER,
                    status=Staff.Status.ACTIVE,
                )
                .first()
            )

            if not staff:
                application_logger.warning(
                    "active_driver_profile_not_found",
                    user_id=user_id,
                    school_id=str(school.id) if school else None,
                )
                return CustomResponse.errorResponse(
                    description="Active driver profile not found for this user.",
                    status=404,
                )

            today = timezone.now().astimezone(SCHOOL_TIME_ZONE).date()

            # one query for photo + licence documents
            documents = {
                doc.document_type: doc
                for doc in StaffDocument.objects.filter(
                    staff=staff,
                    document_type__in=[
                        StaffDocument.DocumentType.PHOTO,
                        StaffDocument.DocumentType.DRIVING_LICENSE,
                    ],
                )
            }
            photo_doc = documents.get(StaffDocument.DocumentType.PHOTO)
            license_doc = documents.get(StaffDocument.DocumentType.DRIVING_LICENSE)

            license_expiry = license_doc.expiry_date if license_doc else None
            license_status, license_days_left = _license_status(license_expiry, today)

            driver_data = {
                "id": str(staff.id),
                "name": staff.name,
                "mobile": staff.mobile,
                "photo_url": staff.profile_image
                or (photo_doc.document_url if photo_doc else None),
                "employee_id": staff.employee_id,
                # "rating": float(staff.rating) if staff.rating is not None else None,
                "designation": staff.get_staff_type_display(),
                "department": staff.get_department_display() if staff.department else None,
                "years_of_experience": float(staff.experience or 0),
                "license": {
                    "number": license_doc.document_number if license_doc else None,
                    "valid_till": str(license_expiry) if license_expiry else None,
                    "status": license_status,          # VALID / EXPIRING_SOON / EXPIRED / null
                    "days_left": license_days_left,
                    "is_verified": license_doc.is_verified if license_doc else False,
                },
                "blood_group": staff.blood_group,
                "emergency_contact": {
                    "name": staff.emergency_contact_name,
                    "phone": staff.emergency_contact_mobile,
                },
            }

            # ---------------------------------------------------------
            # TODAY'S ASSIGNMENT
            # ---------------------------------------------------------
            assignment = (
                VehicleAssignment.objects
                .select_related("vehicle", "route", "attendant")
                .filter(
                    school=school,
                    driver=staff,
                    status=VehicleAssignment.Status.ACTIVE,
                    effective_from__lte=today,
                )
                .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=today))
                .order_by("-effective_from")
                .first()
            )

            if not assignment:
                application_logger.info(
                    "driver_vehicle_assignment_not_found",
                    user_id=user_id,
                    staff_id=str(staff.id),
                )
                return CustomResponse.successResponse(
                    data={
                        "driver": driver_data,
                        "vehicle_summary": None,
                    },
                    description="No vehicle assigned to this driver.",
                )

            vehicle = assignment.vehicle
            route = assignment.route

            photo_document = (
                vehicle.documents
                .filter(
                    document_type=VehicleDocument.DocumentType.PHOTO,
                    status=VehicleDocument.Status.ACTIVE,
                    document_file__isnull=False,
                )
                .first()
            )
            vehicle_photo = photo_document.document_file if photo_document else None

            stop_count = RouteStop.objects.filter(route=route).count()
            student_count = assignment.student_assignments.filter(
                status="ACTIVE",
            ).count()

            vehicle_summary = {
                "vehicle_assignment_id": str(assignment.id),
                "vehicle_id": str(vehicle.id),
                "vehicle_number": vehicle.vehicle_number,
                "registration_number": vehicle.registration_number,
                "vehicle_type": vehicle.vehicle_type,
                "model": vehicle.model,
                "manufacturer": vehicle.manufacturer,
                "capacity": vehicle.capacity,
                "status": vehicle.status,
                "vehicle_photo": vehicle_photo,
                "route_id": str(route.id),
                "route_name": route.route_name,
                "route_code": route.route_code,
                "source": route.source,
                "destination": route.destination,
                "stop_count": stop_count,
                "student_count": student_count,
                "attendant": (
                    {
                        "name": assignment.attendant.name,
                        "mobile": assignment.attendant.mobile,
                    }
                    if assignment.attendant
                    else None
                ),
                "effective_from": str(assignment.effective_from),
                "effective_to": (
                    str(assignment.effective_to) if assignment.effective_to else None
                ),
            }

            data = {
                # OLD flat keys kept so the current app keeps working
                "vehicle_assignment_id": vehicle_summary["vehicle_assignment_id"],
                "vehicle_id": vehicle_summary["vehicle_id"],
                "vehicle_number": vehicle_summary["vehicle_number"],
                "vehicle_type": vehicle_summary["vehicle_type"],
                "vehicle_photo": vehicle_summary["vehicle_photo"],
                "route_id": vehicle_summary["route_id"],
                "route_name": vehicle_summary["route_name"],
                # NEW
                "driver": driver_data,
                "vehicle_summary": vehicle_summary,
            }

            application_logger.info(
                "driver_assigned_vehicle_fetched_successfully",
                user_id=user_id,
                staff_id=str(staff.id),
                vehicle_assignment_id=str(assignment.id),
            )

            return CustomResponse.successResponse(
                data=data,
                description="Assigned vehicle fetched successfully.",
            )

        except Exception as e:
            application_logger.exception(
                "driver_assigned_vehicle_failed",
                user_id=user_id,
                error=str(e),
            )
            return CustomResponse.errorResponse(
                description="Failed to fetch assigned vehicle.",
                status=500,
            )



class CreateTripAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "trip.create"

    def post(self, request):

        school = request.school

        branch_id = request.data.get("branch_id")
        vehicle_assignment_id = request.data.get("vehicle_assignment_id")
        trip_date = request.data.get("trip_date")
        shift = request.data.get("shift")
        scheduled_start_time = request.data.get("scheduled_start_time")

        application_logger.info(
            "trip_create_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            vehicle_assignment_id=vehicle_assignment_id,
        )

        if school is None:

            application_logger.warning(
                "trip_create_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        required_fields = [
            "vehicle_assignment_id",
            "trip_date",
            "shift",
            "scheduled_start_time",
        ]

        for field in required_fields:

            if request.data.get(field) in [None, ""]:

                application_logger.warning(
                    "trip_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    field=field,
                    reason="required_field_missing",
                )

                return CustomResponse.errorResponse(
                    description=f"{field} is required."
                )

        branch = None

        if branch_id:

            branch = Branch.objects.filter(
                id=branch_id,
                school=school,
            ).first()

            if branch is None:

                application_logger.warning(
                    "trip_create_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    branch_id=branch_id,
                    reason="branch_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Branch not found."
                )

        vehicle_assignment = VehicleAssignment.objects.select_related(
            "vehicle",
            "route",
            "driver",
        ).filter(
            id=vehicle_assignment_id,
            school=school,
        ).first()

        if vehicle_assignment is None:

            application_logger.warning(
                "trip_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_assignment_id=vehicle_assignment_id,
                reason="vehicle_assignment_not_found",
            )

            return CustomResponse.errorResponse(
                description="Vehicle assignment not found."
            )

        if shift not in Trip.Shift.values:

            application_logger.warning(
                "trip_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                shift=shift,
                reason="invalid_shift",
            )

            return CustomResponse.errorResponse(
                description="Invalid shift."
            )

        if Trip.objects.filter(
            vehicle_assignment=vehicle_assignment,
            trip_date=trip_date,
            shift=shift,
        ).exists():

            application_logger.warning(
                "trip_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_assignment_id=str(vehicle_assignment.id),
                trip_date=trip_date,
                shift=shift,
                reason="trip_already_exists",
            )

            return CustomResponse.errorResponse(
                description="Trip already exists."
            )

        try:

            with transaction.atomic():

                trip = Trip.objects.create(
                    school=school,
                    branch=branch,
                    vehicle_assignment=vehicle_assignment,
                    trip_date=trip_date,
                    shift=shift,
                    scheduled_start_time=scheduled_start_time,
                    scheduled_end_time=request.data.get(
                        "scheduled_end_time"
                    ),
                    actual_start_time=request.data.get(
                        "actual_start_time"
                    ),
                    actual_end_time=request.data.get(
                        "actual_end_time"
                    ),
                    start_odometer=request.data.get(
                        "start_odometer"
                    ),
                    end_odometer=request.data.get(
                        "end_odometer"
                    ),
                    total_distance=request.data.get(
                        "total_distance"
                    ),
                    status=request.data.get(
                        "status",
                        Trip.Status.SCHEDULED,
                    ),
                    remarks=request.data.get(
                        "remarks"
                    ),
                )

        except Exception as e:

            application_logger.exception(
                "trip_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                vehicle_assignment_id=str(vehicle_assignment.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "trip_created",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            trip_id=str(trip.id),
        )

        return CustomResponse.successResponse(
            description="Trip created successfully.",
            data={
                "id": str(trip.id),
                "vehicle": trip.vehicle_assignment.vehicle.vehicle_number,
                "route": trip.vehicle_assignment.route.route_name,
                "driver": trip.vehicle_assignment.driver.name,
                "trip_date": trip.trip_date,
                "shift": trip.shift,
                "scheduled_start_time": trip.scheduled_start_time,
                "scheduled_end_time": trip.scheduled_end_time,
                "status": trip.status,
            },
        )


class TripListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "trip.view"

    def get(self, request):

        school = request.school

        branch_id = request.headers.get("X-Branch-Id")
        vehicle_assignment_id = request.GET.get(
            "vehicle_assignment_id"
        )
        trip_date = request.GET.get("trip_date")
        shift = request.GET.get("shift")
        status = request.GET.get("status")
        search = request.GET.get("search", "").strip()

        application_logger.info(
            "trip_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            branch_id=branch_id,
            vehicle_assignment_id=vehicle_assignment_id,
            trip_date=trip_date,
            shift=shift,
            status=status,
            search=search,
        )

        if school is None:
            application_logger.warning(
                "trip_list_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        try:

            # ---------------------------------------------------------
            # Trips
            # ---------------------------------------------------------

            trips = (
                Trip.objects
                .select_related(
                    "branch",
                    "vehicle_assignment",
                    "vehicle_assignment__vehicle",
                    "vehicle_assignment__route",
                    "vehicle_assignment__driver",
                    "vehicle_assignment__attendant",
                )
                .prefetch_related(
                    # Route stops
                    Prefetch(
                        "vehicle_assignment__route__route_stops",
                        queryset=(
                            RouteStop.objects
                            .select_related("stop")
                            .order_by("stop_order")
                        ),
                        to_attr="trip_route_stops",
                    ),

                    # Trip-specific stop status
                    Prefetch(
                        "stop_statuses",
                        queryset=TripStopStatus.objects.all(),
                        to_attr="trip_stop_statuses",
                    ),

                    # Students assigned to this vehicle assignment
                    Prefetch(
                        "vehicle_assignment__student_assignments",
                        queryset=(
                            StudentTransport.objects
                            .select_related(
                                "student",
                                "pickup_stop",
                                "drop_stop",
                            )
                            .filter(
                                school=school,
                                status=StudentTransport.Status.ACTIVE,
                            )
                        ),
                        to_attr="assigned_students",
                    ),

                    # Trip attendance
                    Prefetch(
                        "attendances",
                        queryset=TripAttendance.objects.all(),
                        to_attr="trip_attendances",
                    ),
                )
                .filter(
                    school=school,
                )
            )

            # ---------------------------------------------------------
            # Filters
            # ---------------------------------------------------------

            if branch_id:
                trips = trips.filter(
                    branch_id=branch_id,
                )

            if vehicle_assignment_id:
                trips = trips.filter(
                    vehicle_assignment_id=vehicle_assignment_id,
                )

            if trip_date:
                trips = trips.filter(
                    trip_date=trip_date,
                )

            if shift:
                trips = trips.filter(
                    shift=shift,
                )

            if status:
                trips = trips.filter(
                    status=status,
                )

            if search:
                trips = trips.filter(
                    Q(
                        vehicle_assignment__vehicle__vehicle_number__icontains=search
                    )
                    | Q(
                        vehicle_assignment__route__route_name__icontains=search
                    )
                    | Q(
                        vehicle_assignment__driver__name__icontains=search
                    )
                )

            trips = trips.order_by(
                "-trip_date",
                "scheduled_start_time",
            )

            data = []

            # ---------------------------------------------------------
            # Build response
            # ---------------------------------------------------------

            for trip in trips:

                vehicle_assignment = trip.vehicle_assignment
                vehicle = vehicle_assignment.vehicle
                route = vehicle_assignment.route
                driver = vehicle_assignment.driver
                attendant = vehicle_assignment.attendant

                # -----------------------------------------------------
                # Stop status mapping
                # -----------------------------------------------------

                stop_statuses = {
                    str(item.stop_id): item
                    for item in trip.trip_stop_statuses
                }

                # -----------------------------------------------------
                # Attendance mapping
                # -----------------------------------------------------

                attendance_map = {
                    str(item.student_id): item
                    for item in trip.trip_attendances
                }

                # -----------------------------------------------------
                # Students assigned to vehicle
                # -----------------------------------------------------

                assigned_students = (
                    vehicle_assignment.assigned_students
                )

                # -----------------------------------------------------
                # Route stops
                # -----------------------------------------------------

                stops_data = []

                for route_stop in route.trip_route_stops:

                    stop = route_stop.stop

                    stop_id = str(stop.id)

                    stop_status = stop_statuses.get(
                        stop_id
                    )

                    # Students belonging to this stop
                    stop_students = []

                    for student_transport in assigned_students:

                        is_pickup_stop = (
                            student_transport.pickup_stop_id
                            == stop.id
                        )

                        is_drop_stop = (
                            student_transport.drop_stop_id
                            == stop.id
                        )

                        if not (
                            is_pickup_stop
                            or is_drop_stop
                        ):
                            continue

                        student = student_transport.student

                        attendance = attendance_map.get(
                            str(student.id)
                        )

                        stop_students.append(
                            {
                                "id": str(student.id),
                                "name": student.name,

                                "trip_type": (
                                    student_transport.trip_type
                                ),

                                "is_pickup": is_pickup_stop,
                                "is_drop": is_drop_stop,

                                "pickup_status": (
                                    attendance.pickup_status
                                    if attendance
                                    else TripAttendance.PickupStatus.PENDING
                                ),

                                "pickup_time": (
                                    attendance.pickup_time
                                    if attendance
                                    else None
                                ),

                                "drop_status": (
                                    attendance.drop_status
                                    if attendance
                                    else TripAttendance.DropStatus.PENDING
                                ),

                                "drop_time": (
                                    attendance.drop_time
                                    if attendance
                                    else None
                                ),
                            }
                        )

                    # -------------------------------------------------
                    # Stop response
                    # -------------------------------------------------

                    stops_data.append(
                        {
                            "id": stop_id,
                            "stop_name": stop.stop_name,
                            "stop_code": stop.stop_code,
                            "stop_type": stop.stop_type,
                            "stop_order": route_stop.stop_order,

                            "landmark": stop.landmark,
                            "address": stop.address,
                            "latitude": stop.latitude,
                            "longitude": stop.longitude,

                            "pickup_time": route_stop.pickup_time,
                            "drop_time": route_stop.drop_time,

                            "distance_from_previous_stop": (
                                route_stop.distance_from_previous_stop
                            ),

                            "estimated_travel_time": (
                                route_stop.estimated_travel_time
                            ),

                            # Trip-specific status
                            "status": (
                                stop_status.status
                                if stop_status
                                else TripStopStatus.Status.PENDING
                            ),

                            "status_display": (
                                stop_status.get_status_display()
                                if stop_status
                                else TripStopStatus.Status.PENDING.label
                            ),

                            "reached_time": (
                                stop_status.reached_time
                                if stop_status
                                else None
                            ),

                            # Students at this stop
                            "students": stop_students,

                            "students_count": len(
                                stop_students
                            ),
                        }
                    )

                # -----------------------------------------------------
                # Trip response
                # -----------------------------------------------------

                data.append(
                    {
                        "id": str(trip.id),

                        "branch": (
                            {
                                "id": str(trip.branch.id),
                                "name": trip.branch.name,
                            }
                            if trip.branch
                            else None
                        ),

                        "vehicle": {
                            "id": str(vehicle.id),
                            "vehicle_number": (
                                vehicle.vehicle_number
                            ),
                            "registration_number": (
                                vehicle.registration_number
                            ),
                        },

                        "route": {
                            "id": str(route.id),
                            "route_name": route.route_name,
                            "route_code": route.route_code,
                        },

                        "driver": {
                            "id": str(driver.id),
                            "name": driver.name,
                            "mobile": driver.mobile,
                        },

                        "attendant": (
                            {
                                "id": str(attendant.id),
                                "name": attendant.name,
                                "mobile": attendant.mobile,
                            }
                            if attendant
                            else None
                        ),

                        "trip_id": str(trip.id),

                        "trip_date": trip.trip_date,

                        "shift": trip.shift,
                        "shift_display": (
                            trip.get_shift_display()
                        ),

                        "scheduled_start_time": (
                            trip.scheduled_start_time
                        ),

                        "scheduled_end_time": (
                            trip.scheduled_end_time
                        ),

                        "actual_start_time": (
                            trip.actual_start_time
                        ),

                        "actual_end_time": (
                            trip.actual_end_time
                        ),

                        "start_odometer": trip.start_odometer,

                        "end_odometer": trip.end_odometer,

                        "total_distance": trip.total_distance,

                        "status": trip.status,

                        "status_display": (
                            trip.get_status_display()
                        ),

                        "remarks": trip.remarks,

                        # Stops + students
                        "stops": stops_data,

                        "created_at": trip.created_at,

                        "updated_at": trip.updated_at,
                    }
                )

        except Exception as e:

            application_logger.exception(
                "trip_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "trip_list_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            returned_count=len(data),
        )

        return CustomResponse.successResponse(
            description="Trips fetched successfully.",
            total=len(data),
            data=data,
        )



class UpdateTripAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "trip.update"

    def put(self, request, trip_id):

        school = request.school

        application_logger.info(
            "trip_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            trip_id=str(trip_id),
        )

        if school is None:

            application_logger.warning(
                "trip_update_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        trip = Trip.objects.select_related(
            "vehicle_assignment",
            "vehicle_assignment__vehicle",
            "vehicle_assignment__route",
            "branch",
        ).filter(
            id=trip_id,
            school=school,
        ).first()

        if trip is None:

            application_logger.warning(
                "trip_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip_id),
                reason="trip_not_found",
            )

            return CustomResponse.errorResponse(
                description="Trip not found."
            )

        branch = trip.branch

        if "branch_id" in request.data:

            branch_id = request.data.get("branch_id")

            if branch_id:

                branch = Branch.objects.filter(
                    id=branch_id,
                    school=school,
                ).first()

                if branch is None:

                    application_logger.warning(
                        "trip_update_failed",
                        requested_by=str(request.user.id),
                        school_id=str(school.id),
                        branch_id=branch_id,
                        reason="branch_not_found",
                    )

                    return CustomResponse.errorResponse(
                        description="Branch not found."
                    )

            else:

                branch = None

        vehicle_assignment = trip.vehicle_assignment

        if "vehicle_assignment_id" in request.data:

            vehicle_assignment = VehicleAssignment.objects.filter(
                id=request.data.get("vehicle_assignment_id"),
                school=school,
            ).first()

            if vehicle_assignment is None:

                application_logger.warning(
                    "trip_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    reason="vehicle_assignment_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Vehicle assignment not found."
                )

        trip_date = request.data.get(
            "trip_date",
            trip.trip_date,
        )

        shift = request.data.get(
            "shift",
            trip.shift,
        )

        if shift not in Trip.Shift.values:

            application_logger.warning(
                "trip_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                shift=shift,
                reason="invalid_shift",
            )

            return CustomResponse.errorResponse(
                description="Invalid shift."
            )

        if Trip.objects.filter(
            vehicle_assignment=vehicle_assignment,
            trip_date=trip_date,
            shift=shift,
        ).exclude(
            id=trip.id,
        ).exists():

            application_logger.warning(
                "trip_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                reason="trip_already_exists",
            )

            return CustomResponse.errorResponse(
                description="Trip already exists for the selected vehicle, date and shift."
            )

        trip.branch = branch
        trip.vehicle_assignment = vehicle_assignment
        trip.trip_date = trip_date
        trip.shift = shift

        if "scheduled_start_time" in request.data:
            trip.scheduled_start_time = request.data.get(
                "scheduled_start_time"
            )

        if "scheduled_end_time" in request.data:
            trip.scheduled_end_time = request.data.get(
                "scheduled_end_time"
            )

        if "actual_start_time" in request.data:
            trip.actual_start_time = request.data.get(
                "actual_start_time"
            )

        if "actual_end_time" in request.data:
            trip.actual_end_time = request.data.get(
                "actual_end_time"
            )

        if "start_odometer" in request.data:
            trip.start_odometer = request.data.get(
                "start_odometer"
            )

        if "end_odometer" in request.data:
            trip.end_odometer = request.data.get(
                "end_odometer"
            )

        if "total_distance" in request.data:
            trip.total_distance = request.data.get(
                "total_distance"
            )

        if "status" in request.data:

            status = request.data.get("status")

            if status not in Trip.Status.values:

                application_logger.warning(
                    "trip_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    status=status,
                    reason="invalid_status",
                )

                return CustomResponse.errorResponse(
                    description="Invalid status."
                )

            trip.status = status

        if "remarks" in request.data:
            trip.remarks = request.data.get("remarks")

        try:

            with transaction.atomic():

                trip.save()

        except Exception as e:

            application_logger.exception(
                "trip_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "trip_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            trip_id=str(trip.id),
        )

        return CustomResponse.successResponse(
            description="Trip updated successfully.",
            data={
                "id": str(trip.id),
                "vehicle": trip.vehicle_assignment.vehicle.vehicle_number,
                "route": trip.vehicle_assignment.route.route_name,
                "trip_date": trip.trip_date,
                "shift": trip.shift,
                "status": trip.status,
            },
        )


class CreateTripAttendanceAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "trip.attendance.create"

    def post(self, request):

        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School is required."
            )

        trip_id = request.data.get("trip_id")
        stop_id = request.data.get("stop_id")
        stop_status = request.data.get(
            "stop_status",
            TripStopStatus.Status.REACHED,
        )
        students = request.data.get("students", [])

        application_logger.info(
            "trip_attendance_request_started",
            user_id=str(request.user.id),
            trip_id=str(trip_id) if trip_id else None,
            stop_id=str(stop_id) if stop_id else None,
            stop_status=stop_status,
            students_count=len(students),
        )

        if not trip_id:
            return CustomResponse.errorResponse(
                description="trip_id is required."
            )

        if not stop_id:
            return CustomResponse.errorResponse(
                description="stop_id is required."
            )

        # if not students:
        #     return CustomResponse.errorResponse(
        #         description="students are required."
        #     )

        if not isinstance(students, list):
            return CustomResponse.errorResponse(
                description="students must be an array."
            )

        try:

            # =========================================================
            # GET TRIP
            # =========================================================

            trip = (
                Trip.objects
                .select_related(
                    "vehicle_assignment",
                    "vehicle_assignment__vehicle",
                    "vehicle_assignment__route",
                )
                .filter(
                    id=trip_id,
                    school=school,
                )
                .first()
            )

            if not trip:
                return CustomResponse.errorResponse(
                    description="Trip not found.",
                    status_code=404,
                )

            # =========================================================
            # VALIDATE STOP
            # =========================================================

            route_stop = (
                RouteStop.objects
                .select_related("stop")
                .filter(
                    route=trip.vehicle_assignment.route,
                    stop_id=stop_id,
                )
                .first()
            )

            if not route_stop:
                return CustomResponse.errorResponse(
                    description="Stop not found for this trip route.",
                    status_code=404,
                )

            stop = route_stop.stop

            # =========================================================
            # VALIDATE STOP STATUS
            # =========================================================

            if stop_status not in TripStopStatus.Status.values:
                return CustomResponse.errorResponse(
                    description="Invalid stop_status."
                )

            # =========================================================
            # VALIDATE STUDENT PAYLOAD
            # =========================================================

            for student_data in students:

                if not isinstance(student_data, dict):
                    return CustomResponse.errorResponse(
                        description=(
                            "Each student must be an object."
                        )
                    )

                if not student_data.get("student_id"):
                    return CustomResponse.errorResponse(
                        description="student_id is required."
                    )

                pickup_status = student_data.get(
                    "pickup_status",
                    TripAttendance.PickupStatus.PENDING,
                )

                if pickup_status not in TripAttendance.PickupStatus.values:
                    return CustomResponse.errorResponse(
                        description=(
                            f"Invalid pickup_status for student "
                            f"{student_data.get('student_id')}."
                        )
                    )

            # =========================================================
            # PROCESS
            # =========================================================

            created_attendance = []

            with transaction.atomic():

                # -----------------------------------------------------
                # STOP STATUS
                # -----------------------------------------------------

                existing_stop_status = (
                    TripStopStatus.objects
                    .filter(
                        trip=trip,
                        stop=stop,
                    )
                    .first()
                )

                reached_time = None

                if stop_status == TripStopStatus.Status.REACHED:
                    reached_time = (
                        existing_stop_status.reached_time
                        if (
                                existing_stop_status
                                and existing_stop_status.reached_time
                        )
                        else timezone.now()
                    )

                trip_stop_status, _ = (
                    TripStopStatus.objects.update_or_create(
                        trip=trip,
                        stop=stop,
                        defaults={
                            "school": school,
                            "branch": trip.branch,
                            "status": stop_status,
                            "reached_time": reached_time,
                        },
                    )
                )

                # -----------------------------------------------------
                # STUDENT ATTENDANCE
                # -----------------------------------------------------

                for student_data in students:

                    student_id = student_data.get(
                        "student_id"
                    )

                    pickup_status = student_data.get(
                        "pickup_status",
                        TripAttendance.PickupStatus.PENDING,
                    )

                    remarks = student_data.get(
                        "remarks"
                    )

                    # ---------------------------------------------
                    # Student
                    # ---------------------------------------------

                    student = (
                        Student.objects
                        .filter(
                            id=student_id,
                            school=school,
                        )
                        .first()
                    )

                    if not student:
                        raise ValueError(
                            f"Student not found: {student_id}"
                        )

                    # ---------------------------------------------
                    # Student Transport
                    # ---------------------------------------------

                    student_transport = (
                        StudentTransport.objects
                        .filter(
                            student=student,
                            vehicle_assignment=(
                                trip.vehicle_assignment
                            ),
                            status=(
                                StudentTransport.Status.ACTIVE
                            ),
                        )
                        .first()
                    )

                    if not student_transport:
                        raise ValueError(
                            f"Student {student_id} is not assigned "
                            "to this trip's vehicle."
                        )

                    # ---------------------------------------------
                    # Prevent duplicate
                    # ---------------------------------------------

                    attendance = (
                        TripAttendance.objects
                        .filter(
                            trip=trip,
                            student=student,
                        )
                        .first()
                    )

                    pickup_time = None

                    if pickup_status == (
                        TripAttendance.PickupStatus.BOARDED
                    ):
                        pickup_time = timezone.now()

                    if attendance:

                        attendance.pickup_status = pickup_status

                        if pickup_time:
                            attendance.pickup_time = pickup_time

                        if remarks is not None:
                            attendance.remarks = remarks

                        attendance.save(
                            update_fields=[
                                "pickup_status",
                                "pickup_time",
                                "remarks",
                                "updated_at",
                            ]
                        )

                    else:

                        attendance = (
                            TripAttendance.objects.create(
                                school=school,
                                branch=trip.branch,
                                trip=trip,
                                student=student,
                                pickup_status=pickup_status,
                                pickup_time=pickup_time,
                                drop_status=(
                                    TripAttendance
                                    .DropStatus
                                    .PENDING
                                ),
                                remarks=remarks,
                            )
                        )

                    created_attendance.append({
                        "id": str(attendance.id),
                        "student_id": str(student.id),
                        "pickup_status": (
                            attendance.pickup_status
                        ),
                        "pickup_time": (
                            attendance.pickup_time
                        ),
                    })

            # =========================================================
            # LOG
            # =========================================================

            application_logger.info(
                "trip_attendance_created",
                user_id=str(request.user.id),
                trip_id=str(trip.id),
                stop_id=str(stop.id),
                stop_status=stop_status,
                students_count=len(created_attendance),
            )

            # =========================================================
            # RESPONSE
            # =========================================================

            data = {
                "trip_id": str(trip.id),
                "stop_id": str(stop.id),
                "stop_status": trip_stop_status.status,
                "reached_time": (
                    trip_stop_status.reached_time
                ),
                "students": created_attendance,
            }

            return CustomResponse.successResponse(
                data=data,
                description=(
                    "Trip stop and student attendance "
                    "processed successfully."
                ),
            )

        except ValueError as e:

            application_logger.warning(
                "trip_attendance_validation_failed",
                user_id=str(request.user.id),
                trip_id=str(trip_id),
                stop_id=str(stop_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e)
            )

        except Exception as e:

            application_logger.exception(
                "trip_attendance_request_failed",
                user_id=str(request.user.id),
                trip_id=str(trip_id),
                stop_id=str(stop_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Failed to process trip attendance."
            )


class TripAttendanceListAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "trip.attendance.view"

    def get(self, request):

        school = request.school

        trip_id = request.GET.get("trip_id")
        student_id = request.GET.get("student_id")
        pickup_status = request.GET.get("pickup_status")
        drop_status = request.GET.get("drop_status")
        search = request.GET.get("search", "").strip()

        application_logger.info(
            "trip_attendance_list_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            trip_id=trip_id,
            student_id=student_id,
        )

        if school is None:

            application_logger.warning(
                "trip_attendance_list_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        try:

            attendances = TripAttendance.objects.select_related(
                "branch",
                "trip",
                "trip__vehicle_assignment",
                "trip__vehicle_assignment__vehicle",
                "trip__vehicle_assignment__route",
                "student",
            ).filter(
                school=school,
            )

            if trip_id:

                attendances = attendances.filter(
                    trip_id=trip_id,
                )

            if student_id:

                attendances = attendances.filter(
                    student_id=student_id,
                )

            if pickup_status:

                attendances = attendances.filter(
                    pickup_status=pickup_status,
                )

            if drop_status:

                attendances = attendances.filter(
                    drop_status=drop_status,
                )

            if search:

                attendances = attendances.filter(
                    Q(student__name__icontains=search)
                    | Q(student__admission_number__icontains=search)
                    | Q(
                        trip__vehicle_assignment__vehicle__vehicle_number__icontains=search
                    )
                    | Q(
                        trip__vehicle_assignment__route__route_name__icontains=search
                    )
                )

            attendances = attendances.order_by(
                "-trip__trip_date",
                "student__name",
            )

            data = []

            for attendance in attendances:

                data.append({

                    "id": str(attendance.id),

                    "student": {
                        "id": str(attendance.student.id),
                        "name": attendance.student.name,
                        "admission_number": attendance.student.admission_number,
                    },

                    "trip": {
                        "id": str(attendance.trip.id),
                        "trip_date": attendance.trip.trip_date,
                        "shift": attendance.trip.shift,
                    },

                    "vehicle": {
                        "id": str(attendance.trip.vehicle_assignment.vehicle.id),
                        "vehicle_number": attendance.trip.vehicle_assignment.vehicle.vehicle_number,
                    },

                    "route": {
                        "id": str(attendance.trip.vehicle_assignment.route.id),
                        "route_name": attendance.trip.vehicle_assignment.route.route_name,
                    },

                    "pickup_status": attendance.pickup_status,
                    "pickup_status_display": attendance.get_pickup_status_display(),
                    "pickup_time": attendance.pickup_time,

                    "drop_status": attendance.drop_status,
                    "drop_status_display": attendance.get_drop_status_display(),
                    "drop_time": attendance.drop_time,

                    "remarks": attendance.remarks,

                    "created_at": attendance.created_at,
                    "updated_at": attendance.updated_at,
                })

        except Exception as e:

            application_logger.exception(
                "trip_attendance_list_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "trip_attendance_list_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            returned_count=len(data),
        )

        return CustomResponse.successResponse(
            description="Trip attendance fetched successfully.",
            total=len(data),
            data=data,
        )


class UpdateTripAttendanceAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "trip.attendance.update"

    def put(self, request, attendance_id):

        school = request.school

        application_logger.info(
            "trip_attendance_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            attendance_id=str(attendance_id),
        )

        if school is None:

            application_logger.warning(
                "trip_attendance_update_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        try:

            attendance = (
                TripAttendance.objects
                .select_related(
                    "trip",
                    "trip__vehicle_assignment",
                    "student",
                    "branch",
                )
                .filter(
                    id=attendance_id,
                    school=school,
                )
                .first()
            )

            if attendance is None:

                application_logger.warning(
                    "trip_attendance_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    attendance_id=str(attendance_id),
                    reason="attendance_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Trip attendance not found.",
                    status_code=404,
                )

            # ---------------------------------------------------------
            # Branch
            # ---------------------------------------------------------

            branch = attendance.branch

            if "branch_id" in request.data:

                branch_id = request.data.get("branch_id")

                if branch_id:

                    branch = (
                        Branch.objects
                        .filter(
                            id=branch_id,
                            school=school,
                        )
                        .first()
                    )

                    if branch is None:

                        application_logger.warning(
                            "trip_attendance_update_failed",
                            requested_by=str(request.user.id),
                            school_id=str(school.id),
                            branch_id=branch_id,
                            reason="branch_not_found",
                        )

                        return CustomResponse.errorResponse(
                            description="Branch not found.",
                            status_code=404,
                        )

                else:
                    branch = None

            # ---------------------------------------------------------
            # Pickup Status
            # ---------------------------------------------------------

            if "pickup_status" in request.data:

                pickup_status = request.data.get(
                    "pickup_status"
                )

                if pickup_status not in (
                    TripAttendance.PickupStatus.values
                ):

                    return CustomResponse.errorResponse(
                        description="Invalid pickup status."
                    )

                attendance.pickup_status = pickup_status

                # Automatically set pickup time
                if pickup_status == TripAttendance.PickupStatus.BOARDED:

                    attendance.pickup_time = timezone.now()

                elif pickup_status in [
                    TripAttendance.PickupStatus.PENDING,
                    TripAttendance.PickupStatus.ABSENT,
                    TripAttendance.PickupStatus.NO_SHOW,
                ]:

                    # Only clear if explicitly changing away
                    # from BOARDED
                    if "pickup_time" not in request.data:
                        attendance.pickup_time = None

            # ---------------------------------------------------------
            # Drop Status
            # ---------------------------------------------------------

            if "drop_status" in request.data:

                drop_status = request.data.get(
                    "drop_status"
                )

                if drop_status not in (
                    TripAttendance.DropStatus.values
                ):

                    return CustomResponse.errorResponse(
                        description="Invalid drop status."
                    )

                attendance.drop_status = drop_status

                # Automatically set drop time
                if drop_status == TripAttendance.DropStatus.DROPPED:

                    attendance.drop_time = timezone.now()

                elif drop_status in [
                    TripAttendance.DropStatus.PENDING,
                    TripAttendance.DropStatus.NOT_DROPPED,
                ]:

                    if "drop_time" not in request.data:
                        attendance.drop_time = None

            # ---------------------------------------------------------
            # Explicit Times
            # ---------------------------------------------------------

            if "pickup_time" in request.data:

                attendance.pickup_time = request.data.get(
                    "pickup_time"
                )

            if "drop_time" in request.data:

                attendance.drop_time = request.data.get(
                    "drop_time"
                )

            # ---------------------------------------------------------
            # Remarks
            # ---------------------------------------------------------

            if "remarks" in request.data:

                attendance.remarks = request.data.get(
                    "remarks"
                )

            attendance.branch = branch

            # ---------------------------------------------------------
            # Save
            # ---------------------------------------------------------

            with transaction.atomic():

                attendance.save()

        except Exception as e:

            application_logger.exception(
                "trip_attendance_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                attendance_id=str(attendance_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Failed to update trip attendance.",
            )

        application_logger.info(
            "trip_attendance_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            attendance_id=str(attendance.id),
        )

        return CustomResponse.successResponse(
            description="Trip attendance updated successfully.",
            data={
                "id": str(attendance.id)


            },
        )


class UpdateTripStopStatusAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        HasPermission,
    ]

    required_permission = "trip.attendance.update"

    def put(self, request, stop_status_id):

        school = request.school

        if not school:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        try:

            stop_status = (
                TripStopStatus.objects
                .select_related(
                    "trip",
                    "stop",
                    "branch",
                )
                .filter(
                    id=stop_status_id,
                    school=school,
                )
                .first()
            )

            if not stop_status:

                return CustomResponse.errorResponse(
                    description="Trip stop status not found.",
                    status_code=404,
                )

            status = request.data.get("status")

            if status not in TripStopStatus.Status.values:

                return CustomResponse.errorResponse(
                    description="Invalid stop status."
                )

            stop_status.status = status

            if status == TripStopStatus.Status.REACHED:
                stop_status.reached_time = timezone.now()
            else:
                stop_status.reached_time = None

            if "remarks" in request.data:
                stop_status.remarks = request.data.get("remarks")

            with transaction.atomic():
                stop_status.save()

            application_logger.info(
                "trip_stop_status_updated",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                stop_status_id=str(stop_status.id),
                trip_id=str(stop_status.trip.id),
                stop_id=str(stop_status.stop.id),
                status=status,
            )

            return CustomResponse.successResponse(
                description="Trip stop status updated successfully.",
                data={
                    "id": str(stop_status.id)
                }

            )

        except Exception as e:

            application_logger.exception(
                "trip_stop_status_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                stop_status_id=str(stop_status_id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Failed to update trip stop status.",
            )

class UpdateLiveLocationAPIView(APIView):

    permission_classes = [IsAuthenticated]

    def post(self, request):

        school = request.school

        application_logger.info(
            "live_location_update_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        if school is None:

            application_logger.warning(
                "live_location_update_failed",
                requested_by=str(request.user.id),
                reason="school_not_found",
            )

            return CustomResponse.errorResponse(
                description="School not found."
            )

        required_fields = [
            "trip_id",
            "latitude",
            "longitude",
        ]

        for field in required_fields:

            if request.data.get(field) in [None, ""]:

                application_logger.warning(
                    "live_location_update_failed",
                    requested_by=str(request.user.id),
                    school_id=str(school.id),
                    field=field,
                    reason="required_field_missing",
                )

                return CustomResponse.errorResponse(
                    description=f"{field} is required."
                )

        trip = Trip.objects.select_related(
            "vehicle_assignment",
            "vehicle_assignment__driver",
            "vehicle_assignment__vehicle",
        ).filter(
            id=request.data.get("trip_id"),
            school=school,
        ).first()

        if trip is None:

            application_logger.warning(
                "live_location_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=request.data.get("trip_id"),
                reason="trip_not_found",
            )

            return CustomResponse.errorResponse(
                description="Trip not found."
            )

        if trip.status != Trip.Status.STARTED:

            application_logger.warning(
                "live_location_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip.id),
                reason="trip_not_started",
            )

            return CustomResponse.errorResponse(
                description="Trip is not active."
            )

        assignment = trip.vehicle_assignment

        if (
            assignment.driver
            and assignment.driver.user != request.user
        ):

            application_logger.warning(
                "live_location_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip.id),
                reason="driver_mismatch",
            )

            return CustomResponse.errorResponse(
                description="You are not assigned to this trip."
            )

        try:

            live_location = update_live_location(
                school=school,
                trip=trip,
                latitude=request.data.get("latitude"),
                longitude=request.data.get("longitude"),
                speed=request.data.get("speed", 0),
                heading=request.data.get("heading"),
                altitude=request.data.get("altitude"),
                accuracy=request.data.get("accuracy"),
                source=request.data.get(
                    "source",
                    LiveLocation.LocationSource.MOBILE,
                ),
                device_timestamp=request.data.get(
                    "device_timestamp",
                ),
            )

        except Exception as e:

            application_logger.exception(
                "live_location_update_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Unable to update live location."
            )

        application_logger.info(
            "live_location_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            trip_id=str(trip.id),
        )

        return CustomResponse.successResponse(
            description="Live location updated successfully.",
            data={
                "trip_id": str(trip.id),
                "latitude": live_location.latitude,
                "longitude": live_location.longitude,
                "speed": live_location.speed,
                "recorded_at": live_location.recorded_at,
            },
        )


class LiveLocationAPIView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request):

        school = request.school

        trip_id = request.GET.get("trip_id")

        application_logger.info(
            "live_location_fetch_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            trip_id=trip_id,
        )

        if school is None:

            return CustomResponse.errorResponse(
                description="School not found."
            )

        if not trip_id:

            return CustomResponse.errorResponse(
                description="trip_id is required."
            )

        trip = Trip.objects.filter(
            id=trip_id,
            school=school,
        ).first()

        if trip is None:

            application_logger.warning(
                "live_location_fetch_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=trip_id,
                reason="trip_not_found",
            )

            return CustomResponse.errorResponse(
                description="Trip not found."
            )

        live_location = LiveLocation.objects.filter(
            trip=trip,
        ).first()

        if live_location is None:

            application_logger.warning(
                "live_location_fetch_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip.id),
                reason="live_location_not_found",
            )

            return CustomResponse.errorResponse(
                description="Live location not available."
            )

        application_logger.info(
            "live_location_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            trip_id=str(trip.id),
        )

        return CustomResponse.successResponse(
            description="Live location fetched successfully.",
            data={
                "trip": {
                    "id": str(trip.id),
                    "trip_date": trip.trip_date,
                    "shift": trip.shift,
                    "status": trip.status,
                },
                "vehicle": {
                    "id": str(trip.vehicle_assignment.vehicle.id),
                    "vehicle_number": trip.vehicle_assignment.vehicle.vehicle_number,
                },
                "route": {
                    "id": str(trip.vehicle_assignment.route.id),
                    "route_name": trip.vehicle_assignment.route.route_name,
                },
                "driver": {
                    "id": str(trip.vehicle_assignment.driver.id),
                    "name": trip.vehicle_assignment.driver.name,
                    "mobile": trip.vehicle_assignment.driver.mobile,
                },
                "location": {
                    "latitude": live_location.latitude,
                    "longitude": live_location.longitude,
                    "speed": live_location.speed,
                    "heading": live_location.heading,
                    "altitude": live_location.altitude,
                    "accuracy": live_location.accuracy,
                    "source": live_location.source,
                    "device_timestamp": live_location.device_timestamp,
                    "recorded_at": live_location.recorded_at,
                },
            },
        )



class LocationHistoryAPIView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request):

        school = request.school

        trip_id = request.GET.get("trip_id")
        start_time = request.GET.get("start_time")
        end_time = request.GET.get("end_time")

        application_logger.info(
            "location_history_fetch_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            trip_id=trip_id,
        )

        if school is None:

            return CustomResponse.errorResponse(
                description="School not found."
            )

        if not trip_id:

            return CustomResponse.errorResponse(
                description="trip_id is required."
            )

        trip = Trip.objects.filter(
            id=trip_id,
            school=school,
        ).first()

        if trip is None:

            application_logger.warning(
                "location_history_fetch_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=trip_id,
                reason="trip_not_found",
            )

            return CustomResponse.errorResponse(
                description="Trip not found."
            )

        queryset = LocationHistory.objects.filter(
            trip=trip,
        )

        if start_time:

            queryset = queryset.filter(
                recorded_at__gte=start_time,
            )

        if end_time:

            queryset = queryset.filter(
                recorded_at__lte=end_time,
            )

        queryset = queryset.order_by(
            "recorded_at",
        )

        data = []

        for location in queryset:

            data.append({
                "id": str(location.id),
                "latitude": location.latitude,
                "longitude": location.longitude,
                "speed": location.speed,
                "heading": location.heading,
                "altitude": location.altitude,
                "accuracy": location.accuracy,
                "source": location.source,
                "device_timestamp": location.device_timestamp,
                "recorded_at": location.recorded_at,
            })

        application_logger.info(
            "location_history_fetched",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            trip_id=str(trip.id),
            total_count=len(data),
        )

        return CustomResponse.successResponse(
            description="Location history fetched successfully.",
            total=len(data),
            data={
                "trip": {
                    "id": str(trip.id),
                    "trip_date": trip.trip_date,
                    "shift": trip.shift,
                    "status": trip.status,
                },
                "locations": data,
            },
        )

class StartTripAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "trip.start"

    def post(self, request, trip_id):

        school = request.school

        application_logger.info(
            "trip_start_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            trip_id=str(trip_id),
        )

        if school is None:

            return CustomResponse.errorResponse(
                description="School not found."
            )

        trip = Trip.objects.select_related(
            "vehicle_assignment",
        ).filter(
            id=trip_id,
            school=school,
        ).first()

        if trip is None:

            application_logger.warning(
                "trip_start_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip_id),
                reason="trip_not_found",
            )

            return CustomResponse.errorResponse(
                description="Trip not found."
            )

        if trip.status != Trip.Status.SCHEDULED:

            application_logger.warning(
                "trip_start_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip.id),
                reason="trip_already_started",
            )

            return CustomResponse.errorResponse(
                description="Trip has already been started."
            )

        try:

            with transaction.atomic():

                trip.status = Trip.Status.STARTED
                trip.actual_start_time = timezone.now()

                if request.data.get("start_odometer"):

                    trip.start_odometer = request.data.get(
                        "start_odometer"
                    )

                trip.save(
                    update_fields=[
                        "status",
                        "actual_start_time",
                        "start_odometer",
                        "updated_at",
                    ]
                )

                TripEvent.objects.create(
                    school=school,
                    branch=trip.branch,
                    trip=trip,
                    event_type=TripEvent.EventType.TRIP_STARTED,
                    event_time=timezone.now(),
                    remarks="Trip started.",
                )

        except Exception as e:

            application_logger.exception(
                "trip_start_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "trip_started",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            trip_id=str(trip.id),
        )

        return CustomResponse.successResponse(
            description="Trip started successfully.",
            data={
                "trip_id": str(trip.id),
                "status": trip.status,
                "actual_start_time": trip.actual_start_time,
                "start_odometer": trip.start_odometer,
            },
        )


class EndTripAPIView(APIView):

    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "trip.end"

    def post(self, request, trip_id):

        school = request.school

        application_logger.info(
            "trip_end_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
            trip_id=str(trip_id),
        )

        if school is None:

            return CustomResponse.errorResponse(
                description="School not found."
            )

        trip = Trip.objects.select_related(
            "vehicle_assignment",
        ).filter(
            id=trip_id,
            school=school,
        ).first()

        if trip is None:

            application_logger.warning(
                "trip_end_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip_id),
                reason="trip_not_found",
            )

            return CustomResponse.errorResponse(
                description="Trip not found."
            )

        if trip.status != Trip.Status.STARTED:

            application_logger.warning(
                "trip_end_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip.id),
                reason="trip_not_started",
            )

            return CustomResponse.errorResponse(
                description="Trip is not in progress."
            )

        end_odometer = request.data.get("end_odometer")

        try:

            with transaction.atomic():

                trip.actual_end_time = timezone.now()
                trip.status = Trip.Status.COMPLETED

                if end_odometer is not None:

                    end_odometer = int(end_odometer)

                    if (
                        trip.start_odometer is not None
                        and end_odometer < trip.start_odometer
                    ):

                        return CustomResponse.errorResponse(
                            description="End odometer cannot be less than start odometer."
                        )

                    trip.end_odometer = end_odometer

                    if trip.start_odometer is not None:

                        trip.total_distance = (
                            end_odometer
                            - trip.start_odometer
                        )

                if "remarks" in request.data:
                    trip.remarks = request.data.get("remarks")

                trip.save(
                    update_fields=[
                        "actual_end_time",
                        "end_odometer",
                        "total_distance",
                        "status",
                        "remarks",
                        "updated_at",
                    ]
                )

                TripEvent.objects.create(
                    school=school,
                    branch=trip.branch,
                    trip=trip,
                    event_type=TripEvent.EventType.TRIP_COMPLETED,
                    event_time=timezone.now(),
                    remarks="Trip completed.",
                )

        except Exception as e:

            application_logger.exception(
                "trip_end_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                trip_id=str(trip.id),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description=str(e),
            )

        application_logger.info(
            "trip_completed",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            trip_id=str(trip.id),
        )

        return CustomResponse.successResponse(
            description="Trip completed successfully.",
            data={
                "trip_id": str(trip.id),
                "status": trip.status,
                "actual_end_time": trip.actual_end_time,
                "start_odometer": trip.start_odometer,
                "end_odometer": trip.end_odometer,
                "total_distance": trip.total_distance,
            },
        )



class CreateTransportFeeRuleAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "transport_fee_rule.create"

    def post(self, request):
        try:
            school = request.school

            if school is None:
                return CustomResponse.errorResponse(
                    description="School not found."
                )

            name = request.data.get("name")
            academic_year_id = request.data.get("academic_year_id")
            fee_type_id = request.data.get("fee_type_id")
            route_id = request.data.get("route_id")
            stop_id = request.data.get("stop_id")
            billing_model = request.data.get("billing_model")
            amount = request.data.get("amount")
            is_active = request.data.get("is_active", True)

            # ---------------------------------------------------------
            # Required fields
            # ---------------------------------------------------------
            required_fields = {
                "name": name,
                "academic_year_id": academic_year_id,
                "fee_type_id": fee_type_id,
                "route_id": route_id,
                "billing_model": billing_model,
                "amount": amount,
            }

            missing_fields = [
                field
                for field, value in required_fields.items()
                if value in [None, ""]
            ]

            if missing_fields:
                return CustomResponse.errorResponse(
                    description=f"Required fields missing: {', '.join(missing_fields)}."
                )

            # ---------------------------------------------------------
            # UUID validation
            # ---------------------------------------------------------
            import uuid

            uuid_fields = {
                "academic_year_id": academic_year_id,
                "fee_type_id": fee_type_id,
                "route_id": route_id,
            }

            if stop_id:
                uuid_fields["stop_id"] = stop_id

            for field_name, value in uuid_fields.items():
                try:
                    uuid.UUID(str(value))
                except (ValueError, TypeError, AttributeError):
                    return CustomResponse.errorResponse(
                        description=f"Invalid {field_name}."
                    )

            # ---------------------------------------------------------
            # Billing model validation
            # ---------------------------------------------------------
            valid_billing_models = {
                value for value, label in TransportFeeRule.BillingModel.choices
            }

            if billing_model not in valid_billing_models:
                return CustomResponse.errorResponse(
                    description="Invalid billing model."
                )

            # ---------------------------------------------------------
            # Amount validation
            # ---------------------------------------------------------
            try:
                amount = Decimal(str(amount))
            except (InvalidOperation, ValueError, TypeError):
                return CustomResponse.errorResponse(
                    description="Invalid amount."
                )

            if amount <= 0:
                return CustomResponse.errorResponse(
                    description="Amount must be greater than zero."
                )

            # ---------------------------------------------------------
            # Academic Year
            # ---------------------------------------------------------
            academic_year = AcademicYear.objects.filter(
                id=academic_year_id,
                school=school,
            ).first()

            if academic_year is None:
                return CustomResponse.errorResponse(
                    description="Academic year not found."
                )

            # ---------------------------------------------------------
            # Fee Type
            # ---------------------------------------------------------
            fee_type = FeeType.objects.filter(
                id=fee_type_id,
                school=school,
                academic_year=academic_year,
                is_active=True,
            ).first()

            if fee_type is None:
                return CustomResponse.errorResponse(
                    description="Fee type not found."
                )

            if not fee_type.is_transport:
                return CustomResponse.errorResponse(
                    description="Selected fee type is not a transport fee type."
                )

            # ---------------------------------------------------------
            # Route
            # ---------------------------------------------------------
            route = Route.objects.filter(
                id=route_id,
                school=school,
            ).first()

            if route is None:
                return CustomResponse.errorResponse(
                    description="Route not found."
                )

            # ---------------------------------------------------------
            # Stop - optional
            # ---------------------------------------------------------
            stop = None

            if stop_id:
                stop = Stop.objects.filter(
                    id=stop_id,
                    school=school,
                ).first()

                if stop is None:
                    return CustomResponse.errorResponse(
                        description="Stop not found."
                    )

                # If Stop has a route relation, validate it.
                if hasattr(stop, "route_id") and stop.route_id != route.id:
                    return CustomResponse.errorResponse(
                        description="Selected stop does not belong to the selected route."
                    )
            # Check duplicate transport fee rule
            duplicate_rule = TransportFeeRule.objects.filter(
                school=school,
                academic_year=academic_year,
                fee_type=fee_type,
                route=route,
                stop=stop,
                billing_model=billing_model,
            ).exists()

            if duplicate_rule:
                return CustomResponse.errorResponse(
                    description=(
                        "A transport fee rule already exists for this "
                        "academic year, fee type, route, stop and billing model."
                    )
                )

            # ---------------------------------------------------------
            # Create
            # ---------------------------------------------------------
            try:
                with transaction.atomic():

                    transport_fee_rule = TransportFeeRule.objects.create(
                        school=school,
                        academic_year=academic_year,
                        name=name.strip(),
                        fee_type=fee_type,
                        route=route,
                        stop=stop,
                        billing_model=billing_model,
                        amount=amount,
                        is_active=is_active,
                        created_by=request.user,
                    )

                application_logger.info(
                    "Transport fee rule created successfully. "
                    "rule_id=%s school_id=%s name=%s",
                    transport_fee_rule.id,
                    school.id,
                    transport_fee_rule.name,
                )

                return CustomResponse.successResponse(
                    description="Transport fee rule created successfully.",
                    data={
                        "id": str(transport_fee_rule.id),
                        "name": transport_fee_rule.name,
                        "academic_year": {
                            "id": str(academic_year.id),
                            "name": academic_year.name,
                        },
                        "fee_type": {
                            "id": str(fee_type.id),
                            "name": fee_type.name,
                            "is_transport": fee_type.is_transport,
                        },
                        "route": {
                            "id": str(route.id),
                            "name": route.route_name,
                        },
                        "stop": (
                            {
                                "id": str(stop.id),
                                "name": stop.stop_name,
                            }
                            if stop
                            else None
                        ),
                        "billing_model": transport_fee_rule.billing_model,
                        # "billing_model_label": transport_fee_rule.get_billing_model_display(),
                        "amount": str(transport_fee_rule.amount),
                        "is_active": transport_fee_rule.is_active,
                    },
                )

            except Exception as exc:
                application_logger.exception(
                    "Error creating transport fee rule: %s",
                    exc,
                )

                return CustomResponse.errorResponse(
                    description="Failed to create transport fee rule."
                )
        except Exception as e:
            application_logger.exception(
                "Error creating transport fee rule: %s",
            )

class TransportFeeRuleListAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "transport_fee_rule.view"

    def get(self, request):
        try:
            school = request.school

            if school is None:
                return CustomResponse.errorResponse(
                    description="School not found."
                )

            academic_year_id = request.GET.get("academic_year_id")
            fee_type_id = request.GET.get("fee_type_id")
            route_id = request.GET.get("route_id")
            stop_id = request.GET.get("stop_id")
            billing_model = request.GET.get("billing_model")
            is_active = request.GET.get("is_active")
            search = request.GET.get("search")

            rules = (
                TransportFeeRule.objects
                .filter(school=school)
                .select_related(
                    "academic_year",
                    "fee_type",
                    "route",
                    "stop",
                )
                .order_by("-created_at")
            )

            # ---------------------------------------------------------
            # Filters
            # ---------------------------------------------------------
            if academic_year_id:
                rules = rules.filter(
                    academic_year_id=academic_year_id
                )

            if fee_type_id:
                rules = rules.filter(
                    fee_type_id=fee_type_id
                )

            if route_id:
                rules = rules.filter(
                    route_id=route_id
                )

            if stop_id:
                rules = rules.filter(
                    stop_id=stop_id
                )

            if billing_model:
                rules = rules.filter(
                    billing_model=billing_model
                )

            if is_active is not None:
                if str(is_active).lower() in ["true", "1"]:
                    rules = rules.filter(is_active=True)

                elif str(is_active).lower() in ["false", "0"]:
                    rules = rules.filter(is_active=False)

            if search:
                rules = rules.filter(
                    name__icontains=search
                )

            # ---------------------------------------------------------
            # Pagination
            # ---------------------------------------------------------
            paginator = CustomPageNumberPagination()
            paginated_rules = paginator.paginate_queryset(
                rules,
                request
            )

            data = []

            for rule in paginated_rules:
                data.append({
                    "id": str(rule.id),
                    "name": rule.name,

                    "academic_year": {
                        "id": str(rule.academic_year.id),
                        "name": rule.academic_year.name,
                    },

                    "fee_type": {
                        "id": str(rule.fee_type.id),
                        "name": rule.fee_type.name,
                        "is_transport": rule.fee_type.is_transport,
                    },

                    "route": {
                        "id": str(rule.route.id),
                        "name": rule.route.route_name,
                    },

                    "stop": (
                        {
                            "id": str(rule.stop.id),
                            "name": rule.stop.stop_name,
                        }
                        if rule.stop
                        else None
                    ),

                    "billing_model": rule.billing_model,
                    "billing_model_label": rule.get_billing_model_display(),

                    "amount": str(rule.amount),

                    "is_active": rule.is_active,

                    "created_at": rule.created_at,
                    "updated_at": rule.updated_at,
                })

            return paginator.get_paginated_response(
                data
            )
        except Exception as e:
            application_logger.exception(
                "Error getting transport fee rule: %s",
            )

class UpdateTransportFeeRuleAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "transport_fee_rule.update"

    def put(self, request, rule_id):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        import uuid

        try:
            uuid.UUID(str(rule_id))
        except (ValueError, TypeError, AttributeError):
            return CustomResponse.errorResponse(
                description="Invalid transport fee rule ID."
            )

        rule = (
            TransportFeeRule.objects
            .filter(
                id=rule_id,
                school=school,
            )
            .select_related(
                "academic_year",
                "fee_type",
                "route",
                "stop",
            )
            .first()
        )

        if rule is None:
            return CustomResponse.errorResponse(
                description="Transport fee rule not found."
            )

        name = request.data.get("name")
        academic_year_id = request.data.get("academic_year_id")
        fee_type_id = request.data.get("fee_type_id")
        route_id = request.data.get("route_id")
        stop_id = request.data.get("stop_id")
        billing_model = request.data.get("billing_model")
        amount = request.data.get("amount")
        is_active = request.data.get("is_active")

        # ---------------------------------------------------------
        # Name
        # ---------------------------------------------------------
        if name is not None:
            name = str(name).strip()

            if not name:
                return CustomResponse.errorResponse(
                    description="Name cannot be empty."
                )

            rule.name = name

        # ---------------------------------------------------------
        # Academic Year
        # ---------------------------------------------------------
        if academic_year_id:

            academic_year = AcademicYear.objects.filter(
                id=academic_year_id,
                school=school,
            ).first()

            if academic_year is None:
                return CustomResponse.errorResponse(
                    description="Academic year not found."
                )

            rule.academic_year = academic_year

        # ---------------------------------------------------------
        # Fee Type
        # ---------------------------------------------------------
        if fee_type_id:

            fee_type = FeeType.objects.filter(
                id=fee_type_id,
                school=school,
                is_active=True,
            ).first()

            if fee_type is None:
                return CustomResponse.errorResponse(
                    description="Fee type not found."
                )

            if not fee_type.is_transport:
                return CustomResponse.errorResponse(
                    description="Selected fee type is not a transport fee type."
                )

            rule.fee_type = fee_type

        # ---------------------------------------------------------
        # Route
        # ---------------------------------------------------------
        if route_id:

            route = Route.objects.filter(
                id=route_id,
                school=school,
                is_active=True,
            ).first()

            if route is None:
                return CustomResponse.errorResponse(
                    description="Route not found."
                )

            rule.route = route

        # ---------------------------------------------------------
        # Stop
        # ---------------------------------------------------------
        if "stop_id" in request.data:

            if stop_id:

                stop = Stop.objects.filter(
                    id=stop_id,
                    school=school,
                    is_active=True,
                ).first()

                if stop is None:
                    return CustomResponse.errorResponse(
                        description="Stop not found."
                    )

                if (
                    hasattr(stop, "route_id")
                    and stop.route_id != rule.route_id
                ):
                    return CustomResponse.errorResponse(
                        description="Selected stop does not belong to the selected route."
                    )

                rule.stop = stop

            else:
                rule.stop = None

        # ---------------------------------------------------------
        # Billing Model
        # ---------------------------------------------------------
        if billing_model:

            valid_billing_models = {
                value
                for value, label
                in TransportFeeRule.BillingModel.choices
            }

            if billing_model not in valid_billing_models:
                return CustomResponse.errorResponse(
                    description="Invalid billing model."
                )

            rule.billing_model = billing_model

        # ---------------------------------------------------------
        # Amount
        # ---------------------------------------------------------
        if amount is not None:

            try:
                amount = Decimal(str(amount))
            except (InvalidOperation, ValueError, TypeError):
                return CustomResponse.errorResponse(
                    description="Invalid amount."
                )

            if amount <= 0:
                return CustomResponse.errorResponse(
                    description="Amount must be greater than zero."
                )

            rule.amount = amount

        # ---------------------------------------------------------
        # Active Status
        # ---------------------------------------------------------
        if is_active is not None:

            if isinstance(is_active, bool):
                rule.is_active = is_active

            elif str(is_active).lower() in ["true", "1"]:
                rule.is_active = True

            elif str(is_active).lower() in ["false", "0"]:
                rule.is_active = False

            else:
                return CustomResponse.errorResponse(
                    description="Invalid is_active value."
                )

        try:
            rule.updated_by = request.user
            rule.save()

            application_logger.info(
                "Transport fee rule updated successfully. "
                "rule_id=%s school_id=%s",
                rule.id,
                school.id,
            )

            return CustomResponse.successResponse(
                description="Transport fee rule updated successfully.",
                data={
                    "id": str(rule.id),
                    "name": rule.name,
                    "academic_year_id": str(rule.academic_year_id),
                    "fee_type_id": str(rule.fee_type_id),
                    "route_id": str(rule.route_id),
                    "stop_id": (
                        str(rule.stop_id)
                        if rule.stop_id
                        else None
                    ),
                    "billing_model": rule.billing_model,
                    "billing_model_label": rule.get_billing_model_display(),
                    "amount": str(rule.amount),
                    "is_active": rule.is_active,
                },
            )

        except Exception as exc:
            application_logger.exception(
                "Error updating transport fee rule: %s",
                exc,
            )

            return CustomResponse.errorResponse(
                description="Failed to update transport fee rule."
            )

class DeleteTransportFeeRuleAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "transport_fee_rule.delete"

    def delete(self, request, rule_id):
        school = request.school

        if school is None:
            return CustomResponse.errorResponse(
                description="School not found."
            )

        import uuid

        try:
            uuid.UUID(str(rule_id))
        except (ValueError, TypeError, AttributeError):
            return CustomResponse.errorResponse(
                description="Invalid transport fee rule ID."
            )

        rule = TransportFeeRule.objects.filter(
            id=rule_id,
            school=school,
        ).first()

        if rule is None:
            return CustomResponse.errorResponse(
                description="Transport fee rule not found."
            )

        try:
            rule.delete()

            application_logger.info(
                "Transport fee rule deleted successfully. "
                "rule_id=%s school_id=%s",
                rule.id,
                school.id,
            )

            return CustomResponse.successResponse(
                description="Transport fee rule deleted successfully.",
                data={
                    "id": str(rule.id)
                },
            )

        except Exception as exc:
            application_logger.exception(
                "Error deleting transport fee rule: %s",
                exc,
            )

            return CustomResponse.errorResponse(
                description="Failed to delete transport fee rule."
            )



from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_time
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.school.models.school import AcademicYear, Staff
from apps.transport.models import (
    RouteStop,
    StudentTransport,
    Trip,
    TripAttendance,
    TripEvent,
    TripSchedule,
    TripStopStatus,
    VehicleAssignment,
)
from shared.helpers.family_zone import parse_uuid
from shared.mixins import CustomResponse
from shared.permissions import HasPermission
from shared.utils.logger import application_logger

SCHOOL_TIME_ZONE = ZoneInfo("Asia/Kolkata")
START_WINDOW_MINUTES = 60          # driver may start up to 60 min early
VALID_WEEKDAYS = {1, 2, 3, 4, 5, 6, 7}


# =====================================================================
# HELPERS
# =====================================================================
def school_now():
    return timezone.now().astimezone(SCHOOL_TIME_ZONE)


def school_today():
    return school_now().date()


def get_school_driver(request):
    return Staff.objects.filter(
        user=request.user,
        school=request.school,
        staff_type=Staff.StaffType.DRIVER,
        status=Staff.Status.ACTIVE,
    ).first()


def ordered_route_stops(route, direction):
    """PICKUP = stop_order ASC (home -> school), DROP = DESC (school -> home)."""
    order = "stop_order" if direction == TripSchedule.Direction.PICKUP else "-stop_order"
    return RouteStop.objects.select_related("stop").filter(route=route).order_by(order)


def stop_time(route_stop, direction):
    return route_stop.pickup_time if direction == TripSchedule.Direction.PICKUP else route_stop.drop_time


def schedule_students(schedule):
    """
    Students who ride this schedule.
    1. students linked directly (pickup_schedule / drop_schedule)
    2. fallback for old data: students on the same vehicle assignment with
       no schedule linked yet and a matching trip_type
    """
    base = StudentTransport.objects.filter(
        school=schedule.school,
        status=StudentTransport.Status.ACTIVE,
    )

    if schedule.direction == TripSchedule.Direction.PICKUP:
        linked = Q(pickup_schedule=schedule)
        fallback = Q(
            pickup_schedule__isnull=True,
            vehicle_assignment=schedule.vehicle_assignment,
            trip_type__in=[StudentTransport.TripType.PICKUP, StudentTransport.TripType.BOTH],
        )
    else:
        linked = Q(drop_schedule=schedule)
        fallback = Q(
            drop_schedule__isnull=True,
            vehicle_assignment=schedule.vehicle_assignment,
            trip_type__in=[StudentTransport.TripType.DROPOFF, StudentTransport.TripType.BOTH],
        )

    return base.filter(linked | fallback).select_related("student")


def parse_working_days(value):
    if value is None:
        return None, None
    if not isinstance(value, list) or not value:
        return None, "working_days must be a non-empty list like [1,2,3,4,5,6]."
    try:
        days = sorted({int(d) for d in value})
    except (TypeError, ValueError):
        return None, "working_days must contain numbers 1-7."
    if not set(days) <= VALID_WEEKDAYS:
        return None, "working_days must contain numbers 1 (Mon) to 7 (Sun)."
    return days, None


def schedule_to_dict(schedule, trip=None):
    va = schedule.vehicle_assignment
    return {
        "id": str(schedule.id),
        "name": schedule.name,
        "shift": schedule.shift,
        "direction": schedule.direction,
        "round_number": schedule.round_number,
        "start_time": schedule.start_time.strftime("%H:%M") if schedule.start_time else None,
        "end_time": schedule.end_time.strftime("%H:%M") if schedule.end_time else None,
        "working_days": schedule.working_days,
        "effective_from": str(schedule.effective_from),
        "effective_to": str(schedule.effective_to) if schedule.effective_to else None,
        "status": schedule.status,
        "remarks": schedule.remarks,
        "academic_year_id": str(schedule.academic_year_id),
        "vehicle_assignment_id": str(va.id),
        "vehicle_id": str(va.vehicle_id),
        "vehicle_number": va.vehicle.vehicle_number,
        "route_id": str(va.route_id),
        "route_name": va.route.route_name,
        "driver_name": va.driver.name if va.driver_id else None,
        "today_trip": (
            {"trip_id": str(trip.id), "status": trip.status}
            if trip else None
        ),
    }


SCHEDULE_SELECT = (
    "vehicle_assignment",
    "vehicle_assignment__vehicle",
    "vehicle_assignment__route",
    "vehicle_assignment__driver",
    "vehicle_assignment__attendant",
)


# =====================================================================
# ADMIN: CREATE SCHEDULE
# =====================================================================
class CreateTripScheduleAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "trip.schedule.create"

    def post(self, request):
        school = request.school
        data = request.data

        application_logger.info(
            "trip_schedule_create_started",
            requested_by=str(request.user.id),
            school_id=str(school.id) if school else None,
        )

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        for field in ("vehicle_assignment_id", "shift", "direction", "start_time", "effective_from"):
            if not data.get(field):
                return CustomResponse.errorResponse(description=f"{field} is required.")

        vehicle_assignment = (
            VehicleAssignment.objects
            .select_related("vehicle", "route")
            .filter(
                id=parse_uuid(data.get("vehicle_assignment_id")),
                school=school,
                status=VehicleAssignment.Status.ACTIVE,
            )
            .first()
        )
        if vehicle_assignment is None:
            return CustomResponse.errorResponse(description="Active vehicle assignment not found.")

        shift = data.get("shift")
        if shift not in TripSchedule.Shift.values:
            return CustomResponse.errorResponse(
                description=f"shift must be one of {TripSchedule.Shift.values}."
            )

        direction = data.get("direction")
        if direction not in TripSchedule.Direction.values:
            return CustomResponse.errorResponse(
                description=f"direction must be one of {TripSchedule.Direction.values}."
            )

        try:
            round_number = int(data.get("round_number", 1))
        except (TypeError, ValueError):
            return CustomResponse.errorResponse(description="round_number must be a number.")
        if not 1 <= round_number <= 5:
            return CustomResponse.errorResponse(description="round_number must be between 1 and 5.")

        start_time = parse_time(str(data.get("start_time")))
        if start_time is None:
            return CustomResponse.errorResponse(description="start_time must be HH:MM.")

        end_time = None
        if data.get("end_time"):
            end_time = parse_time(str(data.get("end_time")))
            if end_time is None or end_time <= start_time:
                return CustomResponse.errorResponse(
                    description="end_time must be HH:MM and after start_time."
                )

        effective_from = parse_date(str(data.get("effective_from")))
        if effective_from is None:
            return CustomResponse.errorResponse(description="effective_from must be YYYY-MM-DD.")

        effective_to = None
        if data.get("effective_to"):
            effective_to = parse_date(str(data.get("effective_to")))
            if effective_to is None or effective_to < effective_from:
                return CustomResponse.errorResponse(
                    description="effective_to must be YYYY-MM-DD and not before effective_from."
                )

        working_days, error = parse_working_days(data.get("working_days"))
        if error:
            return CustomResponse.errorResponse(description=error)

        if data.get("academic_year_id"):
            academic_year = AcademicYear.objects.filter(
                id=parse_uuid(data.get("academic_year_id")), school=school,
            ).first()
        else:
            academic_year = AcademicYear.objects.filter(
                school=school,
                status=AcademicYear.Status.ACTIVE,
                start_date__lte=effective_from,
                end_date__gte=effective_from,
            ).first()
        if academic_year is None:
            return CustomResponse.errorResponse(description="Academic year not found.")

        clash = TripSchedule.objects.filter(
            school=school,
            vehicle_assignment__vehicle=vehicle_assignment.vehicle,
            status=TripSchedule.Status.ACTIVE,
            start_time=start_time,
        ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=effective_from)).first()
        if clash:
            return CustomResponse.errorResponse(
                description=f"This bus already has schedule '{clash.name}' at {start_time:%H:%M}."
            )

        name = data.get("name") or (
            f"{vehicle_assignment.vehicle.vehicle_number} - "
            f"{TripSchedule.Shift(shift).label} {TripSchedule.Direction(direction).label.split(' ')[0]}"
            f" - Round {round_number}"
        )

        try:
            schedule = TripSchedule.objects.create(
                school=school,
                branch=vehicle_assignment.branch,
                academic_year=academic_year,
                vehicle_assignment=vehicle_assignment,
                name=name[:100],
                shift=shift,
                direction=direction,
                round_number=round_number,
                start_time=start_time,
                end_time=end_time,
                working_days=working_days or [1, 2, 3, 4, 5, 6],
                effective_from=effective_from,
                effective_to=effective_to,
                remarks=data.get("remarks"),
            )
        except IntegrityError:
            return CustomResponse.errorResponse(
                description="Same shift / direction / round already exists for this bus and route."
            )
        except Exception as e:
            application_logger.exception(
                "trip_schedule_create_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                error=str(e),
            )
            return CustomResponse.errorResponse(description="Failed to create schedule.", status=500)

        application_logger.info(
            "trip_schedule_created",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            schedule_id=str(schedule.id),
        )

        schedule = TripSchedule.objects.select_related(*SCHEDULE_SELECT).get(id=schedule.id)
        return CustomResponse.successResponse(
            data=schedule_to_dict(schedule),
            description="Trip schedule created successfully.",
            status=201,
        )


# =====================================================================
# ADMIN: LIST SCHEDULES
# =====================================================================
class TripScheduleListAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "trip.schedule.view"

    def get(self, request):
        school = request.school
        params = request.query_params

        if school is None:
            return CustomResponse.errorResponse(description="School not found.")

        schedules = TripSchedule.objects.select_related(*SCHEDULE_SELECT).filter(school=school)

        filters = {
            "vehicle_assignment_id": "vehicle_assignment_id",
            "vehicle_id": "vehicle_assignment__vehicle_id",
            "route_id": "vehicle_assignment__route_id",
            "driver_id": "vehicle_assignment__driver_id",
        }
        for param, lookup in filters.items():
            if params.get(param):
                value = parse_uuid(params.get(param))
                if value is None:
                    return CustomResponse.errorResponse(description=f"Invalid {param}.")
                schedules = schedules.filter(**{lookup: value})

        for field in ("shift", "direction", "status"):
            if params.get(field):
                schedules = schedules.filter(**{field: params.get(field).upper()})

        schedules = schedules.order_by("start_time", "round_number")

        today = school_today()
        today_trips = {
            t.schedule_id: t
            for t in Trip.objects.filter(schedule__in=schedules, trip_date=today)
        }

        data = [schedule_to_dict(s, today_trips.get(s.id)) for s in schedules]

        return CustomResponse.successResponse(
            data=data,
            total=len(data),
            description="Trip schedules fetched successfully.",
        )


# =====================================================================
# ADMIN: UPDATE / DELETE SCHEDULE
# =====================================================================
class UpdateTripScheduleAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permissions = {
        "PATCH": "trip.schedule.update",
        "DELETE": "trip.schedule.delete",
    }

    def _get(self, request, schedule_id):
        return (
            TripSchedule.objects
            .select_related(*SCHEDULE_SELECT)
            .filter(id=schedule_id, school=request.school)
            .first()
        )

    def patch(self, request, schedule_id):
        schedule = self._get(request, schedule_id)
        if schedule is None:
            return CustomResponse.errorResponse(description="Schedule not found.", status=404)

        data = request.data
        update_fields = []

        if "name" in data:
            if not data.get("name"):
                return CustomResponse.errorResponse(description="name cannot be empty.")
            schedule.name = str(data.get("name"))[:100]
            update_fields.append("name")

        if "start_time" in data:
            value = parse_time(str(data.get("start_time")))
            if value is None:
                return CustomResponse.errorResponse(description="start_time must be HH:MM.")
            schedule.start_time = value
            update_fields.append("start_time")

        if "end_time" in data:
            value = parse_time(str(data.get("end_time"))) if data.get("end_time") else None
            if data.get("end_time") and value is None:
                return CustomResponse.errorResponse(description="end_time must be HH:MM.")
            schedule.end_time = value
            update_fields.append("end_time")

        if schedule.end_time and schedule.end_time <= schedule.start_time:
            return CustomResponse.errorResponse(description="end_time must be after start_time.")

        if "working_days" in data:
            days, error = parse_working_days(data.get("working_days"))
            if error:
                return CustomResponse.errorResponse(description=error)
            schedule.working_days = days
            update_fields.append("working_days")

        if "effective_to" in data:
            value = parse_date(str(data.get("effective_to"))) if data.get("effective_to") else None
            if data.get("effective_to") and (value is None or value < schedule.effective_from):
                return CustomResponse.errorResponse(
                    description="effective_to must be YYYY-MM-DD and not before effective_from."
                )
            schedule.effective_to = value
            update_fields.append("effective_to")

        if "status" in data:
            value = str(data.get("status")).upper()
            if value not in TripSchedule.Status.values:
                return CustomResponse.errorResponse(
                    description=f"status must be one of {TripSchedule.Status.values}."
                )
            schedule.status = value
            update_fields.append("status")

        if "remarks" in data:
            schedule.remarks = data.get("remarks")
            update_fields.append("remarks")

        if not update_fields:
            return CustomResponse.errorResponse(description="Nothing to update.")

        schedule.save(update_fields=update_fields + ["updated_at", "updated_by"])

        application_logger.info(
            "trip_schedule_updated",
            requested_by=str(request.user.id),
            school_id=str(request.school.id),
            schedule_id=str(schedule.id),
            fields=update_fields,
        )

        return CustomResponse.successResponse(
            data=schedule_to_dict(schedule),
            description="Trip schedule updated successfully.",
        )

    def delete(self, request, schedule_id):
        schedule = self._get(request, schedule_id)
        if schedule is None:
            return CustomResponse.errorResponse(description="Schedule not found.", status=404)

        if Trip.objects.filter(schedule=schedule, status=Trip.Status.STARTED).exists():
            return CustomResponse.errorResponse(
                description="A trip from this schedule is running. End it first."
            )

        with transaction.atomic():
            StudentTransport.objects.filter(pickup_schedule=schedule).update(pickup_schedule=None)
            StudentTransport.objects.filter(drop_schedule=schedule).update(drop_schedule=None)
            schedule.is_deleted = True
            schedule.status = TripSchedule.Status.INACTIVE
            schedule.save(update_fields=["is_deleted", "status", "updated_at", "updated_by"])

        application_logger.info(
            "trip_schedule_deleted",
            requested_by=str(request.user.id),
            school_id=str(request.school.id),
            schedule_id=str(schedule.id),
        )
        return CustomResponse.successResponse(description="Trip schedule deleted successfully.")


# =====================================================================
# ADMIN: ASSIGN / REMOVE STUDENTS ON A SCHEDULE
# =====================================================================
class TripScheduleStudentsAPIView(APIView):
    permission_classes = [IsAuthenticated, HasPermission]
    required_permission = "trip.schedule.update"

    def post(self, request, schedule_id):
        school = request.school
        schedule = (
            TripSchedule.objects
            .select_related("vehicle_assignment__route")
            .filter(id=schedule_id, school=school)
            .first()
        )
        if schedule is None:
            return CustomResponse.errorResponse(description="Schedule not found.", status=404)

        ids = request.data.get("student_transport_ids") or []
        action = str(request.data.get("action", "ADD")).upper()

        if not isinstance(ids, list) or not ids:
            return CustomResponse.errorResponse(description="student_transport_ids must be a non-empty list.")
        if action not in ("ADD", "REMOVE"):
            return CustomResponse.errorResponse(description="action must be ADD or REMOVE.")

        uuids = [parse_uuid(i) for i in ids]
        if None in uuids:
            return CustomResponse.errorResponse(description="student_transport_ids has an invalid id.")

        rows = list(
            StudentTransport.objects.select_related("student").filter(
                id__in=uuids, school=school, status=StudentTransport.Status.ACTIVE,
            )
        )
        found = {r.id for r in rows}
        not_found = [str(u) for u in uuids if u not in found]

        field = "pickup_schedule" if schedule.direction == TripSchedule.Direction.PICKUP else "drop_schedule"
        stop_field = "pickup_stop_id" if field == "pickup_schedule" else "drop_stop_id"

        route_stop_ids = set(
            RouteStop.objects.filter(route=schedule.vehicle_assignment.route).values_list("stop_id", flat=True)
        )

        updated, skipped = [], []
        with transaction.atomic():
            for row in rows:
                if action == "ADD":
                    stop_id = getattr(row, stop_field)
                    if stop_id and stop_id not in route_stop_ids:
                        skipped.append({
                            "student_transport_id": str(row.id),
                            "student": str(row.student),
                            "reason": "student's stop is not on this route",
                        })
                        continue
                    setattr(row, field, schedule)
                else:
                    if getattr(row, f"{field}_id") != schedule.id:
                        continue
                    setattr(row, field, None)
                row.save(update_fields=[field, "updated_at", "updated_by"])
                updated.append(str(row.id))

        application_logger.info(
            "trip_schedule_students_updated",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            schedule_id=str(schedule.id),
            action=action,
            updated=len(updated),
            skipped=len(skipped),
            not_found=len(not_found),
        )

        return CustomResponse.successResponse(
            data={
                "updated": updated,
                "skipped": skipped,
                "not_found": not_found,
                "total_students_on_schedule": schedule_students(schedule).count(),
            },
            description=f"{len(updated)} student(s) updated.",
        )


# =====================================================================
# DRIVER: TODAY'S TRIPS
# =====================================================================
class DriverTodayTripsAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        staff = get_school_driver(request)
        if staff is None:
            return CustomResponse.errorResponse(
                description="Active driver profile not found for this user.", status=404,
            )

        now = school_now()
        today = now.date()

        schedules = [
            s for s in (
                TripSchedule.objects
                .select_related(*SCHEDULE_SELECT)
                .filter(
                    school=request.school,
                    status=TripSchedule.Status.ACTIVE,
                    vehicle_assignment__driver=staff,
                    vehicle_assignment__status=VehicleAssignment.Status.ACTIVE,
                )
                .order_by("start_time", "round_number")
            )
            if s.runs_on(today)
        ]

        trips = {
            t.schedule_id: t
            for t in Trip.objects.filter(schedule__in=[s.id for s in schedules], trip_date=today)
        }
        running = Trip.objects.filter(
            school=request.school,
            driver=staff,
            status=Trip.Status.STARTED,
        ).first()

        data = []
        for s in schedules:
            trip = trips.get(s.id)
            start_dt = datetime.combine(today, s.start_time, tzinfo=SCHOOL_TIME_ZONE)
            in_window = now >= start_dt - timedelta(minutes=START_WINDOW_MINUTES)

            item = schedule_to_dict(s, trip)
            item["student_count"] = schedule_students(s).count()
            item["can_start"] = (
                (trip is None or trip.status == Trip.Status.SCHEDULED)
                and running is None
                and in_window
            )
            item["start_allowed_from"] = (
                start_dt - timedelta(minutes=START_WINDOW_MINUTES)
            ).strftime("%H:%M")
            data.append(item)

        return CustomResponse.successResponse(
            data={
                "date": str(today),
                "running_trip_id": str(running.id) if running else None,
                "trips": data,
            },
            total=len(data),
            description="Today's trips fetched successfully.",
        )


# =====================================================================
# DRIVER: START TRIP FROM SCHEDULE
# =====================================================================
class StartScheduledTripAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        school = request.school
        staff = get_school_driver(request)
        if staff is None:
            return CustomResponse.errorResponse(
                description="Active driver profile not found for this user.", status=404,
            )

        schedule_id = parse_uuid(request.data.get("schedule_id"))
        if schedule_id is None:
            return CustomResponse.errorResponse(description="schedule_id is required.")

        is_half_day = bool(request.data.get("is_half_day", False))
        start_odometer = request.data.get("start_odometer")

        now = school_now()
        today = now.date()

        application_logger.info(
            "scheduled_trip_start_requested",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            staff_id=str(staff.id),
            schedule_id=str(schedule_id),
            is_half_day=is_half_day,
        )

        try:
            with transaction.atomic():
                schedule = (
                    TripSchedule.objects
                    .select_for_update(of=("self",))
                    .select_related(*SCHEDULE_SELECT)
                    .filter(id=schedule_id, school=school, status=TripSchedule.Status.ACTIVE)
                    .first()
                )
                if schedule is None:
                    return CustomResponse.errorResponse(description="Schedule not found.", status=404)

                va = schedule.vehicle_assignment
                is_substitute = va.driver_id != staff.id

                if not schedule.runs_on(today):
                    return CustomResponse.errorResponse(description="This trip is not scheduled for today.")

                start_dt = datetime.combine(today, schedule.start_time, tzinfo=SCHOOL_TIME_ZONE)
                if not is_half_day and now < start_dt - timedelta(minutes=START_WINDOW_MINUTES):
                    return CustomResponse.errorResponse(
                        description=(
                            f"Too early. You can start from "
                            f"{(start_dt - timedelta(minutes=START_WINDOW_MINUTES)):%H:%M}."
                        )
                    )

                trip = Trip.objects.filter(schedule=schedule, trip_date=today).first()

                if trip and trip.status == Trip.Status.STARTED:
                    return self._response(trip, schedule, "Trip already running.")

                if trip and trip.status in (Trip.Status.COMPLETED, Trip.Status.CANCELLED):
                    return CustomResponse.errorResponse(
                        description=f"Today's trip is already {trip.status.lower()}."
                    )

                other_running = (
                    Trip.objects
                    .filter(
                        school=school,
                        status=Trip.Status.STARTED,
                    )
                    .filter(Q(vehicle_assignment__vehicle=va.vehicle) | Q(driver=staff))
                    .exclude(id=trip.id if trip else None)
                    .first()
                )
                if other_running:
                    return CustomResponse.errorResponse(
                        description="This bus or driver already has a running trip. End it first.",
                        running_trip_id=str(other_running.id),
                    )

                if trip is None:
                    trip = Trip(
                        school=school,
                        branch=va.branch,
                        vehicle_assignment=va,
                        schedule=schedule,
                        trip_date=today,
                        shift=schedule.shift,
                        scheduled_start_time=schedule.start_time,
                        scheduled_end_time=schedule.end_time,
                    )

                trip.direction = schedule.direction
                trip.round_number = schedule.round_number
                trip.driver = staff
                trip.attendant = va.attendant
                trip.is_half_day = is_half_day
                trip.status = Trip.Status.STARTED
                trip.actual_start_time = timezone.now()
                if start_odometer not in (None, ""):
                    trip.start_odometer = int(start_odometer)
                trip.save()

                existing_stops = set(
                    TripStopStatus.objects.filter(trip=trip).values_list("stop_id", flat=True)
                )
                TripStopStatus.objects.bulk_create([
                    TripStopStatus(
                        school=school,
                        branch=trip.branch,
                        trip=trip,
                        stop=rs.stop,
                    )
                    for rs in ordered_route_stops(va.route, schedule.direction)
                    if rs.stop_id not in existing_stops
                ])

                existing_students = set(
                    TripAttendance.objects.filter(trip=trip).values_list("student_id", flat=True)
                )
                TripAttendance.objects.bulk_create([
                    TripAttendance(
                        school=school,
                        branch=trip.branch,
                        trip=trip,
                        student=st.student,
                    )
                    for st in schedule_students(schedule)
                    if st.student_id not in existing_students
                ])

                TripEvent.objects.create(
                    school=school,
                    branch=trip.branch,
                    trip=trip,
                    event_type=TripEvent.EventType.TRIP_STARTED,
                    event_time=timezone.now(),
                    remarks=(
                        "Trip started"
                        + (" (half day)" if is_half_day else "")
                        + (f" by substitute driver {staff.name}" if is_substitute else "")
                        + "."
                    ),
                )

        except IntegrityError as e:
            application_logger.warning(
                "scheduled_trip_start_conflict",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                schedule_id=str(schedule_id),
                error=str(e),
            )
            return CustomResponse.errorResponse(
                description="This bus already has a running trip or today's trip exists.",
            )
        except (TypeError, ValueError):
            return CustomResponse.errorResponse(description="start_odometer must be a number.")
        except Exception as e:
            application_logger.exception(
                "scheduled_trip_start_failed",
                requested_by=str(request.user.id),
                school_id=str(school.id),
                schedule_id=str(schedule_id),
                error=str(e),
            )
            return CustomResponse.errorResponse(description="Failed to start trip.", status=500)

        application_logger.info(
            "scheduled_trip_started",
            requested_by=str(request.user.id),
            school_id=str(school.id),
            schedule_id=str(schedule.id),
            trip_id=str(trip.id),
            substitute=is_substitute,
        )
        return self._response(trip, schedule, "Trip started successfully.")

    def _response(self, trip, schedule, description):
        route = schedule.vehicle_assignment.route
        statuses = {s.stop_id: s for s in TripStopStatus.objects.filter(trip=trip)}
        stops = []
        for rs in ordered_route_stops(route, schedule.direction):
            st = statuses.get(rs.stop_id)
            expected = stop_time(rs, schedule.direction)
            stops.append({
                "stop_id": str(rs.stop_id),
                "stop_name": rs.stop.stop_name,
                "latitude": rs.stop.latitude,
                "longitude": rs.stop.longitude,
                "expected_time": expected.strftime("%H:%M") if expected else None,
                "status": st.status if st else None,
                "reached_time": st.reached_time if st else None,
            })

        return CustomResponse.successResponse(
            data={
                "trip_id": str(trip.id),
                "schedule_id": str(schedule.id),
                "status": trip.status,
                "direction": trip.direction,
                "shift": trip.shift,
                "round_number": trip.round_number,
                "is_half_day": trip.is_half_day,
                "actual_start_time": trip.actual_start_time,
                "start_odometer": trip.start_odometer,
                "student_count": TripAttendance.objects.filter(trip=trip).count(),
                "stops": stops,
            },
            description=description,
        )