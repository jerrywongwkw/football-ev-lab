"""Team name normalization, fuzzy matching, and kickoff time verification."""

from __future__ import annotations

from datetime import datetime, timezone
from difflib import SequenceMatcher
import re
from typing import Any
import unicodedata

TEAM_ALIASES: dict[str, str] = {
    # EPL
    "man city": "manchester city",
    "manchester city": "manchester city",
    "man utd": "manchester united",
    "man united": "manchester united",
    "manchester utd": "manchester united",
    "manchester united": "manchester united",
    "wolves": "wolverhampton wanderers",
    "wolverhampton": "wolverhampton wanderers",
    "wolverhampton wanderers": "wolverhampton wanderers",
    "spurs": "tottenham hotspur",
    "tottenham": "tottenham hotspur",
    "tottenham hotspur": "tottenham hotspur",
    "nottm forest": "nottingham forest",
    "nott m forest": "nottingham forest",
    "nottingham": "nottingham forest",
    "nottingham forest": "nottingham forest",
    "newcastle": "newcastle united",
    "newcastle utd": "newcastle united",
    "newcastle united": "newcastle united",
    "west ham": "west ham united",
    "west ham united": "west ham united",
    "brighton": "brighton and hove albion",
    "brighton hove albion": "brighton and hove albion",
    "brighton and hove albion": "brighton and hove albion",
    "leicester": "leicester city",
    "leicester city": "leicester city",
    "ipswich": "ipswich town",
    "ipswich town": "ipswich town",
    "leeds": "leeds united",
    "leeds united": "leeds united",
    "coventry": "coventry city",
    "coventry city": "coventry city",
    "hull": "hull city",
    "hull city": "hull city",
    "sunderland": "sunderland",
    "aston villa": "aston villa",
    "bournemouth": "bournemouth",
    "afc bournemouth": "bournemouth",
    "crystal palace": "crystal palace",
    "brentford": "brentford",
    "everton": "everton",
    "fulham": "fulham",
    # La Liga
    "atletico": "atletico madrid",
    "ath madrid": "atletico madrid",
    "atletico madrid": "atletico madrid",
    "ath bilbao": "athletic bilbao",
    "athletic club": "athletic bilbao",
    "athletic bilbao": "athletic bilbao",
    "barca": "barcelona",
    "barcelona": "barcelona",
    "betis": "real betis",
    "real betis": "real betis",
    "sociedad": "real sociedad",
    "real sociedad": "real sociedad",
    # Serie A
    "inter": "inter milan",
    "internazionale": "inter milan",
    "inter milan": "inter milan",
    "milan": "ac milan",
    "ac milan": "ac milan",
    "juve": "juventus",
    "juventus": "juventus",
    "roma": "as roma",
    "as roma": "as roma",
    "napoli": "napoli",
    # Bundesliga
    "bayern": "bayern munich",
    "bayern munchen": "bayern munich",
    "bayern munich": "bayern munich",
    "dortmund": "borussia dortmund",
    "borussia dortmund": "borussia dortmund",
    "leverkusen": "bayer leverkusen",
    "bayer leverkusen": "bayer leverkusen",
    "gladbach": "borussia monchengladbach",
    "monchengladbach": "borussia monchengladbach",
    "borussia monchengladbach": "borussia monchengladbach",
    "leipzig": "rb leipzig",
    "rb leipzig": "rb leipzig",
    # Ligue 1
    "psg": "paris saint germain",
    "paris sg": "paris saint germain",
    "paris saint germain": "paris saint germain",
    "marseille": "olympique marseille",
    "olympique marseille": "olympique marseille",
    "lyon": "olympique lyon",
    "olympique lyon": "olympique lyon",
    "monaco": "as monaco",
    "as monaco": "as monaco",
}

_STRIP_TOKENS = {"fc", "cf", "sc", "afc", "ssc", "fsv", "sv", "tsg"}


def normalize_team_name(name: str) -> str:
    """Normalize team name (strip accents, punctuation, club suffixes, and resolve aliases)."""
    ascii_text = (
        unicodedata.normalize("NFKD", name or "")
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    cleaned = re.sub(r"[^a-z0-9\s]", " ", ascii_text.lower())
    tokens = [t for t in cleaned.split() if t and t not in _STRIP_TOKENS]
    joined = " ".join(tokens)
    if joined in TEAM_ALIASES:
        return TEAM_ALIASES[joined]
    return joined


def teams_match(name_a: str, name_b: str, threshold: float = 0.80) -> bool:
    """Return True if two team names match via alias, containment, or difflib ratio."""
    norm_a = normalize_team_name(name_a)
    norm_b = normalize_team_name(name_b)
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    if min(len(norm_a), len(norm_b)) >= 5 and (norm_a in norm_b or norm_b in norm_a):
        return True
    return SequenceMatcher(None, norm_a, norm_b).ratio() >= threshold


def _parse_utc(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def kickoff_within_tolerance(
    ko_a: str, ko_b: str, tolerance_minutes: float = 30.0
) -> bool:
    """Return True if both kickoff timestamps are within +/- tolerance_minutes."""
    dt_a = _parse_utc(ko_a)
    dt_b = _parse_utc(ko_b)
    if dt_a is None or dt_b is None:
        return False
    diff_min = abs((dt_a - dt_b).total_seconds()) / 60.0
    return diff_min <= tolerance_minutes


def match_api_event(
    hkjc_match: dict[str, Any],
    events: list[dict[str, Any]],
    tolerance_minutes: float = 30.0,
) -> dict[str, Any] | None:
    """Match an HKJC fixture to a The Odds API event by team names and kickoff time."""
    home = hkjc_match.get("home_team", "")
    away = hkjc_match.get("away_team", "")
    kickoff = hkjc_match.get("kickoff_utc", "")

    for ev in events:
        ev_home = str(ev.get("home_team") or "")
        ev_away = str(ev.get("away_team") or "")
        ev_ko = str(ev.get("commence_time") or "")
        if (
            teams_match(home, ev_home)
            and teams_match(away, ev_away)
            and kickoff_within_tolerance(kickoff, ev_ko, tolerance_minutes)
        ):
            return ev
    return None
