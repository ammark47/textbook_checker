from django.urls import URLPattern, path

from apps.analyses.api import views

urlpatterns: list[URLPattern] = [
    path(
        "documents/<uuid:document_id>/analyses/",
        views.DocumentAnalysesView.as_view(),
        name="document-analyses",
    ),
    path(
        "analyses/<uuid:analysis_run_id>/",
        views.AnalysisRunDetailView.as_view(),
        name="analysis-detail",
    ),
    path(
        "analyses/<uuid:analysis_run_id>/findings/",
        views.FindingListView.as_view(),
        name="analysis-findings",
    ),
    path(
        "analyses/<uuid:analysis_run_id>/concepts/",
        views.ConceptListView.as_view(),
        name="analysis-concepts",
    ),
    path(
        "analyses/<uuid:analysis_run_id>/concepts/<uuid:concept_id>/",
        views.ConceptDetailView.as_view(),
        name="analysis-concept-detail",
    ),
    path(
        "analyses/<uuid:analysis_run_id>/sections/",
        views.SectionScoreListView.as_view(),
        name="analysis-sections",
    ),
    path(
        "analyses/<uuid:analysis_run_id>/graph/",
        views.ConceptGraphView.as_view(),
        name="analysis-graph",
    ),
    path("findings/<uuid:finding_id>/", views.FindingDetailView.as_view(), name="finding-detail"),
]
