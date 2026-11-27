"""Tests for knowledge ingestion. No live OpenAI requests."""

import hashlib
import re
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import StatementError
from sqlalchemy.orm import Session

from backend.app import knowledge_ingestion as ingestion
from backend.app.database import get_engine
from backend.app.models import (
    KnowledgeChunkRecord,
    KnowledgeDocumentRecord,
)


@pytest.fixture(autouse=True)
def block_live_openai(monkeypatch):
    """Fail immediately if a test accidentally creates an API client."""

    def blocked_client(*args, **kwargs):
        raise AssertionError("Live OpenAI calls are forbidden in these tests.")

    monkeypatch.setattr(ingestion, "OpenAI", blocked_client)


@pytest.fixture
def source():
    return ingestion.SourceDocument(
        source_key=f"test-policy-{uuid4()}",
        title="Synthetic test recipient policy",
        source_uri="tests/fixtures/synthetic-policy.md",
        source_version="1.0",
        content_text=(
            "This is a synthetic recipient policy. "
            "The recipient accepts vegetarian meals. "
            "Allergen information must be supplied explicitly. "
            "A coordinator must review recipient acceptance.\n\n"
        ) * 20,
        is_synthetic=True,
    )


@pytest.fixture
def fake_embeddings(monkeypatch):
    def make_vectors(document, chunks):
        return [
            [1.0] + [0.0] * 1535
            for _ in chunks
        ]

    mock = Mock(side_effect=make_vectors)
    monkeypatch.setattr(ingestion, "generate_embeddings", mock)
    return mock


@pytest.fixture
def database(monkeypatch):
    """Use relay_test and roll back all changes after each test."""

    test_url = get_engine().url.set(database="relay_test")
    engine = create_engine(
        test_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
    )

    try:
        with engine.connect() as connection:
            outer_transaction = connection.begin()

            try:
                database_name = connection.execute(
                    text("SELECT current_database()")
                ).scalar_one()

                assert database_name == "relay_test"

                extension_version = connection.execute(
                    text(
                        "SELECT extversion FROM pg_extension "
                        "WHERE extname = 'vector'"
                    )
                ).scalar_one_or_none()

                assert extension_version is not None, (
                    "Enable pgvector in relay_test before running these tests."
                )

                # Application sessions use savepoints inside the test's
                # outer transaction, so their commits remain reversible.
                def test_session(bind):
                    return Session(
                        bind=bind,
                        join_transaction_mode="create_savepoint",
                    )

                monkeypatch.setattr(ingestion, "Session", test_session)

                yield connection

            finally:
                if outer_transaction.is_active:
                    outer_transaction.rollback()
    finally:
        engine.dispose()


def row_counts(connection, source_key):
    documents = connection.execute(
        select(func.count())
        .select_from(KnowledgeDocumentRecord)
        .where(KnowledgeDocumentRecord.source_key == source_key)
    ).scalar_one()

    chunks = connection.execute(
        select(func.count())
        .select_from(KnowledgeChunkRecord)
        .join(
            KnowledgeDocumentRecord,
            KnowledgeChunkRecord.document_id
            == KnowledgeDocumentRecord.id,
        )
        .where(KnowledgeDocumentRecord.source_key == source_key)
    ).scalar_one()

    return documents, chunks


def test_chunks_preserve_text_and_have_accurate_locations():
    original = (
        "Synthetic café policy: vegetarian meals require review.\n"
    ) * 100

    chunks = ingestion.split_document(original)

    assert len(chunks) > 1
    previous_end = 0

    for expected_index, chunk in enumerate(chunks):
        assert chunk["chunk_index"] == expected_index
        assert chunk["content_text"].strip()

        match = re.fullmatch(
            r"Characters (\d+)-(\d+)",
            chunk["source_locator"],
        )
        assert match is not None

        start = int(match.group(1)) - 1
        end = int(match.group(2))

        assert chunk["content_text"] == original[start:end]
        assert end > start
        assert end > previous_end

        if expected_index == 0:
            assert start == 0
        else:
            # Passages overlap, without leaving gaps in the source.
            assert start < previous_end

        previous_end = end

    assert previous_end == len(original)


