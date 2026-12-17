"""Sharp bookmaker (Pinnacle) odds fetcher with API quota protection."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
from typing import Any

import requests

from src.mode1_odds.team_matcher import match_api_event

logger = logging.getLogger(__name__)

ODDS_API_BASE = "https://api.the-odds-api.com/v4/sports"
SHARP_CACHE_PATH = Path("data/history/sharp_odds_cache.json")
DEFAULT_CACHE_TTL_HOURS = 4.0
DEFAULT_MIN_CREDITS = 50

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
            "ou25": {"line": 2.5, "O": 1.86, "U": 2.02},
            "ah": {"line": -0.5, "H": 1.80, "A": 2.15},
        },
        "HKJC_MOCK_002": {
            "source": "mock_pinnacle",
            "had": {"H": 2.06, "D": 3.45, "A": 3.60},
            "hilo": {"line": 2.5, "O": 1.84, "U": 2.04},  # Over HKJC 1.95 gives +EV
            "ou25": {"line": 2.5, "O": 1.84, "U": 2.04},
            "ah": {"line": -0.25, "H": 1.88, "A": 2.02},
        },
        "HKJC_MOCK_003": {
            "source": "mock_pinnacle",
            "had": {"H": 2.18, "D": 3.35, "A": 3.30},
            "hilo": {"line": 2.5, "O": 1.90, "U": 1.96},
            "ou25": {"line": 2.5, "O": 1.90, "U": 1.96},
            "ah": {"line": -0.25, "H": 1.96, "A": 1.94},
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
    ah: dict[str, float] | None = None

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
        elif key == "spreads":
            h_out = next((o for o in outcomes if o.get("name") == ev_home), None)
            a_out = next((o for o in outcomes if o.get("name") == ev_away), None)
            if h_out and a_out and h_out.get("price") and a_out.get("price") and h_out.get("point") is not None:
                ah = {
                    "line": round(float(h_out["point"]), 2),
                    "H": float(h_out["price"]),
                    "A": float(a_out["price"]),
                }

    if not (had or hilo or ah):
        return None
    ou25 = hilo if (hilo and abs(float(hilo["line"]) - 2.5) < 1e-6) else None
    return {"source": "pinnacle", "had": had, "hilo": hilo, "ou25": ou25, "ah": ah}


def _load_sharp_cache(cache_path: Path) -> dict[str, Any]:
    if not cache_path.exists():
        return {}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_sharp_cache(cache_path: Path, payload: dict[str, Any]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _parse_int_header(headers: Any, key: str) -> int | None:
    if not headers:
        return None
    for k, v in headers.items():
        if str(k).lower() == key.lower():
            try:
                return int(float(v))
            except (TypeError, ValueError):
                return None
    return None


def fetch_sharp_odds_with_meta(
    matches: list[dict[str, Any]],
    use_mock: bool = False,
    now_utc: datetime | None = None,
    force_sharp: bool = False,
    cache_path: Path = SHARP_CACHE_PATH,
    ttl_hours: float | None = None,
    min_credits: int | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Fetch sharp (Pinnacle) odds with TTL cache and remaining-credits circuit breaker.

    Returns (sharp_map, refresh_meta).
    """
    now = now_utc or datetime.now(timezone.utc)
    now_iso = now.isoformat()
    api_key = os.getenv("ODDS_API_KEY", "").strip()

    if ttl_hours is None:
        try:
            ttl_hours = float(os.getenv("SHARP_CACHE_TTL_HOURS", str(DEFAULT_CACHE_TTL_HOURS)))
        except ValueError:
            ttl_hours = DEFAULT_CACHE_TTL_HOURS
    if min_credits is None:
        try:
            min_credits = int(os.getenv("SHARP_MIN_CREDITS", str(DEFAULT_MIN_CREDITS)))
        except ValueError:
            min_credits = DEFAULT_MIN_CREDITS

    if use_mock or not api_key or api_key.upper() == "MOCK":
        return _get_mock_sharp_odds(matches), {
            "sharp_updated_at": now_iso,
            "sharp_cache_reused": False,
            "sharp_remaining_credits": None,
            "sharp_skip_reason": "mock",
        }

    cache = _load_sharp_cache(cache_path)
    cached_odds: dict[str, dict[str, Any]] = cache.get("odds_by_match") or {}
    cached_fetched_at = cache.get("fetched_at")
    cached_remaining = cache.get("remaining_credits")

    if not force_sharp and cached_fetched_at:
        try:
            last_dt = datetime.fromisoformat(str(cached_fetched_at).replace("Z", "+00:00"))
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
            age_hours = (now - last_dt).total_seconds() / 3600.0
            if age_hours < ttl_hours:
                return (
                    {m["match_id"]: cached_odds[m["match_id"]] for m in matches if m["match_id"] in cached_odds},
                    {
                        "sharp_updated_at": cached_fetched_at,
                        "sharp_cache_reused": True,
                        "sharp_remaining_credits": cached_remaining,
                        "sharp_skip_reason": "ttl_valid",
                    },
                )
        except ValueError:
            pass

    if (
        not force_sharp
        and cached_remaining is not None
        and int(cached_remaining) < min_credits
    ):
        return (
            {m["match_id"]: cached_odds[m["match_id"]] for m in matches if m["match_id"] in cached_odds},
            {
                "sharp_updated_at": cached_fetched_at,
                "sharp_cache_reused": True,
                "sharp_remaining_credits": int(cached_remaining),
                "sharp_skip_reason": "low_credits",
            },
        )

    leagues_needed: set[str] = set()
    eligible_matches: list[dict[str, Any]] = []
    for m in matches:
        sport_key = TARGET_LEAGUE_KEYS.get(m.get("league", ""))
        if sport_key and is_within_fetch_window(m.get("kickoff_utc", ""), now):
            leagues_needed.add(sport_key)
            eligible_matches.append(m)

    if not leagues_needed:
        return (
            {m["match_id"]: cached_odds[m["match_id"]] for m in matches if m["match_id"] in cached_odds},
            {
                "sharp_updated_at": cached_fetched_at,
                "sharp_cache_reused": bool(cached_odds),
                "sharp_remaining_credits": cached_remaining,
                "sharp_skip_reason": "outside_window",
            },
        )

    events_by_sport: dict[str, list[dict[str, Any]]] = {}
    latest_remaining = cached_remaining
    latest_used = cache.get("used_credits")
    api_called = False

    for sport_key in sorted(leagues_needed):
        url = f"{ODDS_API_BASE}/{sport_key}/odds"
        params = {
            "apiKey": api_key,
            "regions": "eu",
            "markets": "h2h,spreads,totals",
            "bookmakers": "pinnacle",
            "oddsFormat": "decimal",
        }
        try:
            resp = requests.get(url, params=params, timeout=15)
            api_called = True
            rem = _parse_int_header(resp.headers, "x-requests-remaining")
            used = _parse_int_header(resp.headers, "x-requests-used")
            if rem is not None:
                latest_remaining = rem
            if used is not None:
                latest_used = used
            resp.raise_for_status()
            events_by_sport[sport_key] = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("The Odds API failed for %s: %s", sport_key, exc)
            events_by_sport[sport_key] = []

    sharp_map: dict[str, dict[str, Any]] = {}
    for m in eligible_matches:
        sport_key = TARGET_LEAGUE_KEYS[m["league"]]
        ev = match_api_event(m, events_by_sport.get(sport_key, []))
        if ev:
            parsed = _extract_pinnacle_markets(ev)
            if parsed:
                sharp_map[m["match_id"]] = parsed

    merged_cache_odds = {**cached_odds, **sharp_map}
    # Keep cache compact by retaining only current matches
    active_ids = {m["match_id"] for m in matches}
    trimmed_cache = {mid: val for mid, val in merged_cache_odds.items() if mid in active_ids}
    updated_ts = now_iso if api_called else cached_fetched_at

    if api_called:
        _save_sharp_cache(
            cache_path,
            {
                "fetched_at": updated_ts,
                "remaining_credits": latest_remaining,
                "used_credits": latest_used,
                "odds_by_match": trimmed_cache,
            },
        )

    final_map = {m["match_id"]: trimmed_cache[m["match_id"]] for m in matches if m["match_id"] in trimmed_cache}
    return final_map, {
        "sharp_updated_at": updated_ts,
        "sharp_cache_reused": False,
        "sharp_remaining_credits": latest_remaining,
        "sharp_skip_reason": None,
    }


def fetch_sharp_odds(
    matches: list[dict[str, Any]],
    use_mock: bool = False,
    now_utc: datetime | None = None,
    force_sharp: bool = False,
) -> dict[str, dict[str, Any]]:
    """Backward-compatible wrapper returning only sharp_map."""
    sharp_map, _ = fetch_sharp_odds_with_meta(
        matches,
        use_mock=use_mock,
        now_utc=now_utc,
        force_sharp=force_sharp,
    )
    return sharp_map
