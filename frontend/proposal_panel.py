"""Browser controls for recipient proposals and decision history."""

from datetime import datetime, timezone
from uuid import uuid4

import streamlit as st

from frontend.api_client import RelayAPIError, api_request
from frontend.transport_panel import show_transport_workflow


def show_api_error(error):
    st.error(str(error))

    if error.status_code == 409:
        st.info(
            "Refresh the proposal list and recipient matches before "
            "submitting again."
        )


def show_proposal_workflow(record):
    st.divider()
    st.subheader("Recipient coordination")
    st.caption(
        "Save a reviewed proposal, then record the recipient's response. "
        "Acceptance does not reserve capacity or schedule transport."
    )

    if record.get("status") != "confirmed":
        st.info("Confirm this donation before proposing a recipient.")
        return

    donation_id = record["id"]
    prefix = f"proposal_{donation_id}"

    if st.button("Refresh proposals", key=f"{prefix}_refresh"):
        st.rerun()

    try:
        response = api_request(
            "GET",
            f"/api/v1/proposals?donation_id={donation_id}",
        )
    except RelayAPIError as error:
        show_api_error(error)
        return

    proposals = response["proposals"]

    active = [
        proposal
        for proposal in proposals
        if proposal["status"] in {"proposed", "accepted"}
    ]

    if active:
        st.info(
            "This donation already has an active recipient proposal. "
            "Review it below before creating another."
        )
    else:
        show_create_form(record, prefix)

    if not proposals:
        st.caption("No recipient proposal has been saved yet.")
        return

    st.subheader("Saved proposals")

    by_id = {
        proposal["id"]: proposal
        for proposal in proposals
    }

    def proposal_label(proposal_id):
        proposal = by_id[proposal_id]
        recipient = proposal["snapshot"].get("recipient", {})
        name = recipient.get("name", "Recipient")

        return (
            f"{name} — {proposal['status'].replace('_', ' ').title()} "
            f"— {proposal_id[:8]}"
        )

    selected_id = st.selectbox(
        "Select a saved proposal",
        list(by_id),
        format_func=proposal_label,
        key=f"{prefix}_selected",
    )

    proposal = by_id[selected_id]

    st.caption("Proposal reference")
    st.code(proposal["id"], language=None)

    if proposal["is_synthetic"]:
        st.warning(
            "Fictional recipient: decisions recorded here are simulations."
        )

    status_labels = {
        "proposed": "Awaiting recipient decision",
        "accepted": "Recipient acceptance recorded",
        "declined": "Recipient rejection recorded",
        "cancelled": "Proposal cancelled",
    }

    st.text("Status: " + status_labels[proposal["status"]])
    st.caption(f"Proposal revision: {proposal['revision']}")
    st.text("Proposed by: " + proposal["proposed_by"])

    recipient = proposal["snapshot"].get("recipient", {})
    st.text("Recipient: " + recipient.get("name", "Unknown"))

    st.caption(
        "Names and communication evidence are coordinator-entered. "
        "This application does not authenticate the recipient's identity."
    )

    # Keep the main transport workflow visible beneath an accepted proposal.
    show_transport_workflow(proposal)

    if proposal["status"] == "proposed":
        st.subheader("Record recipient response")
        show_decision_form(proposal)

    elif proposal["status"] == "accepted":
        with st.expander("Cancel the accepted proposal"):
            st.caption(
                "Scheduled transport must be cancelled first. "
                "The API prevents proposal cancellation when transport "
                "has already been collected or delivered."
            )
            show_decision_form(proposal)

    st.subheader("Decision history")

    for event in proposal["events"]:
        with st.container(border=True):
            st.text(event["event_type"].replace("_", " ").title())

            st.caption(
                f"Revision {event['proposal_revision']} "
                f"• Occurred: {event['occurred_at']}"
            )

            st.text("Recorded by: " + event["recorded_by"])

            if event.get("recipient_contact"):
                st.text(
                    "Recipient contact: " + event["recipient_contact"]
                )

            st.text(event["evidence"])
            st.caption("Saved: " + event["recorded_at"])


def show_create_form(record, prefix):
    result = st.session_state.get("recipient_matching_result")

    if (
        not result
        or result.get("donation_id") != record["id"]
        or result.get("donation_revision") != record["revision"]
    ):
        st.info(
            "Run Check recipient matches above to choose a recipient."
        )
        return

    candidates = {
        item["recipient_id"]: item
        for item in result["recommendations"]
        if item["status"] == "eligible_for_review"
    }

    if not candidates:
        st.info(
            "No eligible recipient is available in the current results."
        )
        return

    with st.form(f"{prefix}_create"):
        selected_id = st.selectbox(
            "Recipient to propose",
            list(candidates),
            format_func=lambda value: candidates[value]["recipient_name"],
        )

        proposed_by = st.text_input(
            "Coordinator name",
            max_chars=120,
        )

        notes = st.text_area(
            "Reason for proposing this recipient",
            max_chars=2000,
            placeholder=(
                "Explain why this recipient is suitable and what "
                "communication is needed."
            ),
        )

        acknowledged = st.checkbox(
            "I reviewed the donation and recipient requirements."
        )

        submit = st.form_submit_button(
            "Save recipient proposal",
            type="primary",
        )

    if not submit:
        return

    if len(proposed_by.strip()) < 2:
        st.warning("Enter the coordinator's name.")
        return

    if len(notes.strip()) < 5:
        st.warning("Enter a reason with at least five characters.")
        return

    if not acknowledged:
        st.warning("Review the details and select the checkbox.")
        return

    recipient = candidates[selected_id]

    payload = {
        "donation_id": record["id"],
        "expected_donation_revision": record["revision"],
        "recipient_id": selected_id,
        "expected_recipient_revision": recipient["recipient_revision"],
        "proposed_by": proposed_by.strip(),
        "notes": notes.strip(),
        "include_synthetic": bool(recipient["is_synthetic"]),
        "acknowledged": True,
    }

    # Reuse the request ID when retrying the same submission.
    pending_key = f"{prefix}_pending"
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
            "/api/v1/proposals",
            {
                **payload,
                "request_id": pending["request_id"],
            },
        )

        st.session_state.pop(pending_key, None)
        st.session_state["notice"] = "Recipient proposal saved."
        st.rerun()

    except RelayAPIError as error:
        show_api_error(error)


def show_decision_form(proposal):
    options = (
        ["accepted", "declined", "cancelled"]
        if proposal["status"] == "proposed"
        else ["cancelled"]
    )

    labels = {
        "accepted": "Record acceptance",
        "declined": "Record rejection",
        "cancelled": "Cancel proposal",
    }

    form_key = f"decision_{proposal['id']}_{proposal['revision']}"

    with st.form(form_key):
        decision = st.selectbox(
            "Decision",
            options,
            format_func=lambda value: labels[value],
        )

        recorded_by = st.text_input(
            "Name of coordinator recording this decision",
            max_chars=120,
        )

        contact = st.text_input(
            "Recipient contact name — required for acceptance or rejection",
            max_chars=150,
        )

        evidence = st.text_area(
            "Communication evidence or cancellation reason",
            max_chars=2000,
            placeholder=(
                "Record how the response was obtained and what was agreed. "
                "For a fictional recipient, describe the simulated response."
            ),
        )

        if proposal["is_synthetic"]:
            simulated = st.checkbox(
                "This is a simulated decision for a fictional recipient."
            )
        else:
            simulated = False

        acknowledged = st.checkbox(
            "I confirm this accurately records the decision."
        )

        submit = st.form_submit_button(
            "Save decision",
            type="primary",
        )

    if not submit:
        return

    if len(recorded_by.strip()) < 2:
        st.warning("Enter the coordinator's name.")
        return

    if (
        decision in {"accepted", "declined"}
        and len(contact.strip()) < 2
    ):
        st.warning("Enter the recipient contact name.")
        return

    if len(evidence.strip()) < 10:
        st.warning(
            "Provide evidence or a reason with at least 10 characters."
        )
        return

    if proposal["is_synthetic"] and not simulated:
        st.warning(
            "Identify this fictional recipient decision as simulated."
        )
        return

    if not acknowledged:
        st.warning("Select the acknowledgement checkbox.")
        return

    try:
        api_request(
            "POST",
            f"/api/v1/proposals/{proposal['id']}/decision",
            {
                "expected_revision": proposal["revision"],
                "decision": decision,
                "recorded_by": recorded_by.strip(),
                "recipient_contact": contact.strip() or None,
                "evidence": evidence.strip(),
                "occurred_at": datetime.now(timezone.utc).isoformat(),
                "simulated": simulated,
                "acknowledged": True,
            },
        )

        st.session_state["notice"] = "Decision and history saved."
        st.rerun()

    except RelayAPIError as error:
        show_api_error(error)