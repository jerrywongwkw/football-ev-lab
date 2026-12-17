"""HKJC public GraphQL (whitelisted GET) football schedule and odds fetcher."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import logging
import time
from typing import Any
from urllib.parse import unquote_plus

import requests

try:
    from curl_cffi import requests as cffi_requests
except ImportError:  # pragma: no cover - fallback when curl_cffi is absent
    cffi_requests = None

logger = logging.getLogger(__name__)

POLITE_DELAY_SEC = 1.5
MAX_LOOKAHEAD_HOURS = 48.0
MATCH_LIST_POST_URL = "https://info.cld.hkjc.com/graphql/base/"

ALL_MATCH_LIST_URL = (
    "https://info.cld.hkjc.com/graphql/base-get/"
    "?query=query+allMatchList%7BtimeOffset%7Bfb%7Dmatches%3AmatchList%7Bid+frontEndId+"
    "matchDate+kickOffTime+status+updateAt+sequence+esIndicatorEnabled+"
    "homeTeam%7Bid+name_en+name_ch%7DawayTeam%7Bid+name_en+name_ch%7D"
    "tournament%7Bid+frontEndId+nameProfileId+sequence+isInteractiveServiceAvailable+"
    "code+name_en+name_ch%7DisInteractiveServiceAvailable+inplayDelay+"
    "venue%7Bcode+name_en+name_ch%7DtvChannels%7Bcode+name_en+name_ch%7D"
    "liveEvents%7Bid+code%7DfeatureStartTime+featureMatchSequence+"
    "poolInfo%7BnormalPools+inplayPools+sellingPools+ntsInfo+entInfo+definedPools+"
    "ngsInfo%7Bstr+name_en+name_ch+instNo%7DagsInfo%7Bstr+name_en+name_ch%7D%7D"
    "runningResult%7BhomeScore+awayScore+corner+homeCorner+awayCorner%7D"
    "runningResultExtra%7BhomeScore+awayScore+corner+homeCorner+awayCorner%7D"
    "adminOperation%7Bremark%7Btyp%7D%7D%7D%7D&variables=%7B%7D"
)

MATCH_LIST_BASE_URL = (
    "https://info.cld.hkjc.com/graphql/base-get/"
    "?query=query+matchList%28%24startIndex%3AInt%24endIndex%3AInt%24startDate%3AString"
    "%24endDate%3AString%24matchIds%3A%5BString%5D%24tournIds%3A%5BString%5D"
    "%24fbOddsTypes%3A%5BFBOddsType%5D%21%24fbOddsTypesM%3A%5BFBOddsType%5D%21"
    "%24inplayOnly%3ABoolean%24featuredMatchesOnly%3ABoolean%24frontEndIds%3A%5BString%5D"
    "%24earlySettlementOnly%3ABoolean%24showAllMatch%3ABoolean%29%7Bmatches%28"
    "startIndex%3A%24startIndex+endIndex%3A%24endIndex+startDate%3A%24startDate+"
    "endDate%3A%24endDate+matchIds%3A%24matchIds+tournIds%3A%24tournIds+"
    "fbOddsTypes%3A%24fbOddsTypesM+inplayOnly%3A%24inplayOnly+"
    "featuredMatchesOnly%3A%24featuredMatchesOnly+frontEndIds%3A%24frontEndIds+"
    "earlySettlementOnly%3A%24earlySettlementOnly+showAllMatch%3A%24showAllMatch%29%7B"
    "id+frontEndId+matchDate+kickOffTime+status+updateAt+sequence+esIndicatorEnabled+"
    "homeTeam%7Bid+name_en+name_ch%7DawayTeam%7Bid+name_en+name_ch%7D"
    "tournament%7Bid+frontEndId+nameProfileId+isInteractiveServiceAvailable+code+"
    "name_en+name_ch%7DisInteractiveServiceAvailable+inplayDelay+"
    "venue%7Bcode+name_en+name_ch%7DtvChannels%7Bcode+name_en+name_ch%7D"
    "liveEvents%7Bid+code%7DfeatureStartTime+featureMatchSequence+"
    "poolInfo%7BnormalPools+inplayPools+sellingPools+ntsInfo+entInfo+definedPools+"
    "ngsInfo%7Bstr+name_en+name_ch+instNo%7DagsInfo%7Bstr+name_en+name_ch%7D%7D"
    "runningResult%7BhomeScore+awayScore+corner+homeCorner+awayCorner%7D"
    "runningResultExtra%7BhomeScore+awayScore+corner+homeCorner+awayCorner%7D"
    "adminOperation%7Bremark%7Btyp%7D%7D"
    "foPools%28fbOddsTypes%3A%24fbOddsTypes%29%7Bid+status+oddsType+instNo+inplay+"
    "name_ch+name_en+updateAt+expectedSuspendDateTime+lines%7BlineId+status+"
    "condition+main+combinations%7BcombId+str+status+offerEarlySettlement+"
    "currentOdds+selections%7BselId+str+name_ch+name_en%7D%7D%7D%7D%7D%7D"
)

_BROWSER_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-HK,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    "Origin": "https://bet.hkjc.com",
    "Referer": "https://bet.hkjc.com/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
}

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
            "ou25": {"line": 2.5, "O": 1.82, "U": 1.98},
            "ah": {"line": -0.5, "H": 1.92, "A": 1.96},
        },
        {
            "match_id": "HKJC_MOCK_002",
            "league": "La Liga",
            "home_team": "Real Madrid",
            "away_team": "Atletico Madrid",
            "kickoff_utc": (now + timedelta(minutes=115)).isoformat(),
            "had": {"H": 2.02, "D": 3.40, "A": 3.45},
            "hilo": {"line": 2.5, "O": 1.95, "U": 1.85},
            "ou25": {"line": 2.5, "O": 1.95, "U": 1.85},
            "ah": {"line": -0.25, "H": 1.84, "A": 2.04},
        },
        {
            "match_id": "HKJC_MOCK_003",
            "league": "Serie A",
            "home_team": "Inter Milan",
            "away_team": "AC Milan",
            "kickoff_utc": (now + timedelta(hours=5)).isoformat(),
            "had": {"H": 2.15, "D": 3.30, "A": 3.20},
            "hilo": {"line": 2.5, "O": 1.88, "U": 1.92},
            "ou25": {"line": 2.5, "O": 1.88, "U": 1.92},
            "ah": {"line": -0.25, "H": 1.94, "A": 1.92},
        },
    ]


def _is_upcoming_pre_match(
    raw: dict[str, Any], now_utc: datetime, max_hours: float = MAX_LOOKAHEAD_HOURS
) -> bool:
    """Return True if match has not started and kicks off within next max_hours."""
    status = str(raw.get("status") or "").upper()
    if status in {"RESULTED", "INPLAY", "COMPLETED", "CANCELLED", "ABANDONED"}:
        return False
    kickoff_str = str(raw.get("kickOffTime") or "")
    try:
        ko = datetime.fromisoformat(kickoff_str.replace("Z", "+00:00"))
        if ko.tzinfo is None:
            ko = ko.replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    delta_hours = (ko - now_utc).total_seconds() / 3600.0
    return 0.0 <= delta_hours <= max_hours


def _select_hilo_line(lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Prefer main=True or condition=='2.5' line for HiLo market."""
    if not lines:
        return None
    for line in lines:
        if line.get("main") is True:
            return line
    for line in lines:
        if str(line.get("condition") or "").strip() == "2.5":
            return line
    return lines[0]


