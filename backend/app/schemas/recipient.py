"""Validated recipient snapshots and matching results."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)


Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=60,
    ),
]

FoodCategory = Literal["prepared_meals", "packaged_food"]
StorageCondition = Literal["ambient", "chilled", "frozen", "hot"]


class RecipientSnapshot(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        from_attributes=True,
        str_strip_whitespace=True,
    )

    id: UUID
    profile_key: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=150)
    address: str | None = Field(default=None, min_length=3, max_length=250)
    knowledge_source_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
    )

    accepted_food_categories: list[FoodCategory] | None = None
    accepted_storage_conditions: list[StorageCondition] | None = None
    required_dietary_tags: list[Label] | None = None
    excluded_allergens: list[Label] | None = None

    available_capacity_meals: int | None = Field(
        default=None,
        ge=0,
        strict=True,
    )
    capacity_checked_at: AwareDatetime | None = None
    capacity_valid_until: AwareDatetime | None = None
    capacity_source: str | None = Field(default=None, min_length=1)

    is_active: StrictBool
    is_synthetic: StrictBool
    revision: int = Field(default=1, ge=1, strict=True)

    @model_validator(mode="after")
    def validate_capacity_snapshot(self):
        values = (
            self.available_capacity_meals,
            self.capacity_checked_at,
            self.capacity_valid_until,
        )

        if any(value is not None for value in values):
            if not all(value is not None for value in values):
                raise ValueError(
                    "Capacity, check time and expiry must be supplied together."
                )

            if self.capacity_valid_until <= self.capacity_checked_at:
                raise ValueError(
                    "Capacity expiry must be after the check time."
                )

        return self


class MatchReason(BaseModel):
    code: str
    message: str


class RecipientMatchResult(BaseModel):
    recipient_id: UUID
    profile_key: str
    recipient_name: str
    recipient_revision: int
    is_synthetic: bool
    evaluated_at: AwareDatetime

    status: Literal[
        "eligible_for_review",
        "excluded",
        "needs_verification",
    ]

    available_capacity_meals: int | None
    capacity_valid_until: AwareDatetime | None
    capacity_snapshot_is_current: bool | None = None

    passed_checks: list[str] = Field(default_factory=list)
    exclusions: list[MatchReason] = Field(default_factory=list)
    verification_needed: list[MatchReason] = Field(default_factory=list)