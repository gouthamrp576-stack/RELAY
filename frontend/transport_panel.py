"""Browser controls for coordinator-recorded rescue transport."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import streamlit as st

from frontend.api_client import RelayAPIError, api_request


def parse_time(value):
    try:
        result = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None

    return result if result.tzinfo is not None else None


def show_transport_workflow(proposal):
    st.divider()
    st.subheader("Pickup and delivery")

    try:
        response = api_request(
            "GET",
            f"/api/v1/transports?proposal_id={proposal['id']}",
        )
    except RelayAPIError as error:
        st.error(str(error))
        return

    transport = response["transport"]

    if transport is None:
        if proposal["status"] != "accepted":
            st.info("Record recipient acceptance before arranging transport.")
            return

        show_schedule_form(proposal)
        return

    if transport["is_synthetic"]:
        st.warning(
            "Simulated transport for a fictional recipient. "
            "These records do not represent an actual food delivery."
        )

    labels = {
        "scheduled": "Pickup scheduled",
        "collected": "Collection recorded",
        "delivered": "Delivery recorded",
        "cancelled": "Transport cancelled",
    }

    if transport["status"] == "delivered":
        st.success(labels[transport["status"]])
    else:
        st.info(labels[transport["status"]])

    st.caption("Transport reference")
    st.code(transport["id"], language=None)
    st.text("Assigned driver: " + transport["driver_name"])
    st.text("Planned pickup: " + transport["scheduled_pickup_at"])
    st.caption(f"Transport revision: {transport['revision']}")

    if st.button(
        "Refresh transport",
        key=f"refresh_transport_{transport['id']}",
    ):
        st.rerun()

    st.caption(
        "Driver assignment and progress are entered by a coordinator. "
        "RELAY does not contact the driver or independently verify delivery."
    )

    if transport["status"] in {"scheduled", "collected"}:
        show_progress_form(transport)

    st.caption("Transport history")

    for event in transport["events"]:
        with st.container(border=True):
            st.text(event["event_type"].replace("_", " ").title())
            st.caption(
                f"Revision {event['transport_revision']} "
                f"• Occurred: {event['occurred_at']}"
            )
            st.text("Recorded by: " + event["recorded_by"])
            st.text(event["evidence"])
            st.caption("Saved: " + event["recorded_at"])

    if transport["status"] == "cancelled":
        st.info(
            "This transport record is closed. To select another recipient, "
            "cancel the recipient proposal and create a new proposal."
        )


def show_schedule_form(proposal):
    donation = proposal["snapshot"].get("donation", {})
    start = parse_time(donation.get("pickup_available_from"))
    deadline = parse_time(donation.get("pickup_deadline"))
    now = datetime.now(timezone.utc)

    if start is None or deadline is None:
        st.warning("The proposal does not contain a valid pickup window.")
        return

    if deadline <= now:
        st.warning(
            "The pickup deadline has passed. Create a fresh donation "
            "for another rescue."
        )
        return

    st.text("Pickup available from: " + donation["pickup_available_from"])
    st.text("Pickup deadline: " + donation["pickup_deadline"])

    suggested = max(now + timedelta(minutes=5), start)
    if suggested >= deadline:
        suggested = now + (deadline - now) / 2
        suggested = max(suggested, start)

    key = f"schedule_{proposal['id']}_{proposal['revision']}"

    with st.form(key):
        driver = st.text_input(
            "Assigned driver name",
            max_chars=120,
        )
        pickup_text = st.text_input(
            "Agreed pickup time, including UTC offset",
            value=suggested.replace(microsecond=0).isoformat(),
            help="Example: 2026-11-27T16:30:00+00:00",
        )
        coordinator = st.text_input(
            "Coordinator recording the arrangement",
            max_chars=120,
        )
        evidence = st.text_area(
            "Arrangement evidence",
            max_chars=2000,
            placeholder=(
                "Describe the agreed driver and pickup arrangement. "
                "Clearly identify fictional arrangements as simulated."
            ),
        )

        if proposal["is_synthetic"]:
            simulated = st.checkbox(
                "This driver assignment and pickup arrangement are simulated."
            )
        else:
            simulated = False

        acknowledged = st.checkbox(
            "I reviewed the accepted proposal and agreed transport details."
        )
        submit = st.form_submit_button(
            "Save pickup arrangement",
            type="primary",
        )

    if not submit:
        return

    pickup = parse_time(pickup_text)

    if len(driver.strip()) < 2 or len(coordinator.strip()) < 2:
        st.warning("Enter both the driver and coordinator names.")
        return

    if pickup is None:
        st.warning("Enter a valid date and time with a UTC offset.")
        return

    if len(evidence.strip()) < 10:
        st.warning("Enter arrangement evidence with at least 10 characters.")
        return

    if proposal["is_synthetic"] and not simulated:
        st.warning("Identify the fictional arrangement as simulated.")
        return

    if not acknowledged:
        st.warning("Select the review checkbox.")
        return

    payload = {
        "proposal_id": proposal["id"],
        "expected_proposal_revision": proposal["revision"],
        "driver_name": driver.strip(),
        "scheduled_pickup_at": pickup.isoformat(),
        "recorded_by": coordinator.strip(),
        "evidence": evidence.strip(),
        "simulated": simulated,
        "acknowledged": True,
    }

    pending_key = f"{key}_pending"
    pending = st.session_state.get(pending_key)

    if not pending or pending["payload"] != payload:
        pending = {
            "request_id": str(uuid4()),
            "payload": payload,
        }
        st.session_state[pending_key] = pending

    try:
        api_request(
            "POST",
            "/api/v1/transports",
            {**payload, "request_id": pending["request_id"]},
        )
        st.session_state.pop(pending_key, None)
        st.session_state["notice"] = "Pickup arrangement saved."
        st.rerun()
    except RelayAPIError as error:
        st.error(str(error))


def show_progress_form(transport):
    options = (
        ["collected", "cancelled"]
        if transport["status"] == "scheduled"
        else ["delivered"]
    )

    labels = {
        "collected": "Record collection",
        "delivered": "Record delivery",
        "cancelled": "Cancel transport",
    }

    key = f"transport_event_{transport['id']}_{transport['revision']}"

    with st.form(key):
        event_type = st.selectbox(
            "Progress update",
            options,
            format_func=lambda value: labels[value],
        )
        coordinator = st.text_input(
            "Coordinator recording this update",
            max_chars=120,
        )
        evidence = st.text_area(
            "Collection, delivery, or cancellation evidence",
            max_chars=2000,
        )

        if transport["is_synthetic"]:
            simulated = st.checkbox(
                "This transport update is simulated."
            )
        else:
            simulated = False

        acknowledged = st.checkbox(
            "I confirm this accurately records the transport update."
        )
        submit = st.form_submit_button(
            "Save transport update",
            type="primary",
        )

    if not submit:
        return

    if len(coordinator.strip()) < 2:
        st.warning("Enter the coordinator's name.")
        return

    if len(evidence.strip()) < 10:
        st.warning("Provide evidence with at least 10 characters.")
        return

    if transport["is_synthetic"] and not simulated:
        st.warning("Identify this fictional transport update as simulated.")
        return

    if not acknowledged:
        st.warning("Select the acknowledgement checkbox.")
        return

    try:
        api_request(
            "POST",
            f"/api/v1/transports/{transport['id']}/events",
            {
                "expected_revision": transport["revision"],
                "event_type": event_type,
                "recorded_by": coordinator.strip(),
                "evidence": evidence.strip(),
                "occurred_at": datetime.now(timezone.utc).isoformat(),
                "simulated": simulated,
                "acknowledged": True,
            },
        )
        st.session_state["notice"] = "Transport update saved."
        st.rerun()
    except RelayAPIError as error:
        st.error(str(error))