from django.urls import path

from apps.backoffice.views.activities import ActivitiesCreateAPIView, ActivitiesListAPIView, ActivitiesUpdateAPIView
from apps.backoffice.views.assignment import CreateAssignmentAPIView, AssignmentListAPIView, AssignmentUpdateAPIView, \
    TeacherAssignmentSubmissionListAPIView, TeacherCheckAssignmentAPIView
from apps.backoffice.views.attendance import StaffAttendanceListAPIView, BulkMarkStaffAttendanceAPIView, \
    UpdateStaffAttendanceAPIView, StaffAttendanceSummaryAPIView, StudentAttendanceListAPIView, \
    UpdateStudentAttendanceAPIView, BulkMarkStudentAttendanceAPIView, StudentLeaveListAPIView, StaffLeaveListAPIView, \
    StaffLeaveRequestAPIView, StudentLeaveReviewAPIView, StaffLeaveReviewAPIView, StudentAttendanceSummaryAPIView, \
    StudentAttendanceProfileAPIView, MarkMyStaffAttendanceAPIView
from apps.backoffice.views.bulletin import BulletinCategoryListAPIView, BulletinCategoryCreateAPIView, \
    BulletinCategoryDeleteAPIView, BulletinCategoryUpdateAPIView, BulletinListAPIView, BulletinCreateAPIView, \
    BulletinUpdateAPIView, BulletinDeleteAPIView
from apps.backoffice.views.calendar import AcademicCalendarWeekendRuleCreateAPIView, \
    AcademicCalendarWeekendRuleLISTAPIView, AcademicCalendarWeekendRuleUpdateAPIView, \
    AcademicCalendarWeekendRuleDeleteAPIView, AcademicCalendarAPIView, AcademicCalendarLISTAPIView, \
    AcademicCalendarUpdateAPIView
from apps.backoffice.views.contactus import AdminSupportTicketsAPIView, AdminSupportTicketDetailAPIView, \
    AdminReplySupportTicketAPIView, AdminUpdateSupportTicketStatusAPIView
from apps.backoffice.views.curriculum import CurriculumListAPIView, CurriculumCreateAPIView, CurriculumUpdateAPIView, \
    CurriculumDeleteAPIView, CurriculumCategoryListAPIView, CurriculumCategoryCreateAPIView, \
    CurriculumCategoryUpdateAPIView, CurriculumCategoryDeleteAPIView, CurriculumSubjectListAPIView, \
    CurriculumSubjectCreateAPIView, CurriculumSubjectUpdateAPIView, CurriculumSubjectDeleteAPIView, \
    CurriculumLessonListAPIView, CurriculumLessonCreateAPIView, CurriculumLessonUpdateAPIView, \
    CurriculumLessonDeleteAPIView, CurriculumLessonPageListAPIView, CurriculumLessonPageCreateAPIView, \
    CurriculumLessonPageUpdateAPIView, CurriculumLessonPageDeleteAPIView, CurriculumPageContentListAPIView, \
    CurriculumPageContentCreateAPIView, CurriculumPageContentUpdateAPIView, CurriculumPageContentDeleteAPIView, \
    DownloadCurriculumLessonTemplateAPIView, BulkUploadCurriculumLessonAPIView
from apps.backoffice.views.dashboard import SchoolDashboardAPIView, HomeworkDashboardAPIView, PrincipalDashboardAPIView, \
    ExamResultsAnalyticsAPIView, StaffDashboardAPIView, TransportDashboardAPIView, StudentDashboardAPIView, \
    SchoolManagementDashboardAPIView, AcademicCalendarDashboardAPIView, PrincipalCalendarDashboardAPIView, \
    TeacherDashboardAPIView, PrincipalWebDashboardAPIView
from apps.backoffice.views.edutainment import  \
    FeedCategoryDetailAPIView, DIYMaterialsAPIView, DIYStepsAPIView, \
    DIYContentUpdateAPIView, FeedCategoryCreateAPIView, FeedCategoryListAPIView, FeedCreateAPIView, FeedListAPIView, \
    FeedUpdateAPIView, FeedDeleteAPIView
from apps.backoffice.views.events import CreateCalendarEventAPIView, CalendarEventListAPIView, \
    UpdateCalendarEventAPIView
from apps.backoffice.views.examination import ExaminationTypeCreateAPIView, ExaminationTypeListAPIView, \
    ExaminationTypeUpdateAPIView, ExaminationCreateAPIView, ExaminationListAPIView, ExaminationUpdateAPIView, \
    ExaminationGradeCreateAPIView, ExaminationGradeListAPIView, ExaminationGradeUpdateAPIView, \
    ExaminationGradeSubjectListAPIView, ExaminationScheduleCreateAPIView, ExaminationScheduleListAPIView, \
    ExaminationScheduleUpdateAPIView, ExaminationStatusUpdateAPIView, ExaminationMarksUploadAPIView, \
    ExaminationResultListAPIView, GradeSubjectListAPIView, GradeConfigurationCreateAPIView, \
    GradeConfigurationListAPIView, GradeConfigurationUpdateAPIView, GenerateHallTicketAPIView, HallTicketListAPIView, \
    HallTicketPreviewAPIView, GenerateReportCardAPIView, ReportCardListAPIView, ReportCardPreviewAPIView, \
    HallTicketPrintAPIView, ReportCardPrintAPIView
from apps.backoffice.views.fee import CreateFeeTypeAPIView, FeeTypeListAPIView, UpdateFeeTypeAPIView, \
    DeleteFeeTypeAPIView, CreateFeeTemplateAPIView, FeeTemplateListAPIView, FeeTemplateDetailAPIView, \
    UpdateFeeTemplateAPIView, DeleteFeeTemplateAPIView, CreateFeeTemplateItemAPIView, FeeTemplateItemListAPIView, \
    FeeTemplateItemDetailAPIView, UpdateFeeTemplateItemAPIView, DeleteFeeTemplateItemAPIView, \
    CreateFeeCollectionPlanAPIView, FeeCollectionPlanListAPIView, FeeCollectionPlanDetailAPIView, \
    UpdateFeeCollectionPlanAPIView, CreateFeeInstallmentAPIView, FeeInstallmentListAPIView, FeeInstallmentDetailAPIView, \
    UpdateFeeInstallmentAPIView, CreateFeeInstallmentItemAPIView, FeeInstallmentItemListAPIView, \
    FeeInstallmentItemDetailAPIView, UpdateFeeInstallmentItemAPIView, CreateLateFeeRuleAPIView, LateFeeRuleListAPIView, \
    LateFeeRuleDetailAPIView, UpdateLateFeeRuleAPIView, CreateFeeConcessionAPIView, FeeConcessionListAPIView, \
    UpdateFeeConcessionAPIView, CreateStudentFeeAssignmentAPIView, StudentFeeAssignmentListAPIView, \
    StudentFeeListAPIView, StudentFeeDetailAPIView, GenerateStudentFeesAPIView, FeePlanCreateAPIView, \
    FeePlanListAPIView, FeePlanUpdateAPIView, AddFeeCollectionPlansAPIView, StudentFeePaymentCreateAPIView, \
    StudentFeePaymentListAPIView, StudentFeePaymentUpdateAPIView, UpdateStudentFeeAssignmentAPIView
