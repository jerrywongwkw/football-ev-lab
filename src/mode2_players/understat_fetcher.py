"""Understat player advanced stats (xG, xA, xGChain, xGBuildup) fetcher."""

from __future__ import annotations

import argparse
import codecs
from datetime import datetime, timezone
import json
import logging
import re
import time
from typing import Any

import requests

try:
    from curl_cffi import requests as cffi_requests
except ImportError:  # pragma: no cover
    cffi_requests = None

from src.common.leagues_config import get_league_config

logger = logging.getLogger(__name__)

POLITE_DELAY_SEC = 1.5
_PLAYERS_DATA_RE = re.compile(r"playersData\s*=\s*JSON\.parse\('([^']+)'\)")

_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://understat.com/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
}


def get_current_season(now_utc: datetime | None = None) -> int:
    """Return European season start year (e.g. Dec 2026 -> 2026)."""
    now = now_utc or datetime.now(timezone.utc)
    return now.year if now.month >= 8 else now.year - 1


def get_mock_understat_players(league_code: str = "EPL") -> list[dict[str, Any]]:
    """Return deterministic offline mock player stats for testing."""
    if league_code.upper() != "EPL":
        return []

    def _p(
        pid: str,
        name: str,
        team: str,
        pos: str,
        mins: int,
        xg: float,
        xa: float,
        xgc: float,
        xgb: float,
        g: int,
        a: int,
    ) -> dict[str, Any]:
        return {
            "player_id": pid,
            "player_name": name,
            "team_title": team,
            "position": pos,
            "minutes": mins,
            "xG": xg,
            "xA": xa,
            "xGChain": xgc,
            "xGBuildup": xgb,
            "goals": g,
            "assists": a,
        }

    players: list[dict[str, Any]] = [
        # Arsenal (strong attack & defense)
        _p("A1", "Bukayo Saka", "Arsenal", "F M", 1350, 7.2, 6.1, 14.5, 4.2, 8, 7),
        _p("A2", "Kai Havertz", "Arsenal", "F", 1280, 6.8, 2.5, 10.2, 2.9, 7, 3),
        _p("A3", "Martin Odegaard", "Arsenal", "M", 1180, 3.1, 5.8, 12.1, 7.8, 3, 6),
        _p("A4", "Declan Rice", "Arsenal", "M", 1320, 1.9, 2.4, 8.9, 7.1, 2, 3),
        _p("A5", "William Saliba", "Arsenal", "D", 1440, 0.8, 0.4, 5.2, 4.9, 1, 0),
        _p("A6", "Gabriel Magalhaes", "Arsenal", "D", 1400, 1.6, 0.3, 4.8, 4.1, 2, 0),
        _p("A7", "David Raya", "Arsenal", "GK", 1440, 0.0, 0.1, 2.1, 2.0, 0, 0),
        # Chelsea
        _p("C1", "Cole Palmer", "Chelsea", "F M", 1360, 8.4, 5.2, 14.8, 5.5, 9, 6),
        _p("C2", "Nicolas Jackson", "Chelsea", "F", 1220, 7.1, 2.1, 9.6, 2.0, 7, 2),
        _p("C3", "Enzo Fernandez", "Chelsea", "M", 1210, 1.8, 3.6, 9.4, 6.9, 2, 4),
        _p("C4", "Moises Caicedo", "Chelsea", "M", 1390, 0.9, 1.8, 7.5, 6.4, 1, 2),
        _p("C5", "Levi Colwill", "Chelsea", "D", 1350, 0.5, 0.5, 4.1, 3.8, 0, 1),
        _p("C6", "Robert Sanchez", "Chelsea", "GK", 1350, 0.0, 0.0, 1.8, 1.8, 0, 0),
        # Man City
        _p("M1", "Erling Haaland", "Manchester City", "F", 1380, 11.5, 1.4, 12.8, 1.6, 12, 1),
        _p("M2", "Phil Foden", "Manchester City", "F M", 1150, 4.6, 4.1, 11.2, 5.4, 5, 4),
        _p("M3", "Kevin De Bruyne", "Manchester City", "M", 820, 2.4, 5.1, 9.8, 5.9, 2, 5),
        _p("M4", "Rodri", "Manchester City", "M", 1250, 1.7, 2.9, 10.4, 8.6, 2, 3),
        _p("M5", "Ruben Dias", "Manchester City", "D", 1300, 0.6, 0.3, 5.5, 5.2, 0, 0),
        _p("M6", "Ederson", "Manchester City", "GK", 1350, 0.0, 0.2, 2.4, 2.2, 0, 1),
        # Liverpool
        _p("L1", "Mohamed Salah", "Liverpool", "F", 1410, 9.6, 6.4, 16.2, 4.8, 10, 7),
        _p("L2", "Luis Diaz", "Liverpool", "F M", 1190, 5.2, 2.8, 10.1, 3.4, 6, 3),
        _p("L3", "Alexis Mac Allister", "Liverpool", "M", 1290, 2.1, 3.4, 9.2, 6.8, 2, 4),
        _p("L4", "Virgil van Dijk", "Liverpool", "D", 1440, 1.4, 0.5, 5.4, 4.9, 2, 0),
        _p("L5", "Alisson", "Liverpool", "GK", 1170, 0.0, 0.0, 1.9, 1.9, 0, 0),
    ]
    return players


