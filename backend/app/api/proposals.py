"""Persistent recipient proposals and coordinator-recorded decisions."""

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from backend.app.models import RescueTransportRecord

from backend.app.api.donations import (
    find_confirmation,
    get_record_or_404,
)
from backend.app.database import get_session
from backend.app.models import (
    RecipientProfileRecord,
    RecipientProposalEventRecord,
    RecipientProposalRecord,
)
from backend.app.recipient_matching import (
    DonationMatchingError,
    evaluate_recipient,
)
from backend.app.schemas.donation import DonationDraft
from backend.app.schemas.proposal import (
    ProposalCreateRequest,
    ProposalDecisionRequest,
)
from backend.app.schemas.recipient import RecipientSnapshot


router = APIRouter(prefix="/proposals", tags=["Recipient proposals"])
DatabaseSession = Annotated[Session, Depends(get_session)]


def conflict(message):
    raise HTTPException(status_code=409, detail=message)


def get_proposal(session, proposal_id, *, lock=False):
    statement = select(RecipientProposalRecord).where(
        RecipientProposalRecord.id == proposal_id
    )

    if lock:
        statement = statement.with_for_update().execution_options(
            populate_existing=True
        )

    record = session.scalars(statement).one_or_none()

    if record is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")

    return record


def serialize_proposal(session, record):
    events = session.scalars(
        select(RecipientProposalEventRecord)
        .where(RecipientProposalEventRecord.proposal_id == record.id)
        .order_by(RecipientProposalEventRecord.proposal_revision)
    ).all()

    return {
        "id": record.id,
        "request_id": record.request_id,
        "donation_id": record.donation_id,
        "donation_revision": record.donation_revision,
        "recipient_id": record.recipient_id,
        "recipient_revision": record.recipient_revision,
        "status": record.status,
        "revision": record.revision,
        "proposed_by": record.proposed_by,
        "is_synthetic": record.is_synthetic,
        "snapshot": record.snapshot,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "events": [
            {
                "id": event.id,
                "proposal_revision": event.proposal_revision,
                "event_type": event.event_type,
                "recorded_by": event.recorded_by,
                "recipient_contact": event.recipient_contact,
                "evidence": event.evidence,
                "occurred_at": event.occurred_at,
                "recorded_at": event.recorded_at,
            }
            for event in events
        ],
        "capacity_reserved": False,
        "delivery_scheduled": False,
        "notice": (
            "Decisions are recorded by a coordinator. Names and evidence "
            "are self-reported; recipient identity is not authenticated. "
            "This workflow does not reserve capacity or schedule delivery."
        ),
    }


def check_eligibility(
    session,
    donation_record,
    recipient,
    donation_revision,
    recipient_revision,
    now,
):
    if donation_record.revision != donation_revision:
        conflict("The donation revision changed. Review the current donation.")

    if find_confirmation(session, donation_record) is None:
        conflict("The current donation revision must be confirmed.")

    if recipient.revision != recipient_revision:
        conflict(
            "The recipient profile changed. Review matching again "
            "and create a new proposal if appropriate."
        )

    try:
        donation = DonationDraft.model_validate(
            donation_record,
            from_attributes=True,
        )
        recipient_snapshot = RecipientSnapshot.model_validate(recipient)
        result = evaluate_recipient(
            donation,
            recipient_snapshot,
            as_of=now,
        )
    except DonationMatchingError as error:
        conflict(str(error))
    except ValidationError:
        raise HTTPException(
            status_code=503,
            detail="Stored donation or recipient data requires correction.",
        ) from None

    if result.status != "eligible_for_review":
        raise HTTPException(
            status_code=409,
            detail={
                "message": "This recipient is not currently eligible.",
                "matching": result.model_dump(mode="json"),
            },
        )

    return donation, recipient_snapshot, result


@router.post("", summary="Save a reviewed recipient proposal")
def create_proposal(
    request: ProposalCreateRequest,
    session: DatabaseSession,
):
    try:
        with session.begin():
            # Donation-first locking serializes competing proposals.
            donation_record = get_record_or_404(
                session,
                request.donation_id,
                lock=True,
            )

            existing = session.scalars(
                select(RecipientProposalRecord).where(
                    RecipientProposalRecord.request_id == request.request_id
                )
            ).one_or_none()

            submitted_request = request.model_dump(mode="json")

            if existing is not None:
                if existing.snapshot.get("request") != submitted_request:
                    conflict(
                        "This request ID belongs to a different submission."
                    )

                return {
                    "created": False,
                    "proposal": serialize_proposal(session, existing),
                }

            active = session.scalars(
                select(RecipientProposalRecord).where(
                    RecipientProposalRecord.donation_id == request.donation_id,
                    RecipientProposalRecord.status.in_(
                        ["proposed", "accepted"]
                    ),
                )
            ).first()

            if active is not None:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": (
                            "This donation already has an active proposal."
                        ),
                        "proposal_id": str(active.id),
                    },
                )

            recipient = session.get(
                RecipientProfileRecord,
                request.recipient_id,
                with_for_update=True,
            )

            if recipient is None:
                raise HTTPException(
                    status_code=404,
                    detail="Recipient profile not found.",
                )

            if recipient.is_synthetic and not request.include_synthetic:
                conflict("Explicitly enable fictional recipient data.")

            now = datetime.now(timezone.utc)

            donation, recipient_snapshot, matching = check_eligibility(
                session,
                donation_record,
                recipient,
                request.expected_donation_revision,
                request.expected_recipient_revision,
                now,
            )

            record = RecipientProposalRecord(
                request_id=request.request_id,
                donation_id=donation_record.id,
                donation_revision=donation_record.revision,
                recipient_id=recipient.id,
                recipient_revision=recipient.revision,
                proposed_by=request.proposed_by,
                is_synthetic=recipient.is_synthetic,
                status="proposed",
                revision=1,
                snapshot={
                    "request": submitted_request,
                    "donation": donation.model_dump(mode="json"),
                    "recipient": recipient_snapshot.model_dump(mode="json"),
                    "matching": matching.model_dump(mode="json"),
                },
            )

            session.add(record)
            session.flush()

            session.add(
                RecipientProposalEventRecord(
                    proposal_id=record.id,
                    proposal_revision=1,
                    event_type="proposed",
                    recorded_by=request.proposed_by,
                    recipient_contact=None,
                    evidence=request.notes,
                    occurred_at=now,
                )
            )

            session.flush()
            response = {
                "created": True,
                "proposal": serialize_proposal(session, record),
            }

        return response

    except IntegrityError:
        raise HTTPException(
            status_code=409,
            detail=(
                "A competing proposal or duplicate request was recorded. "
                "Retrieve the donation's proposals before retrying."
            ),
        ) from None


