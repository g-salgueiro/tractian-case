"""Transform Slack threads into CanonicalInteractions.

The Slack interaction unit is the THREAD, not the individual message —
conversations.history returns only parents, conversations.replies returns
the full thread, exactly like the real API. Channel -> Account resolution
goes through account_map.json (in production: a RevOps-curated table).
Channels not in the map are never guessed: they land in `unmapped`.
"""

import re
from datetime import datetime, timezone
from html import unescape
from typing import Any, Optional

from .models import (
    Account,
    CanonicalInteraction,
    InteractionType,
    Source,
    UnmappedInteraction,
)

_MENTION_RE = re.compile(r"<@([A-Z0-9]+)>")
_LINK_RE = re.compile(r"<(https?://[^>|]+)(?:\|([^>]+))?>")
_SPECIAL_RE = re.compile(r"<![a-z_]+(?:\^[A-Z0-9]+)?>")


def _clean_mrkdwn(text: str, users: dict[str, dict]) -> str:
    """Convert Slack mrkdwn to readable text: <@U> -> @Name, <url|label> -> label (url)."""
    def mention_name(match: re.Match) -> str:
        user = users.get(match.group(1))
        return f"@{user['name']}" if user else f"@{match.group(1)}"

    def link_text(match: re.Match) -> str:
        url, label = match.group(1), match.group(2)
        return f"{label} ({url})" if label else url

    text = _MENTION_RE.sub(mention_name, text)
    text = _LINK_RE.sub(link_text, text)
    text = _SPECIAL_RE.sub("", text)
    return unescape(text).strip()


def _ts_to_iso(ts: str) -> datetime:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc)


def transform_slack_threads(
    history: dict[str, Any],
    replies: dict[str, Any],
    account_map: dict[str, dict],
    users: dict[str, dict],
) -> tuple[list[CanonicalInteraction], list[UnmappedInteraction]]:
    """Convert every thread found in history+replies. Returns (mapped, unmapped)."""
    interactions: list[CanonicalInteraction] = []
    unmapped: list[UnmappedInteraction] = []

    for channel_id, payload in history.items():
        mapping: Optional[dict] = account_map.get(channel_id)
        channel_name = (mapping or {}).get("channel_name", channel_id)

        for parent in payload.get("messages", []):
            thread_ts = parent.get("thread_ts", parent["ts"])
            thread = replies.get(channel_id, {}).get(thread_ts, [parent])

            lines = [
                f"[{users.get(m['user'], {}).get('name', m['user'])}]: "
                f"{_clean_mrkdwn(m.get('text', ''), users)}"
                for m in thread
            ]
            content_text = "\n".join(lines)
            interaction_id = f"slack:{channel_id}:{thread_ts}"

            account = Account(**{k: mapping[k] for k in ("company_id", "company_name", "deal_id", "deal_name")}) if mapping else None
            interaction = CanonicalInteraction(
                interaction_id=interaction_id,
                source=Source.SLACK,
                type=InteractionType.MESSAGE_THREAD,
                account=account,
                occurred_at=_ts_to_iso(thread_ts),
                title=f"Slack thread em #{channel_name}",
                participants=sorted({m["user"] for m in thread}),
                content_text=content_text,
                content_hash=CanonicalInteraction.hash_content(content_text),
                metadata={"channel_id": channel_id, "reply_count": len(thread) - 1},
                source_url=None,
            )
            interactions.append(interaction)

            if account is None:
                unmapped.append(
                    UnmappedInteraction(
                        interaction_id=interaction_id,
                        source=Source.SLACK,
                        reason=f"channel '{channel_id}' not present in account_map",
                        raw_ref=channel_id,
                    )
                )

    return interactions, unmapped
