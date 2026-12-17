"""xG Stat (xgstat.com) Next.js RSC full-season player stats fetcher."""

from __future__ import annotations

import argparse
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

XGSTAT_BASE = "https://www.xgstat.com/competitions"
POLITE_DELAY_SEC = 0.6
MAX_PAGES = 25

_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-GB,en;q=0.9",
    "Referer": "https://www.xgstat.com/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
}

_ARRAY_MARKER = re.compile(r'\[\{\\"playerId\\":\\"')


def get_mock_xgstat_players(league_code: str = "EPL") -> list[dict[str, Any]]:
    """Return deterministic offline mock xG Stat full-season players for testing."""
    if league_code.upper() != "EPL":
        return []
    return [
        {
            "player_id": "XGS_1",
            "player_name": "Bukayo Saka",
            "short_name": "B. Saka",
            "team_title": "Arsenal",
            "role": "FW",
            "matches_played": 15,
            "minutes": 1340,
            "xG": 7.0,
            "xA": 6.0,
            "npxG": 6.2,
            "xG_per90": 0.47,
            "xA_per90": 0.40,
            "npxG_per90": 0.42,
            "shots": 38,
            "cbit_total": 18,
            "cbit_per90": 1.21,
            "interceptions": 8,
            "psxg_total": None,
            "psxg_per90": None,
            "gk_saves": None,
            "gk_conceded": None,
        },
        {
            "player_id": "XGS_2",
            "player_name": "Martin Odegaard",
            "short_name": "M. Ødegaard",
            "team_title": "Arsenal",
            "role": "MF",
            "matches_played": 14,
            "minutes": 1180,
            "xG": 3.0,
            "xA": 5.9,
            "npxG": 3.0,
            "xG_per90": 0.23,
            "xA_per90": 0.45,
            "npxG_per90": 0.23,
            "shots": 24,
            "cbit_total": 22,
            "cbit_per90": 1.68,
            "interceptions": 10,
            "psxg_total": None,
            "psxg_per90": None,
            "gk_saves": None,
            "gk_conceded": None,
        },
        {
            "player_id": "XGS_3",
            "player_name": "Cole Palmer",
            "short_name": "C. Palmer",
            "team_title": "Chelsea",
            "role": "MF",
            "matches_played": 15,
            "minutes": 1350,
            "xG": 8.1,
            "xA": 5.0,
            "npxG": 6.5,
            "xG_per90": 0.54,
            "xA_per90": 0.33,
            "npxG_per90": 0.43,
            "shots": 44,
            "cbit_total": 14,
            "cbit_per90": 0.93,
            "interceptions": 6,
            "psxg_total": None,
            "psxg_per90": None,
            "gk_saves": None,
            "gk_conceded": None,
        },
        {
            "player_id": "XGS_4",
            "player_name": "Erling Braut Haaland",
            "short_name": "E. Haaland",
            "team_title": "Manchester City",
            "role": "FW",
            "matches_played": 15,
            "minutes": 1380,
            "xG": 11.8,
            "xA": 1.3,
            "npxG": 9.6,
            "xG_per90": 0.77,
            "xA_per90": 0.08,
            "npxG_per90": 0.63,
            "shots": 56,
            "cbit_total": 10,
            "cbit_per90": 0.65,
            "interceptions": 2,
            "psxg_total": None,
            "psxg_per90": None,
            "gk_saves": None,
            "gk_conceded": None,
        },
    ]


def _opt_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _normalize_xgstat_player(raw: dict[str, Any]) -> dict[str, Any]:
    first = str(raw.get("firstName") or "").strip()
    last = str(raw.get("lastName") or "").strip()
    short = str(raw.get("shortName") or "").strip()
    full_name = f"{first} {last}".strip() or short
    team_obj = raw.get("currentTeam") or raw.get("team") or {}
    mins = int(float(raw.get("minutesOnField") or 0))
    mp = int(float(raw.get("matchesPlayed") or 0))
    xg_tot = float(raw.get("xGTotal") or 0.0)
    xa_tot = float(raw.get("xATotal") or 0.0)
    npxg_tot = float(raw.get("npxGTotal") if raw.get("npxGTotal") is not None else xg_tot)

    return {
        "player_id": str(raw.get("playerId") or ""),
        "player_name": full_name,
        "short_name": short,
        "team_title": str(team_obj.get("name") or ""),
        "role": str(raw.get("role") or "MF"),
        "matches_played": mp,
        "minutes": mins,
        "xG": xg_tot,
        "xA": xa_tot,
        "npxG": npxg_tot,
        "xG_per90": float(raw.get("xGAverage") or 0.0),
        "xA_per90": float(raw.get("xAAverage") or 0.0),
        "npxG_per90": float(
            raw.get("npxGAverage") if raw.get("npxGAverage") is not None else raw.get("xGAverage") or 0.0
        ),
        "shots": int(float(raw.get("shotsTotal") or 0)),
        "cbit_total": _opt_float(raw.get("cbitTotal")),
        "cbit_per90": _opt_float(raw.get("cbitAverage")),
        "interceptions": _opt_float(raw.get("interceptionsTotal")),
        "psxg_total": _opt_float(raw.get("psxGTotal")),
        "psxg_per90": _opt_float(raw.get("psxGAverage")),
        "gk_saves": _opt_float(raw.get("gkSavesTotal")),
        "gk_conceded": _opt_float(raw.get("gkConcededGoalsTotal")),
    }