def _normalize_understat_player(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "player_id": str(raw.get("id") or ""),
        "player_name": str(raw.get("player_name") or ""),
        "team_title": str(raw.get("team_title") or ""),
        "position": str(raw.get("position") or "M"),
        "minutes": int(float(raw.get("time") or 0)),
        "xG": float(raw.get("xG") or 0.0),
        "xA": float(raw.get("xA") or 0.0),
        "xGChain": float(raw.get("xGChain") or 0.0),
        "xGBuildup": float(raw.get("xGBuildup") or 0.0),
        "goals": int(float(raw.get("goals") or 0)),
        "assists": int(float(raw.get("assists") or 0)),
    }


def _fetch_html(url: str) -> str:
    if cffi_requests is not None:
        resp = cffi_requests.get(
            url, headers=_HEADERS, impersonate="chrome", timeout=20
        )
        resp.raise_for_status()
        return resp.text
    resp = requests.get(url, headers=_HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.text


def fetch_understat_players(
    league_code: str = "EPL",
    season: int | None = None,
    use_mock: bool = False,
) -> tuple[list[dict[str, Any]], str | None]:
    """Fetch player stats from Understat for a league.

    Returns (players_list, error_message_or_none).
    """
    if use_mock:
        return get_mock_understat_players(league_code), None

    cfg = get_league_config(league_code)
    understat_slug = cfg["understat"]
    season_year = season or get_current_season()
    url = f"https://understat.com/league/{understat_slug}/{season_year}"

    time.sleep(POLITE_DELAY_SEC)
    try:
        html = _fetch_html(url)
        if "We will come back soon" in html or "/css/errors.css" in html:
            return [], f"Understat maintenance/error page at {url} ('We will come back soon')"
        match = _PLAYERS_DATA_RE.search(html)
        if not match:
            return [], f"Understat playersData script not found at {url}"
        decoded = codecs.decode(match.group(1), "unicode_escape")
        raw_list = json.loads(decoded)
        if not isinstance(raw_list, list):
            return [], "Understat playersData is not a JSON list"
        return [_normalize_understat_player(r) for r in raw_list], None
    except Exception as exc:  # noqa: BLE001 - safe fallback with diagnostic message
        err = f"Understat fetch failed ({url}): {exc}"
        logger.warning(err)
        return [], err


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch Understat player stats.")
    parser.add_argument("--league", default="EPL", help="League code (default: EPL).")
    parser.add_argument("--mock", action="store_true", help="Use offline mock data.")
    args = parser.parse_args()
    players, err = fetch_understat_players(args.league, use_mock=args.mock)
    print(f"Fetched {len(players)} players for {args.league} (mock={args.mock}, err={err}).")


if __name__ == "__main__":
    main()
