"""Multi-source free reference odds fetchers (ESPN, Polymarket, Kalshi) & consensus fusion."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import requests

from src.mode1_odds.devig import american_to_decimal, devig_power_safe
from src.mode1_odds.team_matcher import kickoff_within_tolerance, teams_match

logger = logging.getLogger(__name__)

ESPN_SLUGS = [
    "eng.1",
    "esp.1",
    "ger.1",
    "ita.1",
    "fra.1",
    "eng.2",
    "ned.1",
    "por.1",
    "aus.1",
    "sau.1",
    "uefa.champions",
]
ESPN_SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"
POLYMARKET_EVENTS_URL = "https://gamma-api.polymarket.com/events"
KALSHI_MARKETS_URL = "https://api.elections.kalshi.com/trade-api/v2/markets"
KALSHI_SERIES = [
    "KXEPLGAME",
    "KXLALIGAGAME",
    "KXBUNDESLIGAGAME",
    "KXSERIEAGAME",
    "KXLIGUE1GAME",
]

SOURCE_WEIGHTS = {
    "odds_api": 0.50,
    "polymarket": 0.25,
    "kalshi": 0.15,
    "espn": 0.15,
}

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FootballEVLab/1.0)"}


def fetch_espn_odds() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch 1X2 & Total 2.5 odds from ESPN public scoreboard API (DraftKings provider)."""
    events_out: list[dict[str, Any]] = []
    leagues_ok: list[str] = []
    last_status: int | None = None
    errors: list[str] = []

    for slug in ESPN_SLUGS:
        url = ESPN_SCOREBOARD_URL.format(slug=slug)
        try:
            resp = requests.get(url, headers=_HEADERS, timeout=12)
            last_status = resp.status_code
            resp.raise_for_status()
            evs = resp.json().get("events") or []
            slug_hit = False
            for ev in evs:
                comp = (ev.get("competitions") or [{}])[0]
                state = str(((comp.get("status") or {}).get("type") or {}).get("state") or "").lower()
                if state == "post":
                    continue
                competitors = comp.get("competitors") or []
                home_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
                away_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
                odds_list = comp.get("odds") or []
                if not (home_c and away_c and odds_list and isinstance(odds_list[0], dict)):
                    continue

                o0 = odds_list[0]
                ml = o0.get("moneyline") or {}
                h_str = ((ml.get("home") or {}).get("close") or {}).get("odds") or ((ml.get("home") or {}).get("open") or {}).get("odds")
                d_str = ((ml.get("draw") or {}).get("close") or {}).get("odds") or ((ml.get("draw") or {}).get("open") or {}).get("odds")
                a_str = ((ml.get("away") or {}).get("close") or {}).get("odds") or ((ml.get("away") or {}).get("open") or {}).get("odds")
                dh, dd, da = american_to_decimal(h_str), american_to_decimal(d_str), american_to_decimal(a_str)
                if not (dh and dd and da and dh > 1.0 and dd > 1.0 and da > 1.0):
                    continue

                hilo_obj = None
                tot = o0.get("total") or {}
                ov_close = (tot.get("over") or {}).get("close") or {}
                un_close = (tot.get("under") or {}).get("close") or {}
                line_raw = str(ov_close.get("line") or "").lstrip("oOuU")
                ov_dec = american_to_decimal(ov_close.get("odds"))
                un_dec = american_to_decimal(un_close.get("odds"))
                try:
                    line_val = float(line_raw) if line_raw else None
                except ValueError:
                    line_val = None
                if line_val and ov_dec and un_dec and ov_dec > 1.0 and un_dec > 1.0:
                    hilo_obj = {"line": line_val, "O": ov_dec, "U": un_dec}

                events_out.append(
                    {
                        "source": "espn",
                        "league_slug": slug,
                        "home_team": str((home_c.get("team") or {}).get("displayName") or ""),
                        "away_team": str((away_c.get("team") or {}).get("displayName") or ""),
                        "kickoff_utc": str(ev.get("date") or ""),
                        "had": {"H": dh, "D": dd, "A": da},
                        "hilo": hilo_obj,
                    }
                )
                slug_hit = True
            if slug_hit:
                leagues_ok.append(slug)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{slug}: {exc}")

    return events_out, {
        "http_status": last_status,
        "leagues_covered": len(leagues_ok),
        "events_count": len(events_out),
        "error": "; ".join(errors[:3]) if errors and not events_out else None,
    }


