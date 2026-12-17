"""Dedicated 3-league Pinnacle Asian Handicap (spreads) fetcher with on-demand & 6h TTL cache."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
from typing import Any

import requests

from src.mode1_odds.team_matcher import match_api_event, teams_match

logger = logging.getLogger(__name__)

ODDS_API_BASE = "https://api.the-odds-api.com/v4/sports"
SHARP_CACHE_PATH = Path("data/history/sharp_odds_cache.json")
DEFAULT_CACHE_TTL_HOURS = 6.0
DEFAULT_MIN_CREDITS = 50

DEFAULT_SHARP_LEAGUES = [
    "soccer_epl",
    "soccer_spain_la_liga",
    "soccer_germany_bundesliga",
]

# HKJC tournament display/normalized league names -> The Odds API sport keys
HKJC_TO_SPORT_KEY: dict[str, str] = {
    "epl": "soccer_epl",
    "english premier league": "soccer_epl",
    "premier league": "soccer_epl",
    "la liga": "soccer_spain_la_liga",
    "spanish division 1": "soccer_spain_la_liga",
    "spanish primera": "soccer_spain_la_liga",
    "spl": "soccer_spain_la_liga",
    "bundesliga": "soccer_germany_bundesliga",
    "german division 1": "soccer_germany_bundesliga",
    "german bundesliga": "soccer_germany_bundesliga",
    "gbl": "soccer_germany_bundesliga",
    "serie a": "soccer_italy_serie_a",
    "italian serie a": "soccer_italy_serie_a",
    "ligue 1": "soccer_france_ligue_one",
    "french division 1": "soccer_france_ligue_one",
    "ucl": "soccer_uefa_champs_league",
}

TARGET_LEAGUE_KEYS = {
    "EPL": "soccer_epl",
    "La Liga": "soccer_spain_la_liga",
    "Spanish Division 1": "soccer_spain_la_liga",
    "Bundesliga": "soccer_germany_bundesliga",
    "German Division 1": "soccer_germany_bundesliga",
}


def get_sharp_leagues() -> list[str]:
    """Read configured SHARP_LEAGUES env whitelist or default 3-league AH list."""
    raw = os.getenv("SHARP_LEAGUES", "").strip()
    if not raw:
        return list(DEFAULT_SHARP_LEAGUES)
    items = [part.strip() for part in raw.split(",") if part.strip()]
    return items or list(DEFAULT_SHARP_LEAGUES)


def normalize_hkjc_league_to_sport_key(league_name: str) -> str | None:
    """Map HKJC league label (e.g. 'Spanish Division 1', 'German Division 1') to Odds API key."""
    key = " ".join(str(league_name or "").strip().lower().split())
    if not key:
        return None
    if key in HKJC_TO_SPORT_KEY:
        return HKJC_TO_SPORT_KEY[key]
    if "spanish division 1" in key or "la liga" in key:
        return "soccer_spain_la_liga"
    if "german division 1" in key or "bundesliga" in key:
        return "soccer_germany_bundesliga"
    if key == "eng" or "premier league" in key:
        return "soccer_epl"
    return None


def _has_hkjc_ah(match: dict[str, Any]) -> bool:
    """Return True if HKJC match has a valid Asian Handicap (HDC) line."""
    ah = match.get("ah")
    if isinstance(ah, dict) and ah.get("line") is not None:
        return True
    return match.get("ah_line") is not None


def _get_mock_sharp_odds(matches: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Generate deterministic mock Pinnacle odds aligned with mock HKJC matches."""
    mock_catalog = {
        "HKJC_MOCK_001": {
            "source": "mock_pinnacle",
            "had": {"H": 1.76, "D": 3.85, "A": 4.65},
            "hilo": {"line": 2.5, "O": 1.86, "U": 2.02},
            "ou25": {"line": 2.5, "O": 1.86, "U": 2.02},
            "ah": {"line": -0.5, "home_point": -0.5, "away_point": 0.5, "H": 1.80, "A": 2.15},
        },
        "HKJC_MOCK_002": {
            "source": "mock_pinnacle",
            "had": {"H": 2.06, "D": 3.45, "A": 3.60},
            "hilo": {"line": 2.5, "O": 1.84, "U": 2.04},
            "ou25": {"line": 2.5, "O": 1.84, "U": 2.04},
            "ah": {"line": -0.25, "home_point": -0.25, "away_point": 0.25, "H": 1.88, "A": 2.02},
        },
        "HKJC_MOCK_003": {
            "source": "mock_pinnacle",
            "had": {"H": 2.18, "D": 3.35, "A": 3.30},
            "hilo": {"line": 2.5, "O": 1.90, "U": 1.96},
            "ou25": {"line": 2.5, "O": 1.90, "U": 1.96},
            "ah": {"line": -0.25, "home_point": -0.25, "away_point": 0.25, "H": 1.96, "A": 1.94},
        },
    }

    result: dict[str, dict[str, Any]] = {}
    for m in matches:
        mid = m["match_id"]
        if mid in mock_catalog:
            result[mid] = mock_catalog[mid]
        else:
            result[mid] = {
                "source": "mock_pinnacle",
                "had": m.get("had"),
                "hilo": m.get("hilo"),
                "ah": m.get("ah"),
            }
    return result


