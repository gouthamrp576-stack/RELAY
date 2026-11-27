"""Checks for recipient matching decisions.

These tests use fictional data and a fixed evaluation time.
They do not call OpenAI or change the database.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from backend.app.recipient_matching import (
    DonationMatchingError,
    evaluate_recipient,
)
from backend.app.schemas.donation import DonationDraft
from backend.app.schemas.recipient import RecipientSnapshot


NOW = datetime(2026, 11, 19, 15, 0, tzinfo=timezone.utc)


def make_donation(**changes):
    values = {
        "donor_name": "Matching Test Kitchen",
        "description": "Donation of 35 vegetarian meals.",
        "food_category": "prepared_meals",
        "quantity": 35,
        "unit": "meals",
        "allergens": ["milk", "wheat"],
        "dietary_tags": ["vegetarian"],
        "storage_condition": "chilled",
        "pickup_location": "Synthetic pickup location",
        "prepared_at": NOW - timedelta(hours=1),
        "pickup_available_from": NOW + timedelta(hours=1),
        "pickup_deadline": NOW + timedelta(hours=3),
    }
    values.update(changes)
    return DonationDraft.model_validate(values)


def make_recipient(**changes):
    values = {
        "id": uuid4(),
        "profile_key": "synthetic-test-recipient",
        "name": "Synthetic Test Recipient",
        "address": "Synthetic recipient address",
        "accepted_food_categories": ["prepared_meals"],
        "accepted_storage_conditions": ["chilled"],
        "required_dietary_tags": ["vegetarian"],
        "excluded_allergens": [],
        "available_capacity_meals": 50,
        "capacity_checked_at": NOW - timedelta(minutes=10),
        "capacity_valid_until": NOW + timedelta(hours=4),
        "capacity_source": "Fictional capacity for automated testing.",
        "is_active": True,
        "is_synthetic": True,
        "revision": 1,
    }
    values.update(changes)
    return RecipientSnapshot.model_validate(values)


def reason_codes(reasons):
    return {reason.code for reason in reasons}


def evaluate(recipient, donation=None):
    return evaluate_recipient(
        donation if donation is not None else make_donation(),
        recipient,
        as_of=NOW,
    )

def test_matching_requirements_allow_review():
    result = evaluate(make_recipient())

    assert result.status == "eligible_for_review"
    assert result.exclusions == []
    assert result.verification_needed == []
    assert result.capacity_snapshot_is_current is True


def test_exact_capacity_is_sufficient():
    result = evaluate(make_recipient(available_capacity_meals=35))

    assert result.status == "eligible_for_review"


def test_current_insufficient_capacity_excludes_recipient():
    result = evaluate(make_recipient(available_capacity_meals=34))

    assert result.status == "excluded"
    assert "insufficient_recorded_capacity" in reason_codes(
        result.exclusions
    )


def test_declared_allergen_conflict_excludes_recipient():
    result = evaluate(make_recipient(excluded_allergens=["milk"]))

    assert result.status == "excluded"
    assert "declared_allergen_conflict" in reason_codes(result.exclusions)


def test_unknown_donor_allergens_block_matching():
    donation = make_donation(allergens=None)

    with pytest.raises(DonationMatchingError) as error:
        evaluate(make_recipient(), donation)

    assert error.value.code == "donation_incomplete"


@pytest.mark.parametrize(
    ("changes", "expected_code"),
    [
        ({"address": None}, "address_unknown"),
        (
            {"accepted_food_categories": None},
            "food_categories_unknown",
        ),
        (
            {"accepted_storage_conditions": None},
            "storage_requirements_unknown",
        ),
        (
            {"required_dietary_tags": None},
            "dietary_requirements_unknown",
        ),
        (
            {"excluded_allergens": None},
            "allergen_exclusions_unknown",
        ),
        ({"capacity_source": None}, "capacity_source_unknown"),
    ],
)
def test_unknown_recipient_information_requires_verification(
    changes, expected_code
):
    result = evaluate(make_recipient(**changes))

    assert result.status == "needs_verification"
    assert expected_code in reason_codes(result.verification_needed)


def test_expired_low_capacity_is_not_treated_as_current_rejection():
    result = evaluate(
        make_recipient(
            available_capacity_meals=10,
            capacity_checked_at=NOW - timedelta(hours=2),
            capacity_valid_until=NOW - timedelta(hours=1),
        )
    )

    assert result.status == "needs_verification"
    assert result.capacity_snapshot_is_current is False
    assert "capacity_snapshot_not_current" in reason_codes(
        result.verification_needed
    )
    assert "insufficient_recorded_capacity" not in reason_codes(
        result.exclusions
    )


def test_capacity_expiring_before_pickup_deadline_needs_verification():
    result = evaluate(
        make_recipient(
            capacity_valid_until=NOW + timedelta(hours=2),
        )
    )

    assert result.status == "needs_verification"
    assert "capacity_expires_before_pickup_deadline" in reason_codes(
        result.verification_needed
    )


def test_missing_required_dietary_tag_needs_verification():
    result = evaluate(
        make_recipient(required_dietary_tags=["vegan"]),
    )

    assert result.status == "needs_verification"
    assert "dietary_requirement_not_established" in reason_codes(
        result.verification_needed
    )


def test_unrecognized_allergen_label_needs_verification():
    donation = make_donation(allergens=["unrecognized_test_allergen"])
    result = evaluate(make_recipient(), donation)

    assert result.status == "needs_verification"
    assert "unrecognized_donor_allergen" in reason_codes(
        result.verification_needed
    )


def test_inactive_recipient_is_excluded():
    result = evaluate(make_recipient(is_active=False))

    assert result.status == "excluded"
    assert "recipient_inactive" in reason_codes(result.exclusions)


def test_donation_at_pickup_deadline_is_rejected():
    donation = make_donation(
        prepared_at=NOW - timedelta(hours=3),
        pickup_available_from=NOW - timedelta(hours=2),
        pickup_deadline=NOW,
    )

    with pytest.raises(DonationMatchingError) as error:
        evaluate(make_recipient(), donation)

    assert error.value.code == "donation_expired"