def fetch_polymarket_odds(min_liquidity: float = 1000.0) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch 3-way soccer moneyline markets from Polymarket Gamma API."""
    events_out: list[dict[str, Any]] = []
    try:
        resp = requests.get(
            POLYMARKET_EVENTS_URL,
            params={
                "active": "true",
                "closed": "false",
                "tag_slug": "soccer",
                "order": "liquidity",
                "ascending": "false",
                "limit": 100,
            },
            headers=_HEADERS,
            timeout=15,
        )
        status = resp.status_code
        resp.raise_for_status()
        raw_events = resp.json()
    except Exception as exc:  # noqa: BLE001
        return [], {"http_status": None, "leagues_covered": 0, "events_count": 0, "error": str(exc)}

    for ev in raw_events if isinstance(raw_events, list) else []:
        title = str(ev.get("title") or "")
        if " vs" not in title.lower() or " - " in title:
            continue
        liq = float(ev.get("liquidity") or 0.0)
        if liq < min_liquidity:
            continue
        parts = re.split(r"\s+vs\.?\s+", title, maxsplit=1, flags=re.IGNORECASE)
        if len(parts) != 2:
            continue
        home_raw, away_raw = parts[0].strip(), parts[1].strip()

        ml_mkts = [
            m for m in (ev.get("markets") or [])
            if m.get("sportsMarketType") == "moneyline"
        ]
        if len(ml_mkts) != 3:
            continue

        p_h = p_d = p_a = None
        for m in ml_mkts:
            grp = str(m.get("groupItemTitle") or "").strip()
            try:
                prices = json.loads(m.get("outcomePrices") or "[]")
                p_yes = float(prices[0]) if prices else 0.0
            except (ValueError, TypeError, IndexError):
                continue
            if p_yes <= 0.01 or p_yes >= 0.99:
                continue
            if "draw" in grp.lower() or "tie" in grp.lower():
                p_d = p_yes
            elif teams_match(home_raw, grp):
                p_h = p_yes
            elif teams_match(away_raw, grp):
                p_a = p_yes

        if p_h and p_d and p_a and 0.85 <= (p_h + p_d + p_a) <= 1.15:
            events_out.append(
                {
                    "source": "polymarket",
                    "league_slug": "soccer",
                    "home_team": home_raw,
                    "away_team": away_raw,
                    "kickoff_utc": str(ev.get("endDate") or ""),
                    "had": {
                        "H": round(1.0 / p_h, 4),
                        "D": round(1.0 / p_d, 4),
                        "A": round(1.0 / p_a, 4),
                    },
                    "liquidity": round(liq, 0),
                }
            )

    return events_out, {
        "http_status": status,
        "leagues_covered": 1 if events_out else 0,
        "events_count": len(events_out),
        "error": None,
    }


def fetch_kalshi_odds() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch open soccer 3-way markets from Kalshi public v2 API."""
    events_out: list[dict[str, Any]] = []
    series_ok = 0
    last_status: int | None = None
    errors: list[str] = []

    for series in KALSHI_SERIES:
        try:
            resp = requests.get(
                KALSHI_MARKETS_URL,
                params={"series_ticker": series, "status": "open", "limit": 100},
                headers=_HEADERS,
                timeout=12,
            )
            last_status = resp.status_code
            resp.raise_for_status()
            mkts = resp.json().get("markets") or []
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{series}: {exc}")
            continue

        by_event: dict[str, list[dict[str, Any]]] = {}
        for m in mkts:
            et = str(m.get("event_ticker") or "")
            if et:
                by_event.setdefault(et, []).append(m)

        series_hit = False
        for et, items in by_event.items():
            if len(items) != 3:
                continue
            tie_m = next((x for x in items if str(x.get("yes_sub_title") or "").lower() in {"tie", "draw"}), None)
            team_ms = [x for x in items if x is not tie_m]
            if not tie_m or len(team_ms) != 2:
                continue

            probs: list[tuple[str, float]] = []
            valid = True
            for item in [team_ms[0], tie_m, team_ms[1]]:
                try:
                    bid = float(item.get("yes_bid_dollars") or 0.0)
                    ask = float(item.get("yes_ask_dollars") or 0.0)
                except (TypeError, ValueError):
                    valid = False
                    break
                if bid <= 0.0 or ask <= 0.0 or ask < bid or (ask - bid) > 0.15:
                    valid = False
                    break
                mid = (bid + ask) / 2.0
                probs.append((str(item.get("yes_sub_title") or ""), mid))

            if not valid or len(probs) != 3:
                continue
            p1, pd_val, p2 = probs[0][1], probs[1][1], probs[2][1]
            if not (0.85 <= (p1 + pd_val + p2) <= 1.15):
                continue

            events_out.append(
                {
                    "source": "kalshi",
                    "league_slug": series,
                    "home_team": probs[0][0],
                    "away_team": probs[2][0],
                    "kickoff_utc": str(items[0].get("expected_expiration_time") or ""),
                    "had": {
                        "H": round(1.0 / p1, 4),
                        "D": round(1.0 / pd_val, 4),
                        "A": round(1.0 / p2, 4),
                    },
                    "needs_order_align": True,
                }
            )
            series_hit = True
        if series_hit:
            series_ok += 1

    return events_out, {
        "http_status": last_status,
        "leagues_covered": series_ok,
        "events_count": len(events_out),
        "error": "; ".join(errors[:2]) if errors and not events_out else None,
    }


