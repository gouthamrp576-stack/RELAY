"""Evaluate recipient profiles for a confirmed donation."""

from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.donations import (
    find_confirmation,
    get_record_or_404,
)
from backend.app.database import get_session
from backend.app.models import RecipientProfileRecord
from backend.app.recipient_matching import (
    DonationMatchingError,
    evaluate_recipient,
    validate_matching_donation,
)
from backend.app.schemas.donation import DonationDraft
from backend.app.schemas.recipient import (
    RecipientMatchResult,
    RecipientSnapshot,
)


router = APIRouter(prefix="/donations", tags=["Matching"])

DatabaseSession = Annotated[Session, Depends(get_session)]


class MatchingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1, strict=True)
    include_synthetic: StrictBool = False


class MatchingResponse(BaseModel):
    status: Literal["evaluated", "no_active_recipients"]
    donation_id: UUID
    donation_revision: int
    evaluated_at: AwareDatetime
    include_synthetic: bool
    contains_synthetic_profiles: bool

    recipients_evaluated: int
    eligible_for_review_count: int
    needs_verification_count: int
    excluded_count: int

    recommendations: list[RecipientMatchResult]

    allocation_created: Literal[False] = False
    recipient_acceptance_recorded: Literal[False] = False
    delivery_scheduled: Literal[False] = False

    notice: str = (
        "These results compare the donation with recorded recipient "
        "requirements and capacity snapshots. They do not reserve "
        "capacity, record recipient acceptance, or schedule delivery."
    )


@router.post(
    "/{donation_id}/matches",
    response_model=MatchingResponse,
    summary="Find recipient matches for a confirmed donation",
    responses={
        404: {"description": "Donation not found"},
        409: {
            "description": (
                "Revision conflict, unconfirmed donation, "
                "or donation not eligible for matching"
            )
        },
        503: {"description": "Stored matching data requires correction"},
    },
)
def match_donation(
    donation_id: UUID,
    request: MatchingRequest,
    session: DatabaseSession,
) -> MatchingResponse:
    """Evaluate saved profiles without allocating or changing donations."""

    with session.begin():
        record = get_record_or_404(
            session,
            donation_id,
            lock=True,
        )

        if request.expected_revision != record.revision:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        "The donation revision has changed. "
                        "Retrieve and review the current donation."
                    ),
                    "current_revision": record.revision,
                },
            )

        if find_confirmation(session, record) is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "donation_not_confirmed",
                    "message": (
                        "Confirm the current donation revision "
                        "before requesting recipient matches."
                    ),
                },
            )

        try:
            donation = DonationDraft.model_validate(
                record,
                from_attributes=True,
            )
        except ValidationError:
            raise HTTPException(
                status_code=503,
                detail="The stored donation requires correction.",
            ) from None

        statement = select(RecipientProfileRecord).where(
            RecipientProfileRecord.is_active.is_(True)
        )

        if not request.include_synthetic:
            statement = statement.where(
                RecipientProfileRecord.is_synthetic.is_(False)
            )

        statement = statement.order_by(
            RecipientProfileRecord.profile_key
        )

        profiles = session.scalars(statement).all()
        evaluated_at = datetime.now(timezone.utc)

        try:
            # Validate even when there are no recipient profiles.
            validate_matching_donation(donation, evaluated_at)

            results = [
                evaluate_recipient(
                    donation,
                    RecipientSnapshot.model_validate(profile),
                    as_of=evaluated_at,
                )
                for profile in profiles
            ]
        except DonationMatchingError as error:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": error.code,
                    "message": str(error),
                },
            ) from None
        except ValidationError:
            raise HTTPException(
                status_code=503,
                detail=(
                    "A stored recipient profile requires correction. "
                    "No matching result was issued."
                ),
            ) from None

        # Display eligible profiles first. This is a status grouping,
        # not a learned ranking or a probability of acceptance.
        status_order = {
            "eligible_for_review": 0,
            "needs_verification": 1,
            "excluded": 2,
        }

        results.sort(
            key=lambda result: (
                status_order[result.status],
                result.recipient_name.casefold(),
                str(result.recipient_id),
            )
        )

        response = MatchingResponse(
            status=(
                "evaluated" if results else "no_active_recipients"
            ),
            donation_id=record.id,
            donation_revision=record.revision,
            evaluated_at=evaluated_at,
            include_synthetic=request.include_synthetic,
            contains_synthetic_profiles=any(
                result.is_synthetic for result in results
            ),
            recipients_evaluated=len(results),
            eligible_for_review_count=sum(
                result.status == "eligible_for_review"
                for result in results
            ),
            needs_verification_count=sum(
                result.status == "needs_verification"
                for result in results
            ),
            excluded_count=sum(
                result.status == "excluded"
                for result in results
            ),
            recommendations=results,
        )

    return response