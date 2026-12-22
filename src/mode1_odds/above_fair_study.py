"""Mode 1 'HKJC > Fair Odds (EV > 0%)' full-sample empirical study & ledger backfill."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import logging
from pathlib import Path
import subprocess
from typing import Any

import pandas as pd
import requests

from src.common.devig import calc_clv, devig_power
from src.common.match_db import (
    DEFAULT_DB_DIR,
    LEDGER_FILES,
    RESULTS_CSV,
    _build_result_row,
    _parse_fd_date,
    _pick_first_float,
    _read_csv_dicts,
    _safe_float,
    make_match_key,
    settle_all_ledgers,
    settle_asian_handicap,
    sync_results_from_football_data,
    upsert_ledger_entries,
    upsert_match_results,
)
from src.common.report_exporter import (
    DEFAULT_REPORT_DIR,
    ensure_report_readme,
    export_db_settlement_report,
)
from src.mode1_odds.team_matcher import normalize_team_name, teams_match

logger = logging.getLogger(__name__)

DEFAULT_START_DATE = "2026-12-17"
DEFAULT_END_DATE = "2026-12-22"
STUDY_JSON_PATH = Path("data/history/mode1_above_fair_study.json")
SIGNALS_LOG_PATH = Path("data/history/signals_log.json")
SNAPSHOTS_DIR = Path("data/snapshots")
ESPN_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"
FD_BASE_URL = "https://www.football-data.co.uk/mmz4281"
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FootballEVLab/1.0)"}

# Mapping from HKJC / study league labels to (football-data code, espn slug)
STUDY_LEAGUE_SOURCES: dict[str, tuple[str | None, str | None]] = {
    "EPL": ("E0", "eng.1"),
    "Spanish Division 1": ("SP1", "esp.1"),
    "La Liga": ("SP1", "esp.1"),
    "German Division 1": ("D1", "ger.1"),
    "Bundesliga": ("D1", "ger.1"),
    "Dutch Division 1": ("N1", "ned.1"),
    "Portuguese Premier": ("P1", "por.1"),
    "A-League Men": (None, "aus.1"),
}

# Extra team aliases seen across HKJC, ESPN, and football-data for non-EPL leagues
EXTRA_TEAM_ALIASES: dict[str, str] = {
    "bilbao": "athletic bilbao",
    "athletic club": "athletic bilbao",
    "ath bilbao": "athletic bilbao",
    "betis": "real betis",
    "vallecano": "rayo vallecano",
    "alaves": "alaves",
    "cf elche": "elche",
    "elversberg": "elversberg",
    "sv elversberg": "elversberg",
    "hamburg": "hamburg",
    "hamburg sv": "hamburg",
    "dortmund": "borussia dortmund",
    "rb leipzig": "rb leipzig",
    "casa pia ac": "casa pia",
    "casa pia": "casa pia",
    "alverca": "alverca",
    "gil vicente": "gil vicente",
    "malaga": "malaga",
    "málaga": "malaga",
    "alavés": "alaves",
    "wellington phoenix": "wellington phoenix",
    "auckland fc": "auckland fc",
    "fortuna sittard": "fortuna sittard",
    "sparta rotterdam": "sparta rotterdam",
    "hull city": "hull city",
    "hull": "hull city",
    "coventry city": "coventry city",
    "coventry": "coventry city",
}

STUDY_CSV_HEADERS = [
    "開賽日期",
    "聯賽",
    "主隊",
    "客隊",
    "盤口",
    "方向",
    "盤口線",
    "快照觸發次數",
    "口徑A_首見時間UTC",
    "口徑A_馬會賠率",
    "口徑A_公平賠率",
    "口徑A_EV%",
    "口徑B_臨場時間UTC",
    "口徑B_馬會賠率",
    "口徑B_公平賠率",
    "口徑B_EV%",
    "Peak_馬會賠率",
    "Peak_EV%",
    "收盤公平賠率",
    "口徑A_CLV%",
    "口徑B_CLV%",
    "參考來源",
    "實際比分",
    "狀態",
    "口徑A_結果",
    "口徑A_損益(unit)",
    "口徑B_結果",
    "口徑B_損益(unit)",
    "Peak_損益(unit)",
]


def _canon_team(name: str) -> str:
    norm = normalize_team_name(name)
    return EXTRA_TEAM_ALIASES.get(norm, norm)


def _study_teams_match(a: str, b: str) -> bool:
    if teams_match(a, b):
        return True
    ca, cb = _canon_team(a), _canon_team(b)
    if ca == cb:
        return True
    return ca in cb or cb in ca


def _date_range_strings(start_date: str, end_date: str) -> list[str]:
    d0 = datetime.strptime(start_date[:10], "%Y-%m-%d")
    d1 = datetime.strptime(end_date[:10], "%Y-%m-%d")
    out: list[str] = []
    cur = d0
    while cur <= d1:
        out.append(cur.strftime("%Y-%m-%d"))
        cur += timedelta(days=1)
    return out


def _date_close(d1: str, d2: str, max_days: int = 2) -> bool:
    try:
        dt1 = datetime.strptime(d1[:10], "%Y-%m-%d")
        dt2 = datetime.strptime(d2[:10], "%Y-%m-%d")
        return abs((dt1 - dt2).days) <= max_days
    except ValueError:
        return False


def _parse_iso_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    raw = str(s).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def inspect_snapshots_coverage(
    start_date: str = DEFAULT_START_DATE,
    end_date: str = DEFAULT_END_DATE,
    snapshots_dir: Path = SNAPSHOTS_DIR,
) -> dict[str, Any]:
    """Inventory daily snapshot files and entry counts over [start_date, end_date]."""
    expected_dates = _date_range_strings(start_date, end_date)
    per_day: dict[str, int] = {}
    missing_dates: list[str] = []
    for d in expected_dates:
        fp = snapshots_dir / f"{d}.json"
        if fp.exists():
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                per_day[d] = len(data) if isinstance(data, list) else 1
            except Exception:  # noqa: BLE001
                per_day[d] = 0
        else:
            missing_dates.append(d)
    return {
        "start_date": start_date,
        "end_date": end_date,
        "expected_days": len(expected_dates),
        "available_days": len(per_day),
        "missing_dates": missing_dates,
        "entries_by_day": per_day,
    }


def _extract_match_market_obs(
    d: dict[str, Any], ts_iso: str
) -> tuple[list[dict[str, Any]], dict[tuple[str, str, str, str, str, str], tuple[str, float]]]:
    """Extract all EV > 0% observations and pre-kickoff fair-odds snapshots from one dashboard JSON."""
    obs_list: list[dict[str, Any]] = []
    fair_map: dict[tuple[str, str, str, str, str, str], tuple[str, float]] = {}
    ts_dt = _parse_iso_dt(ts_iso)

    for m in d.get("matches") or []:
        ko = str(m.get("kickoff_utc") or "")
        ko_date = ko[:10]
        ko_dt = _parse_iso_dt(ko)
        # Only count pre-kickoff observations (allow small 10m clock buffer)
        if ts_dt and ko_dt and ts_dt > ko_dt + timedelta(minutes=10):
            continue

        lg = str(m.get("league") or "")
        ht = str(m.get("home_team") or "")
        at = str(m.get("away_team") or "")
        if not (ko_date and ht and at):
            continue

        # 1X2
        ev1 = m.get("ev_1x2") or {}
        hk1 = m.get("hkjc_1x2") or {}
        fr1 = m.get("fair_1x2") or {}
        if isinstance(fr1, dict):
            for side, f_val in fr1.items():
                fv = _safe_float(f_val)
                if fv and fv > 1.0:
                    fair_map[(ko_date, _canon_team(ht), _canon_team(at), "1X2", str(side).upper(), "")] = (ts_iso, fv)
        if isinstance(ev1, dict):
            for side, ev_val in ev1.items():
                ev = _safe_float(ev_val)
                ho = _safe_float(hk1.get(side))
                fo = _safe_float(fr1.get(side))
                if ev is not None and ev > 0.0 and ho and ho > 1.0 and fo and fo > 1.0:
                    obs_list.append(
                        {
                            "timestamp": ts_iso,
                            "kickoff_utc": ko,
                            "match_date": ko_date,
                            "league": lg,
                            "home_team": ht,
                            "away_team": at,
                            "market": "1X2",
                            "selection": str(side).upper(),
                            "line": "",
                            "hkjc_odds": ho,
                            "fair_odds": fo,
                            "ev_pct": round(ev, 2),
                            "ref_sources": m.get("ref_sources") or [],
                        }
                    )

        # AH
        evah = m.get("ev_ah") or []
        hkah = m.get("hkjc_ah") or []
        frah = m.get("fair_ah") or []
        ah_line = _safe_float(m.get("ah_line"))
        ah_line_str = "" if ah_line is None else str(round(ah_line, 2))
        if ah_line is not None and isinstance(frah, list) and len(frah) == 2:
            for idx, side in enumerate(("H", "A")):
                fv = _safe_float(frah[idx])
                if fv and fv > 1.0:
                    fair_map[(ko_date, _canon_team(ht), _canon_team(at), "AH", side, ah_line_str)] = (ts_iso, fv)
        if ah_line is not None and isinstance(evah, list) and len(evah) == 2:
            for idx, side in enumerate(("H", "A")):
                ev = _safe_float(evah[idx])
                ho = _safe_float(hkah[idx]) if isinstance(hkah, list) and len(hkah) == 2 else None
                fo = _safe_float(frah[idx]) if isinstance(frah, list) and len(frah) == 2 else None
                if ev is not None and ev > 0.0 and ho and ho > 1.0 and fo and fo > 1.0:
                    obs_list.append(
                        {
                            "timestamp": ts_iso,
                            "kickoff_utc": ko,
                            "match_date": ko_date,
                            "league": lg,
                            "home_team": ht,
                            "away_team": at,
                            "market": "AH",
                            "selection": side,
                            "line": ah_line_str,
                            "hkjc_odds": ho,
                            "fair_odds": fo,
                            "ev_pct": round(ev, 2),
                            "ref_sources": m.get("ah_ref_sources") or [],
                        }
                    )

        # O/U 2.5
        evou = m.get("ev_ou") or []
        hkou = m.get("hkjc_ou") or []
        frou = m.get("fair_ou") or []
        ou_line = _safe_float(m.get("ou_line")) or 2.5
        ou_line_str = str(round(ou_line, 2))
        if isinstance(frou, list) and len(frou) == 2:
            for idx, side in enumerate(("O", "U")):
                fv = _safe_float(frou[idx])
                if fv and fv > 1.0:
                    fair_map[(ko_date, _canon_team(ht), _canon_team(at), "OU25", side, ou_line_str)] = (ts_iso, fv)
        if isinstance(evou, list) and len(evou) == 2:
            for idx, side in enumerate(("O", "U")):
                ev = _safe_float(evou[idx])
                ho = _safe_float(hkou[idx]) if isinstance(hkou, list) and len(hkou) == 2 else None
                fo = _safe_float(frou[idx]) if isinstance(frou, list) and len(frou) == 2 else None
                if ev is not None and ev > 0.0 and ho and ho > 1.0 and fo and fo > 1.0:
                    obs_list.append(
                        {
                            "timestamp": ts_iso,
                            "kickoff_utc": ko,
                            "match_date": ko_date,
                            "league": lg,
                            "home_team": ht,
                            "away_team": at,
                            "market": "OU25",
                            "selection": side,
                            "line": ou_line_str,
                            "hkjc_odds": ho,
                            "fair_odds": fo,
                            "ev_pct": round(ev, 2),
                            "ref_sources": m.get("ou_ref_sources") or [],
                        }
                    )

    return obs_list, fair_map


def collect_above_fair_observations_from_git(
    start_date: str = DEFAULT_START_DATE,
    end_date: str = DEFAULT_END_DATE,
    git_ref: str = "HEAD",
    signals_log_path: Path = SIGNALS_LOG_PATH,
) -> tuple[list[dict[str, Any]], dict[tuple[str, str, str, str, str, str], float], int]:
    """Read historical dashboard_live.json commits in [start_date, end_date] chronologically."""
    since_arg = f"{start_date}T00:00:00+08:00"
    until_arg = f"{end_date}T23:59:59+08:00"
    proc = subprocess.run(
        [
            "git",
            "log",
            git_ref,
            f"--since={since_arg}",
            f"--until={until_arg}",
            "--reverse",
            "--pretty=format:%H|%aI",
            "--",
            "public/data/dashboard_live.json",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    commits = [
        ln.split("|", 1) for ln in proc.stdout.splitlines() if "|" in ln
    ]

    all_obs: list[dict[str, Any]] = []
    latest_fair: dict[tuple[str, str, str, str, str, str], float] = {}
    scanned_commits = 0

    for sha, commit_dt in commits:
        show_p = subprocess.run(
            ["git", "show", f"{sha}:public/data/dashboard_live.json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if show_p.returncode != 0:
            continue
        try:
            d = json.loads(show_p.stdout)
        except Exception:  # noqa: BLE001
            continue
        if str(d.get("mode") or "").upper() == "MOCK":
            continue
        scanned_commits += 1
        ts_iso = str(d.get("updated_at") or commit_dt)
        obs, fairs = _extract_match_market_obs(d, ts_iso)
        all_obs.extend(obs)
        for fk, (_, fval) in fairs.items():
            latest_fair[fk] = fval

    # Also cross-check signals_log.json for any logged positive-EV signal not yet seen
    if signals_log_path.exists():
        try:
            sigs = json.loads(signals_log_path.read_text(encoding="utf-8"))
            seen_keys = {
                (
                    o["match_date"],
                    _canon_team(o["home_team"]),
                    _canon_team(o["away_team"]),
                    o["market"],
                    o["selection"],
                    str(o["line"]),
                )
                for o in all_obs
            }
            for s in sigs if isinstance(sigs, list) else []:
                ko = str(s.get("kickoff_utc") or "")
                md = ko[:10]
                if not (start_date <= md <= end_date):
                    continue
                mkt_raw = str(s.get("market") or "").upper()
                mkt = "1X2" if mkt_raw in {"HAD", "1X2"} else ("OU25" if mkt_raw in {"HILO", "OU25"} else mkt_raw)
                sel = str(s.get("selection") or "").upper()
                line = "2.5" if mkt == "OU25" else str(s.get("line") or "")
                ho = _safe_float(s.get("hkjc_odds"))
                ev = _safe_float(s.get("ev_pct"))
                tp = _safe_float(s.get("true_prob_pct"))
                fo = round(100.0 / tp, 3) if tp and tp > 0 else (round(ho / (1.0 + ev / 100.0), 3) if ho and ev else None)
                k = (md, _canon_team(s.get("home_team", "")), _canon_team(s.get("away_team", "")), mkt, sel, line)
                if k not in seen_keys and ho and fo and ev and ev > 0:
                    all_obs.append(
                        {
                            "timestamp": str(s.get("logged_at") or ko),
                            "kickoff_utc": ko,
                            "match_date": md,
                            "league": str(s.get("league") or ""),
                            "home_team": str(s.get("home_team") or ""),
                            "away_team": str(s.get("away_team") or ""),
                            "market": mkt,
                            "selection": sel,
                            "line": line,
                            "hkjc_odds": ho,
                            "fair_odds": fo,
                            "ev_pct": round(ev, 2),
                            "ref_sources": ["signals_log"],
                        }
                    )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed reading signals_log.json: %s", exc)

    return all_obs, latest_fair, scanned_commits


def deduplicate_above_fair_opportunities(
    observations: list[dict[str, Any]],
    closing_fair_map: dict[tuple[str, str, str, str, str, str], float] | None = None,
) -> list[dict[str, Any]]:
    """Group EV > 0% observations into unique opportunities with First-Seen, Last-Seen, and Peak-EV."""
    grouped: dict[tuple[str, str, str, str, str, str], list[dict[str, Any]]] = {}
    for o in observations:
        key = (
            o["match_date"],
            _canon_team(o["home_team"]),
            _canon_team(o["away_team"]),
            o["market"],
            o["selection"],
            str(o["line"]),
        )
        grouped.setdefault(key, []).append(o)

    closing_map = closing_fair_map or {}
    opps: list[dict[str, Any]] = []
    for key, obs in sorted(grouped.items()):
        obs_sorted = sorted(obs, key=lambda x: str(x["timestamp"]))
        first = obs_sorted[0]
        last = obs_sorted[-1]
        peak = max(obs_sorted, key=lambda x: (float(x["ev_pct"]), float(x["hkjc_odds"])))
        close_fair = closing_map.get(key) or last["fair_odds"]

        clv_first = (
            round(calc_clv(float(first["hkjc_odds"]), float(close_fair)) * 100.0, 2)
            if close_fair and close_fair > 1.0
            else None
        )
        clv_last = (
            round(calc_clv(float(last["hkjc_odds"]), float(close_fair)) * 100.0, 2)
            if close_fair and close_fair > 1.0
            else None
        )

        opps.append(
            {
                "match_date": first["match_date"],
                "kickoff_utc": first.get("kickoff_utc") or "",
                "league": first["league"],
                "home_team": first["home_team"],
                "away_team": first["away_team"],
                "market": first["market"],
                "selection": first["selection"],
                "line": first["line"],
                "trigger_count": len(obs_sorted),
                "first_seen": {
                    "timestamp": first["timestamp"],
                    "hkjc_odds": round(float(first["hkjc_odds"]), 3),
                    "fair_odds": round(float(first["fair_odds"]), 3),
                    "ev_pct": round(float(first["ev_pct"]), 2),
                    "clv_pct": clv_first,
                },
                "last_seen": {
                    "timestamp": last["timestamp"],
                    "hkjc_odds": round(float(last["hkjc_odds"]), 3),
                    "fair_odds": round(float(last["fair_odds"]), 3),
                    "ev_pct": round(float(last["ev_pct"]), 2),
                    "clv_pct": clv_last,
                },
                "peak_ev": {
                    "timestamp": peak["timestamp"],
                    "hkjc_odds": round(float(peak["hkjc_odds"]), 3),
                    "fair_odds": round(float(peak["fair_odds"]), 3),
                    "ev_pct": round(float(peak["ev_pct"]), 2),
                },
                "close_fair_odds": round(float(close_fair), 3) if close_fair else None,
                "ref_sources": sorted({s for o in obs_sorted for s in (o.get("ref_sources") or [])}),
            }
        )
    return opps


def settle_opportunity_bet(
    market: str,
    selection: str,
    line: Any,
    odds: float,
    home_goals: int,
    away_goals: int,
    stake: float = 1.0,
) -> tuple[str, float]:
    """Settle a 1X2, O/U 2.5, or Asian Handicap flat-stake bet."""
    mkt = str(market).upper()
    sel = str(selection).upper()
    if mkt in {"1X2", "HAD"}:
        actual = "H" if home_goals > away_goals else ("D" if home_goals == away_goals else "A")
        won = sel == actual
        return ("WIN", round(stake * (odds - 1.0), 4)) if won else ("LOSS", round(-stake, 4))
    if mkt in {"OU25", "HILO"}:
        line_val = _safe_float(line) or 2.5
        tot = home_goals + away_goals
        if tot > line_val + 1e-9:
            won = sel in {"O", "OVER"}
            return ("WIN", round(stake * (odds - 1.0), 4)) if won else ("LOSS", round(-stake, 4))
        if tot < line_val - 1e-9:
            won = sel in {"U", "UNDER"}
            return ("WIN", round(stake * (odds - 1.0), 4)) if won else ("LOSS", round(-stake, 4))
        return "PUSH", 0.0
    if mkt == "AH":
        line_val = _safe_float(line)
        if line_val is None:
            raise ValueError("Missing AH line")
        return settle_asian_handicap(home_goals, away_goals, line_val, sel, odds, stake)
    raise ValueError(f"Unsupported market: {market}")


def _fetch_espn_daily_results(slug: str, dates: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for d in dates:
        d_compact = d.replace("-", "")
        url = f"{ESPN_SCOREBOARD.format(slug=slug)}?dates={d_compact}"
        try:
            resp = requests.get(url, headers=_HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            for ev in resp.json().get("events") or []:
                comp = (ev.get("competitions") or [{}])[0]
                st = (comp.get("status") or {}).get("type") or {}
                if not st.get("completed") and str(st.get("state") or "").lower() != "post":
                    continue
                comps = comp.get("competitors") or []
                h = next((c for c in comps if c.get("homeAway") == "home"), None)
                a = next((c for c in comps if c.get("homeAway") == "away"), None)
                if not (h and a):
                    continue
                hg, ag = _safe_float(h.get("score")), _safe_float(a.get("score"))
                if hg is None or ag is None:
                    continue
                rows.append(
                    {
                        "match_date": str(ev.get("date") or d)[:10],
                        "home_team": str((h.get("team") or {}).get("displayName") or ""),
                        "away_team": str((a.get("team") or {}).get("displayName") or ""),
                        "home_goals": int(hg),
                        "away_goals": int(ag),
                        "source": f"espn:{slug}",
                    }
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("ESPN daily fetch failed (%s %s): %s", slug, d, exc)
    return rows


def _fetch_fd_2627_results(fd_code: str) -> list[dict[str, Any]]:
    url = f"{FD_BASE_URL}/2627/{fd_code}.csv"
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=15)
        if resp.status_code != 200 or "HomeTeam" not in resp.text:
            return []
        df = pd.read_csv(io.StringIO(resp.text))
    except Exception as exc:  # noqa: BLE001
        logger.warning("football-data 2627 fetch failed (%s): %s", fd_code, exc)
        return []

    out: list[dict[str, Any]] = []
    for _, raw in df.iterrows():
        ht, at = raw.get("HomeTeam"), raw.get("AwayTeam")
        hg, ag = _safe_float(raw.get("FTHG")), _safe_float(raw.get("FTAG"))
        if not ht or not at or hg is None or ag is None:
            continue
        m_date = _parse_fd_date(raw.get("Date"))
        ref_h, _ = _pick_first_float(raw, ["AvgH", "B365H", "AvgCH"])
        ref_d, _ = _pick_first_float(raw, ["AvgD", "B365D", "AvgCD"])
        ref_a, _ = _pick_first_float(raw, ["AvgA", "B365A", "AvgCA"])
        ref_o25, _ = _pick_first_float(raw, ["Avg>2.5", "B365>2.5", "AvgC>2.5"])
        ref_u25, _ = _pick_first_float(raw, ["Avg<2.5", "B365<2.5", "AvgC<2.5"])
        ah_line, _ = _pick_first_float(raw, ["AHh", "AHCh"])
        ref_ahh, _ = _pick_first_float(raw, ["AvgAHH", "B365AHH", "AvgCAHH"])
        ref_aha, _ = _pick_first_float(raw, ["AvgAHA", "B365AHA", "AvgCAHA"])
        c_h, _ = _pick_first_float(raw, ["PSCH", "AvgCH", "B365CH"])
        c_d, _ = _pick_first_float(raw, ["PSCD", "AvgCD", "B365CD"])
        c_a, _ = _pick_first_float(raw, ["PSCA", "AvgCA", "B365CA"])
        c_o25, _ = _pick_first_float(raw, ["PC>2.5", "AvgC>2.5", "B365C>2.5"])
        c_u25, _ = _pick_first_float(raw, ["PC<2.5", "AvgC<2.5", "B365C<2.5"])
        c_ah_line, _ = _pick_first_float(raw, ["AHCh", "AHh"])
        c_ahh, _ = _pick_first_float(raw, ["PCAHH", "AvgCAHH", "B365CAHH"])
        c_aha, _ = _pick_first_float(raw, ["PCAHA", "AvgCAHA", "B365CAHA"])
        out.append(
            {
                "match_date": m_date,
                "home_team": str(ht),
                "away_team": str(at),
                "home_goals": int(hg),
                "away_goals": int(ag),
                "ah_line": ah_line,
                "ref_h": ref_h,
                "ref_d": ref_d,
                "ref_a": ref_a,
                "ref_o25": ref_o25,
                "ref_u25": ref_u25,
                "ref_ahh": ref_ahh,
                "ref_aha": ref_aha,
                "close_1x2": (c_h, c_d, c_a) if (c_h and c_d and c_a) else None,
                "close_ou25": (c_o25, c_u25) if (c_o25 and c_u25) else None,
                "close_ah": (c_ah_line, c_ahh, c_aha) if (c_ah_line is not None and c_ahh and c_aha) else None,
                "source": f"football-data:{fd_code}/2627",
            }
        )
    return out


def sync_study_results(
    opportunities: list[dict[str, Any]],
    start_date: str = DEFAULT_START_DATE,
    end_date: str = DEFAULT_END_DATE,
    db_dir: Path = DEFAULT_DB_DIR,
) -> dict[str, list[dict[str, Any]]]:
    """Fetch latest 2627 results for EPL + study leagues and upsert settled matches to DB."""
    # Always refresh current-season EPL results first
    sync_results_from_football_data(season="2627", league="EPL", db_dir=db_dir)

    needed_leagues = sorted({str(o.get("league") or "") for o in opportunities if o.get("league")})
    dates = _date_range_strings(start_date, end_date)
    fd_cache: dict[str, list[dict[str, Any]]] = {}
    espn_cache: dict[str, list[dict[str, Any]]] = {}
    extra_db_rows: list[dict[str, Any]] = []

    for lg in needed_leagues:
        fd_code, espn_slug = STUDY_LEAGUE_SOURCES.get(lg, (None, None))
        if fd_code and fd_code not in fd_cache:
            fd_cache[fd_code] = _fetch_fd_2627_results(fd_code)
        if espn_slug and espn_slug not in espn_cache:
            espn_cache[espn_slug] = _fetch_espn_daily_results(espn_slug, dates)

    # Match each study opportunity and upsert non-EPL settled rows into matches_results.csv
    for o in opportunities:
        lg = str(o.get("league") or "")
        fd_code, espn_slug = STUDY_LEAGUE_SOURCES.get(lg, (None, None))
        matched: dict[str, Any] | None = None
        if fd_code:
            for r in fd_cache.get(fd_code, []):
                if (
                    _study_teams_match(o["home_team"], r["home_team"])
                    and _study_teams_match(o["away_team"], r["away_team"])
                    and _date_close(o["match_date"], r["match_date"])
                ):
                    matched = r
                    break
        if matched is None and espn_slug:
            for r in espn_cache.get(espn_slug, []):
                if (
                    _study_teams_match(o["home_team"], r["home_team"])
                    and _study_teams_match(o["away_team"], r["away_team"])
                    and _date_close(o["match_date"], r["match_date"])
                ):
                    matched = r
                    break
        if matched and lg != "EPL":
            extra_db_rows.append(
                _build_result_row(
                    season="2627",
                    match_date=matched["match_date"],
                    league=lg,
                    home_team=o["home_team"],
                    away_team=o["away_team"],
                    home_goals=matched["home_goals"],
                    away_goals=matched["away_goals"],
                    ah_line=matched.get("ah_line") if matched.get("ah_line") is not None else _safe_float(o.get("line")) if o["market"] == "AH" else None,
                    ref_h=matched.get("ref_h"),
                    ref_d=matched.get("ref_d"),
                    ref_a=matched.get("ref_a"),
                    ref_o25=matched.get("ref_o25"),
                    ref_u25=matched.get("ref_u25"),
                    ref_ahh=matched.get("ref_ahh"),
                    ref_aha=matched.get("ref_aha"),
                    result_source=matched["source"],
                )
            )
    if extra_db_rows:
        upsert_match_results(extra_db_rows, db_dir=db_dir)

    return {"fd": [r for rows in fd_cache.values() for r in rows], "espn": [r for rows in espn_cache.values() for r in rows]}


def _fd_closing_fair_odds(opp: dict[str, Any], fd_row: dict[str, Any] | None) -> float | None:
    if not fd_row:
        return None
    mkt = opp["market"]
    sel = opp["selection"]
    try:
        if mkt == "1X2" and fd_row.get("close_1x2"):
            probs = devig_power(list(fd_row["close_1x2"]))
            idx = {"H": 0, "D": 1, "A": 2}[sel]
            return round(1.0 / probs[idx], 3)
        if mkt == "OU25" and fd_row.get("close_ou25"):
            probs = devig_power(list(fd_row["close_ou25"]))
            idx = {"O": 0, "U": 1}[sel]
            return round(1.0 / probs[idx], 3)
        if mkt == "AH" and fd_row.get("close_ah"):
            c_line, c_h, c_a = fd_row["close_ah"]
            line_val = _safe_float(opp.get("line"))
            if line_val is not None and abs(float(c_line) - line_val) < 1e-6:
                probs = devig_power([c_h, c_a])
                idx = {"H": 0, "A": 1}[sel]
                return round(1.0 / probs[idx], 3)
    except Exception:  # noqa: BLE001
        return None
    return None


def _ev_bucket(ev_pct: float) -> str:
    if ev_pct < 2.0:
        return "0-2%"
    if ev_pct < 3.0:
        return "2-3%"
    if ev_pct < 5.0:
        return "3-5%"
    return ">5%"


def summarize_method(opps: list[dict[str, Any]], method_key: str) -> dict[str, Any]:
    """Compute aggregate PnL, ROI, outcome counts, avg odds/EV/CLV for one entry method."""
    settled = [o for o in opps if o.get("status") == "SETTLED"]
    pending = len(opps) - len(settled)
    counts = {"WIN": 0, "HALF_WIN": 0, "PUSH": 0, "HALF_LOSS": 0, "LOSS": 0}
    pnls: list[float] = []
    odds_list: list[float] = []
    ev_list: list[float] = []
    clv_list: list[float] = []

    for o in opps:
        m = o[method_key]
        odds_list.append(float(m["hkjc_odds"]))
        ev_list.append(float(m["ev_pct"]))
        if m.get("clv_pct") is not None:
            clv_list.append(float(m["clv_pct"]))
        if o.get("status") == "SETTLED":
            out = str(m.get("outcome") or "")
            if out in counts:
                counts[out] += 1
            pnls.append(float(m.get("pnl_unit") or 0.0))

    n_set = len(settled)
    tot_pnl = round(sum(pnls), 4)
    return {
        "opportunities": len(opps),
        "settled": n_set,
        "pending": pending,
        "counts": counts,
        "win_or_half_rate_pct": round((counts["WIN"] + counts["HALF_WIN"]) / n_set * 100.0, 2) if n_set else 0.0,
        "avg_odds": round(sum(odds_list) / len(odds_list), 3) if odds_list else 0.0,
        "avg_ev_pct": round(sum(ev_list) / len(ev_list), 2) if ev_list else 0.0,
        "total_pnl_unit": tot_pnl,
        "roi_pct": round(tot_pnl / n_set * 100.0, 2) if n_set else 0.0,
        "avg_clv_pct": round(sum(clv_list) / len(clv_list), 2) if clv_list else None,
    }


def evaluate_opportunities_against_results(
    opps: list[dict[str, Any]],
    results_rows: list[dict[str, Any]],
    fd_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Attach final scores, closing fair odds/CLV, and First-Seen/Last-Seen/Peak-EV settlements."""
    fd_list = fd_rows or []
    enriched: list[dict[str, Any]] = []
    for o in opps:
        item = json.loads(json.dumps(o))
        res_match = None
        for r in results_rows:
            if (
                _study_teams_match(item["home_team"], r.get("home_team", ""))
                and _study_teams_match(item["away_team"], r.get("away_team", ""))
                and _date_close(item["match_date"], r.get("match_date", ""))
            ):
                res_match = r
                break

        fd_match = None
        for r in fd_list:
            if (
                _study_teams_match(item["home_team"], r.get("home_team", ""))
                and _study_teams_match(item["away_team"], r.get("away_team", ""))
                and _date_close(item["match_date"], r.get("match_date", ""))
            ):
                fd_match = r
                break

        # Upgrade closing fair odds if football-data closing devig odds match exact line
        fd_close = _fd_closing_fair_odds(item, fd_match)
        if fd_close and fd_close > 1.0:
            item["close_fair_odds"] = fd_close
            for mk in ("first_seen", "last_seen"):
                item[mk]["clv_pct"] = round(
                    calc_clv(float(item[mk]["hkjc_odds"]), fd_close) * 100.0, 2
                )

        if res_match is not None and str(res_match.get("home_goals", "")).strip() != "":
            hg = int(float(res_match["home_goals"]))
            ag = int(float(res_match["away_goals"]))
            item["status"] = "SETTLED"
            item["score"] = f"{hg}-{ag}"
            item["home_goals"] = hg
            item["away_goals"] = ag
            for mk in ("first_seen", "last_seen", "peak_ev"):
                out, pnl = settle_opportunity_bet(
                    item["market"],
                    item["selection"],
                    item["line"],
                    float(item[mk]["hkjc_odds"]),
                    hg,
                    ag,
                    stake=1.0,
                )
                item[mk]["outcome"] = out
                item[mk]["pnl_unit"] = pnl
        else:
            item["status"] = "PENDING"
            item["score"] = ""
            for mk in ("first_seen", "last_seen", "peak_ev"):
                item[mk]["outcome"] = ""
                item[mk]["pnl_unit"] = None
        enriched.append(item)
    return enriched


