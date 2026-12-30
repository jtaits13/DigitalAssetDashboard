"""RWA.xyz App Router flight payloads should still feed the existing parsers."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rwa_league.client import _extract_next_data, _parse_aggregates


def _flight_html(payload: str) -> str:
    encoded = json.dumps(payload)
    return (
        "<html><body>"
        f"<script>self.__next_f.push([1,{encoded}])</script>"
        "</body></html>"
    )


def test_rsc_homepage_aggregates_parse() -> None:
    flight = (
        '0:["$","div",null,{"aggregates":['
        '{"label":"Distributed Asset Value","type":"dollar_compact","value":41962935094.76,'
        '"percentChange":{"value":0.0178,"interval":"30d"}},'
        '{"label":"Represented Asset Value","type":"dollar_compact","value":457640000000,'
        '"percentChange":{"value":0.4993,"interval":"30d"}}'
        "]}]"
    )
    payload = _extract_next_data(_flight_html(flight), page="/")
    assert payload is not None
    kpis = _parse_aggregates(payload["props"])
    assert kpis[0].label == "Distributed Asset Value"
    assert kpis[0].value_display == "$41.96B"
    assert kpis[0].delta_30d_pct == 0.0178


def test_rsc_treasuries_list_query_and_page() -> None:
    flight = (
        '{"aggregates":[{"label":"Distributed Value","type":"dollar_compact","value":15635100264.9}],'
        '"listQueryResponse":{"results":[{"slug":"blackrock-usd-institutional-digital-liquidity-fund",'
        '"name":"BUIDL","tokens":[{"bridged_token_value_dollar":{"val":1}}]}]}}'
    )
    payload = _extract_next_data(_flight_html(flight), page="/treasuries")
    assert payload is not None
    assert payload["page"] == "/treasuries"
    props = payload["props"]["pageProps"]
    assert props["listQueryResponse"]["results"][0]["slug"].startswith("blackrock")
    assert _parse_aggregates(payload["props"])[0].label == "Distributed Value"


def test_legacy_next_data_still_wins() -> None:
    html = (
        '<script id="__NEXT_DATA__" type="application/json">'
        '{"page":"/","props":{"pageProps":{"aggregates":['
        '{"label":"Distributed Asset Value","type":"dollar_compact","value":1000000000}'
        "]}}}</script>"
    )
    payload = _extract_next_data(html, page="/")
    assert payload is not None
    assert payload["page"] == "/"
    assert _parse_aggregates(payload["props"])[0].value_display == "$1.00B"