@pytest.mark.parametrize("content", ["", "   ", "\n\t"])
def test_empty_document_is_rejected(content):
    with pytest.raises(ValueError, match="empty"):
        ingestion.split_document(content)


def test_ingestion_stores_document_and_vectors(
    database, source, fake_embeddings
):
    result = ingestion.ingest_document(source, database)

    document = database.execute(
        select(KnowledgeDocumentRecord.__table__).where(
            KnowledgeDocumentRecord.source_key == source.source_key
        )
    ).mappings().one()

    chunks = database.execute(
        select(KnowledgeChunkRecord.__table__)
        .where(KnowledgeChunkRecord.document_id == document["id"])
        .order_by(KnowledgeChunkRecord.chunk_index)
    ).mappings().all()

    assert result["created"] is True
    assert result["document_id"] == str(document["id"])
    assert result["chunk_count"] == len(chunks)
    assert len(chunks) > 1

    assert document["content_text"] == source.content_text
    assert document["source_uri"] == source.source_uri
    assert document["source_version"] == "1.0"
    assert document["is_synthetic"] is True
    assert document["is_active"] is False
    assert document["embedding_model"] == "text-embedding-3-small"

    expected_hash = hashlib.sha256(
        source.content_text.encode("utf-8")
    ).hexdigest()
    assert document["content_sha256"] == expected_hash

    for chunk in chunks:
        assert len(chunk["embedding"]) == 1536
        assert list(chunk["embedding"]) == pytest.approx(
            [1.0] + [0.0] * 1535
        )

    fake_embeddings.assert_called_once()


def test_repeat_import_reuses_document_without_embedding_again(
    database, source, fake_embeddings
):
    first = ingestion.ingest_document(source, database)
    second = ingestion.ingest_document(source, database)

    assert first["created"] is True
    assert second["created"] is False
    assert second["document_id"] == first["document_id"]
    assert second["chunk_count"] == first["chunk_count"]

    assert row_counts(database, source.source_key) == (
        1,
        first["chunk_count"],
    )

    fake_embeddings.assert_called_once()


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("content_text", "Different synthetic policy content."),
        ("title", "Changed policy title"),
        ("source_uri", "tests/fixtures/another-policy.md"),
        ("is_synthetic", False),
    ],
)
def test_changed_source_cannot_reuse_existing_version(
    database, source, fake_embeddings, field, replacement
):
    original = ingestion.ingest_document(source, database)

    changed = source.model_copy(update={field: replacement})

    with pytest.raises(ValueError, match="new source_version"):
        ingestion.ingest_document(changed, database)

    assert row_counts(database, source.source_key) == (
        1,
        original["chunk_count"],
    )

    fake_embeddings.assert_called_once()


def test_new_version_is_saved_separately(
    database, source, fake_embeddings
):
    first = ingestion.ingest_document(source, database)

    revised = source.model_copy(
        update={
            "source_version": "2.0",
            "content_text": source.content_text
            + "\nVersion 2 adds a synthetic coordinator review step.",
        }
    )

    second = ingestion.ingest_document(revised, database)

    assert second["created"] is True
    assert second["document_id"] != first["document_id"]
    assert second["is_active"] is False

    assert row_counts(database, source.source_key) == (
        2,
        first["chunk_count"] + second["chunk_count"],
    )

    assert fake_embeddings.call_count == 2


def test_embedding_failure_saves_nothing(
    database, source, fake_embeddings
):
    fake_embeddings.side_effect = RuntimeError(
        "Synthetic embedding failure"
    )

    with pytest.raises(RuntimeError, match="Synthetic embedding failure"):
        ingestion.ingest_document(source, database)

    assert row_counts(database, source.source_key) == (0, 0)


def test_chunk_save_failure_rolls_back_document(
    database, source, fake_embeddings
):
    # Deliberately bypass the embedding helper's dimension validation.
    # The vector column must reject this during the save operation.
    fake_embeddings.side_effect = lambda document, chunks: [
        [1.0, 0.0] for _ in chunks
    ]

    with pytest.raises(StatementError):
        ingestion.ingest_document(source, database)

    # The document insert must also be rolled back.
    assert row_counts(database, source.source_key) == (0, 0)