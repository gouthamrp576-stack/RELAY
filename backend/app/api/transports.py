"""Coordinator-recorded transport scheduling and progress."""

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.api.donations import get_record_or_404
from backend.app.api.proposals import check_eligibility, conflict
from backend.app.database import get_session
from backend.app.models import (
    RecipientProfileRecord,
    RecipientProposalRecord,
    RescueTransportEventRecord,
    RescueTransportRecord,
)
from backend.app.schemas.transport import (
    TransportEventRequest,
    TransportScheduleRequest,
)


router = APIRouter(prefix="/transports", tags=["Rescue transport"])
DatabaseSession = Annotated[Session, Depends(get_session)]


def lock_proposal_and_donation(session, proposal_id):
    """Keep donation -> proposal -> transport lock ordering."""

    donation_id = session.scalar(
        select(RecipientProposalRecord.donation_id).where(
            RecipientProposalRecord.id == proposal_id
        )
    )

    if donation_id is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")

    donation = get_record_or_404(session, donation_id, lock=True)

    proposal = session.scalars(
        select(RecipientProposalRecord)
        .where(RecipientProposalRecord.id == proposal_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()

    return proposal, donation


def serialize_transport(session, record):
    events = session.scalars(
        select(RescueTransportEventRecord)
        .where(RescueTransportEventRecord.transport_id == record.id)
        .order_by(RescueTransportEventRecord.transport_revision)
    ).all()

    return {
        "id": record.id,
        "proposal_id": record.proposal_id,
        "driver_name": record.driver_name,
        "scheduled_pickup_at": record.scheduled_pickup_at,
        "status": record.status,
        "revision": record.revision,
        "is_synthetic": record.is_synthetic,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "snapshot": record.snapshot,
        "events": [
            {
                "id": event.id,
                "transport_revision": event.transport_revision,
                "event_type": event.event_type,
                "recorded_by": event.recorded_by,
                "evidence": event.evidence,
                "occurred_at": event.occurred_at,
                "recorded_at": event.recorded_at,
            }
            for event in events
        ],
        "notice": (
            "Transport arrangements and progress are coordinator-recorded. "
            "This application does not contact or authenticate drivers, "
            "reserve recipient capacity, or independently verify delivery."
        ),
    }


@router.post("", summary="Record agreed transport arrangements")
def schedule_transport(
    request: TransportScheduleRequest,
    session: DatabaseSession,
):
    try:
        with session.begin():
            proposal, donation = lock_proposal_and_donation(
                session,
                request.proposal_id,
            )

            submitted = request.model_dump(mode="json")

            existing = session.scalars(
                select(RescueTransportRecord).where(
                    RescueTransportRecord.request_id == request.request_id
                )
            ).one_or_none()

            if existing is not None:
                if existing.snapshot.get("request") != submitted:
                    conflict("This request ID belongs to another submission.")

                return {
                    "created": False,
                    "transport": serialize_transport(session, existing),
                }

            previous = session.scalars(
                select(RescueTransportRecord).where(
                    RescueTransportRecord.proposal_id == proposal.id
                )
            ).one_or_none()

            if previous is not None:
                conflict(
                    "This proposal already has a transport record. "
                    "Retrieve its existing transport."
                )

            if proposal.status != "accepted":
                conflict("Recipient acceptance is required before scheduling.")

            if proposal.revision != request.expected_proposal_revision:
                conflict("The proposal changed. Refresh it before scheduling.")

            if request.simulated != proposal.is_synthetic:
                conflict(
                    "The simulated flag must match the recipient's "
                    "fictional status."
                )

            recipient = session.get(
                RecipientProfileRecord,
                proposal.recipient_id,
                with_for_update=True,
            )

            if recipient is None:
                conflict("The recipient profile is unavailable.")

            if recipient.is_synthetic != proposal.is_synthetic:
                conflict("The recipient's fictional status changed.")

            now = datetime.now(timezone.utc)

            donation_data, recipient_data, matching = check_eligibility(
                session,
                donation,
                recipient,
                proposal.donation_revision,
                proposal.recipient_revision,
                now,
            )

            if request.scheduled_pickup_at < now:
                conflict("The planned pickup time must not be in the past.")

            if not (
                donation_data.pickup_available_from
                <= request.scheduled_pickup_at
                < donation_data.pickup_deadline
            ):
                conflict(
                    "Schedule pickup within the donation's available "
                    "pickup window and before its deadline."
                )

            record = RescueTransportRecord(
                request_id=request.request_id,
                proposal_id=proposal.id,
                driver_name=request.driver_name,
                scheduled_pickup_at=request.scheduled_pickup_at,
                status="scheduled",
                revision=1,
                is_synthetic=proposal.is_synthetic,
                snapshot={
                    "request": submitted,
                    "proposal_revision": proposal.revision,
                    "donation": donation_data.model_dump(mode="json"),
                    "recipient": recipient_data.model_dump(mode="json"),
                    "matching": matching.model_dump(mode="json"),
                },
            )

            session.add(record)
            session.flush()

            evidence = request.evidence
            if record.is_synthetic:
                evidence = "SIMULATED ARRANGEMENT: " + evidence

            session.add(
                RescueTransportEventRecord(
                    transport_id=record.id,
                    transport_revision=1,
                    event_type="scheduled",
                    recorded_by=request.recorded_by,
                    evidence=evidence,
                    occurred_at=now,
                )
            )

            session.flush()
            response = {
                "created": True,
                "transport": serialize_transport(session, record),
            }

        return response

    except IntegrityError:
        raise HTTPException(
            status_code=409,
            detail=(
                "A transport record already exists or another request "
                "was saved concurrently. Refresh before retrying."
            ),
        ) from None


@router.get("", summary="Retrieve transport for a proposal")
def find_transport(
    proposal_id: UUID,
    session: DatabaseSession,
):
    if session.get(RecipientProposalRecord, proposal_id) is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")

    record = session.scalars(
        select(RescueTransportRecord).where(
            RescueTransportRecord.proposal_id == proposal_id
        )
    ).one_or_none()

    return {
        "transport": (
            serialize_transport(session, record)
            if record is not None
            else None
        )
    }


@router.get("/{transport_id}", summary="Retrieve transport and history")
def retrieve_transport(
    transport_id: UUID,
    session: DatabaseSession,
):
    record = session.get(RescueTransportRecord, transport_id)

    if record is None:
        raise HTTPException(status_code=404, detail="Transport not found.")

    return serialize_transport(session, record)


@router.post("/{transport_id}/events", summary="Record collection or delivery")
def record_transport_event(
    transport_id: UUID,
    request: TransportEventRequest,
    session: DatabaseSession,
):
    with session.begin():
        proposal_id = session.scalar(
            select(RescueTransportRecord.proposal_id).where(
                RescueTransportRecord.id == transport_id
            )
        )

        if proposal_id is None:
            raise HTTPException(status_code=404, detail="Transport not found.")

        proposal, donation = lock_proposal_and_donation(
            session,
            proposal_id,
        )

        record = session.scalars(
            select(RescueTransportRecord)
            .where(RescueTransportRecord.id == transport_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()

        if request.expected_revision != record.revision:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Refresh the transport before recording progress.",
                    "current_revision": record.revision,
                },
            )

        allowed = {
            "scheduled": {"collected", "cancelled"},
            "collected": {"delivered"},
            "delivered": set(),
            "cancelled": set(),
        }

        if request.event_type not in allowed[record.status]:
            conflict(
                f"Cannot change {record.status} transport "
                f"to {request.event_type}."
            )

        if request.simulated != record.is_synthetic:
            conflict("The simulated flag must match this transport record.")

        now = datetime.now(timezone.utc)

        latest_time = session.scalar(
            select(RescueTransportEventRecord.occurred_at)
            .where(RescueTransportEventRecord.transport_id == record.id)
            .order_by(
                RescueTransportEventRecord.transport_revision.desc()
            )
            .limit(1)
        )

        if request.occurred_at > now:
            conflict("An actual event time cannot be in the future.")

        if (
            request.occurred_at < record.created_at
            or (
                latest_time is not None
                and request.occurred_at < latest_time
            )
        ):
            conflict("The event cannot predate the transport's history.")

        if request.event_type != "cancelled":
            if proposal.status != "accepted":
                conflict("The recipient proposal is no longer accepted.")

            if proposal.revision != record.snapshot["proposal_revision"]:
                conflict("The accepted proposal changed after scheduling.")

        if request.event_type == "collected":
            if donation.revision != proposal.donation_revision:
                conflict("The donation revision changed.")

            start = donation.pickup_available_from
            deadline = donation.pickup_deadline

            if (
                start is None
                or deadline is None
                or not start <= request.occurred_at < deadline
            ):
                conflict(
                    "Collection must occur within the donation's "
                    "pickup window and before its deadline."
                )

        # Delivery may be recorded after the pickup deadline:
        # the preceding collection must already have been recorded.
        record.status = request.event_type
        record.revision += 1

        evidence = request.evidence
        if record.is_synthetic:
            evidence = "SIMULATED EVENT: " + evidence

        session.add(
            RescueTransportEventRecord(
                transport_id=record.id,
                transport_revision=record.revision,
                event_type=request.event_type,
                recorded_by=request.recorded_by,
                evidence=evidence,
                occurred_at=request.occurred_at,
            )
        )

        session.flush()
        session.refresh(record)
        response = serialize_transport(session, record)

    return response