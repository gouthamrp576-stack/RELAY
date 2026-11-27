"""Display recipient matching results for a confirmed donation."""

from datetime import datetime, timezone

import streamlit as st

from frontend.api_client import RelayAPIError, api_request


def parse_timestamp(value):
    if not value:
        return None

    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None

    if timestamp.tzinfo is None:
        return None

    return timestamp


def display_timestamp(value):
    timestamp = parse_timestamp(value)

    if timestamp is None:
        return "Not supplied"

    return timestamp.astimezone().strftime(
        "%d %b %Y, %I:%M %p %Z (UTC%z)"
    )


def show_recipient_card(recipient):
    with st.container(border=True):
        st.subheader(recipient["recipient_name"])

        if recipient["is_synthetic"]:
            st.caption("Fictional recipient — demonstration data")

        status = recipient["status"]

        if status == "eligible_for_review":
            st.success("Eligible for coordinator review")
        elif status == "needs_verification":
            st.warning("More information or verification required")
        else:
            st.error("Excluded by recorded requirements")

        capacity = recipient.get("available_capacity_meals")
        current = recipient.get("capacity_snapshot_is_current")

        if capacity is None:
            st.text("Recorded capacity: unknown")
        elif current is True:
            st.text(f"Recorded capacity at evaluation: {capacity} meals")
        else:
            st.text(
                f"Recorded capacity: {capacity} meals "
                "— not a current capacity snapshot"
            )

        st.caption(
            "Capacity snapshot expires: "
            + display_timestamp(recipient.get("capacity_valid_until"))
        )

        exclusions = recipient.get("exclusions") or []
        verification = recipient.get("verification_needed") or []
        passed = recipient.get("passed_checks") or []

        if exclusions:
            st.caption("Reasons for exclusion")
            for reason in exclusions:
                st.text("• " + reason["message"])

        if verification:
            st.caption("What needs verification")
            for reason in verification:
                st.text("• " + reason["message"])

        if passed:
            with st.expander("Requirements that matched"):
                for message in passed:
                    st.text("• " + message)

        st.caption(
            f"Recipient profile revision: {recipient['recipient_revision']}"
        )


def show_recipient_matching(record):
    st.divider()
    st.subheader("Find a recipient")
    st.text(
        "Compare this confirmed donation with active recipient profiles. "
        "Each result explains the matching requirements and any gaps."
    )

    st.session_state.setdefault("recipient_matching_result", None)
    st.session_state.setdefault("recipient_matching_context", None)

    if record.get("status") != "confirmed":
        st.session_state["recipient_matching_result"] = None
        st.info("Confirm the donation before checking recipients.")
        return

    deadline = parse_timestamp(
        record.get("donation", {}).get("pickup_deadline")
    )

    if deadline is None:
        st.session_state["recipient_matching_result"] = None
        st.warning("A valid pickup deadline is required for matching.")
        return

    if deadline <= datetime.now(timezone.utc):
        st.session_state["recipient_matching_result"] = None
        st.warning(
            "This donation's pickup deadline has passed. "
            "Create and confirm a new donation with current details "
            "before checking recipients."
        )
        return

    include_synthetic = st.checkbox(
        "Include fictional recipients for demonstration",
        value=False,
        key=f"matching_demo_{record['id']}_{record['revision']}",
    )

    context = (
        record["id"],
        record["revision"],
        include_synthetic,
    )

    # Results belong to one donation, revision, and demonstration setting.
    if st.session_state["recipient_matching_context"] != context:
        st.session_state["recipient_matching_result"] = None
        st.session_state["recipient_matching_context"] = context

    if include_synthetic:
        st.warning(
            "Demonstration mode: fictional organizations and capacity "
            "records may appear in these results."
        )

    check = st.button(
        "Check recipient matches",
        type="primary",
        key=f"check_matches_{record['id']}_{record['revision']}",
    )

    if check:
        # Clear previous results before a new request, including failures.
        st.session_state["recipient_matching_result"] = None

        try:
            with st.spinner("Checking recipient requirements and capacity…"):
                result = api_request(
                    "POST",
                    f"/api/v1/donations/{record['id']}/matches",
                    {
                        "expected_revision": record["revision"],
                        "include_synthetic": include_synthetic,
                    },
                )

            st.session_state["recipient_matching_result"] = result

        except RelayAPIError as error:
            st.error(str(error))

            if error.status_code == 409:
                st.info(
                    "Refresh the donation above and review its status "
                    "and pickup deadline before checking again."
                )

    result = st.session_state["recipient_matching_result"]

    if result is None:
        return

    # Check for capacity expiry whenever the panel reruns.
    now = datetime.now(timezone.utc)

    for recipient in result["recommendations"]:
        expiry = parse_timestamp(recipient.get("capacity_valid_until"))

        if (
            recipient.get("capacity_snapshot_is_current") is True
            and expiry is not None
            and expiry <= now
        ):
            st.session_state["recipient_matching_result"] = None
            st.warning(
                "A capacity snapshot used in these results has expired. "
                "Click Check recipient matches to evaluate again."
            )
            return

    st.caption(
        "Evaluated: " + display_timestamp(result["evaluated_at"])
    )
    st.caption(
        "Results describe records at the evaluation time. "
        "Click Check recipient matches again to refresh them."
    )

    if result["contains_synthetic_profiles"]:
        st.warning(
            "These results include fictional recipient profiles. "
            "They do not represent commitments from real organizations."
        )

    if result["status"] == "no_active_recipients":
        st.info(
            "No active recipient profiles are available for this setting. "
            "Public guidance documents alone do not establish a "
            "recipient's receiving requirements or current capacity."
        )
        return

    eligible, verification, excluded = st.columns(3)

    eligible.metric(
        "Eligible for review",
        result["eligible_for_review_count"],
    )
    verification.metric(
        "Needs verification",
        result["needs_verification_count"],
    )
    excluded.metric(
        "Excluded",
        result["excluded_count"],
    )

    st.info(
        "Matching does not reserve capacity or book a delivery. "
        "A coordinator must obtain recipient acceptance and arrange "
        "transport separately."
    )

    for recipient in result["recommendations"]:
        show_recipient_card(recipient)