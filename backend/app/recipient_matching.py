"""Deterministic recipient checks for prepared-meal donations."""

from datetime import datetime, timezone

from backend.app.schemas.donation import DonationDraft
from backend.app.schemas.recipient import (
    MatchReason,
    RecipientMatchResult,
    RecipientSnapshot,
)


# These are application labels, not a complete regulatory allergen taxonomy.
# Unrecognized labels require verification instead of being treated as safe.
KNOWN_ALLERGEN_LABELS = {
    "milk",
    "wheat",
    "eggs",
    "peanuts",
    "tree_nuts",
    "soy",
    "sesame",
    "fish",
    "shellfish",
    "mustard",
    "sulphites",
}


class DonationMatchingError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def normalize_labels(values):
    return {
        "_".join(value.casefold().split())
        for value in values
    }


def validate_matching_donation(donation, as_of):
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("Matching time must include a timezone.")

    missing = donation.missing_required_fields()

    if missing:
        raise DonationMatchingError(
            "donation_incomplete",
            "Complete the donation before matching: "
            + ", ".join(missing),
        )

    if donation.food_category != "prepared_meals" or donation.unit != "meals":
        raise DonationMatchingError(
            "unsupported_donation_type",
            "This matching workflow currently supports prepared meals "
            "measured in meals.",
        )

    if donation.pickup_deadline <= as_of:
        raise DonationMatchingError(
            "donation_expired",
            "The pickup deadline has passed.",
        )


def evaluate_recipient(
    donation: DonationDraft,
    recipient: RecipientSnapshot,
    *,
    as_of: datetime | None = None,
) -> RecipientMatchResult:
    """Evaluate requirements only; this function does not allocate food.

    The API integration must separately verify that the persisted donation's
    current revision has been explicitly confirmed.
    """

    now = as_of if as_of is not None else datetime.now(timezone.utc)
    validate_matching_donation(donation, now)

    result = RecipientMatchResult(
        recipient_id=recipient.id,
        profile_key=recipient.profile_key,
        recipient_name=recipient.name,
        recipient_revision=recipient.revision,
        is_synthetic=recipient.is_synthetic,
        evaluated_at=now,
        status="needs_verification",
        available_capacity_meals=recipient.available_capacity_meals,
        capacity_valid_until=recipient.capacity_valid_until,
    )

    def exclude(code, message):
        result.exclusions.append(
            MatchReason(code=code, message=message)
        )

    def verify(code, message):
        result.verification_needed.append(
            MatchReason(code=code, message=message)
        )

    if not recipient.is_active:
        exclude("recipient_inactive", "The recipient profile is inactive.")
        result.status = "excluded"
        return result

    if not recipient.address:
        verify(
            "address_unknown",
            "The recipient address has not been recorded.",
        )

    categories = recipient.accepted_food_categories

    if categories is None:
        verify(
            "food_categories_unknown",
            "Accepted food categories have not been recorded.",
        )
    elif donation.food_category not in categories:
        exclude(
            "food_category_not_accepted",
            "The donation's food category is not accepted by this profile.",
        )
    else:
        result.passed_checks.append("Food category is accepted.")

    storage_conditions = recipient.accepted_storage_conditions

    if storage_conditions is None:
        verify(
            "storage_requirements_unknown",
            "Accepted storage conditions have not been recorded.",
        )
    elif donation.storage_condition not in storage_conditions:
        exclude(
            "storage_condition_not_accepted",
            "The declared storage condition is not accepted by this profile.",
        )
    else:
        result.passed_checks.append(
            "Declared storage condition matches the recipient profile."
        )

    required_tags = recipient.required_dietary_tags

    if required_tags is None:
        verify(
            "dietary_requirements_unknown",
            "Recipient dietary requirements have not been recorded.",
        )
    else:
        required = normalize_labels(required_tags)
        declared = normalize_labels(donation.dietary_tags)
        missing_tags = required - declared

        if missing_tags:
            verify(
                "dietary_requirement_not_established",
                "The donation does not explicitly declare these required "
                "dietary tags: " + ", ".join(sorted(missing_tags)),
            )
        else:
            result.passed_checks.append(
                "Declared dietary tags satisfy the recorded requirements."
            )

    donor_allergens = normalize_labels(donation.allergens or [])
    excluded_allergens = recipient.excluded_allergens

    unknown_donor_labels = donor_allergens - KNOWN_ALLERGEN_LABELS

    if unknown_donor_labels:
        verify(
            "unrecognized_donor_allergen",
            "Clarify these donor allergen labels: "
            + ", ".join(sorted(unknown_donor_labels)),
        )

    if excluded_allergens is None:
        verify(
            "allergen_exclusions_unknown",
            "Recipient allergen exclusions have not been recorded.",
        )
    else:
        excluded = normalize_labels(excluded_allergens)
        unknown_recipient_labels = excluded - KNOWN_ALLERGEN_LABELS
        conflicts = donor_allergens & excluded

        if unknown_recipient_labels:
            verify(
                "unrecognized_recipient_allergen",
                "Clarify these recipient allergen labels: "
                + ", ".join(sorted(unknown_recipient_labels)),
            )

        if conflicts:
            exclude(
                "declared_allergen_conflict",
                "Declared allergens conflict with recipient exclusions: "
                + ", ".join(sorted(conflicts)),
            )
        elif not unknown_donor_labels and not unknown_recipient_labels:
            result.passed_checks.append(
                "No conflict among the recognized, declared allergen labels."
            )

    capacity = recipient.available_capacity_meals

    if capacity is None:
        verify(
            "capacity_unknown",
            "Available meal capacity has not been recorded.",
        )
    else:
        current = (
            recipient.capacity_checked_at <= now
            < recipient.capacity_valid_until
        )
        result.capacity_snapshot_is_current = current

        if not current:
            verify(
                "capacity_snapshot_not_current",
                "Capacity is expired or its check time is in the future.",
            )
        else:
            if not recipient.capacity_source:
                verify(
                    "capacity_source_unknown",
                    "The origin of the capacity information is missing.",
                )

            if recipient.capacity_valid_until < donation.pickup_deadline:
                verify(
                    "capacity_expires_before_pickup_deadline",
                    "Capacity information expires before the donation's "
                    "pickup deadline. Refresh it or verify a collection plan.",
                )

            required_meals = int(donation.quantity)

            if capacity < required_meals:
                exclude(
                    "insufficient_recorded_capacity",
                    f"The current snapshot records capacity for {capacity} "
                    f"meals; the donation contains {required_meals}.",
                )
            else:
                result.passed_checks.append(
                    "Recorded meal capacity covers the donation quantity."
                )

    if result.exclusions:
        result.status = "excluded"
    elif result.verification_needed:
        result.status = "needs_verification"
    else:
        result.status = "eligible_for_review"

    return result