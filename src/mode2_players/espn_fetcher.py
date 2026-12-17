"""ESPN public soccer API fetcher for schedule, lineups, and injuries."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import time
from typing import Any

import requests

from src.common.leagues_config import get_league_config

logger = logging.getLogger(__name__)

ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
POLITE_DELAY_SEC = 1.0


def get_mock_espn_fixtures(
    league_code: str = "EPL", now_utc: datetime | None = None
) -> list[dict[str, Any]]:
    """Return deterministic offline mock ESPN fixtures."""
    if league_code.upper() != "EPL":
        return []
    now = now_utc or datetime.now(timezone.utc)
    return [
        {
            "event_id": "ESPN_MOCK_001",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": (now + timedelta(minutes=25)).isoformat(),
            "lineup_confirmed": True,
            "home_starters": [
                "David Raya",
                "William Saliba",
                "Gabriel Magalhaes",
                "Declan Rice",
                "Martin Odegaard",
                "Bukayo Saka",
                "Kai Havertz",
            ],
            "away_starters": [
                "Robert Sanchez",
                "Levi Colwill",
                "Moises Caicedo",
                "Enzo Fernandez",
                "Cole Palmer",
                "Nicolas Jackson",
            ],
        },
        {
            "event_id": "ESPN_MOCK_002",
            "league": "EPL",
            "home_team": "Manchester City",
            "away_team": "Liverpool",
            "kickoff_utc": (now + timedelta(hours=3)).isoformat(),
            "lineup_confirmed": False,
            "home_starters": [],
            "away_starters": [],
        },
    ]


def _extract_starters(summary_json: dict[str, Any], home_name: str, away_name: str) -> tuple[list[str], list[str], bool]:
    """Extract confirmed starting XI names from ESPN event summary rosters."""
    home_starters: list[str] = []
    away_starters: list[str] = []
    for roster_block in summary_json.get("rosters") or []:
        team_name = str(((roster_block.get("team") or {}).get("displayName")) or "")
        starters = [
            str((entry.get("athlete") or {}).get("displayName") or "")
            for entry in (roster_block.get("roster") or [])
            if entry.get("starter") is True
        ]
        starters = [s for s in starters if s]
        if team_name == home_name:
            home_starters = starters
        elif team_name == away_name:
            away_starters = starters
    confirmed = bool(home_starters and away_starters)
    return home_starters, away_starters, confirmed


def fetch_espn_fixtures(
    league_code: str = "EPL",
    use_mock: bool = False,
    now_utc: datetime | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Fetch upcoming ESPN fixtures and confirmed lineups when available."""
    if use_mock:
        return get_mock_espn_fixtures(league_code, now_utc=now_utc), None

    cfg = get_league_config(league_code)
    espn_slug = cfg["espn"]
    scoreboard_url = f"{ESPN_BASE}/{espn_slug}/scoreboard"

    time.sleep(POLITE_DELAY_SEC)
    try:
        resp = requests.get(scoreboard_url, timeout=15)
        resp.raise_for_status()
        events = resp.json().get("events") or []
    except Exception as exc:  # noqa: BLE001
        err = f"ESPN scoreboard fetch failed ({scoreboard_url}): {exc}"
        logger.warning(err)
        return [], err

    fixtures: list[dict[str, Any]] = []
    now = now_utc or datetime.now(timezone.utc)

    for ev in events:
        event_id = str(ev.get("id") or "")
        comp = (ev.get("competitions") or [{}])[0]
        competitors = comp.get("competitors") or []
        home_comp = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away_comp = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if not (event_id and home_comp and away_comp):
            continue

        status_state = str(((comp.get("status") or {}).get("type") or {}).get("state") or "").lower()
        if status_state == "post":
            continue

        home_name = str((home_comp.get("team") or {}).get("displayName") or "")
        away_name = str((away_comp.get("team") or {}).get("displayName") or "")
        kickoff = str(ev.get("date") or "")

        home_starters: list[str] = []
        away_starters: list[str] = []
        confirmed = False

        # Only fetch summary for pre-match games within 90 minutes of kickoff
        try:
            ko_dt = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
            mins_to_ko = (ko_dt - now).total_seconds() / 60.0
            if 0.0 <= mins_to_ko <= 90.0:
                time.sleep(0.5)
                sum_resp = requests.get(
                    f"{ESPN_BASE}/{espn_slug}/summary",
                    params={"event": event_id},
                    timeout=15,
                )
                if sum_resp.ok:
                    home_starters, away_starters, confirmed = _extract_starters(
                        sum_resp.json(), home_name, away_name
                    )
        except Exception:  # noqa: BLE001
            pass

        fixtures.append(
            {
                "event_id": event_id,
                "league": cfg["code"],
                "home_team": home_name,
                "away_team": away_name,
                "kickoff_utc": kickoff,
                "lineup_confirmed": confirmed,
                "home_starters": home_starters,
                "away_starters": away_starters,
            }
        )

    return fixtures, None
