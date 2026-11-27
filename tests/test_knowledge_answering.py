"""Tests for RAG answer validation. No database or OpenAI calls."""

from unittest.mock import Mock

import pytest

from backend.app import knowledge_answering as answering
from backend.app.knowledge_retrieval import KnowledgeSearchRequest


CITATION_ID = "chunk:11111111-1111-4111-8111-111111111111"
QUOTE = "Alpha can receive up to 50 prepared meals in one delivery."


@pytest.fixture(autouse=True)
def block_live_openai(monkeypatch):
    def blocked_client(*args, **kwargs):
        raise AssertionError("Live OpenAI calls are forbidden in these tests.")

    monkeypatch.setattr(answering, "OpenAI", blocked_client)


@pytest.fixture
def matches():
    return [
        {
            "citation_id": CITATION_ID,
            "document_id": "22222222-2222-4222-8222-222222222222",
            "chunk_id": "11111111-1111-4111-8111-111111111111",
            "chunk_index": 0,
            "title": "Synthetic Alpha policy",
            "source_key": "test-alpha-policy",
            "source_uri": "tests/fixtures/alpha-policy.md",
            "source_version": "1.0",
            "source_locator": "Test capacity section",
            "content_sha256": "a" * 64,
            "is_synthetic": True,
            "cosine_distance": 0.2,
            "content_text": (
                "This is a fictional policy for testing.\n\n"
                + QUOTE
                + "\nA coordinator must review acceptance."
            ),
        }
    ]


def make_draft(
    *,
    citation_id=CITATION_ID,
    quote=QUOTE,
    claim_text="Alpha accepts up to 50 prepared meals per delivery.",
):
    return answering.GroundedAnswerDraft(
        status="answered",
        claims=[
            answering.AnswerClaim(
                text=claim_text,
                evidence=[
                    answering.EvidenceReference(
                        citation_id=citation_id,
                        quote=quote,
                    )
                ],
            )
        ],
    )


def test_valid_answer_preserves_evidence_and_source_metadata(matches):
    result = answering.validate_answer(make_draft(), matches)

    assert result["status"] == "answered"
    assert result["reason"] is None
    assert result["contains_synthetic_sources"] is True
    assert result["answer"].startswith("Synthetic demonstration:")
    assert "50 prepared meals" in result["answer"]
    assert "[1]" in result["answer"]

    evidence = result["claims"][0]["evidence"][0]
    assert evidence["citation_id"] == CITATION_ID
    assert evidence["quote"] == QUOTE
    assert evidence["reference"] == "[1]"

    source = result["sources"][0]
    assert source["reference"] == "[1]"

    for field in (
        "citation_id",
        "document_id",
        "chunk_id",
        "title",
        "source_key",
        "source_uri",
        "source_version",
        "source_locator",
        "content_sha256",
        "is_synthetic",
    ):
        assert source[field] == matches[0][field]


def test_quote_matching_allows_whitespace_differences(matches):
    matches[0]["content_text"] = (
        "Alpha can receive up to 50\n"
        "prepared meals in one delivery."
    )

    result = answering.validate_answer(make_draft(), matches)

    assert result["status"] == "answered"


def test_unknown_citation_is_rejected(matches):
    draft = make_draft(citation_id="chunk:not-a-retrieved-passage")

    with pytest.raises(ValueError, match="unknown passage"):
        answering.validate_answer(draft, matches)


def test_fabricated_quote_is_rejected(matches):
    draft = make_draft(
        quote="Alpha can receive up to 500 prepared meals in one delivery."
    )

    with pytest.raises(ValueError, match="quote was not found"):
        answering.validate_answer(draft, matches)


def test_answered_response_without_claims_is_rejected(matches):
    draft = answering.GroundedAnswerDraft(
        status="answered",
        claims=[],
    )

    with pytest.raises(ValueError, match="must contain claims"):
        answering.validate_answer(draft, matches)


def test_insufficient_evidence_with_claims_is_rejected(matches):
    draft = answering.GroundedAnswerDraft(
        status="insufficient_evidence",
        claims=make_draft().claims,
    )

    with pytest.raises(ValueError, match="must not contain claims"):
        answering.validate_answer(draft, matches)


def test_valid_abstention_returns_no_claims_or_citations(matches):
    draft = answering.GroundedAnswerDraft(
        status="insufficient_evidence",
        claims=[],
    )

    result = answering.validate_answer(draft, matches)

    assert result["status"] == "insufficient_evidence"
    assert result["reason"] == "not_supported_by_retrieved_passages"
    assert result["claims"] == []
    assert result["sources"] == []
    assert result["contains_synthetic_sources"] is False


