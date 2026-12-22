"""Weekly settled history builder ([Mon 06:00 HKT, next Mon 06:00 HKT)) across Modes 1/2/3."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.common.match_db import (
    DEFAULT_DB_DIR,
    LEDGER_FILES,
    RESULTS_CSV,
    _match_result_for_ledger,
    _read_csv_dicts,
    _safe_float,
    settle_all_ledgers,
)
from src.common.report_exporter import DEFAULT_REPORT_DIR, ensure_report_readme
from src.mode1_odds.team_matcher import normalize_team_name

logger = logging.getLogger(__name__)

try:
    HKT = ZoneInfo("Asia/Hong_Kong")
except ZoneInfoNotFoundError:  # pragma: no cover - fallback for minimal Windows without tzdata
    HKT = timezone(timedelta(hours=8))

HISTORY_WEEKLY_PATH = Path("data/history/weekly_history.json")
PUBLIC_WEEKLY_PATH = Path("public/data/weekly_history.json")
SIGNALS_LOG_PATH = Path("data/history/signals_log.json")
ABOVE_FAIR_JSON_PATH = Path("data/history/mode1_above_fair_study.json")
SNAPSHOTS_DIR = Path("data/snapshots")
MAX_DETAIL_WEEKS = 12
WEEK_RESET_HOUR_HKT = 6

WEEKLY_CSV_HEADERS = [
    "模式",
    "週期ID",
    "週期區間(HKT)",
    "週狀態",
    "總筆數",
    "已結算",
    "待結算",
    "全贏",
    "贏半",
    "走盤",
    "輸半",
    "全輸",
    "勝率含贏半%",
    "總損益(unit)",
    "ROI%",
    "平均CLV%",
]


def parse_iso_to_hkt(raw: str | None) -> datetime | None:
    """Parse an ISO timestamp (or YYYY-MM-DD) into an Asia/Hong_Kong datetime."""
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            # Date-only string YYYY-MM-DD -> noon HKT fallback unless full timestamp
            if len(s) == 10:
                dt = datetime(dt.year, dt.month, dt.day, 12, 0, 0, tzinfo=HKT)
            else:
                dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(HKT)
    except ValueError:
        return None


def get_week_bounds_hkt(dt_input: datetime | str) -> tuple[datetime, datetime, str, str]:
    """Compute [Mon 06:00 HKT, next Mon 06:00 HKT) containing dt_input.

    Examples:
      - Mon 2026-12-21 05:59 HKT -> [2026-12-14 06:00 HKT, 2026-12-21 06:00 HKT)
      - Mon 2026-12-21 06:00 HKT -> [2026-12-21 06:00 HKT, 2026-12-28 06:00 HKT)
    """
    if isinstance(dt_input, str):
        dt = parse_iso_to_hkt(dt_input)
        if dt is None:
            raise ValueError(f"Unparseable datetime: {dt_input}")
    else:
        dt = dt_input.astimezone(HKT) if dt_input.tzinfo else dt_input.replace(tzinfo=HKT)

    shifted = dt - timedelta(hours=WEEK_RESET_HOUR_HKT)
    mon_date = (shifted - timedelta(days=shifted.weekday())).date()
    week_start = datetime(
        mon_date.year, mon_date.month, mon_date.day, WEEK_RESET_HOUR_HKT, 0, 0, tzinfo=HKT
    )
    week_end = week_start + timedelta(days=7)
    week_id = f"{week_start:%Y-%m-%d}"
    week_label = f"{week_start:%Y-%m-%d 06:00} ~ {week_end:%Y-%m-%d 06:00} HKT"
    return week_start, week_end, week_id, week_label


def _load_kickoff_and_clv_enrichment(
    signals_path: Path = SIGNALS_LOG_PATH,
    study_path: Path = ABOVE_FAIR_JSON_PATH,
    snapshots_dir: Path = SNAPSHOTS_DIR,
) -> tuple[dict[tuple[str, str, str], str], dict[tuple[str, str, str, str, str], float]]:
    """Build lookup maps for exact kickoff_utc and CLV% from existing history files."""
    kickoff_map: dict[tuple[str, str, str], str] = {}
    clv_map: dict[tuple[str, str, str, str, str], float] = {}

    if snapshots_dir.exists():
        for fp in sorted(snapshots_dir.glob("*.json")):
            try:
                arr = json.loads(fp.read_text(encoding="utf-8"))
                if not isinstance(arr, list):
                    continue
                for snap in arr:
                    for m in snap.get("matches") or []:
                        ko = str(m.get("kickoff_utc") or "")
                        ht, at = str(m.get("home_team") or ""), str(m.get("away_team") or "")
                        if ko and ht and at:
                            kickoff_map[(ko[:10], normalize_team_name(ht), normalize_team_name(at))] = ko
            except Exception:  # noqa: BLE001
                continue

    if signals_path.exists():
        try:
            sigs = json.loads(signals_path.read_text(encoding="utf-8"))
            for s in sigs if isinstance(sigs, list) else []:
                ko = str(s.get("kickoff_utc") or "")
                ht, at = str(s.get("home_team") or ""), str(s.get("away_team") or "")
                if ko and ht and at:
                    k3 = (ko[:10], normalize_team_name(ht), normalize_team_name(at))
                    kickoff_map[k3] = ko
                    clv = _safe_float(s.get("clv_pct"))
                    if clv is not None:
                        mkt = str(s.get("market") or "").upper()
                        sel = str(s.get("selection") or "").upper()
                        clv_map[(ko[:10], normalize_team_name(ht), normalize_team_name(at), mkt, sel)] = clv
        except Exception:  # noqa: BLE001
            pass

    if study_path.exists():
        try:
            st = json.loads(study_path.read_text(encoding="utf-8"))
            for o in st.get("opportunities") or []:
                ko = str(o.get("kickoff_utc") or "")
                md = str(o.get("match_date") or ko[:10])
                ht, at = str(o.get("home_team") or ""), str(o.get("away_team") or "")
                if ko and ht and at:
                    kickoff_map[(md, normalize_team_name(ht), normalize_team_name(at))] = ko
                fs = o.get("first_seen") or {}
                clv = _safe_float(fs.get("clv_pct"))
                if clv is not None:
                    mkt_raw = str(o.get("market") or "").upper()
                    mkt = "HAD" if mkt_raw == "1X2" else ("HILO" if mkt_raw == "OU25" else mkt_raw)
                    sel = str(o.get("selection") or "").upper()
                    clv_map[(md, normalize_team_name(ht), normalize_team_name(at), mkt, sel)] = clv
        except Exception:  # noqa: BLE001
            pass

    return kickoff_map, clv_map


def _resolve_row_hkt_dt(
    row: dict[str, str],
    kickoff_map: dict[tuple[str, str, str], str],
) -> tuple[datetime, str]:
    """Resolve kickoff HKT datetime (priority: exact kickoff_utc -> recorded_at -> match_date)."""
    md = str(row.get("match_date") or "")[:10]
    nh = normalize_team_name(row.get("home_team") or "")
    na = normalize_team_name(row.get("away_team") or "")

    # 1. Explicit kickoff_utc column (if ever added) or lookup map
    ko_raw = row.get("kickoff_utc") or kickoff_map.get((md, nh, na))
    if ko_raw:
        dt = parse_iso_to_hkt(ko_raw)
        if dt is not None:
            return dt, dt.strftime("%Y-%m-%d %H:%M")

    # 2. Fallback to recorded_at / logged_at HKT
    rec_raw = row.get("recorded_at") or row.get("logged_at")
    dt_rec = parse_iso_to_hkt(rec_raw)
    if dt_rec is not None:
        return dt_rec, dt_rec.strftime("%Y-%m-%d %H:%M")

    # 3. Last fallback: match_date noon HKT
    dt_md = parse_iso_to_hkt(md)
    if dt_md is not None:
        return dt_md, f"{md} --:--"
    now_hkt = datetime.now(HKT)
    return now_hkt, now_hkt.strftime("%Y-%m-%d %H:%M")


def summarize_week_items(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate KPI metrics for one mode within a single weekly bucket."""
    settled = [x for x in items if x.get("status") == "SETTLED"]
    pending = len(items) - len(settled)
    counts = {"WIN": 0, "HALF_WIN": 0, "PUSH": 0, "HALF_LOSS": 0, "LOSS": 0}
    total_stake = 0.0
    total_pnl = 0.0
    clvs: list[float] = []

    for x in items:
        if x.get("clv_pct") is not None:
            clvs.append(float(x["clv_pct"]))
        if x.get("status") == "SETTLED":
            out = str(x.get("outcome") or "").upper()
            if out in counts:
                counts[out] += 1
            total_stake += float(x.get("stake") or 1.0)
            total_pnl += float(x.get("pnl_unit") or 0.0)

    n_set = len(settled)
    wins_half = counts["WIN"] + counts["HALF_WIN"]
    return {
        "total": len(items),
        "settled": n_set,
        "pending": pending,
        "wins": counts["WIN"],
        "half_wins": counts["HALF_WIN"],
        "pushes": counts["PUSH"],
        "half_losses": counts["HALF_LOSS"],
        "losses": counts["LOSS"],
        "win_or_half_rate_pct": round(wins_half / n_set * 100.0, 2) if n_set else 0.0,
        "total_pnl_unit": round(total_pnl, 4),
        "roi_pct": round(total_pnl / total_stake * 100.0, 2) if total_stake > 0 else 0.0,
        "avg_clv_pct": round(sum(clvs) / len(clvs), 2) if clvs else None,
    }


