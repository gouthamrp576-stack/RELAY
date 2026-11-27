"""Create or refresh explicitly fictional recipient profiles."""

import argparse
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_engine
from backend.app.models import RecipientProfileRecord
from backend.app.schemas.recipient import RecipientSnapshot


def build_profiles(now):
    common = {
        "address": "Synthetic recipient address, Ottawa",
        "knowledge_source_key": None,
        "accepted_food_categories": ["prepared_meals"],
        "accepted_storage_conditions": ["chilled"],
        "required_dietary_tags": ["vegetarian"],
        "excluded_allergens": [],
        "available_capacity_meals": 50,
        "capacity_checked_at": now,
        "capacity_valid_until": now + timedelta(hours=24),
        "capacity_source": (
            "Fictional demonstration snapshot created by RELAY. "
            "Not a real organization's capacity or acceptance."
        ),
        "is_active": True,
        "is_synthetic": True,
    }

    scenarios = [
        {
            "profile_key": "synthetic-alpha",
            "name": "Synthetic Alpha",
        },
        {
            "profile_key": "synthetic-beta",
            "name": "Synthetic Beta",
            "available_capacity_meals": 20,
        },
        {
            "profile_key": "synthetic-gamma",
            "name": "Synthetic Gamma",
            "excluded_allergens": ["milk"],
        },
        {
            "profile_key": "synthetic-delta",
            "name": "Synthetic Delta",
            "capacity_checked_at": now - timedelta(hours=4),
            "capacity_valid_until": now - timedelta(hours=1),
        },
    ]

    return [
        {**common, **scenario}
        for scenario in scenarios
    ]


def main():
    parser = argparse.ArgumentParser(
        description="Prepare fictional recipient profiles."
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Save or refresh the four fictional profiles.",
    )
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    profiles = build_profiles(now)

    # Validate every profile before any database write.
    for values in profiles:
        RecipientSnapshot.model_validate(
            {
                **values,
                "id": uuid4(),
                "revision": 1,
            }
        )

    print("Profiles: 4")
    print("All profiles are fictional.")
    print("Current capacity snapshots expire:", now + timedelta(hours=24))
    print("Delta deliberately has expired capacity.")

    if not args.write:
        print("Preview only. No database changes.")
        print("Run with --write to save these demonstration profiles.")
        return

    outcomes = []

    with Session(get_engine()) as session:
        with session.begin():
            database_name = session.connection().exec_driver_sql(
                "SELECT current_database()"
            ).scalar_one()

            if database_name != "relay":
                raise RuntimeError(
                    "This demonstration script requires database 'relay'. "
                    "Set RELAY_DB_NAME to relay before running it."
                )

            for values in profiles:
                statement = (
                    select(RecipientProfileRecord)
                    .where(
                        RecipientProfileRecord.profile_key
                        == values["profile_key"]
                    )
                    .with_for_update()
                )

                record = session.scalars(statement).one_or_none()

                if record is None:
                    record = RecipientProfileRecord(
                        **values,
                        revision=1,
                    )
                    session.add(record)
                    action = "created"
                else:
                    if not record.is_synthetic:
                        raise RuntimeError(
                            "Refusing to overwrite a non-synthetic profile."
                        )

                    for field, value in values.items():
                        setattr(record, field, value)

                    record.revision += 1
                    action = "refreshed"

                session.flush()

                outcomes.append(
                    (
                        record.profile_key,
                        action,
                        record.revision,
                        str(record.id),
                    )
                )

    print("Database:", database_name)

    for profile_key, action, revision, profile_id in outcomes:
        print(
            f"{profile_key}: {action}; "
            f"revision={revision}; id={profile_id}"
        )

    print("No donation, allocation, or delivery was created.")


if __name__ == "__main__":
    main()