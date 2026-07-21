"""CLI: transform raw GTM dumps into canonical interactions.

Usage:
    python -m src.main [--data-dir sample_data] [--out output/canonical_interactions.json]

Re-running over the same input is idempotent: deterministic interaction_ids
and content hashes mean identical content produces identical output.
"""

import argparse
import json
from pathlib import Path

from .models import TransformResult
from .transform_gong import transform_gong_call
from .transform_hubspot import transform_hubspot_note
from .transform_slack import transform_slack_threads


def _load(data_dir: Path, name: str):
    return json.loads((data_dir / name).read_text(encoding="utf-8"))


def run(data_dir: Path, out_path: Path) -> TransformResult:
    gong_calls = _load(data_dir, "gong_calls.json")
    hubspot_notes = _load(data_dir, "hubspot_notes.json")
    slack_history = _load(data_dir, "slack_history.json")
    slack_replies = _load(data_dir, "slack_replies.json")
    account_map = _load(data_dir, "account_map.json")
    slack_users = _load(data_dir, "slack_users.json")

    interactions = [transform_gong_call(row) for row in gong_calls]
    interactions += [transform_hubspot_note(n) for n in hubspot_notes]
    slack_interactions, unmapped = transform_slack_threads(
        slack_history, slack_replies, account_map, slack_users
    )
    interactions += slack_interactions

    interactions.sort(key=lambda i: (i.occurred_at, i.interaction_id))
    result = TransformResult(interactions=interactions, unmapped=unmapped)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        result.model_dump_json(indent=2, exclude_none=True), encoding="utf-8"
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("sample_data"))
    parser.add_argument("--out", type=Path, default=Path("output/canonical_interactions.json"))
    args = parser.parse_args()

    result = run(args.data_dir, args.out)
    print(
        f"Transformed {len(result.interactions)} interactions "
        f"({len(result.unmapped)} unmapped) -> {args.out}"
    )


if __name__ == "__main__":
    main()
