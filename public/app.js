(() => {
  "use strict";

  const state = {
    data: null,
    expandedIds: new Set(),
  };

  const els = {
    modeBadge: document.getElementById("mode-badge"),
    statUpdated: document.getElementById("stat-updated"),
    statTotal: document.getElementById("stat-total"),
    statValueCount: document.getElementById("stat-value-count"),
    statMaxEv: document.getElementById("stat-max-ev"),
    reloadBtn: document.getElementById("reload-btn"),
    statusBanner: document.getElementById("status-banner"),
    vbBadge: document.getElementById("vb-badge"),
    valueBetsBody: document.getElementById("value-bets-body"),
    matchesBody: document.getElementById("matches-body"),
    filterLeague: document.getElementById("filter-league"),
    filterEv: document.getElementById("filter-ev"),
    filterSteam: document.getElementById("filter-steam"),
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

  function renderMatches() {
    if (!state.data) return;
    const matches = state.data.matches || [];
    const valueIds = new Set((state.data.value_bets || []).map((v) => v.match_id));

    const league = els.filterLeague.value;
    const onlyEv = els.filterEv.checked;
    const onlySteam = els.filterSteam.checked;

    const filtered = matches.filter((m) => {
      if (league !== "ALL" && m.league !== league) return false;
      if (onlyEv && !valueIds.has(m.match_id)) return false;
      if (onlySteam && !m.steam_alert) return false;
      return true;
    });

    if (!filtered.length) {
      els.matchesBody.innerHTML =
        '<tr><td colspan="6" class="px-4 py-6 text-center text-slate-500">無符合篩選條件的賽事</td></tr>';
      return;
    }

    els.matchesBody.innerHTML = filtered
      .map((m) => {
        const had = m.hkjc_had
          ? `${Number(m.hkjc_had.H).toFixed(2)} / ${Number(m.hkjc_had.D).toFixed(2)} / ${Number(m.hkjc_had.A).toFixed(2)}`
          : "--";
        const hilo = m.hkjc_hilo
          ? `[${m.hkjc_hilo.line}] ${Number(m.hkjc_hilo.O).toFixed(2)} / ${Number(m.hkjc_hilo.U).toFixed(2)}`
          : "--";

        const badges = [];
        if (valueIds.has(m.match_id)) {
          badges.push('<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">+EV</span>');
        }
        if (m.steam_alert) {
          badges.push('<span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/20 text-amber-300 border border-amber-500/40">STEAM</span>');
        }
        const badgeHtml = badges.length ? badges.join(" ") : '<span class="text-slate-600 text-xs">--</span>';

        const isExpanded = state.expandedIds.has(m.match_id);
        const movHad = (m.movement && m.movement.had) || {};
        const movHilo = (m.movement && m.movement.hilo) || {};
        const probHad = (m.true_probs && m.true_probs.had) || {};
        const probHilo = (m.true_probs && m.true_probs.hilo) || {};

        const detailRow = isExpanded
          ? `
            <tr class="bg-slate-950/70">
              <td colspan="6" class="px-4 py-3">
                <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div class="bg-slate-900/90 border border-slate-800 rounded p-3">
                    <div class="text-xs font-semibold text-slate-300 mb-2">主客和 (HAD) 賠率變動與去水機率</div>
                    ${formatMovementRow("主勝 (H)", movHad.H, probHad.H)}
                    ${formatMovementRow("和局 (D)", movHad.D, probHad.D)}
                    ${formatMovementRow("客勝 (A)", movHad.A, probHad.A)}
                  </div>
                  <div class="bg-slate-900/90 border border-slate-800 rounded p-3">
                    <div class="text-xs font-semibold text-slate-300 mb-2">大小球 (HiLo ${m.hkjc_hilo ? m.hkjc_hilo.line : ""}) 賠率變動與去水機率</div>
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
              ${escapeHtml(m.home_team)} <span class="text-slate-500">vs</span> ${escapeHtml(m.away_team)}
            </td>
            <td class="px-4 py-2.5 text-center font-mono text-slate-200">${had}</td>
            <td class="px-4 py-2.5 text-center font-mono text-slate-200">${hilo}</td>
            <td class="px-4 py-2.5 text-center">${badgeHtml}</td>
            <td class="px-4 py-2.5 text-right">
              <button type="button" data-toggle="${escapeHtml(m.match_id)}" class="toggle-detail text-xs font-mono px-2 py-1 rounded border border-slate-700 hover:bg-slate-800 text-slate-300">
                ${isExpanded ? "收合" : "展開變動"}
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

  async function loadDashboard() {
    els.reloadBtn.disabled = true;
    els.reloadBtn.textContent = "載入中...";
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
      renderValueBets(data.value_bets || [], steamIds);
      populateLeagueFilter(data.matches || []);
      renderMatches();
    } catch (err) {
      showBanner(`無法載入 dashboard_live.json（${err.message}）。請確認已執行管線或稍後重試。`, true);
    } finally {
      els.reloadBtn.disabled = false;
      els.reloadBtn.textContent = "手動重新載入";
    }
  }

  setupTabs();
  els.reloadBtn.addEventListener("click", loadDashboard);
  els.filterLeague.addEventListener("change", renderMatches);
  els.filterEv.addEventListener("change", renderMatches);
  els.filterSteam.addEventListener("change", renderMatches);

  loadDashboard();
})();
