"""Activate reviewed public-source documents after integrity checks."""

import hashlib
import json

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.database import get_engine
from backend.app.knowledge_ingestion import (
    EMBEDDING_MODEL,
    PROJECT_ROOT,
    split_document,
)
from backend.app.models import (
    KnowledgeChunkRecord,
    KnowledgeDocumentRecord,
)
from experiments.ingest_public_knowledge import (
    DEFAULT_MANIFEST,
    load_documents,
)


def main():
    documents = load_documents(PROJECT_ROOT / DEFAULT_MANIFEST)
    results = []

    with Session(get_engine()) as session:
        with session.begin():
            database_name = session.execute(
                text("SELECT current_database()")
            ).scalar_one()

            for source in sorted(documents, key=lambda item: item.source_key):
                record = session.scalar(
                    select(KnowledgeDocumentRecord)
                    .where(
                        KnowledgeDocumentRecord.source_key
                        == source.source_key,
                        KnowledgeDocumentRecord.source_version
                        == source.source_version,
                        KnowledgeDocumentRecord.embedding_model
                        == EMBEDDING_MODEL,
                    )
                    .with_for_update()
                )

                if record is None:
                    raise ValueError(
                        f"Document has not been imported: {source.source_key}"
                    )

                expected_hash = hashlib.sha256(
                    source.content_text.encode("utf-8")
                ).hexdigest()

                if (
                    record.content_sha256 != expected_hash
                    or record.content_text != source.content_text
                    or record.title != source.title
                    or record.source_uri != source.source_uri
                    or record.is_synthetic is not False
                ):
                    raise ValueError(
                        f"Stored document differs from the reviewed bundle: "
                        f"{source.source_key}"
                    )

                chunks = session.scalars(
                    select(KnowledgeChunkRecord)
                    .where(KnowledgeChunkRecord.document_id == record.id)
                    .order_by(KnowledgeChunkRecord.chunk_index)
                ).all()

                expected_chunks = split_document(source.content_text)

                if len(chunks) != len(expected_chunks):
                    raise ValueError(
                        f"Unexpected chunk count: {source.source_key}"
                    )

                for stored, expected in zip(
                    chunks, expected_chunks, strict=True
                ):
                    if (
                        stored.chunk_index != expected["chunk_index"]
                        or stored.content_text != expected["content_text"]
                        or stored.source_locator != expected["source_locator"]
                    ):
                        raise ValueError(
                            f"Stored passage differs from the source: "
                            f"{source.source_key}"
                        )

                other_active_version = session.scalar(
                    select(KnowledgeDocumentRecord.id)
                    .where(
                        KnowledgeDocumentRecord.source_key
                        == source.source_key,
                        KnowledgeDocumentRecord.embedding_model
                        == EMBEDDING_MODEL,
                        KnowledgeDocumentRecord.is_active.is_(True),
                        KnowledgeDocumentRecord.id != record.id,
                    )
                    .limit(1)
                )

                if other_active_version is not None:
                    raise ValueError(
                        f"Another version is already active: "
                        f"{source.source_key}. Review it before switching."
                    )

                was_active = record.is_active
                record.is_active = True

                results.append(
                    {
                        "source_key": record.source_key,
                        "document_id": str(record.id),
                        "source_version": record.source_version,
                        "chunk_count": len(chunks),
                        "previously_active": was_active,
                        "is_active": True,
                        "is_synthetic": record.is_synthetic,
                    }
                )

    # Print success only after the transaction commits.
    print("Database:", database_name)
    print(json.dumps(results, indent=2))
    print()
    print("Active public-source documents checked:", len(results))
    print("No OpenAI requests were made.")


if __name__ == "__main__":
    try:
        main()
    except SQLAlchemyError:
        raise SystemExit(
            "FAIL: Database activation failed. "
            "Activation changes from this run were rolled back."
        )
    except (ValueError, OSError) as error:
        raise SystemExit(f"FAIL: {error}")