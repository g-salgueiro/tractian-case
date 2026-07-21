"""One test per edge case in the sample data. See RELATORIO.md edge-case table."""

import json
from pathlib import Path

import pytest

from src.main import run

DATA_DIR = Path(__file__).parent.parent / "sample_data"


@pytest.fixture()
def result(tmp_path):
    return run(DATA_DIR, tmp_path / "out.json")


def _by_id(result, interaction_id):
    return next(i for i in result.interactions if i.interaction_id == interaction_id)


def test_empty_transcript_call_does_not_break(result):
    """Call with transcript_json=null (not recorded) keeps metadata, empty content."""
    call = _by_id(result, "gong:gong_call_9003")
    assert call.content_text == ""
    assert call.account.company_id == "hs_company_101"
    assert call.metadata["has_recording"] is False


def test_hubspot_note_html_is_stripped(result):
    """Rich-text HTML (& entities, tags, lists) becomes clean plain text."""
    note = _by_id(result, "hubspot_note:hs_note_301")
    assert "<" not in note.content_text and "&mdash;" not in note.content_text
    assert "manutenção reativa —" in note.content_text
    note_with_list = _by_id(result, "hubspot_note:hs_note_303")
    assert "- Enviar certificados ISO" in note_with_list.content_text


def test_slack_mrkdwn_is_cleaned(result):
    """<@U> mentions become @Name and <url|label> becomes label (url)."""
    thread = _by_id(result, "slack:C0AB111:1783947600.000100")
    assert "@Beto Oliveira" in thread.content_text
    assert "pacote de compliance (https://tractian.com/security)" in thread.content_text
    assert "<@" not in thread.content_text and "<https://" not in thread.content_text


def test_unmapped_channel_goes_to_unmapped(result):
    """A channel absent from account_map is never guessed; it's flagged."""
    unmapped_ids = {u.interaction_id for u in result.unmapped}
    assert "slack:C0XX999:1784484000.000300" in unmapped_ids
    orphan = _by_id(result, "slack:C0XX999:1784484000.000300")
    assert orphan.account is None


def test_same_account_across_sources(result):
    """The contextual mapping goal: same company_id in Gong, HubSpot and Slack."""
    ids = {
        i.account.company_id
        for i in result.interactions
        if i.account and i.account.company_name == "Metalúrgica AB"
    }
    assert ids == {"hs_company_101"}
    sources = {
        i.source
        for i in result.interactions
        if i.account and i.account.company_id == "hs_company_101"
    }
    assert sources == {"gong", "hubspot_note", "slack"}


def test_idempotent_rerun(tmp_path):
    """Two runs over the same dump: identical ids, contents and hashes."""
    first = run(DATA_DIR, tmp_path / "a.json")
    second = run(DATA_DIR, tmp_path / "b.json")
    key = lambda i: (i.interaction_id, i.content_text, i.content_hash)
    assert sorted(map(key, first.interactions)) == sorted(map(key, second.interactions))
    # The persisted files differ only by ingested_at timestamps.
    a = json.loads((tmp_path / "a.json").read_text())
    b = json.loads((tmp_path / "b.json").read_text())
    strip = lambda d: [{k: v for k, v in i.items() if k != "ingested_at"} for i in d["interactions"]]
    assert strip(a) == strip(b)
