"""Canonical representation models for GTM interactions.

A CanonicalInteraction is the single source of truth for one customer
interaction, regardless of source (Gong call, HubSpot note, Slack thread).
Chunking for embeddings is NOT part of this model — it happens at index time.
"""

from datetime import datetime, timezone
from enum import Enum
from hashlib import sha256
from typing import Optional

from pydantic import BaseModel, Field


class Source(str, Enum):
    GONG = "gong"
    HUBSPOT_NOTE = "hubspot_note"
    SLACK = "slack"


class InteractionType(str, Enum):
    CALL = "call"
    NOTE = "note"
    MESSAGE_THREAD = "message_thread"


class Account(BaseModel):
    """The HubSpot account (company/deal) an interaction belongs to."""

    company_id: str
    company_name: str
    deal_id: Optional[str] = None
    deal_name: Optional[str] = None


class CanonicalInteraction(BaseModel):
    """One customer interaction in canonical form.

    interaction_id is deterministic ("{source}:{original_id}") so re-running
    the transformation over the same raw data is idempotent.
    """

    interaction_id: str
    source: Source
    type: InteractionType
    account: Optional[Account]  # None => landed in `unmapped`
    occurred_at: datetime
    title: str
    participants: list[str] = Field(default_factory=list)
    content_text: str  # clean, Markdown-ish text; embedding input
    content_hash: str  # sha256 of content_text; skip re-embedding if unchanged
    metadata: dict = Field(default_factory=dict)  # source-specific extras
    source_url: Optional[str] = None
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @staticmethod
    def hash_content(content_text: str) -> str:
        return sha256(content_text.encode("utf-8")).hexdigest()


class UnmappedInteraction(BaseModel):
    """An interaction whose account could not be resolved. Never inferred."""

    interaction_id: str
    source: Source
    reason: str
    raw_ref: str  # where to look (channel_id, note id, ...)


class TransformResult(BaseModel):
    """The full output payload of a transformation run."""

    interactions: list[CanonicalInteraction]
    unmapped: list[UnmappedInteraction]
