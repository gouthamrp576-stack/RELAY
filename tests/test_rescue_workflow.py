"""Integration checks for proposals and transport using relay_test."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.app.database import get_engine, get_session
from backend.app.main import create_app
from backend.app.models import RecipientProfileRecord


@pytest.fixture
def client():
    engine = create_engine(
        get_engine().url.set(database="relay_test"),
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
    )

    with engine.connect() as connection:
        transaction = connection.begin()

        try:
            assert connection.execute(
                text("SELECT current_database()")
            ).scalar_one() == "relay_test"

            now = datetime.now(timezone.utc)
            recipient_id = uuid4()

            with Session(
                bind=connection,
                join_transaction_mode="create_savepoint",
            ) as session:
                with session.begin():
                    session.add(
                        RecipientProfileRecord(
                            id=recipient_id,
                            profile_key=f"workflow-test-{uuid4()}",
                            name="Synthetic Workflow Recipient",
                            address="Synthetic recipient address",
                            accepted_food_categories=["prepared_meals"],
                            accepted_storage_conditions=["chilled"],
                            required_dietary_tags=["vegetarian"],
                            excluded_allergens=[],
                            available_capacity_meals=50,
                            capacity_checked_at=now - timedelta(minutes=5),
                            capacity_valid_until=now + timedelta(hours=5),
                            capacity_source="Synthetic integration test.",
                            is_active=True,
                            is_synthetic=True,
                            revision=1,
                        )
                    )

            application = create_app()

            def override_session():
                with Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                ) as session:
                    yield session

            application.dependency_overrides[get_session] = override_session

            with TestClient(application) as test_client:
                test_client.recipient_id = str(recipient_id)
                yield test_client

        finally:
            transaction.rollback()
            engine.dispose()


def assert_ok(response):
    assert response.status_code in {200, 201}, response.text
    return response.json()


def make_donation(client, *, confirm=True, future_window=False):
    now = datetime.now(timezone.utc)

    start = (
        now + timedelta(hours=1)
        if future_window
        else now - timedelta(minutes=5)
    )

    saved = assert_ok(
        client.post(
            "/api/v1/donations",
            json={
                "donor_name": "Synthetic Workflow Kitchen",
                "description": "Donation of 35 vegetarian meals.",
                "food_category": "prepared_meals",
                "quantity": 35,
                "unit": "meals",
                "allergens": ["milk", "wheat"],
                "dietary_tags": ["vegetarian"],
                "storage_condition": "chilled",
                "pickup_location": "Synthetic pickup address",
                "prepared_at": (now - timedelta(hours=1)).isoformat(),
                "pickup_available_from": start.isoformat(),
                "pickup_deadline": (
                    now + timedelta(hours=3)
                ).isoformat(),
            },
        )
    )

    if confirm:
        saved = assert_ok(
            client.post(
                f"/api/v1/donations/{saved['id']}/confirm",
                json={
                    "expected_revision": saved["revision"],
                    "confirmed_by": "Synthetic Test Donor",
                    "acknowledged": True,
                },
            )
        )

    return saved


def proposal_body(client, donation):
    return {
        "request_id": str(uuid4()),
        "donation_id": donation["id"],
        "expected_donation_revision": donation["revision"],
        "recipient_id": client.recipient_id,
        "expected_recipient_revision": 1,
        "proposed_by": "Test Coordinator",
        "notes": "Synthetic matching workflow test.",
        "include_synthetic": True,
        "acknowledged": True,
    }


def create_proposal(client, donation):
    return assert_ok(
        client.post(
            "/api/v1/proposals",
            json=proposal_body(client, donation),
        )
    )["proposal"]


def decision_body(revision, decision="accepted"):
    return {
        "expected_revision": revision,
        "decision": decision,
        "recorded_by": "Test Coordinator",
        "recipient_contact": "Synthetic Recipient Contact",
        "evidence": "Synthetic response recorded for integration testing.",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "simulated": True,
        "acknowledged": True,
    }


def accept_proposal(client, proposal):
    return assert_ok(
        client.post(
            f"/api/v1/proposals/{proposal['id']}/decision",
            json=decision_body(proposal["revision"]),
        )
    )


def schedule_body(proposal, *, future_window=False):
    return {
        "request_id": str(uuid4()),
        "proposal_id": proposal["id"],
        "expected_proposal_revision": proposal["revision"],
        "driver_name": "Synthetic Test Driver",
        "scheduled_pickup_at": (
            datetime.now(timezone.utc)
            + timedelta(minutes=70 if future_window else 10)
        ).isoformat(),
        "recorded_by": "Test Coordinator",
        "evidence": "Synthetic driver and pickup arrangement for testing.",
        "simulated": True,
        "acknowledged": True,
    }


def schedule_transport(client, proposal, *, future_window=False):
    return assert_ok(
        client.post(
            "/api/v1/transports",
            json=schedule_body(
                proposal,
                future_window=future_window,
            ),
        )
    )["transport"]


def event_body(revision, event_type):
    return {
        "expected_revision": revision,
        "event_type": event_type,
        "recorded_by": "Test Coordinator",
        "evidence": "Synthetic transport event for integration testing.",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "simulated": True,
        "acknowledged": True,
    }


def accepted_workflow(client, *, future_window=False):
    donation = make_donation(client, future_window=future_window)
    proposal = create_proposal(client, donation)
    proposal = accept_proposal(client, proposal)
    return donation, proposal


def test_unconfirmed_donation_cannot_be_proposed(client):
    donation = make_donation(client, confirm=False)

    response = client.post(
        "/api/v1/proposals",
        json=proposal_body(client, donation),
    )

    assert response.status_code == 409
    listing = assert_ok(
        client.get(
            "/api/v1/proposals",
            params={"donation_id": donation["id"]},
        )
    )
    assert listing["proposals"] == []


def test_proposal_retry_does_not_duplicate_history(client):
    donation = make_donation(client)
    body = proposal_body(client, donation)

    first = assert_ok(client.post("/api/v1/proposals", json=body))
    second = assert_ok(client.post("/api/v1/proposals", json=body))

    assert first["created"] is True
    assert second["created"] is False
    assert first["proposal"]["id"] == second["proposal"]["id"]
    assert len(second["proposal"]["events"]) == 1


def test_transport_requires_recipient_acceptance(client):
    donation = make_donation(client)
    proposal = create_proposal(client, donation)

    response = client.post(
        "/api/v1/transports",
        json=schedule_body(proposal),
    )

    assert response.status_code == 409


def test_delivery_cannot_skip_collection(client):
    _, proposal = accepted_workflow(client)
    transport = schedule_transport(client, proposal)

    response = client.post(
        f"/api/v1/transports/{transport['id']}/events",
        json=event_body(transport["revision"], "delivered"),
    )

    assert response.status_code == 409

    stored = assert_ok(
        client.get(f"/api/v1/transports/{transport['id']}")
    )
    assert stored["status"] == "scheduled"
    assert stored["revision"] == 1
    assert len(stored["events"]) == 1


def test_collection_before_pickup_window_is_rejected(client):
    _, proposal = accepted_workflow(client, future_window=True)
    transport = schedule_transport(
        client,
        proposal,
        future_window=True,
    )

    response = client.post(
        f"/api/v1/transports/{transport['id']}/events",
        json=event_body(transport["revision"], "collected"),
    )

    assert response.status_code == 409
    assert "pickup window" in response.json()["detail"]


def test_complete_transport_preserves_history(client):
    _, proposal = accepted_workflow(client)
    transport = schedule_transport(client, proposal)

    collected = assert_ok(
        client.post(
            f"/api/v1/transports/{transport['id']}/events",
            json=event_body(transport["revision"], "collected"),
        )
    )

    assert collected["status"] == "collected"
    assert collected["revision"] == 2

    delivered = assert_ok(
        client.post(
            f"/api/v1/transports/{transport['id']}/events",
            json=event_body(collected["revision"], "delivered"),
        )
    )

    assert delivered["status"] == "delivered"
    assert delivered["revision"] == 3
    assert [
        event["event_type"]
        for event in delivered["events"]
    ] == ["scheduled", "collected", "delivered"]

    assert all(
        "SIMULATED" in event["evidence"]
        for event in delivered["events"]
    )

    reopened = assert_ok(
        client.get(f"/api/v1/transports/{transport['id']}")
    )
    assert reopened == delivered


def test_stale_transport_revision_cannot_overwrite_progress(client):
    _, proposal = accepted_workflow(client)
    transport = schedule_transport(client, proposal)

    assert_ok(
        client.post(
            f"/api/v1/transports/{transport['id']}/events",
            json=event_body(1, "collected"),
        )
    )

    response = client.post(
        f"/api/v1/transports/{transport['id']}/events",
        json=event_body(1, "delivered"),
    )

    assert response.status_code == 409

    stored = assert_ok(
        client.get(f"/api/v1/transports/{transport['id']}")
    )
    assert stored["status"] == "collected"
    assert stored["revision"] == 2


def test_active_transport_blocks_proposal_cancellation(client):
    _, proposal = accepted_workflow(client)
    schedule_transport(client, proposal)

    response = client.post(
        f"/api/v1/proposals/{proposal['id']}/decision",
        json=decision_body(proposal["revision"], "cancelled"),
    )

    assert response.status_code == 409

    stored = assert_ok(
        client.get(f"/api/v1/proposals/{proposal['id']}")
    )
    assert stored["status"] == "accepted"


def test_fictional_transport_cannot_be_recorded_as_real(client):
    _, proposal = accepted_workflow(client)
    body = schedule_body(proposal)
    body["simulated"] = False

    response = client.post("/api/v1/transports", json=body)

    assert response.status_code == 409