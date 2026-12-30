"""Official Sunday send should not be blocked by a midweek review send."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from newsletter_send_state import already_sent_for_current_week, official_send_window_start


def _local(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute).astimezone()


def test_official_window_starts_sunday_9pm_for_monday_label() -> None:
    wednesday = _local(2026, 12, 30, 11, 30)
    start = official_send_window_start(wednesday)
    assert start == _local(2027, 1, 3, 21, 0)
    sunday_night = _local(2027, 1, 3, 21, 5)
    assert official_send_window_start(sunday_night) == _local(2027, 1, 3, 21, 0)
    monday_morning = _local(2027, 1, 4, 8, 0)
    assert official_send_window_start(monday_morning) == _local(2027, 1, 3, 21, 0)


def test_midweek_review_send_does_not_block_sunday() -> None:
    sent = {
        "week_label": "04 Jan 2027",
        "draft": False,
        "sent_at": datetime(2026, 12, 30, 16, 17, 57, tzinfo=timezone.utc).isoformat(),
    }
    with patch("newsletter_send_state.read_send_state", return_value=sent):
        assert already_sent_for_current_week(_local(2026, 12, 30, 11, 40)) is False
        assert already_sent_for_current_week(_local(2027, 1, 3, 21, 0)) is False
        assert already_sent_for_current_week(_local(2027, 1, 4, 8, 0)) is False


def test_sunday_send_blocks_monday_retry() -> None:
    sunday_send = _local(2027, 1, 3, 21, 6)
    sent = {
        "week_label": "04 Jan 2027",
        "draft": False,
        "sent_at": sunday_send.astimezone(timezone.utc).isoformat(),
    }
    with patch("newsletter_send_state.read_send_state", return_value=sent):
        assert already_sent_for_current_week(sunday_send + timedelta(minutes=10)) is True
        assert already_sent_for_current_week(_local(2027, 1, 4, 8, 0)) is True
        assert already_sent_for_current_week(_local(2027, 1, 6, 9, 0)) is False


if __name__ == "__main__":
    test_official_window_starts_sunday_9pm_for_monday_label()
    test_midweek_review_send_does_not_block_sunday()
    test_sunday_send_blocks_monday_retry()
    print("test_newsletter_send_state: ok")
