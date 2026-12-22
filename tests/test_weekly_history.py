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


def test_weekly_history_zero_bet_modes_and_three_panel_dom_integrity(tmp_path: Path):
    from html.parser import HTMLParser

    # 1. Verify backend outputs mode1, mode2, mode3 even when all 3 have 0 ledger rows
    db_dir = tmp_path / "empty_db"
    hist_json = tmp_path / "hist.json"
    pub_json = tmp_path / "pub.json"
    rep_dir = tmp_path / "rep"
    now_utc = datetime(2026, 12, 22, 12, 0, 0, tzinfo=HKT).astimezone(timezone.utc)
    payload = run_weekly_history(
        run_mode="refresh",
        db_dir=db_dir,
        history_path=hist_json,
        public_path=pub_json,
        report_dir=rep_dir,
        now_utc=now_utc,
    )
    assert set(payload["modes"].keys()) == {"mode1", "mode2", "mode3"}
    for mk in ("mode1", "mode2", "mode3"):
        ws = payload["modes"][mk]["weeks"]
        assert len(ws) == 1
        assert ws[0]["status"] == "CURRENT"
        assert ws[0]["kpi"]["total"] == 0
        assert ws[0]["kpi"]["total_pnl_unit"] == 0.0
        assert ws[0]["kpi"]["roi_pct"] == 0.0

    # 2. Verify public/index.html places unique weekly IDs inside each of the 3 mode panels
    class _SectionTracker(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.stack: list[tuple[str, str]] = []
            self.id_counts: dict[str, int] = {}
            self.weekly_parents: dict[str, list[str]] = {}
            self.weekly_details_open: list[bool] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            ad = dict(attrs)
            if tag not in {"meta", "link", "input", "br", "hr", "img"}:
                self.stack.append((tag, ad.get("id") or ""))
            el_id = ad.get("id")
            if el_id:
                self.id_counts[el_id] = self.id_counts.get(el_id, 0) + 1
                if "weekly" in el_id:
                    self.weekly_parents[el_id] = [sid for t, sid in self.stack if t == "section"]
                    # Check enclosing <details> is NOT default open
                    enclosing_details = [
                        (t, sid) for t, sid in self.stack if t == "details"
                    ]
                    assert len(enclosing_details) == 1
            if tag == "details":
                # Track open attr on stack marker
                self.stack[-1] = (tag, "open" if "open" in ad else "closed")
            if el_id and el_id.endswith("-weekly-badge"):
                self.weekly_details_open.append(
                    any(t == "details" and sid == "open" for t, sid in self.stack)
                )

        def handle_endtag(self, tag: str) -> None:
            for i in range(len(self.stack) - 1, -1, -1):
                if self.stack[i][0] == tag:
                    self.stack = self.stack[:i]
                    break

    html_txt = Path("public/index.html").read_text(encoding="utf-8")
    tr = _SectionTracker()
    tr.feed(html_txt)
    assert all(cnt == 1 for cnt in tr.id_counts.values()), "Duplicate DOM IDs found"
    assert tr.weekly_details_open == [False, False, False], "Weekly cards must default collapsed"
    for prefix, panel in (("m1", "panel-mode1"), ("m2", "panel-mode2"), ("m3", "panel-mode3")):
        for suffix in ("badge", "select", "status", "kpi", "tbody", "mobile"):
            el_id = f"{prefix}-weekly-{suffix}"
            assert tr.weekly_parents.get(el_id) == [panel], f"{el_id} misplaced: {tr.weekly_parents.get(el_id)}"

    # 3. Verify app.js explicitly renders all 3 modes and firebase.json disables root / caching
    app_js = Path("public/app.js").read_text(encoding="utf-8")
    assert '["mode1", "mode2", "mode3"].forEach' in app_js
    assert "renderWeeklyMode(" in app_js
    assert "本週暫無紀錄，每逢週一 06:00 HKT 自動結算更新" in app_js

    fb = json.loads(Path("firebase.json").read_text(encoding="utf-8"))
    sources = {h["source"] for h in fb["hosting"]["headers"]}
    assert "/" in sources and "**/*.html" in sources


