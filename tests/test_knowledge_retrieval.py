"""Retrieval tests using controlled vectors and the test database."""

import hashlib
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, insert, select, text, update
from sqlalchemy.orm import Session

from backend.app import knowledge_retrieval as retrieval
from backend.app.database import get_engine
from backend.app.models import (
    KnowledgeChunkRecord,
    KnowledgeDocumentRecord,
)


def vector(first, second=0.0):
    """Build a 1536-dimensional vector with two useful coordinates."""
    return [float(first), float(second)] + [0.0] * 1534


@pytest.fixture(autouse=True)
def block_live_openai(monkeypatch):
    def blocked_client(*args, **kwargs):
        raise AssertionError("Live OpenAI calls are forbidden in these tests.")

    monkeypatch.setattr(retrieval, "OpenAI", blocked_client)


@pytest.fixture
def query_embedding(monkeypatch):
    mock = Mock(return_value=vector(1))
    monkeypatch.setattr(retrieval, "embed_query", mock)
    return mock


@pytest.fixture
def scope_key():
    return f"test-retrieval-{uuid4()}"


@pytest.fixture
def database(monkeypatch):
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
                actual_database = connection.execute(
                    text("SELECT current_database()")
                ).scalar_one()

                assert actual_database == "relay_test"

                def test_session(bind):
                    return Session(
                        bind=bind,
                        join_transaction_mode="create_savepoint",
                    )

                monkeypatch.setattr(retrieval, "Session", test_session)

                yield connection

            finally:
                if outer_transaction.is_active:
                    outer_transaction.rollback()
    finally:
        engine.dispose()


@pytest.fixture
def seed_document(database, scope_key):
    """Insert isolated fixtures; the outer test transaction removes them."""

    def create(
        *,
        source_key=None,
        active=True,
        synthetic=False,
        model=retrieval.EMBEDDING_MODEL,
        passages=None,
    ):
        if passages is None:
            passages = [
                ("Test capacity passage: up to 50 meals.", vector(1)),
                ("Test coordinator review passage.", vector(0, 1)),
            ]

        document_id = uuid4()
        selected_key = source_key or scope_key
        version = str(uuid4())
        content = "\n\n".join(passage for passage, _ in passages)
        content_hash = hashlib.sha256(
            content.encode("utf-8")
        ).hexdigest()

        database.execute(
            insert(KnowledgeDocumentRecord).values(
                id=document_id,
                source_key=selected_key,
                title="Retrieval test fixture",
                source_uri="tests/fixtures/retrieval-policy.txt",
                source_version=version,
                content_sha256=content_hash,
                content_text=content,
                is_synthetic=synthetic,
                embedding_model=model,
                is_active=active,
            )
        )

        chunks = []

        for index, (passage, embedding) in enumerate(passages):
            chunk_id = uuid4()
            locator = f"Test passage {index + 1}"

            database.execute(
                insert(KnowledgeChunkRecord).values(
                    id=chunk_id,
                    document_id=document_id,
                    chunk_index=index,
                    content_text=passage,
                    source_locator=locator,
                    embedding=embedding,
                )
            )

            chunks.append(
                {
                    "id": chunk_id,
                    "content_text": passage,
                    "source_locator": locator,
                }
            )

        return {
            "id": document_id,
            "source_key": selected_key,
            "source_version": version,
            "content_sha256": content_hash,
            "chunks": chunks,
        }

    return create


def make_request(scope_key, **changes):
    values = {
        "query": "How many meals can the test recipient receive?",
        "source_key": scope_key,
    }
    values.update(changes)
    return retrieval.KnowledgeSearchRequest(**values)


def test_no_eligible_sources_skips_embedding(
    database, scope_key, query_embedding
):
    result = retrieval.search_knowledge(
        make_request(scope_key),
        database,
    )

    assert result["status"] == "no_eligible_sources"
    assert result["matches"] == []
    query_embedding.assert_not_called()


@pytest.mark.parametrize(
    "document_options",
    [
        {"active": False},
        {"synthetic": True},
        {"model": "different-test-embedding-model"},
    ],
    ids=["inactive", "synthetic-by-default", "different-model"],
)
def test_ineligible_documents_are_excluded(
    database,
    scope_key,
    seed_document,
    query_embedding,
    document_options,
):
    seed_document(**document_options)

    result = retrieval.search_knowledge(
        make_request(scope_key),
        database,
    )

    assert result["status"] == "no_eligible_sources"
    assert result["matches"] == []
    query_embedding.assert_not_called()


def test_synthetic_document_requires_explicit_opt_in(
    database, scope_key, seed_document, query_embedding
):
    seeded = seed_document(synthetic=True)

    result = retrieval.search_knowledge(
        make_request(scope_key, include_synthetic=True),
        database,
    )

    assert result["status"] == "candidates_found"
    assert result["include_synthetic"] is True
    assert len(result["matches"]) == 2

    for match in result["matches"]:
        assert match["is_synthetic"] is True
        assert match["document_id"] == str(seeded["id"])

    query_embedding.assert_called_once()


