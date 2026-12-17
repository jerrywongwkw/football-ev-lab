"""Fantasy Premier League (FPL) official public bootstrap-static fetcher."""

from __future__ import annotations

import logging
from typing import Any

import requests

logger = logging.getLogger(__name__)

FPL_BOOTSTRAP_URL = "https://fantasy.premierleague.com/api/bootstrap-static/"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

_ELEMENT_TYPE_TO_POS = {
    1: "GK",
    2: "D",
    3: "M",
    4: "F",
}


def get_mock_fpl_players() -> list[dict[str, Any]]:
    """Return deterministic offline mock FPL players with GK/DF/discipline fields."""
    def _p(
        pid: int,
        first: str,
        second: str,
        web: str,
        team: str,
        etype: int,
        mins: int,
        xg: float,
        xa: float,
        xgc: float,
        gc: int,
        cs: int,
        saves: int,
        bps: int,
        creativity: float,
        threat: float,
        ict: float,
        def_contrib_90: float = 0.0,
        yc: int = 1,
        rc: int = 0,
        og: int = 0,
        pen_saved: int = 0,
        pen_missed: int = 0,
        status: str = "a",
        chance: int | None = 100,
    ) -> dict[str, Any]:
        return {
            "fpl_id": pid,
            "player_name": f"{first} {second}".strip(),
            "web_name": web,
            "team_title": team,
            "position": _ELEMENT_TYPE_TO_POS[etype],
            "minutes": mins,
            "goals": int(round(xg)),
            "assists": int(round(xa)),
            "xG": xg,
            "xA": xa,
            "xGConceded": xgc,
            "goals_conceded": gc,
            "clean_sheets": cs,
            "saves": saves,
            "penalties_saved": pen_saved,
            "penalties_missed": pen_missed,
            "bps": bps,
            "yellow_cards": yc,
            "red_cards": rc,
            "own_goals": og,
            "defensive_contribution": int(round(def_contrib_90 * (mins / 90.0))),
            "defensive_contribution_per_90": def_contrib_90,
            "clearances_blocks_interceptions": int(round(def_contrib_90 * 0.6 * (mins / 90.0))),
            "tackles": int(round(def_contrib_90 * 0.25 * (mins / 90.0))),
            "recoveries": int(round(def_contrib_90 * 0.15 * (mins / 90.0))),
            "creativity": creativity,
            "threat": threat,
            "ict_index": ict,
            "status": status,
            "chance_of_playing_next_round": chance,
        }

    return [
        _p(1, "Bukayo", "Saka", "Saka", "Arsenal", 3, 1350, 7.2, 6.1, 12.0, 10, 7, 0, 380, 520.0, 610.0, 145.0, 4.5),
        _p(2, "Kai", "Havertz", "Havertz", "Arsenal", 4, 1280, 6.8, 2.5, 11.5, 9, 7, 0, 310, 240.0, 490.0, 110.0, 3.2),
        _p(3, "Martin", "Odegaard", "Ødegaard", "Arsenal", 3, 1180, 3.1, 5.8, 10.2, 8, 6, 0, 340, 620.0, 310.0, 125.0, 5.8),
        _p(4, "William", "Saliba", "Saliba", "Arsenal", 2, 1440, 0.8, 0.4, 12.8, 10, 8, 0, 360, 80.0, 90.0, 65.0, 10.5),
        _p(5, "David", "Raya", "Raya", "Arsenal", 1, 1440, 0.0, 0.1, 14.5, 10, 8, 42, 340, 10.0, 0.0, 32.0, 0.0, pen_saved=1),
        _p(6, "Cole", "Palmer", "Palmer", "Chelsea", 3, 1360, 8.4, 5.2, 16.5, 16, 4, 0, 410, 580.0, 620.0, 152.0, 3.8),
        _p(7, "Nicolas", "Jackson", "Jackson", "Chelsea", 4, 1220, 7.1, 2.1, 15.0, 14, 4, 0, 290, 190.0, 540.0, 105.0, 2.5),
        _p(8, "Levi", "Colwill", "Colwill", "Chelsea", 2, 1350, 0.5, 0.5, 16.0, 15, 4, 0, 270, 95.0, 70.0, 58.0, 9.2),
        _p(9, "Robert", "Sanchez", "Sánchez", "Chelsea", 1, 1350, 0.0, 0.0, 16.0, 18, 4, 34, 240, 5.0, 0.0, 28.0, 0.0),
        _p(10, "Erling", "Haaland", "Haaland", "Man City", 4, 1380, 11.5, 1.4, 14.0, 13, 6, 0, 450, 140.0, 890.0, 170.0, 1.8),
        _p(11, "Mohamed", "Salah", "M.Salah", "Liverpool", 3, 1410, 9.6, 6.4, 13.5, 12, 7, 0, 460, 510.0, 760.0, 168.0, 3.0),
    ]