def _classify_week_status(
    week_end: datetime, now_hkt: datetime, pending_count: int
) -> str:
    if now_hkt < week_end:
        return "CURRENT"
    return "PARTIAL_PENDING" if pending_count > 0 else "SETTLED"


def build_weekly_history(
    db_dir: Path = DEFAULT_DB_DIR,
    *,
    now_utc: datetime | None = None,
    run_mode: str = "refresh",
    max_detail_weeks: int = MAX_DETAIL_WEEKS,
    signals_path: Path = SIGNALS_LOG_PATH,
    study_path: Path = ABOVE_FAIR_JSON_PATH,
    snapshots_dir: Path = SNAPSHOTS_DIR,
) -> dict[str, Any]:
    """Build weekly history JSON across Modes 1/2/3 using [Mon 06:00 HKT, next Mon 06:00 HKT)."""
    now_dt_utc = now_utc or datetime.now(timezone.utc)
    now_hkt = now_dt_utc.astimezone(HKT)
    cur_start, cur_end, cur_week_id, cur_week_label = get_week_bounds_hkt(now_hkt)

    results = _read_csv_dicts(db_dir / RESULTS_CSV)
    by_key = {r["match_key"]: r for r in results if r.get("match_key")}
    kickoff_map, clv_map = _load_kickoff_and_clv_enrichment(
        signals_path=signals_path, study_path=study_path, snapshots_dir=snapshots_dir
    )

    modes_payload: dict[str, Any] = {}
    all_week_ids: set[str] = {cur_week_id}

    for mode_num, fname in LEDGER_FILES.items():
        mode_key = f"mode{mode_num}"
        rows = _read_csv_dicts(db_dir / fname)
        buckets: dict[str, dict[str, Any]] = {}

        for row in rows:
            dt_hkt, kickoff_hkt_str = _resolve_row_hkt_dt(row, kickoff_map)
            w_start, w_end, w_id, w_label = get_week_bounds_hkt(dt_hkt)
            all_week_ids.add(w_id)

            res = _match_result_for_ledger(row, by_key, results)
            score_str = ""
            if res and str(res.get("home_goals", "")).strip() != "":
                score_str = f"{int(float(res['home_goals']))}-{int(float(res['away_goals']))}"

            md = str(row.get("match_date") or "")[:10]
            nh = normalize_team_name(row.get("home_team") or "")
            na = normalize_team_name(row.get("away_team") or "")
            mkt = str(row.get("market") or "").upper()
            sel = str(row.get("selection") or "").upper()
            clv_val = _safe_float(row.get("clv_pct"))
            if clv_val is None and mode_num == 1:
                clv_val = clv_map.get((md, nh, na, mkt, sel))

            prob_f = _safe_float(row.get("model_prob"))
            ev_f = _safe_float(row.get("ev_pct"))
            odds_f = _safe_float(row.get("odds"))
            pnl_f = _safe_float(row.get("pnl_unit"))
            stake_f = _safe_float(row.get("stake")) or 1.0

            item = {
                "kickoff_hkt": kickoff_hkt_str,
                "league": row.get("league") or "EPL",
                "home_team": row.get("home_team") or "",
                "away_team": row.get("away_team") or "",
                "market": mkt,
                "selection": sel,
                "line": row.get("line") or "",
                "odds": round(odds_f, 3) if odds_f is not None else None,
                "prob_pct": round(prob_f * 100.0, 2) if prob_f is not None else None,
                "ev_pct": round(ev_f, 2) if ev_f is not None else None,
                "score": score_str,
                "status": str(row.get("status") or "PENDING").upper(),
                "outcome": str(row.get("outcome") or "").upper(),
                "pnl_unit": round(pnl_f, 4) if pnl_f is not None else None,
                "stake": stake_f,
                "clv_pct": round(clv_val, 2) if clv_val is not None else None,
            }
            if w_id not in buckets:
                buckets[w_id] = {
                    "week_id": w_id,
                    "week_start_hkt": w_start.isoformat(),
                    "week_end_hkt": w_end.isoformat(),
                    "label": w_label,
                    "_end_dt": w_end,
                    "items": [],
                }
            buckets[w_id]["items"].append(item)

        # Ensure current week always appears as a selectable entry even if 0 bets so far
        if cur_week_id not in buckets:
            buckets[cur_week_id] = {
                "week_id": cur_week_id,
                "week_start_hkt": cur_start.isoformat(),
                "week_end_hkt": cur_end.isoformat(),
                "label": cur_week_label,
                "_end_dt": cur_end,
                "items": [],
            }

        ordered_ids = sorted(buckets.keys(), reverse=True)
        weeks_list: list[dict[str, Any]] = []
        for idx, wid in enumerate(ordered_ids):
            b = buckets[wid]
            items_sorted = sorted(
                b["items"], key=lambda x: (x["kickoff_hkt"], x["home_team"], x["market"])
            )
            kpi = summarize_week_items(items_sorted)
            status = _classify_week_status(b["_end_dt"], now_hkt, kpi["pending"])
            keep_details = idx < max_detail_weeks
            weeks_list.append(
                {
                    "week_id": wid,
                    "label": b["label"],
                    "week_start_hkt": b["week_start_hkt"],
                    "week_end_hkt": b["week_end_hkt"],
                    "status": status,
                    "kpi": kpi,
                    "details_archived": not keep_details,
                    "items": items_sorted if keep_details else [],
                }
            )

        modes_payload[mode_key] = {
            "weeks_count": len(weeks_list),
            "weeks": weeks_list,
        }

    closed_week_id = f"{(cur_start - timedelta(days=7)):%Y-%m-%d}" if run_mode == "weekly-close" else None
    return {
        "updated_at": now_dt_utc.isoformat(),
        "updated_at_hkt": now_hkt.strftime("%Y-%m-%d %H:%M HKT"),
        "timezone": "Asia/Hong_Kong",
        "week_rule": "[Mon 06:00 HKT, next Mon 06:00 HKT)",
        "current_week_id": cur_week_id,
        "current_week_label": cur_week_label,
        "run_mode": run_mode,
        "last_weekly_close_at": now_dt_utc.isoformat() if run_mode == "weekly-close" else None,
        "closed_week_id": closed_week_id,
        "max_detail_weeks": max_detail_weeks,
        "modes": modes_payload,
    }