def build_study_payload(
    opps: list[dict[str, Any]],
    *,
    total_triggers: int,
    scanned_commits: int,
    snapshot_coverage: dict[str, Any],
) -> dict[str, Any]:
    """Build complete Mode 1 above-fair study JSON payload."""
    markets = ("1X2", "AH", "OU25")
    buckets = ("0-2%", "2-3%", "3-5%", ">5%")

    by_method: dict[str, Any] = {}
    for mk in ("first_seen", "last_seen", "peak_ev"):
        by_market = {
            m: summarize_method([o for o in opps if o["market"] == m], mk)
            for m in markets
        }
        by_bucket = {
            b: summarize_method([o for o in opps if _ev_bucket(float(o[mk]["ev_pct"])) == b], mk)
            for b in buckets
        }
        by_method[mk] = {
            "overall": summarize_method(opps, mk),
            "by_market": by_market,
            "by_ev_bucket": by_bucket,
        }

    return {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "period": f"{snapshot_coverage['start_date']}..{snapshot_coverage['end_date']}",
        "snapshot_coverage": snapshot_coverage,
        "scanned_dashboard_commits": scanned_commits,
        "total_snapshot_triggers": total_triggers,
        "unique_opportunities": len(opps),
        "methods": by_method,
        "opportunities": opps,
    }