def _match_free_event(
    hkjc_match: dict[str, Any], free_events: list[dict[str, Any]]
) -> dict[str, Any] | None:
    hk_h = hkjc_match.get("home_team", "")
    hk_a = hkjc_match.get("away_team", "")
    hk_ko = hkjc_match.get("kickoff_utc", "")

    for ev in free_events:
        # Check kickoff within 180m (Polymarket/Kalshi endDate can lag kickoff by ~2h)
        if hk_ko and ev.get("kickoff_utc"):
            if not kickoff_within_tolerance(hk_ko, ev["kickoff_utc"], 240.0):
                continue
        if teams_match(hk_h, ev["home_team"]) and teams_match(hk_a, ev["away_team"]):
            return ev
        if ev.get("needs_order_align") and teams_match(hk_h, ev["away_team"]) and teams_match(hk_a, ev["home_team"]):
            had = ev["had"]
            return {**ev, "had": {"H": had["A"], "D": had["D"], "A": had["H"]}}
    return None


def build_consensus_sharp_map(
    hkjc_matches: list[dict[str, Any]],
    odds_api_map: dict[str, dict[str, Any]],
    use_mock: bool = False,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Fuse Odds API + ESPN + Polymarket + Kalshi into weighted consensus fair probs & odds."""
    if use_mock:
        out: dict[str, dict[str, Any]] = {}
        for mid, entry in odds_api_map.items():
            had = entry.get("had")
            fair_probs = None
            if had:
                pv = devig_power_safe([had["H"], had["D"], had["A"]])
                fair_probs = {"H": pv[0], "D": pv[1], "A": pv[2]}
            out[mid] = {
                **entry,
                "fair_probs_had": fair_probs,
                "ref_sources": [entry.get("source", "mock_pinnacle")],
            }
        return out, {"mode": "mock", "matched_matches": len(out)}

    espn_evs, espn_stat = fetch_espn_odds()
    poly_evs, poly_stat = fetch_polymarket_odds()
    kalshi_evs, kalshi_stat = fetch_kalshi_odds()

    consensus_map: dict[str, dict[str, Any]] = {}
    matched_count = 0

    for m in hkjc_matches:
        mid = m["match_id"]
        src_entries: list[tuple[str, dict[str, float], dict[str, Any] | None]] = []

        oa = odds_api_map.get(mid)
        if oa and oa.get("had"):
            src_entries.append(("odds_api", oa["had"], oa.get("hilo")))

        for src_name, ev_pool in (
            ("polymarket", poly_evs),
            ("kalshi", kalshi_evs),
            ("espn", espn_evs),
        ):
            hit = _match_free_event(m, ev_pool)
            if hit and hit.get("had"):
                src_entries.append((src_name, hit["had"], hit.get("hilo")))

        if not src_entries:
            continue

        matched_count += 1
        total_w = sum(SOURCE_WEIGHTS.get(name, 0.15) for name, _, _ in src_entries)
        prob_acc = {"H": 0.0, "D": 0.0, "A": 0.0}
        odds_acc = {"H": 0.0, "D": 0.0, "A": 0.0}
        sources_used: list[str] = []
        hilo_choice: dict[str, Any] | None = None

        for name, had, hilo in src_entries:
            w = SOURCE_WEIGHTS.get(name, 0.15) / total_w
            pv = devig_power_safe([had["H"], had["D"], had["A"]])
            for k, p in zip(("H", "D", "A"), pv):
                prob_acc[k] += w * float(p)
                odds_acc[k] += w * float(had[k])
            sources_used.append(name)
            if hilo_choice is None and hilo:
                hilo_choice = hilo
            elif name == "odds_api" and hilo:
                hilo_choice = hilo

        p_sum = sum(prob_acc.values()) or 1.0
        fair_probs = {k: prob_acc[k] / p_sum for k in ("H", "D", "A")}
        ref_odds = {k: round(odds_acc[k], 3) for k in ("H", "D", "A")}

        consensus_map[mid] = {
            "source": "+".join(sources_used),
            "ref_sources": sources_used,
            "had": ref_odds,
            "fair_probs_had": fair_probs,
            "hilo": hilo_choice,
        }

    diagnostics = {
        "matched_matches": matched_count,
        "espn": espn_stat,
        "polymarket": poly_stat,
        "kalshi": kalshi_stat,
    }
    return consensus_map, diagnostics