def _parse_condition(cond: Any) -> float | None:
    """Parse HiLo condition string (e.g. '2.5') to float; return None if split/invalid."""
    try:
        return float(str(cond).strip())
    except (TypeError, ValueError):
        return None


def parse_hkjc_ah_line(cond: Any) -> float | None:
    """Normalize HKJC HDC condition string (e.g. '[-0.5/-1]', '0.0/+0.5', '0') to home line float."""
    if cond is None:
        return None
    raw = str(cond).strip().lstrip("[").rstrip("]").replace(" ", "")
    if not raw:
        return None
    if "/" in raw:
        parts = raw.split("/", 1)
        try:
            a = float(parts[0])
            b = float(parts[1])
        except ValueError:
            return None
        if a < 0 and not parts[1].startswith(("+", "-")) and b > 0:
            b = -b
        return round((a + b) / 2.0, 2)
    try:
        return round(float(raw), 2)
    except ValueError:
        return None


def _extract_combos(line_obj: dict[str, Any]) -> dict[str, float]:
    combos: dict[str, float] = {}
    for c in line_obj.get("combinations") or []:
        key = c.get("str")
        odds_raw = c.get("currentOdds")
        if key and odds_raw:
            try:
                val = float(odds_raw)
                if val > 1.0:
                    combos[str(key)] = val
            except (TypeError, ValueError):
                continue
    return combos


