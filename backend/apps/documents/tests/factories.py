import hashlib
import uuid

import factory
from django.contrib.auth.models import User
from django.core.files.base import ContentFile

from apps.core.models import ProcessingStatus
from apps.documents.models import (
    BlockType,
    Document,
    DocumentFormat,
    IngestionRun,
    Section,
    SectionKind,
    TextBlock,
)

PLACEHOLDER_PDF = b"%PDF-1.7\n% placeholder bytes for model tests\n%%EOF\n"


class UserFactory(factory.django.DjangoModelFactory[User]):
    class Meta:
        model = User
        skip_postgeneration_save = True

    username = factory.Sequence(lambda n: f"user{n}")
    email = factory.LazyAttribute(lambda o: f"{o.username}@example.com")
    password = factory.django.Password("correct-horse-battery-staple")


class DocumentFactory(factory.django.DjangoModelFactory[Document]):
    class Meta:
        model = Document

    class Params:
        content = PLACEHOLDER_PDF

    id = factory.LazyFunction(uuid.uuid7)
    owner = factory.SubFactory(UserFactory)
    title = factory.Sequence(lambda n: f"Textbook {n}")
    original_filename = "textbook.pdf"
    content_type = DocumentFormat.PDF
    file = factory.LazyAttribute(lambda o: ContentFile(o.content, name="original.pdf"))
    file_size = factory.LazyAttribute(lambda o: len(o.content))
    checksum = factory.LazyAttribute(lambda o: hashlib.sha256(o.content).hexdigest())


class IngestionRunFactory(factory.django.DjangoModelFactory[IngestionRun]):
    class Meta:
        model = IngestionRun

    document = factory.SubFactory(DocumentFactory)
    parser_version = "test-parser"
    status = ProcessingStatus.QUEUED


class SucceededIngestionRunFactory(IngestionRunFactory):
    status = ProcessingStatus.SUCCEEDED
    progress = 100
    page_count = 1
    section_count = 1
    word_count = 10


class SectionFactory(factory.django.DjangoModelFactory[Section]):
    class Meta:
        model = Section

    ingestion_run = factory.SubFactory(SucceededIngestionRunFactory)
    heading = factory.Sequence(lambda n: f"Section {n}")
    section_number = factory.Sequence(lambda n: str(n + 1))
    kind = SectionKind.CHAPTER
    depth = 0
    position = factory.Sequence(lambda n: n)


class TextBlockFactory(factory.django.DjangoModelFactory[TextBlock]):
    class Meta:
        model = TextBlock

    section = factory.SubFactory(SectionFactory)
    ingestion_run = factory.SelfAttribute("section.ingestion_run")
    block_type = BlockType.PARAGRAPH
    original_text = "A vector space is a set closed under addition."
    normalized_text = factory.SelfAttribute("original_text")
    page_number = 1
    position = factory.Sequence(lambda n: n)