def test_cosine_ranking_and_top_k(
    database, scope_key, seed_document, query_embedding
):
    # Insert the farthest passage first to ensure insertion order
    # does not determine retrieval order.
    seeded = seed_document(
        passages=[
            ("Farthest test passage.", vector(-1)),
            ("Nearest test passage.", vector(1)),
            ("Middle test passage.", vector(0, 1)),
        ]
    )

    result = retrieval.search_knowledge(
        make_request(scope_key, top_k=2),
        database,
    )

    matches = result["matches"]

    assert len(matches) == 2
    assert matches[0]["chunk_id"] == str(seeded["chunks"][1]["id"])
    assert matches[1]["chunk_id"] == str(seeded["chunks"][2]["id"])

    assert matches[0]["cosine_distance"] == pytest.approx(0.0)
    assert matches[1]["cosine_distance"] == pytest.approx(1.0)


def test_source_filter_excludes_closer_passage_from_other_source(
    database, scope_key, seed_document, query_embedding
):
    wanted = seed_document(
        passages=[("Requested source passage.", vector(0, 1))]
    )

    seed_document(
        source_key=f"other-source-{uuid4()}",
        passages=[("Closer but unrelated source passage.", vector(1))],
    )

    result = retrieval.search_knowledge(
        make_request(scope_key),
        database,
    )

    assert len(result["matches"]) == 1
    assert result["matches"][0]["document_id"] == str(wanted["id"])
    assert result["matches"][0]["source_key"] == scope_key


def test_citation_metadata_and_original_passage_are_preserved(
    database, scope_key, seed_document, query_embedding
):
    seeded = seed_document()

    result = retrieval.search_knowledge(
        make_request(scope_key, top_k=1),
        database,
    )

    match = result["matches"][0]
    expected_chunk = seeded["chunks"][0]

    assert match["citation_id"] == f"chunk:{expected_chunk['id']}"
    assert match["chunk_id"] == str(expected_chunk["id"])
    assert match["document_id"] == str(seeded["id"])
    assert match["chunk_index"] == 0
    assert match["title"] == "Retrieval test fixture"
    assert match["source_key"] == scope_key
    assert match["source_uri"] == "tests/fixtures/retrieval-policy.txt"
    assert match["source_version"] == seeded["source_version"]
    assert match["content_sha256"] == seeded["content_sha256"]
    assert match["source_locator"] == expected_chunk["source_locator"]
    assert match["content_text"] == expected_chunk["content_text"]


@pytest.mark.parametrize(
    "changes",
    [
        {"query": "   "},
        {"top_k": 0},
        {"top_k": 11},
        {"top_k": True},
        {"top_k": "2"},
        {"include_synthetic": "true"},
        {"source_key": ""},
    ],
    ids=[
        "blank-query",
        "zero-limit",
        "excessive-limit",
        "boolean-limit",
        "string-limit",
        "string-synthetic-flag",
        "blank-source-key",
    ],
)
def test_invalid_search_request_is_rejected(changes):
    values = {"query": "Test question"}
    values.update(changes)

    with pytest.raises(ValidationError):
        retrieval.KnowledgeSearchRequest(**values)


def test_embedding_failure_preserves_document(
    database, scope_key, seed_document, query_embedding
):
    seeded = seed_document()
    query_embedding.side_effect = RuntimeError(
        "Synthetic query embedding failure"
    )

    with pytest.raises(
        RuntimeError,
        match="Synthetic query embedding failure",
    ):
        retrieval.search_knowledge(make_request(scope_key), database)

    active = database.execute(
        select(KnowledgeDocumentRecord.is_active).where(
            KnowledgeDocumentRecord.id == seeded["id"]
        )
    ).scalar_one()

    chunk_count = database.execute(
        select(func.count())
        .select_from(KnowledgeChunkRecord)
        .where(KnowledgeChunkRecord.document_id == seeded["id"])
    ).scalar_one()

    assert active is True
    assert chunk_count == 2


def test_document_deactivated_during_embedding_is_not_returned(
    database, scope_key, seed_document, query_embedding
):
    seeded = seed_document()

    def deactivate_then_embed(query):
        database.execute(
            update(KnowledgeDocumentRecord)
            .where(KnowledgeDocumentRecord.id == seeded["id"])
            .values(is_active=False)
        )
        return vector(1)

    query_embedding.side_effect = deactivate_then_embed

    result = retrieval.search_knowledge(
        make_request(scope_key),
        database,
    )

    assert result["status"] == "no_results"
    assert result["matches"] == []
    query_embedding.assert_called_once()