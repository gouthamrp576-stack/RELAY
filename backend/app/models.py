"""Database tables for RELAY."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4
from sqlalchemy import ForeignKey, Integer, UniqueConstraint
from sqlalchemy import Boolean, Text
from pgvector.sqlalchemy import VECTOR

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Numeric,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class DonationDraftRecord(Base):
    """A saved draft; saving does not confirm the donation."""
    revision: Mapped[int] = mapped_column(
    Integer,
    nullable=False,
    default=1,
    server_default=text("1"),
    )

    __tablename__ = "donation_drafts"

    __table_args__ = (
        CheckConstraint(
            "quantity > 0",
            name="ck_donation_drafts_positive_quantity",
        ),
        CheckConstraint(
            "unit NOT IN ('meals', 'boxes', 'packages') "
            "OR quantity = trunc(quantity)",
            name="ck_donation_drafts_whole_item_quantity",
        ),
        CheckConstraint(
            "pickup_deadline > pickup_available_from",
            name="ck_donation_drafts_pickup_window",
        ),
        CheckConstraint(
            "prepared_at <= pickup_available_from",
            name="ck_donation_drafts_preparation_time",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    donor_name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(2000))

    food_category: Mapped[str | None] = mapped_column(String(30))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    unit: Mapped[str | None] = mapped_column(String(20))

    allergens: Mapped[list[str] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )

    dietary_tags: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
    )

    storage_condition: Mapped[str | None] = mapped_column(String(20))
    pickup_location: Mapped[str | None] = mapped_column(String(250))

    prepared_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    pickup_available_from: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    pickup_deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
    
    
class DonationConfirmationRecord(Base):
    """Record the exact donation details approved in a confirmation."""

    __tablename__ = "donation_confirmations"

    __table_args__ = (
        UniqueConstraint(
            "donation_id",
            "donation_revision",
            name="uq_confirmation_donation_revision",
        ),
        CheckConstraint(
            "donation_revision > 0",
            name="ck_confirmation_positive_revision",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    donation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("donation_drafts.id", ondelete="RESTRICT"),
        nullable=False,
    )

    donation_revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    confirmed_by: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    snapshot: Mapped[dict] = mapped_column(
        JSONB(none_as_null=True),
        nullable=False,
    )
    
    
class IntakeConversationRecord(Base):
    """Store conversation history, its preview, and an optional saved draft."""

    __tablename__ = "intake_conversations"

    __table_args__ = (
        CheckConstraint(
            "revision >= 0",
            name="ck_intake_conversations_nonnegative_revision",
        ),
        UniqueConstraint(
            "donation_id",
            name="uq_intake_conversations_donation_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    donor_name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    history: Mapped[list[dict]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )

    latest_result: Mapped[dict | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )

    donation_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "donation_drafts.id",
            name="fk_intake_conversations_donation_id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class KnowledgeDocumentRecord(Base):
    """A versioned source document used for retrieval and citations."""

    __tablename__ = "knowledge_documents"

    __table_args__ = (
        UniqueConstraint(
            "source_key",
            "source_version",
            "embedding_model",
            name="uq_knowledge_documents_source_version_model",
        ),
        CheckConstraint(
            "length(content_sha256) = 64",
            name="ck_knowledge_documents_hash_length",
        ),
        CheckConstraint(
            "length(trim(content_text)) > 0",
            name="ck_knowledge_documents_nonempty_content",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    # Stable identifier, such as "synthetic-recipient-policy-001".
    source_key: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    title: Mapped[str] = mapped_column(
        String(300),
        nullable=False,
    )

    # Public source URL or a project-relative reference for local documents.
    source_uri: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    source_version: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    # SHA-256 fingerprint of the source text.
    content_sha256: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    content_text: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # Must be supplied explicitly during ingestion.
    is_synthetic: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )

    # Identifies the model used to embed this document's chunks.
    embedding_model: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    # Activate only after ingestion and validation finish.
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class KnowledgeChunkRecord(Base):
    """A source passage and its vector representation."""

    __tablename__ = "knowledge_chunks"

    __table_args__ = (
        UniqueConstraint(
            "document_id",
            "chunk_index",
            name="uq_knowledge_chunks_document_index",
        ),
        CheckConstraint(
            "chunk_index >= 0",
            name="ck_knowledge_chunks_nonnegative_index",
        ),
        CheckConstraint(
            "length(trim(content_text)) > 0",
            name="ck_knowledge_chunks_nonempty_content",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "knowledge_documents.id",
            name="fk_knowledge_chunks_document_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )

    # Position within the document: 0, 1, 2, and so on.
    chunk_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    content_text: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # For example: "Section 2 — Recipient requirements".
    # Leave unknown locations null rather than inventing them.
    source_locator: Mapped[str | None] = mapped_column(
        String(300),
        nullable=True,
    )

    embedding: Mapped[list[float]] = mapped_column(
        VECTOR(1536),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

class RecipientProfileRecord(Base):
    """Recipient requirements and a time-limited capacity snapshot."""

    __tablename__ = "recipient_profiles"

    __table_args__ = (
        UniqueConstraint(
            "profile_key",
            name="uq_recipient_profiles_profile_key",
        ),
        CheckConstraint(
            "revision >= 1",
            name="ck_recipient_profiles_positive_revision",
        ),
        CheckConstraint(
            "available_capacity_meals IS NULL "
            "OR available_capacity_meals >= 0",
            name="ck_recipient_profiles_nonnegative_capacity",
        ),
        CheckConstraint(
            "("
            "available_capacity_meals IS NULL "
            "AND capacity_checked_at IS NULL "
            "AND capacity_valid_until IS NULL"
            ") OR ("
            "available_capacity_meals IS NOT NULL "
            "AND capacity_checked_at IS NOT NULL "
            "AND capacity_valid_until IS NOT NULL "
            "AND capacity_valid_until > capacity_checked_at"
            ")",
            name="ck_recipient_profiles_capacity_snapshot",
        ),
        CheckConstraint(
            "accepted_food_categories IS NULL "
            "OR jsonb_typeof(accepted_food_categories) = 'array'",
            name="ck_recipient_profiles_food_categories_array",
        ),
        CheckConstraint(
            "accepted_storage_conditions IS NULL "
            "OR jsonb_typeof(accepted_storage_conditions) = 'array'",
            name="ck_recipient_profiles_storage_conditions_array",
        ),
        CheckConstraint(
            "required_dietary_tags IS NULL "
            "OR jsonb_typeof(required_dietary_tags) = 'array'",
            name="ck_recipient_profiles_dietary_tags_array",
        ),
        CheckConstraint(
            "excluded_allergens IS NULL "
            "OR jsonb_typeof(excluded_allergens) = 'array'",
            name="ck_recipient_profiles_allergens_array",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    profile_key: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    address: Mapped[str | None] = mapped_column(
        String(250),
        nullable=True,
    )

    # Optional link to the source identifier used by the RAG corpus.
    knowledge_source_key: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
    )

    # Null means these requirements have not been recorded.
    accepted_food_categories: Mapped[list[str] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )

    accepted_storage_conditions: Mapped[list[str] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )

    # [] means no dietary requirements were recorded explicitly.
    # Null means the requirements are unknown.
    required_dietary_tags: Mapped[list[str] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )

    # [] means no allergen exclusions were recorded explicitly.
    # Null means the exclusions are unknown.
    excluded_allergens: Mapped[list[str] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )

    # This is a snapshot, not a reservation or acceptance commitment.
    available_capacity_meals: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    capacity_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    capacity_valid_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Record the origin of the operational information.
    capacity_source: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    # Must be supplied explicitly when a profile is created.
    is_synthetic: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )

    revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    
    
class RecipientProposalRecord(Base):
    """A coordinator's proposal for one confirmed donation."""

    __tablename__ = "recipient_proposals"

    __table_args__ = (
        CheckConstraint(
            "revision >= 1",
            name="ck_recipient_proposals_positive_revision",
        ),
        CheckConstraint(
            "donation_revision >= 1 AND recipient_revision >= 1",
            name="ck_recipient_proposals_source_revisions",
        ),
        CheckConstraint(
            "status IN ('proposed', 'accepted', 'declined', 'cancelled')",
            name="ck_recipient_proposals_status",
        ),
        CheckConstraint(
            "jsonb_typeof(snapshot) = 'object'",
            name="ck_recipient_proposals_snapshot_object",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    # Reusing the same request ID must not create a second proposal.
    request_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        unique=True,
        nullable=False,
    )

    donation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("donation_drafts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    donation_revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    recipient_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("recipient_profiles.id", ondelete="RESTRICT"),
        nullable=False,
    )

    recipient_revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="proposed",
        server_default=text("'proposed'"),
    )

    revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )

    proposed_by: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    is_synthetic: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )

    # Preserve the donation, recipient and matching evidence at creation.
    snapshot: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class RecipientProposalEventRecord(Base):
    """History of proposal creation and recorded decisions."""

    __tablename__ = "recipient_proposal_events"

    __table_args__ = (
        UniqueConstraint(
            "proposal_id",
            "proposal_revision",
            name="uq_proposal_event_revision",
        ),
        CheckConstraint(
            "proposal_revision >= 1",
            name="ck_proposal_events_positive_revision",
        ),
        CheckConstraint(
            "event_type IN "
            "('proposed', 'accepted', 'declined', 'cancelled')",
            name="ck_proposal_events_type",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    proposal_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("recipient_proposals.id", ondelete="RESTRICT"),
        nullable=False,
    )

    proposal_revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    event_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    recorded_by: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    # The person whose decision the coordinator is recording.
    recipient_contact: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    # For example: phone conversation, email, or simulated decision.
    evidence: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    
# One donation can have only one proposed or accepted recipient at a time.
# Declined or cancelled proposals remain in its history.
from sqlalchemy import Index

Index(
    "uq_recipient_proposals_active_donation",
    RecipientProposalRecord.donation_id,
    unique=True,
    postgresql_where=text("status IN ('proposed', 'accepted')"),
)

class RescueTransportRecord(Base):
    """Coordinator-recorded transport for an accepted proposal."""

    __tablename__ = "rescue_transports"

    __table_args__ = (
        UniqueConstraint(
            "proposal_id",
            name="uq_rescue_transports_proposal",
        ),
        CheckConstraint(
            "revision >= 1",
            name="ck_rescue_transports_revision",
        ),
        CheckConstraint(
            "status IN ('scheduled', 'collected', 'delivered', 'cancelled')",
            name="ck_rescue_transports_status",
        ),
        CheckConstraint(
            "jsonb_typeof(snapshot) = 'object'",
            name="ck_rescue_transports_snapshot",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    request_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        unique=True,
        nullable=False,
    )

    proposal_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("recipient_proposals.id", ondelete="RESTRICT"),
        nullable=False,
    )

    driver_name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    scheduled_pickup_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="scheduled",
        server_default=text("'scheduled'"),
    )

    revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )

    is_synthetic: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )

    snapshot: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class RescueTransportEventRecord(Base):
    """History of scheduling, collection, delivery, or cancellation."""

    __tablename__ = "rescue_transport_events"

    __table_args__ = (
        UniqueConstraint(
            "transport_id",
            "transport_revision",
            name="uq_rescue_transport_event_revision",
        ),
        CheckConstraint(
            "transport_revision >= 1",
            name="ck_rescue_transport_events_revision",
        ),
        CheckConstraint(
            "event_type IN "
            "('scheduled', 'collected', 'delivered', 'cancelled')",
            name="ck_rescue_transport_events_type",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    transport_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("rescue_transports.id", ondelete="RESTRICT"),
        nullable=False,
    )

    transport_revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    event_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    recorded_by: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    evidence: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )