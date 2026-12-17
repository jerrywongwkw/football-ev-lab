"""Unit tests for unified match_db (AH settlement & ledgers) and Mode 2 leak-free backtest."""

from __future__ import annotations

import csv
from pathlib import Path

from src.common.match_db import (
    RESULTS_HEADERS,
    _write_csv_dicts,
    build_sqlite_view,
    make_match_key,
    settle_all_ledgers,
    settle_asian_handicap,
    upsert_ledger_entries,
    upsert_match_results,
)
from src.common.report_exporter import export_mode2_report
from src.mode2_players.backtest_mode2 import (
    aggregate_players_before_gw,
    run_mode2_backtest,
)


def test_asian_handicap_settlement_lines_and_pnl() -> None:
    # 0 line: Draw -> PUSH
    assert settle_asian_handicap(1, 1, 0.0, "H", 1.95, 1.0) == ("PUSH", 0.0)
    # -0.25 Home on Draw -> HALF_LOSS; Away -> HALF_WIN
    assert settle_asian_handicap(1, 1, -0.25, "H", 2.0, 1.0) == ("HALF_LOSS", -0.5)
    assert settle_asian_handicap(1, 1, -0.25, "A", 1.9, 1.0) == ("HALF_WIN", 0.45)
    # +0.25 Home on Draw -> HALF_WIN; Away -> HALF_LOSS
    assert settle_asian_handicap(0, 0, 0.25, "H", 1.8, 1.0) == ("HALF_WIN", 0.4)
    assert settle_asian_handicap(0, 0, 0.25, "A", 2.1, 1.0) == ("HALF_LOSS", -0.5)
    # +/-0.5 lines
    assert settle_asian_handicap(2, 1, -0.5, "H", 1.9, 1.0) == ("WIN", 0.9)
    assert settle_asian_handicap(1, 1, 0.5, "H", 1.85, 1.0) == ("WIN", 0.85)
    assert settle_asian_handicap(1, 1, -0.5, "H", 1.9, 1.0) == ("LOSS", -1.0)
    # -0.75 Home wins by 1 -> HALF_WIN; Away loses by 1 -> HALF_LOSS
    assert settle_asian_handicap(1, 0, -0.75, "H", 2.0, 1.0) == ("HALF_WIN", 0.5)
    assert settle_asian_handicap(1, 0, -0.75, "A", 1.9, 1.0) == ("HALF_LOSS", -0.5)
    # +0.75 Home loses by 1 -> HALF_LOSS; Away wins by 1 -> HALF_WIN
    assert settle_asian_handicap(0, 1, 0.75, "H", 2.0, 1.0) == ("HALF_LOSS", -0.5)
    assert settle_asian_handicap(0, 1, 0.75, "A", 1.9, 1.0) == ("HALF_WIN", 0.45)
    # -1.0 Home wins by 1 -> PUSH; wins by 2 -> WIN
    assert settle_asian_handicap(2, 1, -1.0, "H", 2.0, 1.0) == ("PUSH", 0.0)
    assert settle_asian_handicap(3, 1, -1.0, "H", 2.0, 1.0) == ("WIN", 1.0)


def test_match_db_dedup_shared_settlement_and_gitignore(tmp_path: Path) -> None:
    gitignore = Path(".gitignore").read_text(encoding="utf-8")
    assert "*.sqlite" in gitignore
    assert "*.db" in gitignore

    mk = make_match_key("2026-10-18", "Man Utd", "Liverpool")
    upsert_match_results(
        [
            {
                "match_key": mk,
                "season": "2627",
                "match_date": "2026-10-18",
                "league": "EPL",
                "home_team": "Manchester United",
                "away_team": "Liverpool",
                "home_goals": 2,
                "away_goals": 1,
                "total_goals": 3,
                "result_1x2": "H",
                "ou25_result": "OVER",
                "btts": "Y",
                "ah_line": 0.25,
                "ah_outcome": "HOME_WIN",
                "result_source": "test",
            }
        ],
        db_dir=tmp_path,
    )

    # Duplicate upsert on Mode 1 (same match_key + market + selection + line) must dedup
    row_m1 = {
        "match_date": "2026-10-18",
        "home_team": "Manchester United",
        "away_team": "Liverpool",
        "market": "HAD",
        "selection": "H",
        "line": "",
        "odds": 2.8,
        "model_prob": 0.4,
        "ev_pct": 12.0,
        "kelly_pct": 2.0,
        "stake": 1.0,
    }
    upsert_ledger_entries(1, [row_m1, dict(row_m1)], db_dir=tmp_path)
    upsert_ledger_entries(
        2,
        [
            {
                "match_date": "2026-10-18",
                "home_team": "Man United",
                "away_team": "Liverpool",
                "market": "HILO",
                "selection": "O",
                "line": 2.5,
                "odds": 1.85,
                "stake": 1.0,
            }
        ],
        db_dir=tmp_path,
    )
    upsert_ledger_entries(
        3,
        [
            {
                "match_date": "2026-10-18",
                "home_team": "Manchester United",
                "away_team": "Liverpool",
                "market": "AH",
                "selection": "A",
                "line": 0.25,
                "odds": 1.95,
                "stake": 1.0,
            }
        ],
        db_dir=tmp_path,
    )

    summary = settle_all_ledgers(db_dir=tmp_path)
    assert summary["modes"]["mode1"]["total"] == 1
    assert summary["modes"]["mode1"]["settled"] == 1
    assert summary["modes"]["mode1"]["total_pnl_unit"] == 1.8
    assert summary["modes"]["mode2"]["settled"] == 1
    assert summary["modes"]["mode2"]["total_pnl_unit"] == 0.85
    assert summary["modes"]["mode3"]["settled"] == 1
    # Home won 2-1 while Home +0.25 -> Away -0.25 loses
    assert summary["modes"]["mode3"]["total_pnl_unit"] == -1.0

    sqlite_path = build_sqlite_view(db_dir=tmp_path)
    assert sqlite_path.exists()


def test_mode2_backtest_zero_leakage_and_report_export(tmp_path: Path) -> None:
    db_dir = tmp_path / "db"
    report_dir = tmp_path / "report"

    # Build 2 teams with 6 GWs; GW 1..5 warmup, GW 6 evaluated.
    # Inject extreme stats in GW 6 to verify GW 6 cumulative features DO NOT see GW 6.
    players_meta = {}
    gw_live: dict[str, dict[str, dict[str, float]]] = {}
    fixtures = []
    db_rows = []

    for team_id, team_name, pos_seq in (
        (1, "Arsenal", ["GK", "D", "D", "D", "D", "M", "M", "M", "M", "F", "F"]),
        (2, "Chelsea", ["GK", "D", "D", "D", "D", "M", "M", "M", "M", "F", "F"]),
    ):
        for idx, pos in enumerate(pos_seq):
            eid = str(team_id * 100 + idx)
            players_meta[eid] = {
                "id": int(eid),
                "player_name": f"{team_name}_P{idx}",
                "web_name": f"{team_name}_P{idx}",
                "team_id": team_id,
                "team_title": team_name,
                "position": pos,
            }

    for gw in range(1, 7):
        gw_map = {}
        is_eval_gw = gw == 6
        for eid, meta in players_meta.items():
            # Arsenal has stronger stats in GW 1..5; GW 6 injects massive Chelsea leak test
            is_ars = meta["team_id"] == 1
            xg_val = 0.0 if is_eval_gw and is_ars else (5.0 if is_eval_gw and not is_ars else (0.35 if is_ars else 0.15))
            gw_map[eid] = {
                "starts": 1.0,
                "minutes": 90.0,
                "goals_scored": 99.0 if (is_eval_gw and not is_ars) else (1.0 if is_ars else 0.0),
                "assists": 0.0,
                "clean_sheets": 0.0,
                "goals_conceded": 1.0,
                "own_goals": 0.0,
                "penalties_saved": 0.0,
                "penalties_missed": 0.0,
                "yellow_cards": 0.0,
                "red_cards": 0.0,
                "saves": 3.0 if meta["position"] == "GK" else 0.0,
                "bps": 25.0 if is_ars else 15.0,
                "creativity": 20.0,
                "threat": 25.0 if is_ars else 10.0,
                "clearances_blocks_interceptions": 3.0,
                "recoveries": 4.0,
                "tackles": 2.0,
                "defensive_contribution": 6.0,
                "expected_goals": xg_val,
                "expected_assists": 0.1,
                "expected_goals_conceded": 0.8 if is_ars else 1.5,
            }
        gw_live[str(gw)] = gw_map
        m_date = f"2026-10-{gw:02d}"
        fixtures.append(
            {
                "id": gw,
                "event": gw,
                "kickoff_time": f"{m_date}T15:00:00Z",
                "team_h": 1,
                "team_a": 2,
                "team_h_name": "Arsenal",
                "team_a_name": "Chelsea",
                "team_h_score": 2,
                "team_a_score": 1,
                "finished": True,
            }
        )
        db_rows.append(
            {
                "match_key": make_match_key(m_date, "Arsenal", "Chelsea"),
                "season": "2627",
                "match_date": m_date,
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
                "ref_h": 2.1,
                "ref_d": 3.4,
                "ref_a": 3.6,
                "ref_o25": 1.85,
                "ref_u25": 1.95,
                "ref_ahh": 1.95,
                "ref_aha": 1.9,
                "result_source": "test",
            }
        )

    _write_csv_dicts(db_dir / "matches_results.csv", RESULTS_HEADERS, db_rows)
    fpl_data = {
        "players_meta": players_meta,
        "finished_gws": [1, 2, 3, 4, 5, 6],
        "fixtures": fixtures,
        "gw_live": gw_live,
    }

    cum_before_6, max_gw = aggregate_players_before_gw(fpl_data, 6)
    assert max_gw == 5
    # Chelsea's GW 6 injected 99 goals must NOT leak into cumulative GW 1..5 features
    chelsea_fw = [p for p in cum_before_6 if p["team_title"] == "Chelsea" and p["pos_group"] == "FW"]
    assert all(p["goals"] == 0 for p in chelsea_fw)

    res = run_mode2_backtest(
        season="2627",
        warmup_gws=5,
        db_dir=db_dir,
        output_json=tmp_path / "mode2_bt.json",
        export_report=False,
        fpl_data=fpl_data,
    )
    assert res["zero_leakage_verified"] is True
    assert res["evaluated_matches"] == 1
    assert res["evaluated_gws"] == [6]

    rep_paths = export_mode2_report(res, report_dir=report_dir)
    assert rep_paths["md"].exists()
    assert rep_paths["csv"].exists()
    raw_csv = rep_paths["csv"].read_bytes()
    assert raw_csv.startswith(b"\xef\xbb\xbf")
    with rep_paths["csv"].open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert rows[0][0] == "類別"
    assert len(rows) > 5
