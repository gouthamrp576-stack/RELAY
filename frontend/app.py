"""RELAY browser workspace."""

from urllib.parse import urlparse
from uuid import UUID

import streamlit as st

from frontend.api_client import RelayAPIError, api_request
from frontend.matching_panel import show_recipient_matching
from frontend.proposal_panel import show_proposal_workflow
from frontend.photo_intake_panel import show_photo_intake


st.set_page_config(
    page_title="RELAY",
    page_icon="🍃",
    layout="wide",
)


PAGES = ["Donate food", "Review & confirm", "Policy guidance"]

SOURCE_OPTIONS = {
    "Ottawa Food Bank": "ottawa-food-bank-donation-guidance",
    "Second Harvest": "second-harvest-business-donation-guidance",
    "Foodsharing Ottawa": "foodsharing-ottawa-donor-guidance",
}

DEFAULTS = {
    "conversation": None,
    "messages": [],
    "saved_donation": None,
    "policy_result": None,
    "unsent_message": None,
}

for name, default in DEFAULTS.items():
    if name not in st.session_state:
        st.session_state[name] = default

if "navigate_to" in st.session_state:
    st.session_state["workspace_page"] = st.session_state.pop("navigate_to")


def navigate(page):
    st.session_state["navigate_to"] = page
    st.rerun()


def show_error(error):
    st.error(str(error))

    if error.status_code == 409:
        st.info(
            "Refresh the latest record and review it before submitting "
            "another change."
        )


def reference_value(value):
    return str(UUID(value.strip()))


def show_donation_details(donation):
    quantity = donation.get("quantity")
    unit = donation.get("unit")

    first, second, third = st.columns(3)

    first.metric(
        "Quantity",
        str(quantity) if quantity is not None else "Unknown",
        unit or "",
    )
    second.metric(
        "Food category",
        (donation.get("food_category") or "Unknown")
        .replace("_", " ")
        .title(),
    )
    third.metric(
        "Storage",
        (donation.get("storage_condition") or "Unknown").title(),
    )

    st.caption("Donor")
    st.text(donation.get("donor_name") or "Not supplied")

    st.caption("Description")
    st.text(donation.get("description") or "Not supplied")

    allergens = donation.get("allergens")

    if allergens is None:
        allergen_text = "Unknown — information required"
    elif allergens == []:
        allergen_text = "None reported by the donor"
    else:
        allergen_text = ", ".join(allergens)

    left, right = st.columns(2)

    with left:
        st.caption("Allergens")
        st.text(allergen_text)

        st.caption("Dietary tags")
        st.text(", ".join(donation.get("dietary_tags") or []) or "Not supplied")

        st.caption("Pickup location")
        st.text(donation.get("pickup_location") or "Not supplied")

    with right:
        st.caption("Prepared at")
        st.text(donation.get("prepared_at") or "Not supplied")

        st.caption("Pickup available from")
        st.text(donation.get("pickup_available_from") or "Not supplied")

        st.caption("Pickup deadline")
        st.text(donation.get("pickup_deadline") or "Not supplied")


def load_conversation(conversation_id):
    record = api_request(
        "GET",
        f"/api/v1/intake/conversations/{conversation_id}",
    )
    st.session_state["conversation"] = record

    if record.get("donation_id"):
        st.session_state["saved_donation"] = api_request(
            "GET",
            f"/api/v1/donations/{record['donation_id']}",
        )

    return record


def donation_page():
    st.title("Tell us about your surplus food")
    st.write(
        "Describe what is available. The intake agent will collect "
        "missing details and prepare a proposal for your review."
    )

    with st.expander("Resume an existing conversation"):
        with st.form("resume_conversation"):
            reference = st.text_input("Conversation reference")
            resume = st.form_submit_button("Resume conversation")

        if resume:
            try:
                record = load_conversation(reference_value(reference))
                latest = record.get("latest_result") or {}

                st.session_state["messages"] = []
                st.session_state["unsent_message"] = None

                if latest.get("agent_reply"):
                    st.session_state["messages"].append(
                        {"role": "assistant", "text": latest["agent_reply"]}
                    )

                st.session_state["notice"] = (
                    "Latest conversation state restored. "
                    "Earlier messages are not displayed in this view."
                )
                st.rerun()

            except ValueError:
                st.error("Enter a valid conversation reference.")
            except RelayAPIError as error:
                show_error(error)

    conversation = st.session_state["conversation"]

    if conversation is None:
        with st.form("start_conversation"):
            donor_name = st.text_input(
                "Donor or organization name",
                max_chars=120,
            )
            start = st.form_submit_button(
                "Start donation",
                type="primary",
            )

        if start:
            if len(donor_name.strip()) < 2:
                st.warning("Enter a donor name with at least two characters.")
            else:
                try:
                    record = api_request(
                        "POST",
                        "/api/v1/intake/conversations",
                        {"donor_name": donor_name.strip()},
                    )
                    st.session_state["conversation"] = record
                    st.session_state["messages"] = []
                    st.session_state["unsent_message"] = None
                    st.rerun()
                except RelayAPIError as error:
                    show_error(error)

        return

    st.caption("Conversation reference — keep this to resume later")
    st.code(conversation["id"], language=None)

    refresh_column, new_column = st.columns(2)

    with refresh_column:
        if st.button("Refresh conversation"):
            try:
                load_conversation(conversation["id"])
                st.rerun()
            except RelayAPIError as error:
                show_error(error)

    with new_column:
        if st.button("Start a different donation"):
            st.session_state["conversation"] = None
            st.session_state["messages"] = []
            st.session_state["unsent_message"] = None
            st.rerun()

    if conversation.get("donation_id"):
        st.success("This conversation has been saved as a donation draft.")

        if st.button("Open saved donation", type="primary"):
            try:
                st.session_state["saved_donation"] = api_request(
                    "GET",
                    f"/api/v1/donations/{conversation['donation_id']}",
                )
                navigate("Review & confirm")
            except RelayAPIError as error:
                show_error(error)

        return

    for message in st.session_state["messages"]:
        with st.chat_message(message["role"]):
            st.text(message["text"])

    if st.session_state["unsent_message"]:
        with st.expander("Message that could not be submitted", expanded=True):
            st.text(st.session_state["unsent_message"])
            st.caption(
                "Refresh the conversation first. Then copy and resend "
                "the message if it is still needed."
            )
            
    show_photo_intake()
    prompt = st.chat_input(
        "Describe your food, answer a question, or correct a detail…",
        max_chars=2000,
    )

    if prompt and prompt.strip():
        try:
            with st.spinner("Preparing your donation proposal…"):
                updated = api_request(
                    "POST",
                    f"/api/v1/intake/conversations/{conversation['id']}/messages",
                    {
                        "expected_revision": conversation["revision"],
                        "message": prompt.strip(),
                    },
                )

            st.session_state["conversation"] = updated
            st.session_state["unsent_message"] = None
            st.session_state["messages"].append(
                {"role": "user", "text": prompt.strip()}
            )

            latest = updated.get("latest_result") or {}

            if latest.get("agent_reply"):
                st.session_state["messages"].append(
                    {"role": "assistant", "text": latest["agent_reply"]}
                )

            st.rerun()

        except RelayAPIError as error:
            st.session_state["unsent_message"] = prompt
            show_error(error)

    latest = conversation.get("latest_result") or {}
    donation = latest.get("donation")

    if not donation:
        return

    st.divider()
    st.subheader("Your current proposal")

    show_donation_details(donation)

    missing = latest.get("missing_fields") or []

    if missing:
        st.warning(
            "Still needed: "
            + ", ".join(field.replace("_", " ") for field in missing)
        )
        return

    if latest.get("status") != "needs_review":
        st.info("Resolve the agent's validation feedback before saving.")
        return

    st.info(
        "Review every detail above. Send a correction in the conversation "
        "if anything is wrong."
    )

    with st.form(f"save_proposal_{conversation['id']}_{conversation['revision']}"):
        reviewed = st.checkbox("I have reviewed the donation details.")
        save = st.form_submit_button(
            "Save reviewed draft",
            type="primary",
        )

    if save:
        if not reviewed:
            st.warning("Review the details and select the checkbox first.")
        else:
            try:
                result = api_request(
                    "POST",
                    f"/api/v1/intake/conversations/{conversation['id']}/save-draft",
                    {
                        "expected_revision": conversation["revision"],
                        "acknowledged": True,
                    },
                )

                st.session_state["saved_donation"] = result["donation"]

                conversation["donation_id"] = result["donation"]["id"]
                conversation["revision"] = result["conversation_revision"]
                st.session_state["conversation"] = conversation

                st.session_state["notice"] = (
                    "Draft saved. Review the record below before confirming."
                )
                navigate("Review & confirm")

            except RelayAPIError as error:
                show_error(error)