from apps.backoffice.views.feedback import FeedbackCategoryCreateAPIView, FeedbackCategoryListAPIView, \
    FeedbackCategoryUpdateAPIView, FeedbackListAPIView, FeedbackResponseCreateAPIView, FeedbackStatusUpdateAPIView
from apps.backoffice.views.feels import FeelsUpdateAPIView, FeelsDeleteAPIView, FeelsCreateAPIView, FeelsListAPIView
from apps.backoffice.views.gallery import GalleryCategoryAPIView, GalleryCreateAPIView, GalleryListAPIView, \
    GalleryUpdateAPIView, GalleryDeleteAPIView, GalleryImageDeleteAPIView, \
    GalleryVideoDeleteAPIView, DeletedGalleryMediaAPIView
from apps.backoffice.views.homework import CreateHomeworkAPIView, HomeworkListAPIView, HomeworkUpdateAPIView, \
    TeacherHomeworkSubmissionListAPIView, TeacherCheckHomeworkAPIView, AdminCreateHomeworkAPIView
from apps.backoffice.views.leads import \
    SchoolLeadRequestOTPAPIView, SchoolLeadListAPIView, SchoolLeadVerifyOTPAPIView
from apps.backoffice.views.messaging import TeacherInboxAPIView, TeacherConversationParentAPIView, \
    TeacherMessageLISTAPIView, TeacherMessageSendAPIView, TeacherConversationPriorityAPIView, \
    MyChatProfileAPIView, SaveMyChatProfileAPIView
from apps.backoffice.views.ptm import CreateParentTeacherMeetingAPIView, ParentTeacherMeetingListAPIView, \
    UpdateParentTeacherMeetingAPIView, BulkPTMAttendanceAPIView
from apps.backoffice.views.rbac import ModuleListCreateAPIView, PermissionListCreateAPIView, RoleListCreateAPIView, \
    AssignPermissionsToRoleAPIView, AssignRoleToUserAPIView, RBACDashboardAPIView, UserAccessAPIView, ModulesAPIView, \
    ModulePermissionsAPIView, RolesAPIView, RoleAccessAPIView, UpdateRoleToUserAPIView
from apps.backoffice.views.remarks import RemarkCategoryCreateAPIView, RemarkCategoryListAPIView, \
    RemarkCategoryUpdateAPIView, RemarkCreateAPIView, RemarkListAPIView, RemarkDeleteAPIView, RemarkUpdateAPIView
from apps.backoffice.views.school import AcademicYearListAPIView, CreateAcademicYearAPIView, UpdateAcademicYearAPIView, \
    CreateGradeAPIView, GradeListAPIView, UpdateGradeAPIView, CreateSectionAPIView, SectionListAPIView, \
    UpdateSectionAPIView, CreateStudentAPIView, BulkUploadStudentAPIView, StudentListAPIView, \
    CreateStudentDocumentAPIView, StudentDocumentListAPIView, UpdateStudentDocumentAPIView, \
    DownloadStudentTemplateAPIView, CreateStaffAPIView, GetStaffAPIView, UpdateStaffAPIView, CreateStaffDocumentAPIView, \
    StaffDocumentListAPIView, UpdateStaffDocumentAPIView, CreateSubjectAPIView, SubjectListAPIView, \
    SubjectUpdateAPIView, SchoolAPIView, SchoolUpdateAPIView, BranchAPIView, BranchLISTAPIView, BranchUpdateAPIView, \
    CreateSchoolDocumentAPIView, SchoolDocumentListAPIView, UpdateSchoolDocumentAPIView, \
    CreateSchoolDocumentTypeAPIView, SchoolDocumentTypeListAPIView, UpdateSchoolDocumentTypeAPIView, \
    UpdateStudentAPIView, GradeSubjectAssignAPIView, BulkUploadStaffAPIView, DownloadStaffTemplateAPIView, \
     BannerCreateAPIView, BannerListAPIView, BannerUpdateAPIView, BannerDeleteAPIView
from apps.backoffice.views.superadmin import CreateSuperAdminAPIView, SuperAdminRequestOTPAPIView, \
    SuperAdminVerifyOTPAPIView, SchoolLeadUpdateAPIView, OrganizationListAPIView, CreateOrganizationAPIView, \
    UpdateOrganizationAPIView, SchoolListAPIView, CreateSchoolAPIView, UpdateSchoolAPIView, CreateBranchAPIView, \
    UpdateBranchAPIView, BranchListAPIView, UserListAPIView, GetSchoolClientInfoAPIView, \
    CreateSchoolConfigurationAPIView, GetSchoolConfigurationAPIView, UpdateSchoolConfigurationAPIView
from apps.backoffice.views.timetable import TimetableTermCreateAPIView, TimetableTermListAPIView, \
    TimetableTermUpdateAPIView, TimetablePeriodCreateAPIView, TimetablePeriodListAPIView, TimetablePeriodUpdateAPIView, \
    TimetablePeriodDeleteAPIView, TimetableCreateAPIView, TimetableListAPIView, TimetableUpdateAPIView, \
    TimetableDeleteAPIView, BulkUploadTimetableAPIView, TeacherScheduleListAPIView, \
    TeacherScheduleAPIView, AssignTeacherSubstitutionAPIView, TeacherSubstitutionListAPIView, \
    DownloadTimetableTemplateAPIView
