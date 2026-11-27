"""Public response schemas for knowledge answers."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class KnowledgeEvidenceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str
    citation_id: str
    quote: str


class KnowledgeClaimResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    evidence: list[KnowledgeEvidenceResponse] = Field(min_length=1)


class KnowledgeSourceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str
    citation_id: str
    document_id: UUID
    chunk_id: UUID
    title: str
    source_key: str
    source_uri: str
    source_version: str
    source_locator: str | None
    content_sha256: str
    is_synthetic: bool


class KnowledgeAnswerResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["answered", "insufficient_evidence"]
    reason: str | None
    answer: str
    claims: list[KnowledgeClaimResponse]
    sources: list[KnowledgeSourceResponse]
    contains_synthetic_sources: bool
    query: str
    answer_model: str | None
    retrieved_passage_count: int = Field(ge=0)

    @model_validator(mode="after")
    def check_answer_state(self):
        if self.status == "answered":
            if not self.claims or not self.sources:
                raise ValueError(
                    "An answered response requires claims and sources."
                )
            if self.answer_model is None:
                raise ValueError(
                    "An answered response requires an answer model."
                )
        else:
            if self.claims or self.sources:
                raise ValueError(
                    "An insufficient-evidence response cannot contain "
                    "claims or sources."
                )

        expected_synthetic = any(
            source.is_synthetic for source in self.sources
        )

        if self.contains_synthetic_sources != expected_synthetic:
            raise ValueError(
                "The synthetic-source flag does not match the sources."
            )

        return self


class KnowledgeErrorResponse(BaseModel):
    detail: str