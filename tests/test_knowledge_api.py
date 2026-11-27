"""HTTP tests for the knowledge endpoint using a mocked answer service."""

from copy import deepcopy
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    OpenAIError,
)
from sqlalchemy.exc import SQLAlchemyError

from backend.app.api import knowledge as knowledge_api
from backend.app.database import get_engine
from backend.app.knowledge_errors import KnowledgeConfigurationError
from backend.app.main import create_app


ENDPOINT = "/api/v1/knowledge/answer"
INTERNAL_DETAIL = "INTERNAL_TEST_DETAIL_DO_NOT_EXPOSE"


def insufficient_response(query="Test question"):
    return {
        "status": "insufficient_evidence",
        "reason": "no_eligible_sources",
        "answer": (
            "The available source passages do not provide enough "
            "information to answer this question."
        ),
        "claims": [],
        "sources": [],
        "contains_synthetic_sources": False,
        "query": query,
        "answer_model": None,
        "retrieved_passage_count": 0,
    }


def answered_response():
    citation_id = "chunk:11111111-1111-4111-8111-111111111111"

    return {
        "status": "answered",
        "reason": None,
        "answer": (
            "Synthetic demonstration: this answer uses fictional "
            "source material.\n\n"
            "The test recipient accepts up to 50 meals. [1]"
        ),
        "claims": [
            {
                "text": "The test recipient accepts up to 50 meals.",
                "evidence": [
                    {
                        "reference": "[1]",
                        "citation_id": citation_id,
                        "quote": "The test recipient accepts up to 50 meals.",
                    }
                ],
            }
        ],
        "sources": [
            {
                "reference": "[1]",
                "citation_id": citation_id,
                "document_id": "22222222-2222-4222-8222-222222222222",
                "chunk_id": "11111111-1111-4111-8111-111111111111",
                "title": "Synthetic test policy",
                "source_key": "test-policy",
                "source_uri": "tests/fixtures/policy.md",
                "source_version": "1.0",
                "source_locator": "Test capacity section",
                "content_sha256": "a" * 64,
                "is_synthetic": True,
            }
        ],
        "contains_synthetic_sources": True,
        "query": "How many meals?",
        "answer_model": "gpt-6-luna",
        "retrieved_passage_count": 1,
    }


@pytest.fixture
def answer_service(monkeypatch):
    service = Mock(return_value=insufficient_response())
    monkeypatch.setattr(knowledge_api, "answer_question", service)
    return service


@pytest.fixture
def client(answer_service):
    application = create_app()

    # Replace engine creation so these HTTP tests need no database.
    application.dependency_overrides[get_engine] = lambda: object()

    try:
        with TestClient(application) as test_client:
            yield test_client
    finally:
        application.dependency_overrides.clear()


def test_supported_answer_returns_200_with_citations(client, answer_service):
    expected = answered_response()
    answer_service.return_value = deepcopy(expected)

    response = client.post(
        ENDPOINT,
        json={
            "query": "How many meals?",
            "top_k": 2,
            "include_synthetic": True,
            "source_key": "test-policy",
        },
    )

    assert response.status_code == 200
    assert response.json() == expected

    answer_service.assert_called_once()
    request = answer_service.call_args.args[0]

    assert request.query == "How many meals?"
    assert request.top_k == 2
    assert request.include_synthetic is True
    assert request.source_key == "test-policy"


def test_insufficient_evidence_is_a_successful_200_response(
    client, answer_service
):
    expected = insufficient_response()
    answer_service.return_value = deepcopy(expected)

    response = client.post(
        ENDPOINT,
        json={"query": "Test question"},
    )

    assert response.status_code == 200
    assert response.json() == expected
    assert response.json()["claims"] == []
    assert response.json()["sources"] == []


def test_request_defaults_exclude_synthetic_sources(client, answer_service):
    response = client.post(
        ENDPOINT,
        json={"query": "Test question"},
    )

    assert response.status_code == 200

    answer_service.assert_called_once()
    request = answer_service.call_args.args[0]

    assert request.top_k == 3
    assert request.include_synthetic is False
    assert request.source_key is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": "   "},
        {"query": "Test question", "top_k": 0},
        {"query": "Test question", "top_k": 11},
        {"query": "Test question", "top_k": True},
        {"query": "Test question", "top_k": "2"},
        {"query": "Test question", "include_synthetic": "true"},
        {"query": "Test question", "confirmed": True},
    ],
    ids=[
        "missing-query",
        "blank-query",
        "zero-limit",
        "excessive-limit",
        "boolean-limit",
        "string-limit",
        "string-synthetic-flag",
        "unexpected-confirmation-field",
    ],
)
def test_invalid_request_is_rejected_before_answering(
    client, answer_service, payload
):
    response = client.post(ENDPOINT, json=payload)

    assert response.status_code == 422
    answer_service.assert_not_called()


def provider_status_error(status_code):
    request = httpx.Request(
        "POST",
        "https://api.openai.com/v1/responses",
    )
    response = httpx.Response(
        status_code,
        request=request,
    )

    return APIStatusError(
        INTERNAL_DETAIL,
        response=response,
        body={"error": INTERNAL_DETAIL},
    )


@pytest.mark.parametrize(
    ("service_error", "expected_status"),
    [
        (
            KnowledgeConfigurationError(INTERNAL_DETAIL),
            503,
        ),
        (
            APITimeoutError(
                request=httpx.Request(
                    "POST",
                    "https://api.openai.com/v1/responses",
                )
            ),
            504,
        ),
        (
            APIConnectionError(
                message=INTERNAL_DETAIL,
                request=httpx.Request(
                    "POST",
                    "https://api.openai.com/v1/responses",
                ),
            ),
            503,
        ),
        (provider_status_error(401), 503),
        (provider_status_error(403), 503),
        (provider_status_error(429), 503),
        (provider_status_error(500), 502),
        (OpenAIError(INTERNAL_DETAIL), 502),
        (SQLAlchemyError(INTERNAL_DETAIL), 503),
        (ValueError(INTERNAL_DETAIL), 502),
    ],
    ids=[
        "missing-configuration",
        "provider-timeout",
        "provider-connection",
        "provider-authentication",
        "provider-permission",
        "provider-rate-limit",
        "provider-server-error",
        "provider-processing-error",
        "database-error",
        "answer-validation-error",
    ],
)
def test_service_errors_return_controlled_http_responses(
    client, answer_service, service_error, expected_status
):
    answer_service.side_effect = service_error

    response = client.post(
        ENDPOINT,
        json={"query": "Test question"},
    )

    assert response.status_code == expected_status
    assert set(response.json()) == {"detail"}
    assert isinstance(response.json()["detail"], str)
    assert response.json()["detail"]

    # Internal exception messages must not appear in the HTTP response.
    assert INTERNAL_DETAIL not in response.text

    answer_service.assert_called_once()


def test_invalid_answer_response_is_rejected(client, answer_service):
    invalid_result = insufficient_response()

    # An answered response cannot have empty claims and sources.
    invalid_result["status"] = "answered"
    invalid_result["answer_model"] = "gpt-6-luna"

    answer_service.return_value = invalid_result

    response = client.post(
        ENDPOINT,
        json={"query": "Test question"},
    )

    assert response.status_code == 502
    assert response.json() == {
        "detail": "The generated answer could not be validated."
    }