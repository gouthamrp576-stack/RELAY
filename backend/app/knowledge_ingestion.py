"""Prepare and ingest versioned knowledge documents."""

import hashlib
import math
import os
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values
from openai import OpenAI
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.models import (
    KnowledgeChunkRecord,
    KnowledgeDocumentRecord,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536

CHUNK_CHARACTERS = 1200
OVERLAP_CHARACTERS = 150
MAX_CHUNKS = 64


class SourceDocument(BaseModel):
    """Metadata and text supplied by the ingestion operator."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    source_key: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    source_uri: str = Field(min_length=1, max_length=2000)
    source_version: str = Field(min_length=1, max_length=100)
    content_text: str = Field(min_length=1, max_length=100_000)
    is_synthetic: StrictBool


def split_document(content: str) -> list[dict]:
    """Create overlapping passages with locations in the stored text."""

    if not content.strip():
        raise ValueError("The document is empty.")

    chunks = []
    start = 0

    while start < len(content):
        end = min(start + CHUNK_CHARACTERS, len(content))

        if end < len(content):
            # Prefer a word boundary in the latter half of the window.
            boundary = content.rfind(
                " ",
                start + CHUNK_CHARACTERS // 2,
                end,
            )
            if boundary != -1:
                end = boundary

        passage = content[start:end]

        if passage.strip():
            chunks.append(
                {
                    "chunk_index": len(chunks),
                    "content_text": passage,
                    "source_locator": f"Characters {start + 1}-{end}",
                }
            )

        if len(chunks) > MAX_CHUNKS:
            raise ValueError(
                f"This ingestion command supports at most {MAX_CHUNKS} chunks."
            )

        if end == len(content):
            break

        start = end - OVERLAP_CHARACTERS

    return chunks


def generate_embeddings(
    source: SourceDocument,
    chunks: list[dict],
) -> list[list[float]]:
    """Embed passages without opening a database transaction."""

    settings = dotenv_values(
        PROJECT_ROOT / ".env",
        encoding="utf-8-sig",
    )
    api_key = (
        os.getenv("OPENAI_API_KEY")
        or settings.get("OPENAI_API_KEY")
        or ""
    ).strip()

    if not api_key:
        raise ValueError("OPENAI_API_KEY is missing.")

    source_label = (
        "Synthetic development document"
        if source.is_synthetic
        else "Source document"
    )

    inputs = [
        f"{source_label}\nTitle: {source.title}\n\n{chunk['content_text']}"
        for chunk in chunks
    ]

    # Conservative input bound for this initial text ingestion pipeline.
    if any(len(value.encode("utf-8")) > 8000 for value in inputs):
        raise ValueError("A passage is too large for this ingestion pipeline.")

    with OpenAI(
        api_key=api_key,
        base_url="https://api.openai.com/v1",
        timeout=60.0,
        max_retries=0,
    ) as client:
        response = client.embeddings.create(
            model=EMBEDDING_MODEL,
            dimensions=EMBEDDING_DIMENSIONS,
            encoding_format="float",
            input=inputs,
        )

    ordered = sorted(response.data, key=lambda item: item.index)

    if [item.index for item in ordered] != list(range(len(inputs))):
        raise ValueError("The embedding response has missing or invalid indices.")

    vectors = []

    for item in ordered:
        vector = item.embedding

        if len(vector) != EMBEDDING_DIMENSIONS:
            raise ValueError("An embedding has the wrong dimension.")

        if not all(math.isfinite(value) for value in vector):
            raise ValueError("An embedding contains non-finite values.")

        if not any(value != 0 for value in vector):
            raise ValueError("An embedding is a zero vector.")

        vectors.append(vector)

    return vectors


def existing_document_result(
    session: Session,
    source: SourceDocument,
    content_hash: str,
    expected_chunks: int,
) -> dict | None:
    """Recognize an unchanged document or reject conflicting version reuse."""

    record = session.scalar(
        select(KnowledgeDocumentRecord).where(
            KnowledgeDocumentRecord.source_key == source.source_key,
            KnowledgeDocumentRecord.source_version == source.source_version,
            KnowledgeDocumentRecord.embedding_model == EMBEDDING_MODEL,
        )
    )

    if record is None:
        return None

    metadata_matches = (
        record.content_sha256 == content_hash
        and record.title == source.title
        and record.source_uri == source.source_uri
        and record.is_synthetic == source.is_synthetic
    )

    if not metadata_matches:
        raise ValueError(
            "This source version already exists with different content or "
            "metadata. Use a new source_version."
        )

    count = session.scalar(
        select(func.count())
        .select_from(KnowledgeChunkRecord)
        .where(KnowledgeChunkRecord.document_id == record.id)
    )

    if count != expected_chunks:
        raise ValueError(
            "The existing document has an unexpected chunk count. "
            "Review it before proceeding."
        )

    return {
        "created": False,
        "document_id": str(record.id),
        "chunk_count": count,
        "embedding_model": record.embedding_model,
        "is_active": record.is_active,
    }


def ingest_document(source: SourceDocument, engine) -> dict:
    """Save a complete document and its chunks atomically."""

    chunks = split_document(source.content_text)
    content_hash = hashlib.sha256(
        source.content_text.encode("utf-8")
    ).hexdigest()

    # Check before calling the paid embedding API.
    with Session(engine) as session:
        existing = existing_document_result(
            session, source, content_hash, len(chunks)
        )
        if existing is not None:
            return existing

    vectors = generate_embeddings(source, chunks)

    with Session(engine) as session:
        with session.begin():
            # The unique constraint also protects concurrent duplicate imports.
            statement = (
                insert(KnowledgeDocumentRecord)
                .values(
                    id=uuid4(),
                    **source.model_dump(),
                    content_sha256=content_hash,
                    embedding_model=EMBEDDING_MODEL,
                    is_active=False,
                )
                .on_conflict_do_nothing(
                    constraint="uq_knowledge_documents_source_version_model"
                )
                .returning(KnowledgeDocumentRecord.id)
            )

            document_id = session.execute(statement).scalar_one_or_none()

            if document_id is None:
                existing = existing_document_result(
                    session, source, content_hash, len(chunks)
                )
                if existing is None:
                    raise ValueError("Could not resolve the concurrent import.")
                return existing

            for chunk, vector in zip(chunks, vectors, strict=True):
                session.add(
                    KnowledgeChunkRecord(
                        document_id=document_id,
                        embedding=vector,
                        **chunk,
                    )
                )

            session.flush()

            result = {
                "created": True,
                "document_id": str(document_id),
                "chunk_count": len(chunks),
                "embedding_model": EMBEDDING_MODEL,
                "is_active": False,
            }

    return result