def _parse_pool(pools: list[dict[str, Any]], pool_type: str) -> dict[str, Any] | None:
    """Extract HAD or main HIL odds from HKJC foPools structure."""
    for pool in pools or []:
        if pool.get("oddsType") != pool_type:
            continue
        lines = pool.get("lines") or []
        line_obj = _select_hilo_line(lines) if pool_type == "HIL" else (lines[0] if lines else None)
        if not line_obj:
            continue
        combos = _extract_combos(line_obj)
        if pool_type == "HAD" and {"H", "D", "A"} <= combos.keys():
            return {"H": combos["H"], "D": combos["D"], "A": combos["A"]}
        if pool_type == "HIL" and {"H", "L"} <= combos.keys():
            line_val = _parse_condition(line_obj.get("condition"))
            if line_val is None:
                continue
            return {"line": line_val, "O": combos["H"], "U": combos["L"]}
    return None


def _parse_ou25_pool(pools: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Extract exact 2.5 O/U line from HKJC HIL foPools (never mixes other goal lines)."""
    for pool in pools or []:
        if pool.get("oddsType") != "HIL":
            continue
        for line_obj in pool.get("lines") or []:
            line_val = _parse_condition(line_obj.get("condition"))
            if line_val is None or abs(line_val - 2.5) > 1e-6:
                continue
            combos = _extract_combos(line_obj)
            if {"H", "L"} <= combos.keys():
                return {"line": 2.5, "O": combos["H"], "U": combos["L"]}
    return None


def _parse_hdc_pool(pools: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Extract Asian Handicap (HDC) main line & Home/Away odds from HKJC foPools."""
    for pool in pools or []:
        if pool.get("oddsType") != "HDC":
            continue
        lines = pool.get("lines") or []
        ordered = sorted(lines, key=lambda ln: 0 if ln.get("main") is True else 1)
        for line_obj in ordered:
            line_val = parse_hkjc_ah_line(line_obj.get("condition"))
            if line_val is None:
                continue
            combos = _extract_combos(line_obj)
            if {"H", "A"} <= combos.keys():
                return {"line": line_val, "H": combos["H"], "A": combos["A"]}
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
        "home_team": str(home),
        "away_team": str(away),
        "kickoff_utc": str(kickoff),
        "had": _parse_pool(pools, "HAD"),
        "hilo": _parse_pool(pools, "HIL"),
        "ou25": _parse_ou25_pool(pools),
        "ah": _parse_hdc_pool(pools),
    }