from apps.backoffice.views.transport import CreateVehicleAPIView, VehicleListAPIView, UpdateVehicleAPIView, \
    CreateVehicleDocumentAPIView, VehicleDocumentListAPIView, UpdateVehicleDocumentAPIView, CreateRouteAPIView, \
    RouteListAPIView, UpdateRouteAPIView, CreateStopAPIView, StopListAPIView, UpdateStopAPIView, \
    CreateStudentTransportAPIView, UpdateStudentTransportAPIView, CreateTripAPIView, TripListAPIView, UpdateTripAPIView, \
    CreateTripAttendanceAPIView, TripAttendanceListAPIView, UpdateTripAttendanceAPIView, UpdateLiveLocationAPIView, \
    LiveLocationAPIView, LocationHistoryAPIView, StartTripAPIView, EndTripAPIView, CreateVehicleAssignmentAPIView, \
    VehicleAssignmentListAPIView, CreateRouteStopAPIView, RouteStopListAPIView, UpdateRouteStopAPIView, \
    StudentTransportListAPIView, MyAssignedVehicleAPIView, RouteDetailsAPIView, CreateTransportFeeRuleAPIView, \
    TransportFeeRuleListAPIView, UpdateTransportFeeRuleAPIView, DeleteTransportFeeRuleAPIView, \
    CreateTripScheduleAPIView, TripScheduleListAPIView, UpdateTripScheduleAPIView, TripScheduleStudentsAPIView, \
    DriverTodayTripsAPIView, StartScheduledTripAPIView
from apps.backoffice.views.vocabbee import GradesList, SubjectCrud, SubjectDeleteAPIView, WordsCrud, \
    UploadWords, DashboardAPIView, TournamentCreateAPIView, TournamentDetailsAPIView, TournamentAssignGradesAPIView, \
    TournamentAvailableWordsAPIView, TournamentAssignQuestionsAPIView, TournamentCancelAPIView, TournamentPublishAPIView

from apps.backoffice.views.assessment import (
    AssessmentCreateAPIView,
    AssessmentListAPIView,
    AssessmentDetailAPIView,
    AssessmentUpdateAPIView,
    AssessmentDeleteAPIView,
    AssessmentLessonListAPIView,
    AssessmentLessonUpdateAPIView,
    AssessmentQuestionAddAPIView,
    AssessmentQuestionRemoveAPIView,
    AssessmentQuestionReorderAPIView,
    AssessmentPublishAPIView,
    AssessmentStatusUpdateAPIView,
    AssessmentQuestionBankCreateAPIView,
    AssessmentQuestionBankListAPIView,
    AssessmentQuestionBankDetailAPIView,
    AssessmentQuestionBankUpdateAPIView,
    AssessmentQuestionBankDeleteAPIView,
    DownloadAssessmentQuestionTemplateAPIView, BulkUploadAssessmentQuestionAPIView,
)
from apps.fee.views.fee import CompletedStudentFeePaymentsAPIView
from apps.notifications.views import SendNotificationAPIView, NotificationListAPIView

