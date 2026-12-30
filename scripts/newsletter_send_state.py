"""Track executive newsletter send state for scheduled / catch-up runs."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = Path(__file__).resolve().parent
STATE_PATH = ROOT / "logs" / "newsletter-last-send.json"


def read_send_state() -> dict | None:
    if not STATE_PATH.is_file():
        return None
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write_send_state(*, week_label: str, to: str, draft: bool) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "week_label": week_label,
        "to": to,
        "draft": draft,
        "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    STATE_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def expected_week_label() -> str:
    """Week label for the newsletter that would be built now (heavy; prefer send-window check)."""
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    from send_weekly_newsletter_outlook import _build_executive_html, _week_label

    _, week_end = _build_executive_html(outlook_body=False)
    return _week_label(week_end)


def official_send_window_start(now: datetime | None = None) -> datetime:
    """Sunday 9:00 PM local time that opens the official send window.

    The newsletter week label is the upcoming Monday. A midweek review send
    happens before this window, so it must not block the Sunday-night send.
    """
    local_now = now.astimezone() if now is not None else datetime.now().astimezone()
    days_to_monday = (-local_now.weekday()) % 7
    monday = (local_now + timedelta(days=days_to_monday)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    sunday = monday - timedelta(days=1)
    return sunday.replace(hour=21, minute=0, second=0, microsecond=0)


def already_sent_for_current_week(now: datetime | None = None) -> bool:
    """True if the official Sunday-night / Monday send already went out.

    Uses ``sent_at`` so the scheduled / manual pre-check does not rebuild the
    full newsletter (and does not pull Streamlit warnings into PowerShell).
    Midweek review sends do not count as the official weekly send.
    """
    state = read_send_state()
    if not state or state.get("draft"):
        return False
    sent_at = state.get("sent_at")
    if sent_at:
        try:
            sent_dt = datetime.fromisoformat(str(sent_at).replace("Z", "+00:00"))
            if sent_dt.tzinfo is None:
                sent_dt = sent_dt.replace(tzinfo=timezone.utc)
            local_now = now.astimezone() if now is not None else datetime.now().astimezone()
            sent_local = sent_dt.astimezone(local_now.tzinfo)
            return sent_local >= official_send_window_start(local_now)
        except ValueError:
            pass
    # Legacy fallback when older state files lack sent_at.
    try:
        return str(state.get("week_label") or "") == expected_week_label()
    except Exception:
        return False