def test_repeated_citation_uses_one_source_reference(matches):
    draft = make_draft()

    draft.claims.append(
        answering.AnswerClaim(
            text="The limit applies to one delivery.",
            evidence=[
                answering.EvidenceReference(
                    citation_id=CITATION_ID,
                    quote=QUOTE,
                )
            ],
        )
    )

    result = answering.validate_answer(draft, matches)

    assert len(result["claims"]) == 2
    assert len(result["sources"]) == 1

    for claim in result["claims"]:
        assert claim["evidence"][0]["reference"] == "[1]"

    assert "[2]" not in result["answer"]


def test_non_synthetic_source_does_not_get_synthetic_banner(matches):
    # Change fixture metadata to exercise this branch only.
    matches[0]["is_synthetic"] = False

    result = answering.validate_answer(make_draft(), matches)

    assert result["contains_synthetic_sources"] is False
    assert not result["answer"].startswith("Synthetic demonstration:")


@pytest.mark.parametrize(
    "retrieval_status",
    ["no_eligible_sources", "no_results"],
)
def test_empty_retrieval_skips_answer_generation(
    monkeypatch, retrieval_status
):
    search = Mock(
        return_value={
            "status": retrieval_status,
            "matches": [],
        }
    )
    generator = Mock(
        side_effect=AssertionError("Generation must not run.")
    )

    monkeypatch.setattr(answering, "search_knowledge", search)
    monkeypatch.setattr(answering, "generate_answer_draft", generator)

    request = KnowledgeSearchRequest(query="How many meals?")
    engine = object()

    result = answering.answer_question(request, engine)

    search.assert_called_once_with(request, engine)
    generator.assert_not_called()

    assert result["status"] == "insufficient_evidence"
    assert result["reason"] == retrieval_status
    assert result["answer_model"] is None
    assert result["retrieved_passage_count"] == 0
    assert result["claims"] == []
    assert result["sources"] == []


def test_answer_pipeline_uses_retrieved_passages(monkeypatch, matches):
    search = Mock(
        return_value={
            "status": "candidates_found",
            "matches": matches,
        }
    )
    generator = Mock(return_value=make_draft())

    monkeypatch.setattr(answering, "search_knowledge", search)
    monkeypatch.setattr(answering, "generate_answer_draft", generator)

    request = KnowledgeSearchRequest(
        query="How many meals?",
        include_synthetic=True,
    )
    engine = object()

    result = answering.answer_question(request, engine)

    search.assert_called_once_with(request, engine)
    generator.assert_called_once_with(request.query, matches)

    assert result["status"] == "answered"
    assert result["answer_model"] == answering.ANSWER_MODEL
    assert result["retrieved_passage_count"] == 1
    assert result["query"] == request.query


def test_answer_pipeline_preserves_model_abstention(monkeypatch, matches):
    monkeypatch.setattr(
        answering,
        "search_knowledge",
        Mock(
            return_value={
                "status": "candidates_found",
                "matches": matches,
            }
        ),
    )
    monkeypatch.setattr(
        answering,
        "generate_answer_draft",
        Mock(
            return_value=answering.GroundedAnswerDraft(
                status="insufficient_evidence",
                claims=[],
            )
        ),
    )

    request = KnowledgeSearchRequest(
        query="What is the telephone number?",
        include_synthetic=True,
    )

    result = answering.answer_question(request, object())

    assert result["status"] == "insufficient_evidence"
    assert result["reason"] == "not_supported_by_retrieved_passages"
    assert result["answer_model"] == answering.ANSWER_MODEL
    assert result["retrieved_passage_count"] == 1
    assert result["claims"] == []
    assert result["sources"] == []


def test_generation_failure_is_not_reported_as_missing_evidence(
    monkeypatch, matches
):
    monkeypatch.setattr(
        answering,
        "search_knowledge",
        Mock(
            return_value={
                "status": "candidates_found",
                "matches": matches,
            }
        ),
    )
    monkeypatch.setattr(
        answering,
        "generate_answer_draft",
        Mock(side_effect=RuntimeError("Simulated generation failure")),
    )

    request = KnowledgeSearchRequest(
        query="How many meals?",
        include_synthetic=True,
    )

    with pytest.raises(RuntimeError, match="Simulated generation failure"):
        answering.answer_question(request, object())