"""Validated requests for recipient proposals and recorded decisions."""

from typing import Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    model_validator,
)


class ProposalCreateRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    # Keep this UUID unchanged when retrying the same submission.
    request_id: UUID

    donation_id: UUID
    expected_donation_revision: int = Field(ge=1, strict=True)

    recipient_id: UUID
    expected_recipient_revision: int = Field(ge=1, strict=True)

    proposed_by: str = Field(min_length=2, max_length=120)
    notes: str = Field(min_length=5, max_length=2000)

    include_synthetic: StrictBool = False
    acknowledged: StrictBool

    @model_validator(mode="after")
    def require_acknowledgement(self):
        if self.acknowledged is not True:
            raise ValueError(
                "Review the donation and recipient before proposing."
            )
        return self


class ProposalDecisionRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    expected_revision: int = Field(ge=1, strict=True)

    decision: Literal["accepted", "declined", "cancelled"]

    recorded_by: str = Field(min_length=2, max_length=120)
    recipient_contact: str | None = Field(
        default=None,
        min_length=2,
        max_length=150,
    )

    evidence: str = Field(min_length=10, max_length=2000)
    occurred_at: AwareDatetime

    # A fictional recipient's response must be labelled as simulated.
    simulated: StrictBool = False
    acknowledged: StrictBool

    @model_validator(mode="after")
    def validate_recorded_decision(self):
        if self.acknowledged is not True:
            raise ValueError(
                "Explicit acknowledgement is required."
            )

        if (
            self.decision in {"accepted", "declined"}
            and self.recipient_contact is None
        ):
            raise ValueError(
                "Record the recipient contact for acceptance or rejection."
            )

        return self