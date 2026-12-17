import csv
import json
from pathlib import Path

from src.common.report_exporter import (
    MODE1_AH_OU_CSV_HEADERS,
    MODE3_AH_OU_CSV_HEADERS,
    export_mode1_ah_ou_report,
    export_mode3_ah_ou_report,
)
from src.mode1_odds.proxy_backtest import run_ah_ou_proxy_backtest
from src.mode2_players.match_predictor import dixon_coles_matrix, matrix_to_markets
from src.mode3_ai.features_and_models import (
    FEATURE_COLS,
    ah_fair_prob_from_matrix,
    run_walk_forward_ah_ou_backtest,
)
from src.mode3_ai.history_loader import get_mock_history_df


def _write_synthetic_proxy_csv(path: Path, div: str) -> None:
    headers = [
        "Div",
        "Date",
        "HomeTeam",
        "AwayTeam",
        "FTHG",
        "FTAG",
        "FTR",
        "AHh",
        "PAHH",
        "PAHA",
        "B365AHH",
        "B365AHA",
        "AvgAHH",
        "AvgAHA",
        "AHCh",
        "PCAHH",
        "PCAHA",
        "P>2.5",
        "P<2.5",
        "B365>2.5",
        "B365<2.5",
        "Avg>2.5",
        "Avg<2.5",
        "PC>2.5",
        "PC<2.5",
    ]
    rows = [
        # Quarter-ball -0.25: 1-1 draw gives Home half loss, Away half win; soft B365AHH=2.15 vs PAHH=1.95 -> +EV Home
        [div, "01/09/2024", "TeamA", "TeamB", 1, 1, "D", -0.25, 1.95, 1.95, 2.15, 1.80, 2.05, 1.85, -0.25, 1.90, 2.00, 1.85, 2.05, 2.05, 1.85, 1.95, 1.90, 1.80, 2.10],
        # Quarter-ball -0.75: 2-1 Home win -> Home half win; soft B365AHH=2.12 vs PAHH=1.92 -> +EV Home; 3 goals -> Over
        [div, "08/09/2024", "TeamC", "TeamD", 2, 1, "H", -0.75, 1.92, 1.98, 2.12, 1.82, 2.02, 1.88, -0.75, 1.88, 2.02, 1.88, 2.02, 2.10, 1.80, 1.98, 1.88, 1.82, 2.08],
        # Half/whole -0.5: 1-0 Home win -> Home full win; soft B365<2.5=2.15 vs P<2.5=1.95 -> +EV Under
        [div, "15/09/2024", "TeamE", "TeamF", 1, 0, "H", -0.50, 1.90, 2.00, 2.08, 1.84, 1.98, 1.90, -0.50, 1.85, 2.05, 1.95, 1.95, 1.85, 2.15, 1.88, 2.02, 1.98, 1.92],
        # Whole 0.0: 0-0 draw -> AH push; 0 goals -> Under
        [div, "22/09/2024", "TeamG", "TeamH", 0, 0, "D", 0.0, 1.95, 1.95, 2.05, 1.85, 1.96, 1.92, 0.0, 1.92, 1.98, 2.05, 1.85, 1.80, 2.05, 1.85, 1.95, 2.08, 1.82],
    ]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)


def test_mode1_ah_ou_proxy_backtest_opening_parity_and_core3(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True)
    for lg in ("E0", "SP1", "D1", "I1"):
        _write_synthetic_proxy_csv(cache_dir / f"{lg}_2425.csv", lg)

    out_json = tmp_path / "mode1_ah_ou_backtest.json"
    res = run_ah_ou_proxy_backtest(
        leagues=["E0", "SP1", "D1", "I1"],
        seasons=["2425"],
        cache_dir=cache_dir,
        output_path=out_json,
    )
    assert out_json.exists()
    assert res["ah"]["total_matches"] == 16
    assert res["ah"]["core_3_matches"] == 12
    assert res["ou25"]["total_matches"] == 16
    assert res["ou25"]["core_3_matches"] == 12

    # Check quarter-ball vs half/whole breakdown exists and sums to total matches
    ah_line_types = res["ah"]["all_6_by_line_type"]
    assert ah_line_types["quarter"]["ev_0"]["bets"] > 0
    assert ah_line_types["half_or_whole"]["ev_0"]["bets"] > 0

    # Core 3 tiers (B365 vs opening PAHH/PAHA) should include pushes & CLV vs PCAHH/PCAHA
    core_ev2 = res["ah"]["core_3_tiers"]["ev_2"]
    assert core_ev2["bets"] > 0
    assert "pushes" in core_ev2
    assert "avg_clv_pct" in core_ev2 and core_ev2["avg_clv_pct"] is not None

    # Check Over/Under split exists
    ou_sides = res["ou25"]["core_3_by_side"]
    assert set(ou_sides.keys()) >= {"OVER", "UNDER"}


def test_ah_fair_prob_from_matrix_monotonic_and_consistent():
    mat_strong_home = dixon_coles_matrix(2.2, 0.8)
    mat_even = dixon_coles_matrix(1.3, 1.3)
    mat_strong_away = dixon_coles_matrix(0.8, 2.2)

    p_home_strong = ah_fair_prob_from_matrix(mat_strong_home, -0.5)
    p_home_even = ah_fair_prob_from_matrix(mat_even, -0.5)
    p_home_weak = ah_fair_prob_from_matrix(mat_strong_away, -0.5)

    assert 0.0 < p_home_weak < p_home_even < p_home_strong < 1.0
    # For -0.5 AH line, no push is possible so AH home win prob equals 1X2 home win prob (rounded to 4dp in matrix_to_markets)
    mkts = matrix_to_markets(mat_even)
    assert abs(p_home_even - mkts["probs_1x2"]["H"]) < 1e-4

    # Quarter-ball -0.25 prob must lie between 0.0 and -0.5 prob
    p_0 = ah_fair_prob_from_matrix(mat_even, 0.0)
    p_q = ah_fair_prob_from_matrix(mat_even, -0.25)
    p_h = ah_fair_prob_from_matrix(mat_even, -0.5)
    assert p_h < p_q < p_0


def test_mode3_walk_forward_ah_ou_no_closing_leakage():
    for col in FEATURE_COLS:
        assert not col.startswith("close_")
        assert "PSC" not in col and "PCAH" not in col and "PC>" not in col

    df = get_mock_history_df(240)
    res = run_walk_forward_ah_ou_backtest(df, min_train_matches=100, step_size=50)
    assert "ou25" in res and "ah" in res

    for mkt, c_key in (("ou25", "model_c_ou"), ("ah", "model_c_ah")):
        pin = res[mkt]["subsets"]["pinnacle_subset"]
        assert pin["matches"] > 0
        metrics = pin["metrics"]
        assert "model_a_dc" in metrics
        assert c_key in metrics
        assert "market_baseline" in metrics
        assert metrics[c_key]["log_loss"] > 0
        tiers = pin["stratified_ev"]
        assert "ev_2" in tiers
        assert "unfiltered" in tiers["ev_2"]
        assert "filtered" in tiers["ev_2"]


def test_report_exporters_ah_ou_write_md_and_bom_csv(tmp_path: Path):
    df = get_mock_history_df(240)
    m3_bt = run_walk_forward_ah_ou_backtest(df, min_train_matches=100, step_size=50)
    m3_payload = {
        "updated_at": "2026-12-18T00:00:00+00:00",
        "league": "EPL",
        "history_matches": len(df),
        "seasons": ["2223", "2324"],
        **m3_bt,
    }
    m3_paths = export_mode3_ah_ou_report(m3_payload, report_dir=tmp_path)
    assert m3_paths["md"].exists()
    assert m3_paths["csv"].exists()
    raw_m3_csv = m3_paths["csv"].read_bytes()
    assert raw_m3_csv.startswith(b"\xef\xbb\xbf")
    with m3_paths["csv"].open("r", encoding="utf-8-sig", newline="") as f:
        header = next(csv.reader(f))
    assert header == MODE3_AH_OU_CSV_HEADERS

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    for lg in ("E0", "SP1", "D1"):
        _write_synthetic_proxy_csv(cache_dir / f"{lg}_2425.csv", lg)
    m1_res = run_ah_ou_proxy_backtest(
        leagues=["E0", "SP1", "D1"],
        seasons=["2425"],
        cache_dir=cache_dir,
        output_path=tmp_path / "m1.json",
    )
    m1_paths = export_mode1_ah_ou_report(m1_res, report_dir=tmp_path)
    assert m1_paths["md"].exists()
    assert m1_paths["csv"].exists()
    raw_m1_csv = m1_paths["csv"].read_bytes()
    assert raw_m1_csv.startswith(b"\xef\xbb\xbf")
    with m1_paths["csv"].open("r", encoding="utf-8-sig", newline="") as f:
        header1 = next(csv.reader(f))
    assert header1 == MODE1_AH_OU_CSV_HEADERS
    assert json.loads((tmp_path / "m1.json").read_text(encoding="utf-8"))["ah"]["core_3_matches"] == 12
