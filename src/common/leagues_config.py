"""Centralized league configuration (EPL enabled; Bundesliga & La Liga reserved)."""

from __future__ import annotations

from typing import Any

LEAGUES: dict[str, dict[str, Any]] = {
    "EPL": {
        "code": "EPL",
        "name": "Premier League",
        "enabled": True,
        "player_sources": ["fpl", "xgstat"],
        "understat": "EPL",
        "xgstat": "premier-league",
        "espn": "eng.1",
        "football_data": "E0",
        "odds_api": "soccer_epl",
        "hkjc_league": "EPL",
    },
    "BUNDESLIGA": {
        "code": "BUNDESLIGA",
        "name": "Bundesliga",
        "enabled": False,
        "player_sources": ["xgstat"],
        "understat": "Bundesliga",
        "xgstat": "bundesliga",
        "espn": "ger.1",
        "football_data": "D1",
        "odds_api": "soccer_germany_bundesliga",
        "hkjc_league": "Bundesliga",
    },
    "LA_LIGA": {
        "code": "LA_LIGA",
        "name": "La Liga",
        "enabled": False,
        "player_sources": ["xgstat"],
        "understat": "La_liga",
        "xgstat": "la-liga",
        "espn": "esp.1",
        "football_data": "SP1",
        "odds_api": "soccer_spain_la_liga",
        "hkjc_league": "La Liga",
    },
}


def get_enabled_leagues() -> list[str]:
    """Return list of enabled league codes."""
    return [code for code, cfg in LEAGUES.items() if cfg.get("enabled")]


def get_league_config(code: str) -> dict[str, Any]:
    """Return configuration dict for a given league code (case-insensitive)."""
    key = code.strip().upper()
    if key not in LEAGUES:
        raise ValueError(f"Unsupported league code: {code}")
    return LEAGUES[key]