def export_above_fair_report(
    study: dict[str, Any],
    report_dir: Path = DEFAULT_REPORT_DIR,
) -> dict[str, Path]:
    """Export Mode 1 above-fair study to Markdown and utf-8-sig CSV."""
    report_dir.mkdir(parents=True, exist_ok=True)
    md_path = report_dir / "mode1_above_fair_study_latest.md"
    csv_path = report_dir / "mode1_above_fair_study_latest.csv"

    cov = study["snapshot_coverage"]
    m_first = study["methods"]["first_seen"]
    m_last = study["methods"]["last_seen"]
    m_peak = study["methods"]["peak_ev"]

    def _fmt_clv(v: Any) -> str:
        return f"{float(v):+.2f}%" if v is not None else "--"

    def _counts_str(c: dict[str, int]) -> str:
        return f"{c['WIN']}/{c['HALF_WIN']}/{c['PUSH']}/{c['HALF_LOSS']}/{c['LOSS']}"

    lines = [
        "# Mode 1「馬會高於公價（HKJC > Fair Odds, EV > 0%）」全樣本模擬報告",
        "",
        f"- **研究期間**：`{study['period']}`（更新時間：`{study['updated_at']}`）",
        f"- **快照涵蓋**：`{cov['available_days']} / {cov['expected_days']}` 天（缺漏日期：`{', '.join(cov['missing_dates']) if cov['missing_dates'] else '無'}`）；掃描 `dashboard_live.json` 有效實盤提交 `{study['scanned_dashboard_commits']}` 次",
        f"- **總快照觸發次數**：`{study['total_snapshot_triggers']}` 次 → 去重獨立機會 **`{study['unique_opportunities']}`** 筆（不設 2.5% 門檻，固定平注 `1 unit`）",
        "- **缺漏說明**：`2026-12-19..21` 曾因 CI 未 stage 帳本檔導致部分排程失敗（已於 `b0c3a17` 修復），研究僅以實際存檔之歷史紀錄統計，無任何補造數據。",
        "",
        "## 1. 口徑對比總覽（口徑 A 首見 vs 口徑 B 臨場最後 vs Peak EV）",
        "",
        "| 買入口徑 | 獨立機會 | 已結算/待結算 | W/HW/P/HL/L | 平均賠率 | 平均 EV% | 總損益 (unit) | ROI% | 平均 CLV% |",
        "| :--- | ---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, block in (
        ("口徑 A（首見 First-Seen）", m_first["overall"]),
        ("口徑 B（臨場 Last-Seen）", m_last["overall"]),
        ("參考（最高 Peak EV）", m_peak["overall"]),
    ):
        lines.append(
            f"| {label} | {block['opportunities']} | {block['settled']}/{block['pending']} | "
            f"{_counts_str(block['counts'])} | {block['avg_odds']:.3f} | +{block['avg_ev_pct']:.2f}% | "
            f"{block['total_pnl_unit']:+.4f} | {block['roi_pct']:+.2f}% | {_fmt_clv(block['avg_clv_pct'])} |"
        )

    lines.extend(
        [
            "",
            "## 2. 按盤口類型拆解（1X2 / AH / O/U 2.5）",
            "",
            "| 口徑 | 盤口 | 筆數 | W/HW/P/HL/L | 平均賠率 | 平均 EV% | 總損益 (unit) | ROI% | 平均 CLV% |",
            "| :--- | :--- | ---: | :---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    mkt_labels = {"1X2": "1X2 主客和", "AH": "AH 亞洲讓球", "OU25": "O/U 2.5 大小球"}
    for m_label, m_data in (("口徑 A（首見）", m_first), ("口徑 B（臨場）", m_last)):
        for mk in ("1X2", "AH", "OU25"):
            b = m_data["by_market"][mk]
            lines.append(
                f"| {m_label} | {mkt_labels[mk]} | {b['opportunities']} | {_counts_str(b['counts'])} | "
                f"{b['avg_odds']:.3f} | +{b['avg_ev_pct']:.2f}% | {b['total_pnl_unit']:+.4f} | "
                f"{b['roi_pct']:+.2f}% | {_fmt_clv(b['avg_clv_pct'])} |"
            )

    lines.extend(
        [
            "",
            "## 3. 按 EV 區間拆解（0–2% / 2–3% / 3–5% / > 5%）",
            "",
            "| 口徑 | EV 區間 | 筆數 | W/HW/P/HL/L | 平均賠率 | 平均 EV% | 總損益 (unit) | ROI% | 平均 CLV% |",
            "| :--- | :--- | ---: | :---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for m_label, m_data in (("口徑 A（首見）", m_first), ("口徑 B（臨場）", m_last)):
        for bk in ("0-2%", "2-3%", "3-5%", ">5%"):
            b = m_data["by_ev_bucket"][bk]
            lines.append(
                f"| {m_label} | {bk} | {b['opportunities']} | {_counts_str(b['counts'])} | "
                f"{b['avg_odds']:.3f} | +{b['avg_ev_pct']:.2f}% | {b['total_pnl_unit']:+.4f} | "
                f"{b['roi_pct']:+.2f}% | {_fmt_clv(b['avg_clv_pct'])} |"
            )

    lines.extend(
        [
            "",
            "## 4. 逐筆明細（全部獨立機會）",
            "",
            "| 開賽日 | 聯賽 | 對賽 | 盤口 | 方向/線 | 觸發 | 口徑A 賠率(EV%) | 口徑B 賠率(EV%) | 收盤公平 | CLV%(A/B) | 比分 | 結果(A) | 損益A | 損益B |",
            "| :--- | :--- | :--- | :--- | :--- | ---: | :--- | :--- | ---: | :--- | :---: | :---: | ---: | ---: |",
        ]
    )

    csv_rows: list[dict[str, Any]] = []
    for o in study["opportunities"]:
        fs, ls, pk = o["first_seen"], o["last_seen"], o["peak_ev"]
        sel_line = f"{o['selection']} ({o['line']})" if o["line"] else o["selection"]
        clv_ab = f"{_fmt_clv(fs.get('clv_pct'))} / {_fmt_clv(ls.get('clv_pct'))}"
        pnl_a = f"{fs['pnl_unit']:+.4f}" if fs.get("pnl_unit") is not None else "--"
        pnl_b = f"{ls['pnl_unit']:+.4f}" if ls.get("pnl_unit") is not None else "--"
        lines.append(
            f"| {o['match_date']} | {o['league']} | {o['home_team']} vs {o['away_team']} | {o['market']} | "
            f"{sel_line} | {o['trigger_count']} | {fs['hkjc_odds']:.2f} (+{fs['ev_pct']:.2f}%) | "
            f"{ls['hkjc_odds']:.2f} (+{ls['ev_pct']:.2f}%) | {o['close_fair_odds'] or '--'} | {clv_ab} | "
            f"{o.get('score') or '--'} | {fs.get('outcome') or 'PENDING'} | {pnl_a} | {pnl_b} |"
        )
        csv_rows.append(
            {
                "開賽日期": o["match_date"],
                "聯賽": o["league"],
                "主隊": o["home_team"],
                "客隊": o["away_team"],
                "盤口": o["market"],
                "方向": o["selection"],
                "盤口線": o["line"],
                "快照觸發次數": o["trigger_count"],
                "口徑A_首見時間UTC": fs["timestamp"],
                "口徑A_馬會賠率": fs["hkjc_odds"],
                "口徑A_公平賠率": fs["fair_odds"],
                "口徑A_EV%": fs["ev_pct"],
                "口徑B_臨場時間UTC": ls["timestamp"],
                "口徑B_馬會賠率": ls["hkjc_odds"],
                "口徑B_公平賠率": ls["fair_odds"],
                "口徑B_EV%": ls["ev_pct"],
                "Peak_馬會賠率": pk["hkjc_odds"],
                "Peak_EV%": pk["ev_pct"],
                "收盤公平賠率": o["close_fair_odds"] or "",
                "口徑A_CLV%": fs.get("clv_pct") if fs.get("clv_pct") is not None else "",
                "口徑B_CLV%": ls.get("clv_pct") if ls.get("clv_pct") is not None else "",
                "參考來源": ",".join(o.get("ref_sources") or []),
                "實際比分": o.get("score") or "",
                "狀態": o.get("status") or "PENDING",
                "口徑A_結果": fs.get("outcome") or "",
                "口徑A_損益(unit)": fs.get("pnl_unit") if fs.get("pnl_unit") is not None else "",
                "口徑B_結果": ls.get("outcome") or "",
                "口徑B_損益(unit)": ls.get("pnl_unit") if ls.get("pnl_unit") is not None else "",
                "Peak_損益(unit)": pk.get("pnl_unit") if pk.get("pnl_unit") is not None else "",
            }
        )

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=STUDY_CSV_HEADERS)
        writer.writeheader()
        writer.writerows(csv_rows)

    ensure_report_readme(report_dir)
    return {"md": md_path, "csv": csv_path}


def backfill_mode1_ledger(
    opps: list[dict[str, Any]], db_dir: Path = DEFAULT_DB_DIR
) -> int:
    """Upsert deduplicated First-Seen EV > 0% opportunities into data/db/mode1_ledger.csv."""
    entries: list[dict[str, Any]] = []
    for o in opps:
        mkt = "HAD" if o["market"] == "1X2" else ("HILO" if o["market"] == "OU25" else o["market"])
        fs = o["first_seen"]
        fair_o = float(fs["fair_odds"])
        prob = round(1.0 / fair_o, 4) if fair_o > 1.0 else ""
        entries.append(
            {
                "recorded_at": fs["timestamp"],
                "league": o["league"],
                "match_date": o["match_date"],
                "home_team": o["home_team"],
                "away_team": o["away_team"],
                "market": mkt,
                "selection": o["selection"],
                "line": o["line"],
                "odds": fs["hkjc_odds"],
                "model_prob": prob,
                "ev_pct": fs["ev_pct"],
                "kelly_pct": "",
                "stake": 1.0,
            }
        )
    return upsert_ledger_entries(1, entries, db_dir=db_dir)


def run_above_fair_study(
    start_date: str = DEFAULT_START_DATE,
    end_date: str = DEFAULT_END_DATE,
    db_dir: Path = DEFAULT_DB_DIR,
    report_dir: Path = DEFAULT_REPORT_DIR,
    output_json: Path = STUDY_JSON_PATH,
    sync_network: bool = True,
) -> dict[str, Any]:
    """Run full Mode 1 EV > 0% study, backfill DB ledger, settle, and export reports."""
    cov = inspect_snapshots_coverage(start_date, end_date)
    obs, close_fair_map, scanned_commits = collect_above_fair_observations_from_git(
        start_date=start_date, end_date=end_date
    )
    opps = deduplicate_above_fair_opportunities(obs, close_fair_map)

    fetched = {"fd": [], "espn": []}
    if sync_network:
        fetched = sync_study_results(opps, start_date=start_date, end_date=end_date, db_dir=db_dir)

    db_results = _read_csv_dicts(db_dir / RESULTS_CSV)
    enriched = evaluate_opportunities_against_results(opps, db_results, fd_rows=fetched["fd"])

    backfill_mode1_ledger(enriched, db_dir=db_dir)
    db_summary = settle_all_ledgers(db_dir=db_dir)
    export_db_settlement_report(db_summary, report_dir=report_dir)

    study = build_study_payload(
        enriched,
        total_triggers=len(obs),
        scanned_commits=scanned_commits,
        snapshot_coverage=cov,
    )
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(study, ensure_ascii=False, indent=2), encoding="utf-8")
    export_above_fair_report(study, report_dir=report_dir)
    return study


def main() -> None:
    parser = argparse.ArgumentParser(description="Mode 1 HKJC > Fair Odds (EV > 0%) study.")
    parser.add_argument("--start-date", default=DEFAULT_START_DATE)
    parser.add_argument("--end-date", default=DEFAULT_END_DATE)
    parser.add_argument("--offline", action="store_true", help="Skip network result sync.")
    args = parser.parse_args()

    study = run_above_fair_study(
        start_date=args.start_date,
        end_date=args.end_date,
        sync_network=not args.offline,
    )
    a = study["methods"]["first_seen"]["overall"]
    b = study["methods"]["last_seen"]["overall"]
    print(
        f"Mode 1 Above-Fair Study ({study['period']}): "
        f"triggers={study['total_snapshot_triggers']}, unique={study['unique_opportunities']}, "
        f"MethodA={a['settled']} settled PnL={a['total_pnl_unit']:+.4f} ROI={a['roi_pct']:+.2f}%, "
        f"MethodB={b['settled']} settled PnL={b['total_pnl_unit']:+.4f} ROI={b['roi_pct']:+.2f}%"
    )


if __name__ == "__main__":
    main()