def export_weekly_summary_report(
    payload: dict[str, Any],
    report_dir: Path = DEFAULT_REPORT_DIR,
) -> dict[str, Path]:
    """Export weekly summary across all 3 modes to report/weekly_summary_latest.{md,csv}."""
    report_dir.mkdir(parents=True, exist_ok=True)
    md_path = report_dir / "weekly_summary_latest.md"
    csv_path = report_dir / "weekly_summary_latest.csv"

    lines = [
        "# 三模式每週過往紀錄與結算摘要",
        "",
        f"- **更新時間**：`{payload['updated_at_hkt']}`（`{payload['updated_at']}`）",
        f"- **週期規則**：`{payload['week_rule']}`（每逢星期一 `06:00 HKT` 自動結算封存）",
        f"- **目前週期**：`{payload['current_week_label']}`（模式：`{payload['run_mode']}`）",
        "",
        "| 模式 | 週期 (HKT) | 狀態 | 總筆數 | 已結算/待結算 | W/HW/P/HL/L | 勝率% | 總損益 (unit) | ROI% | 平均 CLV% |",
        "| :--- | :--- | :---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: |",
    ]

    csv_rows: list[dict[str, Any]] = []
    mode_labels = {"mode1": "Mode 1 (賠率異動)", "mode2": "Mode 2 (球員評分)", "mode3": "Mode 3 (AI優化)"}

    for mk in ("mode1", "mode2", "mode3"):
        weeks = (payload.get("modes") or {}).get(mk, {}).get("weeks") or []
        for w in weeks:
            k = w["kpi"]
            clv_s = f"{k['avg_clv_pct']:+.2f}%" if k.get("avg_clv_pct") is not None else "--"
            cnt_s = f"{k['wins']}/{k['half_wins']}/{k['pushes']}/{k['half_losses']}/{k['losses']}"
            lines.append(
                f"| {mode_labels[mk]} | {w['label']} | {w['status']} | {k['total']} | "
                f"{k['settled']}/{k['pending']} | {cnt_s} | {k['win_or_half_rate_pct']:.2f}% | "
                f"{k['total_pnl_unit']:+.4f} | {k['roi_pct']:+.2f}% | {clv_s} |"
            )
            csv_rows.append(
                {
                    "模式": mk.upper(),
                    "週期ID": w["week_id"],
                    "週期區間(HKT)": w["label"],
                    "週狀態": w["status"],
                    "總筆數": k["total"],
                    "已結算": k["settled"],
                    "待結算": k["pending"],
                    "全贏": k["wins"],
                    "贏半": k["half_wins"],
                    "走盤": k["pushes"],
                    "輸半": k["half_losses"],
                    "全輸": k["losses"],
                    "勝率含贏半%": k["win_or_half_rate_pct"],
                    "總損益(unit)": k["total_pnl_unit"],
                    "ROI%": k["roi_pct"],
                    "平均CLV%": k["avg_clv_pct"] if k.get("avg_clv_pct") is not None else "",
                }
            )

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=WEEKLY_CSV_HEADERS)
        writer.writeheader()
        writer.writerows(csv_rows)

    ensure_report_readme(report_dir)
    return {"md": md_path, "csv": csv_path}


