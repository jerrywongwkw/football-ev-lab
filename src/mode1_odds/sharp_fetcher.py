"""Sharp bookmaker (Pinnacle) odds fetcher with API quota protection."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import os
from typing import Any

import requests

logger = logging.getLogger(__name__)

ODDS_API_BASE = "https://api.the-odds-api.com/v4/sports"

TARGET_LEAGUE_KEYS = {
    "EPL": "soccer_epl",
    "La Liga": "soccer_spain_la_liga",
    "Serie A": "soccer_italy_serie_a",
    "Bundesliga": "soccer_germany_bundesliga",
    "Ligue 1": "soccer_france_ligue_one",
    "UCL": "soccer_uefa_champs_league",
}


def is_within_fetch_window(
    kickoff_utc: str, now_utc: datetime | None = None
) -> bool:
    """Return True only within 2h (105-135m) or 30m (0-35m) pre-kickoff windows."""
    now = now_utc or datetime.now(timezone.utc)
    try:
        kickoff = datetime.fromisoformat(kickoff_utc.replace("Z", "+00:00"))
        if kickoff.tzinfo is None:
            kickoff = kickoff.replace(tzinfo=timezone.utc)
    except ValueError:
        return False

    mins_to_ko = (kickoff - now).total_seconds() / 60.0
    in_2h_window = 105.0 <= mins_to_ko <= 135.0
    in_30m_window = 0.0 <= mins_to_ko <= 35.0
    return in_2h_window or in_30m_window


def _get_mock_sharp_odds(matches: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Generate deterministic mock Pinnacle odds aligned with mock HKJC matches."""
    mock_catalog = {
        "HKJC_MOCK_001": {
            "source": "mock_pinnacle",
            "had": {"H": 1.76, "D": 3.85, "A": 4.65},  # Home HKJC 1.88 gives +EV
            "hilo": {"line": 2.5, "O": 1.86, "U": 2.02},
        },
        "HKJC_MOCK_002": {
            "source": "mock_pinnacle",
            "had": {"H": 2.06, "D": 3.45, "A": 3.60},
            "hilo": {"line": 2.5, "O": 1.84, "U": 2.04},  # Over HKJC 1.95 gives +EV
        },
        "HKJC_MOCK_003": {
            "source": "mock_pinnacle",
            "had": {"H": 2.18, "D": 3.35, "A": 3.30},
            "hilo": {"line": 2.5, "O": 1.90, "U": 1.96},
        },
    }

    result: dict[str, dict[str, Any]] = {}
    for m in matches:
        mid = m["match_id"]
        if mid in mock_catalog:
            result[mid] = mock_catalog[mid]
        else:
            # Generic tight-margin fallback if custom matches are passed in mock mode
            result[mid] = {
                "source": "mock_pinnacle",
                "had": m.get("had"),
                "hilo": m.get("hilo"),
            }
    return result


def _match_api_event(
    hkjc_match: dict[str, Any], events: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Match an HKJC fixture to a The Odds API event by team name substring."""
    home = hkjc_match["home_team"].lower()
    away = hkjc_match["away_team"].lower()
    for ev in events:
        ev_home = str(ev.get("home_team") or "").lower()
        ev_away = str(ev.get("away_team") or "").lower()
        if (home in ev_home or ev_home in home) and (away in ev_away or ev_away in away):
            return ev
    return None


def _extract_pinnacle_markets(event: dict[str, Any]) -> dict[str, Any] | None:
    """Extract Pinnacle h2h (HAD) and totals (HiLo) odds from an Odds API event."""
    bookmakers = event.get("bookmakers") or []
    pinnacle = next((b for b in bookmakers if b.get("key") == "pinnacle"), None)
    if not pinnacle:
        return None

    ev_home = event.get("home_team")
    ev_away = event.get("away_team")
    had: dict[str, float] | None = None
    hilo: dict[str, float] | None = None

    for market in pinnacle.get("markets") or []:
        key = market.get("key")
        outcomes = market.get("outcomes") or []
        if key == "h2h":
            mapped: dict[str, float] = {}
            for o in outcomes:
                name = o.get("name")
                price = o.get("price")
                if not price:
                    continue
                if name == ev_home:
                    mapped["H"] = float(price)
                elif name == ev_away:
                    mapped["A"] = float(price)
                elif str(name).lower() == "draw":
                    mapped["D"] = float(price)
            if {"H", "D", "A"} <= mapped.keys():
                had = mapped
        elif key == "totals":
            over = next((o for o in outcomes if o.get("name") == "Over"), None)
            under = next((o for o in outcomes if o.get("name") == "Under"), None)
            if over and under and over.get("price") and under.get("price"):
                hilo = {
                    "line": float(over.get("point") or 2.5),
                    "O": float(over["price"]),
                    "U": float(under["price"]),
                }

    if not (had or hilo):
        return None
    return {"source": "pinnacle", "had": had, "hilo": hilo}


def fetch_sharp_odds(
    matches: list[dict[str, Any]],
    use_mock: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch sharp (Pinnacle) odds for eligible matches.

    Returns mock Pinnacle odds when ODDS_API_KEY is empty or 'MOCK'.
    In live mode, only calls The Odds API for target leagues with at least one
    match inside the 2h or 30m pre-kickoff window.
    """
    api_key = os.getenv("ODDS_API_KEY", "").strip()
    if use_mock or not api_key or api_key.upper() == "MOCK":
        return _get_mock_sharp_odds(matches)

    now = now_utc or datetime.now(timezone.utc)
    leagues_needed: set[str] = set()
    eligible_matches: list[dict[str, Any]] = []

    for m in matches:
        sport_key = TARGET_LEAGUE_KEYS.get(m.get("league", ""))
        if sport_key and is_within_fetch_window(m.get("kickoff_utc", ""), now):
            leagues_needed.add(sport_key)
            eligible_matches.append(m)

    if not leagues_needed:
        return {}

    events_by_sport: dict[str, list[dict[str, Any]]] = {}
    for sport_key in sorted(leagues_needed):
        url = f"{ODDS_API_BASE}/{sport_key}/odds"
        params = {
            "apiKey": api_key,
            "regions": "eu",
            "markets": "h2h,totals",
            "bookmakers": "pinnacle",
            "oddsFormat": "decimal",
        }
        try:
            resp = requests.get(url, params=params, timeout=15)
            resp.raise_for_status()
            events_by_sport[sport_key] = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("The Odds API failed for %s: %s", sport_key, exc)
            events_by_sport[sport_key] = []

    sharp_map: dict[str, dict[str, Any]] = {}
    for m in eligible_matches:
        sport_key = TARGET_LEAGUE_KEYS[m["league"]]
        ev = _match_api_event(m, events_by_sport.get(sport_key, []))
        if ev:
            parsed = _extract_pinnacle_markets(ev)
            if parsed:
                sharp_map[m["match_id"]] = parsed
    return sharp_map
