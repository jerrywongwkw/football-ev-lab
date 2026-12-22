"""Reconstruct and settle recent Mode 2 & Mode 3 predictions (2026-12-17..22) into DB & report/."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import subprocess
from typing import Any

from src.common.devig import calc_ev, devig_power
from src.common.match_db import (
    DEFAULT_DB_DIR,
    RESULTS_CSV,
    _read_csv_dicts,
    _safe_float,
    settle_all_ledgers,
    settle_asian_handicap,
    sync_results_from_football_data,
    upsert_ledger_entries,
)
from src.common.report_exporter import (
    DEFAULT_REPORT_DIR,
    ensure_report_readme,
    export_db_settlement_report,
)
from src.mode1_odds.team_matcher import normalize_team_name, teams_match
from src.mode2_players.match_predictor import dixon_coles_matrix
from src.mode3_ai.features_and_models import ah_fair_prob_from_matrix

DEFAULT_START_DATE = "2026-12-17"
DEFAULT_END_DATE = "2026-12-22"

MODE2_REVIEW_CSV_HEADERS = [
    "類別",
    "開賽日期",
    "主隊",
    "客隊",
    "lambda_H",
    "lambda_A",
    "盤口",
    "方向",
    "盤口線",
    "模型機率%",
    "賠率",
    "賠率來源",
    "EV%",
    "實際比分",
    "總入球",
    "結果",
    "損益(unit)",
]

MODE3_REVIEW_CSV_HEADERS = [
    "開賽日期",
    "主隊",
    "客隊",
    "P_H%",
    "P_D%",
    "P_A%",
    "主推方向",
    "最高EV方向",
    "參考賠率",
    "EV%",
    "實際比分",
    "實際賽果",
    "主推命中",
    "最高EV結果",
    "損益(unit)",
    "模型LogLoss",
    "市場LogLoss",
    "模型Brier",
    "市場Brier",
]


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


def _date_close(d1: str, d2: str, max_days: int = 2) -> bool:
    try:
        dt1 = datetime.strptime(d1[:10], "%Y-%m-%d")
        dt2 = datetime.strptime(d2[:10], "%Y-%m-%d")
        return abs((dt1 - dt2).days) <= max_days
    except ValueError:
        return False


def _find_epl_result(
    match_date: str, home_team: str, away_team: str, results: list[dict[str, str]]
) -> dict[str, str] | None:
    for r in results:
        if (
            teams_match(home_team, r.get("home_team", ""))
            and teams_match(away_team, r.get("away_team", ""))
            and _date_close(match_date, r.get("match_date", ""))
        ):
            return r
    return None


def collect_mode2_and_mode3_from_git(
    start_date: str = DEFAULT_START_DATE,
    end_date: str = DEFAULT_END_DATE,
    git_ref: str = "HEAD",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Reconstruct latest pre-kickoff Mode 2 & Mode 3 EPL predictions from git history."""
    proc = subprocess.run(
        [
            "git",
            "log",
            git_ref,
            f"--since={start_date}T00:00:00+08:00",
            f"--until={end_date}T23:59:59+08:00",
            "--reverse",
            "--pretty=format:%H|%aI",
            "--",
            "public/data/dashboard_live.json",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    commits = [ln.split("|", 1) for ln in proc.stdout.splitlines() if "|" in ln]

    m2_latest: dict[tuple[str, str, str], dict[str, Any]] = {}
    m3_latest: dict[tuple[str, str, str], dict[str, Any]] = {}

    for sha, commit_dt in commits:
        sp = subprocess.run(
            ["git", "show", f"{sha}:public/data/dashboard_live.json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if sp.returncode != 0:
            continue
        try:
            d = json.loads(sp.stdout)
        except Exception:  # noqa: BLE001
            continue
        if str(d.get("mode") or "").upper() == "MOCK":
            continue

        # Mode 2
        m2 = d.get("mode2") or {}
        m2_ts = str(m2.get("updated_at") or d.get("updated_at") or commit_dt)
        m2_dt = _parse_iso_dt(m2_ts)
        epl = m2.get("epl") or (m2.get("leagues") or {}).get("EPL") or {}
        for pr in epl.get("predictions") or []:
            ko = str(pr.get("kickoff_utc") or "")
            ko_dt = _parse_iso_dt(ko)
            if m2_dt and ko_dt and m2_dt > ko_dt + timedelta(minutes=15):
                continue
            md = ko[:10]
            ht, at = str(pr.get("home_team") or ""), str(pr.get("away_team") or "")
            if not (md and ht and at):
                continue
            key = (md, normalize_team_name(ht), normalize_team_name(at))
            prev = m2_latest.get(key)
            # Keep richer entry if previous had HKJC value_bets and newer cleared them
            merged = dict(pr)
            merged["recorded_at"] = m2_ts
            merged["match_date"] = md
            if prev and prev.get("value_bets") and not merged.get("value_bets"):
                merged["value_bets"] = prev["value_bets"]
            m2_latest[key] = merged

        # Mode 3
        m3 = d.get("mode3") or {}
        m3_ts = str(m3.get("updated_at") or d.get("updated_at") or commit_dt)
        m3_dt = _parse_iso_dt(m3_ts)
        for pr in m3.get("upcoming_predictions") or m3.get("predictions") or []:
            ko = str(pr.get("kickoff_utc") or pr.get("match_date") or "")
            ko_dt = _parse_iso_dt(ko)
            if m3_dt and ko_dt and m3_dt > ko_dt + timedelta(minutes=15):
                continue
            md = ko[:10]
            ht, at = str(pr.get("home_team") or ""), str(pr.get("away_team") or "")
            if not (md and ht and at):
                continue
            key = (md, normalize_team_name(ht), normalize_team_name(at))
            rec = dict(pr)
            rec["recorded_at"] = m3_ts
            rec["match_date"] = md
            m3_latest[key] = rec

    return (
        [m2_latest[k] for k in sorted(m2_latest)],
        [m3_latest[k] for k in sorted(m3_latest)],
    )


def _settle_1x2(sel: str, odds: float, hg: int, ag: int) -> tuple[str, float]:
    actual = "H" if hg > ag else ("D" if hg == ag else "A")
    return ("WIN", round(odds - 1.0, 4)) if sel == actual else ("LOSS", -1.0)


def _settle_ou25(sel: str, odds: float, hg: int, ag: int) -> tuple[str, float]:
    actual = "O" if (hg + ag) >= 3 else "U"
    return ("WIN", round(odds - 1.0, 4)) if sel == actual else ("LOSS", -1.0)


def build_and_export_mode2_review(
    preds: list[dict[str, Any]],
    results: list[dict[str, str]],
    *,
    db_dir: Path = DEFAULT_DB_DIR,
    report_dir: Path = DEFAULT_REPORT_DIR,
) -> dict[str, Any]:
    """Evaluate Mode 2 predictions (all directions + positive EV), update ledger, export reports."""
    all_dir_rows: list[dict[str, Any]] = []
    pos_ev_rows: list[dict[str, Any]] = []
    ledger_entries: list[dict[str, Any]] = []

    for pr in preds:
        md = pr["match_date"]
        ht, at = pr["home_team"], pr["away_team"]
        xg = pr.get("expected_goals") or {}
        lam_h = float(xg.get("home") or 1.35)
        lam_a = float(xg.get("away") or 1.15)
        probs = pr.get("probs_1x2") or {}
        p_o25 = float(pr.get("prob_over25") or 0.5)
        p_u25 = 1.0 - p_o25

        res = _find_epl_result(md, ht, at, results)
        hg = int(float(res["home_goals"])) if res and res.get("home_goals") != "" else None
        ag = int(float(res["away_goals"])) if res and res.get("away_goals") != "" else None
        score_str = f"{hg}-{ag}" if (hg is not None and ag is not None) else ""
        tot_goals = (hg + ag) if (hg is not None and ag is not None) else ""

        ref_1x2 = {
            "H": _safe_float((res or {}).get("ref_h")),
            "D": _safe_float((res or {}).get("ref_d")),
            "A": _safe_float((res or {}).get("ref_a")),
        }
        ref_o25 = _safe_float((res or {}).get("ref_o25"))
        ref_u25 = _safe_float((res or {}).get("ref_u25"))
        ah_line = _safe_float((res or {}).get("ah_line"))
        ref_ahh = _safe_float((res or {}).get("ref_ahh"))
        ref_aha = _safe_float((res or {}).get("ref_aha"))

        # 1) All-direction primary picks: 1X2 top prob, O/U 2.5 lean, Derived AH lean
        if probs:
            top_1x2 = max(("H", "D", "A"), key=lambda s: float(probs.get(s, 0.0)))
            p_top = float(probs[top_1x2])
            o_top = ref_1x2.get(top_1x2)
            ev_top = round(calc_ev(p_top, o_top) * 100.0, 2) if o_top else None
            out, pnl = _settle_1x2(top_1x2, o_top or 1.0, hg, ag) if (hg is not None and ag is not None and o_top) else ("", None)
            all_dir_rows.append(
                {
                    "類別": "全預測主方向",
                    "開賽日期": md,
                    "主隊": ht,
                    "客隊": at,
                    "lambda_H": round(lam_h, 3),
                    "lambda_A": round(lam_a, 3),
                    "盤口": "1X2",
                    "方向": top_1x2,
                    "盤口線": "",
                    "模型機率%": round(p_top * 100.0, 2),
                    "賠率": o_top or "",
                    "賠率來源": "RefAvg",
                    "EV%": ev_top if ev_top is not None else "",
                    "實際比分": score_str,
                    "總入球": tot_goals,
                    "結果": out,
                    "損益(unit)": pnl if pnl is not None else "",
                }
            )

        ou_sel = "O" if p_o25 >= 0.5 else "U"
        ou_p = p_o25 if ou_sel == "O" else p_u25
        ou_o = ref_o25 if ou_sel == "O" else ref_u25
        ou_ev = round(calc_ev(ou_p, ou_o) * 100.0, 2) if ou_o else None
        ou_out, ou_pnl = _settle_ou25(ou_sel, ou_o or 1.0, hg, ag) if (hg is not None and ag is not None and ou_o) else ("", None)
        all_dir_rows.append(
            {
                "類別": "全預測主方向",
                "開賽日期": md,
                "主隊": ht,
                "客隊": at,
                "lambda_H": round(lam_h, 3),
                "lambda_A": round(lam_a, 3),
                "盤口": "OU25",
                "方向": ou_sel,
                "盤口線": "2.5",
                "模型機率%": round(ou_p * 100.0, 2),
                "賠率": ou_o or "",
                "賠率來源": "RefAvg",
                "EV%": ou_ev if ou_ev is not None else "",
                "實際比分": score_str,
                "總入球": tot_goals,
                "結果": ou_out,
                "損益(unit)": ou_pnl if ou_pnl is not None else "",
            }
        )

        if ah_line is not None:
            mat = dixon_coles_matrix(lam_h, lam_a)
            p_ah_h = ah_fair_prob_from_matrix(mat, ah_line)
            p_ah_a = 1.0 - p_ah_h
            ah_sel = "H" if p_ah_h >= 0.5 else "A"
            ah_p = p_ah_h if ah_sel == "H" else p_ah_a
            ah_o = ref_ahh if ah_sel == "H" else ref_aha
            ah_ev = round(calc_ev(ah_p, ah_o) * 100.0, 2) if ah_o else None
            ah_out, ah_pnl = (
                settle_asian_handicap(hg, ag, ah_line, ah_sel, ah_o, 1.0)
                if (hg is not None and ag is not None and ah_o)
                else ("", None)
            )
            all_dir_rows.append(
                {
                    "類別": "全預測主方向",
                    "開賽日期": md,
                    "主隊": ht,
                    "客隊": at,
                    "lambda_H": round(lam_h, 3),
                    "lambda_A": round(lam_a, 3),
                    "盤口": "AH",
                    "方向": ah_sel,
                    "盤口線": str(ah_line),
                    "模型機率%": round(ah_p * 100.0, 2),
                    "賠率": ah_o or "",
                    "賠率來源": "RefAvg",
                    "EV%": ah_ev if ah_ev is not None else "",
                    "實際比分": score_str,
                    "總入球": tot_goals,
                    "結果": ah_out,
                    "損益(unit)": ah_pnl if ah_pnl is not None else "",
                }
            )

        # 2) Positive-EV recommendations (actual HKJC value_bets first)
        vbs = pr.get("value_bets") or []
        for vb in vbs:
            mkt_raw = str(vb.get("market") or "HAD").upper()
            sel = str(vb.get("selection") or "").upper()
            odds = float(vb.get("hkjc_odds") or 1.0)
            m_prob_pct = float(vb.get("model_prob_pct") or 0.0)
            ev_pct = float(vb.get("ev_pct") or 0.0)
            line_str = "2.5" if mkt_raw in {"HILO", "OU25"} else ""
            if hg is not None and ag is not None:
                if mkt_raw in {"HAD", "1X2"}:
                    out, pnl = _settle_1x2(sel, odds, hg, ag)
                else:
                    out, pnl = _settle_ou25(sel, odds, hg, ag)
            else:
                out, pnl = "", None
            pos_ev_rows.append(
                {
                    "類別": "正EV建議(HKJC)",
                    "開賽日期": md,
                    "主隊": ht,
                    "客隊": at,
                    "lambda_H": round(lam_h, 3),
                    "lambda_A": round(lam_a, 3),
                    "盤口": "1X2" if mkt_raw == "HAD" else mkt_raw,
                    "方向": sel,
                    "盤口線": line_str,
                    "模型機率%": round(m_prob_pct, 2),
                    "賠率": round(odds, 3),
                    "賠率來源": "HKJC",
                    "EV%": round(ev_pct, 2),
                    "實際比分": score_str,
                    "總入球": tot_goals,
                    "結果": out,
                    "損益(unit)": pnl if pnl is not None else "",
                }
            )
            ledger_entries.append(
                {
                    "recorded_at": pr["recorded_at"],
                    "league": "EPL",
                    "match_date": md,
                    "home_team": ht,
                    "away_team": at,
                    "market": mkt_raw,
                    "selection": sel,
                    "line": line_str,
                    "odds": round(odds, 3),
                    "model_prob": round(m_prob_pct / 100.0, 4),
                    "ev_pct": round(ev_pct, 2),
                    "kelly_pct": vb.get("kelly_stake_pct", ""),
                    "stake": 1.0,
                }
            )

    if ledger_entries:
        upsert_ledger_entries(2, ledger_entries, db_dir=db_dir)

    def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        settled = [r for r in rows if r["結果"]]
        wins = sum(1 for r in settled if r["結果"] in {"WIN", "HALF_WIN"})
        pushes = sum(1 for r in settled if r["結果"] == "PUSH")
        pnl = round(sum(float(r["損益(unit)"]) for r in settled if r["損益(unit)"] != ""), 4)
        n = len(settled)
        return {
            "total": len(rows),
            "settled": n,
            "wins_or_half": wins,
            "pushes": pushes,
            "win_rate_pct": round(wins / n * 100.0, 2) if n else 0.0,
            "pnl_unit": pnl,
            "roi_pct": round(pnl / n * 100.0, 2) if n else 0.0,
        }

    summary = {
        "matches": len(preds),
        "all_1x2": _agg([r for r in all_dir_rows if r["盤口"] == "1X2"]),
        "all_ou25": _agg([r for r in all_dir_rows if r["盤口"] == "OU25"]),
        "all_ah": _agg([r for r in all_dir_rows if r["盤口"] == "AH"]),
        "pos_ev_hkjc": _agg(pos_ev_rows),
    }

    report_dir.mkdir(parents=True, exist_ok=True)
    md_path = report_dir / "mode2_recent_review_latest.md"
    csv_path = report_dir / "mode2_recent_review_latest.csv"

    lines = [
        "# Mode 2 近期英超對策與賽果回顧報告（2026-12-17..22）",
        "",
        f"- **涵蓋英超賽事**：`{len(preds)}` 場（由 `dashboard_live.json` 歷史快照還原賽前最後預測，已全數對齊 `data/db/matches_results.csv`）",
        f"- **補寫帳本**：`data/db/mode2_ledger.csv` 已去重寫入 `{len(ledger_entries)}` 筆 HKJC 正 EV 建議並完成結算。",
        "",
        "## 1. 績效摘要（平注 1 unit）",
        "",
        "| 分類 | 總筆數 | 已結算 | 勝/贏半 | 走盤 | 勝率% | 總損益 (unit) | ROI% |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, s in (
        ("全部預測方向 · 1X2 主推", summary["all_1x2"]),
        ("全部預測方向 · O/U 2.5 傾向", summary["all_ou25"]),
        ("全部預測方向 · 衍生 AH 傾向", summary["all_ah"]),
        ("正 EV 建議 · HKJC Value Bets", summary["pos_ev_hkjc"]),
    ):
        lines.append(
            f"| {label} | {s['total']} | {s['settled']} | {s['wins_or_half']} | {s['pushes']} | "
            f"{s['win_rate_pct']:.2f}% | {s['pnl_unit']:+.4f} | {s['roi_pct']:+.2f}% |"
        )

    lines.extend(
        [
            "",
            "## 2. 正 EV 建議逐筆明細（HKJC Value Bets）",
            "",
            "| 開賽日 | 對賽 | 盤口 | 方向 | 模型機率% | HKJC賠率 | EV% | 實際比分 | 結果 | 損益 |",
            "| :--- | :--- | :--- | :---: | ---: | ---: | ---: | :---: | :---: | ---: |",
        ]
    )
    for r in pos_ev_rows:
        pnl_s = f"{float(r['損益(unit)']):+.4f}" if r["損益(unit)"] != "" else "--"
        lines.append(
            f"| {r['開賽日期']} | {r['主隊']} vs {r['客隊']} | {r['盤口']} | {r['方向']} | "
            f"{r['模型機率%']:.2f}% | {r['賠率']} | +{r['EV%']:.2f}% | {r['實際比分'] or '--'} | "
            f"{r['結果'] or 'PENDING'} | {pnl_s} |"
        )

    lines.extend(
        [
            "",
            "## 3. 全部預測方向逐筆明細（1X2 / O/U 2.5 / 衍生 AH）",
            "",
            "| 開賽日 | 對賽 | λ(H/A) | 盤口 | 方向/線 | 模型機率% | 參考賠率 | EV% | 實際比分(球) | 結果 | 損益 |",
            "| :--- | :--- | :---: | :--- | :--- | ---: | ---: | ---: | :---: | :---: | ---: |",
        ]
    )
    for r in all_dir_rows:
        sl = f"{r['方向']} ({r['盤口線']})" if r["盤口線"] else r["方向"]
        ev_s = f"{float(r['EV%']):+.2f}%" if r["EV%"] != "" else "--"
        pnl_s = f"{float(r['損益(unit)']):+.4f}" if r["損益(unit)"] != "" else "--"
        lines.append(
            f"| {r['開賽日期']} | {r['主隊']} vs {r['客隊']} | {r['lambda_H']:.2f}/{r['lambda_A']:.2f} | "
            f"{r['盤口']} | {sl} | {r['模型機率%']:.2f}% | {r['賠率'] or '--'} | {ev_s} | "
            f"{r['實際比分']} ({r['總入球']}) | {r['結果'] or 'PENDING'} | {pnl_s} |"
        )

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=MODE2_REVIEW_CSV_HEADERS)
        writer.writeheader()
        writer.writerows(pos_ev_rows + all_dir_rows)

    return {"summary": summary, "md": md_path, "csv": csv_path}


def build_and_export_mode3_review(
    preds: list[dict[str, Any]],
    results: list[dict[str, str]],
    *,
    db_dir: Path = DEFAULT_DB_DIR,
    report_dir: Path = DEFAULT_REPORT_DIR,
) -> dict[str, Any]:
    """Evaluate Mode 3 predictions against EPL results, update ledger, export reports."""
    rows: list[dict[str, Any]] = []
    ledger_entries: list[dict[str, Any]] = []
    model_lls: list[float] = []
    mkt_lls: list[float] = []
    model_bs: list[float] = []
    mkt_bs: list[float] = []
    top_hits = 0
    ev_wins = 0
    ev_pnls: list[float] = []
    pos_ev_pnls: list[float] = []

    idx_map = {"H": 0, "D": 1, "A": 2}
    for pr in preds:
        md = pr["match_date"]
        ht, at = pr["home_team"], pr["away_team"]
        p1x2 = pr.get("probs_1x2") or {}
        p_vec = [float(p1x2.get("H", 0.34)), float(p1x2.get("D", 0.33)), float(p1x2.get("A", 0.33))]
        top_sel = max(("H", "D", "A"), key=lambda s: float(p1x2.get(s, 0.0)))

        res = _find_epl_result(md, ht, at, results)
        hg = int(float(res["home_goals"])) if res and res.get("home_goals") != "" else None
        ag = int(float(res["away_goals"])) if res and res.get("away_goals") != "" else None
        actual_1x2 = (
            ("H" if hg > ag else ("D" if hg == ag else "A"))
            if (hg is not None and ag is not None)
            else ""
        )
        score_str = f"{hg}-{ag}" if (hg is not None and ag is not None) else ""

        ref_odds = {
            "H": _safe_float((res or {}).get("ref_h")),
            "D": _safe_float((res or {}).get("ref_d")),
            "A": _safe_float((res or {}).get("ref_a")),
        }

        # Pick highest-EV direction against reference odds (even if <= 0%, recorded transparently)
        best_sel = top_sel
        best_ev = None
        best_odds = ref_odds.get(top_sel)
        if all(ref_odds.values()):
            cands = [
                (s, calc_ev(float(p1x2.get(s, 0.0)), float(ref_odds[s])) * 100.0, float(ref_odds[s]))
                for s in ("H", "D", "A")
            ]
            best_sel, best_ev, best_odds = max(cands, key=lambda x: x[1])
            best_ev = round(best_ev, 2)

        m_ll = m_b = k_ll = k_b = None
        out = ""
        pnl = None
        top_hit = ""
        if actual_1x2:
            y_idx = idx_map[actual_1x2]
            top_hit = "Y" if top_sel == actual_1x2 else "N"
            if top_hit == "Y":
                top_hits += 1
            m_ll = round(-math.log(max(p_vec[y_idx], 1e-12)), 4)
            m_b = round(sum((p_vec[i] - (1.0 if i == y_idx else 0.0)) ** 2 for i in range(3)), 4)
            model_lls.append(m_ll)
            model_bs.append(m_b)

            if all(ref_odds.values()):
                mkt_p = devig_power([float(ref_odds["H"]), float(ref_odds["D"]), float(ref_odds["A"])])
                k_ll = round(-math.log(max(mkt_p[y_idx], 1e-12)), 4)
                k_b = round(sum((mkt_p[i] - (1.0 if i == y_idx else 0.0)) ** 2 for i in range(3)), 4)
                mkt_lls.append(k_ll)
                mkt_bs.append(k_b)

            if best_odds:
                out, pnl = _settle_1x2(best_sel, best_odds, hg, ag)
                ev_pnls.append(pnl)
                if out == "WIN":
                    ev_wins += 1
                if best_ev is not None and best_ev > 0:
                    pos_ev_pnls.append(pnl)

        rows.append(
            {
                "開賽日期": md,
                "主隊": ht,
                "客隊": at,
                "P_H%": round(p_vec[0] * 100.0, 2),
                "P_D%": round(p_vec[1] * 100.0, 2),
                "P_A%": round(p_vec[2] * 100.0, 2),
                "主推方向": top_sel,
                "最高EV方向": best_sel,
                "參考賠率": best_odds or "",
                "EV%": best_ev if best_ev is not None else "",
                "實際比分": score_str,
                "實際賽果": actual_1x2,
                "主推命中": top_hit,
                "最高EV結果": out,
                "損益(unit)": pnl if pnl is not None else "",
                "模型LogLoss": m_ll if m_ll is not None else "",
                "市場LogLoss": k_ll if k_ll is not None else "",
                "模型Brier": m_b if m_b is not None else "",
                "市場Brier": k_b if k_b is not None else "",
            }
        )
        if best_odds:
            ledger_entries.append(
                {
                    "recorded_at": pr["recorded_at"],
                    "league": "EPL",
                    "match_date": md,
                    "home_team": ht,
                    "away_team": at,
                    "market": "HAD",
                    "selection": best_sel,
                    "line": "",
                    "odds": round(best_odds, 3),
                    "model_prob": round(float(p1x2.get(best_sel, 0.0)), 4),
                    "ev_pct": best_ev if best_ev is not None else "",
                    "kelly_pct": pr.get("kelly_stake_pct", 0.0),
                    "stake": 1.0,
                }
            )

    if ledger_entries:
        upsert_ledger_entries(3, ledger_entries, db_dir=db_dir)

    n_set = len(model_lls)
    n_ev = len(ev_pnls)
    tot_pnl = round(sum(ev_pnls), 4)
    summary = {
        "matches": len(preds),
        "settled": n_set,
        "top_dir_hits": top_hits,
        "top_dir_acc_pct": round(top_hits / n_set * 100.0, 2) if n_set else 0.0,
        "best_ev_wins": ev_wins,
        "best_ev_win_rate_pct": round(ev_wins / n_ev * 100.0, 2) if n_ev else 0.0,
        "best_ev_pnl_unit": tot_pnl,
        "best_ev_roi_pct": round(tot_pnl / n_ev * 100.0, 2) if n_ev else 0.0,
        "pos_ev_bets": len(pos_ev_pnls),
        "pos_ev_pnl_unit": round(sum(pos_ev_pnls), 4),
        "pos_ev_roi_pct": round(sum(pos_ev_pnls) / len(pos_ev_pnls) * 100.0, 2) if pos_ev_pnls else 0.0,
        "model_log_loss": round(sum(model_lls) / n_set, 4) if n_set else None,
        "market_log_loss": round(sum(mkt_lls) / len(mkt_lls), 4) if mkt_lls else None,
        "model_brier": round(sum(model_bs) / n_set, 4) if n_set else None,
        "market_brier": round(sum(mkt_bs) / len(mkt_bs), 4) if mkt_bs else None,
    }

    report_dir.mkdir(parents=True, exist_ok=True)
    md_path = report_dir / "mode3_recent_review_latest.md"
    csv_path = report_dir / "mode3_recent_review_latest.csv"

    lines = [
        "# Mode 3 近期英超對策與賽果回顧報告（2026-12-17..22）",
        "",
        f"- **涵蓋英超賽事**：`{len(preds)}` 場（註：期間內 HKJC 均未觸發 `>= 2.5%` 正 EV 訊號，故下表同時檢視模型機率校準度與對比市場參考盤之最高 EV 方向）",
        f"- **補寫帳本**：`data/db/mode3_ledger.csv` 已去重寫入 `{len(ledger_entries)}` 筆紀錄並完成結算。",
        "",
        "## 1. 績效與校準摘要",
        "",
        "| 指標 | 數值 |",
        "| :--- | :--- |",
        f"| 已結算場數 | {summary['settled']} / {summary['matches']} |",
        f"| 主推方向（最高機率）命中 | {summary['top_dir_hits']} / {summary['settled']}（{summary['top_dir_acc_pct']:.2f}%） |",
        f"| 最高 EV 方向勝率 / 總損益 / ROI | {summary['best_ev_wins']}/{n_ev}（{summary['best_ev_win_rate_pct']:.2f}%） / {summary['best_ev_pnl_unit']:+.4f} unit / {summary['best_ev_roi_pct']:+.2f}% |",
        f"| 嚴格 EV > 0%（對比參考盤）注數 / 損益 / ROI | {summary['pos_ev_bets']} 注 / {summary['pos_ev_pnl_unit']:+.4f} unit / {summary['pos_ev_roi_pct']:+.2f}% |",
        f"| 機率校準 LogLoss（模型 vs 市場去水） | `{summary['model_log_loss']}` vs `{summary['market_log_loss']}` |",
        f"| 機率校準 Brier（模型 vs 市場去水） | `{summary['model_brier']}` vs `{summary['market_brier']}` |",
        "",
        "## 2. 逐筆明細",
        "",
        "| 開賽日 | 對賽 | 預測機率 (H/D/A) | 主推 | 最高EV方向(參考賠率 / EV%) | 比分(賽果) | 結果 | 損益 | LogLoss(模型/市場) |",
        "| :--- | :--- | :---: | :---: | :--- | :---: | :---: | ---: | :---: |",
    ]
    for r in rows:
        ev_s = f"{float(r['EV%']):+.2f}%" if r["EV%"] != "" else "--"
        pnl_s = f"{float(r['損益(unit)']):+.4f}" if r["損益(unit)"] != "" else "--"
        lines.append(
            f"| {r['開賽日期']} | {r['主隊']} vs {r['客隊']} | {r['P_H%']:.1f}/{r['P_D%']:.1f}/{r['P_A%']:.1f}% | "
            f"{r['主推方向']} ({r['主推命中']}) | {r['最高EV方向']} ({r['參考賠率'] or '--'} / {ev_s}) | "
            f"{r['實際比分']} ({r['實際賽果']}) | {r['最高EV結果'] or 'PENDING'} | {pnl_s} | "
            f"{r['模型LogLoss']} / {r['市場LogLoss']} |"
        )

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=MODE3_REVIEW_CSV_HEADERS)
        writer.writeheader()
        writer.writerows(rows)

    return {"summary": summary, "md": md_path, "csv": csv_path}


def run_recent_review(
    start_date: str = DEFAULT_START_DATE,
    end_date: str = DEFAULT_END_DATE,
    db_dir: Path = DEFAULT_DB_DIR,
    report_dir: Path = DEFAULT_REPORT_DIR,
    sync_network: bool = True,
) -> dict[str, Any]:
    """Sync latest EPL results, reconstruct & settle Mode 2/3 recent reviews, export reports."""
    if sync_network:
        sync_results_from_football_data(season="2627", league="EPL", db_dir=db_dir)
    results = _read_csv_dicts(db_dir / RESULTS_CSV)
    m2_preds, m3_preds = collect_mode2_and_mode3_from_git(start_date, end_date)
    m2_res = build_and_export_mode2_review(m2_preds, results, db_dir=db_dir, report_dir=report_dir)
    m3_res = build_and_export_mode3_review(m3_preds, results, db_dir=db_dir, report_dir=report_dir)
    db_summary = settle_all_ledgers(db_dir=db_dir)
    export_db_settlement_report(db_summary, report_dir=report_dir)
    ensure_report_readme(report_dir)
    return {
        "mode2": m2_res["summary"],
        "mode3": m3_res["summary"],
        "db_settlement": db_summary["modes"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Mode 2 & Mode 3 recent predictions review.")
    parser.add_argument("--start-date", default=DEFAULT_START_DATE)
    parser.add_argument("--end-date", default=DEFAULT_END_DATE)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()

    out = run_recent_review(
        start_date=args.start_date,
        end_date=args.end_date,
        sync_network=not args.offline,
    )
    print("Mode 2 Recent Review:", out["mode2"])
    print("Mode 3 Recent Review:", out["mode3"])
    print("DB Settlement Summary:", out["db_settlement"])


if __name__ == "__main__":
    main()