@router.get("", summary="List proposals for a donation")
def list_proposals(
    donation_id: UUID,
    session: DatabaseSession,
):
    get_record_or_404(session, donation_id)

    records = session.scalars(
        select(RecipientProposalRecord)
        .where(RecipientProposalRecord.donation_id == donation_id)
        .order_by(
            RecipientProposalRecord.created_at.desc(),
            RecipientProposalRecord.id,
        )
    ).all()

    return {
        "donation_id": donation_id,
        "proposals": [
            serialize_proposal(session, record)
            for record in records
        ],
    }


@router.get("/{proposal_id}", summary="Retrieve a proposal and decision history")
def retrieve_proposal(
    proposal_id: UUID,
    session: DatabaseSession,
):
    record = get_proposal(session, proposal_id)
    return serialize_proposal(session, record)


@router.post(
    "/{proposal_id}/decision",
    summary="Record recipient acceptance, rejection, or cancellation",
)
def record_decision(
    proposal_id: UUID,
    request: ProposalDecisionRequest,
    session: DatabaseSession,
):
    with session.begin():
        donation_id = session.scalar(
            select(RecipientProposalRecord.donation_id).where(
                RecipientProposalRecord.id == proposal_id
            )
        )

        if donation_id is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")

        # Use the same lock order as proposal creation.
        donation_record = get_record_or_404(
            session,
            donation_id,
            lock=True,
        )
        record = get_proposal(session, proposal_id, lock=True)

        if request.expected_revision != record.revision:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Refresh the proposal before recording a decision.",
                    "current_revision": record.revision,
                },
            )

        allowed = {
            "proposed": {"accepted", "declined", "cancelled"},
            "accepted": {"cancelled"},
            "declined": set(),
            "cancelled": set(),
        }

        if request.decision not in allowed[record.status]:
            conflict(
                f"Cannot change a {record.status} proposal "
                f"to {request.decision}."
            )

        if request.simulated != record.is_synthetic:
            conflict(
                "The simulated flag must match whether the recipient "
                "is fictional."
            )

        now = datetime.now(timezone.utc)

        if request.occurred_at > now:
            conflict("The decision time cannot be in the future.")

        if request.occurred_at < record.created_at:
            conflict("The decision cannot predate the proposal.")

        latest_time = session.scalar(
            select(RecipientProposalEventRecord.occurred_at)
            .where(RecipientProposalEventRecord.proposal_id == record.id)
            .order_by(
                RecipientProposalEventRecord.proposal_revision.desc()
            )
            .limit(1)
        )

        if latest_time is not None and request.occurred_at < latest_time:
            conflict("The decision cannot predate the previous event.")

        if request.decision == "accepted":
            recipient = session.get(
                RecipientProfileRecord,
                record.recipient_id,
                with_for_update=True,
            )

            if recipient is None:
                conflict("The recipient profile is unavailable.")

            if recipient.is_synthetic != record.is_synthetic:
                conflict("The recipient's demonstration status changed.")

            check_eligibility(
                session,
                donation_record,
                recipient,
                record.donation_revision,
                record.recipient_revision,
                now,
            )
        if request.decision == "cancelled":
            transport = session.scalars(
                select(RescueTransportRecord).where(
                    RescueTransportRecord.proposal_id == record.id,
                    RescueTransportRecord.status != "cancelled",
                )
            ).first()

            if transport is not None:
                conflict(
                    "This proposal has scheduled, collected, or delivered "
                    "transport. Scheduled transport must be cancelled first. "
                    "Collected or delivered transport cannot be cancelled "
                    "through this proposal endpoint."
                )
        
        record.status = request.decision
        record.revision += 1

        evidence = request.evidence
        if record.is_synthetic:
            evidence = "SIMULATED DECISION: " + evidence

        session.add(
            RecipientProposalEventRecord(
                proposal_id=record.id,
                proposal_revision=record.revision,
                event_type=request.decision,
                recorded_by=request.recorded_by,
                recipient_contact=request.recipient_contact,
                evidence=evidence,
                occurred_at=request.occurred_at,
            )
        )

        session.flush()
        session.refresh(record)
        response = serialize_proposal(session, record)

    return response