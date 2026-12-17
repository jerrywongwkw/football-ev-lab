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
    "pinnacle": 0.50,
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
                ou25_obj = None
                tot = o0.get("total") or {}
                for slot in ("close", "open"):
                    ov_slot = (tot.get("over") or {}).get(slot) or {}
                    un_slot = (tot.get("under") or {}).get(slot) or {}
                    line_raw = str(ov_slot.get("line") or "").lstrip("oOuU")
                    ov_dec = american_to_decimal(ov_slot.get("odds"))
                    un_dec = american_to_decimal(un_slot.get("odds"))
                    try:
                        line_val = float(line_raw) if line_raw else None
                    except ValueError:
                        line_val = None
                    if line_val is not None and ov_dec and un_dec and ov_dec > 1.0 and un_dec > 1.0:
                        if hilo_obj is None:
                            hilo_obj = {"line": line_val, "O": ov_dec, "U": un_dec}
                        if abs(line_val - 2.5) < 1e-6 and ou25_obj is None:
                            ou25_obj = {"line": 2.5, "O": ov_dec, "U": un_dec}

                ah_obj = None
                ps = o0.get("pointSpread") or {}
                ps_h_slot = (ps.get("home") or {}).get("close") or (ps.get("home") or {}).get("open") or {}
                ps_a_slot = (ps.get("away") or {}).get("close") or (ps.get("away") or {}).get("open") or {}
                try:
                    ah_line_val = float(ps_h_slot.get("line")) if ps_h_slot.get("line") not in (None, "") else None
                except (TypeError, ValueError):
                    ah_line_val = None
                ah_h_dec = american_to_decimal(ps_h_slot.get("odds"))
                ah_a_dec = american_to_decimal(ps_a_slot.get("odds"))
                if ah_line_val is not None and ah_h_dec and ah_a_dec and ah_h_dec > 1.0 and ah_a_dec > 1.0:
                    ah_obj = {"line": round(ah_line_val, 2), "H": ah_h_dec, "A": ah_a_dec}

                events_out.append(
                    {
                        "source": "espn",
                        "league_slug": slug,
                        "home_team": str((home_c.get("team") or {}).get("displayName") or ""),
                        "away_team": str((away_c.get("team") or {}).get("displayName") or ""),
                        "kickoff_utc": str(ev.get("date") or ""),
                        "had": {"H": dh, "D": dd, "A": da},
                        "hilo": hilo_obj,
                        "ou25": ou25_obj,
                        "ah": ah_obj,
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


def _fuse_two_way(
    items: list[tuple[str, dict[str, float]]],
    keys: tuple[str, str],
) -> tuple[dict[str, float], dict[str, float], list[str]]:
    total_w = sum(SOURCE_WEIGHTS.get(name, 0.15) for name, _ in items) or 1.0
    prob_acc = {keys[0]: 0.0, keys[1]: 0.0}
    odds_acc = {keys[0]: 0.0, keys[1]: 0.0}
    srcs: list[str] = []
    for name, mkt in items:
        w = SOURCE_WEIGHTS.get(name, 0.15) / total_w
        pv = devig_power_safe([mkt[keys[0]], mkt[keys[1]]])
        for k, p in zip(keys, pv):
            prob_acc[k] += w * float(p)
            odds_acc[k] += w * float(mkt[k])
        srcs.append(name)
    p_sum = sum(prob_acc.values()) or 1.0
    return (
        {k: prob_acc[k] / p_sum for k in keys},
        {k: round(odds_acc[k], 3) for k in keys},
        srcs,
    )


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
            ah = entry.get("ah")
            fair_ah = None
            if ah:
                pv_ah = devig_power_safe([ah["H"], ah["A"]])
                fair_ah = {"H": pv_ah[0], "A": pv_ah[1]}
            ou25 = entry.get("ou25") or (
                entry.get("hilo") if entry.get("hilo") and abs(float(entry["hilo"].get("line") or 0) - 2.5) < 1e-6 else None
            )
            fair_ou = None
            if ou25:
                pv_ou = devig_power_safe([ou25["O"], ou25["U"]])
                fair_ou = {"O": pv_ou[0], "U": pv_ou[1]}
            src_name = entry.get("source", "mock_pinnacle")
            out[mid] = {
                **entry,
                "fair_probs_had": fair_probs,
                "fair_probs_ah": fair_ah,
                "fair_probs_ou": fair_ou,
                "ref_sources": [src_name],
                "ah_ref_sources": [src_name] if ah else [],
                "ou_ref_sources": [src_name] if ou25 else [],
            }
        return out, {"mode": "mock", "matched_matches": len(out)}

    espn_evs, espn_stat = fetch_espn_odds()
    poly_evs, poly_stat = fetch_polymarket_odds()
    kalshi_evs, kalshi_stat = fetch_kalshi_odds()

    consensus_map: dict[str, dict[str, Any]] = {}
    matched_count = 0

    for m in hkjc_matches:
        mid = m["match_id"]
        raw_hits: list[tuple[str, dict[str, Any]]] = []

        oa = odds_api_map.get(mid)
        if oa:
            oa_name = "pinnacle" if oa.get("source") == "pinnacle" else "odds_api"
            raw_hits.append((oa_name, oa))

        for src_name, ev_pool in (
            ("polymarket", poly_evs),
            ("kalshi", kalshi_evs),
            ("espn", espn_evs),
        ):
            hit = _match_free_event(m, ev_pool)
            if hit:
                raw_hits.append((src_name, hit))

        if not raw_hits:
            continue

        matched_count += 1
        had_entries = [(n, h["had"]) for n, h in raw_hits if h.get("had")]
        fair_probs_had: dict[str, float] | None = None
        ref_had: dict[str, float] | None = None
        had_sources: list[str] = []
        if had_entries:
            total_w = sum(SOURCE_WEIGHTS.get(name, 0.15) for name, _ in had_entries) or 1.0
            prob_acc = {"H": 0.0, "D": 0.0, "A": 0.0}
            odds_acc = {"H": 0.0, "D": 0.0, "A": 0.0}
            for name, had in had_entries:
                w = SOURCE_WEIGHTS.get(name, 0.15) / total_w
                pv = devig_power_safe([had["H"], had["D"], had["A"]])
                for k, p in zip(("H", "D", "A"), pv):
                    prob_acc[k] += w * float(p)
                    odds_acc[k] += w * float(had[k])
                had_sources.append(name)
            p_sum = sum(prob_acc.values()) or 1.0
            fair_probs_had = {k: prob_acc[k] / p_sum for k in ("H", "D", "A")}
            ref_had = {k: round(odds_acc[k], 3) for k in ("H", "D", "A")}

        # Exact line matching for Asian Handicap
        hk_ah = m.get("ah")
        ah_entries: list[tuple[str, dict[str, float]]] = []
        if hk_ah and hk_ah.get("line") is not None:
            hk_ah_line = float(hk_ah["line"])
            for name, h in raw_hits:
                r_ah = h.get("ah")
                if r_ah and r_ah.get("line") is not None and abs(float(r_ah["line"]) - hk_ah_line) < 1e-6:
                    ah_entries.append((name, r_ah))
        fair_probs_ah: dict[str, float] | None = None
        ref_ah: dict[str, Any] | None = None
        ah_sources: list[str] = []
        if ah_entries and hk_ah:
            fair_probs_ah, ah_odds, ah_sources = _fuse_two_way(ah_entries, ("H", "A"))
            ref_ah = {"line": float(hk_ah["line"]), **ah_odds}

        # Exact 2.5 line matching for Over/Under 2.5
        hk_ou25 = m.get("ou25") or (
            m.get("hilo") if m.get("hilo") and abs(float(m["hilo"].get("line") or 0) - 2.5) < 1e-6 else None
        )
        ou_entries: list[tuple[str, dict[str, float]]] = []
        if hk_ou25:
            for name, h in raw_hits:
                r_ou = h.get("ou25") or (
                    h.get("hilo") if h.get("hilo") and abs(float(h["hilo"].get("line") or 0) - 2.5) < 1e-6 else None
                )
                if r_ou:
                    ou_entries.append((name, r_ou))
        fair_probs_ou: dict[str, float] | None = None
        ref_ou: dict[str, Any] | None = None
        ou_sources: list[str] = []
        if ou_entries:
            fair_probs_ou, ou_odds, ou_sources = _fuse_two_way(ou_entries, ("O", "U"))
            ref_ou = {"line": 2.5, **ou_odds}

        hilo_choice = next((h["hilo"] for n, h in raw_hits if n in ("pinnacle", "odds_api") and h.get("hilo")), None)
        if hilo_choice is None:
            hilo_choice = next((h["hilo"] for _, h in raw_hits if h.get("hilo")), None)

        consensus_map[mid] = {
            "source": "+".join(had_sources or ah_sources or ou_sources),
            "ref_sources": had_sources,
            "had": ref_had,
            "fair_probs_had": fair_probs_had,
            "hilo": hilo_choice,
            "ah": ref_ah,
            "fair_probs_ah": fair_probs_ah,
            "ah_ref_sources": ah_sources,
            "ou25": ref_ou,
            "fair_probs_ou": fair_probs_ou,
            "ou_ref_sources": ou_sources,
        }

    diagnostics = {
        "matched_matches": matched_count,
        "espn": espn_stat,
        "polymarket": poly_stat,
        "kalshi": kalshi_stat,
    }
    return consensus_map, diagnostics
