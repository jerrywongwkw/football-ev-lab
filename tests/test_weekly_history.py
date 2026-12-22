"""Unit tests for weekly settlement history ([Mon 06:00 HKT, next Mon 06:00 HKT)) & workflow guards."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from src.common.ci_git_sync import is_allowed_generated_path
from src.common.match_db import LEDGER_FILES, upsert_ledger_entries, upsert_match_results
from src.common.weekly_history import (
    HKT,
    MAX_HISTORY_WEEKS,
    WEEKLY_CSV_HEADERS,
    get_week_bounds_hkt,
    run_weekly_history,
)


def test_monday_0600_hkt_boundary_exact():
    # Monday 2026-12-21 05:59:59 HKT belongs to previous week [2026-12-14 06:00, 2026-12-21 06:00)
    dt_before = datetime(2026, 12, 21, 5, 59, 59, tzinfo=HKT)
    ws_b, we_b, wid_b, lbl_b = get_week_bounds_hkt(dt_before)
    assert wid_b == "2026-12-14"
    assert ws_b == datetime(2026, 12, 14, 6, 0, 0, tzinfo=HKT)
    assert we_b == datetime(2026, 12, 21, 6, 0, 0, tzinfo=HKT)
    assert lbl_b == "2026-12-14 06:00 ~ 2026-12-21 06:00 HKT"

    # Monday 2026-12-21 06:00:00 HKT starts new week [2026-12-21 06:00, 2026-12-28 06:00)
    dt_at = datetime(2026, 12, 21, 6, 0, 0, tzinfo=HKT)
    ws_a, we_a, wid_a, lbl_a = get_week_bounds_hkt(dt_at)
    assert wid_a == "2026-12-21"
    assert ws_a == datetime(2026, 12, 21, 6, 0, 0, tzinfo=HKT)
    assert we_a == datetime(2026, 12, 28, 6, 0, 0, tzinfo=HKT)
    assert lbl_a == "2026-12-21 06:00 ~ 2026-12-28 06:00 HKT"

    # Equivalent UTC timestamp: Sunday 2026-12-20 22:00:00 UTC == Mon 2026-12-21 06:00:00 HKT
    _, _, wid_utc, _ = get_week_bounds_hkt("2026-12-20T22:00:00+00:00")
    assert wid_utc == "2026-12-21"
    _, _, wid_utc_before, _ = get_week_bounds_hkt("2026-12-20T21:59:00+00:00")
    assert wid_utc_before == "2026-12-14"


def test_weekly_history_ah_half_push_pending_and_json_report(tmp_path: Path):
    db_dir = tmp_path / "db"
    hist_json = tmp_path / "history" / "weekly_history.json"
    pub_json = tmp_path / "public" / "weekly_history.json"
    rep_dir = tmp_path / "report"

    # 3 matches in previous week (2026-12-14..21 06:00 HKT), 1 pending match in previous week
    upsert_match_results(
        [
            {
                "match_key": "2026-12-19|arsenal|chelsea",
                "season": "2627",
                "match_date": "2026-12-19",
                "league": "EPL",
                "home_team": "Arsenal",
                "away_team": "Chelsea",
                "home_goals": 2,
                "away_goals": 1,
                "total_goals": 3,
                "result_1x2": "H",
                "ou25_result": "OVER",
                "btts": "Y",
                "ah_line": -0.75,
                "ah_outcome": "HOME_HALF_WIN",
                "result_source": "test",
            },
            {
                "match_key": "2026-12-19|liverpool|everton",
                "season": "2627",
                "match_date": "2026-12-19",
                "league": "EPL",
                "home_team": "Liverpool",
                "away_team": "Everton",
                "home_goals": 1,
                "away_goals": 1,
                "total_goals": 2,
                "result_1x2": "D",
                "ou25_result": "UNDER",
                "btts": "Y",
                "ah_line": -0.25,
                "ah_outcome": "AWAY_HALF_WIN",
                "result_source": "test",
            },
            {
                "match_key": "2026-12-20|manchester city|spurs",
                "season": "2627",
                "match_date": "2026-12-20",
                "league": "EPL",
                "home_team": "Manchester City",
                "away_team": "Spurs",
                "home_goals": 1,
                "away_goals": 0,
                "total_goals": 1,
                "result_1x2": "H",
                "ou25_result": "UNDER",
                "btts": "N",
                "ah_line": -1.0,
                "ah_outcome": "PUSH",
                "result_source": "test",
            },
        ],
        db_dir=db_dir,
    )

    # Mode 1: HALF_WIN (+0.5), HALF_LOSS (-0.5), PUSH (0.0), plus 1 PENDING in same previous week
    upsert_ledger_entries(
        1,
        [
            {
                "recorded_at": "2026-12-19T12:00:00+00:00",
                "league": "EPL",
                "match_date": "2026-12-19",
                "home_team": "Arsenal",
                "away_team": "Chelsea",
                "market": "AH",
                "selection": "H",
                "line": "-0.75",
                "odds": 2.0,
                "model_prob": 0.52,
                "ev_pct": 4.0,
            },
            {
                "recorded_at": "2026-12-19T14:00:00+00:00",
                "league": "EPL",
                "match_date": "2026-12-19",
                "home_team": "Liverpool",
                "away_team": "Everton",
                "market": "AH",
                "selection": "H",
                "line": "-0.25",
                "odds": 2.0,
                "model_prob": 0.51,
                "ev_pct": 2.0,
            },
            {
                "recorded_at": "2026-12-20T12:00:00+00:00",
                "league": "EPL",
                "match_date": "2026-12-20",
                "home_team": "Manchester City",
                "away_team": "Spurs",
                "market": "AH",
                "selection": "H",
                "line": "-1.0",
                "odds": 2.0,
                "model_prob": 0.51,
                "ev_pct": 2.0,
            },
            {
                "recorded_at": "2026-12-20T16:00:00+00:00",
                "league": "EPL",
                "match_date": "2026-12-20",
                "home_team": "Fulham",
                "away_team": "Wolves",
                "market": "HAD",
                "selection": "H",
                "line": "",
                "odds": 2.1,
                "model_prob": 0.50,
                "ev_pct": 5.0,
            },
        ],
        db_dir=db_dir,
    )

    now_mon_close = datetime(2026, 12, 21, 6, 5, 0, tzinfo=HKT).astimezone(timezone.utc)
    payload = run_weekly_history(
        run_mode="weekly-close",
        db_dir=db_dir,
        history_path=hist_json,
        public_path=pub_json,
        report_dir=rep_dir,
        now_utc=now_mon_close,
    )

    assert hist_json.exists() and pub_json.exists()
    assert payload["current_week_id"] == "2026-12-21"
    assert payload["closed_week_id"] == "2026-12-14"

    m1_weeks = {w["week_id"]: w for w in payload["modes"]["mode1"]["weeks"]}
    assert m1_weeks["2026-12-21"]["status"] == "CURRENT"
    prev_w = m1_weeks["2026-12-14"]
    assert prev_w["status"] == "PARTIAL_PENDING"
    kpi = prev_w["kpi"]
    assert kpi["total"] == 4
    assert kpi["settled"] == 3
    assert kpi["pending"] == 1
    assert kpi["half_wins"] == 1
    assert kpi["half_losses"] == 1
    assert kpi["pushes"] == 1
    assert kpi["total_pnl_unit"] == 0.0

    # Verify UTF-8 BOM CSV report
    csv_path = rep_dir / "weekly_summary_latest.csv"
    assert csv_path.exists()
    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf")
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        assert next(csv.reader(f)) == WEEKLY_CSV_HEADERS


def test_weekly_workflow_ci_guard_dashboard_size_and_js_balance():
    wf = Path(".github/workflows/weekly_settlement.yml").read_text(encoding="utf-8")
    assert "0 22 * * 0" in wf
    assert "group: dashboard-deploy" in wf
    assert "cancel-in-progress: false" in wf
    assert "src.common.weekly_history --mode weekly-close" in wf
    assert "src.common.ci_git_sync" in wf
    assert "--force" not in wf

    daily_wf = Path(".github/workflows/daily_settlement.yml").read_text(encoding="utf-8")
    assert "src.common.weekly_history --mode refresh" in daily_wf
    assert "public/data/weekly_history.json" in daily_wf

    assert is_allowed_generated_path("public/data/weekly_history.json")
    assert is_allowed_generated_path("data/history/weekly_history.json")

    dash_path = Path("public/data/dashboard_live.json")
    assert dash_path.exists()
    assert dash_path.stat().st_size < 150 * 1024

    app_js = Path("public/app.js").read_text(encoding="utf-8")
    assert app_js.count("(") == app_js.count(")")
    assert app_js.count("[") == app_js.count("]")
    assert app_js.count("{") == app_js.count("}")

    idx_html = Path("public/index.html").read_text(encoding="utf-8")
    # All 3 weekly history cards must be default collapsed (no open attribute on them)
    assert idx_html.count("每週過往紀錄（週一 06:00 HKT 結算）") == 3
    assert idx_html.count("僅顯示最近 12 週（週一 06:00 HKT 結算）") == 3
    assert "weekly_history.json" in app_js
    assert "const MAX_WEEKLY_HISTORY = 12;" in app_js
    assert ".slice(0, MAX_WEEKLY_HISTORY)" in app_js


def test_weekly_history_caps_at_12_weeks_without_truncating_db(tmp_path: Path):
    db_dir = tmp_path / "db"
    hist_json = tmp_path / "history" / "weekly_history.json"
    pub_json = tmp_path / "public" / "weekly_history.json"
    rep_dir = tmp_path / "report"

    # Build 15 consecutive weekly bets ending on the week of 2026-12-21
    base_mon = datetime(2026, 12, 21, 12, 0, 0, tzinfo=HKT)
    entries = []
    expected_all_wids = []
    for w_idx in range(15):
        dt_hkt = base_mon - timedelta(days=7 * w_idx)
        _, _, wid, _ = get_week_bounds_hkt(dt_hkt)
        expected_all_wids.append(wid)
        entries.append(
            {
                "recorded_at": dt_hkt.astimezone(timezone.utc).isoformat(),
                "league": "EPL",
                "match_date": dt_hkt.strftime("%Y-%m-%d"),
                "home_team": f"Home{w_idx}",
                "away_team": f"Away{w_idx}",
                "market": "HAD",
                "selection": "H",
                "line": "",
                "odds": 2.0,
                "model_prob": 0.52,
                "ev_pct": 4.0,
            }
        )
    upsert_ledger_entries(1, entries, db_dir=db_dir)

    now_utc = datetime(2026, 12, 22, 12, 0, 0, tzinfo=HKT).astimezone(timezone.utc)
    payload = run_weekly_history(
        run_mode="refresh",
        db_dir=db_dir,
        history_path=hist_json,
        public_path=pub_json,
        report_dir=rep_dir,
        now_utc=now_utc,
    )

    assert MAX_HISTORY_WEEKS == 12
    assert payload["max_weeks"] == 12
    assert "older_weeks" not in payload
    m1_weeks = payload["modes"]["mode1"]["weeks"]
    assert payload["modes"]["mode1"]["weeks_count"] == 12
    assert len(m1_weeks) == 12
    assert [w["week_id"] for w in m1_weeks] == expected_all_wids[:12]
    for w in m1_weeks:
        assert "details_archived" not in w
        assert len(w["items"]) == 1
    for excluded_wid in expected_all_wids[12:]:
        assert excluded_wid not in {w["week_id"] for w in m1_weeks}

    # Verify CSV report has exactly 12 MODE1 rows and BOM intact
    csv_path = rep_dir / "weekly_summary_latest.csv"
    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf")
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    m1_csv_rows = [r for r in rows if r["模式"] == "MODE1"]
    assert len(m1_csv_rows) == 12
    assert [r["週期ID"] for r in m1_csv_rows] == expected_all_wids[:12]

    # Verify underlying DB CSV still keeps ALL 15 raw rows untouched
    with (db_dir / LEDGER_FILES[1]).open("r", encoding="utf-8-sig", newline="") as f:
        raw_ledger_rows = list(csv.DictReader(f))
    assert len(raw_ledger_rows) == 15

    # Verify < 12 weeks modes (mode2 has 0 bets -> 1 CURRENT week) work without error
    assert len(payload["modes"]["mode2"]["weeks"]) == 1

