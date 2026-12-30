"""
Tokenized money market funds (MMF) from RWA.xyz asset lists.

Funds are drawn from the US Treasuries and Non-U.S. Government Debt pages and limited to a
curated allowlist (``MMF_FUND_SLUGS``). Networks and platforms are aggregated from per-token
``bridged_token_value_dollar`` on each fund.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from rwa_league.client import (
    APP_HOME,
    RwaGlobalKpi,
    RwaTreasuryDistributedNetworkRow,
    RwaTreasuryPlatformRow,
    _dollar_subfield,
    _extract_next_data,
    _fetch_government_bonds_props_payload,
    _fetch_treasuries_props_payload,
    _http_get_text,
    format_usd_compact,
)

logger = logging.getLogger(__name__)

# Copy shared with static_home/rwa-tokenized-mmf.html (deep page subtitle + KPI legend).
TMMF_INNER_PAGE_SUBTITLE_HTML = (
    "Tokenized money market fund (MMF) exposure aggregated from "
    "<strong>RWA.xyz</strong> US Treasuries and Non-U.S. Government Debt. "
    "Networks and platforms are built from each fund's on-chain token deployments; "
    "<strong>Distributed Value</strong> columns are current levels."
)

TMMF_KPI_LEGEND_TEXT = (
    "Distributed value uses a 30-day (30D) % change vs summed token values 30 days ago. "
    "Top network share is the largest network by distributed value; the 30D figure is the change in "
    "market-share percentage points (pp), not a percent of total. "
    "Fund universe: fixed curated TMMF population on RWA.xyz US Treasuries and Non-U.S. Government Debt; "
    "KPIs, charts, and league tables use the same fund set."
)

TMMF_KEY_OBS_DEK_HTML = TMMF_INNER_PAGE_SUBTITLE_HTML


def tmmf_methodology_panel_html() -> str:
    """Collapsible Data sources panel (matches static_home/js/page-methodology.js rwa-mmf)."""
    from rwa_league.client import APP_GOVERNMENT_BONDS, APP_TREASURIES

    treasuries = (
        f'<a href="{APP_TREASURIES}" target="_blank" rel="noopener noreferrer">US Treasuries</a>'
    )
    gov_bonds = (
        f'<a href="{APP_GOVERNMENT_BONDS}" target="_blank" rel="noopener noreferrer">'
        "Non-U.S. Government Debt</a>"
    )
    bullets = (
        "<li><strong>Source</strong> — a <strong>fixed curated</strong> set of tokenized "
        "<strong>money market funds</strong> on "
        '<a href="https://app.rwa.xyz/" target="_blank" rel="noopener noreferrer">RWA.xyz</a> '
        f"{treasuries} and {gov_bonds}.</li>"
        "<li><strong>KPI strip</strong> — <strong>Distributed value</strong> uses a "
        "<strong>30-day (30D)</strong> % vs summed token values 30 days ago; "
        "<strong>Top network share</strong> is the leading chain by distributed value, with "
        "<strong>30D</strong> shown as share-point (pp) change.</li>"
        "<li><strong>Networks / Platforms / charts</strong> — same curated population; "
        "aggregates each fund's token rows by chain and by asset manager.</li>"
    )
    return (
        '<details class="methodology-panel">'
        "<summary>Data sources &amp; definitions</summary>"
        f'<div class="methodology-panel__body"><ul>{bullets}</ul></div>'
        "</details>"
    )


# Curated TMMF universe on RWA.xyz (18 funds; population table sorted by total value).
MMF_FUND_SLUGS: tuple[str, ...] = (
    "blackrock-usd-institutional-digital-liquidity-fund",  # BlackRock USD Institutional Digital Liquidity Fund
    "benji",  # BENJI
    "ibenji",  # iBENJI
    "invesco-short-duration-us-government-securities-fund",  # Invesco Short Duration US Government Securities Fund
    "ondo-short-term-us-government-bond-fund",  # Ondo Short-Term US Government Bond Fund
    "ondo-u-s-dollar-yield",  # Ondo US Dollar Yield
    "wisdomtree-treasury-money-market-digital-fund",  # WisdomTree Treasury Money Market Digital Fund
    "janus-henderson-treasury-fund",  # Janus Henderson Anemoy / Treasury Fund (JTRSY)
    "circle-usyc",  # Circle USYC
    "spiko-us-t-bills-money-market-fund",  # Spiko US T-Bills Money Market Fund
    "chinaamc-usd-digital-money-market-fund-class-i-usd",  # ChinaAMC USD Digital MMF Class I
    "cms-asseto-secure-hodl-cms-usd-money-market-fund",  # CMS USD Money Market Fund
    "jpmorgan-onchain-liquidity-token-money-market-fund",  # JPMorgan OnChain Liquidity-Token Money Market Fund
    "my-onchain-net-yield-fund",  # My OnChain Net Yield Fund (JPMorganChase)
    "fidelity-international-usd-digital-liquidity-fund-sp-acc-class",  # Fidelity International USD Digital Liquidity Fund
    "cmbi-usd-money-market-fund-token",  # CMBI USD Money Market Fund Token
    "state-street-galaxy-onchain-liquidity-sweep-fund",  # State Street Galaxy Onchain Liquidity Sweep Fund
    "blackrock-daily-reinvestment-stablecoin-reserve-vehicle",  # BlackRock Daily Reinvestment Stablecoin Reserve Vehicle
)

MMF_FUND_SLUG_SET: frozenset[str] = frozenset(MMF_FUND_SLUGS)


def is_tokenized_mmf_asset(asset: dict[str, Any]) -> bool:
    """True when the asset is in the curated tokenized MMF allowlist."""
    if not isinstance(asset, dict):
        return False
    slug = str(asset.get("slug") or "").strip().lower()
    return bool(slug and slug in MMF_FUND_SLUG_SET)


def _asset_slug(asset: dict[str, Any]) -> str:
    return str(asset.get("slug") or asset.get("ticker") or "").strip()


def asset_distributed_value_usd(asset: dict[str, Any]) -> float:
    """Sum ``bridged_token_value_dollar.val`` across deployment rows."""
    total = 0.0
    for tok in asset.get("tokens") or []:
        if not isinstance(tok, dict):
            continue
        b = tok.get("bridged_token_value_dollar")
        if isinstance(b, dict):
            v = b.get("val")
            if isinstance(v, (int, float)):
                total += float(v)
    return total


def _token_val_30d(tok: dict[str, Any]) -> float:
    b = tok.get("bridged_token_value_dollar")
    if isinstance(b, dict):
        v = b.get("val_30d")
        if isinstance(v, (int, float)):
            return float(v)
    return 0.0


def _token_val_7d_ago(tok: dict[str, Any], val_now: float) -> float | None:
    b = tok.get("bridged_token_value_dollar")
    if not isinstance(b, dict):
        return None
    chg = b.get("chg_7d_pct")
    if not isinstance(chg, (int, float)) or val_now <= 0:
        return None
    denom = 1.0 + float(chg) / 100.0
    if denom <= 0:
        return None
    return val_now / denom


def _page_props(props: dict[str, Any]) -> dict[str, Any]:
    pp = props.get("pageProps")
    if isinstance(pp, dict):
        return pp
    return props


def _list_query_assets(props: dict[str, Any]) -> list[dict[str, Any]]:
    lqr = _page_props(props).get("listQueryResponse") or {}
    results = lqr.get("results") if isinstance(lqr, dict) else None
    if not isinstance(results, list):
        return []
    return [r for r in results if isinstance(r, dict)]


def _asset_has_30d_token_values(asset: dict[str, Any]) -> bool:
    """Listing pages now omit ``val_30d``; detail pages still carry the 30D level."""
    tokens = asset.get("tokens") or []
    if not isinstance(tokens, list) or not tokens:
        return False
    for tok in tokens:
        if not isinstance(tok, dict):
            continue
        bridged = tok.get("bridged_token_value_dollar")
        if isinstance(bridged, dict) and isinstance(bridged.get("val_30d"), (int, float)):
            return True
    return False


def _fetch_rwa_asset_by_slug(slug: str) -> dict[str, Any] | None:
    """Load one RWA.xyz asset page when the fund is missing from listing-page results."""
    wanted = str(slug or "").strip().lower()
    if not wanted:
        return None
    url = f"{APP_HOME.rstrip('/')}/assets/{wanted}"
    try:
        r = _http_get_text(url)
    except Exception as exc:
        logger.debug("RWA asset fetch %s: %s", wanted, exc)
        return None
    payload = _extract_next_data(r.text, page="/assets/[assetSlug]")
    if not payload:
        return None
    props = payload.get("props")
    if not isinstance(props, dict):
        return None
    asset = _page_props(props).get("asset")
    if not isinstance(asset, dict):
        return None
    got = str(asset.get("slug") or "").strip().lower()
    if got != wanted:
        return None
    return asset


def collect_tokenized_mmf_assets() -> tuple[list[dict[str, Any]], str | None]:
    """Merge unique MMF assets from Treasuries and Government Bonds RWA.xyz pages."""
    props_tr, err_tr = _fetch_treasuries_props_payload()
    if err_tr and not props_tr:
        return [], err_tr

    assets: list[dict[str, Any]] = []
    if props_tr:
        assets.extend(_list_query_assets(props_tr))

    props_gb, err_gb = _fetch_government_bonds_props_payload()
    if props_gb:
        assets.extend(_list_query_assets(props_gb))

    if not assets:
        parts = [e for e in (err_tr, err_gb) if e]
        return [], parts[0] if parts else "No asset list returned from RWA.xyz."

    by_slug: dict[str, dict[str, Any]] = {}
    for a in assets:
        slug = str(a.get("slug") or "").strip().lower()
        if not slug:
            continue
        if slug in MMF_FUND_SLUG_SET and slug not in by_slug:
            by_slug[slug] = a

    # Listing rows now ship current value only. Refresh from asset pages so 7D/30D
    # token fields stay available for KPI deltas and the weekly TMMF chart.
    need_detail = [
        slug
        for slug in MMF_FUND_SLUGS
        if slug not in by_slug or not _asset_has_30d_token_values(by_slug[slug])
    ]
    if need_detail:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(_fetch_rwa_asset_by_slug, slug): slug for slug in need_detail}
            for fut in as_completed(futs):
                slug = futs[fut]
                try:
                    asset = fut.result()
                except Exception as exc:
                    logger.debug("RWA MMF detail fetch %s: %s", slug, exc)
                    asset = None
                if asset is not None:
                    by_slug[slug] = asset

    mmfs = [by_slug[s] for s in MMF_FUND_SLUGS if s in by_slug]
    if not mmfs:
        return [], "No curated tokenized money market funds found on RWA.xyz."
    mmfs.sort(key=lambda x: -asset_distributed_value_usd(x))
    return mmfs, None


def _aggregate_network_rows(mmfs: list[dict[str, Any]]) -> list[RwaTreasuryDistributedNetworkRow]:
    """Per-network distributed value across MMF token deployments."""
    buckets: dict[str, dict[str, Any]] = {}
    fund_ids_per_net: dict[str, set[str]] = {}

    for asset in mmfs:
        fund_id = _asset_slug(asset)
        for tok in asset.get("tokens") or []:
            if not isinstance(tok, dict):
                continue
            net = tok.get("network") or {}
            if not isinstance(net, dict):
                continue
            slug = str(net.get("slug") or net.get("name") or "").strip()
            name = str(net.get("name") or slug or "—").strip()
            if not slug:
                continue
            b = tok.get("bridged_token_value_dollar") or {}
            val = _dollar_subfield(b, "val")
            if val <= 0:
                continue
            val30 = _dollar_subfield(b, "val_30d")
            v7_ago = _token_val_7d_ago(tok, val)

            if slug not in buckets:
                buckets[slug] = {
                    "network": name,
                    "network_href": f"/networks/{slug}",
                    "val": 0.0,
                    "val_30d": 0.0,
                    "val_7d_ago": 0.0,
                    "has_7d": False,
                }
                fund_ids_per_net[slug] = set()
            buckets[slug]["val"] += val
            buckets[slug]["val_30d"] += val30
            if v7_ago is not None:
                buckets[slug]["val_7d_ago"] += v7_ago
                buckets[slug]["has_7d"] = True
            fund_ids_per_net[slug].add(fund_id)

    total = sum(b["val"] for b in buckets.values())
    total_30 = sum(b["val_30d"] for b in buckets.values())

    rows: list[RwaTreasuryDistributedNetworkRow] = []
    for slug, b in sorted(buckets.items(), key=lambda kv: -kv[1]["val"]):
        val = b["val"]
        if val <= 0:
            continue
        v7: float | None = None
        if b["has_7d"] and b["val_7d_ago"] > 0:
            v7 = (val - b["val_7d_ago"]) / b["val_7d_ago"]
        ms = val / total if total > 0 else 0.0
        ms30_now = val / total if total > 0 else 0.0
        ms30_then = b["val_30d"] / total_30 if total_30 > 0 else 0.0
        ms30_delta = ms30_now - ms30_then if total_30 > 0 else None
        rows.append(
            RwaTreasuryDistributedNetworkRow(
                rank=len(rows) + 1,
                network=b["network"],
                network_href=b["network_href"],
                rwa_count=len(fund_ids_per_net.get(slug, set())),
                total_value_usd=val,
                value_change_7d_raw=v7,
                market_share_raw=ms,
                market_share_change_7d_raw=None,
                market_share_change_30d_raw=ms30_delta,
            )
        )
    return rows


def _manager_slug(tok: dict[str, Any]) -> str:
    am = tok.get("asset_manager") or {}
    if isinstance(am, dict):
        return str(am.get("slug") or "").strip()
    return ""


def _manager_name(tok: dict[str, Any], asset: dict[str, Any]) -> str:
    am = tok.get("asset_manager") or {}
    if isinstance(am, dict) and am.get("name"):
        return str(am["name"]).strip()
    return str(asset.get("issuer_name") or "—").strip() or "—"


def _aggregate_platform_rows(mmfs: list[dict[str, Any]]) -> list[RwaTreasuryPlatformRow]:
    """Per asset-manager (issuer) distributed value across MMF deployments."""
    buckets: dict[str, dict[str, Any]] = {}
    fund_ids_per_plat: dict[str, set[str]] = {}

    for asset in mmfs:
        fund_id = _asset_slug(asset)
        plat_key = ""
        plat_name = ""
        plat_href: str | None = None
        for tok in asset.get("tokens") or []:
            if not isinstance(tok, dict):
                continue
            slug = _manager_slug(tok)
            if slug:
                plat_key = slug
                plat_name = _manager_name(tok, asset)
                plat_href = f"/asset-managers/{slug}"
                break
        if not plat_key:
            plat_name = str(asset.get("issuer_name") or fund_id or "—").strip()
            plat_key = plat_name.lower().replace(" ", "-")[:48] or "unknown"

        if plat_key not in buckets:
            buckets[plat_key] = {
                "platform": plat_name,
                "platform_href": plat_href,
                "val": 0.0,
                "val_30d": 0.0,
                "val_7d_ago": 0.0,
                "has_7d": False,
            }
            fund_ids_per_plat[plat_key] = set()

        for tok in asset.get("tokens") or []:
            if not isinstance(tok, dict):
                continue
            b = tok.get("bridged_token_value_dollar") or {}
            val = _dollar_subfield(b, "val")
            if val <= 0:
                continue
            val30 = _dollar_subfield(b, "val_30d")
            v7_ago = _token_val_7d_ago(tok, val)
            buckets[plat_key]["val"] += val
            buckets[plat_key]["val_30d"] += val30
            if v7_ago is not None:
                buckets[plat_key]["val_7d_ago"] += v7_ago
                buckets[plat_key]["has_7d"] = True
        fund_ids_per_plat[plat_key].add(fund_id)

    total = sum(b["val"] for b in buckets.values())
    total_30 = sum(b["val_30d"] for b in buckets.values())

    rows: list[RwaTreasuryPlatformRow] = []
    for key, b in sorted(buckets.items(), key=lambda kv: -kv[1]["val"]):
        val = b["val"]
        if val <= 0:
            continue
        v7: float | None = None
        if b["has_7d"] and b["val_7d_ago"] > 0:
            v7 = (val - b["val_7d_ago"]) / b["val_7d_ago"]
        ms = val / total if total > 0 else 0.0
        ms30_now = val / total if total > 0 else 0.0
        ms30_then = b["val_30d"] / total_30 if total_30 > 0 else 0.0
        ms30_delta = ms30_now - ms30_then if total_30 > 0 else None
        rows.append(
            RwaTreasuryPlatformRow(
                rank=len(rows) + 1,
                platform=b["platform"],
                platform_href=b.get("platform_href"),
                rwa_count=len(fund_ids_per_plat.get(key, set())),
                total_value_usd=val,
                value_change_7d_raw=v7,
                market_share_raw=ms,
                market_share_change_30d_raw=ms30_delta,
            )
        )
    return rows


def _total_value_30d_ago(mmfs: list[dict[str, Any]]) -> float:
    total = 0.0
    for asset in mmfs:
        for tok in asset.get("tokens") or []:
            if isinstance(tok, dict):
                total += _token_val_30d(tok)
    return total


def _top_network_share_kpi(
    net_rows: list[RwaTreasuryDistributedNetworkRow],
) -> RwaGlobalKpi | None:
    """Largest network by distributed value; 30D delta is share-point change (pp), not % of total."""
    if not net_rows:
        return None
    top = net_rows[0]
    ms = float(top.market_share_raw)
    name = str(top.network or "—").strip() or "—"
    val_disp = f"{ms * 100:.1f}% · {name}"
    return RwaGlobalKpi("Top network share", val_disp, top.market_share_change_30d_raw)


def build_mmf_kpis(
    mmfs: list[dict[str, Any]],
    net_rows: list[RwaTreasuryDistributedNetworkRow] | None = None,
) -> list[RwaGlobalKpi]:
    total = sum(asset_distributed_value_usd(a) for a in mmfs)
    total_30 = _total_value_30d_ago(mmfs)
    delta_30: float | None = None
    if total_30 > 0:
        delta_30 = (total - total_30) / total_30

    networks = {slug for a in mmfs for tok in (a.get("tokens") or []) if isinstance(tok, dict) for slug in [str((tok.get("network") or {}).get("slug") or "")] if slug}
    if net_rows is None:
        net_rows = _aggregate_network_rows(mmfs)

    kpis: list[RwaGlobalKpi] = [
        RwaGlobalKpi("Distributed value", format_usd_compact(total), delta_30),
    ]
    top_share = _top_network_share_kpi(net_rows)
    if top_share:
        kpis.append(top_share)
    kpis.extend(
        [
            RwaGlobalKpi("Tokenized funds", str(len(mmfs)), None),
            RwaGlobalKpi("Active networks", str(len(networks)), None),
        ]
    )
    return kpis


def build_curated_mmf_dashboard_data() -> tuple[
    list[dict[str, Any]],
    list[RwaTreasuryDistributedNetworkRow],
    list[RwaTreasuryPlatformRow],
    list[RwaGlobalKpi],
    str | None,
]:
    """
    Single snapshot for the TMMF page: curated fund list plus KPI / network / platform aggregates
    derived only from those funds' on-chain token rows.
    """
    mmfs, err = collect_tokenized_mmf_assets()
    if err:
        return [], [], [], [], err
    net_rows = _aggregate_network_rows(mmfs)
    plat_rows = _aggregate_platform_rows(mmfs)
    kpis = build_mmf_kpis(mmfs, net_rows)
    if not net_rows and not plat_rows:
        return mmfs, [], [], kpis, "Could not build network or platform aggregates for tokenized MMFs."
    return mmfs, net_rows, plat_rows, kpis, None


def fetch_rwa_tokenized_mmf_data() -> tuple[
    list[RwaTreasuryDistributedNetworkRow],
    list[RwaTreasuryPlatformRow],
    list[RwaGlobalKpi],
    str | None,
]:
    """Tokenized MMF dashboard pack (networks, platforms, KPIs) from ``build_curated_mmf_dashboard_data``."""
    _mmfs, net_rows, plat_rows, kpis, err = build_curated_mmf_dashboard_data()
    return net_rows, plat_rows, kpis, err