def extract_players_from_html(html: str) -> list[dict[str, Any]]:
    """Extract full-season player table from Next.js RSC payload.

    Skips the 5-item 'recent 5-match Form' carousel so full-season stats are never
    overwritten by 5-match form slices.
    """
    decoder = json.JSONDecoder()
    candidate_arrays: list[list[dict[str, Any]]] = []

    for match in _ARRAY_MARKER.finditer(html):
        chunk = html[match.start() : match.start() + 500000].replace('\\"', '"')
        try:
            arr, _ = decoder.raw_decode(chunk)
        except json.JSONDecodeError:
            continue
        if isinstance(arr, list) and arr and isinstance(arr[0], dict) and arr[0].get("playerId"):
            candidate_arrays.append(arr)

    if not candidate_arrays:
        return []

    full_season_arrays = [a for a in candidate_arrays if len(a) > 5]
    if not full_season_arrays:
        return []

    by_id: dict[str, dict[str, Any]] = {}
    for arr in full_season_arrays:
        for item in arr:
            if not (isinstance(item, dict) and item.get("playerId")):
                continue
            norm = _normalize_xgstat_player(item)
            pid = norm["player_id"]
            prev = by_id.get(pid)
            if prev is None or norm["minutes"] > prev["minutes"]:
                by_id[pid] = norm

    return list(by_id.values())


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


def _fetch_sorted_pages(
    base_url: str,
    sort_param: str | None,
    max_pages: int,
    all_players: dict[str, dict[str, Any]],
) -> str | None:
    """Paginate a given sort order up to max_pages, merging into all_players."""
    for page in range(1, max_pages + 1):
        params = []
        if page > 1 or sort_param:
            params.append(f"page={page}")
        if sort_param:
            params.append(f"sort={sort_param}")
        url = f"{base_url}?{'&'.join(params)}" if params else base_url

        if page > 1 or sort_param:
            time.sleep(POLITE_DELAY_SEC)
        try:
            html = _fetch_html(url)
            page_players = extract_players_from_html(html)
        except Exception as exc:  # noqa: BLE001
            err = f"xG Stat fetch failed ({url}): {exc}"
            logger.warning(err)
            if page == 1 and not all_players:
                return err
            break

        if not page_players:
            if page == 1 and not all_players:
                return f"xG Stat returned no parseable full-season players at {url}"
            break

        new_count = 0
        for p in page_players:
            pid = p["player_id"]
            if not pid:
                continue
            prev = all_players.get(pid)
            if prev is None:
                all_players[pid] = p
                new_count += 1
            elif p["minutes"] > prev["minutes"]:
                all_players[pid] = p
        if new_count == 0 and page >= 10:
            break
    return None


def fetch_xgstat_players(
    league_code: str = "EPL",
    use_mock: bool = False,
    max_pages: int = MAX_PAGES,
) -> tuple[list[dict[str, Any]], str | None]:
    """Fetch paginated full-season player stats from xG Stat.

    Queries both default rating sort and minutesOnField sort to capture regular
    starters (GK/DF/MF/FW) beyond a single 200-player sort cap.
    """
    if use_mock:
        return get_mock_xgstat_players(league_code), None

    cfg = get_league_config(league_code)
    slug = cfg["xgstat"]
    base_url = f"{XGSTAT_BASE}/{slug}/players"

    all_players: dict[str, dict[str, Any]] = {}
    err = _fetch_sorted_pages(base_url, None, max_pages, all_players)
    if err and not all_players:
        return [], err

    _fetch_sorted_pages(base_url, "minutesOnField", min(max_pages, 12), all_players)

    return list(all_players.values()), None


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch xG Stat player data.")
    parser.add_argument("--league", default="EPL", help="League code (default: EPL).")
    parser.add_argument("--mock", action="store_true", help="Use offline mock data.")
    args = parser.parse_args()
    players, err = fetch_xgstat_players(args.league, use_mock=args.mock)
    print(f"Fetched {len(players)} xG Stat players for {args.league} (err={err}).")


if __name__ == "__main__":
    main()
