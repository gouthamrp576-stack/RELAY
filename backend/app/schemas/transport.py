"""Validated requests for rescue transport tracking."""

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


class TransportScheduleRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    request_id: UUID
    proposal_id: UUID
    expected_proposal_revision: int = Field(ge=1, strict=True)

    driver_name: str = Field(min_length=2, max_length=120)
    scheduled_pickup_at: AwareDatetime

    recorded_by: str = Field(min_length=2, max_length=120)
    evidence: str = Field(min_length=10, max_length=2000)

    simulated: StrictBool = False
    acknowledged: StrictBool

    @model_validator(mode="after")
    def require_acknowledgement(self):
        if self.acknowledged is not True:
            raise ValueError(
                "Review the accepted proposal and transport arrangements "
                "before scheduling."
            )
        return self


class TransportEventRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    expected_revision: int = Field(ge=1, strict=True)
    event_type: Literal["collected", "delivered", "cancelled"]

    recorded_by: str = Field(min_length=2, max_length=120)
    evidence: str = Field(min_length=10, max_length=2000)
    occurred_at: AwareDatetime

    simulated: StrictBool = False
    acknowledged: StrictBool

    @model_validator(mode="after")
    def require_acknowledgement(self):
        if self.acknowledged is not True:
            raise ValueError(
                "Explicit acknowledgement of the recorded event is required."
            )
        return self