def review_page():
    st.title("Review and confirm")
    st.write(
        "Saving creates a draft. Confirmation records your explicit "
        "acknowledgement of the reviewed version."
    )

    with st.expander("Open a saved donation by reference"):
        with st.form("load_donation"):
            reference = st.text_input("Donation reference")
            load = st.form_submit_button("Open donation")

        if load:
            try:
                donation_id = reference_value(reference)
                st.session_state["saved_donation"] = api_request(
                    "GET",
                    f"/api/v1/donations/{donation_id}",
                )
                st.rerun()
            except ValueError:
                st.error("Enter a valid donation reference.")
            except RelayAPIError as error:
                show_error(error)

    record = st.session_state["saved_donation"]

    if record is None:
        st.info("Save a reviewed proposal or open a donation by reference.")
        return

    st.caption("Donation reference")
    st.code(record["id"], language=None)

    st.caption(
        f"Status: {record['status'].replace('_', ' ').title()} "
        f"• Revision: {record['revision']}"
    )

    if st.button("Refresh donation"):
        try:
            st.session_state["saved_donation"] = api_request(
                "GET",
                f"/api/v1/donations/{record['id']}",
            )
            st.rerun()
        except RelayAPIError as error:
            show_error(error)

    show_donation_details(record["donation"])

    if record["status"] == "confirmed":
        confirmation = record.get("confirmation") or {}

        st.success("Donation confirmed.")
        st.caption("Confirmed by")
        st.text(confirmation.get("confirmed_by") or "Not available")
        st.caption("Confirmation time")
        st.text(confirmation.get("confirmed_at") or "Not available")

        st.info(
            "Donor confirmation does not mean a recipient has accepted "
            "the food or that delivery has been scheduled."
        )

        show_recipient_matching(record)
        show_proposal_workflow(record)
        return

    if record["status"] != "ready_for_confirmation":
        st.warning(
            "This draft still needs information before it can be confirmed."
        )
        return

    with st.form(f"confirm_{record['id']}_{record['revision']}"):
        confirmed_by = st.text_input(
            "Your name, to record with this confirmation",
            max_chars=120,
        )
        acknowledged = st.checkbox(
            "I have reviewed this donation and confirm these details."
        )
        confirm = st.form_submit_button(
            "Confirm donation",
            type="primary",
        )

    if confirm:
        if len(confirmed_by.strip()) < 2:
            st.warning("Enter your name.")
        elif not acknowledged:
            st.warning("Select the confirmation checkbox after reviewing.")
        else:
            try:
                updated = api_request(
                    "POST",
                    f"/api/v1/donations/{record['id']}/confirm",
                    {
                        "expected_revision": record["revision"],
                        "confirmed_by": confirmed_by.strip(),
                        "acknowledged": True,
                    },
                )
                st.session_state["saved_donation"] = updated
                st.rerun()
            except RelayAPIError as error:
                show_error(error)


def policy_page():
    st.title("Ask about donation guidance")
    st.write(
        "Get an answer based on an organization's published information "
        "and inspect the supporting source summary."
    )

    with st.form("policy_question"):
        organization = st.selectbox(
            "Organization",
            list(SOURCE_OPTIONS),
        )
        question = st.text_area(
            "Your question",
            max_chars=1500,
            placeholder="What information is needed to register as a donor?",
        )
        ask = st.form_submit_button("Find an answer", type="primary")

    if ask:
        if not question.strip():
            st.warning("Enter a question.")
        else:
            st.session_state["policy_result"] = None

            try:
                with st.spinner("Finding source passages and checking citations…"):
                    st.session_state["policy_result"] = api_request(
                        "POST",
                        "/api/v1/knowledge/answer",
                        {
                            "query": question.strip(),
                            "top_k": 3,
                            "include_synthetic": False,
                            "source_key": SOURCE_OPTIONS[organization],
                        },
                    )
            except RelayAPIError as error:
                show_error(error)

    result = st.session_state["policy_result"]

    if not result:
        return

    st.divider()
    st.caption("Answered question")
    st.text(result["query"])

    if result["status"] == "insufficient_evidence":
        st.warning(result["answer"])
        return

    st.subheader("Answer")
    st.text(result["answer"])

    st.subheader("Supporting sources")
    st.caption(
        "Supporting quotes come from RELAY's curated summaries. "
        "Use the source link to read the organization's original page."
    )

    for source in result["sources"]:
        label = f"{source['reference']} {source['title']}"

        with st.expander(label, expanded=True):
            st.caption(f"Source version: {source['source_version']}")
            st.caption(f"Location in summary: {source['source_locator']}")

            seen_quotes = set()

            for claim in result["claims"]:
                for evidence in claim["evidence"]:
                    if evidence["citation_id"] == source["citation_id"]:
                        quote = evidence["quote"]

                        if quote not in seen_quotes:
                            st.text(quote)
                            seen_quotes.add(quote)

            parsed = urlparse(source["source_uri"])

            if parsed.scheme == "https" and parsed.netloc:
                st.link_button(
                    "Read the original source",
                    source["source_uri"],
                )


with st.sidebar:
    st.title("🍃 RELAY")
    st.caption("Surplus food rescue coordination")

    page = st.radio(
        "Workspace",
        PAGES,
        key="workspace_page",
    )

    st.divider()
    st.caption("Describe → Review → Save → Confirm")

    if st.button("Check backend connection"):
        try:
            api_request("GET", "/api/v1/health")
            st.success("Backend connected")
        except RelayAPIError as error:
            show_error(error)


if "notice" in st.session_state:
    st.success(st.session_state.pop("notice"))

if page == "Donate food":
    donation_page()
elif page == "Review & confirm":
    review_page()
else:
    policy_page()