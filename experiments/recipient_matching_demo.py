"""Exercise recipient matching without API calls or database changes."""

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from backend.app.recipient_matching import evaluate_recipient
from backend.app.schemas.donation import DonationDraft
from backend.app.schemas.recipient import RecipientSnapshot


def main():
    now = datetime.now(timezone.utc).replace(microsecond=0)

    donation = DonationDraft(
        donor_name="Matching Demo Kitchen",
        description="Simulated donation of 35 vegetarian prepared meals.",
        food_category="prepared_meals",
        quantity=35,
        unit="meals",
        allergens=["milk", "wheat"],
        dietary_tags=["vegetarian"],
        storage_condition="chilled",
        pickup_location="Synthetic pickup location",
        prepared_at=now - timedelta(minutes=30),
        pickup_available_from=now + timedelta(hours=1),
        pickup_deadline=now + timedelta(hours=3),
    )

    base = {
        "address": "Synthetic recipient address",
        "accepted_food_categories": ["prepared_meals"],
        "accepted_storage_conditions": ["chilled"],
        "required_dietary_tags": ["vegetarian"],
        "excluded_allergens": [],
        "available_capacity_meals": 50,
        "capacity_checked_at": now,
        "capacity_valid_until": now + timedelta(hours=4),
        "capacity_source": (
            "Synthetic evaluation scenario; no real recipient commitment."
        ),
        "is_active": True,
        "is_synthetic": True,
        "revision": 1,
    }

    scenarios = [
        (
            "synthetic-alpha",
            "Synthetic Alpha — compatible recorded requirements",
            {},
        ),
        (
            "synthetic-beta",
            "Synthetic Beta — insufficient meal capacity",
            {"available_capacity_meals": 20},
        ),
        (
            "synthetic-gamma",
            "Synthetic Gamma — milk exclusion",
            {"excluded_allergens": ["milk"]},
        ),
        (
            "synthetic-delta",
            "Synthetic Delta — expired capacity",
            {
                "capacity_checked_at": now - timedelta(hours=4),
                "capacity_valid_until": now - timedelta(hours=1),
            },
        ),
    ]

    for profile_key, name, changes in scenarios:
        recipient = RecipientSnapshot(
            **{
                **base,
                **changes,
                "id": uuid4(),
                "profile_key": profile_key,
                "name": name,
            }
        )

        result = evaluate_recipient(
            donation,
            recipient,
            as_of=now,
        )

        print(json.dumps(result.model_dump(mode="json"), indent=2))
        print()

    print("Synthetic rule evaluation only.")
    print("No profiles, donations, reservations or allocations were saved.")


if __name__ == "__main__":
    main()