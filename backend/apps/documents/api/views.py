from typing import Any
from uuid import UUID

from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import generics, serializers, status
from rest_framework.parsers import MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.pagination import StandardPagination
from apps.documents import selectors, services
from apps.documents.api.serializers import (
    DocumentSerializer,
    DocumentUploadSerializer,
    IngestionRunSerializer,
    SectionSerializer,
    TextBlockSerializer,
    UploadResultSerializer,
)
from apps.documents.models import Document, Section


class DocumentListCreateView(generics.ListAPIView[Document]):
    serializer_class = DocumentSerializer

    def get_queryset(self) -> QuerySet[Document]:
        return selectors.documents_for(self.request.user)

    @extend_schema(
        request={"multipart/form-data": DocumentUploadSerializer},
        responses={202: UploadResultSerializer},
        description="Upload a PDF or DOCX textbook. Ingestion is queued in the background.",
    )
    def post(self, request: Request) -> Response:
        payload = DocumentUploadSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        document, run = services.upload_document(
            owner=request.user,  # type: ignore[arg-type]
            uploaded_file=payload.validated_data["file"],
            title=payload.validated_data.get("title"),
        )
        document = selectors.get_document(request.user, document.pk)
        return Response(
            {
                "document": DocumentSerializer(document).data,
                "ingestion_run": IngestionRunSerializer(run).data,
            },
            status=status.HTTP_202_ACCEPTED,
        )

    def get_parsers(self) -> list[Any]:
        if self.request is not None and self.request.method == "POST":
            return [MultiPartParser()]
        return super().get_parsers()


class DocumentDetailView(APIView):
    @extend_schema(responses=DocumentSerializer)
    def get(self, request: Request, document_id: UUID) -> Response:
        document = selectors.get_document(request.user, document_id)
        return Response(DocumentSerializer(document).data)

    @extend_schema(responses={204: None})
    def delete(self, request: Request, document_id: UUID) -> Response:
        document = selectors.get_document(request.user, document_id)
        services.delete_document(document=document)
        return Response(status=status.HTTP_204_NO_CONTENT)


class DocumentIngestionsView(generics.ListAPIView[Any]):
    serializer_class = IngestionRunSerializer

    def get_queryset(self) -> QuerySet[Any]:
        document = selectors.get_document(self.request.user, self.kwargs["document_id"])
        return selectors.ingestion_runs_for(self.request.user).filter(document=document)

    @extend_schema(
        request=None,
        responses={202: IngestionRunSerializer, 200: IngestionRunSerializer},
        description=(
            "Queue a re-ingestion with the current parser. Returns 200 with the existing run "
            "when one is already queued or running."
        ),
    )
    def post(self, request: Request, document_id: UUID) -> Response:
        document = selectors.get_document(request.user, document_id)
        run, created = services.request_ingestion(document=document)
        return Response(
            IngestionRunSerializer(run).data,
            status=status.HTTP_202_ACCEPTED if created else status.HTTP_200_OK,
        )


class IngestionRunDetailView(APIView):
    @extend_schema(responses=IngestionRunSerializer)
    def get(self, request: Request, ingestion_run_id: UUID) -> Response:
        run = selectors.get_ingestion_run(request.user, ingestion_run_id)
        return Response(IngestionRunSerializer(run).data)


class SectionListView(generics.ListAPIView[Section]):
    """Flat, position-ordered hierarchy; rebuild the tree with ``parent_id`` and ``depth``."""

    serializer_class = SectionSerializer

    def get_queryset(self) -> QuerySet[Section]:
        run = selectors.get_successful_ingestion_run(
            self.request.user, self.kwargs["ingestion_run_id"]
        )
        return selectors.sections_of(run)


class SectionDetailView(APIView):
    @extend_schema(
        responses=inline_serializer(
            "SectionWithBlocks",
            {
                "section": SectionSerializer(),
                "text_blocks": inline_serializer(
                    "PaginatedTextBlocks",
                    {
                        "count": serializers.IntegerField(),
                        "next": serializers.URLField(allow_null=True),
                        "previous": serializers.URLField(allow_null=True),
                        "results": TextBlockSerializer(many=True),
                    },
                ),
            },
        ),
        description="Section metadata with its text blocks (paginated by `page`/`page_size`).",
    )
    def get(self, request: Request, ingestion_run_id: UUID, section_id: UUID) -> Response:
        run = selectors.get_successful_ingestion_run(request.user, ingestion_run_id)
        section = selectors.get_section(run, section_id)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(selectors.text_blocks_of(section), request, view=self)
        blocks = paginator.get_paginated_response(TextBlockSerializer(page, many=True).data).data
        return Response({"section": SectionSerializer(section).data, "text_blocks": blocks})
