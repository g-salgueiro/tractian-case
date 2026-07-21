"""Transform HubSpot notes (CRM API v3 shape) into CanonicalInteractions.

`hs_note_body` may contain HTML from HubSpot's rich-text editor; we strip it
to clean text. `hs_timestamp` is the timeline anchor (not `createdAt`).
In production the deal association comes from the Associations API; our dump
carries it pre-resolved as `deal_id`.
"""

import re
from html import unescape
from typing import Any

from .models import (
    Account,
    CanonicalInteraction,
    InteractionType,
    Source,
)

# In production this lookup hits the HubSpot Companies API. Here the two
# accounts in the sample data are all we need.
_DEAL_TO_ACCOUNT = {
    "hs_deal_5001": Account(
        company_id="hs_company_101",
        company_name="Metalúrgica AB",
        deal_id="hs_deal_5001",
        deal_name="Metalúrgica AB - Sensores TRACTIAN",
    ),
    "hs_deal_5002": Account(
        company_id="hs_company_102",
        company_name="Compressores CD",
        deal_id="hs_deal_5002",
        deal_name="Compressores CD - Expansão",
    ),
}


def _html_to_text(html: str) -> str:
    """Convert note HTML to readable plain text, preserving list/paragraph breaks."""
    text = re.sub(r"<(br|/p|/li|/ul|/ol)\s*/?>", "\n", html)
    text = re.sub(r"<li[^>]*>", "- ", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = unescape(text).replace("\xa0", " ")
    lines = (line.strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def transform_hubspot_note(note: dict[str, Any]) -> CanonicalInteraction:
    """Convert one HubSpot note object (API v3 shape with resolved deal_id)."""
    props = note.get("properties", {})
    content_text = _html_to_text(props.get("hs_note_body", ""))

    return CanonicalInteraction(
        interaction_id=f"hubspot_note:{note['id']}",
        source=Source.HUBSPOT_NOTE,
        type=InteractionType.NOTE,
        account=_DEAL_TO_ACCOUNT.get(note.get("deal_id")),
        occurred_at=props["hs_timestamp"],
        title=f"HubSpot note {note['id']}",
        participants=[],
        content_text=content_text,
        content_hash=CanonicalInteraction.hash_content(content_text),
        metadata={
            "hubspot_owner_id": props.get("hubspot_owner_id"),
            "archived": note.get("archived", False),
        },
        source_url=None,
    )
