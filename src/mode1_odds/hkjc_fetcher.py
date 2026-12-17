"""HKJC public GraphQL football schedule and odds (HAD / HiLo) fetcher."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import logging
import time
from typing import Any

import requests

logger = logging.getLogger(__name__)

HKJC_GRAPHQL_URL = "https://info.cld.hkjc.com/graphql/baseinfo/"
POLITE_DELAY_SEC = 1.5

_GRAPHQL_QUERY = """
query matchList($fbOddsTypes: [OddsType]) {
  matches(fbOddsTypes: $fbOddsTypes) {
    id
    kickOffTime
    tournament {
      code
      name_en
    }
    homeTeam {
      name_en
    }
    awayTeam {
      name_en
    }
    foPools(fbOddsTypes: $fbOddsTypes) {
      oddsType
      lines {
        condition
        combinations {
          str
          currentOdds
        }
      }
    }
  }
}
"""

_LEAGUE_NORMALIZE = {
    "EPL": "EPL",
    "ENG": "EPL",
    "SPL": "La Liga",
    "ISA": "Serie A",
    "GBL": "Bundesliga",
    "FL1": "Ligue 1",
    "UCL": "UCL",
}


def get_mock_hkjc_matches(now_utc: datetime | None = None) -> list[dict[str, Any]]:
    """Return deterministic offline mock HKJC matches for free testing."""
    now = now_utc or datetime.now(timezone.utc)
    return [
        {
            "match_id": "HKJC_MOCK_001",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": (now + timedelta(minutes=25)).isoformat(),
            "had": {"H": 1.88, "D": 3.55, "A": 3.90},
            "hilo": {"line": 2.5, "O": 1.82, "U": 1.98},
        },
        {
            "match_id": "HKJC_MOCK_002",
            "league": "La Liga",
            "home_team": "Real Madrid",
            "away_team": "Atletico Madrid",
            "kickoff_utc": (now + timedelta(minutes=115)).isoformat(),
            "had": {"H": 2.02, "D": 3.40, "A": 3.45},
            "hilo": {"line": 2.5, "O": 1.95, "U": 1.85},
        },
        {
            "match_id": "HKJC_MOCK_003",
            "league": "Serie A",
            "home_team": "Inter Milan",
            "away_team": "AC Milan",
            "kickoff_utc": (now + timedelta(hours=5)).isoformat(),
            "had": {"H": 2.15, "D": 3.30, "A": 3.20},
            "hilo": {"line": 2.5, "O": 1.88, "U": 1.92},
        },
    ]


def _parse_pool(pools: list[dict[str, Any]], pool_type: str) -> dict[str, Any] | None:
    """Extract HAD or HIL odds from HKJC foPools structure."""
    for pool in pools or []:
        if pool.get("oddsType") != pool_type:
            continue
        lines = pool.get("lines") or []
        if not lines:
            continue
        line_obj = lines[0]
        combos = {
            c.get("str"): float(c["currentOdds"])
            for c in (line_obj.get("combinations") or [])
            if c.get("str") and c.get("currentOdds")
        }
        if pool_type == "HAD" and {"H", "D", "A"} <= combos.keys():
            return {"H": combos["H"], "D": combos["D"], "A": combos["A"]}
        if pool_type == "HIL" and {"H", "L"} <= combos.keys():
            try:
                line_val = float(line_obj.get("condition") or 2.5)
            except (TypeError, ValueError):
                line_val = 2.5
            return {"line": line_val, "O": combos["H"], "U": combos["L"]}
    return None


def _normalize_match(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Convert raw HKJC GraphQL match node into internal schema."""
    match_id = str(raw.get("id") or "").strip()
    home = (raw.get("homeTeam") or {}).get("name_en")
    away = (raw.get("awayTeam") or {}).get("name_en")
    kickoff = raw.get("kickOffTime")
    if not (match_id and home and away and kickoff):
        return None

    tourn = raw.get("tournament") or {}
    code = str(tourn.get("code") or "").upper()
    league = _LEAGUE_NORMALIZE.get(code, tourn.get("name_en") or code or "OTHER")
    pools = raw.get("foPools") or []
    return {
        "match_id": match_id,
        "league": league,
        "home_team": home,
        "away_team": away,
        "kickoff_utc": str(kickoff),
        "had": _parse_pool(pools, "HAD"),
        "hilo": _parse_pool(pools, "HIL"),
    }


def fetch_hkjc_matches(use_mock: bool = False) -> list[dict[str, Any]]:
    """Fetch upcoming HKJC football matches with HAD and HiLo odds.

    Applies a polite 1.5s delay before requesting and safely returns [] on failure.
    """
    if use_mock:
        return get_mock_hkjc_matches()

    time.sleep(POLITE_DELAY_SEC)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (compatible; FootballEVLab/1.0)",
    }
    payload = {
        "operationName": "matchList",
        "variables": {"fbOddsTypes": ["HAD", "HIL"]},
        "query": _GRAPHQL_QUERY,
    }

    try:
        resp = requests.post(
            HKJC_GRAPHQL_URL, json=payload, headers=headers, timeout=15
        )
        resp.raise_for_status()
        data = resp.json()
        raw_matches = (data.get("data") or {}).get("matches") or []
    except (requests.RequestException, ValueError, TypeError) as exc:
        logger.warning("HKJC GraphQL fetch failed, returning empty list: %s", exc)
        return []

    parsed: list[dict[str, Any]] = []
    for raw in raw_matches:
        item = _normalize_match(raw)
        if item and (item["had"] or item["hilo"]):
            parsed.append(item)
    return parsed


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch HKJC football odds.")
    parser.add_argument("--mock", action="store_true", help="Use offline mock data.")
    args = parser.parse_args()
    matches = fetch_hkjc_matches(use_mock=args.mock)
    print(f"Fetched {len(matches)} HKJC matches (mock={args.mock}).")


if __name__ == "__main__":
    main()
