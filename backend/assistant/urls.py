from django.urls import path

from assistant import agent_views, views

urlpatterns = [
    path("cases/<str:case_id>/assistant/explain", views.CaseExplainView.as_view(), name="case-explain"),
    path(
        "cases/<str:case_id>/assistant/runs",
        agent_views.CaseAssistantRunsView.as_view(),
        name="case-assistant-runs",
    ),
    path("assistant/runs/<str:run_id>", agent_views.AssistantRunView.as_view(), name="assistant-run"),
    path(
        "assistant/runs/<str:run_id>/cancel",
        agent_views.AssistantRunCancelView.as_view(),
        name="assistant-run-cancel",
    ),
]
