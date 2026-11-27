"""Retrieve source passages using PostgreSQL vector similarity."""

import math
import os

from dotenv import dotenv_values
from openai import OpenAI
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session
from backend.app.knowledge_errors import KnowledgeConfigurationError

from backend.app.knowledge_ingestion import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL,
    PROJECT_ROOT,
)
from backend.app.models import (
    KnowledgeChunkRecord,
    KnowledgeDocumentRecord,
)


class KnowledgeSearchRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    query: str = Field(min_length=1, max_length=1500)
    top_k: int = Field(default=3, ge=1, le=10, strict=True)
    include_synthetic: StrictBool = False
    source_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
    )


def embed_query(query: str) -> list[float]:
    """Embed a question using the same model as the document corpus."""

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
        raise KnowledgeConfigurationError("OPENAI_API_KEY is missing.")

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
            input=[query],
        )

    if len(response.data) != 1 or response.data[0].index != 0:
        raise ValueError("The query embedding response is invalid.")

    vector = response.data[0].embedding

    if len(vector) != EMBEDDING_DIMENSIONS:
        raise ValueError("The query embedding has the wrong dimension.")

    if not all(math.isfinite(value) for value in vector):
        raise ValueError("The query embedding contains non-finite values.")

    if not any(value != 0 for value in vector):
        raise ValueError("The query embedding is a zero vector.")

    return vector


def search_knowledge(
    request: KnowledgeSearchRequest,
    engine,
) -> dict:
    """Return ranked passages and provenance without generating an answer."""

    conditions = [
        KnowledgeDocumentRecord.is_active.is_(True),
        KnowledgeDocumentRecord.embedding_model == EMBEDDING_MODEL,
    ]

    if not request.include_synthetic:
        conditions.append(
            KnowledgeDocumentRecord.is_synthetic.is_(False)
        )

    if request.source_key is not None:
        conditions.append(
            KnowledgeDocumentRecord.source_key == request.source_key
        )

    # Avoid an embedding request when no eligible passages exist.
    eligible_query = (
        select(KnowledgeChunkRecord.id)
        .join(
            KnowledgeDocumentRecord,
            KnowledgeChunkRecord.document_id
            == KnowledgeDocumentRecord.id,
        )
        .where(*conditions)
        .limit(1)
    )

    with Session(engine) as session:
        eligible_id = session.scalar(eligible_query)

    if eligible_id is None:
        return {
            "status": "no_eligible_sources",
            "query": request.query,
            "embedding_model": EMBEDDING_MODEL,
            "include_synthetic": request.include_synthetic,
            "matches": [],
        }

    # No database transaction is held during the external API request.
    query_vector = embed_query(request.query)

    distance = KnowledgeChunkRecord.embedding.cosine_distance(
        query_vector
    ).label("cosine_distance")

    statement = (
        select(
            KnowledgeChunkRecord,
            KnowledgeDocumentRecord,
            distance,
        )
        .join(
            KnowledgeDocumentRecord,
            KnowledgeChunkRecord.document_id
            == KnowledgeDocumentRecord.id,
        )
        .where(*conditions)
        .order_by(
            distance,
            KnowledgeDocumentRecord.id,
            KnowledgeChunkRecord.chunk_index,
        )
        .limit(request.top_k)
    )

    matches = []

    with Session(engine) as session:
        for chunk, document, cosine_distance in session.execute(statement):
            numeric_distance = float(cosine_distance)

            if not math.isfinite(numeric_distance):
                raise ValueError("Search returned an invalid distance.")

            matches.append(
                {
                    "citation_id": f"chunk:{chunk.id}",
                    "document_id": str(document.id),
                    "chunk_id": str(chunk.id),
                    "chunk_index": chunk.chunk_index,
                    "title": document.title,
                    "source_key": document.source_key,
                    "source_uri": document.source_uri,
                    "source_version": document.source_version,
                    "source_locator": chunk.source_locator,
                    "content_sha256": document.content_sha256,
                    "is_synthetic": document.is_synthetic,
                    "cosine_distance": numeric_distance,
                    "content_text": chunk.content_text,
                }
            )

    return {
        "status": "candidates_found" if matches else "no_results",
        "query": request.query,
        "embedding_model": EMBEDDING_MODEL,
        "include_synthetic": request.include_synthetic,
        "matches": matches,
    }