def parse_fpl_bootstrap(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse FPL bootstrap-static JSON into standardized player records."""
    teams = {
        int(t["id"]): str(t.get("name") or "")
        for t in (payload.get("teams") or [])
        if t.get("id") is not None
    }
    players: list[dict[str, Any]] = []
    for el in payload.get("elements") or []:
        team_name = teams.get(int(el.get("team") or 0), "")
        etype = int(el.get("element_type") or 3)
        pos = _ELEMENT_TYPE_TO_POS.get(etype, "M")
        first = str(el.get("first_name") or "").strip()
        second = str(el.get("second_name") or "").strip()
        web = str(el.get("web_name") or "").strip()
        full_name = f"{first} {second}".strip() or web

        players.append(
            {
                "fpl_id": int(el.get("id") or 0),
                "player_name": full_name,
                "web_name": web,
                "team_title": team_name,
                "position": pos,
                "minutes": int(el.get("minutes") or 0),
                "goals": int(el.get("goals_scored") or 0),
                "assists": int(el.get("assists") or 0),
                "xG": float(el.get("expected_goals") or 0.0),
                "xA": float(el.get("expected_assists") or 0.0),
                "xGConceded": float(el.get("expected_goals_conceded") or 0.0),
                "goals_conceded": int(el.get("goals_conceded") or 0),
                "clean_sheets": int(el.get("clean_sheets") or 0),
                "saves": int(el.get("saves") or 0),
                "penalties_saved": int(el.get("penalties_saved") or 0),
                "penalties_missed": int(el.get("penalties_missed") or 0),
                "bps": int(el.get("bps") or 0),
                "yellow_cards": int(el.get("yellow_cards") or 0),
                "red_cards": int(el.get("red_cards") or 0),
                "own_goals": int(el.get("own_goals") or 0),
                "defensive_contribution": int(el.get("defensive_contribution") or 0),
                "defensive_contribution_per_90": float(
                    el.get("defensive_contribution_per_90") or 0.0
                ),
                "clearances_blocks_interceptions": int(
                    el.get("clearances_blocks_interceptions") or 0
                ),
                "tackles": int(el.get("tackles") or 0),
                "recoveries": int(el.get("recoveries") or 0),
                "creativity": float(el.get("creativity") or 0.0),
                "threat": float(el.get("threat") or 0.0),
                "ict_index": float(el.get("ict_index") or 0.0),
                "status": str(el.get("status") or "a").lower(),
                "chance_of_playing_next_round": el.get("chance_of_playing_next_round"),
            }
        )
    return players


def fetch_fpl_players(use_mock: bool = False) -> tuple[list[dict[str, Any]], str | None]:
    """Fetch EPL player stats & availability from FPL bootstrap-static API."""
    if use_mock:
        return get_mock_fpl_players(), None

    try:
        resp = requests.get(FPL_BOOTSTRAP_URL, headers=_HEADERS, timeout=20)
        resp.raise_for_status()
        payload = resp.json()
        return parse_fpl_bootstrap(payload), None
    except Exception as exc:  # noqa: BLE001
        err = f"FPL fetch failed ({FPL_BOOTSTRAP_URL}): {exc}"
        logger.warning(err)
        return [], err
