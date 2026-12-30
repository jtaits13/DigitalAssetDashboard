"""Section banners must not inherit another section's stale snapshot."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "static_home" / "js" / "data-freshness.js"

MANIFEST = {
    "generated_at": "2026-12-30T14:49:14.917894+00:00",
    "export_completed_at": "2026-12-30T14:49:14.917894+00:00",
    "refresh_interval_hours": 6,
    "stale_threshold_hours": {"etp": 9, "crypto": 9, "rwa": 9, "news": 12, "regulatory": 24},
    "stale_sections": ["rwa"],
    "sections": {
        "news": "2026-12-30T14:44:56.937427+00:00",
        "regulatory": "2026-12-30T14:44:56.937427+00:00",
        "etp": "2026-12-30T14:44:52.514594+00:00",
        "rwa": "2026-12-08T23:56:04.774673+00:00",
        "crypto": "2026-12-30T14:45:39.562694+00:00",
    },
    "crypto_refreshed_at": "2026-12-30T14:45:39.562694+00:00",
    "etp_refreshed_at": "2026-12-30T14:44:52.514594+00:00",
}


def _eval_freshness(expression: str):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="msedge")
        except Exception as exc:  # pragma: no cover - environment without Edge
            pytest.skip(f"Microsoft Edge is required to evaluate dashboard JS: {exc}")
        page = browser.new_page()
        page.add_script_tag(path=str(SCRIPT))
        result = page.evaluate(expression)
        browser.close()
        return result


def test_home_banner_still_reports_stale_rwa() -> None:
    issues = _eval_freshness(
        "() => window.__DATA_FRESHNESS.collectStaleIssues(%s, {})" % json.dumps(MANIFEST)
    )
    assert any("RWA / on-chain" in issue for issue in issues)
    assert not any(issue.startswith("Crypto:") for issue in issues)


def test_crypto_page_banner_ignores_stale_rwa() -> None:
    issues = _eval_freshness(
        """() => {
          const banner = document.createElement('div');
          return window.__DATA_FRESHNESS.showPageStaleWarning(
            banner,
            %s,
            { crypto: %s }
          );
        }"""
        % (json.dumps(MANIFEST), json.dumps(MANIFEST["sections"]["crypto"]))
    )
    assert issues == []


def test_rwa_page_banner_still_reports_stale_rwa() -> None:
    issues = _eval_freshness(
        """() => {
          const banner = document.createElement('div');
          return window.__DATA_FRESHNESS.showPageStaleWarning(
            banner,
            %s,
            { rwa: %s, staleFlags: { rwa: true } }
          );
        }"""
        % (json.dumps(MANIFEST), json.dumps(MANIFEST["sections"]["rwa"]))
    )
    assert len(issues) == 1
    assert "RWA / on-chain" in issues[0]
