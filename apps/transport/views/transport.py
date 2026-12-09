from django.db.models import Prefetch
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.school.models.school import Student
from apps.transport.models import StudentTransport, LiveLocation, RouteStop, VehicleDocument, Trip, TripStopStatus
from shared.mixins import CustomResponse
from shared.utils.logger import application_logger
from django.utils import timezone



class StudentBusAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        student_id = request.query_params.get("student_id")
        school = None

        try:
            school = request.school

            application_logger.info(
                "student_transport_details_started",
                user_id=str(user.id),
                student_id=str(student_id) if student_id else None,
                school_id=str(school.id) if school else None,
            )

            # =========================================================
            # VALIDATION
            # =========================================================

            if not school:
                return CustomResponse.errorResponse(
                    description="School is required."
                )

            if not student_id:
                return CustomResponse.errorResponse(
                    description="student_id is required."
                )

            # =========================================================
            # GET STUDENT
            # =========================================================

            student = (
                Student.objects
                .select_related(
                    "school",
                    "branch",
                    "academic_year",
                )
                .filter(
                    id=student_id,
                    school=school,
                    status=Student.Status.ACTIVE,
                )
                .first()
            )

            if student is None:
                return CustomResponse.errorResponse(
                    description="Student not found."
                )

            # =========================================================
            # GET STUDENT TRANSPORT ASSIGNMENT
            # =========================================================

            student_transport = (
                StudentTransport.objects
                .select_related(
                    "vehicle_assignment",
                    "vehicle_assignment__vehicle",
                    "vehicle_assignment__driver",
                    "vehicle_assignment__attendant",
                    "vehicle_assignment__route",
                    "pickup_stop",
                    "drop_stop",
                )
                .prefetch_related(
                    "vehicle_assignment__vehicle__documents",
                )
                .filter(
                    student=student,
                    school=school,
                    status=StudentTransport.Status.ACTIVE,
                )
                .first()
            )

            if student_transport is None:
                application_logger.warning(
                    "student_transport_details_failed",
                    user_id=str(user.id),
                    student_id=str(student.id),
                    school_id=str(school.id),
                    reason="transport_assignment_not_found",
                )

                return CustomResponse.errorResponse(
                    description=(
                        "Transport assignment not found for this student."
                    )
                )

            # =========================================================
            # DEFAULT ASSIGNMENT
            # =========================================================

            assigned_vehicle_assignment = (
                student_transport.vehicle_assignment
            )

            if assigned_vehicle_assignment is None:
                return CustomResponse.errorResponse(
                    description="Vehicle assignment not found."
                )

            assigned_vehicle = assigned_vehicle_assignment.vehicle
            assigned_route = assigned_vehicle_assignment.route

            if assigned_vehicle is None:
                return CustomResponse.errorResponse(
                    description="Vehicle not found."
                )

            if assigned_route is None:
                return CustomResponse.errorResponse(
                    description="Route not found."
                )

            # =========================================================
            # BUS PHOTO
            # =========================================================

            bus_photo = next(
                (
                    document.document_file
                    for document in assigned_vehicle.documents.all()
                    if document.document_type
                    == VehicleDocument.DocumentType.PHOTO
                ),
                None,
            )

            # =========================================================
            # FIND CURRENTLY STARTED TRIP
            # =========================================================

            today = timezone.localdate()

            trips = (
                Trip.objects
                .select_related(
                    "vehicle_assignment",
                    "vehicle_assignment__vehicle",
                    "vehicle_assignment__driver",
                    "vehicle_assignment__attendant",
                    "vehicle_assignment__route",
                )
                .filter(
                    school=school,
                    vehicle_assignment=assigned_vehicle_assignment,
                    trip_date=today,
                    status__in=[
                        Trip.Status.SCHEDULED,
                        Trip.Status.STARTED,
                    ],
                )
                .order_by("scheduled_start_time")
            )

            # =========================================================
            # DEBUG ALL STARTED TRIPS
            # =========================================================

            for trip_item in trips:
                application_logger.info(
                    "student_bus_trip_candidate",
                    student_id=str(student.id),
                    vehicle_id=str(assigned_vehicle.id),
                    assigned_route_id=str(assigned_route.id),
                    assigned_route_name=assigned_route.route_name,
                    trip_id=str(trip_item.id),
                    trip_date=str(trip_item.trip_date),
                    trip_status=trip_item.status,
                    trip_shift=trip_item.shift,
                    trip_vehicle_assignment_id=str(
                        trip_item.vehicle_assignment.id
                    ),
                    trip_route_id=str(
                        trip_item.vehicle_assignment.route.id
                    ),
                    trip_route_name=(
                        trip_item.vehicle_assignment.route.route_name
                    ),
                    scheduled_start_time=str(
                        trip_item.scheduled_start_time
                    ),
                    actual_start_time=(
                        str(trip_item.actual_start_time)
                        if trip_item.actual_start_time
                        else None
                    ),
                )

            # =========================================================
            # SELECT CURRENT TRIP
            # =========================================================

            trip = trips.first()

            application_logger.info(
                "student_bus_trip_selected",
                student_id=str(student.id),
                vehicle_id=str(assigned_vehicle.id),
                today=str(today),
                trip_id=str(trip.id) if trip else None,
                trip_status=trip.status if trip else None,
                trip_shift=trip.shift if trip else None,
                trip_route_id=(
                    str(trip.vehicle_assignment.route.id)
                    if trip
                    else None
                ),
                trip_route_name=(
                    trip.vehicle_assignment.route.route_name
                    if trip
                    else None
                ),
                actual_start_time=(
                    str(trip.actual_start_time)
                    if trip and trip.actual_start_time
                    else None
                ),
            )

            # =========================================================
            # USE CURRENT TRIP ASSIGNMENT IF TRIP IS STARTED
            # =========================================================

            if trip:
                vehicle_assignment = trip.vehicle_assignment
                vehicle = vehicle_assignment.vehicle
                driver = vehicle_assignment.driver
                attendant = vehicle_assignment.attendant
                route = vehicle_assignment.route
            else:
                vehicle_assignment = assigned_vehicle_assignment
                vehicle = assigned_vehicle
                driver = vehicle_assignment.driver
                attendant = vehicle_assignment.attendant
                route = assigned_route

            # =========================================================
            # GET STOP STATUS
            # =========================================================

            stop_statuses = {}

            if trip:
                stop_statuses = {
                    str(status.stop_id): status
                    for status in TripStopStatus.objects.filter(
                        trip=trip,
                    )
                }

            # =========================================================
            # GET ROUTE STOPS
            # =========================================================

            route_stops = (
                RouteStop.objects
                .select_related("stop")
                .filter(
                    route=route,
                )
                .order_by("stop_order")
            )
            route_stop_by_stop = {rs.stop_id: rs for rs in route_stops}



            route_stops_data = []

            for route_stop in route_stops:

                stop_status = stop_statuses.get(
                    str(route_stop.stop.id)
                )

                route_stops_data.append(
                    {
                        "id": str(route_stop.stop.id),
                        "stop_name": route_stop.stop.stop_name,
                        "stop_code": route_stop.stop.stop_code,
                        "stop_type": route_stop.stop.stop_type,
                        "stop_order": route_stop.stop_order,
                        "landmark": route_stop.stop.landmark,
                        "address": route_stop.stop.address,
                        "latitude": route_stop.stop.latitude,
                        "longitude": route_stop.stop.longitude,
                        # "pickup_time": route_stop.pickup_time,
                        # "drop_time": route_stop.drop_time,
                        "pickup_time": route_stop.pickup_time,
                        "drop_time": route_stop.drop_time,
                        "distance_from_previous_stop": (
                            route_stop.distance_from_previous_stop
                        ),
                        "estimated_travel_time": (
                            route_stop.estimated_travel_time
                        ),
                        "status": (
                            stop_status.status
                            if stop_status
                            else TripStopStatus.Status.PENDING
                        ),
                        "reached_time": (
                            stop_status.reached_time
                            if stop_status
                            else None
                        ),
                    }
                )

            # =========================================================
            # STUDENT STOPS
            # =========================================================

            pickup_stop = student_transport.pickup_stop
            drop_stop = student_transport.drop_stop

            pickup_route_stop = route_stop_by_stop.get(pickup_stop.id) if pickup_stop else None
            drop_route_stop = route_stop_by_stop.get(drop_stop.id) if drop_stop else None

            # =========================================================
            # FINAL LOG
            # =========================================================

            application_logger.info(
                "student_transport_details_retrieved",
                user_id=str(user.id),
                student_id=str(student.id),
                school_id=str(school.id),
                vehicle_id=str(vehicle.id),
                vehicle_assignment_id=str(vehicle_assignment.id),
                route_id=str(route.id),
                route_name=route.route_name,
                route_shift=route.shift,
                trip_id=str(trip.id) if trip else None,
                trip_status=trip.status if trip else "SCHEDULED",
                trip_shift=trip.shift if trip else None,
                route_stop_count=len(route_stops_data),
            )

            # =========================================================
            # RESPONSE
            # =========================================================

            return CustomResponse.successResponse(
                description=(
                    "Student transport details "
                    "retrieved successfully."
                ),
                data={
                    "student": {
                        "id": str(student.id),
                        "name": student.name,
                    },

                    "bus": {
                        "id": str(vehicle.id),
                        "vehicle_number": vehicle.vehicle_number,
                        "registration_number":vehicle.registration_number,
                        "model":vehicle.model,
                        "vehicle_type": vehicle.vehicle_type,
                        "capacity": vehicle.capacity,
                        "status": vehicle.status,
                        "photo": bus_photo,
                    },

                    "driver": {
                        "id": str(driver.id) if driver else None,
                        "name": driver.name if driver else None,
                        "mobile": driver.mobile if driver else None,
                        "experience": (
                            driver.experience
                            if driver
                            else None
                        ),
                        "profile_image": (
                            driver.profile_image
                            if driver
                            else None
                        ),
                    },

                    "attendant": {
                        "id": (
                            str(attendant.id)
                            if attendant
                            else None
                        ),
                        "name": (
                            attendant.name
                            if attendant
                            else None
                        ),
                        "mobile": (
                            attendant.mobile
                            if attendant
                            else None
                        ),
                        "experience": (
                            attendant.experience
                            if attendant
                            else None
                        ),
                        "profile_image": (
                            attendant.profile_image
                            if attendant
                            else None
                        ),
                    },

                    "route": {
                        "id": str(route.id),
                        "route_code": route.route_code,
                        "route_name": route.route_name,
                        "source": route.source,
                        "destination": route.destination,
                        "total_distance": route.total_distance,
                        "estimated_duration": route.estimated_duration,
                        "shift": route.shift,
                        "status": route.status,
                    },

                    "trip_id": (
                        str(trip.id)
                        if trip
                        else None
                    ),

                    "trip_status": (
                        trip.status
                        if trip
                        else Trip.Status.SCHEDULED
                    ),

                    "trip_shift": (
                        trip.shift
                        if trip
                        else route.shift
                    ),

                    "pickup_stop": {
                        "id": (
                            str(pickup_stop.id)
                            if pickup_stop
                            else None
                        ),
                        "stop_name": (
                            pickup_stop.stop_name
                            if pickup_stop
                            else None
                        ),
                        "stop_code": (
                            pickup_stop.stop_code
                            if pickup_stop
                            else None
                        ),
                        "landmark": (
                            pickup_stop.landmark
                            if pickup_stop
                            else None
                        ),
                        "address": (
                            pickup_stop.address
                            if pickup_stop
                            else None
                        ),
                        "latitude": (
                            pickup_stop.latitude
                            if pickup_stop
                            else None
                        ),
                        "longitude": (
                            pickup_stop.longitude
                            if pickup_stop
                            else None
                        ),
                        # "pickup_time": (
                        #     pickup_stop.pickup_time
                        #     if pickup_stop
                        #     else None
                        # ),
                        "pickup_time": (
                            pickup_route_stop.pickup_time
                            if pickup_route_stop
                            else None
                        ),
                    },

                    "drop_stop": {
                        "id": (
                            str(drop_stop.id)
                            if drop_stop
                            else None
                        ),
                        "stop_name": (
                            drop_stop.stop_name
                            if drop_stop
                            else None
                        ),
                        "stop_code": (
                            drop_stop.stop_code
                            if drop_stop
                            else None
                        ),
                        "landmark": (
                            drop_stop.landmark
                            if drop_stop
                            else None
                        ),
                        "address": (
                            drop_stop.address
                            if drop_stop
                            else None
                        ),
                        "latitude": (
                            drop_stop.latitude
                            if drop_stop
                            else None
                        ),
                        "longitude": (
                            drop_stop.longitude
                            if drop_stop
                            else None
                        ),
                        # "drop_time": (
                        #     drop_stop.drop_time
                        #     if drop_stop
                        #     else None
                        # ),

                        "drop_time": (
                            drop_route_stop.drop_time
                            if drop_route_stop
                            else None
                        ),
                    },

                    "route_stops": route_stops_data,

                    "trip_type": student_transport.trip_type,
                },
            )

        except Exception as e:

            application_logger.exception(
                "student_transport_details_failed",
                user_id=str(user.id),
                student_id=(
                    str(student_id)
                    if student_id
                    else None
                ),
                school_id=(
                    str(school.id)
                    if school
                    else None
                ),
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Internal server error.",
            )

class StudentRouteAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        student_id = request.query_params.get("student_id")

        try:
            school = request.school

            application_logger.info(
                "student_route_started",
                user_id=str(user.id),
                student_id=str(student_id) if student_id else None,
                school_id=str(school.id) if school else None,
            )

            if not school:
                return CustomResponse.errorResponse(
                    description="School is required."
                )

            if not student_id:
                return CustomResponse.errorResponse(
                    description="student_id is required."
                )

            student = (
                Student.objects
                .select_related(
                    "school",
                    "branch",
                    "academic_year",
                )
                .filter(
                    id=student_id,
                    school=school,
                    status=Student.Status.ACTIVE,
                )
                .first()
            )

            if student is None:
                application_logger.warning(
                    "student_route_failed",
                    user_id=str(user.id),
                    student_id=str(student_id),
                    school_id=str(school.id),
                    reason="student_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Student not found."
                )

            student_transport = (
                StudentTransport.objects
                .select_related(
                    "vehicle_assignment",
                    "vehicle_assignment__route",
                    "pickup_stop",
                    "drop_stop",
                )
                .filter(
                    student=student,
                    school=school,
                    status=StudentTransport.Status.ACTIVE,
                )
                .first()
            )

            if student_transport is None:
                application_logger.warning(
                    "student_route_failed",
                    user_id=str(user.id),
                    student_id=str(student.id),
                    school_id=str(school.id),
                    reason="transport_assignment_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Transport assignment not found for this student."
                )

            vehicle_assignment = student_transport.vehicle_assignment

            if vehicle_assignment is None:
                return CustomResponse.errorResponse(
                    description="Vehicle assignment not found."
                )

            route = vehicle_assignment.route

            if route is None:
                application_logger.warning(
                    "student_route_failed",
                    user_id=str(user.id),
                    student_id=str(student.id),
                    school_id=str(school.id),
                    reason="route_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Route not found."
                )

            pickup_stop = student_transport.pickup_stop
            drop_stop = student_transport.drop_stop

            # Get all stops belonging to this route
            route_stops = (
                RouteStop.objects
                .select_related("stop")
                .filter(
                    route=route,
                )
                .order_by("stop_order")
            )

            route_stops_data = [
                {
                    "id": str(route_stop.stop.id),
                    "stop_name": route_stop.stop.stop_name,
                    "stop_code": route_stop.stop.stop_code,
                    "stop_type": route_stop.stop.stop_type,
                    "stop_order": route_stop.stop_order,
                    "landmark": route_stop.stop.landmark,
                    "address": route_stop.stop.address,
                    "latitude": route_stop.stop.latitude,
                    "longitude": route_stop.stop.longitude,
                    "pickup_time": route_stop.pickup_time,
                    "drop_time": route_stop.drop_time,
                    "distance_from_previous_stop": (
                        route_stop.distance_from_previous_stop
                    ),
                    "estimated_travel_time": (
                        route_stop.estimated_travel_time
                    ),
                }
                for route_stop in route_stops
            ]

            application_logger.info(
                "student_route_retrieved",
                user_id=str(user.id),
                student_id=str(student.id),
                school_id=str(school.id),
                route_id=str(route.id),
                student_transport_id=str(student_transport.id),
                route_stop_count=len(route_stops_data),
            )

            return CustomResponse.successResponse(
                description="Student route details retrieved successfully.",
                data={
                    "route": {
                        "id": str(route.id),
                        "route_code": route.route_code,
                        "route_name": route.route_name,
                        "source": route.source,
                        "destination": route.destination,
                        "total_distance": route.total_distance,
                        "estimated_duration": route.estimated_duration,
                        "shift": route.shift,
                        "status": route.status,
                    },

                    "pickup_stop": {
                        "id": str(pickup_stop.id)
                        if pickup_stop else None,
                        "stop_name": pickup_stop.stop_name
                        if pickup_stop else None,
                        "stop_code": pickup_stop.stop_code
                        if pickup_stop else None,
                        "landmark": pickup_stop.landmark
                        if pickup_stop else None,
                        "address": pickup_stop.address
                        if pickup_stop else None,
                        "latitude": pickup_stop.latitude
                        if pickup_stop else None,
                        "longitude": pickup_stop.longitude
                        if pickup_stop else None,
                        "pickup_time": pickup_stop.pickup_time
                        if pickup_stop else None,
                    },

                    "drop_stop": {
                        "id": str(drop_stop.id)
                        if drop_stop else None,
                        "stop_name": drop_stop.stop_name
                        if drop_stop else None,
                        "stop_code": drop_stop.stop_code
                        if drop_stop else None,
                        "landmark": drop_stop.landmark
                        if drop_stop else None,
                        "address": drop_stop.address
                        if drop_stop else None,
                        "latitude": drop_stop.latitude
                        if drop_stop else None,
                        "longitude": drop_stop.longitude
                        if drop_stop else None,
                        "drop_time": drop_stop.drop_time
                        if drop_stop else None,
                    },

                    "route_stops": route_stops_data,

                    "trip_type": student_transport.trip_type,
                },
            )

        except Exception as e:
            application_logger.exception(
                "student_route_failed",
                user_id=str(user.id),
                student_id=str(student_id) if student_id else None,
                school_id=str(school.id) if school else None,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Internal server error.",
            )



class StudentLiveLocationAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        student_id = request.query_params.get("student_id")

        try:
            school = request.school

            application_logger.info(
                "student_live_location_started",
                user_id=str(user.id),
                student_id=str(student_id) if student_id else None,
                school_id=str(school.id) if school else None,
            )

            if not school:
                return CustomResponse.errorResponse(
                    description="School is required."
                )

            if not student_id:
                return CustomResponse.errorResponse(
                    description="student_id is required."
                )

            student = (
                Student.objects
                .select_related(
                    "school",
                    "branch",
                )
                .filter(
                    id=student_id,
                    school=school,
                    status=Student.Status.ACTIVE,
                )
                .first()
            )

            if student is None:
                application_logger.warning(
                    "student_live_location_failed",
                    user_id=str(user.id),
                    student_id=str(student_id),
                    school_id=str(school.id),
                    reason="student_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Student not found."
                )

            student_transport = (
                StudentTransport.objects
                .select_related(
                    "vehicle_assignment",
                    "vehicle_assignment__vehicle",
                )
                .filter(
                    student=student,
                    school=school,
                    status=StudentTransport.Status.ACTIVE,
                )
                .first()
            )

            if student_transport is None:
                application_logger.warning(
                    "student_live_location_failed",
                    user_id=str(user.id),
                    student_id=str(student.id),
                    school_id=str(school.id),
                    reason="transport_assignment_not_found",
                )

                return CustomResponse.errorResponse(
                    description="Transport assignment not found for this student."
                )

            vehicle_assignment = student_transport.vehicle_assignment

            if vehicle_assignment is None:
                return CustomResponse.errorResponse(
                    description="Vehicle assignment not found."
                )

            vehicle = vehicle_assignment.vehicle

            if vehicle is None:
                return CustomResponse.errorResponse(
                    description="Vehicle not found."
                )

            # Get the latest live location for the assigned vehicle
            live_location = (
                LiveLocation.objects
                .select_related(
                    "trip",
                    "trip__vehicle_assignment",
                    "trip__vehicle_assignment__vehicle",
                )
                .filter(
                    school=school,
                    trip__vehicle_assignment__vehicle=vehicle,
                )
                .order_by("-device_timestamp")
                .first()
            )

            if live_location is None:
                application_logger.warning(
                    "student_live_location_failed",
                    user_id=str(user.id),
                    student_id=str(student.id),
                    school_id=str(school.id),
                    vehicle_id=str(vehicle.id),
                    reason="live_location_not_found",
                )

                return CustomResponse.successResponse(
                    description="Live location not available.",
                    data={
                        "vehicle": {
                            "id": str(vehicle.id),
                            "vehicle_number": vehicle.vehicle_number,
                        },
                        "is_available": False,
                        "location": None,
                    },
                )

            trip = live_location.trip

            application_logger.info(
                "student_live_location_retrieved",
                user_id=str(user.id),
                student_id=str(student.id),
                school_id=str(school.id),
                vehicle_id=str(vehicle.id),
                trip_id=str(trip.id) if trip else None,
                live_location_id=str(live_location.id),
            )

            return CustomResponse.successResponse(
                description="Live location retrieved successfully.",
                data={
                    "vehicle": {
                        "id": str(vehicle.id),
                        "vehicle_number": vehicle.vehicle_number,
                    },
                    "trip": {
                        "id": str(trip.id) if trip else None,
                        "status": trip.status if trip else None,
                    },
                    "is_available": True,
                    "location": {
                        "latitude": live_location.latitude,
                        "longitude": live_location.longitude,
                        "speed": live_location.speed,
                        "heading": live_location.heading,
                        "altitude": live_location.altitude,
                        "accuracy": live_location.accuracy,
                        "device_timestamp": live_location.device_timestamp,
                    },
                },
            )

        except Exception as e:
            application_logger.exception(
                "student_live_location_failed",
                user_id=str(user.id),
                student_id=str(student_id) if student_id else None,
                school_id=str(school.id) if school else None,
                error=str(e),
            )

            return CustomResponse.errorResponse(
                description="Internal server error.",
            )