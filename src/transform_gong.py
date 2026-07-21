"""Transform Gong call rows (GONG_CALL_SCHEMA) into CanonicalInteractions.

Gong's transcript format uses opaque speakerIds; human-readable names live
in the `parties` array. We join speakerId -> parties to render lines like
"[Ana Souza]: texto..." in `content_text`.
"""

from typing import Any, Optional

from .models import (
    Account,
    CanonicalInteraction,
    InteractionType,
    Source,
)


def _render_transcript(transcript_json: dict) -> str:
    """Flatten Gong's transcript blocks into clean speaker-labeled lines."""
    call_transcripts = transcript_json.get("callTranscripts") or []
    if not call_transcripts:
        return ""

    parties = {
        p["speakerId"]: p.get("name", f"Speaker {p['speakerId']}")
        for p in transcript_json.get("parties", [])
    }

    lines: list[str] = []
    for block in call_transcripts[0].get("transcript", []):
        speaker = parties.get(block.get("speakerId"), "Unknown")
        for sentence in block.get("sentences", []):
            text = sentence.get("text", "").strip()
            if text:
                lines.append(f"[{speaker}]: {text}")
    return "\n".join(lines)


def transform_gong_call(row: dict[str, Any]) -> CanonicalInteraction:
    """Convert one GONG_CALL_SCHEMA row. Handles null transcript/spotlight."""
    transcript_json: Optional[dict] = row.get("transcript_json")
    content_text = _render_transcript(transcript_json) if transcript_json else ""

    participants = []
    if transcript_json:
        participants = [
            p["emailAddress"]
            for p in transcript_json.get("parties", [])
            if p.get("emailAddress")
        ]

    metadata = {
        k: row.get(k)
        for k in (
            "spotlight_brief",
            "spotlight_key_points",
            "spotlight_next_steps",
            "spotlight_outcome",
        )
        if row.get(k)
    }
    metadata["has_recording"] = bool(row.get("has_recording"))

    return CanonicalInteraction(
        interaction_id=f"gong:{row['call_id']}",
        source=Source.GONG,
        type=InteractionType.CALL,
        account=Account(
            company_id=row["company_id"],
            company_name=row["company_name"],
            deal_id=row.get("deal_id"),
            deal_name=row.get("deal_name"),
        ),
        occurred_at=row["call_datetime"],
        title=row.get("title", ""),
        participants=sorted(participants),
        content_text=content_text,
        content_hash=CanonicalInteraction.hash_content(content_text),
        metadata=metadata,
        source_url=row.get("call_url"),
    )
