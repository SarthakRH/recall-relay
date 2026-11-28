from django.urls import path

from cases import photo_views, views, workflow_views

urlpatterns = [
    path("screenings", views.ScreeningView.as_view(), name="screening"),
    path("cases", views.CaseListView.as_view(), name="case-list"),
    path("cases/<str:case_id>", views.CaseDetailView.as_view(), name="case-detail"),
    path("cases/<str:case_id>/evidence", workflow_views.CaseEvidenceView.as_view(), name="case-evidence"),
    path("cases/<str:case_id>/photos", photo_views.PhotoUploadView.as_view(), name="case-photo-upload"),
    path(
        "cases/<str:case_id>/photos/<str:photo_id>",
        photo_views.PhotoStatusView.as_view(),
        name="case-photo-status",
    ),
    path(
        "cases/<str:case_id>/photos/<str:photo_id>/evidence",
        photo_views.PhotoAttachView.as_view(),
        name="case-photo-attach",
    ),
    path(
        "cases/<str:case_id>/photos/<str:photo_id>/retry",
        photo_views.PhotoRetryView.as_view(),
        name="case-photo-retry",
    ),
    path(
        "cases/<str:case_id>/photos/<str:photo_id>/content",
        photo_views.PhotoContentView.as_view(),
        name="case-photo-content",
    ),
    path("cases/<str:case_id>/tasks", workflow_views.CaseTaskView.as_view(), name="case-tasks"),
    path("cases/<str:case_id>/proposals", workflow_views.CaseProposalView.as_view(), name="case-proposals"),
    path("cases/<str:case_id>/close", workflow_views.CaseCloseView.as_view(), name="case-close"),
    path("cases/<str:case_id>/reopen", workflow_views.CaseReopenView.as_view(), name="case-reopen"),
    path("tasks", workflow_views.MyTasksView.as_view(), name="my-tasks"),
    path("tasks/<str:task_id>/reply", workflow_views.TaskReplyView.as_view(), name="task-reply"),
    path(
        "proposals/<str:proposal_id>/decision",
        workflow_views.ProposalDecisionView.as_view(),
        name="proposal-decision",
    ),
    path(
        "actions/<str:hold_id>/acknowledgements",
        workflow_views.AcknowledgementView.as_view(),
        name="acknowledgements",
    ),
]