def run_weekly_history(
    *,
    run_mode: str = "refresh",
    db_dir: Path = DEFAULT_DB_DIR,
    history_path: Path = HISTORY_WEEKLY_PATH,
    public_path: Path = PUBLIC_WEEKLY_PATH,
    report_dir: Path = DEFAULT_REPORT_DIR,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Settle ledgers, build weekly history JSON, write backups & public JSON, export reports."""
    settle_all_ledgers(db_dir=db_dir, now_utc=now_utc)

    # Preserve last_weekly_close_at across daily refreshes
    prev_close_at = None
    prev_closed_id = None
    if run_mode != "weekly-close" and history_path.exists():
        try:
            prev = json.loads(history_path.read_text(encoding="utf-8"))
            prev_close_at = prev.get("last_weekly_close_at")
            prev_closed_id = prev.get("closed_week_id")
        except Exception:  # noqa: BLE001
            pass

    payload = build_weekly_history(db_dir=db_dir, now_utc=now_utc, run_mode=run_mode)
    if run_mode != "weekly-close":
        payload["last_weekly_close_at"] = prev_close_at
        payload["closed_week_id"] = prev_closed_id

    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    public_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )

    export_weekly_summary_report(payload, report_dir=report_dir)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Build weekly settlement history JSON & reports.")
    parser.add_argument(
        "--mode",
        choices=("refresh", "weekly-close"),
        default="refresh",
        help="refresh (daily rolling update) or weekly-close (Monday 06:00 HKT archive).",
    )
    args = parser.parse_args()
    payload = run_weekly_history(run_mode=args.mode)
    size_kb = PUBLIC_WEEKLY_PATH.stat().st_size / 1024 if PUBLIC_WEEKLY_PATH.exists() else 0.0
    print(
        f"Weekly History ({args.mode}) updated at {payload['updated_at_hkt']}: "
        f"current={payload['current_week_id']}, public_size={size_kb:.2f} KB"
    )
    for mk in ("mode1", "mode2", "mode3"):
        weeks = payload["modes"][mk]["weeks"]
        summary_str = ", ".join(
            f"{w['week_id']}({w['status']}:{w['kpi']['total']}b/{w['kpi']['roi_pct']:+.1f}%)"
            for w in weeks
        )
        print(f"  - {mk}: {summary_str}")


if __name__ == "__main__":
    main()
