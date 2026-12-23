from django.urls import URLPattern, path

from apps.documents.api import views

urlpatterns: list[URLPattern] = [
    path("documents/", views.DocumentListCreateView.as_view(), name="document-list"),
    path(
        "documents/<uuid:document_id>/",
        views.DocumentDetailView.as_view(),
        name="document-detail",
    ),
    path(
        "documents/<uuid:document_id>/ingestions/",
        views.DocumentIngestionsView.as_view(),
        name="document-ingestions",
    ),
    path(
        "ingestions/<uuid:ingestion_run_id>/",
        views.IngestionRunDetailView.as_view(),
        name="ingestion-detail",
    ),
    path(
        "ingestions/<uuid:ingestion_run_id>/sections/",
        views.SectionListView.as_view(),
        name="ingestion-sections",
    ),
    path(
        "ingestions/<uuid:ingestion_run_id>/sections/<uuid:section_id>/",
        views.SectionDetailView.as_view(),
        name="ingestion-section-detail",
    ),
]
