"""Unified current-season match results & 3-mode ledger database (utf-8-sig CSV + SQLite view)."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import io
import logging
from pathlib import Path
import sqlite3
from typing import Any

import pandas as pd
import requests

from src.mode1_odds.team_matcher import normalize_team_name, teams_match

logger = logging.getLogger(__name__)

DEFAULT_DB_DIR = Path("data/db")
RESULTS_CSV = "matches_results.csv"
LEDGER_FILES: dict[int, str] = {
    1: "mode1_ledger.csv",
    2: "mode2_ledger.csv",
    3: "mode3_ledger.csv",
}
SQLITE_FILE = "football_ev.sqlite"
DEFAULT_PROXY_CACHE_DIR = Path("data/history/proxy_cache")
DEFAULT_EPL_HISTORY_CSV = Path("data/history/matches_epl.csv")
FOOTBALL_DATA_BASE_URL = "https://www.football-data.co.uk/mmz4281"
ALL_SEASONS = ["2223", "2324", "2425", "2526", "2627"]
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FootballEVLab/1.0)"}

RESULTS_HEADERS = [
    "match_key",
    "season",
    "match_date",
    "league",
    "home_team",
    "away_team",
    "home_goals",
    "away_goals",
    "total_goals",
    "result_1x2",
    "ou25_result",
    "btts",
    "ah_line",
    "ah_outcome",
    "ref_h",
    "ref_d",
    "ref_a",
    "ref_o25",
    "ref_u25",
    "ref_ahh",
    "ref_aha",
    "result_source",
]

LEDGER_HEADERS = [
    "ledger_key",
    "match_key",
    "recorded_at",
    "league",
    "match_date",
    "home_team",
    "away_team",
    "market",
    "selection",
    "line",
    "odds",
    "model_prob",
    "ev_pct",
    "kelly_pct",
    "stake",
    "status",
    "outcome",
    "pnl_unit",
    "settled_at",
]


def make_match_key(match_date: str, home_team: str, away_team: str) -> str:
    """Build canonical primary key: YYYY-MM-DD|norm_home|norm_away."""
    date_part = str(match_date or "").strip()[:10]
    return f"{date_part}|{normalize_team_name(home_team)}|{normalize_team_name(away_team)}"


def settle_asian_handicap(
    home_goals: int,
    away_goals: int,
    ah_line: float,
    selection: str,
    odds: float,
    stake: float = 1.0,
) -> tuple[str, float]:
    """Settle whole, half, and quarter-ball Asian Handicap bet.

    ah_line is from the home team's perspective (same convention as football-data AHh:
    e.g. ah_line = -0.25 means Home -0.25 / Away +0.25).
    Returns (outcome, pnl_unit).
    """
    sel = str(selection or "").strip().upper()
    is_home = sel in {"H", "HOME"}
    if not is_home and sel not in {"A", "AWAY"}:
        raise ValueError(f"Unsupported AH selection: {selection}")

    line_val = float(ah_line)
    # Detect quarter-ball lines (e.g. +/-0.25, +/-0.75, +/-1.25)
    is_quarter = abs(round(line_val * 4) % 2) == 1
    if is_quarter:
        sub_lines = (line_val - 0.25, line_val + 0.25)
    else:
        sub_lines = (line_val, line_val)

    goal_diff = int(home_goals) - int(away_goals)
    half_stake = float(stake) * 0.5
    score_sum = 0
    total_pnl = 0.0
    for sub in sub_lines:
        adjusted = (goal_diff + sub) if is_home else (-goal_diff - sub)
        if adjusted > 1e-9:
            score_sum += 1
            total_pnl += half_stake * (float(odds) - 1.0)
        elif adjusted < -1e-9:
            score_sum -= 1
            total_pnl -= half_stake
        else:
            total_pnl += 0.0

    outcome_map = {
        2: "WIN",
        1: "HALF_WIN",
        0: "PUSH",
        -1: "HALF_LOSS",
        -2: "LOSS",
    }
    return outcome_map[score_sum], round(total_pnl, 4)


def classify_ah_outcome(
    home_goals: int, away_goals: int, ah_line: float | None
) -> str:
    """Classify match Asian Handicap result from home perspective."""
    if ah_line is None or ah_line == "":
        return ""
    try:
        line_val = float(ah_line)
    except (TypeError, ValueError):
        return ""
    outcome, _ = settle_asian_handicap(home_goals, away_goals, line_val, "H", 2.0, 1.0)
    mapping = {
        "WIN": "HOME_WIN",
        "HALF_WIN": "HOME_HALF_WIN",
        "PUSH": "PUSH",
        "HALF_LOSS": "AWAY_HALF_WIN",
        "LOSS": "AWAY_WIN",
    }
    return mapping[outcome]


def _read_csv_dicts(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _write_csv_dicts(
    path: Path, headers: list[str], rows: list[dict[str, Any]]
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            clean = {h: ("" if row.get(h) is None else row.get(h)) for h in headers}
            writer.writerow(clean)
    return path


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return None if pd.isna(f) else f
    except (TypeError, ValueError):
        return None


def _pick_first_float(row: pd.Series | dict[str, Any], cols: list[str]) -> tuple[float | None, str | None]:
    for c in cols:
        if c in row:
            v = _safe_float(row[c])
            if v is not None:
                return v, c
    return None, None


def _parse_fd_date(raw_date: Any) -> str:
    s = str(raw_date or "").strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s[:10]


def _ensure_empty_ledgers(db_dir: Path = DEFAULT_DB_DIR) -> None:
    for fname in LEDGER_FILES.values():
        p = db_dir / fname
        if not p.exists():
            _write_csv_dicts(p, LEDGER_HEADERS, [])


def _fetch_fd_season_df(
    season: str,
    fd_code: str = "E0",
    cache_dir: Path = DEFAULT_PROXY_CACHE_DIR,
) -> pd.DataFrame | None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{fd_code}_{season}.csv"
    url = f"{FOOTBALL_DATA_BASE_URL}/{season}/{fd_code}.csv"
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=15)
        if resp.status_code == 200 and "HomeTeam" in resp.text:
            cache_file.write_text(resp.text, encoding="utf-8-sig")
            return pd.read_csv(io.StringIO(resp.text))
    except Exception as exc:  # noqa: BLE001
        logger.warning("football-data fetch failed for %s %s: %s", fd_code, season, exc)

    if cache_file.exists():
        try:
            return pd.read_csv(cache_file, encoding="utf-8-sig")
        except Exception:  # noqa: BLE001
            pass
    return None


def _build_result_row(
    *,
    season: str,
    match_date: str,
    league: str,
    home_team: str,
    away_team: str,
    home_goals: int,
    away_goals: int,
    ah_line: float | None = None,
    ref_h: float | None = None,
    ref_d: float | None = None,
    ref_a: float | None = None,
    ref_o25: float | None = None,
    ref_u25: float | None = None,
    ref_ahh: float | None = None,
    ref_aha: float | None = None,
    result_source: str = "football-data",
) -> dict[str, Any]:
    tot = int(home_goals) + int(away_goals)
    ftr = "H" if home_goals > away_goals else ("D" if home_goals == away_goals else "A")
    return {
        "match_key": make_match_key(match_date, home_team, away_team),
        "season": str(season),
        "match_date": str(match_date)[:10],
        "league": league,
        "home_team": str(home_team).strip(),
        "away_team": str(away_team).strip(),
        "home_goals": int(home_goals),
        "away_goals": int(away_goals),
        "total_goals": tot,
        "result_1x2": ftr,
        "ou25_result": "OVER" if tot >= 3 else "UNDER",
        "btts": "Y" if (home_goals > 0 and away_goals > 0) else "N",
        "ah_line": round(float(ah_line), 2) if ah_line is not None else "",
        "ah_outcome": classify_ah_outcome(home_goals, away_goals, ah_line),
        "ref_h": round(float(ref_h), 3) if ref_h is not None else "",
        "ref_d": round(float(ref_d), 3) if ref_d is not None else "",
        "ref_a": round(float(ref_a), 3) if ref_a is not None else "",
        "ref_o25": round(float(ref_o25), 3) if ref_o25 is not None else "",
        "ref_u25": round(float(ref_u25), 3) if ref_u25 is not None else "",
        "ref_ahh": round(float(ref_ahh), 3) if ref_ahh is not None else "",
        "ref_aha": round(float(ref_aha), 3) if ref_aha is not None else "",
        "result_source": result_source,
    }


def upsert_match_results(
    rows: list[dict[str, Any]],
    db_dir: Path = DEFAULT_DB_DIR,
) -> int:
    """Upsert normalized match result rows into matches_results.csv keyed by match_key."""
    results_path = db_dir / RESULTS_CSV
    existing = {r["match_key"]: r for r in _read_csv_dicts(results_path) if r.get("match_key")}

    updated = 0
    for row in rows:
        mk = row.get("match_key")
        if not mk:
            continue
        prev = existing.get(mk, {})
        merged = dict(prev)
        for k, v in row.items():
            # Keep richer existing odds/ah_line if incoming is empty (e.g. ESPN live score sync)
            if v not in ("", None) or not merged.get(k):
                merged[k] = v
        existing[mk] = merged
        updated += 1

    ordered = sorted(
        existing.values(),
        key=lambda r: (str(r.get("match_date") or ""), str(r.get("match_key") or "")),
    )
    _write_csv_dicts(results_path, RESULTS_HEADERS, ordered)
    _ensure_empty_ledgers(db_dir)
    return updated


def sync_results_from_football_data(
    season: str = "2627",
    league: str = "EPL",
    db_dir: Path = DEFAULT_DB_DIR,
    history_csv: Path = DEFAULT_EPL_HISTORY_CSV,
    cache_dir: Path = DEFAULT_PROXY_CACHE_DIR,
) -> dict[str, Any]:
    """Sync EPL match results and 1X2 / O/U 2.5 / AH odds from football-data.co.uk."""
    seasons = ALL_SEASONS if str(season).lower() == "all" else [str(season)]
    fd_code = "E0"
    parsed_rows: list[dict[str, Any]] = []
    detected_cols: set[str] = set()
    sources_used: list[str] = []

    for s in seasons:
        df = _fetch_fd_season_df(s, fd_code=fd_code, cache_dir=cache_dir)
        source_tag = f"football-data:{fd_code}/{s}"
        if df is None and history_csv.exists():
            try:
                hdf = pd.read_csv(history_csv)
                df = hdf[hdf["season"].astype(str) == s].copy()
                source_tag = f"local-cache:{history_csv.name}/{s}"
            except Exception:  # noqa: BLE001
                df = None
        if df is None or df.empty:
            continue

        sources_used.append(source_tag)
        for _, raw in df.iterrows():
            home = raw.get("HomeTeam") if "HomeTeam" in raw else raw.get("home_team")
            away = raw.get("AwayTeam") if "AwayTeam" in raw else raw.get("away_team")
            hg = _safe_float(raw.get("FTHG") if "FTHG" in raw else raw.get("fthg"))
            ag = _safe_float(raw.get("FTAG") if "FTAG" in raw else raw.get("ftag"))
            if not home or not away or hg is None or ag is None:
                continue
            m_date = _parse_fd_date(raw.get("Date") if "Date" in raw else raw.get("date"))

            ref_h, ch = _pick_first_float(raw, ["AvgH", "B365H", "AvgCH", "open_h", "avg_h", "close_h"])
            ref_d, cd = _pick_first_float(raw, ["AvgD", "B365D", "AvgCD", "open_d", "avg_d", "close_d"])
            ref_a, ca = _pick_first_float(raw, ["AvgA", "B365A", "AvgCA", "open_a", "avg_a", "close_a"])
            ref_o25, co = _pick_first_float(raw, ["Avg>2.5", "B365>2.5", "AvgC>2.5", "close_o25"])
            ref_u25, cu = _pick_first_float(raw, ["Avg<2.5", "B365<2.5", "AvgC<2.5", "close_u25"])
            ah_line, cah = _pick_first_float(raw, ["AHh", "AHCh", "ah_line"])
            ref_ahh, cahh = _pick_first_float(raw, ["AvgAHH", "B365AHH", "AvgCAHH", "ref_ahh"])
            ref_aha, caha = _pick_first_float(raw, ["AvgAHA", "B365AHA", "AvgCAHA", "ref_aha"])
            for col in (ch, cd, ca, co, cu, cah, cahh, caha):
                if col:
                    detected_cols.add(col)

            parsed_rows.append(
                _build_result_row(
                    season=s,
                    match_date=m_date,
                    league=league,
                    home_team=str(home),
                    away_team=str(away),
                    home_goals=int(hg),
                    away_goals=int(ag),
                    ah_line=ah_line,
                    ref_h=ref_h,
                    ref_d=ref_d,
                    ref_a=ref_a,
                    ref_o25=ref_o25,
                    ref_u25=ref_u25,
                    ref_ahh=ref_ahh,
                    ref_aha=ref_aha,
                    result_source=source_tag,
                )
            )

    synced = upsert_match_results(parsed_rows, db_dir=db_dir)
    all_rows = _read_csv_dicts(db_dir / RESULTS_CSV)
    season_rows = [r for r in all_rows if str(r.get("season")) in seasons]
    ah_non_empty = sum(1 for r in season_rows if str(r.get("ah_line") or "").strip() != "")
    ou_non_empty = sum(
        1
        for r in season_rows
        if str(r.get("ref_o25") or "").strip() != ""
        and str(r.get("ref_u25") or "").strip() != ""
    )
    x12_non_empty = sum(1 for r in season_rows if str(r.get("ref_h") or "").strip() != "")
    n_season = len(season_rows)

    return {
        "season_filter": season,
        "synced_rows": synced,
        "season_rows": n_season,
        "total_db_rows": len(all_rows),
        "x12_coverage_pct": round(x12_non_empty / n_season * 100.0, 2) if n_season else 0.0,
        "ou25_coverage_pct": round(ou_non_empty / n_season * 100.0, 2) if n_season else 0.0,
        "ah_line_coverage_pct": round(ah_non_empty / n_season * 100.0, 2) if n_season else 0.0,
        "detected_odds_cols": sorted(detected_cols),
        "sources_used": sources_used,
    }


def make_ledger_key(
    match_key: str, market: str, selection: str, line: Any = ""
) -> str:
    """Build deterministic deduplication key for a ledger entry."""
    line_str = "" if line in (None, "") else str(line)
    return f"{match_key}|{str(market).upper()}|{str(selection).upper()}|{line_str}"


def upsert_ledger_entries(
    mode: int,
    entries: list[dict[str, Any]],
    db_dir: Path = DEFAULT_DB_DIR,
) -> int:
    """Upsert signal/prediction entries into mode{1,2,3}_ledger.csv without duplicating."""
    if mode not in LEDGER_FILES:
        raise ValueError(f"Unsupported mode: {mode}")
    _ensure_empty_ledgers(db_dir)
    ledger_path = db_dir / LEDGER_FILES[mode]
    existing = {
        r["ledger_key"]: r for r in _read_csv_dicts(ledger_path) if r.get("ledger_key")
    }

    upserted = 0
    for e in entries:
        m_date = str(e.get("match_date") or e.get("kickoff_utc") or "")[:10]
        home = str(e.get("home_team") or "")
        away = str(e.get("away_team") or "")
        if not (m_date and home and away):
            continue
        m_key = str(e.get("match_key") or make_match_key(m_date, home, away))
        mkt = str(e.get("market") or "").upper()
        sel = str(e.get("selection") or "").upper()
        line = e.get("line", "")
        l_key = str(e.get("ledger_key") or make_ledger_key(m_key, mkt, sel, line))

        prev = existing.get(l_key)
        if prev and prev.get("status") == "SETTLED":
            continue  # Never overwrite already-settled P&L

        existing[l_key] = {
            "ledger_key": l_key,
            "match_key": m_key,
            "recorded_at": (prev or {}).get("recorded_at") or e.get("recorded_at") or datetime.now(timezone.utc).isoformat(),
            "league": e.get("league") or "EPL",
            "match_date": m_date,
            "home_team": home,
            "away_team": away,
            "market": mkt,
            "selection": sel,
            "line": line if line not in (None, "") else "",
            "odds": e.get("odds") if e.get("odds") is not None else "",
            "model_prob": e.get("model_prob") if e.get("model_prob") is not None else "",
            "ev_pct": e.get("ev_pct") if e.get("ev_pct") is not None else "",
            "kelly_pct": e.get("kelly_pct") if e.get("kelly_pct") is not None else "",
            "stake": e.get("stake") if e.get("stake") is not None else 1.0,
            "status": (prev or {}).get("status") or e.get("status") or "PENDING",
            "outcome": (prev or {}).get("outcome") or "",
            "pnl_unit": (prev or {}).get("pnl_unit") or "",
            "settled_at": (prev or {}).get("settled_at") or "",
        }
        upserted += 1

    ordered = sorted(
        existing.values(),
        key=lambda r: (str(r.get("match_date") or ""), str(r.get("ledger_key") or "")),
    )
    _write_csv_dicts(ledger_path, LEDGER_HEADERS, ordered)
    return upserted


def _date_close(d1: str, d2: str, max_days: int = 2) -> bool:
    try:
        dt1 = datetime.strptime(d1[:10], "%Y-%m-%d")
        dt2 = datetime.strptime(d2[:10], "%Y-%m-%d")
        return abs((dt1 - dt2).days) <= max_days
    except ValueError:
        return False


def _match_result_for_ledger(
    row: dict[str, str],
    by_key: dict[str, dict[str, str]],
    all_results: list[dict[str, str]],
) -> dict[str, str] | None:
    mk = row.get("match_key") or ""
    if mk in by_key:
        return by_key[mk]
    m_date = row.get("match_date") or ""
    home = row.get("home_team") or ""
    away = row.get("away_team") or ""
    for res in all_results:
        if (
            teams_match(home, res.get("home_team", ""))
            and teams_match(away, res.get("away_team", ""))
            and _date_close(m_date, res.get("match_date", ""))
        ):
            return res
    return None


def _settle_single_ledger_row(
    row: dict[str, str], res: dict[str, str], now_iso: str
) -> bool:
    """Mutate a ledger row to SETTLED; returns True if newly settled."""
    hg = int(float(res["home_goals"]))
    ag = int(float(res["away_goals"]))
    mkt = str(row.get("market") or "").upper()
    sel = str(row.get("selection") or "").upper()
    odds = _safe_float(row.get("odds")) or 1.0
    stake = _safe_float(row.get("stake")) or 1.0

    if mkt in {"HAD", "1X2"}:
        won = sel == str(res.get("result_1x2") or "").upper()
        outcome = "WIN" if won else "LOSS"
        pnl = round(stake * (odds - 1.0) if won else -stake, 4)
    elif mkt in {"HILO", "OU25"}:
        line_val = _safe_float(row.get("line")) or 2.5
        tot = hg + ag
        if tot > line_val + 1e-9:
            won = sel in {"O", "OVER"}
            outcome = "WIN" if won else "LOSS"
            pnl = round(stake * (odds - 1.0) if won else -stake, 4)
        elif tot < line_val - 1e-9:
            won = sel in {"U", "UNDER"}
            outcome = "WIN" if won else "LOSS"
            pnl = round(stake * (odds - 1.0) if won else -stake, 4)
        else:
            outcome = "PUSH"
            pnl = 0.0
    elif mkt == "AH":
        line_val = _safe_float(row.get("line"))
        if line_val is None:
            line_val = _safe_float(res.get("ah_line"))
        if line_val is None:
            return False
        outcome, pnl = settle_asian_handicap(hg, ag, line_val, sel, odds, stake)
    else:
        return False

    row["status"] = "SETTLED"
    row["outcome"] = outcome
    row["pnl_unit"] = str(pnl)
    row["settled_at"] = now_iso
    return True


def settle_all_ledgers(
    db_dir: Path = DEFAULT_DB_DIR,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Settle pending entries in mode1/2/3 ledgers against matches_results.csv."""
    now_iso = (now_utc or datetime.now(timezone.utc)).isoformat()
    _ensure_empty_ledgers(db_dir)
    results = _read_csv_dicts(db_dir / RESULTS_CSV)
    by_key = {r["match_key"]: r for r in results if r.get("match_key")}

    ah_covered = sum(1 for r in results if str(r.get("ah_line") or "").strip() != "")
    summary: dict[str, Any] = {
        "updated_at": now_iso,
        "results_total": len(results),
        "ah_covered": ah_covered,
        "modes": {},
    }

    for mode, fname in LEDGER_FILES.items():
        path = db_dir / fname
        rows = _read_csv_dicts(path)
        newly_settled = 0
        for row in rows:
            if row.get("status") == "SETTLED":
                continue
            matched = _match_result_for_ledger(row, by_key, results)
            if matched and _settle_single_ledger_row(row, matched, now_iso):
                newly_settled += 1
        if rows:
            _write_csv_dicts(path, LEDGER_HEADERS, rows)

        settled_rows = [r for r in rows if r.get("status") == "SETTLED"]
        wins = sum(1 for r in settled_rows if r.get("outcome") in {"WIN", "HALF_WIN"})
        pushes = sum(1 for r in settled_rows if r.get("outcome") == "PUSH")
        total_stake = sum(_safe_float(r.get("stake")) or 1.0 for r in settled_rows)
        total_pnl = sum(_safe_float(r.get("pnl_unit")) or 0.0 for r in settled_rows)
        summary["modes"][f"mode{mode}"] = {
            "total": len(rows),
            "settled": len(settled_rows),
            "newly_settled": newly_settled,
            "wins_or_half_wins": wins,
            "pushes": pushes,
            "total_pnl_unit": round(total_pnl, 4),
            "roi_pct": round((total_pnl / total_stake) * 100.0, 2) if total_stake > 0 else 0.0,
        }

    return summary


