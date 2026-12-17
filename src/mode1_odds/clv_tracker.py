"""Signal logger and Closing Line Value (CLV) tracker."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from src.common.devig import calc_clv, devig_power

SIGNALS_LOG_PATH = Path("data/history/signals_log.json")
CLOSING_WINDOW_MINUTES = 35.0


def load_signals_log(log_path: Path = SIGNALS_LOG_PATH) -> list[dict[str, Any]]:
    """Load persisted signal records; return [] if missing or invalid."""
    if not log_path.exists():
        return []
    try:
        data = json.loads(log_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save_signals_log(
    records: list[dict[str, Any]], log_path: Path = SIGNALS_LOG_PATH
) -> None:
    """Persist signal records to JSON."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _signal_key(item: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(item.get("match_id", "")),
        str(item.get("market", "")).upper(),
        str(item.get("selection", "")).upper(),
    )


def _is_closing_window(kickoff_utc: str, now_utc: datetime) -> bool:
    """Return True if match is within 35 minutes before kickoff."""
    try:
        ko = datetime.fromisoformat(kickoff_utc.replace("Z", "+00:00"))
        if ko.tzinfo is None:
            ko = ko.replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    mins = (ko - now_utc).total_seconds() / 60.0
    return 0.0 <= mins <= CLOSING_WINDOW_MINUTES


def _get_close_devig_odds(
    sharp_entry: dict[str, Any], market: str, selection: str
) -> float | None:
    """Compute Power-devigged fair decimal odds for a given market & selection."""
    mkt_key = market.lower()
    sharp_mkt = sharp_entry.get(mkt_key)
    if not sharp_mkt:
        return None

    keys = ("H", "D", "A") if mkt_key == "had" else ("O", "U")
    if selection not in keys or not all(k in sharp_mkt for k in keys):
        return None

    probs = devig_power([sharp_mkt[k] for k in keys])
    prob_map = dict(zip(keys, probs))
    p = prob_map.get(selection)
    if not p or p <= 0.0:
        return None
    return 1.0 / p


def update_signals_and_clv(
    value_bets: list[dict[str, Any]],
    sharp_map: dict[str, dict[str, Any]],
    now_utc: datetime | None = None,
    log_path: Path = SIGNALS_LOG_PATH,
) -> dict[str, Any]:
    """Append new +EV signals, update closing CLV within 35m of kickoff, and summarize."""
    now = now_utc or datetime.now(timezone.utc)
    now_iso = now.isoformat()

    records = load_signals_log(log_path)
    existing_keys = {_signal_key(r) for r in records}

    for vb in value_bets:
        key = _signal_key(vb)
        if key not in existing_keys:
            records.append(
                {
                    "match_id": vb["match_id"],
                    "league": vb["league"],
                    "home_team": vb["home_team"],
                    "away_team": vb["away_team"],
                    "kickoff_utc": vb["kickoff_utc"],
                    "market": vb["market"],
                    "selection": vb["selection"],
                    "recommended_at": now_iso,
                    "hkjc_odds": vb["hkjc_odds"],
                    "ev_pct": vb["ev_pct"],
                    "kelly_stake_pct": vb["kelly_stake_pct"],
                    "close_devig_odds": None,
                    "clv_pct": None,
                    "closed_at": None,
                }
            )
            existing_keys.add(key)

    for rec in records:
        if not _is_closing_window(rec.get("kickoff_utc", ""), now):
            continue
        sharp_entry = sharp_map.get(rec.get("match_id", ""))
        if not sharp_entry:
            continue
        close_odds = _get_close_devig_odds(
            sharp_entry, rec.get("market", ""), rec.get("selection", "")
        )
        if close_odds and close_odds > 1.0:
            clv = calc_clv(float(rec["hkjc_odds"]), close_odds)
            rec["close_devig_odds"] = round(close_odds, 4)
            rec["clv_pct"] = round(clv * 100.0, 2)
            rec["closed_at"] = now_iso

    save_signals_log(records, log_path)

    settled = [r for r in records if r.get("clv_pct") is not None]
    avg_clv = (
        round(sum(float(r["clv_pct"]) for r in settled) / len(settled), 2)
        if settled
        else 0.0
    )
    pos_rate = (
        round(
            sum(1 for r in settled if float(r["clv_pct"]) > 0.0) / len(settled) * 100.0,
            2,
        )
        if settled
        else 0.0
    )

    return {
        "total_signals": len(records),
        "settled_signals": len(settled),
        "avg_clv_pct": avg_clv,
        "positive_clv_rate_pct": pos_rate,
    }
