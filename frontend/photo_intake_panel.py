"""Show photo observations alongside conversational donation intake."""

from base64 import b64encode

import streamlit as st

from frontend.api_client import RelayAPIError, api_request


MAX_PHOTO_BYTES = 8 * 1024 * 1024


def show_photo_intake():
    with st.expander("Review a donation photo"):
        st.caption(
            "RELAY sends the photo and optional note to the AI service. "
            "Review its observations, then confirm relevant details in the chat."
        )

        with st.form("donation_photo_review"):
            photo = st.file_uploader(
                "Donation photo",
                type=["jpg", "jpeg", "png"],
                max_upload_size=8,
                help="JPEG or PNG, up to 8 MiB.",
            )
            note = st.text_area("Donor note (optional)", max_chars=2000)
            submitted = st.form_submit_button("Analyze photo")

        if not submitted:
            return

        if photo is None:
            st.warning("Choose a JPEG or PNG photo first.")
            return

        if photo.size > MAX_PHOTO_BYTES:
            st.warning("Choose a photo of 8 MiB or less.")
            return

        try:
            with st.spinner("Reviewing the photo…"):
                result = api_request(
                    "POST",
                    "/api/v1/intake/photo",
                    {
                        "photo_base64": b64encode(photo.getvalue()).decode("ascii"),
                        "donor_note": note.strip(),
                    },
                )
        except RelayAPIError as error:
            st.error(str(error))
            return

        sections = (
            ("Photo observations", "observations"),
            ("Limitations", "limitations"),
            ("Questions to answer", "follow_up_questions"),
        )
        for label, field in sections:
            if result[field]:
                st.caption(label)
                for item in result[field]:
                    st.text(f"• {item}")

        st.info(
            "Use the donation chat to provide confirmed details, "
            "including allergens, storage and pickup information."
        )