def build_sqlite_view(db_dir: Path = DEFAULT_DB_DIR) -> Path:
    """Materialize the 4 CSV tables into a local gitignored SQLite file for ad-hoc SQL queries."""
    _ensure_empty_ledgers(db_dir)
    sqlite_path = db_dir / SQLITE_FILE
    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    if sqlite_path.exists():
        sqlite_path.unlink()

    conn = sqlite3.connect(sqlite_path)
    try:
        for table_name, fname in [
            ("matches_results", RESULTS_CSV),
            ("mode1_ledger", LEDGER_FILES[1]),
            ("mode2_ledger", LEDGER_FILES[2]),
            ("mode3_ledger", LEDGER_FILES[3]),
        ]:
            csv_path = db_dir / fname
            if csv_path.exists():
                df = pd.read_csv(csv_path, encoding="utf-8-sig")
                df.to_sql(table_name, conn, if_exists="replace", index=False)
        conn.commit()
    finally:
        conn.close()
    return sqlite_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Unified match results & 3-mode ledger DB CLI.")
    parser.add_argument("--sync", action="store_true", help="Sync results from football-data.co.uk.")
    parser.add_argument("--season", default="2627", help="Season code (e.g. 2627 or all).")
    parser.add_argument("--settle", action="store_true", help="Run ledger settlement against results.")
    parser.add_argument("--sqlite", action="store_true", help="Rebuild gitignored SQLite view.")
    args = parser.parse_args()

    if args.sync:
        res = sync_results_from_football_data(season=args.season)
        print(
            f"Synced season={res['season_filter']}: season_rows={res['season_rows']}, "
            f"total_db_rows={res['total_db_rows']}, "
            f"1X2_cov={res['x12_coverage_pct']}%, "
            f"OU25_cov={res['ou25_coverage_pct']}%, "
            f"AH_cov={res['ah_line_coverage_pct']}%, "
            f"cols={res['detected_odds_cols']}"
        )
    if args.settle:
        s = settle_all_ledgers()
        print("Settled ledgers:", s["modes"])
    if args.sqlite:
        sp = build_sqlite_view()
        print(f"SQLite view built at {sp} ({sp.stat().st_size / 1024:.2f} KB)")


if __name__ == "__main__":
    main()