def _get_json(url: str) -> dict[str, Any]:
    """Perform GET request using curl_cffi (Chrome TLS impersonation) or requests."""
    if cffi_requests is not None:
        resp = cffi_requests.get(
            url, headers=_BROWSER_HEADERS, impersonate="chrome", timeout=20
        )
        resp.raise_for_status()
        return resp.json()

    resp = requests.get(url, headers=_BROWSER_HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.json()


BATCH_SIZE = 20
_MATCH_LIST_QUERY = unquote_plus(MATCH_LIST_BASE_URL.split("query=", 1)[1])


def _post_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Perform POST request using curl_cffi (Chrome TLS impersonation) or requests."""
    headers = {**_BROWSER_HEADERS, "Content-Type": "application/json"}
    if cffi_requests is not None:
        resp = cffi_requests.post(
            url, json=payload, headers=headers, impersonate="chrome", timeout=20
        )
        resp.raise_for_status()
        return resp.json()

    resp = requests.post(url, json=payload, headers=headers, timeout=20)
    resp.raise_for_status()
    return resp.json()


def _fetch_odds_batch(match_ids: list[str]) -> list[dict[str, Any]]:
    """Fetch matchList with HAD, HIL, and HDC odds for a batch of matchIds."""
    variables = {
        "matchIds": match_ids,
        "fbOddsTypes": ["HAD", "HIL", "HDC"],
        "fbOddsTypesM": ["HAD", "HIL", "HDC"],
        "inplayOnly": False,
        "featuredMatchesOnly": False,
        "earlySettlementOnly": False,
        "showAllMatch": True,
    }
    payload = {
        "operationName": "matchList",
        "variables": variables,
        "query": _MATCH_LIST_QUERY,
    }
    data = _post_json(MATCH_LIST_POST_URL, payload)
    if data.get("errors") and not (data.get("data") or {}).get("matches"):
        raise ValueError(f"GraphQL errors: {data['errors']}")
    return (data.get("data") or {}).get("matches") or []


def fetch_hkjc_matches(
    use_mock: bool = False, now_utc: datetime | None = None
) -> list[dict[str, Any]]:
    """Fetch upcoming (next 48h) HKJC football matches with HAD and HiLo odds.

    Uses whitelisted GET endpoints with polite 1.5s delay and safe [] fallback.
    """
    now = now_utc or datetime.now(timezone.utc)
    if use_mock:
        return get_mock_hkjc_matches(now_utc=now)

    time.sleep(POLITE_DELAY_SEC)
    try:
        schedule_data = _get_json(ALL_MATCH_LIST_URL)
        all_matches = (schedule_data.get("data") or {}).get("matches") or []
    except Exception as exc:  # noqa: BLE001 - safe pipeline fallback
        logger.warning("HKJC allMatchList fetch failed: %s", exc)
        return []

    upcoming_ids = [
        str(m["id"])
        for m in all_matches
        if m.get("id") and _is_upcoming_pre_match(m, now)
    ]
    if not upcoming_ids:
        return []

    raw_with_odds: list[dict[str, Any]] = []
    for i in range(0, len(upcoming_ids), BATCH_SIZE):
        batch = upcoming_ids[i : i + BATCH_SIZE]
        time.sleep(POLITE_DELAY_SEC)
        try:
            raw_with_odds.extend(_fetch_odds_batch(batch))
        except Exception as exc:  # noqa: BLE001 - fallback to single-match queries
            logger.warning("HKJC batch odds fetch failed (%s), retrying single.", exc)
            for mid in batch:
                time.sleep(1.0)
                try:
                    raw_with_odds.extend(_fetch_odds_batch([mid]))
                except Exception as inner_exc:  # noqa: BLE001
                    logger.warning("HKJC match %s fetch failed: %s", mid, inner_exc)

    parsed: list[dict[str, Any]] = []
    for raw in raw_with_odds:
        item = _normalize_match(raw)
        if item and (item["had"] or item["hilo"] or item["ah"] or item["ou25"]):
            parsed.append(item)
    return parsed


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch HKJC football odds.")
    parser.add_argument("--mock", action="store_true", help="Use offline mock data.")
    args = parser.parse_args()
    matches = fetch_hkjc_matches(use_mock=args.mock)
    print(f"Fetched {len(matches)} HKJC matches (mock={args.mock}).")
    for m in matches[:3]:
        print(
            f"  - [{m['league']}] {m['home_team']} vs {m['away_team']} "
            f"| HAD={m['had']} | HiLo={m['hilo']}"
        )


if __name__ == "__main__":
    main()