def _extract_pinnacle_markets(event: dict[str, Any]) -> dict[str, Any] | None:
    """Extract Pinnacle spreads (AH) and optional h2h/totals from an Odds API event."""
    bookmakers = event.get("bookmakers") or []
    pinnacle = next((b for b in bookmakers if b.get("key") == "pinnacle"), None)
    if not pinnacle:
        return None

    ev_home = str(event.get("home_team") or "")
    ev_away = str(event.get("away_team") or "")
    had: dict[str, float] | None = None
    hilo: dict[str, float] | None = None
    ah: dict[str, float] | None = None

    for market in pinnacle.get("markets") or []:
        key = market.get("key")
        outcomes = market.get("outcomes") or []
        if key == "spreads":
            h_out = next((o for o in outcomes if o.get("name") == ev_home), None)
            a_out = next((o for o in outcomes if o.get("name") == ev_away), None)
            if not h_out:
                h_out = next((o for o in outcomes if teams_match(str(o.get("name") or ""), ev_home)), None)
            if not a_out:
                a_out = next((o for o in outcomes if teams_match(str(o.get("name") or ""), ev_away)), None)
            if (
                h_out
                and a_out
                and h_out.get("price")
                and a_out.get("price")
                and h_out.get("point") is not None
                and a_out.get("point") is not None
            ):
                h_pt = round(float(h_out["point"]), 2)
                a_pt = round(float(a_out["point"]), 2)
                h_price = float(h_out["price"])
                a_price = float(a_out["price"])
                if abs(h_pt + a_pt) < 1e-6 and h_price > 1.0 and a_price > 1.0:
                    ah = {
                        "line": h_pt,
                        "home_point": h_pt,
                        "away_point": a_pt,
                        "H": h_price,
                        "A": a_price,
                    }
        elif key == "h2h":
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

    if not (ah or had or hilo):
        return None
    ou25 = hilo if (hilo and abs(float(hilo["line"]) - 2.5) < 1e-6) else None
    return {"source": "pinnacle", "ah": ah, "had": had, "hilo": hilo, "ou25": ou25}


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


def _is_ttl_fresh(fetched_at: str | None, now: datetime, ttl_hours: float) -> bool:
    if not fetched_at:
        return False
    try:
        last_dt = datetime.fromisoformat(str(fetched_at).replace("Z", "+00:00"))
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        age_hours = (now - last_dt).total_seconds() / 3600.0
        return age_hours < ttl_hours
    except ValueError:
        return False


