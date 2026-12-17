(() => {
  "use strict";

  const LS_PAT_KEY = "fel_gh_pat";
  const LS_FORCE_KEY = "fel_force_sharp";
  const LS_COOLDOWN_KEY = "fel_dispatch_cooldown_until";
  const DISPATCH_URL =
    "https://api.github.com/repos/jerrywongwkw/football-ev-lab/actions/workflows/mode1_odds_tracker.yml/dispatches";

  const state = {
    data: null,
    expandedIds: new Set(),
    mode2Pos: "ALL",
    pollTimerId: null,
  };

  const els = {
    modeBadge: document.getElementById("mode-badge"),
    topRefreshBtn: document.getElementById("top-refresh-btn"),
    topRefreshSpinner: document.getElementById("top-refresh-spinner"),
    topRefreshLabel: document.getElementById("top-refresh-label"),
    cloudDispatchBtn: document.getElementById("cloud-dispatch-btn"),
    settingsBtn: document.getElementById("settings-btn"),
    settingsModal: document.getElementById("settings-modal"),
    settingsCloseBtn: document.getElementById("settings-close-btn"),
    patInput: document.getElementById("pat-input"),
    forceSharpCheckbox: document.getElementById("force-sharp-checkbox"),
    patSaveBtn: document.getElementById("pat-save-btn"),
    patClearBtn: document.getElementById("pat-clear-btn"),
    refreshToast: document.getElementById("refresh-toast"),
    refreshToastText: document.getElementById("refresh-toast-text"),
    refreshToastClose: document.getElementById("refresh-toast-close"),
    statUpdated: document.getElementById("stat-updated"),
    statTotal: document.getElementById("stat-total"),
    statValueCount: document.getElementById("stat-value-count"),
    statMaxEv: document.getElementById("stat-max-ev"),
    reloadBtn: document.getElementById("reload-btn"),
    statusBanner: document.getElementById("status-banner"),
    vbBadge: document.getElementById("vb-badge"),
    valueBetsBody: document.getElementById("value-bets-body"),
    matchesBody: document.getElementById("matches-body"),
    filterView: document.getElementById("filter-view"),
    filterLeague: document.getElementById("filter-league"),
    filterEv: document.getElementById("filter-ev"),
    filterSteam: document.getElementById("filter-steam"),
    m2Updated: document.getElementById("m2-updated"),
    m2Sources: document.getElementById("m2-sources"),
    m2Matched: document.getElementById("m2-matched"),
    m2PredBadge: document.getElementById("m2-pred-badge"),
    m2PredictionsBody: document.getElementById("m2-predictions-body"),
    m2PlayersBody: document.getElementById("m2-players-body"),
    m2TeamsBody: document.getElementById("m2-teams-body"),
    confBadge: document.getElementById("conf-badge"),
    confluenceBody: document.getElementById("confluence-body"),
    m3Version: document.getElementById("m3-version"),
    m3Logloss: document.getElementById("m3-logloss"),
    m3Status: document.getElementById("m3-status"),
    m3Settled: document.getElementById("m3-settled"),
    m3ModelsBody: document.getElementById("m3-models-body"),
    m3StratBody: document.getElementById("m3-strat-body"),
    m3PredsBody: document.getElementById("m3-preds-body"),
    m3EvoBody: document.getElementById("m3-evo-body"),
  };

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatHKT(isoString) {
    if (!isoString) return "--";
    const d = new Date(isoString);
    if (Number.isNaN(d.getTime())) return "--";
    return new Intl.DateTimeFormat("zh-HK", {
      timeZone: "Asia/Hong_Kong",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(d);
  }

  function showBanner(msg, isError = false) {
    els.statusBanner.textContent = msg;
    els.statusBanner.className = isError
      ? "rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-300 px-4 py-3 text-sm"
      : "rounded-lg border border-slate-700 bg-slate-800/60 text-slate-300 px-4 py-3 text-sm";
    els.statusBanner.classList.remove("hidden");
  }

  function hideBanner() {
    els.statusBanner.classList.add("hidden");
  }

  function setupTabs() {
    const buttons = document.querySelectorAll(".tab-btn");
    const panels = {
      mode1: document.getElementById("panel-mode1"),
      mode2: document.getElementById("panel-mode2"),
      mode3: document.getElementById("panel-mode3"),
    };

    buttons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        Object.entries(panels).forEach(([key, panel]) => {
          panel.classList.toggle("hidden", key !== target);
        });
        buttons.forEach((b) => {
          const active = b.dataset.tab === target;
          b.className = active
            ? "tab-btn px-3 py-1.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/40 font-medium whitespace-nowrap"
            : "tab-btn px-3 py-1.5 rounded text-slate-400 border border-slate-800 hover:text-slate-200 whitespace-nowrap";
        });
      });
    });
  }

  function renderSummary(data) {
    const summary = data.summary || {};
    els.statUpdated.textContent = formatHKT(data.updated_at);
    els.statTotal.textContent = String(summary.total_matches ?? 0);
    els.statValueCount.textContent = String(summary.value_bets_count ?? 0);
    els.statMaxEv.textContent = `${Number(summary.max_ev_pct ?? 0).toFixed(2)}%`;

    const isMock = String(data.mode || "").toUpperCase() === "MOCK";
    els.modeBadge.textContent = isMock ? "MOCK MODE" : "LIVE";
    els.modeBadge.className = isMock
      ? "text-xs font-mono px-2 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-300"
      : "text-xs font-mono px-2 py-0.5 rounded border border-emerald-500/40 bg-emerald-500/10 text-emerald-300";
  }

  function renderValueBets(valueBets, steamMatchIds) {
    els.vbBadge.textContent = `${valueBets.length} 筆`;
    if (!valueBets.length) {
      els.valueBetsBody.innerHTML =
        '<tr><td colspan="7" class="px-4 py-6 text-center text-slate-500">目前無符合 EV ≥ 2.5% 的推薦盤口</td></tr>';
      return;
    }

    const selLabel = { H: "主勝 (H)", D: "和局 (D)", A: "客勝 (A)", O: "大球 (O)", U: "小球 (U)" };
    els.valueBetsBody.innerHTML = valueBets
      .map((vb) => {
        const hasSteam = steamMatchIds.has(vb.match_id);
        const steamBadge = hasSteam
          ? '<span class="ml-1.5 px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/20 text-amber-300 border border-amber-500/40">STEAM</span>'
          : "";
        return `
          <tr class="hover:bg-slate-800/40">
            <td class="px-4 py-2.5 whitespace-nowrap">
              <div class="font-medium text-slate-200">${escapeHtml(vb.league)}</div>
              <div class="font-mono text-xs text-slate-400">${formatHKT(vb.kickoff_utc)}</div>
            </td>
            <td class="px-4 py-2.5 font-medium text-slate-100">
              ${escapeHtml(vb.home_team)} <span class="text-slate-500">vs</span> ${escapeHtml(vb.away_team)}
              ${steamBadge}
            </td>
            <td class="px-4 py-2.5 font-mono text-slate-200">
              ${escapeHtml(vb.market)} · <span class="text-emerald-300">${selLabel[vb.selection] || escapeHtml(vb.selection)}</span>
            </td>
            <td class="px-4 py-2.5 text-right font-mono text-slate-100">${Number(vb.hkjc_odds).toFixed(2)}</td>
            <td class="px-4 py-2.5 text-right font-mono text-slate-300">${Number(vb.true_prob_pct).toFixed(2)}%</td>
            <td class="px-4 py-2.5 text-right font-mono font-bold text-emerald-400">+${Number(vb.ev_pct).toFixed(2)}%</td>
            <td class="px-4 py-2.5 text-right font-mono text-amber-300">${Number(vb.kelly_stake_pct).toFixed(2)}%</td>
          </tr>
        `;
      })
      .join("");
  }

  function populateLeagueFilter(matches) {
    const current = els.filterLeague.value;
    const leagues = Array.from(new Set(matches.map((m) => m.league).filter(Boolean))).sort();
    els.filterLeague.innerHTML =
      '<option value="ALL">全部聯賽</option>' +
      leagues.map((l) => `<option value="${escapeHtml(l)}">${escapeHtml(l)}</option>`).join("");
    if (leagues.includes(current)) {
      els.filterLeague.value = current;
    }
  }

  function formatMovementRow(label, moveObj, probVal) {
    if (!moveObj) return "";
    const pct = Number(moveObj.change_pct ?? 0);
    const pctColor = pct < 0 ? "text-amber-300" : pct > 0 ? "text-sky-300" : "text-slate-400";
    const pctSign = pct > 0 ? "+" : "";
    const probText = probVal != null ? `${(Number(probVal) * 100).toFixed(2)}%` : "--";
    return `
      <div class="flex items-center justify-between text-xs font-mono py-1 border-b border-slate-800/60 last:border-0">
        <span class="text-slate-300">${escapeHtml(label)}</span>
        <span class="text-slate-400">開盤 ${Number(moveObj.open).toFixed(2)} → 最新 <strong class="text-slate-100">${Number(moveObj.current).toFixed(2)}</strong></span>
        <span class="${pctColor}">${pctSign}${pct.toFixed(2)}%</span>
        <span class="text-emerald-300">真實機率 ${probText}</span>
      </div>
    `;
  }

  function formatFairCell(hkjcOdd, fairOdd, evPct, isBest) {
    if (hkjcOdd == null) return '<span class="text-slate-600">--</span>';
    const hkStr = Number(hkjcOdd).toFixed(2);
    if (fairOdd == null || evPct == null) {
      return `<div class="font-mono text-slate-200">${hkStr}</div><div class="text-[10px] font-mono text-slate-500">公平 --</div>`;
    }
    const ev = Number(evPct);
    const evSign = ev > 0 ? "+" : "";
    const evCls =
      ev >= 0
        ? "text-emerald-400 font-bold"
        : ev >= -3.0
        ? "text-amber-300"
        : "text-rose-400/80";
    const ringCls = isBest && ev >= 0 ? "bg-emerald-500/10 rounded px-1.5 py-0.5" : "";
    return `
      <div class="font-mono ${ringCls}">
        <div class="text-slate-100">${hkStr} <span class="text-slate-500">/</span> <span class="text-sky-300">${Number(fairOdd).toFixed(2)}</span></div>
        <div class="text-[11px] ${evCls}">${evSign}${ev.toFixed(2)}%</div>
      </div>
    `;
  }

  function renderMatches() {
    if (!state.data || !els.matchesBody) return;
    const matches = state.data.matches || [];
    const valueIds = new Set((state.data.value_bets || []).map((v) => v.match_id));

    const viewMode = els.filterView ? els.filterView.value : "ALL";
    const league = els.filterLeague.value;
    const onlyEv = els.filterEv.checked;
    const onlySteam = els.filterSteam.checked;

    const filtered = matches.filter((m) => {
      const hasFair = Boolean(m.fair_1x2);
      const bestEv = m.best_ev_pct;
      if (viewMode === "MATCHED" && !hasFair) return false;
      if (viewMode === "POS_EV" && (bestEv == null || Number(bestEv) < 0.0)) return false;
      if (viewMode === "NEAR_FAIR" && (bestEv == null || Number(bestEv) < -3.0)) return false;
      if (league !== "ALL" && m.league !== league) return false;
      if (onlyEv && !valueIds.has(m.match_id)) return false;
      if (onlySteam && !m.steam_alert) return false;
      return true;
    });

    filtered.sort((a, b) => {
      const aHas = a.best_ev_pct != null;
      const bHas = b.best_ev_pct != null;
      if (aHas && !bHas) return -1;
      if (!aHas && bHas) return 1;
      if (aHas && bHas) return Number(b.best_ev_pct) - Number(a.best_ev_pct);
      return String(a.kickoff_utc || "").localeCompare(String(b.kickoff_utc || ""));
    });

    if (!filtered.length) {
      els.matchesBody.innerHTML =
        '<tr><td colspan="7" class="px-4 py-6 text-center text-slate-500">無符合篩選條件的賽事（可切換「全部馬會賽事」查看所有盤口）</td></tr>';
      return;
    }

    const srcLabels = {
      odds_api: "OddsAPI",
      polymarket: "Poly",
      kalshi: "Kalshi",
      espn: "ESPN",
      mock_pinnacle: "Mock",
    };

    els.matchesBody.innerHTML = filtered
      .map((m) => {
        const hk = m.hkjc_1x2 || m.hkjc_had || {};
        const fair = m.fair_1x2 || {};
        const ev = m.ev_1x2 || {};
        const bestSide = m.best_side;

        const marginText =
          m.hkjc_margin_pct != null ? `水 ${Number(m.hkjc_margin_pct).toFixed(1)}%` : "--";
        const srcs = m.ref_sources || [];
        const srcHtml = srcs.length
          ? srcs
              .map(
                (s) =>
                  `<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-sky-500/15 text-sky-300 border border-sky-500/30">${escapeHtml(srcLabels[s] || s)}</span>`
              )
              .join(" ")
          : '<span class="text-[11px] text-slate-500">暫無外圍配對</span>';

        const badges = [];
        if (valueIds.has(m.match_id)) {
          badges.push('<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">+EV</span>');
        }
        if (m.steam_alert) {
          badges.push('<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/20 text-amber-300 border border-amber-500/40">STEAM</span>');
        }

        const isExpanded = state.expandedIds.has(m.match_id);
        const movHad = (m.movement && m.movement.had) || {};
        const movHilo = (m.movement && m.movement.hilo) || {};
        const probHad = (m.true_probs && m.true_probs.had) || {};
        const probHilo = (m.true_probs && m.true_probs.hilo) || {};
        const hiloLine = m.hkjc_hilo ? `[${m.hkjc_hilo.line}] ${Number(m.hkjc_hilo.O).toFixed(2)} / ${Number(m.hkjc_hilo.U).toFixed(2)}` : "--";
        const fairHiloLine = m.fair_hilo ? `公平 ${Number(m.fair_hilo.O).toFixed(2)} / ${Number(m.fair_hilo.U).toFixed(2)}` : "暫無外圍配對";

        const detailRow = isExpanded
          ? `
            <tr class="bg-slate-950/70">
              <td colspan="7" class="px-4 py-3">
                <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div class="bg-slate-900/90 border border-slate-800 rounded p-3">
                    <div class="text-xs font-semibold text-slate-300 mb-2">主客和 (HAD) 賠率變動與去水機率</div>
                    ${formatMovementRow("主勝 (H)", movHad.H, probHad.H)}
                    ${formatMovementRow("和局 (D)", movHad.D, probHad.D)}
                    ${formatMovementRow("客勝 (A)", movHad.A, probHad.A)}
                  </div>
                  <div class="bg-slate-900/90 border border-slate-800 rounded p-3">
                    <div class="text-xs font-semibold text-slate-300 mb-2">大小球 (${hiloLine} · ${fairHiloLine})</div>
                    ${formatMovementRow("大球 (O)", movHilo.O, probHilo.O)}
                    ${formatMovementRow("小球 (U)", movHilo.U, probHilo.U)}
                  </div>
                </div>
              </td>
            </tr>
          `
          : "";

        return `
          <tr class="hover:bg-slate-800/40">
            <td class="px-4 py-2.5 whitespace-nowrap">
              <div class="font-medium text-slate-200">${escapeHtml(m.league)}</div>
              <div class="font-mono text-xs text-slate-400">${formatHKT(m.kickoff_utc)}</div>
            </td>
            <td class="px-4 py-2.5 font-medium text-slate-100">
              <div>${escapeHtml(m.home_team)} <span class="text-slate-500">vs</span> ${escapeHtml(m.away_team)}</div>
              <div class="mt-0.5 space-x-1">${badges.join(" ")}</div>
            </td>
            <td class="px-3 py-2.5 text-center">${formatFairCell(hk.H, fair.H, ev.H, bestSide === "H")}</td>
            <td class="px-3 py-2.5 text-center">${formatFairCell(hk.D, fair.D, ev.D, bestSide === "D")}</td>
            <td class="px-3 py-2.5 text-center">${formatFairCell(hk.A, fair.A, ev.A, bestSide === "A")}</td>
            <td class="px-3 py-2.5 text-center">
              <div class="font-mono text-[11px] text-slate-300 mb-1">${marginText}</div>
              <div class="flex flex-wrap justify-center gap-1">${srcHtml}</div>
            </td>
            <td class="px-4 py-2.5 text-right">
              <button type="button" data-toggle="${escapeHtml(m.match_id)}" class="toggle-detail text-xs font-mono px-2 py-1 rounded border border-slate-700 hover:bg-slate-800 text-slate-300">
                ${isExpanded ? "收合" : "明細"}
              </button>
            </td>
          </tr>
          ${detailRow}
        `;
      })
      .join("");

    els.matchesBody.querySelectorAll(".toggle-detail").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.toggle;
        if (state.expandedIds.has(id)) {
          state.expandedIds.delete(id);
        } else {
          state.expandedIds.add(id);
        }
        renderMatches();
      });
    });
  }

  function formatPlayerMetrics(p) {
    if (p.pos_group === "GK") {
      const saves = p.saves != null ? p.saves : "--";
      const gc = p.goals_conceded != null ? p.goals_conceded : "--";
      const xgc = p.xgc != null ? Number(p.xgc).toFixed(1) : "--";
      return `撲救 ${saves} / 失 ${gc} (xGC ${xgc})`;
    }
    if (p.pos_group === "DF") {
      const dc = p.def_contrib_90 != null ? Number(p.def_contrib_90).toFixed(1) : "--";
      const xa = p.xa_fpl != null ? Number(p.xa_fpl).toFixed(2) : "--";
      const xgsXa = p.xa_xgstat != null ? ` / ${Number(p.xa_xgstat).toFixed(2)}` : "";
      return `防貢/90 ${dc} · xA ${xa}${xgsXa}`;
    }
    const fplStr =
      p.xg_fpl != null && p.xa_fpl != null
        ? `FPL ${Number(p.xg_fpl).toFixed(2)}/${Number(p.xa_fpl).toFixed(2)}`
        : "--";
    const xgsStr =
      p.xg_xgstat != null && p.xa_xgstat != null
        ? ` · xGS ${Number(p.xg_xgstat).toFixed(2)}/${Number(p.xa_xgstat).toFixed(2)}`
        : "";
    return `${fplStr}${xgsStr}`;
  }

  function renderMode2Players() {
    if (!els.m2PlayersBody) return;
    const epl = (state.data && state.data.mode2 && state.data.mode2.epl) || null;
    const players = (epl && epl.top_players) || [];
    const pos = state.mode2Pos;
    const filtered = pos === "ALL" ? players : players.filter((p) => p.pos_group === pos);

    if (!filtered.length) {
      els.m2PlayersBody.innerHTML =
        '<tr><td colspan="7" class="px-4 py-6 text-center text-slate-500">尚無球員評分資料</td></tr>';
      return;
    }

    const posColor = {
      GK: "bg-amber-500/15 text-amber-300 border-amber-500/30",
      DF: "bg-sky-500/15 text-sky-300 border-sky-500/30",
      MF: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
      FW: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    };

    els.m2PlayersBody.innerHTML = filtered
      .map((p) => {
        const badgeCls = posColor[p.pos_group] || "bg-slate-800 text-slate-300 border-slate-700";
        return `
          <tr class="hover:bg-slate-800/40">
            <td class="px-4 py-2.5">
              <div class="font-medium text-slate-100">${escapeHtml(p.player_name)}</div>
              <div class="text-xs text-slate-400">${escapeHtml(p.team_title)}</div>
            </td>
            <td class="px-3 py-2.5 text-center">
              <span class="px-1.5 py-0.5 rounded text-[10px] font-mono border ${badgeCls}">${escapeHtml(p.pos_group)}</span>
            </td>
            <td class="px-3 py-2.5 text-right font-mono text-slate-300">${p.minutes != null ? p.minutes : "--"}</td>
            <td class="px-3 py-2.5 text-right font-mono font-bold text-emerald-400">${Number(p.rating ?? 0).toFixed(2)}</td>
            <td class="px-3 py-2.5 text-right font-mono text-slate-200">${Number(p.attack_score ?? 0).toFixed(1)}</td>
            <td class="px-3 py-2.5 text-right font-mono text-slate-200">${Number(p.defense_score ?? 0).toFixed(1)}</td>
            <td class="px-4 py-2.5 text-right font-mono text-xs text-slate-300">${escapeHtml(formatPlayerMetrics(p))}</td>
          </tr>
        `;
      })
      .join("");
  }

  function renderMode2(data) {
    if (!els.m2Updated || !els.m2PredictionsBody || !els.m2TeamsBody) return;
    const m2 = data.mode2 || null;
    const epl = (m2 && m2.epl) || null;
    if (!m2 || !epl) {
      els.m2Updated.textContent = "--";
      els.m2Sources.textContent = "--";
      els.m2Matched.textContent = "--";
      els.m2PredBadge.textContent = "0 場";
      els.m2PredictionsBody.innerHTML =
        '<tr><td colspan="7" class="px-4 py-6 text-center text-slate-500">尚未載入模式 2 資料</td></tr>';
      els.m2TeamsBody.innerHTML =
        '<tr><td colspan="4" class="px-4 py-6 text-center text-slate-500">尚無球隊評分資料</td></tr>';
      renderMode2Players();
      return;
    }

    els.m2Updated.textContent = formatHKT(m2.updated_at);
    const srcLabels = (epl.data_sources || []).map((s) =>
      s === "xgstat" ? "xG Stat" : String(s).toUpperCase()
    );
    els.m2Sources.textContent = srcLabels.length ? srcLabels.join(" + ") : "--";

    const ms = epl.match_stats || {};
    if (ms.matched_count != null && ms.fpl_with_minutes) {
      els.m2Matched.textContent = `${ms.matched_count} / ${ms.fpl_with_minutes} (${Number(ms.match_rate_pct ?? 0).toFixed(1)}%)`;
    } else {
      els.m2Matched.textContent = String(epl.ratings_count ?? 0);
    }

    const preds = epl.predictions || [];
    els.m2PredBadge.textContent = `${preds.length} 場`;
    if (!preds.length) {
      els.m2PredictionsBody.innerHTML =
        '<tr><td colspan="7" class="px-4 py-6 text-center text-slate-500">目前無英超未來賽程預測</td></tr>';
    } else {
      els.m2PredictionsBody.innerHTML = preds
        .map((pr) => {
          const lineupBadge = pr.lineup_confirmed
            ? '<span class="ml-1.5 px-1.5 py-0.5 rounded text-[10px] font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">首發已確認</span>'
            : '<span class="ml-1.5 px-1.5 py-0.5 rounded text-[10px] font-mono bg-slate-800 text-slate-400 border border-slate-700">預計首發</span>';
          const hr = pr.home_rating || {};
          const ar = pr.away_rating || {};
          const xg = pr.expected_goals || {};
          const p1x2 = pr.probs_1x2 || {};
          const bestVb = (pr.value_bets || [])[0];
          const evHtml = bestVb
            ? `<span class="font-bold text-emerald-400">${escapeHtml(bestVb.market)} ${escapeHtml(bestVb.selection)} +${Number(bestVb.ev_pct).toFixed(2)}%</span> <span class="text-amber-300">(${Number(bestVb.kelly_stake_pct).toFixed(2)}%)</span>`
            : '<span class="text-slate-500">無 ≥2.5% 正 EV</span>';
          return `
            <tr class="hover:bg-slate-800/40">
              <td class="px-4 py-2.5 font-mono text-xs text-slate-400 whitespace-nowrap">${formatHKT(pr.kickoff_utc)}</td>
              <td class="px-4 py-2.5 font-medium text-slate-100">
                ${escapeHtml(pr.home_team)} <span class="text-slate-500">vs</span> ${escapeHtml(pr.away_team)}
                ${lineupBadge}
              </td>
              <td class="px-4 py-2.5 text-center font-mono text-xs text-slate-300">
                ${Number(hr.attack ?? 50).toFixed(1)}/${Number(hr.defense ?? 50).toFixed(1)} vs ${Number(ar.attack ?? 50).toFixed(1)}/${Number(ar.defense ?? 50).toFixed(1)}
              </td>
              <td class="px-4 py-2.5 text-center font-mono text-slate-200">${Number(xg.home ?? 0).toFixed(2)} - ${Number(xg.away ?? 0).toFixed(2)}</td>
              <td class="px-4 py-2.5 text-center font-mono text-xs text-slate-200">
                ${(Number(p1x2.H ?? 0) * 100).toFixed(1)}% / ${(Number(p1x2.D ?? 0) * 100).toFixed(1)}% / ${(Number(p1x2.A ?? 0) * 100).toFixed(1)}%
              </td>
              <td class="px-4 py-2.5 text-center font-mono text-xs text-slate-200">${(Number(pr.prob_over25 ?? 0) * 100).toFixed(1)}%</td>
              <td class="px-4 py-2.5 text-right font-mono text-xs">${evHtml}</td>
            </tr>
          `;
        })
        .join("");
    }

    const teamsObj = epl.teams || {};
    const teamRows = Object.entries(teamsObj).sort(
      (a, b) => Number((b[1] || {}).overall ?? 0) - Number((a[1] || {}).overall ?? 0)
    );
    if (!teamRows.length) {
      els.m2TeamsBody.innerHTML =
        '<tr><td colspan="4" class="px-4 py-6 text-center text-slate-500">尚無球隊評分資料</td></tr>';
    } else {
      els.m2TeamsBody.innerHTML = teamRows
        .map(
          ([name, r]) => `
            <tr class="hover:bg-slate-800/40">
              <td class="px-4 py-2 font-medium text-slate-200">${escapeHtml(name)}</td>
              <td class="px-3 py-2 text-right font-mono text-emerald-300">${Number(r.attack ?? 0).toFixed(1)}</td>
              <td class="px-3 py-2 text-right font-mono text-sky-300">${Number(r.defense ?? 0).toFixed(1)}</td>
              <td class="px-4 py-2 text-right font-mono font-bold text-slate-100">${Number(r.overall ?? 0).toFixed(1)}</td>
            </tr>
          `
        )
        .join("");
    }

    renderMode2Players();
  }

  function setupMode2Filters() {
    const btns = document.querySelectorAll(".m2-pos-btn");
    btns.forEach((btn) => {
      btn.addEventListener("click", () => {
        state.mode2Pos = btn.dataset.pos || "ALL";
        btns.forEach((b) => {
          const active = b.dataset.pos === state.mode2Pos;
          b.className = active
            ? "m2-pos-btn px-2.5 py-1 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/40"
            : "m2-pos-btn px-2.5 py-1 rounded text-slate-400 border border-slate-800 hover:text-slate-200";
        });
        renderMode2Players();
      });
    });
  }

  function showRefreshToast(text, isWarning = false) {
    if (!els.refreshToast || !els.refreshToastText) return;
    els.refreshToastText.textContent = text;
    els.refreshToast.className = isWarning
      ? "rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-2 text-xs font-mono text-amber-200 flex items-center justify-between gap-2"
      : "rounded-lg border border-slate-800 bg-slate-900/90 px-4 py-2 text-xs font-mono text-slate-300 flex items-center justify-between gap-2";
    els.refreshToast.classList.remove("hidden");
  }

  function formatRefreshSummary(data) {
    const timeStr = formatHKT(data.updated_at);
    const meta = data.refresh_meta || {};
    let sharpDesc = "外圍狀態未知";
    if (meta.sharp_skip_reason === "mock") {
      sharpDesc = "外圍模擬模式";
    } else if (meta.sharp_cache_reused) {
      const credits =
        meta.sharp_remaining_credits != null
          ? ` / 剩餘 ${meta.sharp_remaining_credits} credits`
          : "";
      sharpDesc = `外圍快取${credits}`;
    } else if (meta.sharp_updated_at) {
      const credits =
        meta.sharp_remaining_credits != null
          ? ` / 剩餘 ${meta.sharp_remaining_credits} credits`
          : "";
      sharpDesc = `外圍即時更新${credits}`;
    }
    return `已更新（HKT ${timeStr}）· ${sharpDesc}`;
  }

  function updateCloudControls() {
    if (!els.cloudDispatchBtn) return;
    const pat = (localStorage.getItem(LS_PAT_KEY) || "").trim();
    els.cloudDispatchBtn.classList.toggle("hidden", !pat);
    const until = Number(localStorage.getItem(LS_COOLDOWN_KEY) || 0);
    const remainingSec = Math.ceil((until - Date.now()) / 1000);
    if (remainingSec > 0) {
      els.cloudDispatchBtn.disabled = true;
      els.cloudDispatchBtn.textContent = `冷卻中 (${remainingSec}s)`;
    } else {
      els.cloudDispatchBtn.disabled = false;
      els.cloudDispatchBtn.textContent = "觸發雲端重抓";
    }
  }

  function setupCloudSettingsModal() {
    if (!els.settingsBtn || !els.settingsModal) return;
    els.settingsBtn.addEventListener("click", () => {
      els.patInput.value = localStorage.getItem(LS_PAT_KEY) || "";
      els.forceSharpCheckbox.checked = localStorage.getItem(LS_FORCE_KEY) === "true";
      els.settingsModal.classList.remove("hidden");
    });
    const closeModal = () => els.settingsModal.classList.add("hidden");
    els.settingsCloseBtn.addEventListener("click", closeModal);
    els.settingsModal.addEventListener("click", (e) => {
      if (e.target === els.settingsModal) closeModal();
    });
    els.patSaveBtn.addEventListener("click", () => {
      const val = els.patInput.value.trim();
      if (val) {
        localStorage.setItem(LS_PAT_KEY, val);
      } else {
        localStorage.removeItem(LS_PAT_KEY);
      }
      localStorage.setItem(LS_FORCE_KEY, String(els.forceSharpCheckbox.checked));
      updateCloudControls();
      closeModal();
      showRefreshToast(val ? "已於本機 localStorage 儲存雲端觸發設定。" : "已清除本機 PAT。");
    });
    els.patClearBtn.addEventListener("click", () => {
      localStorage.removeItem(LS_PAT_KEY);
      localStorage.removeItem(LS_FORCE_KEY);
      els.patInput.value = "";
      els.forceSharpCheckbox.checked = false;
      updateCloudControls();
      closeModal();
      showRefreshToast("已清除本機瀏覽器內的 PAT 與設定。");
    });
    if (els.refreshToastClose) {
      els.refreshToastClose.addEventListener("click", () => {
        els.refreshToast.classList.add("hidden");
      });
    }
  }

  async function triggerCloudDispatch() {
    const pat = (localStorage.getItem(LS_PAT_KEY) || "").trim();
    if (!pat) return;
    const until = Number(localStorage.getItem(LS_COOLDOWN_KEY) || 0);
    if (Date.now() < until) {
      updateCloudControls();
      return;
    }

    const forceSharp = localStorage.getItem(LS_FORCE_KEY) === "true";
    const prevUpdatedAt = state.data ? state.data.updated_at : null;
    els.cloudDispatchBtn.disabled = true;
    els.cloudDispatchBtn.textContent = "送出中...";

    try {
      const resp = await fetch(DISPATCH_URL, {
        method: "POST",
        headers: {
          Accept: "application/vnd.github+json",
          Authorization: `Bearer ${pat}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          ref: "main",
          inputs: { force_sharp: String(forceSharp) },
        }),
      });
      if (resp.status !== 204) {
        throw new Error(`GitHub API HTTP ${resp.status}`);
      }

      localStorage.setItem(LS_COOLDOWN_KEY, String(Date.now() + 60000));
      updateCloudControls();
      showRefreshToast("已送出雲端更新，約 60–90 秒完成，將自動輪詢最新資料...");

      if (state.pollTimerId) clearInterval(state.pollTimerId);
      let attempts = 0;
      state.pollTimerId = setInterval(async () => {
        attempts += 1;
        updateCloudControls();
        const latest = await loadDashboard(false);
        if (latest && prevUpdatedAt && latest.updated_at !== prevUpdatedAt) {
          clearInterval(state.pollTimerId);
          state.pollTimerId = null;
          showRefreshToast(`雲端更新完成！${formatRefreshSummary(latest)}`);
          return;
        }
        if (attempts >= 12) {
          clearInterval(state.pollTimerId);
          state.pollTimerId = null;
          showRefreshToast("雲端任務仍在排隊或無賠率變動，可稍後手動更新。", true);
        }
      }, 15000);
    } catch (err) {
      showRefreshToast(`雲端觸發失敗（${err.message}），請檢查 PAT 權限。`, true);
      updateCloudControls();
    }
  }

  function renderConfluence(data) {
    if (!els.confluenceBody || !els.confBadge) return;
    const items = data.confluence || [];
    els.confBadge.textContent = `${items.length} 筆`;
    if (!items.length) {
      els.confluenceBody.innerHTML =
        '<tr><td colspan="6" class="px-4 py-4 text-center text-slate-500">目前無 ≥ 2 個模式同方向正 EV 共振賽事</td></tr>';
      return;
    }

    const selLabel = { H: "主勝 (H)", D: "和局 (D)", A: "客勝 (A)", O: "大球 (O)", U: "小球 (U)" };
    els.confluenceBody.innerHTML = items
      .map((c) => {
        const levelCls =
          c.level === "3/3"
            ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
            : "bg-amber-500/15 text-amber-300 border-amber-500/40";
        const riskTag = c.mode3_calibrating
          ? '<span class="ml-1.5 px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/30">M3校準中</span>'
          : "";
        const evList = Object.entries(c.mode_evs || {})
          .map(([m, ev]) => `${m.toUpperCase()} +${Number(ev).toFixed(2)}%`)
          .join(" · ");
        return `
          <tr class="hover:bg-slate-800/40">
            <td class="px-4 py-2.5">
              <span class="px-2 py-0.5 rounded text-xs font-mono font-bold border ${levelCls}">${escapeHtml(c.level)}</span>
              ${riskTag}
            </td>
            <td class="px-4 py-2.5">
              <div class="font-medium text-slate-100">${escapeHtml(c.home_team)} <span class="text-slate-500">vs</span> ${escapeHtml(c.away_team)}</div>
              <div class="font-mono text-xs text-slate-400">${formatHKT(c.kickoff_utc)}</div>
            </td>
            <td class="px-4 py-2.5 font-mono text-slate-200">
              ${escapeHtml(c.market)} · <span class="text-amber-300">${selLabel[c.selection] || escapeHtml(c.selection)}</span>
              ${c.hkjc_odds ? `<span class="text-slate-400">@${Number(c.hkjc_odds).toFixed(2)}</span>` : ""}
            </td>
            <td class="px-4 py-2.5 font-mono text-xs text-slate-300">${escapeHtml(evList)}</td>
            <td class="px-4 py-2.5 text-right font-mono font-bold text-emerald-400">+${Number(c.weighted_ev_pct ?? c.avg_ev_pct ?? 0).toFixed(2)}%</td>
            <td class="px-4 py-2.5 text-right font-mono text-amber-300">${Number(c.kelly_stake_pct ?? 0).toFixed(2)}%</td>
          </tr>
        `;
      })
      .join("");
  }

  function renderMode3(data) {
    if (!els.m3Version || !els.m3ModelsBody || !els.m3StratBody || !els.m3PredsBody || !els.m3EvoBody) {
      return;
    }
    const m3 = data.mode3 || null;
    if (!m3) {
      els.m3Version.textContent = "--";
      els.m3Logloss.textContent = "--";
      els.m3Status.innerHTML = '<span class="text-xs font-mono text-slate-500">尚未載入</span>';
      els.m3Settled.textContent = "--";
      return;
    }

    els.m3Version.textContent = m3.champion_version || "--";
    const metrics = m3.metrics || {};
    const llStr = metrics.log_loss != null ? Number(metrics.log_loss).toFixed(4) : "--";
    const mktLlStr = metrics.market_log_loss != null ? Number(metrics.market_log_loss).toFixed(4) : "--";
    els.m3Logloss.textContent = `${llStr} vs ${mktLlStr}`;

    const isBeating = m3.benchmark_status === "BEATING_MARKET";
    els.m3Status.innerHTML = isBeating
      ? '<span class="px-2 py-0.5 rounded text-xs font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/40">跑贏 Pinnacle 基準</span>'
      : '<span class="px-2 py-0.5 rounded text-xs font-mono bg-amber-500/15 text-amber-300 border border-amber-500/40">校準中（尚未跑贏 Pinnacle 收盤基準）</span>';

    const st = m3.settlement || {};
    els.m3Settled.textContent = `${st.settled_bets ?? 0} 筆 / ${Number(st.roi_pct ?? 0).toFixed(2)}% / CLV ${Number(st.avg_clv_pct ?? 0).toFixed(2)}%`;

    const modelLabels = {
      model_a_dc: "Model A · Dixon-Coles",
      model_b_tree: "Model B · LightGBM",
      ensemble_raw: "Raw Ensemble (A+B)",
      ensemble_calibrated: "溫度校準 Ensemble",
      model_c_market_anchored: "Model C · 市場先驗錨定",
      market_baseline: "Pinnacle 收盤基準",
    };
    const allModels = m3.all_models || {};
    const modelEntries = Object.entries(allModels);
    if (!modelEntries.length) {
      els.m3ModelsBody.innerHTML =
        '<tr><td colspan="5" class="px-4 py-6 text-center text-slate-500">尚無回測模型對比資料</td></tr>';
    } else {
      els.m3ModelsBody.innerHTML = modelEntries
        .map(([k, val]) => {
          const m = val || {};
          const highlight = k === "model_c_market_anchored" ? "bg-sky-500/5" : k === "market_baseline" ? "bg-slate-800/30" : "";
          return `
            <tr class="hover:bg-slate-800/40 ${highlight}">
              <td class="px-4 py-2 text-slate-200 font-medium">${escapeHtml(modelLabels[k] || k)}</td>
              <td class="px-3 py-2 text-right font-mono text-sky-300">${Number(m.log_loss ?? 0).toFixed(4)}</td>
              <td class="px-3 py-2 text-right font-mono text-slate-300">${Number(m.brier_score ?? 0).toFixed(4)}</td>
              <td class="px-3 py-2 text-right font-mono text-slate-400">${m.sim_bets ?? 0}</td>
              <td class="px-4 py-2 text-right font-mono text-slate-200">${Number(m.sim_roi_pct ?? 0).toFixed(2)}%</td>
            </tr>
          `;
        })
        .join("");
    }

    const strat = Object.values(m3.stratified_ev || {});
    if (!strat.length) {
      els.m3StratBody.innerHTML =
        '<tr><td colspan="3" class="px-4 py-6 text-center text-slate-500">尚無分層 EV 回測資料</td></tr>';
    } else {
      els.m3StratBody.innerHTML = strat
        .map((row) => `
          <tr class="hover:bg-slate-800/40">
            <td class="px-4 py-2 font-mono text-slate-200">EV ≥ ${row.threshold_pct}%</td>
            <td class="px-3 py-2 text-right font-mono text-slate-300">${row.vs_ref_bets} 筆 / ${Number(row.vs_ref_roi_pct ?? 0).toFixed(2)}%</td>
            <td class="px-4 py-2 text-right font-mono text-slate-300">${row.vs_close_bets} 筆 / ${Number(row.vs_close_roi_pct ?? 0).toFixed(2)}%</td>
          </tr>
        `)
        .join("");
    }

    const preds = m3.predictions || [];
    if (!preds.length) {
      els.m3PredsBody.innerHTML =
        '<tr><td colspan="4" class="px-4 py-6 text-center text-slate-500">目前無 Mode 3 賽程預測</td></tr>';
    } else {
      els.m3PredsBody.innerHTML = preds
        .map((pr) => {
          const p = pr.probs_1x2 || {};
          const evHtml = pr.best_selection
            ? `<span class="text-emerald-400 font-bold">${escapeHtml(pr.best_selection)} +${Number(pr.best_ev_pct).toFixed(2)}%</span> (${Number(pr.kelly_stake_pct ?? 0).toFixed(2)}%)`
            : '<span class="text-slate-500">無 ≥2.5% 正 EV</span>';
          return `
            <tr class="hover:bg-slate-800/40">
              <td class="px-4 py-2 font-mono text-xs text-slate-400">${formatHKT(pr.kickoff_utc)}</td>
              <td class="px-4 py-2 text-slate-100 font-medium">${escapeHtml(pr.home_team)} <span class="text-slate-500">vs</span> ${escapeHtml(pr.away_team)}</td>
              <td class="px-3 py-2 text-center font-mono text-xs text-slate-300">${(Number(p.H ?? 0) * 100).toFixed(1)}% / ${(Number(p.D ?? 0) * 100).toFixed(1)}% / ${(Number(p.A ?? 0) * 100).toFixed(1)}%</td>
              <td class="px-4 py-2 text-right font-mono text-xs">${evHtml}</td>
            </tr>
          `;
        })
        .join("");
    }

    const evo = (m3.evolution_log || []).slice().reverse();
    if (!evo.length) {
      els.m3EvoBody.innerHTML =
        '<tr><td colspan="4" class="px-4 py-6 text-center text-slate-500">尚未執行 Optuna 守門進化</td></tr>';
    } else {
      els.m3EvoBody.innerHTML = evo
        .map((e) => {
          const badge =
            e.decision === "PROMOTED"
              ? '<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">PROMOTED</span>'
              : '<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-slate-800 text-slate-400 border border-slate-700">REJECTED</span>';
          return `
            <tr class="hover:bg-slate-800/40">
              <td class="px-4 py-2 font-mono text-xs text-slate-400">${formatHKT(e.timestamp)}</td>
              <td class="px-3 py-2">${badge}</td>
              <td class="px-3 py-2 text-right font-mono text-slate-300">${Number(e.champion_log_loss ?? 0).toFixed(4)}</td>
              <td class="px-4 py-2 text-right font-mono text-slate-200">${Number(e.challenger_log_loss ?? 0).toFixed(4)} / ${Number(e.challenger_brier ?? 0).toFixed(4)}</td>
            </tr>
          `;
        })
        .join("");
    }
  }

  async function loadDashboard(showToastOnDone = false) {
    if (els.reloadBtn) {
      els.reloadBtn.disabled = true;
      els.reloadBtn.textContent = "載入中...";
    }
    if (els.topRefreshBtn) {
      els.topRefreshBtn.disabled = true;
      if (els.topRefreshSpinner) els.topRefreshSpinner.classList.remove("hidden");
      if (els.topRefreshLabel) els.topRefreshLabel.textContent = "更新中...";
    }
    hideBanner();

    try {
      const resp = await fetch(`./data/dashboard_live.json?t=${Date.now()}`, {
        cache: "no-store",
      });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const data = await resp.json();
      state.data = data;

      const steamIds = new Set(
        (data.matches || []).filter((m) => m.steam_alert).map((m) => m.match_id)
      );
      renderSummary(data);
      try {
        renderConfluence(data);
      } catch (confErr) {
        showBanner(`共振區塊渲染失敗（${confErr.message}）。`, true);
      }
      renderValueBets(data.value_bets || [], steamIds);
      populateLeagueFilter(data.matches || []);
      if (els.filterView && !(data.matches || []).some((m) => Boolean(m.fair_1x2))) {
        els.filterView.value = "ALL";
      }
      renderMatches();
      try {
        renderMode2(data);
      } catch (m2Err) {
        showBanner(`模式 2 資料渲染失敗（${m2Err.message}），請重新整理或檢查資料格式。`, true);
      }
      try {
        renderMode3(data);
      } catch (m3Err) {
        showBanner(`模式 3 資料渲染失敗（${m3Err.message}），請重新整理或檢查資料格式。`, true);
      }
      if (showToastOnDone) {
        showRefreshToast(formatRefreshSummary(data));
      }
      return data;
    } catch (err) {
      showBanner(`無法載入 dashboard_live.json（${err.message}）。請確認已執行管線或稍後重試。`, true);
      return null;
    } finally {
      if (els.reloadBtn) {
        els.reloadBtn.disabled = false;
        els.reloadBtn.textContent = "手動重新載入";
      }
      if (els.topRefreshBtn) {
        els.topRefreshBtn.disabled = false;
        if (els.topRefreshSpinner) els.topRefreshSpinner.classList.add("hidden");
        if (els.topRefreshLabel) els.topRefreshLabel.textContent = "手動更新";
      }
    }
  }

  setupTabs();
  setupMode2Filters();
  setupCloudSettingsModal();
  updateCloudControls();
  if (els.reloadBtn) els.reloadBtn.addEventListener("click", () => loadDashboard(true));
  if (els.topRefreshBtn) els.topRefreshBtn.addEventListener("click", () => loadDashboard(true));
  if (els.cloudDispatchBtn) els.cloudDispatchBtn.addEventListener("click", triggerCloudDispatch);
  if (els.filterView) els.filterView.addEventListener("change", renderMatches);
  els.filterLeague.addEventListener("change", renderMatches);
  els.filterEv.addEventListener("change", renderMatches);
  els.filterSteam.addEventListener("change", renderMatches);

  loadDashboard(false);
})();