urlpatterns = [



    path("leads/request-otp", SchoolLeadRequestOTPAPIView.as_view(), name="school-lead-request-otp"),

    path("leads/verify-otp", SchoolLeadVerifyOTPAPIView.as_view(), name="school-lead-verify-otp"),

    path("create/super-admin", CreateSuperAdminAPIView.as_view(), name="create-super-admin"),

    path("super-admin/request-otp",SuperAdminRequestOTPAPIView.as_view()),

    path("super-admin/verify-otp",SuperAdminVerifyOTPAPIView.as_view(),),

    path("leads", SchoolLeadListAPIView.as_view(), name="school-lead-list"),

    path("leads/<uuid:lead_id>", SchoolLeadUpdateAPIView.as_view(), name="lead-update"),


    path("modules", ModuleListCreateAPIView.as_view(), name="module-list-create"),

    path("permissions", PermissionListCreateAPIView.as_view(), name="permission-list-create"),

    path("roles", RoleListCreateAPIView.as_view(), name="role-list-create"),


    path("roles/<uuid:role_id>/assign-permissions", AssignPermissionsToRoleAPIView.as_view(), name="role-assign-permissions"),

    path("user-roles/assign", AssignRoleToUserAPIView.as_view(), name="assign-role-to-user"),

    path("user-role/update/<uuid:user_id>",UpdateRoleToUserAPIView.as_view(), name="update-role-to-user"),

    path("rbac/dashboard", RBACDashboardAPIView.as_view(), name="rbac-dashboard"),

    path("user/list",UserListAPIView.as_view(),name="user-list"),

    path("users/<uuid:user_id>/access",UserAccessAPIView.as_view(),),

    path("rbac/roles",RolesAPIView.as_view(),name="roles",),


   path("rbac/modules/filter",ModulesAPIView.as_view(),name="module-filter",),

   path("rbac/roles/<uuid:role_id>/access",RoleAccessAPIView.as_view(),name="role-access") ,

   path( "rbac/modules/<uuid:module_id>/permissions",ModulePermissionsAPIView.as_view(),name="module-permissions"),

    # ====================================
    # Organization APIs
    # ====================================

    path("organizations",OrganizationListAPIView.as_view(),name="organization-list",),

    path("organizations/create",CreateOrganizationAPIView.as_view(),name="organization-create",),

    path("organizations/<uuid:organization_id>",UpdateOrganizationAPIView.as_view(),name="organization-update",),

    # ====================================
    # School APIs
    # ====================================

    path("schools",SchoolListAPIView.as_view(),name="school-list",),

    path("schools/create",CreateSchoolAPIView.as_view(),name="school-create",),

    path("schools/<uuid:school_id>", UpdateSchoolAPIView.as_view(),name="school-update",),

    path("configuration/create",CreateSchoolConfigurationAPIView.as_view(),),

    path("configuration",GetSchoolConfigurationAPIView.as_view(),),

    path("configuration/update",UpdateSchoolConfigurationAPIView.as_view(),),

    path("client-info/<str:identifier>",GetSchoolClientInfoAPIView.as_view(),),

    path("school",SchoolAPIView.as_view()),

    path("school/<uuid:school_id>",SchoolUpdateAPIView.as_view()),

    path("branch/create",BranchAPIView.as_view()),

    path("branch",BranchLISTAPIView.as_view()),

    path("branch/<uuid:branch_id>",BranchUpdateAPIView.as_view()),

    # ====================================
    # School Document APIs
    # ====================================


    path("school/document/type/create",CreateSchoolDocumentTypeAPIView.as_view(),),

    path("school/document/type",SchoolDocumentTypeListAPIView.as_view(),),

    path("school/document/type/<uuid:document_type_id>",UpdateSchoolDocumentTypeAPIView.as_view(),),

    path("school/documents/create",CreateSchoolDocumentAPIView.as_view(),),

    path("school/documents",SchoolDocumentListAPIView.as_view(),),

    path("school/documents/<uuid:document_id>",UpdateSchoolDocumentAPIView.as_view(),),



    # ====================================
    # Branch APIs
    # ====================================

    path( "branches",BranchListAPIView.as_view(),name="branch-list",),

    path("branches/create",CreateBranchAPIView.as_view(),name="branch-create",),

    path("branches/<uuid:branch_id>",UpdateBranchAPIView.as_view(),name="branch-update",),

    # ====================================
    # academic year APIs
    # ====================================

    path("academic-years",AcademicYearListAPIView.as_view(),name="academic-year-list", ),

    path("academic-years/create",CreateAcademicYearAPIView.as_view(),name="academic-year-create",),

    path("academic-years/<uuid:academic_year_id>",UpdateAcademicYearAPIView.as_view(),name="academic-year-update",),

    # ====================================
    # Grade  APIs
    # ====================================

    path("grades/create",CreateGradeAPIView.as_view()),

    path("grades",GradeListAPIView.as_view(),),

    path("grades/<uuid:grade_id>",UpdateGradeAPIView.as_view(),),

    # ====================================
    #  Section APIs
    # ====================================

    path("sections/create",CreateSectionAPIView.as_view(),),

    path("sections",SectionListAPIView.as_view()),

    path("sections/<uuid:section_id>",UpdateSectionAPIView.as_view(),),

    path("students/create",CreateStudentAPIView.as_view(),name="student-create",),

    path("students/bulkupload",BulkUploadStudentAPIView.as_view(),name="bulk-upload-student",),

    path("students/download-template",DownloadStudentTemplateAPIView.as_view(),name="download-student-template",),

    path("students",StudentListAPIView.as_view(),name="student-list",),

    path("students/<uuid:student_id>",UpdateStudentAPIView.as_view(),name="student-update",),

    path("students/document/create",CreateStudentDocumentAPIView.as_view(),name="student-document",),

    path("students/document",StudentDocumentListAPIView.as_view(),name="student-document-list",),

    path("students/document/<uuid:document_id>",UpdateStudentDocumentAPIView.as_view(),name="student-document-update",),

    # ====================================
    #  Fee APIs
    # ====================================

    path("fee-types/create",CreateFeeTypeAPIView.as_view(),name="fee-type-create",),

    path("fee-types",FeeTypeListAPIView.as_view(),name="fee-type-list",),

    path("fee-types/<uuid:fee_type_id>",UpdateFeeTypeAPIView.as_view(),name="fee-type-update",),

    path("fee-types/<uuid:fee_type_id>/delete",DeleteFeeTypeAPIView.as_view(),name="fee-type-delete",),

    path("fee-templates/create",CreateFeeTemplateAPIView.as_view(),name="fee-template-create",),

    path("fee-templates",FeeTemplateListAPIView.as_view(),name="fee-template-list",),

    # path("fee-templates/<uuid:fee_template_id>",FeeTemplateDetailAPIView.as_view(),name="fee-template-detail",),

    path( "fee-templates/<uuid:fee_template_id>",UpdateFeeTemplateAPIView.as_view(),name="fee-template-update",),

    path("fee-templates/<uuid:fee_template_id>/delete",DeleteFeeTemplateAPIView.as_view(),name="fee-template-delete",),

    path("fee-template-items/create",CreateFeeTemplateItemAPIView.as_view(),),

    path("fee-template-items",FeeTemplateItemListAPIView.as_view(),),

    # path("fee-template-items/<uuid:fee_template_item_id>",FeeTemplateItemDetailAPIView.as_view(),),

    path("fee-template-items/<uuid:fee_template_item_id>", UpdateFeeTemplateItemAPIView.as_view(),),

    path("fee-template-items/<uuid:fee_template_item_id>/delete",DeleteFeeTemplateItemAPIView.as_view(),),

    path("fee-collection-plans/create",CreateFeeCollectionPlanAPIView.as_view(),),

    path("fee-collection-plans",FeeCollectionPlanListAPIView.as_view(),),

    # path("fee-collection-plans/<uuid:collection_plan_id>",FeeCollectionPlanDetailAPIView.as_view(),),

    path("fee-collection-plans/<uuid:collection_plan_id>",UpdateFeeCollectionPlanAPIView.as_view(),),

    path("fee-templates/<uuid:fee_template_id>/collection-plans",AddFeeCollectionPlansAPIView.as_view(),),

    path("fee-installments/create",CreateFeeInstallmentAPIView.as_view(),),

    path("fee-installments",FeeInstallmentListAPIView.as_view(),),

    # path("fee-installments/<uuid:installment_id>",FeeInstallmentDetailAPIView.as_view(),),

    path("fee-installments/<uuid:installment_id>",UpdateFeeInstallmentAPIView.as_view(),),

    path("fee-installment-items/create",CreateFeeInstallmentItemAPIView.as_view(),),

    path( "fee-installment-items",FeeInstallmentItemListAPIView.as_view(),),

    # path("fee-installment-items/<uuid:installment_item_id>",FeeInstallmentItemDetailAPIView.as_view(),),

    path("fee-installment-items/<uuid:installment_item_id>",UpdateFeeInstallmentItemAPIView.as_view(),),

    path("late-fee-rules/create",CreateLateFeeRuleAPIView.as_view(),),

    path("late-fee-rules",LateFeeRuleListAPIView.as_view()),

    # path("late-fee-rules/<uuid:late_fee_rule_id>",LateFeeRuleDetailAPIView.as_view(),),

    path("late-fee-rules/<uuid:late_fee_rule_id>",UpdateLateFeeRuleAPIView.as_view(),),

    path("fee-concessions/create",CreateFeeConcessionAPIView.as_view()),

    path("fee-concessions",FeeConcessionListAPIView.as_view(),),

    path("fee-concessions/<uuid:concession_id>", UpdateFeeConcessionAPIView.as_view(),),

    path("student-fee-assignments/create",CreateStudentFeeAssignmentAPIView.as_view(),),

    path("student-fee-assignments/<uuid:assignment_id>", UpdateStudentFeeAssignmentAPIView.as_view(), ),

    path("student-fee-assignments", StudentFeeAssignmentListAPIView.as_view(),),

    path("student-fees",StudentFeeListAPIView.as_view(),),

    path("student-fees/<uuid:student_fee_id>",StudentFeeDetailAPIView.as_view(),),

    path("generate-student-fees",GenerateStudentFeesAPIView.as_view(),),

    path("collect/fee",StudentFeePaymentCreateAPIView.as_view(),),

    path("collect/fee/edit",StudentFeePaymentUpdateAPIView.as_view()),

    path("fee/payments",StudentFeePaymentListAPIView.as_view(),),

    # ===================================
    # New FEE APIs
    # ===================================

    path("fee-plan/create",FeePlanCreateAPIView.as_view(),),

    path("fee-plan",FeePlanListAPIView.as_view(),),

    path("fee-plan/<uuid:fee_plan_id>",FeePlanUpdateAPIView.as_view(),),


    # ====================================
    #  staff APIs
    # ====================================

    path("staff/create",CreateStaffAPIView.as_view(),),

    path("staff",GetStaffAPIView.as_view(),),

    path("staff/<uuid:staff_id>",UpdateStaffAPIView.as_view(),),

    path("staff/download-template",DownloadStaffTemplateAPIView.as_view(),),

    path("staff/bulk-upload",BulkUploadStaffAPIView.as_view(),),

    path("staff/documents/create",CreateStaffDocumentAPIView.as_view(),),

    path("staff/documents",StaffDocumentListAPIView.as_view(),),

    path("staff/documents/<uuid:document_id>",UpdateStaffDocumentAPIView.as_view(),),

    # ====================================
    #  ptm APIs
    # ====================================

    path("ptm/create",CreateParentTeacherMeetingAPIView.as_view(),),

    path("ptm",ParentTeacherMeetingListAPIView.as_view(),),

    path("ptm/<uuid:meeting_id>",UpdateParentTeacherMeetingAPIView.as_view(),),

    path("ptm/attendance",BulkPTMAttendanceAPIView.as_view(),),

    # ====================================
    #  calendar APIs
    # ====================================

    path("event/create",CreateCalendarEventAPIView.as_view(),),

    path("event",CalendarEventListAPIView.as_view(),),

    path("event/<uuid:event_id>",UpdateCalendarEventAPIView.as_view(),),

    # ====================================
    #  subject  APIs
    # ====================================

    path("subject/create",CreateSubjectAPIView.as_view(),),

    path("subject",SubjectListAPIView.as_view(),),

    path("subject/<uuid:subject_id>",SubjectUpdateAPIView.as_view(),),

    path("subject-assign-grade",GradeSubjectAssignAPIView.as_view(),),

    # ====================================
    #  Homework   APIs
    # ====================================

    path("homework/create",CreateHomeworkAPIView.as_view(),),

    path("admin/homework/create",AdminCreateHomeworkAPIView.as_view()),

    path("homework",HomeworkListAPIView.as_view(),),

    path("homework/<uuid:homework_id>",HomeworkUpdateAPIView.as_view(),),

    path("homework/submissions/<uuid:homework_id>",TeacherHomeworkSubmissionListAPIView.as_view(),),

    path("homework/check/<uuid:submission_id>",TeacherCheckHomeworkAPIView.as_view(),),

    # ====================================
    #  Assignment   APIs
    # ====================================


    path("assignment/create",CreateAssignmentAPIView.as_view(),),

    path("assignment",AssignmentListAPIView.as_view(),),

    path("assignment/<uuid:assignment_id>",AssignmentUpdateAPIView.as_view(),),

    path("assignment/submissions/<uuid:assignment_id>",TeacherAssignmentSubmissionListAPIView.as_view(),),

    path("assignment/check/<uuid:submission_id>",TeacherCheckAssignmentAPIView.as_view(),),

    # ====================================
    #  Transport   APIs
    # ====================================

    path("vehicle/create",CreateVehicleAPIView.as_view(),),

    path("vehicle",VehicleListAPIView.as_view(),),

    path("vehicle/<uuid:vehicle_id>",UpdateVehicleAPIView.as_view(),),

    path("vehicle/documents/create",CreateVehicleDocumentAPIView.as_view(),),

    path("vehicle/documents",VehicleDocumentListAPIView.as_view(),),

    path("vehicle/documents/<uuid:document_id>",UpdateVehicleDocumentAPIView.as_view(),),

    path("stop/create",CreateStopAPIView.as_view(),),

    path("stop",StopListAPIView.as_view(),),

    path("stop/<uuid:stop_id>",UpdateStopAPIView.as_view(),),


    path("route/create",CreateRouteAPIView.as_view(),),

    path("route",RouteListAPIView.as_view(),),

    path("route/details/<uuid:route_id>",RouteDetailsAPIView.as_view(),),

    path("route/<uuid:route_id>",UpdateRouteAPIView.as_view(),),

    path("route-stop/create",CreateRouteStopAPIView.as_view(),),

    path("route-stop",RouteStopListAPIView.as_view(),),

    path("route-stop/<uuid:route_stop_id>",UpdateRouteStopAPIView.as_view(),),

    path("vehicle/assignment/create",CreateVehicleAssignmentAPIView.as_view(),),

    path("vehicle/assignment",VehicleAssignmentListAPIView.as_view(),),

    path("vehicle/assignment/<uuid:assignment_id>",AssignmentUpdateAPIView.as_view(),),


    path("student/transport/create",CreateStudentTransportAPIView.as_view(),),

    path("student/transport",StudentTransportListAPIView.as_view(),),

    path("student/transport/<uuid:student_transport_id>",UpdateStudentTransportAPIView.as_view(),),

    path("my-assigned-vehicle",MyAssignedVehicleAPIView.as_view(),),

    path("trip/create",CreateTripAPIView.as_view(),),

    path("trip",TripListAPIView.as_view(),),

    path("trip/<uuid:trip_id>",UpdateTripAPIView.as_view(),),

    path("trip/attendance/create",CreateTripAttendanceAPIView.as_view(),),

    path("trip/attendance",TripAttendanceListAPIView.as_view(),),

    path("trip/attendance/<uuid:attendance_id>",UpdateTripAttendanceAPIView.as_view(),),

    path("live-location/update",UpdateLiveLocationAPIView.as_view(),),

    path("live-location",LiveLocationAPIView.as_view(),),

    path("location/history",LocationHistoryAPIView.as_view(),),

    path("trip/start/<uuid:trip_id>",StartTripAPIView.as_view(),),

    path("trip/end/<uuid:trip_id>",EndTripAPIView.as_view(),),

    path("transport/fee/create",CreateTransportFeeRuleAPIView.as_view(),),

    path("transport/fee",TransportFeeRuleListAPIView.as_view(),),

    path("transport/fee/<uuid:rule_id>",UpdateTransportFeeRuleAPIView.as_view(),),

    path("transport/fee/<uuid:rule_id>/delete",DeleteTransportFeeRuleAPIView.as_view(),),

    path("trip/schedule/create", CreateTripScheduleAPIView.as_view()),

    path("trip/schedule", TripScheduleListAPIView.as_view()),

    path("trip/schedule/<uuid:schedule_id>", UpdateTripScheduleAPIView.as_view()),

    path("trip/schedule/<uuid:schedule_id>/students", TripScheduleStudentsAPIView.as_view()),

    path("driver/today-trips", DriverTodayTripsAPIView.as_view()),

    path("driver/trip/start", StartScheduledTripAPIView.as_view()),




    # ====================================
    #  Examination   APIs
    # ====================================


    path("exam-types/create",ExaminationTypeCreateAPIView.as_view(),),

    path("exam-type",ExaminationTypeListAPIView.as_view(),),

    path("exam-type/<uuid:examination_type_id>",ExaminationTypeUpdateAPIView.as_view(),),

    path("exam/create",ExaminationCreateAPIView.as_view(),),

    path("exam",ExaminationListAPIView.as_view(),),

    path("exam/<uuid:examination_id>",ExaminationUpdateAPIView.as_view(),),

    path("exam/grade/create/<uuid:examination_id>",ExaminationGradeCreateAPIView.as_view(),),

    path("exam/grade/<uuid:examination_id>",ExaminationGradeListAPIView.as_view(),),

    path("exam/grade/<uuid:grade_id>",ExaminationGradeUpdateAPIView.as_view(),),

    path("grade-subject",GradeSubjectListAPIView.as_view(),),

    path("exam/grade-subject",ExaminationGradeSubjectListAPIView.as_view(),),

    path("exam/schedule/create",ExaminationScheduleCreateAPIView.as_view()),

    path("exam/schedule/<uuid:examination_id>",ExaminationScheduleListAPIView.as_view(),),

    path("exam/schedule/<uuid:schedule_id>",ExaminationScheduleUpdateAPIView.as_view(),),

    path("exam/status/update",ExaminationStatusUpdateAPIView.as_view(),),

    path("exam/grade-configurations/create",GradeConfigurationCreateAPIView.as_view(),),

    path("exam/grade-configurations",GradeConfigurationListAPIView.as_view(),),

    path("exam/grade-configurations/<uuid:configuration_id>",GradeConfigurationUpdateAPIView.as_view(),),

    path("exam/<uuid:examination_id>/grades/<uuid:grade_id>/subjects/<uuid:subject_id>/marks/upload",ExaminationMarksUploadAPIView.as_view(),),

    path("exam/results/<uuid:examination_id>",ExaminationResultListAPIView.as_view(),),

    path("generate/hall-ticket",GenerateHallTicketAPIView.as_view()),

    path("hall-tickets",HallTicketListAPIView.as_view(),),

    path("hall-ticket/preview",HallTicketPreviewAPIView.as_view(),),

    path("generate/report-card",GenerateReportCardAPIView.as_view()),

    path("report-cards",ReportCardListAPIView.as_view(),),

    path("report-card/preview",ReportCardPreviewAPIView.as_view(),),


    path("gallery/category",GalleryCategoryAPIView.as_view(),),

    path("gallery/category/<uuid:category_id>",GalleryCategoryAPIView.as_view(),),

    path("gallery/create",GalleryCreateAPIView.as_view(),),

    path("gallery",GalleryListAPIView.as_view(),),

    # path("gallery/<uuid:gallery_id>",GalleryDetailAPIView.as_view(),),

    path("gallery/<uuid:gallery_id>",GalleryUpdateAPIView.as_view()),

    path("gallery/<uuid:gallery_id>",GalleryDeleteAPIView.as_view(),),

    path("gallery/<uuid:gallery_id>/image/<uuid:image_id>",GalleryImageDeleteAPIView.as_view()),

    path("gallery/<uuid:gallery_id>/video/<uuid:video_id>",GalleryVideoDeleteAPIView.as_view(),),

    path("deleted/media",DeletedGalleryMediaAPIView.as_view(),),

    path("feedback-categories/create",FeedbackCategoryCreateAPIView.as_view(),),

    path("feedback-categories",FeedbackCategoryListAPIView.as_view(),),

    path("feedback-categories/<uuid:category_id>",FeedbackCategoryUpdateAPIView.as_view(),),

    path("feedback",FeedbackListAPIView.as_view(),),

    path("feedback/<uuid:feedback_id>/responses",FeedbackResponseCreateAPIView.as_view(),),

    path("feedback/<uuid:feedback_id>/status",FeedbackStatusUpdateAPIView.as_view(),),

    path("remarks-categories/create",RemarkCategoryCreateAPIView.as_view(),),

    path("remarks-categories",RemarkCategoryListAPIView.as_view(),),

    path("remarks-categories/<uuid:category_id>",RemarkCategoryUpdateAPIView.as_view(),),

    path("remarks/create",RemarkCreateAPIView.as_view(),),

    path("remarks",RemarkListAPIView.as_view()),

    path("remarks/<uuid:remark_id>",RemarkUpdateAPIView.as_view(),),

    path("remarks/delete/<uuid:remark_id>",RemarkDeleteAPIView.as_view(),),

    path("student-attendance/create",BulkMarkStudentAttendanceAPIView.as_view(),),

    path("student-attendance",StudentAttendanceListAPIView.as_view(),),

    path("student-attendance/<uuid:attendance_id>",UpdateStudentAttendanceAPIView.as_view(),),

    path("staff-attendance/create",BulkMarkStaffAttendanceAPIView.as_view(),),

    path("staff-attendance/mark", MarkMyStaffAttendanceAPIView.as_view(),),

    path("staff-attendance",StaffAttendanceListAPIView.as_view(),),

    path("staff-attendance/<uuid:attendance_id>",UpdateStaffAttendanceAPIView.as_view(),),

    path("staff-attendance/summary",StaffAttendanceSummaryAPIView.as_view(),),

    path("staff/leave/apply",StaffLeaveRequestAPIView.as_view()),

    path("student/leaves",StudentLeaveListAPIView.as_view(),),

    path("staff/leaves",StaffLeaveListAPIView.as_view(),),

    path("student/leave/review/<uuid:leave_id>",StudentLeaveReviewAPIView.as_view(),),

    path("staff/leave/review/<uuid:leave_id>",StaffLeaveReviewAPIView.as_view(),),

    path("student/attendance/summary",StudentAttendanceSummaryAPIView.as_view(),),

    path("student/attendance/profile",StudentAttendanceProfileAPIView.as_view(),),

    path("support/tickets", AdminSupportTicketsAPIView.as_view()),

    path("support/ticket-details", AdminSupportTicketDetailAPIView.as_view()),

    path("support/reply", AdminReplySupportTicketAPIView.as_view()),

    path("support/ticket/update", AdminUpdateSupportTicketStatusAPIView.as_view()),

    path("timetable-term/create",TimetableTermCreateAPIView.as_view(),),

    path("timetable-term",TimetableTermListAPIView.as_view(),),

    path("timetable-term/<uuid:term_id>",TimetableTermUpdateAPIView.as_view(),),

    path("timetable/period/create",TimetablePeriodCreateAPIView.as_view(),),

    path("timetable/period",TimetablePeriodListAPIView.as_view(),),

    path("timetable/period/<uuid:period_id>",TimetablePeriodUpdateAPIView.as_view(),),

    path("timetable/period/<uuid:period_id>/delete",TimetablePeriodDeleteAPIView.as_view(),),

    path("timetable/create",TimetableCreateAPIView.as_view(),),

    path("timetable",TimetableListAPIView.as_view(),),

    path("timetable/<uuid:timetable_id>",TimetableUpdateAPIView.as_view(),),

    path("timetable/<uuid:timetable_id>/delete",TimetableDeleteAPIView.as_view(),),

    path("timetable/bulk/upload",BulkUploadTimetableAPIView.as_view(),),

    path("timetable/bulk/sample",DownloadTimetableTemplateAPIView.as_view(),),

    path("teacher/schedule",TeacherScheduleListAPIView.as_view(),),

    path("teacher/schedule/<uuid:teacher_id>",TeacherScheduleAPIView.as_view()),

    path("assign/teacher/substitute",AssignTeacherSubstitutionAPIView.as_view(),),

    path("teacher/substitutions",TeacherSubstitutionListAPIView.as_view(),),

    path("bulletin/categories/create",BulletinCategoryCreateAPIView.as_view(),),

    path("bulletin/categories",BulletinCategoryListAPIView.as_view(),),

    path("bulletin/categories/<uuid:category_id>",BulletinCategoryUpdateAPIView.as_view(),),

    path("bulletin/categories/<uuid:category_id>/delete",BulletinCategoryDeleteAPIView.as_view(),),

    path("bulletin",BulletinListAPIView.as_view(),),

    path("bulletin/create",BulletinCreateAPIView.as_view(),),

    path("bulletin/<uuid:bulletin_id>",BulletinUpdateAPIView.as_view(),),

    path("bulletin/<uuid:bulletin_id>/delete",BulletinDeleteAPIView.as_view(),),

    path("calendar/create",AcademicCalendarAPIView.as_view()),

    path("calendar",AcademicCalendarLISTAPIView.as_view(),),

    path("calendar/<uuid:calendar_id>",AcademicCalendarUpdateAPIView.as_view(),),

    path("calendar-weekend-rule/create",AcademicCalendarWeekendRuleCreateAPIView.as_view(),),

    path("calendar-weekend-rule",AcademicCalendarWeekendRuleLISTAPIView.as_view(),),

    path("calendar-weekend-rule/<uuid:rule_id>",AcademicCalendarWeekendRuleUpdateAPIView.as_view(),),

    path("calendar-weekend-rule/<uuid:rule_id>/delete/",AcademicCalendarWeekendRuleDeleteAPIView.as_view(),),

    #Family zone

    path("feeds",FeedListAPIView.as_view(),),

    path("feeds/create",FeedCreateAPIView.as_view(),),

    path("feeds/<uuid:feed_id>/update",FeedUpdateAPIView.as_view()),

    path("feeds/<uuid:feed_id>/delete",FeedDeleteAPIView.as_view()),

    path("feeds-categories/create",FeedCategoryCreateAPIView.as_view(),),

    path("feeds-categories",FeedCategoryListAPIView.as_view(),),

    path("feeds-categories/<uuid:category_id>",FeedCategoryDetailAPIView.as_view(),),

    path("feeds/<uuid:feed_id>/diy-materials",DIYMaterialsAPIView.as_view(),),

    path("feeds/<uuid:feed_id>/diy-steps",DIYStepsAPIView.as_view(),),

    path("feeds/<uuid:feed_id>/diy-content",DIYContentUpdateAPIView.as_view(),),

    path("activities/create",ActivitiesCreateAPIView.as_view()),

    path("activities",ActivitiesListAPIView.as_view(),),

    path("activities/<uuid:activity_id>", ActivitiesUpdateAPIView.as_view(), ),

    path("vocabbee/dashboard",DashboardAPIView.as_view(),),

    path("vocabbee/grades", GradesList.as_view()),
    path("vocabbee/grades/update", GradesList.as_view()),  # PUT
    path("vocabbee/grades/delete", GradesList.as_view()),

    path("vocabbee/subject", SubjectCrud.as_view()),
    path("vocabbee/subject/<uuid:subject_id>", SubjectDeleteAPIView.as_view()),
    # DELETE
    path("vocabbee/words", WordsCrud.as_view()),  # crud
    # path("words/audio", WordsAudio.as_view()),  # get audio from sf
    path("vocabbee/words/bulk", UploadWords.as_view()),  # excel upload

    path("feels",FeelsListAPIView.as_view(),),

    path("feels/create",FeelsCreateAPIView.as_view(),),

    path("feels/<uuid:feel_id>/update",FeelsUpdateAPIView.as_view(),),

    path("feels/<uuid:feel_id>/delete",FeelsDeleteAPIView.as_view(),),


    path("vocabbee/tournament", TournamentCreateAPIView.as_view()),
    path("vocabbee/tournament-details/<uuid:tournament_id>", TournamentDetailsAPIView.as_view()),
    path("vocabbee/tournament-assign-grades/<uuid:tournament_id>", TournamentAssignGradesAPIView.as_view()),

    path("vocabbee/tournaments/available-words", TournamentAvailableWordsAPIView.as_view()),
    path("vocabbee/tournaments/assign-words/<uuid:tournament_id>", TournamentAssignQuestionsAPIView.as_view()),
    path("vocabbee/tournaments/cancel/<uuid:tournament_id>", TournamentCancelAPIView.as_view()),
    path("vocabbee/tournaments/validate/<uuid:tournament_id>", TournamentPublishAPIView.as_view()),


    # Curriculum
    path("curriculum", CurriculumListAPIView.as_view()),
    path("curriculum/create", CurriculumCreateAPIView.as_view()),
    path("curriculum/<uuid:curriculum_id>/update", CurriculumUpdateAPIView.as_view()),
    path("curriculum/<uuid:curriculum_id>/delete", CurriculumDeleteAPIView.as_view()),

    # Category
    path("curriculum/categories", CurriculumCategoryListAPIView.as_view()),
    path("curriculum/categories/create", CurriculumCategoryCreateAPIView.as_view()),
    path("curriculum/categories/<uuid:category_id>/update", CurriculumCategoryUpdateAPIView.as_view()),
    path("curriculum/categories/<uuid:category_id>/delete", CurriculumCategoryDeleteAPIView.as_view()),

    # Subject
    path("curriculum/subjects", CurriculumSubjectListAPIView.as_view()),
    path("curriculum/subjects/create", CurriculumSubjectCreateAPIView.as_view()),
    path("curriculum/subjects/<uuid:subject_id>/update", CurriculumSubjectUpdateAPIView.as_view()),
    path("curriculum/subjects/<uuid:subject_id>/delete", CurriculumSubjectDeleteAPIView.as_view()),

    # Lesson
    path("curriculum/lessons", CurriculumLessonListAPIView.as_view()),
    path("curriculum/lessons/create", CurriculumLessonCreateAPIView.as_view()),
    path("curriculum/lessons/<uuid:lesson_id>/update", CurriculumLessonUpdateAPIView.as_view()),
    path("curriculum/lessons/<uuid:lesson_id>/delete", CurriculumLessonDeleteAPIView.as_view()),
    path("curriculum/lessons/template/download",DownloadCurriculumLessonTemplateAPIView.as_view()),
    path("curriculum/lessons/bulk/upload",BulkUploadCurriculumLessonAPIView.as_view()),

    # Lesson Pages
    path("curriculum/lessons/<uuid:lesson_id>/pages", CurriculumLessonPageListAPIView.as_view()),
    path("curriculum/lessons/<uuid:lesson_id>/pages/create", CurriculumLessonPageCreateAPIView.as_view()),
    path("curriculum/pages/<uuid:page_id>/update", CurriculumLessonPageUpdateAPIView.as_view()),
    path("curriculum/pages/<uuid:page_id>/delete", CurriculumLessonPageDeleteAPIView.as_view()),

    # Page Contents
    path("curriculum/pages/<uuid:page_id>/contents", CurriculumPageContentListAPIView.as_view()),
    path("curriculum/pages/<uuid:page_id>/contents/create", CurriculumPageContentCreateAPIView.as_view()),
    path("curriculum/contents/<uuid:content_id>/update", CurriculumPageContentUpdateAPIView.as_view()),
    path("curriculum/contents/<uuid:content_id>/delete", CurriculumPageContentDeleteAPIView.as_view()),

    path("assessment/create", AssessmentCreateAPIView.as_view(),),
    path("assessment", AssessmentListAPIView.as_view(),),
    path("assessment/detail/<uuid:assessment_id>", AssessmentDetailAPIView.as_view(),),
    path("assessment/<uuid:assessment_id>", AssessmentUpdateAPIView.as_view(),),
    path("assessment/delete/<uuid:assessment_id>", AssessmentDeleteAPIView.as_view(),),

    # Step 2 - Lessons
    path("assessment/lessons", AssessmentLessonListAPIView.as_view(),),
    path("assessment/<uuid:assessment_id>/lessons", AssessmentLessonUpdateAPIView.as_view(),),

    # Step 3 - Questions
    path("assessment/<uuid:assessment_id>/questions/add", AssessmentQuestionAddAPIView.as_view(),),
    path("assessment/<uuid:assessment_id>/questions/reorder", AssessmentQuestionReorderAPIView.as_view(),),
    path("assessment/<uuid:assessment_id>/questions/delete/<uuid:question_id>", AssessmentQuestionRemoveAPIView.as_view(),),

    # Step 4 - Publish / status
    path("assessment/<uuid:assessment_id>/publish", AssessmentPublishAPIView.as_view(),),
    path("assessment/<uuid:assessment_id>/status", AssessmentStatusUpdateAPIView.as_view(),),

    # Question bank + Question editor
    path("assessment/question-bank/create", AssessmentQuestionBankCreateAPIView.as_view(),),
    path("assessment/question-bank", AssessmentQuestionBankListAPIView.as_view(),),
    path("assessment/question-bank/detail/<uuid:question_id>", AssessmentQuestionBankDetailAPIView.as_view(),),
    path("assessment/question-bank/<uuid:question_id>", AssessmentQuestionBankUpdateAPIView.as_view(),),
    path("assessment/question-bank/delete/<uuid:question_id>", AssessmentQuestionBankDeleteAPIView.as_view(),),

    # Bulk upload (1 Upload -> 2 Validate -> 3 Import)
    # path("assessment/question-bank/import/template", AssessmentQuestionImportTemplateAPIView.as_view(),),
    # path("assessment/question-bank/import/validate", AssessmentQuestionImportValidateAPIView.as_view(),),
    # path("assessment/question-bank/import/<uuid:import_id>", AssessmentQuestionImportAPIView.as_view(),),

    path("assessment/question-bank/download-template", DownloadAssessmentQuestionTemplateAPIView.as_view(),),
    path("assessment/question-bank/bulk-upload", BulkUploadAssessmentQuestionAPIView.as_view(),),

    path("teacher/dashboard", TeacherDashboardAPIView.as_view(),),

    path("dashboard/school",SchoolDashboardAPIView.as_view(),),

    path("dashboard/homework", HomeworkDashboardAPIView.as_view(),),

    path("principal/dashboard", PrincipalDashboardAPIView.as_view(),),

    path("dashboard/exam",ExamResultsAnalyticsAPIView.as_view()),

    path("dashboard/staff",StaffDashboardAPIView.as_view(),),

    path("dashboard/transport",TransportDashboardAPIView.as_view()),

    path("dashboard/student",StudentDashboardAPIView.as_view()),

    path("school/management/dashboard",SchoolManagementDashboardAPIView.as_view()),

    path("calendar/dashboard",AcademicCalendarDashboardAPIView.as_view()),

    path("dashboard/calendar/principal",PrincipalCalendarDashboardAPIView.as_view()),

    path("teacher/dashboard",TeacherDashboardAPIView.as_view()),

    path("principal/web/dashboard",PrincipalWebDashboardAPIView.as_view()),


    path("messaging/inbox", TeacherInboxAPIView.as_view(),),

    path("messaging/conversations/<uuid:conversation_id>/parent", TeacherConversationParentAPIView.as_view(),),

    path("messaging/conversations/<uuid:conversation_id>/messages", TeacherMessageLISTAPIView.as_view(),),

    path("messaging/conversations/<uuid:conversation_id>/messages/send", TeacherMessageSendAPIView.as_view(),),

    path("messaging/conversations/<uuid:conversation_id>/priority", TeacherConversationPriorityAPIView.as_view(),),

    path("messaging/profile", MyChatProfileAPIView.as_view(),),

    path("messaging/profile/save", SaveMyChatProfileAPIView.as_view(),),

    path("banner/create", BannerCreateAPIView.as_view(),),

    path("banner", BannerListAPIView.as_view(),),

    path("banner/<uuid:banner_id>",BannerUpdateAPIView.as_view()),

    path("banner/<uuid:banner_id>/delete", BannerDeleteAPIView.as_view(),),

    path("notifications/send", SendNotificationAPIView.as_view()),

    path("notifications", NotificationListAPIView.as_view()),

    path("hall-tickets/print", HallTicketPrintAPIView.as_view()),

    path("report-cards/print", ReportCardPrintAPIView.as_view()),





]