def fetch_sharp_odds_with_meta(
    matches: list[dict[str, Any]],
    use_mock: bool = False,
    now_utc: datetime | None = None,
    force_sharp: bool = False,
    cache_path: Path = SHARP_CACHE_PATH,
    ttl_hours: float | None = None,
    min_credits: int | None = None,
    sharp_leagues: list[str] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Fetch 3-league Pinnacle spreads (AH) with on-demand gating & per-league 6h TTL cache."""
    now = now_utc or datetime.now(timezone.utc)
    now_iso = now.isoformat()
    api_key = os.getenv("ODDS_API_KEY", "").strip()
    allowed_leagues = sharp_leagues if sharp_leagues is not None else get_sharp_leagues()
    allowed_set = set(allowed_leagues)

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

    # Group HKJC matches with valid AH lines into allowed target leagues (On-Demand Gate)
    matches_by_league: dict[str, list[dict[str, Any]]] = {}
    for m in matches:
        sport_key = normalize_hkjc_league_to_sport_key(str(m.get("league") or ""))
        if sport_key and sport_key in allowed_set and _has_hkjc_ah(m):
            matches_by_league.setdefault(sport_key, []).append(m)
    active_leagues = sorted(matches_by_league.keys())

    if use_mock:
        return _get_mock_sharp_odds(matches), {
            "sharp_mode": "pinnacle_ah_3leagues",
            "sharp_active_leagues": active_leagues,
            "sharp_fetched_leagues": [],
            "sharp_updated_at": now_iso,
            "sharp_cache_reused": False,
            "sharp_remaining_credits": None,
            "sharp_skip_reason": "mock",
        }

    if not api_key or api_key.upper() == "MOCK":
        return {}, {
            "sharp_mode": "pinnacle_ah_3leagues",
            "sharp_active_leagues": active_leagues,
            "sharp_fetched_leagues": [],
            "sharp_updated_at": None,
            "sharp_cache_reused": False,
            "sharp_remaining_credits": None,
            "sharp_skip_reason": "no_api_key",
        }

    cache = _load_sharp_cache(cache_path)
    legacy_odds: dict[str, dict[str, Any]] = cache.get("odds_by_match") or {}
    legacy_fetched_at = cache.get("fetched_at")
    by_league: dict[str, dict[str, Any]] = dict(cache.get("by_league") or {})
    cached_remaining = cache.get("remaining_credits")
    latest_remaining = cached_remaining
    latest_used = cache.get("used_credits")

    if not active_leagues:
        return {}, {
            "sharp_mode": "pinnacle_ah_3leagues",
            "sharp_active_leagues": [],
            "sharp_fetched_leagues": [],
            "sharp_updated_at": legacy_fetched_at,
            "sharp_cache_reused": False,
            "sharp_remaining_credits": cached_remaining,
            "sharp_skip_reason": "no_active_ah_leagues",
        }

    final_map: dict[str, dict[str, Any]] = {}
    fetched_leagues: list[str] = []
    reused_leagues: list[str] = []
    skip_reasons: set[str] = set()
    api_called = False

    for sport_key in active_leagues:
        league_matches = matches_by_league[sport_key]
        lg_entry = dict(by_league.get(sport_key) or {})
        lg_fetched_at = lg_entry.get("fetched_at") or legacy_fetched_at
        lg_odds = dict(lg_entry.get("odds_by_match") or legacy_odds)

        if not force_sharp and _is_ttl_fresh(lg_fetched_at, now, ttl_hours):
            reused_leagues.append(sport_key)
            skip_reasons.add("ttl_valid")
            for m in league_matches:
                if m["match_id"] in lg_odds:
                    final_map[m["match_id"]] = lg_odds[m["match_id"]]
            continue

        if (
            not force_sharp
            and latest_remaining is not None
            and int(latest_remaining) < min_credits
        ):
            reused_leagues.append(sport_key)
            skip_reasons.add("low_credits")
            for m in league_matches:
                if m["match_id"] in lg_odds:
                    final_map[m["match_id"]] = lg_odds[m["match_id"]]
            continue

        url = f"{ODDS_API_BASE}/{sport_key}/odds"
        params = {
            "apiKey": api_key,
            "regions": "eu",
            "markets": "spreads",
            "bookmakers": "pinnacle",
            "oddsFormat": "decimal",
        }
        events: list[dict[str, Any]] = []
        try:
            resp = requests.get(url, params=params, timeout=15)
            api_called = True
            fetched_leagues.append(sport_key)
            rem = _parse_int_header(resp.headers, "x-requests-remaining")
            used = _parse_int_header(resp.headers, "x-requests-used")
            if rem is not None:
                latest_remaining = rem
            if used is not None:
                latest_used = used
            resp.raise_for_status()
            raw_json = resp.json()
            if isinstance(raw_json, list):
                events = raw_json
        except (requests.RequestException, ValueError) as exc:
            logger.warning("The Odds API failed for %s: %s", sport_key, exc)
            for m in league_matches:
                if m["match_id"] in lg_odds:
                    final_map[m["match_id"]] = lg_odds[m["match_id"]]
            continue

        fresh_odds: dict[str, dict[str, Any]] = {}
        for m in league_matches:
            ev = match_api_event(m, events)
            if ev:
                parsed = _extract_pinnacle_markets(ev)
                if parsed:
                    fresh_odds[m["match_id"]] = parsed
                    final_map[m["match_id"]] = parsed

        by_league[sport_key] = {
            "fetched_at": now_iso,
            "odds_by_match": fresh_odds,
        }

    # Merge top-level trimmed snapshot alongside per-league cache
    active_ids = {m["match_id"] for m in matches}
    merged_flat = {k: v for k, v in legacy_odds.items() if k in active_ids}
    for lg_key, lg_val in by_league.items():
        if lg_key in allowed_set:
            for mid, odds_obj in (lg_val.get("odds_by_match") or {}).items():
                if mid in active_ids:
                    merged_flat[mid] = odds_obj

    latest_ts = now_iso if api_called else legacy_fetched_at
    if not latest_ts:
        ts_list = [
            str(v.get("fetched_at"))
            for v in by_league.values()
            if isinstance(v, dict) and v.get("fetched_at")
        ]
        latest_ts = max(ts_list) if ts_list else None

    if api_called:
        _save_sharp_cache(
            cache_path,
            {
                "fetched_at": now_iso,
                "remaining_credits": latest_remaining,
                "used_credits": latest_used,
                "by_league": by_league,
                "odds_by_match": merged_flat,
            },
        )

    skip_reason: str | None = None
    if not api_called and skip_reasons:
        skip_reason = "low_credits" if "low_credits" in skip_reasons else sorted(skip_reasons)[0]

    return final_map, {
        "sharp_mode": "pinnacle_ah_3leagues",
        "sharp_active_leagues": active_leagues,
        "sharp_fetched_leagues": fetched_leagues,
        "sharp_updated_at": latest_ts,
        "sharp_cache_reused": bool(reused_leagues) and not api_called,
        "sharp_remaining_credits": latest_remaining,
        "sharp_skip_reason": skip_reason,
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
